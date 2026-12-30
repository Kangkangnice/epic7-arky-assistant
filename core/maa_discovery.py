"""Bounded MaaToolkit discovery and read-only AdbController connection probes."""
from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryFile
from time import perf_counter
from typing import TYPE_CHECKING

from .adb_connection import is_loopback_serial
from .adb_detection_transport import BOOT_QUERY, _existing_client, maa_shell_command, maa_shell_result
from .emulator_rules import discovery_executable_names
from .environment_trace import device_alias, note

if TYPE_CHECKING:
    from maa.toolkit import AdbDevice

Candidates = tuple["AdbDevice", ...]


def is_discovery_serial(address: str) -> bool:
    """Canonical local emulator serials accepted by the discovery boundary."""
    if is_loopback_serial(address):
        port = int(address.split(":")[1])
        return port != 5037 and address == f"127.0.0.1:{port}"
    return re.fullmatch(r"emulator-[0-9]{1,5}", address) is not None


def verify_installation() -> str:
    from maa.library import Library
    from maa.toolkit import Toolkit

    version = Library.version()
    if version != "v6.0.0":
        raise RuntimeError("MaaFramework 版本不匹配")
    Toolkit._set_api_properties()
    if Library.framework_libpath is None or not (Library.framework_libpath.parent / "MaaAdbControlUnit.dll").is_file():
        raise RuntimeError("缺少 MaaFramework ADB 组件")
    return version


def run_finder() -> int:
    """Emit only local discovery data to the parent. Native stdout is not a log."""
    from maa.toolkit import Toolkit

    verify_installation()
    rows = [(str(d.adb_path), d.address, d.name, d.screencap_methods, d.input_methods, d.config)
            for d in Toolkit.find_adb_devices()]
    print("\nARKY_MAA=" + json.dumps(rows), flush=True)
    return 0


def read_only_controller(adb: Path, address: str, extras: dict):
    from maa.controller import AdbController
    from maa.define import LoggingLevelEnum
    from maa.tasker import Tasker

    verify_installation()
    if not Tasker.set_stdout_level(LoggingLevelEnum.Off) or not Tasker.set_log_dir(""):
        raise RuntimeError("无法关闭原生诊断日志")
    return AdbController(adb, address, screencap_methods=0, input_methods=0, config={
        "extras": extras,
        "command": {"KillServer": ["{ADB}", "version"],
                    "UUID": ["{ADB}", "-s", "{ADB_SERIAL}", "get-serialno"]},
    })


def run_connector() -> int:
    """Only the parent selects a verified TCP endpoint. No capture or input helpers."""
    from .emulator_adb import _boot_identity_digest

    path, address, extras = json.load(sys.stdin)
    adb = Path(path)
    if (not adb.is_absolute() or str(adb).startswith("\\\\") or adb.name.casefold() not in discovery_executable_names("")
            or not is_loopback_serial(address) or int(address.split(":")[1]) == 5037):
        raise ValueError("invalid local endpoint")
    controller = read_only_controller(adb, address, extras)
    connected = controller.post_connection().wait().succeeded
    boot = ""
    if connected:
        job = controller.post_shell(maa_shell_command(BOOT_QUERY), 3000).wait()
        if job.succeeded and (result := maa_shell_result([], job.get() or "")) is not None:
            boot = _boot_identity_digest(result)
    print("\nARKY_MAA=" + json.dumps([connected, boot]), flush=True)
    return 0


def _invoke(mode: str, timeout: float, data: bytes | None = None) -> subprocess.CompletedProcess:
    command = [sys.executable]
    if not getattr(sys, "frozen", False):
        command.append(str(Path(__file__).resolve().parents[1] / "packaging" / "entry.py"))
    env = os.environ.copy()
    env.pop("MAAFW_BINARY_PATH", None)
    # A long-lived ADB process can inherit a pipe. Waiting for EOF on Windows
    # would then outlive even subprocess.run's timeout after killing the finder.
    with TemporaryFile() as output:
        result = subprocess.run([*command, mode], env=env, input=data, stdout=output,
                                stderr=subprocess.DEVNULL, timeout=timeout,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        output.seek(0)
        result.stdout = next((line[9:] for line in output if line.startswith(b"ARKY_MAA=")), b"")
        return result


def connect(device: AdbDevice, *, timeout: float = 20.0) -> tuple[bool, str]:
    return connect_endpoint(device.adb_path, device.address, extras=device.config.get("extras", {}), timeout=timeout)


def connect_endpoint(adb: Path, address: str, *, extras: dict | None = None,
                     timeout: float = 20.0) -> tuple[bool, str]:
    """Use Maa's controller also for an explicit compatibility-proven endpoint."""
    started = perf_counter()
    request = json.dumps([str(adb), address, extras or {}]).encode()
    result = _invoke("--maa-connect", min(20.0, timeout), request)
    response = json.loads(result.stdout)
    if not isinstance(response, list) or len(response) != 2:
        raise ValueError("invalid Maa connection result")
    connected, boot = response
    if result.returncode or type(connected) is not bool or not isinstance(boot, str) or (
        boot and not re.fullmatch("[a-f0-9]{64}", boot)
    ):
        raise ValueError("invalid Maa connection result")
    note("maa_connection", device=device_alias(address), connected=connected,
         boot_available=bool(boot), duration_ms=round((perf_counter() - started) * 1000))
    return connected, boot


def scan() -> Candidates:
    started = perf_counter()
    try:
        result = _invoke("--maa-find", 10)
        if result.returncode:
            note("maa_discovery_failed", returncode=result.returncode)
            return ()
        rows = json.loads(result.stdout)
        if not isinstance(rows, list):
            raise ValueError("invalid Maa discovery result")
        from maa.toolkit import AdbDevice

        candidates: dict[tuple[Path, str], AdbDevice] = {}
        rejected: Counter[str] = Counter()
        duplicates = 0
        for row in rows:
            if (not isinstance(row, list) or len(row) != 6
                    or not all(isinstance(value, str) for value in row[:3])
                    or not all(type(value) is int and value >= 0 for value in row[3:5])
                    or not isinstance(row[5], dict)):
                rejected["invalid_row"] += 1
                continue
            path, address, name, caps, inputs, config = row
            adb = Path(path)
            if not adb.is_absolute() or str(adb).startswith("\\\\"):
                rejected["non_local_path"] += 1
                continue
            if adb.name.casefold() not in discovery_executable_names(""):
                rejected["executable_name"] += 1
                continue
            if not adb.is_file():
                rejected["missing_executable"] += 1
                continue
            if not is_discovery_serial(address):
                rejected["invalid_port" if is_loopback_serial(address) else "unsupported_address"] += 1
                continue
            key = (adb.resolve(), address)
            if key in candidates:
                duplicates += 1
                continue
            candidates[key] = AdbDevice(name, key[0], address, caps, inputs, config)
        note("maa_discovery", raw_count=len(rows), count=len(candidates),
             duplicates=duplicates, rejected=dict(rejected),
             duration_ms=round((perf_counter() - started) * 1000))
        return tuple(candidates.values())
    except (ImportError, OSError, subprocess.SubprocessError, ValueError, TypeError) as error:
        note("maa_discovery_failed", exception_type=type(error).__name__)
        return ()


def active_server_protocol(port: int | None = None) -> int | None:
    """Read a live local server's wire version without launching an executable."""
    if sys.platform != "win32" or (port is None and any(os.environ.get(key) for key in (
        "ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT", "ANDROID_ADB_SERVER_HOST",
    ))):
        return None
    try:
        version = _existing_client(port or 5037).server_version()
        note("adb_server_protocol", version=version)
        return version
    except ConnectionRefusedError:
        return None
    except Exception as error:
        note("adb_server_protocol_unavailable", exception_type=type(error).__name__)
        return None


def auto_candidates() -> Candidates | None:
    # Global discovery can issue adb connect. Leave explicit servers and any
    # existing devices (including authorization prompts) to the current service.
    if sys.platform != "win32" or any(os.environ.get(key) for key in (
        "ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT", "ANDROID_ADB_SERVER_HOST",
    )):
        return None
    try:
        devices = _existing_client(5037).list()
        # Toolkit may invoke another vendor's adb binary, which can replace an
        # incompatible active server even if that server currently has no devices.
        note("maa_discovery_skipped", reason="existing_devices" if devices else "existing_empty_server")
        return None
    except ConnectionRefusedError:
        pass
    except TimeoutError:
        # Windows may time out before reporting a refused loopback connection.
        import psutil
        try:
            if any(c.status == psutil.CONN_LISTEN and c.laddr.port == 5037
                   for c in psutil.net_connections(kind="tcp")):
                return None
        except (psutil.Error, OSError):
            return None
    except Exception as error:
        note("maa_discovery_skipped", exception_type=type(error).__name__)
        return None
    return scan()
