"""Read bounded, vendor-specific discovery evidence; never connect or select a game.

The shared ADB backend owns transport and target verification. Reported ports
are hints and must be corroborated by live local listener ownership.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryFile
from time import perf_counter
from typing import Callable, Mapping
from xml.etree import ElementTree

from .emulator_rules import adb_paths_for_process

from .environment_trace import note

_MAX_FILE = 1024 * 1024
_MAX_QUERY = 64 * 1024
_MAX_INSTANCES = 64
_VENDOR_QUERY_BUDGET = 6.0
_REG_ANDROWS = r"SOFTWARE\Tencent\Androws"
_REG_BLUESTACKS = (r"SOFTWARE\BlueStacks_nxt", r"SOFTWARE\BlueStacks_nxt_cn")


def windows_process_snapshot() -> tuple[tuple[int, str], ...] | None:
    """Enumerate names and PIDs once; None means use full legacy discovery.

    The Windows Tool Help API provides executable basenames without opening
    every process to read its image path. Only candidates need path queries.
    """
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class ProcessEntry32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
        ]

    started = perf_counter()
    try:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateToolhelp32Snapshot
        create.argtypes = [wintypes.DWORD, wintypes.DWORD]
        create.restype = wintypes.HANDLE
        first, next_entry = kernel.Process32FirstW, kernel.Process32NextW
        for read in (first, next_entry):
            read.argtypes = [wintypes.HANDLE, ctypes.POINTER(ProcessEntry32W)]
            read.restype = wintypes.BOOL
        close = kernel.CloseHandle
        close.argtypes = [wintypes.HANDLE]
        close.restype = wintypes.BOOL
        handle = create(0x00000002, 0)  # TH32CS_SNAPPROCESS
        if handle in (None, ctypes.c_void_p(-1).value):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            entry = ProcessEntry32W()
            entry.dwSize = ctypes.sizeof(entry)
            if not first(handle, ctypes.byref(entry)):
                raise ctypes.WinError(ctypes.get_last_error())
            entries: dict[int, str] = {}
            while True:
                pid, name = int(entry.th32ProcessID), str(entry.szExeFile)
                if pid not in (0, 4):
                    if pid in entries or not name:
                        raise OSError("incomplete process snapshot")
                    entries[pid] = name
                if not next_entry(handle, ctypes.byref(entry)):
                    if ctypes.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                        raise ctypes.WinError(ctypes.get_last_error())
                    break
        finally:
            close(handle)
    except (OSError, AttributeError, ValueError) as error:
        note("adb_process_snapshot_failed", exception_type=type(error).__name__,
             duration_ms=round((perf_counter() - started) * 1000))
        return None
    note("adb_process_snapshot", processes=len(entries), duration_ms=round((perf_counter() - started) * 1000))
    return tuple(sorted(entries.items()))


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


@dataclass(frozen=True)
class ReportedPort:
    """Vendor-reported local endpoint and optional concrete owner evidence."""

    port: int
    owner_pid: int | None = None
    install_root: Path | None = None
    rejected: bool = False


class _AmbiguousReport(ValueError):
    pass


def _json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _AmbiguousReport("duplicated JSON key")
        result[key] = value
    return result


def _mumu_port_records(text: str) -> tuple[dict[str, int], dict[str, bool], set[str]] | None:
    """Separate established endpoints, missing fields and observed instances."""
    try:
        payload = json.loads(text, object_pairs_hook=_json_object)
    except _AmbiguousReport:
        return None
    except (ValueError, RecursionError):
        return {}, {}, set()
    if not isinstance(payload, dict):
        return {}, {}, set()
    single = any(key in payload for key in ("adb_port", "adb_host_ip", "adb_host", "index"))
    rows = [(str(payload.get("index", "")), payload)] if single else list(payload.items())
    valid: dict[str, int] = {}
    missing: dict[str, bool] = {}
    seen: set[str] = set()
    for key, row in rows[:_MAX_INSTANCES]:
        if not isinstance(row, dict):
            continue
        index = str(row.get("index", key))
        if (index and not re.fullmatch(r"[0-9]{1,4}", index)) or (key and key.isdecimal() and index != key):
            return None
        if index in seen:
            valid.pop(index, None)
            missing.pop(index, None)
            continue
        seen.add(index)
        hosts = [row.get(key) for key in ("adb_host_ip", "adb_host") if row.get(key) not in (None, "")]
        if len(hosts) > 1 and hosts[0] != hosts[1]:
            continue
        host = hosts[0] if hosts else None
        raw_port = row.get("adb_port")
        if host == "127.0.0.1" and (port := _port(raw_port)) is not None:
            valid[index] = port
        elif host in (None, "127.0.0.1") and (
            (host is None and _port(raw_port) is not None)
            or raw_port is None or raw_port == "" or (type(raw_port) is int and raw_port == 0)
        ):
            missing[index] = row.get("is_process_started") is True
    return valid, missing, seen


def parse_mumu_ports(text: str) -> set[int]:
    """Accept explicit loopback endpoints from the vendor's JSON response."""
    records = _mumu_port_records(text)
    return set(records[0].values()) if records is not None else set()


def _mumu_manager_ports(info: str, fallback: Callable[[str], str]) -> set[int]:
    records = _mumu_port_records(info)
    if records is None:
        note("mumu_manager_evidence", reason="ambiguous_info")
        return set()
    valid, missing, seen = records
    ports = set(valid.values())
    note("mumu_manager_evidence", observed=len(seen), valid=len(valid), missing=len(missing),
         running_missing=sum(missing.values()))
    if not missing and seen:
        return ports

    aggregate = fallback("all")
    other = _mumu_port_records(aggregate)
    additional, aggregate_missing, aggregate_seen = other if other is not None else ({}, {}, set())
    note("mumu_manager_aggregate", observed=len(aggregate_seen), valid=len(additional),
         missing=len(aggregate_missing), ambiguous=other is None)
    if not seen:
        # No reliable original index: use only explicit aggregate endpoints.
        return set(additional.values())

    resolved = missing.keys() & additional.keys()
    ports.update(additional[index] for index in resolved)
    if len(seen) == 1 and len(missing) == 1 and len(additional) == 1 and ("" in additional or "" in missing):
        ports.update(additional.values())
        resolved = set(missing)

    # Only query an originally reported, running instance whose address is
    # unresolved after the aggregate reply. Explicit conflicting/remote or
    # no-longer-running rows do not get overwritten by another response.
    for index, running in missing.items():
        if (not index or not running or index in resolved
                or (index in aggregate_seen and not aggregate_missing.get(index, False))):
            continue
        record = _mumu_port_records(fallback(index))
        endpoints, _, indices = record if record is not None else ({}, {}, set())
        accepted = len(indices) == 1 and indices <= {index, ""} and bool(endpoints)
        note("mumu_manager_indexed", accepted=accepted)
        if accepted:
            ports.update(endpoints.values())
    return ports


def _ldplayer_report(text: str) -> set[ReportedPort]:
    """Read live seven/ten-column list2 records without splitting a title's commas."""
    instances: dict[int, ReportedPort | None] = {}
    ambiguous: set[int] = set()
    for row in text.splitlines()[:_MAX_INSTANCES]:
        index_text = row.split(",", 1)[0]
        if not re.fullmatch(r"[0-9]{1,4}", index_text):
            continue
        index = int(index_text)
        endpoint = None
        new_fields = row.rsplit(",", 8)
        # The newer tail has eight numeric fields. A nearly numeric eight-field
        # tail is treated as newer even when a field is malformed; falling back
        # to five fields could mistake width for state and DPI for owner PID.
        # Ambiguous numeric comma titles are not enough to prove a new owner.
        newer = (len(new_fields) == 9 and "," in new_fields[0]
                 and sum(bool(re.fullmatch(r"-?[0-9]{1,20}", value)) for value in new_fields[1:]) >= 6)
        tail_count = 8 if newer else 5
        fields = new_fields if newer else row.rsplit(",", 5)
        if len(fields) == tail_count + 1 and "," in fields[0] and fields[0].split(",", 1)[1]:
            tail = fields[1:]
            if (all(re.fullmatch(r"-?[0-9]{1,20}", value) for value in tail[:2])
                    and tail[2] == "1"
                    and all(re.fullmatch(r"[0-9]{1,10}", value) for value in tail[3:])):
                owner = int(tail[4])
                port = _port(5555 + 2 * index)
                valid_dimensions = (not newer or (int(tail[5]) > 1 and int(tail[6]) > 1 and int(tail[7]) > 0))
                if 0 < owner <= 0xFFFFFFFF and port is not None and valid_dimensions:
                    endpoint = ReportedPort(port, owner_pid=owner)
        if index in instances and endpoint != instances[index]:
            ambiguous.add(index)
        instances[index] = endpoint
    valid = {endpoint for index, endpoint in instances.items() if endpoint is not None and index not in ambiguous}
    # Keep contradictory owner evidence visible to discovery; do not silently
    # reinterpret a disputed port as a legacy name-based candidate.
    valid.update(ReportedPort(port, rejected=True) for index in ambiguous if (port := _port(5555 + 2 * index)) is not None)
    return valid


def parse_ldplayer_instances(text: str) -> set[ReportedPort]:
    return {endpoint for endpoint in _ldplayer_report(text) if not endpoint.rejected}


def parse_ldplayer_ports(text: str) -> set[int]:
    return {endpoint.port for endpoint in parse_ldplayer_instances(text)}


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


def run_probe(command: list[str], timeout: float, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    # A long-lived ADB service can inherit pipes. Read only the probe's output
    # after it exits, without waiting for descendants to close those pipes.
    with TemporaryFile() as stdout, TemporaryFile() as stderr:
        result = subprocess.run(command, env=env, stdout=stdout, stderr=stderr, timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        stdout.seek(0)
        stderr.seek(0)
        result.stdout = result.stdout or stdout.read()
        result.stderr = result.stderr or stderr.read()
        return result


def _query(executable: Path, args: tuple[str, ...], *, timeout: float = 3.0) -> str:
    if not executable.is_file():
        return ""
    started = perf_counter()
    try:
        result = run_probe([str(executable), *args], timeout)
    except (OSError, subprocess.SubprocessError) as error:
        note("vendor_query_failed", executable=executable.name, exception_type=type(error).__name__,
             duration_ms=round((perf_counter() - started) * 1000))
        return ""
    output = result.stdout or b""
    note("vendor_query_result", executable=executable.name, returncode=result.returncode,
         query=args[0], single_instance=args[:2] == ("adb", "--vmindex") and args[-1] != "all",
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
    def name(node: ElementTree.Element) -> str:
        return node.tag.rsplit("}", 1)[-1]

    def children(node: ElementTree.Element, tag: str) -> list[ElementTree.Element]:
        return [child for child in node if name(child) == tag]

    # Only active hardware, never disabled adapters or saved snapshots.
    if name(root) == "VirtualBox":
        machines = children(root, "Machine")
    elif name(root) == "Machine":
        machines = [root]
    else:
        return set()
    ports: set[int] = set()
    for machine in machines:
        for hardware in children(machine, "Hardware"):
            for network in children(hardware, "Network"):
                for adapter in children(network, "Adapter"):
                    if adapter.get("enabled") not in {"1", "true"}:
                        continue
                    for nat in children(adapter, "NAT"):
                        for row in children(nat, "Forwarding"):
                            if row.get("guestport") != "5555" or row.get("proto", "1") not in {"1", "tcp", "TCP"}:
                                continue
                            if row.get("hostip", "") not in {"", "127.0.0.1"}:
                                continue
                            if (port := _port(row.get("hostport"))) is not None:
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


def _mumu_install_root(tool: Path, executables: set[Path]) -> Path | None:
    """Only known frontend layouts establish an installation root for the manager."""
    root = tool.parent
    if root.name.casefold() == "nx_main":
        root = root.parent
        if not any(executable.is_relative_to(root / "nx_device") or
                   executable.is_relative_to(root / "nx_main") for executable in executables):
            return None
    elif root.name.casefold() == "shell" and any(
        executable.parent == root and executable.name.casefold() == "mumuplayer.exe" for executable in executables
    ):
        root = root.parent
    elif root.name.casefold() == "bin" and root.parent.name.casefold() == "vmonitor":
        root = root.parent.parent
    if root == root.parent or not any(executable.is_relative_to(root) for executable in executables):
        return None
    return root


def reported_ports(processes: Mapping[str, set[Path]]) -> dict[str, set[ReportedPort]]:
    """Read bounded vendor evidence from matched running installations."""
    evidence: dict[str, set[ReportedPort]] = {}
    deadline = perf_counter() + _VENDOR_QUERY_BUDGET

    def query(tool: Path, args: tuple[str, ...]) -> str:
        remaining = deadline - perf_counter()
        if remaining <= 0:
            note("vendor_query_budget_exhausted", executable=tool.name)
            return ""
        return _query(tool, args, timeout=min(3.0, remaining))

    def query_mumu(tool: Path, index: str) -> str:
        return query(tool, ("adb", "--vmindex", index))

    for family, executables in processes.items():
        ports: set[ReportedPort] = set()
        if family == "bluestacks":
            ports.update(ReportedPort(port) for port in bluestacks_ports())
        elif family in {"ldplayer", "mumu_legacy", "mumu_nx"}:
            tools: list[Path] = []
            for executable in sorted(executables)[:4]:
                if family == "ldplayer":
                    for directory in (executable.parent, executable.parent.parent):
                        manager = directory / "ldconsole.exe"
                        tools.append(manager if manager.is_file() else directory / "dnconsole.exe")
                else:
                    tools.extend(Path(os.path.abspath(candidate.parent / "MuMuManager.exe"))
                                 for candidate in adb_paths_for_process(executable))
            available = list(dict.fromkeys(tool for tool in tools if tool.is_absolute() and tool.is_file()))[:2]
            for tool in available:
                if family == "ldplayer":
                    ports.update(_ldplayer_report(query(tool, ("list2",))))
                else:
                    found = _mumu_manager_ports(query(tool, ("info", "--vmindex", "all")),
                                                partial(query_mumu, tool))
                    root = _mumu_install_root(tool, executables)
                    if root is not None:
                        ports.update(ReportedPort(port, install_root=root) for port in found)
                    elif found:
                        note("vendor_installation_unconfirmed", family=family, candidate_count=len(found))
        if family in {"nox", "memu", "mumu_legacy"}:
            for executable in sorted(executables)[:2]:
                if family == "nox":
                    root, extension = executable.parent / "BignoxVMS", ".vbox"
                elif family == "memu":
                    root, extension = executable.parent / "MemuHyperv VMs", ".memu"
                else:
                    root, extension = executable.parent.parent / "vms", ".nemu"
                # Configuration only prioritizes an existing known owner.
                ports.update(ReportedPort(port) for port in _instance_configs(root, extension))
        evidence[family] = ports
    return evidence
