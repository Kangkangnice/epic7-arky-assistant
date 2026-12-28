"""An old ADB server without transport IDs can pin one raw stream until EOF."""
from __future__ import annotations

import os
import re
import subprocess
from threading import Lock
from time import monotonic
from uuid import uuid4

from . import adb_detection_transport
from .environment_trace import ProbeError, note


class BoundAdbStream:
    """One exec session for guarded frame/input pairs. No reconnect or replay."""

    def __init__(self, serial: str, port: int | None):
        if port is None and any(os.environ.get(key) for key in (
            "ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT", "ANDROID_ADB_SERVER_HOST",
        )):
            raise ProbeError("自定义 ADB 服务未提供连接会话编号。", "ENV-ADB-009")
        try:
            client = adb_detection_transport._existing_client(port or 5037)
            version = client.server_version()
            if not 31 <= version < 41:
                raise RuntimeError("unexpected server version")
            connection = client.device(serial=serial).open_transport(timeout=3)
            try:
                connection.send_command("exec:sh")
                connection.check_okay()
            except Exception:
                connection.close()
                raise
        except Exception as error:
            note("adb_stream_unavailable", exception_type=type(error).__name__)
            raise ProbeError("无法建立持续的模拟器连接会话。", "ENV-ADB-009") from None
        self._connection = connection
        self._lock = Lock()
        # Local-only identity. Positive IDs are reserved for server transports.
        self.identity = -uuid4().int
        note("adb_stream_bound", version=version)

    def close(self) -> None:
        self._connection.close()

    def run(self, command: str, timeout: float) -> subprocess.CompletedProcess:
        if not self._lock.acquire(blocking=False):
            raise RuntimeError("模拟器连接正在执行其他操作")
        try:
            if self._connection.closed:
                raise ProbeError("模拟器连接会话已断开，请重新检测。", "ENV-ADB-008")
            # A subshell confines exec/exit to one request. Commands cannot
            # consume the next request. Keep screenshot bytes byte-for-byte.
            marker = "ARKY_DONE_" + uuid4().hex
            request = f"( {command} ) </dev/null; printf '\\n{marker}:%s\\n' \"$?\"\n"
            sock = self._connection.conn
            deadline = monotonic() + timeout
            sock.settimeout(timeout)
            sock.sendall(request.encode("utf-8"))
            buffer = bytearray()
            while len(buffer) <= 16 * 1024 * 1024:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError
                sock.settimeout(remaining)
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buffer.extend(chunk)
                if buffer.endswith(b"\n"):
                    match = re.search(rb"\n" + marker.encode() + rb":([0-9]{1,3})\n\Z", buffer[-64:])
                    if match:
                        return subprocess.CompletedProcess([], int(match[1]), bytes(buffer[:-len(match[0])]), b"")
            raise ConnectionError
        except OSError as error:
            self.close()
            note("adb_stream_lost", exception_type=type(error).__name__)
            raise ProbeError("模拟器连接回执不完整，已停止，请重新检测。", "ENV-ADB-008") from None
        finally:
            self._lock.release()
