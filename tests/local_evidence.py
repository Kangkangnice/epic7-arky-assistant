"""Resolve optional, untracked real-client evidence without cross-checkout reads."""

from __future__ import annotations

import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ROOT_ENV = "EPIC7_LOCAL_EVIDENCE_ROOT"
REQUIRE_ENV = "EPIC7_REQUIRE_LOCAL_EVIDENCE"


def local_evidence_dir(*parts: str) -> Path:
    """Use the current checkout, or an explicitly configured evidence root.

    Relative overrides are rejected; the process working directory must not
    change the identity of a capture. Paths are relative to the package root.
    """
    configured = os.environ.get(ROOT_ENV)
    root = Path(configured).expanduser() if configured else ROOT
    if not root.is_absolute():
        raise ValueError(f"{ROOT_ENV} must be an absolute directory")
    if configured and not root.is_dir():
        raise FileNotFoundError(f"{ROOT_ENV} does not exist: {root}")
    for part in parts:
        if part in ("", ".", "..") or "/" in part or "\\" in part or ":" in part:
            raise ValueError(f"Invalid evidence path component: {part!r}")
    return root.joinpath(*parts)


def evidence_available(*paths: Path | None) -> bool:
    """Optional field captures may skip; required evidence must fail if absent."""
    missing = [str(path) if path is not None else "<unresolved capture>"
               for path in paths if path is None or not path.is_file()]
    if not missing:
        return True
    if os.environ.get(REQUIRE_ENV) == "1":
        raise FileNotFoundError("Required local evidence missing: " + ", ".join(missing))
    return False
