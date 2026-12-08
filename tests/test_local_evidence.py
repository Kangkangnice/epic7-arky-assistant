"""Local capture paths must be portable, explicit and fail closed when required."""

from pathlib import Path

import pytest

from auto_game_unified.tests import local_evidence


def test_default_evidence_is_bound_to_the_current_checkout(tmp_path, monkeypatch):
    monkeypatch.delenv(local_evidence.ROOT_ENV, raising=False)
    monkeypatch.chdir(tmp_path)
    assert local_evidence.local_evidence_dir("runtime_diagnostics", "route") == (
        local_evidence.ROOT / "runtime_diagnostics" / "route"
    )


def test_explicit_evidence_root_does_not_fall_back(tmp_path, monkeypatch):
    monkeypatch.setenv(local_evidence.ROOT_ENV, str(tmp_path))
    monkeypatch.delenv(local_evidence.REQUIRE_ENV, raising=False)
    capture = local_evidence.local_evidence_dir("runtime_logs", "collection") / "scene.png"
    assert capture == tmp_path / "runtime_logs" / "collection" / "scene.png"
    assert not local_evidence.evidence_available(capture)
    capture.parent.mkdir(parents=True)
    capture.write_bytes(b"sample")
    assert local_evidence.evidence_available(capture)


def test_required_evidence_cannot_be_skipped(tmp_path, monkeypatch):
    monkeypatch.setenv(local_evidence.REQUIRE_ENV, "1")
    with pytest.raises(FileNotFoundError, match="missing"):
        local_evidence.evidence_available(tmp_path / "missing.png")
    with pytest.raises(FileNotFoundError, match="unresolved"):
        local_evidence.evidence_available(None)


def test_invalid_override_and_path_components_are_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv(local_evidence.ROOT_ENV, "relative")
    with pytest.raises(ValueError, match="absolute"):
        local_evidence.local_evidence_dir("runtime_logs")
    monkeypatch.setenv(local_evidence.ROOT_ENV, str(tmp_path / "missing"))
    with pytest.raises(FileNotFoundError):
        local_evidence.local_evidence_dir("runtime_logs")
    monkeypatch.setenv(local_evidence.ROOT_ENV, str(tmp_path))
    with pytest.raises(ValueError, match="component"):
        local_evidence.local_evidence_dir("..")


def test_no_test_opens_the_original_developer_checkout():
    # Restrict to the real hardcoded source path, not sample error messages
    # used to exercise diagnostic text formatting.
    import ast

    root = Path(__file__).resolve().parent
    violations = []
    for source in root.glob("test_*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8-sig"), filename=str(source))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Name) or node.func.id != "Path":
                continue
            for arg in node.args:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    text = arg.value.replace(chr(92), "/").casefold()
                    if text.startswith("d:/ai/codex/auto_game/"):
                        violations.append(f"{source.name}:{node.lineno}")
    assert not violations, violations
