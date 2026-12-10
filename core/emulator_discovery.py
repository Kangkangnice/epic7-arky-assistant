"""Read bounded, vendor-specific discovery evidence; never connect or select a game.

The shared ADB backend owns transport and target verification. Reported ports
are hints and must be corroborated by live local listener ownership.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter
from typing import Mapping
from xml.etree import ElementTree

from .emulator_rules import adb_paths_for_process

from .environment_trace import note

_MAX_FILE = 1024 * 1024
_MAX_QUERY = 64 * 1024
_MAX_INSTANCES = 64
_REG_ANDROWS = r"SOFTWARE\Tencent\Androws"
_REG_BLUESTACKS = (r"SOFTWARE\BlueStacks_nxt", r"SOFTWARE\BlueStacks_nxt_cn")


def _registry_string(key: str, name: str) -> tuple[str, ...]:
    if sys.platform != "win32":
        return ()
    import winreg

    values: list[str] = []
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as handle:
                value, kind = winreg.QueryValueEx(handle, name)
            if kind == winreg.REG_SZ and isinstance(value, str) and value and value not in values:
                values.append(value)
        except OSError:
            continue
    return tuple(values)


def androws_install_roots() -> tuple[Path, ...]:
    return tuple(Path(value) for value in _registry_string(_REG_ANDROWS, "InstallPath")
                 if Path(value).is_absolute())


def androws_adb_paths() -> tuple[Path, ...]:
    versions = _registry_string(_REG_ANDROWS + r"\Androws", "Version")
    candidates = []
    for root in androws_install_roots():
        for version in versions:
            if re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,5}", version):
                path = root / "Application" / version / "adb.exe"
                if path.is_file():
                    candidates.append(path)
    return tuple(dict.fromkeys(candidates))


def _port(value: object) -> int | None:
    if type(value) is int and isinstance(value, int) and 1 <= value <= 65535:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,5}", value):
        port = int(value)
        return port if 1 <= port <= 65535 else None
    return None


def parse_bluestacks_ports(text: str) -> set[int]:
    """Only the reported per-instance ADB port field, never arbitrary config values."""
    ports = set()
    for line in text.splitlines():
        match = re.fullmatch(r'bst\.instance\.[A-Za-z0-9_]+\.status\.adb_port="([0-9]{1,5})"', line.strip())
        if match and (port := _port(match[1])) is not None:
            ports.add(port)
    return ports


def parse_mumu_ports(text: str) -> set[int]:
    """Accept explicit loopback endpoints from the vendor's JSON response."""
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError):
        return set()
    if not isinstance(payload, dict):
        return set()
    rows = [payload] if "adb_port" in payload else list(payload.values())
    ports = set()
    for row in rows[:_MAX_INSTANCES]:
        if not isinstance(row, dict):
            continue
        if row.get("adb_host_ip", row.get("adb_host")) != "127.0.0.1":
            continue
        port = _port(row.get("adb_port"))
        if port is not None:
            ports.add(port)
    return ports


def parse_ldplayer_ports(text: str) -> set[int]:
    """Derive loopback candidates from running list2 instances, not directory names."""
    ports = set()
    for row in text.splitlines()[:_MAX_INSTANCES]:
        fields = row.rsplit(",", 5)
        if len(fields) != 6:
            continue
        # Index and user-defined title precede five numeric fields.
        index = fields[0].split(",", 1)[0]
        if not re.fullmatch(r"[0-9]{1,4}", index):
            continue
        if fields[3] != "1" or not re.fullmatch(r"[1-9][0-9]{0,9}", fields[5]):
            continue
        port = _port(5555 + 2 * int(index))
        if port is not None:
            ports.add(port)
    return ports


def _read_config(path: Path) -> str:
    try:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_FILE + 1)
        if len(raw) <= _MAX_FILE:
            return raw.decode("utf-8-sig", errors="replace")
    except OSError:
        pass
    return ""


def bluestacks_ports() -> set[int]:
    ports: set[int] = set()
    for key in _REG_BLUESTACKS:
        for root in _registry_string(key, "UserDefinedDir"):
            path = Path(root)
            if path.is_absolute():
                ports.update(parse_bluestacks_ports(_read_config(path / "bluestacks.conf")))
    return ports


def _query(executable: Path, args: tuple[str, ...]) -> str:
    if not executable.is_file():
        return ""
    started = perf_counter()
    try:
        result = subprocess.run([str(executable), *args], capture_output=True, check=False,
                                timeout=3.0, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as error:
        note("vendor_query_failed", executable=executable.name, exception_type=type(error).__name__,
             duration_ms=round((perf_counter() - started) * 1000))
        return ""
    output = result.stdout or b""
    note("vendor_query_result", executable=executable.name, returncode=result.returncode,
         stdout_bytes=len(output), duration_ms=round((perf_counter() - started) * 1000))
    if result.returncode != 0 or len(output) > _MAX_QUERY:
        return ""
    return output.decode("utf-8-sig", errors="replace")


def parse_forwarded_adb_ports(text: str) -> set[int]:
    """Read explicit TCP forward records to guest adbd; reject external endpoints."""
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        return set()
    try:
        root = ElementTree.fromstring(text)
    except (ElementTree.ParseError, ValueError):
        return set()
    ports: set[int] = set()
    for row in root.iter():
        if row.tag.rsplit("}", 1)[-1] != "Forwarding":
            continue
        if row.get("guestport") != "5555" or row.get("proto", "1") not in {"1", "tcp", "TCP"}:
            continue
        if row.get("hostip", "") not in {"", "127.0.0.1"}:
            continue
        port = _port(row.get("hostport"))
        if port is not None:
            ports.add(port)
    return ports


def _instance_configs(root: Path, extension: str) -> set[int]:
    """Read only one instance-directory level with a total entry limit."""
    ports: set[int] = set()
    remaining = _MAX_INSTANCES
    try:
        for directory in root.iterdir():
            remaining -= 1
            if remaining < 0:
                break
            if not directory.is_dir() or directory.is_symlink():
                continue
            for path in directory.iterdir():
                remaining -= 1
                if remaining < 0:
                    return ports
                if path.suffix.casefold() == extension and path.is_file() and not path.is_symlink():
                    ports.update(parse_forwarded_adb_ports(_read_config(path)))
    except OSError:
        pass
    return ports


def reported_ports(processes: Mapping[str, set[Path]]) -> dict[str, set[int]]:
    """Use only tools/configs located relative to matched running vendor processes."""
    evidence: dict[str, set[int]] = {}
    for family, executables in processes.items():
        ports: set[int] = set()
        if family == "bluestacks":
            ports.update(bluestacks_ports())
        elif family in {"ldplayer", "mumu_legacy", "mumu_nx"}:
            tools: set[Path] = set()
            for executable in sorted(executables)[:4]:
                if family == "ldplayer":
                    tools.add(executable.parent / "ldconsole.exe")
                    tools.add(executable.parent.parent / "ldconsole.exe")
                else:
                    tools.update(candidate.parent / "MuMuManager.exe"
                                 for candidate in adb_paths_for_process(executable))
            for tool in sorted(tools)[:2]:
                if family == "ldplayer":
                    ports.update(parse_ldplayer_ports(_query(tool, ("list2",))))
                else:
                    found = parse_mumu_ports(_query(tool, ("info", "--vmindex", "all")))
                    if not found:
                        found = parse_mumu_ports(_query(tool, ("adb", "--vmindex", "all")))
                    ports.update(found)
        if family in {"nox", "memu", "mumu_legacy"}:
            for executable in sorted(executables)[:2]:
                if family == "nox":
                    root, extension = executable.parent / "BignoxVMS", ".vbox"
                elif family == "memu":
                    root, extension = executable.parent / "MemuHyperv VMs", ".memu"
                else:
                    root, extension = executable.parent.parent / "vms", ".nemu"
                ports.update(_instance_configs(root, extension))
        evidence[family] = ports
    return evidence
