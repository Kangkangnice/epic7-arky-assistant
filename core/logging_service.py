"""Shared text log formatting, bounded storage and write-failure reporting."""

from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import Callable

DEFAULT_LOG_BYTES = 5 * 1024 * 1024
DEFAULT_LOG_BACKUPS = 4
PREFLIGHT_LOG_BYTES = 256 * 1024
PREFLIGHT_LOG_BACKUPS = 1


def format_log_line(message: str) -> str:
    return f"{datetime.now():%Y-%m-%d %H:%M:%S} {message}"


def append_log(
    path: Path, text: str, *, max_bytes: int, backups: int, binary: bool = False,
) -> None:
    """Append a complete record or batch, rotating before the write.

    Binary mode preserves the environment log's LF format.
    An oversized single record is retained intact.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = text.encode("utf-8")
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
    if binary:
        with path.open("ab") as stream:
            stream.write(payload)
    else:
        with path.open("a", encoding="utf-8") as stream:
            stream.write(text)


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
