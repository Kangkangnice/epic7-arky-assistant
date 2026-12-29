"""MaaToolkit auto-discovery in a bounded subprocess, without game input."""
from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter

from .adb_connection import is_loopback_serial
from .adb_detection_transport import _existing_client
from .emulator_rules import discovery_executable_names
from .environment_trace import note

Candidates = tuple[tuple[Path, int], ...]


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
    rows = [(str(d.adb_path), d.address) for d in Toolkit.find_adb_devices()]
    print("\nARKY_MAA=" + json.dumps(rows), flush=True)
    return 0


def scan() -> Candidates:
    started = perf_counter()
    command = [sys.executable]
    if not getattr(sys, "frozen", False):
        command.append(str(Path(__file__).resolve().parents[1] / "packaging" / "entry.py"))
    command.append("--maa-find")
    env = os.environ.copy()
    env.pop("MAAFW_BINARY_PATH", None)
    try:
        result = subprocess.run(command, env=env, capture_output=True, timeout=10,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            note("maa_discovery_failed", returncode=result.returncode)
            return ()
        payload = next((line[9:] for line in result.stdout.splitlines() if line.startswith(b"ARKY_MAA=")), b"")
        rows = json.loads(payload)
        if not isinstance(rows, list):
            raise ValueError("invalid Maa discovery result")
        candidates: dict[tuple[Path, int], None] = {}
        rejected: Counter[str] = Counter()
        duplicates = 0
        for row in rows:
            if (not isinstance(row, list) or len(row) != 2
                    or not all(isinstance(value, str) for value in row)):
                rejected["invalid_row"] += 1
                continue
            path, address = row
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
            if is_loopback_serial(address):
                port = int(address.split(":")[1])
            elif match := re.fullmatch(r"emulator-([0-9]{1,5})", address):
                port = int(match[1]) + 1
            else:
                rejected["unsupported_address"] += 1
                continue
            if not 1 <= port <= 65535 or port == 5037:
                rejected["invalid_port"] += 1
                continue
            candidate = (adb.resolve(), port)
            if candidate in candidates:
                duplicates += 1
            candidates[candidate] = None
        note("maa_discovery", raw_count=len(rows), count=len(candidates),
             duplicates=duplicates, rejected=dict(rejected),
             duration_ms=round((perf_counter() - started) * 1000))
        return tuple(candidates)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError) as error:
        note("maa_discovery_failed", exception_type=type(error).__name__)
        return ()


def auto_candidates() -> Candidates | None:
    # Global discovery can issue adb connect. Leave explicit servers and any
    # existing devices (including authorization prompts) to the current service.
    if sys.platform != "win32" or any(os.environ.get(key) for key in (
        "ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT", "ANDROID_ADB_SERVER_HOST",
    )):
        return None
    try:
        if list(_existing_client(5037).list()):
            note("maa_discovery_skipped", reason="existing_devices")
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
