"""Supplement only documented vendor gaps after a successful empty Maa scan.

No global port scan or independent ADB connection. All returned endpoints
use the same Maa connection and game validation path.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import partial
import json
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic
from typing import TYPE_CHECKING, Callable
from xml.etree import ElementTree

from .environment_trace import ProbeError, note

if TYPE_CHECKING:
    from maa.toolkit import AdbDevice

_MAX_FILE = 1024 * 1024
_MAX_QUERY = 64 * 1024
_MAX_INSTANCES = 64
_BLUE_COMMON_PORTS = {5555, 5556, 5565, 5575}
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
    return ports - {5037}


@dataclass(frozen=True)
class ReportedPort:
    """Vendor-reported local endpoint and optional concrete owner evidence."""

    port: int
    owner_pid: int | None = None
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


def _mumu_port_records(text: str) -> tuple[dict[str, int], dict[str, bool | None], set[str], dict[str, int]] | None:
    """Separate established endpoints, missing fields and observed instances."""
    try:
        payload = json.loads(text, object_pairs_hook=_json_object)
    except _AmbiguousReport:
        return None
    except (ValueError, RecursionError):
        return {}, {}, set(), {}
    if not isinstance(payload, dict):
        return {}, {}, set(), {}
    single = any(key in payload for key in ("adb_port", "adb_host_ip", "adb_host", "index"))
    rows = [(str(payload.get("index", "")), payload)] if single else list(payload.items())
    valid: dict[str, int] = {}
    wildcard: dict[str, int] = {}
    missing: dict[str, bool | None] = {}
    seen: set[str] = set()
    for key, row in rows[:_MAX_INSTANCES]:
        if not isinstance(row, dict):
            continue
        index = str(row.get("index", key))
        if (index and not re.fullmatch(r"[0-9]{1,4}", index)) or (key and key.isdecimal() and index != key):
            return None
        if index in seen:
            valid.pop(index, None)
            wildcard.pop(index, None)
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
        elif host == "0.0.0.0" and (port := _port(raw_port)) is not None:
            if row.get("is_process_started") is not False:
                wildcard[index] = port
        elif host in (None, "127.0.0.1") and (
            (host is None and _port(raw_port) is not None)
            or raw_port is None or raw_port == "" or (type(raw_port) is int and raw_port == 0)
        ):
            state = row.get("is_process_started")
            missing[index] = state if type(state) is bool else None
    return valid, missing, seen, wildcard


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
            if path.is_absolute() and not str(path).startswith('\\\\'):
                ports.update(parse_bluestacks_ports(_read_config(path / "bluestacks.conf")))
    return ports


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
                            if row.get("hostip", "") not in {"", "127.0.0.1", "0.0.0.0"}:
                                continue
                            if (port := _port(row.get("hostport"))) is not None:
                                ports.add(port)
    return ports


def _mumu_config_ports(root: Path, index: str) -> set[int]:
    """Read only the exact already-reported MuMu12 instance's active NAT config."""
    if not re.fullmatch(r"[0-9]{1,4}", index):
        return set()
    directory = root / "vms" / f"MuMuPlayer-12.0-{int(index)}"
    ports: set[int] = set()
    try:
        if (directory.is_symlink() or directory.is_junction() or
                not directory.resolve().is_relative_to(root.resolve())):
            return set()
        for n, path in enumerate(directory.iterdir()):
            if n >= _MAX_INSTANCES:
                break
            if path.suffix.casefold() == ".nemu" and path.is_file() and not path.is_symlink():
                if path.resolve().is_relative_to(directory.resolve()):
                    ports.update(parse_forwarded_adb_ports(_read_config(path)))
    except OSError:
        pass
    return ports - {5037}


def mumu_ports(query: Callable[[tuple[str, ...]], str], *,
               listener_ports: Callable[[], set[int]] | None = None,
               configured_ports: Callable[[str], set[int]] | None = None) -> set[int]:
    """Resolve manager-reported indexes; use only corroborated live index ports."""
    records = _mumu_port_records(query(("info", "--vmindex", "all")))
    if records is None:
        note("maa_compat_mumu_info", result="ambiguous")
        return set()
    valid, missing, seen, wildcard = records
    note("maa_compat_mumu_info", instances=len(seen), complete=len(valid), missing=len(missing),
         reported_ports=valid, reported_bind_ports=wildcard)
    ports = set(valid.values())
    unresolved: list[str] = []
    for index, running in missing.items():
        note("maa_compat_mumu_instance", index=index, running=running, address_available=False)
        if not index or running is False:
            continue
        record = _mumu_port_records(query(("adb", "--vmindex", index)))
        if record is None:
            note("maa_compat_mumu_index", index=index, result="ambiguous")
            continue
        endpoints, missing_fields, indices, binds = record
        if len(indices) == 1 and indices <= {index, ""} and endpoints:
            ports.update(endpoints.values())
            note("maa_compat_mumu_index", index=index, result="reported", ports=sorted(endpoints.values()))
        elif len(indices) == 1 and indices <= {index, ""} and len(binds) == 1:
            wildcard[index] = next(iter(binds.values()))
            note("maa_compat_mumu_index", index=index, result="wildcard_bind", ports=list(binds.values()))
        elif not indices or (indices <= {index, ""} and
                             any(value is not False for value in missing_fields.values())):
            note("maa_compat_mumu_index", index=index, result="no_address")
            unresolved.append(index)
        else:
            note("maa_compat_mumu_index", index=index, result="conflicting_or_nonlocal")
    # MuMu12 uses the instance index port layout documented in ALAS; it is
    # not enough to calculate an address. Require a real listener owned by a
    # running process of this same MuMu installation and the reported index.
    if (unresolved or wildcard) and listener_ports is not None:
        actual = listener_ports()
        for index, port in wildcard.items():
            matched = port != 5037 and port in actual
            note("maa_compat_mumu_listener", index=index, port=port, matched=matched, source="manager_bind")
            if matched:
                ports.add(port)
        for index in unresolved:
            configured = configured_ports(index) if configured_ports is not None else set()
            candidates = configured or {16384 + 32 * int(index)}
            for port in sorted(candidates):
                matched = _port(port) is not None and port in actual
                note("maa_compat_mumu_listener", index=index, port=port, matched=matched,
                     source="instance_config" if configured else "indexed_layout")
                if matched:
                    ports.add(port)
    return ports - {5037}


def ld_endpoints(text: str) -> set[tuple[int, int]]:
    return {(item.port, item.owner_pid) for item in _ldplayer_report(text)
            if not item.rejected and item.owner_pid is not None and item.port != 5037}


# Only vendors with source-confirmed gaps; no disk-wide installation search.
_PATH_HINTS = {
    "mumunxdevice.exe": ("mumu", ("../../../nx_main/adb.exe", "../nx_main/adb.exe", "adb.exe")),
    "mumunxmain.exe": ("mumu", ("adb.exe", "../adb.exe")),
    "mumuplayer.exe": ("mumu", ("vmonitor/bin/adb_server.exe", "../vmonitor/bin/adb_server.exe",
                              "MuMu/emulator/nemu/vmonitor/bin/adb_server.exe", "adb.exe")),
    "dnplayer.exe": ("ld", ("adb.exe", "../adb.exe")),
    "ldplayer.exe": ("ld", ("adb.exe", "../adb.exe")),
    "ldvboxheadless.exe": ("ld", ("../adb.exe", "../../adb.exe")),
    "hd-player.exe": ("blue", ("HD-Adb.exe", "Engine/ProgramFiles/HD-Adb.exe", "adb.exe")),
    "bluestacks.exe": ("blue", ("HD-Adb.exe", "adb.exe")),
    "bluestacksgp.exe": ("blue", ("HD-Adb.exe", "adb.exe")),
}


def _query(executable: Path, args: tuple[str, ...], deadline: float) -> str:
    from .emulator_adb import _run_probe

    remaining = deadline - monotonic()
    operation = args[0]
    index = args[2] if len(args) == 3 and args[1] == "--vmindex" else None
    if remaining <= 0:
        note("maa_compat_query_failed", executable=executable.name, operation=operation,
             instance=index, reason="budget_exhausted")
        return ""
    try:
        result = _run_probe([str(executable), *args], min(3.0, remaining))
        note("maa_compat_query", executable=executable.name, operation=operation, instance=index,
             returncode=result.returncode, stdout_bytes=len(result.stdout), stderr_bytes=len(result.stderr))
        if result.returncode or len(result.stdout) > _MAX_QUERY:
            note("maa_compat_query_failed", executable=executable.name, operation=operation,
                 instance=index, returncode=result.returncode,
                 reason="nonzero_exit" if result.returncode else "oversize_response")
            return ""
        data = result.stdout
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return data.decode("gb18030", errors="replace")
    except (OSError, subprocess.SubprocessError) as error:
        note("maa_compat_query_failed", executable=executable.name, operation=operation,
             instance=index, exception_type=type(error).__name__)
        return ""


def _owned_ports(pid: int, root: Path) -> set[int]:
    """Inspect only the identified VM's listeners, and only use reported ports."""
    import psutil

    try:
        process = psutil.Process(pid)
        if not Path(process.exe()).resolve().is_relative_to(root.resolve()):
            return set()
        return {c.laddr.port for c in process.connections(kind="tcp4")
                if c.status == psutil.CONN_LISTEN and c.laddr.ip in {"127.0.0.1", "0.0.0.0"}}
    except (OSError, psutil.Error):
        return set()


def _mumu_owned_ports(pids: set[int], root: Path, deadline: float) -> set[int]:
    """Read only the running MuMu processes and descendants of this installation."""
    import psutil

    owners = set(pids)
    for pid in sorted(pids):
        if monotonic() >= deadline:
            break
        try:
            owners.update(child.pid for child in psutil.Process(pid).children(recursive=True))
        except (OSError, psutil.Error):
            continue
    ports: set[int] = set()
    for pid in sorted(owners)[:32]:
        if monotonic() >= deadline:
            break
        ports.update(_owned_ports(pid, root))
    return ports


def complete_ld_serials(candidates: tuple[AdbDevice, ...]) -> tuple[AdbDevice, ...]:
    """Complete an official LD instance descriptor that has no connected serial.

    Use its own toolkit index, VM PID and installation evidence, not another
    manager query. Only an actual listener may turn the descriptor into TCP.
    """
    from maa.toolkit import AdbDevice

    result: list[AdbDevice] = []
    existing = {(d.adb_path, d.address) for d in candidates}
    for device in candidates:
        extras = device.config.get("extras", {})
        ld = extras.get("ld", {}) if isinstance(extras, dict) else {}
        if not device.name.endswith("LDPlayer") or not isinstance(ld, dict):
            result.append(device)
            continue
        index, pid, path = ld.get("index"), ld.get("pid"), ld.get("path")
        if (type(index) is not int or not 0 <= index < 1000 or type(pid) is not int or pid <= 0
                or not isinstance(path, str) or device.address != f"emulator-{5554 + 2 * index}"):
            result.append(device)
            continue
        root = Path(path)
        port = 5555 + 2 * index
        if (not root.is_absolute() or str(root).startswith("\\\\")
                or not device.adb_path.is_relative_to(root) or port not in _owned_ports(pid, root)):
            result.append(device)
            note("maa_compat_ld_serial", index=index, matched=False)
            continue
        address = f"127.0.0.1:{port}"
        if any(serial == address and tool != device.adb_path for tool, serial in existing):
            result.append(device)
            note("maa_compat_ld_serial", index=index, matched=False, reason="tool_conflict")
            continue
        if (device.adb_path, address) not in existing:
            result.append(AdbDevice(device.name, device.adb_path, address, device.screencap_methods,
                                    device.input_methods, device.config))
            existing.add((device.adb_path, address))
        note("maa_compat_ld_serial", index=index, matched=True, port=port)
    return tuple(result)


def _androws_tools() -> tuple[tuple[Path, Path], ...]:
    """Registry tool and installation root, only for the documented live port."""
    key = r"SOFTWARE\Tencent\Androws"
    result: list[tuple[Path, Path]] = []
    for value in _registry_string(key, "InstallPath"):
        root = Path(value)
        if not root.is_absolute() or str(root).startswith("\\\\"):
            continue
        for version in _registry_string(key + r"\Androws", "Version"):
            if re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,5}", version):
                adb = root / "Application" / version / "adb.exe"
                if adb.is_file():
                    result.append((adb.resolve(), root.resolve()))
    return tuple(dict.fromkeys(result))


def missing_candidates() -> tuple[AdbDevice, ...]:
    """Read explicit vendor evidence only; do not guess host-wide port numbers."""
    if sys.platform != "win32":
        return ()
    import psutil
    from maa.toolkit import AdbDevice

    started = monotonic()
    deadline = started + 6.0
    installations: dict[tuple[str, Path, Path], set[int]] = {}
    androws_tools: tuple[tuple[Path, Path], ...] | None = None
    try:
        for process in psutil.process_iter(["name"]):
            if monotonic() >= deadline:
                break
            name = (process.info.get("name") or "").casefold()
            if name.startswith("androws"):
                try:
                    exe = Path(process.exe()).resolve()
                    if androws_tools is None:
                        androws_tools = _androws_tools()
                    for adb, root in androws_tools:
                        if exe.is_relative_to(root):
                            installations.setdefault(("androws", adb, root), set()).add(process.pid)
                except (OSError, psutil.Error):
                    pass
                continue
            rule = _PATH_HINTS.get(name)
            if rule is None:
                continue
            family, hints = rule
            try:
                exe = Path(process.exe()).resolve()
                for hint in hints:
                    adb = (exe.parent / hint).resolve()
                    if adb.is_file() and not str(adb).startswith("\\\\"):
                        root = (exe.parent if family == 'blue' else adb.parent.parent
                                if family == 'mumu' and adb.parent.name.casefold() == 'nx_main' else adb.parent)
                        installations.setdefault((family, adb, root), set()).add(process.pid)
                        break
            except (OSError, psutil.Error):
                continue
    except (OSError, psutil.Error) as error:
        note("maa_compat_discovery_failed", exception_type=type(error).__name__)
        return ()
    results = []
    for (family, adb, root), pids in sorted(installations.items())[:8]:
        if monotonic() >= deadline:
            break
        ports: set[int] = set()
        if family == "mumu":
            manager = adb.parent / "MuMuManager.exe"
            if manager.is_file():
                ports = mumu_ports(
                    partial(_query, manager, deadline=deadline),
                    listener_ports=partial(_mumu_owned_ports, pids, root, deadline)
                    if adb.parent.name.casefold() == "nx_main" else None,
                    configured_ports=partial(_mumu_config_ports, root)
                    if adb.parent.name.casefold() == "nx_main" else None,
                )
        elif family == "blue":
            # Config may be stale; only match a running BlueStacks listener.
            reported = bluestacks_ports() - _BLUE_COMMON_PORTS
            for pid in pids:
                ports.update(reported & _owned_ports(pid, root))
        elif family == "androws":
            for pid in pids:
                if 5555 in _owned_ports(pid, root):
                    ports.add(5555)
        elif family == "ld":
            manager = adb.parent / "ldconsole.exe"
            if not manager.is_file():
                manager = adb.parent / "dnconsole.exe"
            if manager.is_file():
                for port, pid in ld_endpoints(_query(manager, ("list2",), deadline)):
                    if port in _owned_ports(pid, adb.parent):
                        ports.add(port)
        for port in sorted(ports - {5037}):
            results.append(AdbDevice(f"compat:{family}", adb, f"127.0.0.1:{port}", 0, 0, {}))
        note("maa_compat_vendor", family=family, candidates=len(ports - {5037}))
    note("maa_compat_discovery", count=len(results), duration_ms=round((monotonic()-started)*1000))
    unique: dict[str, AdbDevice] = {}
    for device in results:
        if device.address in unique and unique[device.address].adb_path != device.adb_path:
            note("maa_compat_endpoint_conflict", count=1)
            raise ProbeError("不同模拟器报告相同的本机 ADB 地址，无法确认连接目标。", "ENV-ADB-008")
        unique[device.address] = device
    return tuple(unique.values())
