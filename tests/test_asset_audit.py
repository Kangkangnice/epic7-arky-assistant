from pathlib import Path
import subprocess

from auto_game_unified.tools.audit_assets import (
    check_fixture_duplicates,
    indexed_fixture_duplicates,
    inventory,
    unexpected_fixture_duplicates,
)


def test_fixture_inventory_reports_directory_and_worktree_duplicate_bytes(tmp_path):
    fixture = "tests/fixtures/route/frame.png"
    evidence = "docs/manual_review/frame.png"
    for name in (fixture, evidence):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"identical")
    report = inventory(tmp_path, [fixture, evidence])
    assert report["fixture_directory_totals"] == {
        "tests/fixtures/route": {"count": 1, "bytes": 9}
    }
    assert report["duplicate_groups"][0]["redundant_worktree_bytes"] == 9


def test_indexed_duplicate_guard_rejects_new_paths_and_digests(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    fixture = "tests/fixtures/route/frame.png"
    evidence = "docs/manual_review/frame.png"
    extra = "tests/fixtures/other/extra.png"
    for name in (fixture, evidence, extra):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"identical")
    subprocess.run(["git", "add", "--", fixture, evidence], cwd=tmp_path, check=True)
    allowed = indexed_fixture_duplicates(tmp_path)
    assert len(allowed) == 1
    assert next(iter(allowed.values())) == sorted([fixture, evidence])
    assert not unexpected_fixture_duplicates(allowed, allowed)
    subprocess.run(["git", "add", "--", extra], cwd=tmp_path, check=True)
    actual = indexed_fixture_duplicates(tmp_path)
    assert unexpected_fixture_duplicates(actual, allowed) == actual
    assert unexpected_fixture_duplicates(actual, {}) == actual
    assert not unexpected_fixture_duplicates({}, allowed)


def test_repository_has_no_new_indexed_fixture_duplicates():
    root = Path(__file__).resolve().parents[1]
    assert not check_fixture_duplicates(root)
