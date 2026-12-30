"""MaaFramework connection and standard ADB read-only queries."""
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
from pathlib import Path
from time import perf_counter
from typing import Callable, TYPE_CHECKING

from .environment_trace import note

if TYPE_CHECKING:
    from adbutils import AdbClient, AdbDevice
    from maa.toolkit import AdbDevice as MaaDevice
    from .maa_discovery import Candidates

# Match only the explicitly supported read-only queries. Mutating commands and
# binary capture always use the original transport.
FOREGROUND_QUERY = "dumpsys activity activities | grep -E 'mResumedActivity|topResumedActivity|ResumedActivity:'"
BOOT_QUERY = "cat /proc/sys/kernel/random/boot_id"
CONFIRMED_MARKER = "ARKY_DISCOVERY_"
ADBUTILS_VERSION = "2.12.0"
_PACKAGE = r"[A-Za-z0-9_.]+"


def confirmed_alias_query(package: str) -> str:
    if not re.fullmatch(_PACKAGE, package):
        raise ValueError("invalid package")
    return (f"echo {CONFIRMED_MARKER}BOOT && {BOOT_QUERY} && "
            f"echo {CONFIRMED_MARKER}FOCUS && ({FOREGROUND_QUERY}) && "
            f"echo {CONFIRMED_MARKER}PID && pidof {package} && "
            f"echo {CONFIRMED_MARKER}END")


def _read_only_shell(args: list[str]) -> str | None:
    if len(args) < 4 or args[0] != "-s" or args[2] != "shell":
        return None
    command = " ".join(args[3:])
    if command in (BOOT_QUERY, FOREGROUND_QUERY, "wm density") or re.fullmatch(r"pidof " + _PACKAGE, command):
        return command
    match = re.search(r"&& pidof (" + _PACKAGE + r") && echo ARKY_DISCOVERY_END$", command)
    if match and command == confirmed_alias_query(match[1]):
        return command
    return None


def maa_shell_command(command: str) -> str:
    """Preserve device stderr and return code across Maa's stdout-only API.

    Only callers which have already validated the read-only command use this.
    The shell captures stderr in a variable and leaves stdout on fd 3. No file
    is written on the device, and the final printf supplies a complete receipt.
    """
    return (
        '{ arky_err=$( ( ' + command + ' ) 2>&1 1>&3 ); arky_rc=$?; '
        'printf "\\nARKY_READ_STATUS=%d\\n%s" "$arky_rc" "$arky_err" >&3; } 3>&1'
    )


def maa_shell_result(args: list[str], output: str) -> subprocess.CompletedProcess | None:
    data = output.encode()
    if data.count(b"\nARKY_READ_STATUS=") != 1:
        return None
    match = re.search(rb"\r?\nARKY_READ_STATUS=([0-9]{1,3})\r?\n", data)
    if match is None or int(match[1]) > 255:
        return None
    return subprocess.CompletedProcess(args, int(match[1]), data[:match.start()], data[match.end():])


def verify_adbutils_installation() -> str:
    from adbutils import AdbConnection, __version__

    if __version__ != ADBUTILS_VERSION or not callable(getattr(AdbConnection, "_safe_connect", None)):
        raise RuntimeError("不支持的 adbutils 运行库版本")
    return __version__


def _existing_client(port: int) -> AdbClient:
    # The pinned library's default connection retries by starting an adb server.
    # Override only that hook: no alternate executable and no implicit server
    # startup/restart. All ADB framing and shell protocol remain in adbutils.
    from adbutils import AdbClient, AdbConnection

    verify_adbutils_installation()

    class ExistingConnection(AdbConnection):
        def __init__(self, host: str, port: int):
            self.endpoint = (host, port)
            super().__init__(host, port)

        def _safe_connect(self):
            return socket.create_connection(self.endpoint, timeout=0.25)

    class ExistingClient(AdbClient):
        _version = None

        def server_version(self):
            if self._version is None:
                self._version = super().server_version()
            return self._version

        def make_connection(self, timeout=None):
            connection = ExistingConnection(self.host, self.port)
            connection.conn.settimeout(min(timeout or 3.0, 3.0))
            return connection

    return ExistingClient(host="127.0.0.1", port=port)


def _is_adb_timeout(error: Exception) -> bool:
    if isinstance(error, TimeoutError):
        return True
    try:
        from adbutils.errors import AdbTimeout
    except ImportError:
        return False
    return isinstance(error, AdbTimeout)


class DetectionRunner:
    """Connect verified Maa targets and keep all read-only probes on the selected ADB service."""

    def __init__(self, cli: Callable[..., subprocess.CompletedProcess], port: int | None = None,
                 candidates: Candidates = (), *, existing_service: bool = False):
        self.connected_boot: dict[str, str] = {}
        self._cli = cli
        self._port = port or 5037
        # Do not guess which service the existing CLI is using with custom env.
        self._disabled = port is None and any(os.environ.get(key) for key in (
            "ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT", "ANDROID_ADB_SERVER_HOST",
        ))
        self._maa = {(d.adb_path, d.address): d for d in candidates} if port is None and not self._disabled else {}
        self._native_connect = sys.platform == "win32" and port is None and not self._disabled
        self._existing_service = existing_service and not self._disabled
        self._client: AdbClient | None = None
        self._devices: dict[str, AdbDevice | None] = {}

    def _maa_device(self, adb: Path, serial: str) -> MaaDevice | None:
        # A device's vendor configuration belongs to its own verified tool.
        # Another vendor may use the selected shared service via generic Maa.
        return self._maa.get((adb, serial))

    def __call__(self, adb: Path, args: list[str], *, timeout: float | None = None) -> subprocess.CompletedProcess:
        if args == ["devices"] and self._existing_service:
            started = perf_counter()
            try:
                if self._client is None:
                    self._client = _existing_client(self._port)
                data = "".join(f"{d.serial}\t{d.state}\n" for d in self._client.list()).encode()
                note("adb_command_result", command="devices", transport="adbutils",
                     returncode=0, stdout_bytes=len(data), stderr_bytes=0,
                     duration_ms=round((perf_counter()-started)*1000))
                return subprocess.CompletedProcess(args, 0, data, b"")
            except Exception as error:
                note("adb_detection_transport", transport="adbutils_failed", command="devices",
                     exception_type=type(error).__name__)
                if _is_adb_timeout(error):
                    raise subprocess.TimeoutExpired(args, min(timeout or 3.0, 3.0)) from error
                raise OSError("ADB device list query failed") from error
        from .maa_discovery import connect, connect_endpoint, is_discovery_serial
        device_info = self._maa_device(adb, args[1]) if len(args) == 2 and args[0] == "connect" else None
        if len(args) == 2 and args[0] == "connect" and (device_info is not None or (
            self._native_connect and adb.is_file() and is_discovery_serial(args[1]) and ":" in args[1]
        )):
            try:
                limit = timeout if timeout is not None else 20.0
                connected, boot = (connect(device_info, timeout=limit) if device_info is not None
                                   else connect_endpoint(adb, args[1], timeout=limit))
            except subprocess.TimeoutExpired:
                note("maa_connection_failed", reason="timeout")
                raise
            except (OSError, ValueError, TypeError, RuntimeError) as error:
                note("maa_connection_failed", exception_type=type(error).__name__)
                raise OSError("Maa connection component failed") from error
            if connected and boot:
                self.connected_boot[args[1]] = boot
            return subprocess.CompletedProcess(args, 0 if connected else 1, b"", b"")
        command = _read_only_shell(args)
        started = perf_counter()
        if command is not None and not self._disabled and adb.is_file():
            kind = ("shell confirmed alias" if command.startswith("echo " + CONFIRMED_MARKER)
                    else "shell foreground activity" if command == FOREGROUND_QUERY
                    else "shell boot identity" if command == BOOT_QUERY
                    else "shell pidof" if command.startswith("pidof ") else "shell wm density")
            try:
                if self._client is None:
                    self._client = _existing_client(self._port)
                if args[1] not in self._devices:
                    device = self._client.device(serial=args[1])
                    # v1 combines stderr with stdout, unlike the CLI contract.
                    self._devices[args[1]] = device if "shell_v2" in device.get_features().split(",") else None
                device = self._devices[args[1]]
                if device is not None:
                    result = device.shell2(command, timeout=min(timeout or 3.0, 3.0), encoding=None, v2=True)
                    note("adb_command_result", command=kind, transport="adbutils",
                         duration_ms=round((perf_counter()-started)*1000), returncode=result.returncode,
                         stdout_bytes=len(result.stdout or b""), stderr_bytes=len(result.stderr or b""))
                    return subprocess.CompletedProcess(args, result.returncode, result.stdout, result.stderr)
            except Exception as error:
                if _is_adb_timeout(error):
                    note("adb_detection_transport", transport="adbutils_failed", reason="timeout")
                    raise subprocess.TimeoutExpired(args, min(timeout or 3.0, 3.0)) from error
                note("adb_detection_transport", transport="adbutils_failed", exception_type=type(error).__name__,
                     duration_ms=round((perf_counter()-started)*1000))
                raise OSError("ADB shell query failed") from error
            # A device without shell_v2 is an explicitly negotiated capability,
            # so the original matching ADB CLI is selected before any query.
            note("adb_detection_transport", transport="cli", reason="shell_v2_unsupported")
        if timeout is not None:
            return self._cli(adb, args, timeout=timeout)
        return self._cli(adb, args)
