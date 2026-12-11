"""Shared text log formatting, bounded storage and write-failure reporting."""

from contextlib import contextmanager
from datetime import datetime
import os
import re
import sys
from enum import Enum
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from time import time
from typing import Callable, Iterator

DEFAULT_LOG_BYTES = 5 * 1024 * 1024
DEFAULT_LOG_BACKUPS = 4
PREFLIGHT_LOG_BYTES = 256 * 1024
PREFLIGHT_LOG_BACKUPS = 1
MANAGED_LOG_BYTES = 100_000_000
MANAGED_LOG_AGE_DAYS = 7
_MANAGED_LOG = re.compile(r"(?:epic7_[\w-]+|desktop_worker|desktop_preflight)\.log(?:\.\d+)?$")
_DIRECTORY_LOCK = Lock()
_MANAGED_TRACE = re.compile(r"environment-(?:pc|emulator)-(?:latest|failure)\.json$")
_TRACE_STAGING = ".environment.tmp"


@contextmanager
def _managed_log_lock(directory: Path) -> Iterator[None]:
    with _DIRECTORY_LOCK, (directory / ".logs.lock").open("a+b") as stream:
        if stream.seek(0, os.SEEK_END) == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            stream.seek(0)
            if sys.platform == "win32":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _reserve_managed_logs(path: Path, size: int) -> None:
    """Retain the newest records under one directory-wide actual-byte budget."""
    if size > MANAGED_LOG_BYTES:
        raise OSError("单条运行日志超过总容量限制")
    cutoff = time() - MANAGED_LOG_AGE_DAYS * 86400
    candidates = []
    for item in path.parent.iterdir():
        if item.is_symlink() or not item.is_file():
            continue
        if item.name.endswith(_TRACE_STAGING):
            item.unlink()
            continue
        if not (_MANAGED_LOG.fullmatch(item.name) or _MANAGED_TRACE.fullmatch(item.name)):
            continue
        stat = item.stat()
        if stat.st_mtime < cutoff:
            item.unlink()
            continue
        candidates.append((item == path, stat.st_mtime_ns, item.name, item, stat.st_size))
    total = sum(item[4] for item in candidates)
    for _, _, _, item, length in sorted(candidates):
        if total + size <= MANAGED_LOG_BYTES:
            break
        item.unlink()
        total -= length



class LogLevel(Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


def format_log_line(message: str, *, level: LogLevel = LogLevel.INFO) -> str:
    prefix = "" if level is LogLevel.INFO else f"[{level.value}] "
    return f"{datetime.now():%Y-%m-%d %H:%M:%S} {prefix}{message}"


def log_parts(path: Path, *, backups: int) -> list[Path]:
    """Existing log files in current-to-oldest order."""
    return [candidate for candidate in
            (path, *(Path(f"{path}.{index}") for index in range(1, backups + 1)))
            if candidate.is_file()]


def write_environment_snapshot(path: Path, data: bytes) -> None:
    """Environment JSON and staging bytes share the runtime log budget."""
    if not _MANAGED_TRACE.fullmatch(path.name):
        raise ValueError("unsupported environment snapshot")
    path.parent.mkdir(parents=True, exist_ok=True)
    with _managed_log_lock(path.parent):
        _reserve_managed_logs(path, len(data))
        with NamedTemporaryFile(dir=path.parent, suffix=_TRACE_STAGING, delete=False) as stream:
            staging = Path(stream.name)
        try:
            staging.write_bytes(data)
            staging.replace(path)
        finally:
            staging.unlink(missing_ok=True)


def append_log(
    path: Path, text: str, *, max_bytes: int, backups: int, binary: bool = False,
) -> None:
    """Append a complete record or batch, rotating before the write.

    Binary mode preserves the environment log's LF format.
    An oversized single record is retained intact.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # Explicit newline conversion makes capacity accounting match actual bytes.
    payload = (text if binary else text.replace("\n", os.linesep)).encode("utf-8")
    if path.parent.name == "runtime_logs" and _MANAGED_LOG.fullmatch(path.name):
        with _managed_log_lock(path.parent):
            _reserve_managed_logs(path, len(payload))
            _append_bytes(path, payload, max_bytes, backups)
    else:
        _append_bytes(path, payload, max_bytes, backups)


def _append_bytes(path: Path, payload: bytes, max_bytes: int, backups: int) -> None:
    if path.exists() and path.stat().st_size + len(payload) > max_bytes:
        if backups > 0:
            oldest = Path(f"{path}.{backups}")
            if oldest.exists():
                oldest.unlink()
            for index in range(backups - 1, 0, -1):
                source = Path(f"{path}.{index}")
                if source.exists():
                    source.replace(Path(f"{path}.{index + 1}"))
            path.replace(Path(f"{path}.1"))
        else:
            path.unlink()
    with path.open("ab") as stream:
        stream.write(payload)


class LogWriter:
    """Per-file writer; callers retain ownership of output and file selection."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._failed = False

    def write(
        self,
        path: Path,
        text: str,
        *,
        max_bytes: int,
        backups: int,
        on_failure: Callable[[OSError], None],
        on_recovery: Callable[[], None],
    ) -> None:
        with self._lock:
            try:
                append_log(path, text, max_bytes=max_bytes, backups=backups)
            except OSError as error:
                if not self._failed:
                    self._failed = True
                    on_failure(error)
            else:
                if self._failed:
                    self._failed = False
                    on_recovery()
