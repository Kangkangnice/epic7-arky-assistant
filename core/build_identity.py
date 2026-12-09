"""Build provenance for packaged executables; never infer an old build from current HEAD."""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

BUILD_IDENTITY_NAME = "build_identity.json"
_SCHEMA = 1
_SHA = re.compile(r"[0-9a-f]{40}")
_BUILD_ID = re.compile(r"[0-9a-f]{32}")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_MAX_BYTES = 4096


def source_snapshot(repo: Path) -> tuple[str | None, bool | None]:
    """Return the observed commit and cleanliness, or unknown if Git is unavailable."""
    try:
        def git(*args: str) -> str:
            return subprocess.run(
                ["git", *args], cwd=repo, check=True, capture_output=True,
                text=True, encoding="utf-8", timeout=10,
            ).stdout.strip()

        if Path(git("rev-parse", "--show-toplevel")).resolve() != repo.resolve():
            return None, None
        commit = git("rev-parse", "HEAD")
        if not _SHA.fullmatch(commit):
            return None, None
        clean = not git("status", "--porcelain", "--untracked-files=all")
        if git("rev-parse", "HEAD") != commit:
            return None, None
        return commit, clean
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None, None


def _executable_digest(executable: Path) -> str:
    with executable.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def make_build_identity(version: str, before: tuple, after: tuple, executable: Path) -> dict:
    """Describe this build, without claiming a clean commit when source changed."""
    commit, clean = before
    exact = (isinstance(commit, str) and _SHA.fullmatch(commit)
             and clean is True and after == before)
    return {
        "schema_version": _SCHEMA,
        "product_version": version,
        "build_id": uuid4().hex,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "executable_sha256": _executable_digest(executable),
        "source_commit": commit if exact else None,
        "source_state": "clean" if exact else "unverified",
    }


def unknown_identity(version: str) -> dict:
    return {
        "schema_version": _SCHEMA,
        "product_version": version,
        "build_id": None,
        "built_at": None,
        "executable_sha256": None,
        "source_commit": None,
        "source_state": "unknown",
    }


def read_build_identity(executable: Path, version: str) -> dict:
    """Read a build's own sidecar; missing, malformed or mismatched data is unknown."""
    try:
        with (executable.parent / BUILD_IDENTITY_NAME).open("rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            return unknown_identity(version)
        data = json.loads(raw)
        if not isinstance(data, dict):
            return unknown_identity(version)
        if data.get("schema_version") != _SCHEMA or data.get("product_version") != version:
            return unknown_identity(version)
        build_id = data.get("build_id")
        built_at = data.get("built_at")
        commit = data.get("source_commit")
        state = data.get("source_state")
        digest = data.get("executable_sha256")
        if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            return unknown_identity(version)
        if not isinstance(build_id, str) or not _BUILD_ID.fullmatch(build_id):
            return unknown_identity(version)
        if not isinstance(built_at, str) or datetime.fromisoformat(built_at).utcoffset() is None:
            return unknown_identity(version)
        if state == "clean":
            if not isinstance(commit, str) or not _SHA.fullmatch(commit):
                return unknown_identity(version)
        elif state != "unverified" or commit is not None:
            return unknown_identity(version)
        if _executable_digest(executable) != digest:
            return unknown_identity(version)
        return {key: data[key] for key in unknown_identity(version)}
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return unknown_identity(version)


def write_build_identity(executable: Path, version: str, before: tuple, after: tuple) -> dict:
    identity = make_build_identity(version, before, after, executable)
    (executable.parent / BUILD_IDENTITY_NAME).write_text(
        json.dumps(identity, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    return identity


@lru_cache(maxsize=1)
def _frozen_identity(executable: Path, version: str) -> dict:
    return read_build_identity(executable, version)


def current_build_identity(version: str) -> dict:
    """Read the frozen executable's identity; source execution is not a build."""
    if not getattr(sys, "frozen", False):
        return unknown_identity(version)
    return dict(_frozen_identity(Path(sys.executable), version))
