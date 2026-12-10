import json
import subprocess

from auto_game_unified.core import build_identity as identity


def test_clean_build_has_unique_identity_and_exact_commit(tmp_path):
    exe = tmp_path / "ArkyAssistant.exe"
    exe.write_bytes(b"exe")
    source = ("a" * 40, True)
    first = identity.make_build_identity("0.1.4", source, source, exe)
    second = identity.make_build_identity("0.1.4", source, source, exe)
    assert first["source_commit"] == "a" * 40
    assert first["build_id"] != second["build_id"]
    (tmp_path / identity.BUILD_IDENTITY_NAME).write_text(json.dumps(first), encoding="utf-8")
    assert identity.read_build_identity(exe, "0.1.4") == first
    assert identity.read_build_identity(exe, "0.1.5")["source_state"] == "unknown"


def test_unverified_build_never_claims_commit(tmp_path):
    exe = tmp_path / "ArkyAssistant.exe"
    exe.write_bytes(b"exe")
    for before, after in [(("a" * 40, False), ("a" * 40, False)),
                          (("a" * 40, True), ("b" * 40, True)),
                          ((None, None), (None, None))]:
        result = identity.make_build_identity("0.1.4", before, after, exe)
        assert result["source_commit"] is None
        assert result["source_state"] == "unverified"


def test_missing_and_invalid_identity_are_unknown(tmp_path):
    exe = tmp_path / "ArkyAssistant.exe"
    exe.write_bytes(b"exe")
    path = tmp_path / identity.BUILD_IDENTITY_NAME
    expected = identity.unknown_identity("0.1.4")
    assert identity.read_build_identity(exe, "0.1.4") == expected
    for raw in (b"{", b"[]", b"\xff", b" " * 5000):
        path.write_bytes(raw)
        assert identity.read_build_identity(exe, "0.1.4") == expected


def test_git_failure_is_unknown(tmp_path, monkeypatch):
    def failed(*args, **kwargs):
        raise subprocess.TimeoutExpired("git", 10)
    monkeypatch.setattr(identity.subprocess, "run", failed)
    assert identity.source_snapshot(tmp_path) == (None, None)


def test_identity_is_bound_to_executable(tmp_path):
    exe = tmp_path / "ArkyAssistant.exe"
    exe.write_bytes(b"build-a")
    source = ("a" * 40, True)
    expected = identity.write_build_identity(exe, "0.1.4", source, source)
    assert identity.read_build_identity(exe, "0.1.4") == expected
    exe.write_bytes(b"build-b")
    assert identity.read_build_identity(exe, "0.1.4") == identity.unknown_identity("0.1.4")
