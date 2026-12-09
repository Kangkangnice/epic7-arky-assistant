import json
import subprocess

from auto_game_unified.core import build_identity as identity


def test_clean_build_has_unique_identity_and_exact_commit(tmp_path):
    source = ("a" * 40, True)
    first = identity.make_build_identity("0.1.4", source, source)
    second = identity.make_build_identity("0.1.4", source, source)
    assert first["source_commit"] == "a" * 40
    assert first["build_id"] != second["build_id"]
    (tmp_path / identity.BUILD_IDENTITY_NAME).write_text(json.dumps(first), encoding="utf-8")
    assert identity.read_build_identity(tmp_path, "0.1.4") == first
    assert identity.read_build_identity(tmp_path, "0.1.5")["source_state"] == "unknown"


def test_unverified_build_never_claims_commit():
    for before, after in [(("a" * 40, False), ("a" * 40, False)),
                          (("a" * 40, True), ("b" * 40, True)),
                          ((None, None), (None, None))]:
        result = identity.make_build_identity("0.1.4", before, after)
        assert result["source_commit"] is None
        assert result["source_state"] == "unverified"


def test_missing_and_invalid_identity_are_unknown(tmp_path):
    path = tmp_path / identity.BUILD_IDENTITY_NAME
    expected = identity.unknown_identity("0.1.4")
    assert identity.read_build_identity(tmp_path, "0.1.4") == expected
    for raw in (b"{", b"[]", b"\xff", b" " * 5000):
        path.write_bytes(raw)
        assert identity.read_build_identity(tmp_path, "0.1.4") == expected


def test_git_failure_is_unknown(tmp_path, monkeypatch):
    def failed(*args, **kwargs):
        raise subprocess.TimeoutExpired("git", 10)
    monkeypatch.setattr(identity.subprocess, "run", failed)
    assert identity.source_snapshot(tmp_path) == (None, None)
