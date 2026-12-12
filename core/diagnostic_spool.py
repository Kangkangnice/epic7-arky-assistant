"""Shared bounded ZIP spool for managed runtime sessions."""

from contextlib import contextmanager
from pathlib import Path
import os
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from time import time
from typing import Iterator

SPOOL_DIRECTORY = "diagnostic_sessions"
SESSION_PREFIX = "session-"
STAGING_SUFFIX = ".incident.tmp"
SPOOL_MAX_BYTES = 50_000_000
_MAX_AGE_SECONDS = 30 * 86400
_LOCK = Lock()


def create_session(root: Path) -> TemporaryDirectory[str]:
    directory = root / SPOOL_DIRECTORY
    directory.mkdir(parents=True, exist_ok=True)
    return TemporaryDirectory(dir=directory, prefix=SESSION_PREFIX)


@contextmanager
def _spool_lock(root: Path) -> Iterator[None]:
    with _LOCK, (root / ".spool.lock").open("a+b") as stream:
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


@contextmanager
def spool_capacity(destination: Path, local_limit: int) -> Iterator[int]:
    """Reserve the shared budget through the entire serialization and write.

    The route's own limit still applies. Never borrow capacity by deleting
    another current session's evidence. Expired managed ZIPs and interrupted
    staging writes may be reclaimed. Unmanaged/test directories retain their
    local limit; user exports are not part of the spool.
    """
    session = destination.parent
    root = session.parent
    if root.name != SPOOL_DIRECTORY or not session.name.startswith(SESSION_PREFIX):
        yield local_limit
        return
    with _spool_lock(root):
        used = 0
        cutoff = time() - _MAX_AGE_SECONDS
        for directory in root.glob(SESSION_PREFIX + "*"):
            if not directory.is_dir() or directory.is_symlink():
                continue
            for path in directory.iterdir():
                if path.is_symlink() or not path.is_file():
                    continue
                if path.name.endswith(STAGING_SUFFIX):
                    # Every managed writer holds this lock while staging.
                    path.unlink(missing_ok=True)
                    continue
                if path.suffix != ".zip" or path == destination:
                    continue
                try:
                    stat = path.stat()
                except FileNotFoundError:
                    # Normal session cleanup can remove a completed archive.
                    continue
                if directory != session and stat.st_mtime < cutoff:
                    path.unlink(missing_ok=True)
                    continue
                used += stat.st_size
        yield min(local_limit, max(0, SPOOL_MAX_BYTES - used))
