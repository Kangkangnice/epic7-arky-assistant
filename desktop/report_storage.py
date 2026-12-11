"""Shared bounded publisher for automatically managed diagnostic archives."""

from contextlib import contextmanager
from pathlib import Path
import os
from tempfile import NamedTemporaryFile
from threading import RLock
from time import time
from typing import Iterator

DEFAULT_KEEP = 20
DEFAULT_MAX_AGE_DAYS = 30
DEFAULT_ARCHIVE_BYTES = 50_000_000
DEFAULT_TOTAL_BYTES = 1_000_000_000
_LOCK = RLock()


@contextmanager
def archive_lock(directory: Path) -> Iterator[None]:
    """Serialize publishers across threads and processes; OS releases locks on exit."""
    directory.mkdir(parents=True, exist_ok=True)
    with _LOCK, (directory / ".archive.lock").open("a+b") as stream:
        if stream.seek(0, os.SEEK_END) == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def publish_archive(
    destination: Path,
    data: bytes,
    *,
    keep: int = DEFAULT_KEEP,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    total_max_bytes: int = DEFAULT_TOTAL_BYTES,
    archive_max_bytes: int = DEFAULT_ARCHIVE_BYTES,
    legacy_directory: Path | None = None,
    replace_latest: bool = False,
) -> None:
    """Reserve actual ZIP bytes before writing, including older managed exports."""
    if min(keep, max_age_days, total_max_bytes, archive_max_bytes) <= 0:
        raise ValueError("诊断归档容量、数量及期限必须为正数")
    if len(data) > min(total_max_bytes, archive_max_bytes):
        raise OSError("诊断归档容量不足")
    directory = destination.parent
    with archive_lock(directory):
        for stale in directory.glob("*.report.tmp"):
            stale.unlink()
        candidates = set(directory.glob("E7-*.zip"))
        candidates.update(directory.glob("epic7-*-diagnostics-*.zip"))
        if legacy_directory is not None and legacy_directory != directory:
            candidates.update(legacy_directory.glob("epic7-*-diagnostics-*.zip"))
        if destination.exists():
            candidates.add(destination)
        retained = []
        cutoff = time() - max_age_days * 86400
        for path in candidates:
            if not path.is_file():
                continue
            stat = path.stat()
            if (path == destination or stat.st_mtime < cutoff
                    or stat.st_size > archive_max_bytes
                    or (replace_latest and path.name.startswith("E7-latest-"))):
                path.unlink()
            else:
                retained.append((stat.st_mtime_ns, path.name, path, stat.st_size))
        retained.sort()
        total = sum(item[3] for item in retained)
        while len(retained) + 1 > keep or total + len(data) > total_max_bytes:
            if not retained:
                raise OSError("诊断目录容量不足")
            _, _, path, size = retained.pop(0)
            path.unlink()
            total -= size
        with NamedTemporaryFile(dir=directory, suffix=".report.tmp", delete=False) as stream:
            staging = Path(stream.name)
        try:
            staging.write_bytes(data)
            staging.replace(destination)
        finally:
            staging.unlink(missing_ok=True)
