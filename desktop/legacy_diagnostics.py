"""Migrate only recognized runtime-generated historical image evidence."""

from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import re
from time import time
from typing import Iterable
from uuid import uuid4
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED

from auto_game_unified.desktop.diagnostics import _redact_trace
from auto_game_unified.desktop.report import _account_names, _redact, _redact_json
from auto_game_unified.desktop.report_storage import (
    DEFAULT_ARCHIVE_BYTES, DEFAULT_MAX_AGE_DAYS, publish_archive,
)

_DIAGNOSTIC = re.compile(r"\d{8}_\d{6}_\d{6}_.+\.png$")
_EXIT = re.compile(r"\d{8}_\d{6}_\d{6}_[\w-]+_exit_-?\d+\.png$")
_SAMPLE = re.compile(r"(?:list|episode|battle)_[\w-]+\.png$")
_EVIDENCE_FILES = ("evidence.json", "screen.png", "source.png", "target.png")


def _generated_paths(root: Path, modes: Iterable[str]) -> list[Path]:
    directory = root / "runtime_diagnostics"
    if directory.is_symlink() or not directory.is_dir():
        return []
    paths = []
    for mode in modes:
        route = directory / f"epic7_{mode}"
        if route.is_symlink() or not route.is_dir():
            continue
        for child in route.iterdir():
            if child.is_symlink():
                continue
            if child.is_file() and (child.name == "current.png"
                                   or child.name == "last_failure.zip"
                                   or _DIAGNOSTIC.fullmatch(child.name)):
                paths.append(child)
            elif child.is_dir() and _DIAGNOSTIC.fullmatch(child.name + ".png"):
                paths.extend(child / name for name in _EVIDENCE_FILES
                             if (child / name).is_file() and not (child / name).is_symlink())
            elif child.is_dir() and child.name == "theater_samples" and mode == "moonlight_theater":
                paths.extend(item for item in child.iterdir() if item.is_file()
                             and not item.is_symlink() and _SAMPLE.fullmatch(item.name))
    worker = directory / "desktop_worker"
    if worker.is_dir() and not worker.is_symlink():
        paths.extend(item for item in worker.iterdir() if item.is_file()
                     and not item.is_symlink() and _EXIT.fullmatch(item.name))
    return paths


def _safe_json(data: bytes, home: Path, account: tuple[str, ...]) -> bytes:
    value = json.loads(data)
    return json.dumps(_redact_json(_redact_trace(value, home), home, account),
                      ensure_ascii=False).encode("utf-8")


def _safe_legacy_entry(path: Path, data: bytes) -> bytes:
    """Do not publish raw historical logs or account fields in a shareable ZIP."""
    home = Path.home()
    if path.suffix == ".json":
        try:
            return _safe_json(data, home, _account_names())
        except (ValueError, UnicodeError, RecursionError) as error:
            raise OSError("旧诊断 JSON 无法安全归档") from error
    if path.suffix != ".zip":
        return data
    try:
        with ZipFile(BytesIO(data)) as old:
            members = old.infolist()
            if sum(item.file_size for item in members) > DEFAULT_ARCHIVE_BYTES * 2:
                raise OSError("旧故障 ZIP 解压体积超限")
            metadata = json.loads(old.read("incident.json"))
            if not isinstance(metadata, dict):
                raise ValueError("invalid incident metadata")
            worker = metadata.pop("worker_account", "")
            account = _account_names(worker if isinstance(worker, str) else "")
            with BytesIO() as buffer:
                with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as new:
                    for item in members:
                        name = item.filename
                        if item.is_dir():
                            continue
                        # Only the known incident schema is eligible for migration.
                        if (name.startswith("/") or ".." in Path(name).parts or "\\" in name
                                or name not in {"incident.json"} and not name.startswith(
                                    ("frames/", "evidence/", "operations/", "logs/", "samples/")
                                )):
                            raise ValueError("unknown incident member")
                        content = old.read(item)
                        if name == "incident.json":
                            content = json.dumps(_redact_json(_redact_trace(metadata, home), home, account),
                                                 ensure_ascii=False).encode("utf-8")
                        elif name.endswith(".json"):
                            content = _safe_json(content, home, account)
                        elif name.startswith("logs/"):
                            content = _redact(content.decode("utf-8", errors="replace"),
                                              home, account).encode("utf-8")
                        elif not name.endswith((".png", ".jpg", ".jpeg")):
                            raise ValueError("unknown incident member type")
                        new.writestr(name, content)
                return buffer.getvalue()
    except (BadZipFile, ValueError, KeyError, UnicodeError, RecursionError, RuntimeError) as error:
        raise OSError("旧故障 ZIP 无法安全归档") from error


def migrate_legacy_diagnostics(root: Path, modes: Iterable[str]) -> tuple[int, int]:
    """Archive the newest retained files, then remove only unchanged originals.

    The migration report is historical, never the current run's evidence.
    Older files and capacity-omitted files follow the same retention policy.
    A failed archive write leaves the originals intact.
    """
    candidates = []
    for path in _generated_paths(root, modes):
        try:
            stat = path.stat()
        except FileNotFoundError:
            continue
        candidates.append((stat.st_mtime_ns, path, stat.st_size))
    if not candidates:
        return 0, 0
    candidates.sort(reverse=True)
    cutoff = time() - DEFAULT_MAX_AGE_DAYS * 86400
    entries: dict[str, bytes] = {}
    omitted = []
    retained_size = 0
    for stamp, path, size in candidates:
        name = path.relative_to(root / "runtime_diagnostics").as_posix()
        if stamp / 1e9 < cutoff:
            omitted.append({"path": name, "reason": "expired"})
        elif retained_size + size > DEFAULT_ARCHIVE_BYTES - 1_000_000:
            omitted.append({"path": name, "reason": "archive_capacity"})
        else:
            try:
                data = path.read_bytes()
            except FileNotFoundError:
                continue
            if len(data) != size:
                raise OSError("旧诊断文件迁移期间发生变化")
            data = _safe_legacy_entry(path, data)
            if retained_size + len(data) > DEFAULT_ARCHIVE_BYTES - 1_000_000:
                omitted.append({"path": name, "reason": "archive_capacity"})
                continue
            entries[name] = data
            retained_size += len(data)
    while True:
        with BytesIO() as buffer:
            with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
                for name, data in entries.items():
                    archive.writestr("legacy/" + name, data, compress_type=ZIP_STORED)
                archive.writestr("metadata.json", json.dumps({
                    "report_kind": "legacy_migration",
                    "note": "历史诊断文件归档；不代表本次运行现场。",
                    "files": list(entries),
                    "omitted_entries": omitted,
                }, ensure_ascii=False))
            data = buffer.getvalue()
        if len(data) <= DEFAULT_ARCHIVE_BYTES:
            break
        if not entries:
            raise OSError("旧诊断迁移清单超过归档容量")
        name = next(reversed(entries))
        del entries[name]
        omitted.append({"path": name, "reason": "archive_capacity"})
    destination = root / "reports" / f"E7-legacy-{datetime.now():%Y%m%d-%H%M}-{uuid4().hex[:8]}.zip"
    publish_archive(destination, data, legacy_directory=root / "diagnostics")
    removed = 0
    for stamp, path, size in candidates:
        try:
            current = path.stat()
            if (current.st_mtime_ns, current.st_size) == (stamp, size):
                path.unlink()
                removed += 1
        except FileNotFoundError:
            continue
    return removed, len(omitted)
