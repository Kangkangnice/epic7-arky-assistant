"""Read-only inventory of tracked images and possible source references.

Run from a clean checkout: python tools/audit_assets.py > asset-audit.json
A missing static reference is not proof of non-use: dynamic loaders, test
parameterization, manifests and external evidence links need human review.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import subprocess

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif", ".ico", ".svg"}
TEXT_SUFFIXES = {".py", ".md", ".json", ".yaml", ".yml", ".toml", ".spec", ".iss", ".mjs", ".txt", ".ps1"}
TOKEN = re.compile(r"[\w.-]+")
DYNAMIC = re.compile(r"\b(?:glob|rglob|iterdir|listdir|scandir|import_module)\s*\(|\{[^}]+\}\.png")


def asset_category(path: str) -> str:
    for prefix, category in (
        ("games/epic7/templates/", "runtime_template"),
        ("tests/fixtures/", "replay_fixture"),
        ("docs/manual_review/", "manual_evidence"),
        ("desktop_qt/", "qt_asset"),
        ("desktop/", "desktop_asset"),
    ):
        if path.startswith(prefix):
            return category
    return "other"


def tracked_paths(root: Path) -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True,
    )
    return sorted(set(result.stdout.decode("utf-8").rstrip("\0").split("\0")) - {""})


def reference_candidates(root: Path, paths: list[str], images: list[str]):
    """Find possible consumers without decoding or reading image payloads."""
    tokens = {token for p in images for token in (Path(p).name, Path(p).stem)}
    references = defaultdict(set)
    dynamic_sources = set()
    missing = []
    for path in sorted(set(paths) - set(images)):
        if Path(path).suffix.lower() not in TEXT_SUFFIXES:
            continue
        file = root / path
        if not file.is_file():
            missing.append(path)
            continue
        try:
            content = file.read_text(encoding="utf-8")
        except UnicodeError:
            missing.append(path)
            continue
        for token in set(TOKEN.findall(content)) & tokens:
            references[token].add(path)
        if DYNAMIC.search(content):
            dynamic_sources.add(path)

    return references, dynamic_sources, missing


def inventory(root: Path, paths: list[str]) -> dict:
    """Inventory working-tree bytes of tracked paths; never modify resources."""
    images = sorted(p for p in paths if Path(p).suffix.lower() in IMAGE_SUFFIXES)
    references, dynamic_sources, missing = reference_candidates(root, paths, images)

    assets = []
    hashes = defaultdict(list)
    totals = defaultdict(lambda: {"count": 0, "bytes": 0})
    fixture_totals = defaultdict(lambda: {"count": 0, "bytes": 0})
    byte_sizes = {}
    for path in images:
        file = root / path
        if not file.is_file():
            missing.append(path)
            continue
        data = file.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        category = asset_category(path)
        filename_refs = references[Path(path).name]
        stem_refs = references[Path(path).stem] - filename_refs
        hashes[digest].append(path)
        totals[category]["count"] += 1
        totals[category]["bytes"] += len(data)
        byte_sizes[digest] = len(data)
        if category == "replay_fixture":
            group = str(Path(path).parent.as_posix())
            fixture_totals[group]["count"] += 1
            fixture_totals[group]["bytes"] += len(data)
        assets.append({
            "path": path, "category": category, "bytes": len(data), "sha256": digest,
            "filename_candidates": sorted(filename_refs),
            "stem_candidates": sorted(stem_refs),
            "review_status": "reference_candidate" if filename_refs or stem_refs else "unresolved",
        })

    duplicate_groups = [
        {"sha256": digest, "paths": names,
         "bytes_per_copy": byte_sizes[digest],
         "redundant_worktree_bytes": byte_sizes[digest] * (len(names) - 1)}
        for digest, names in sorted(hashes.items()) if len(names) > 1
    ]
    return {
        "policy": "Candidates only; unresolved does not mean unused. No deletion authorized.",
        "totals": dict(sorted(totals.items())),
        "fixture_directory_totals": dict(sorted(fixture_totals.items())),
        "duplicate_groups": duplicate_groups,
        "dynamic_source_candidates": sorted(dynamic_sources),
        "unreadable_or_missing": sorted(missing),
        "assets": assets,
    }


def indexed_fixture_duplicates(root: Path) -> dict[str, list[str]]:
    """Find byte-identical tracked images involving fixtures using Git index blob IDs."""
    result = subprocess.run(
        ["git", "ls-files", "--stage", "-z"], cwd=root, check=True, capture_output=True,
    )
    groups = defaultdict(list)
    for record in result.stdout.decode("utf-8").split("\0"):
        if not record:
            continue
        metadata, path = record.split("\t", 1)
        mode, digest, stage = metadata.split()
        if stage != "0":
            raise ValueError(f"Unmerged index entry: {path}")
        if mode in {"100644", "100755"} and Path(path).suffix.lower() in IMAGE_SUFFIXES:
            groups[digest].append(path)
    return {
        digest: sorted(paths) for digest, paths in sorted(groups.items())
        if len(paths) > 1 and any(p.startswith("tests/fixtures/") for p in paths)
    }


def unexpected_fixture_duplicates(actual: dict, allowed: dict) -> dict:
    """Allow removal of known copies, never a new digest or a new duplicate path."""
    return {
        digest: paths for digest, paths in actual.items()
        if not set(paths).issubset(allowed.get(digest, []))
    }


def check_fixture_duplicates(root: Path) -> dict:
    allowed = json.loads(
        (root / "tests" / "fixtures" / "duplicate_image_allowlist.json").read_text(
            encoding="utf-8"
        )
    )
    return unexpected_fixture_duplicates(indexed_fixture_duplicates(root), allowed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--check-fixture-duplicates", action="store_true",
                        help="Fail on new byte-identical indexed fixture copies")
    args = parser.parse_args()
    root = args.root.resolve()
    if args.check_fixture_duplicates:
        unexpected = check_fixture_duplicates(root)
        print(json.dumps(unexpected, ensure_ascii=True, indent=2))
        return int(bool(unexpected))
    report = inventory(root, tracked_paths(root))
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return int(bool(report["unreadable_or_missing"]))


if __name__ == "__main__":
    raise SystemExit(main())
