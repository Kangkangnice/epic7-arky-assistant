"""Read-only emulator detection with MaaFramework and ADB compatibility transports."""
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from time import perf_counter, sleep
from typing import Callable, TYPE_CHECKING

from .environment_trace import note

if TYPE_CHECKING:
    from adbutils import AdbClient, AdbDevice
    from maa.controller import AdbController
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


class DetectionRunner:
    """Connect verified Maa targets and keep all read-only probes on the selected ADB service."""

    def __init__(self, fallback: Callable[..., subprocess.CompletedProcess], port: int | None = None,
                 candidates: Candidates = ()):
        self.connected_boot: dict[str, str] = {}
        self._fallback = fallback
        self._port = port or 5037
        # Do not guess which service the existing CLI is using with custom env.
        self._disabled = port is None and any(os.environ.get(key) for key in (
            "ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT", "ANDROID_ADB_SERVER_HOST",
        ))
        self._maa = {(d.adb_path, d.address): d for d in candidates} if port is None and not self._disabled else {}
        self._native_shell = (sys.platform == "win32" and port is None and not self._disabled
                              and not os.environ.get("MAAFW_BINARY_PATH"))
        self._controllers: dict[tuple[Path, str], AdbController] = {}
        self._client: AdbClient | None = None
        self._devices: dict[str, AdbDevice | None] = {}

    def _maa_device(self, adb: Path, serial: str) -> MaaDevice | None:
        if device := self._maa.get((adb, serial)):
            return device
        # Another vendor may have reported the address. Keep its configuration
        # but use the one verified executable for the entire detection.
        other = next((d for d in self._maa.values() if d.address == serial), None)
        return replace(other, adb_path=adb) if other else None

    def __call__(self, adb: Path, args: list[str], *, timeout: float | None = None) -> subprocess.CompletedProcess:
        if len(args) == 2 and args[0] == "connect" and (device_info := self._maa_device(adb, args[1])):
            from .maa_discovery import connect
            try:
                connected, boot = connect(device_info)
            except subprocess.TimeoutExpired:
                note("maa_connection_failed", reason="timeout")
                raise
            except (OSError, ValueError, TypeError) as error:
                note("maa_connection_failed", exception_type=type(error).__name__)
                return self._fallback(adb, args)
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
            if self._native_shell:
                from .maa_discovery import read_only_controller
                key = (adb, args[1])
                try:
                    if key not in self._controllers:
                        info = self._maa_device(adb, args[1])
                        extras = info.config.get("extras", {}) if info else {}
                        self._controllers[key] = read_only_controller(adb, args[1], extras)
                    limit = min(timeout or 3.0, 3.0)
                    job = self._controllers[key].post_shell(command, max(1, int(limit * 1000)))
                    while perf_counter() - started < limit:
                        if job.done:
                            break
                        sleep(0.01)
                    else:
                        raise TimeoutError("Maa shell query timed out")
                    output = (job.get() or "").encode() if job.succeeded else b""
                    if output.strip():
                        note("adb_command_result", command=kind, transport="maafw",
                             duration_ms=round((perf_counter()-started)*1000), returncode=0,
                             stdout_bytes=len(output))
                        return subprocess.CompletedProcess(args, 0, output, b"")
                    # A failed or empty job lacks a separate stderr and exit code. Only
                    # replay an allowlisted read to distinguish absence from failure.
                    note("adb_detection_transport", transport="maa_read_failed", command=kind)
                except (ImportError, OSError, RuntimeError, ValueError) as error:
                    self._native_shell = False
                    note("adb_detection_transport", transport="maa_unavailable", exception_type=type(error).__name__)
                started = perf_counter()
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
                # Only idempotent reads may fall back to the original CLI. Disable
                # the socket path for the rest of this detection on transport failure.
                self._disabled = True
                note("adb_detection_transport", transport="cli_fallback", exception_type=type(error).__name__,
                     duration_ms=round((perf_counter()-started)*1000))
        if timeout is not None:
            return self._fallback(adb, args, timeout=timeout)
        return self._fallback(adb, args)
