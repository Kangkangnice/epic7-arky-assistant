import json

import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.tools.vision_live_shadow import LocalShadow, run_observed


def test_local_shadow_keeps_original_actions_and_exit_code(tmp_path):
    rng = np.random.default_rng(73)
    template = rng.integers(0, 256, (12, 16, 3), dtype=np.uint8)
    frame = rng.integers(0, 256, (60, 90, 3), dtype=np.uint8)
    frame[3:15, 5:21] = template
    frame[35:47, 60:76] = template
    args = ("control", frame, template, 0.95)
    original = matcher.best_match_with_fallback(*args)
    assert original is not None
    seen = []

    def route(cli_args):
        seen.append(cli_args)
        assert matcher.best_match_with_fallback(*args) == original
        assert matcher.best_match_with_fallback(*args) == original
        matcher.best_match_with_fallback("different", frame, template, 0.95)
        matcher.find_template(frame, template, 0.95)
        matcher.find_all_templates(frame, template, 0.95, min_gap=20)
        return 2

    output = tmp_path / "local"
    assert run_observed(route, ["--mode", "arena"], output, limit=2) == 2
    assert seen == [["--mode", "arena"]]
    report = json.loads((output / "vision-shadow.json").read_text(encoding="utf-8"))
    assert report["exit_code"] == 2
    assert report["counts"]["legacy_only"] == 2
    assert report["counts"]["duplicate"] == 1
    assert report["entry_coverage"]["api_counts"] == {
        "best_match_with_fallback": 3, "find_template": 1, "find_all_templates": 1,
    }
    assert len(report["frames"]) == 1
    assert (output / report["frames"][0]).is_file()


def test_local_shadow_preserves_business_exception(tmp_path):
    def route(_args):
        raise RuntimeError("business failure")

    output = tmp_path / "failure"
    with pytest.raises(RuntimeError, match="business failure"):
        run_observed(route, ["--mode", "arena"], output)
    report = json.loads((output / "vision-shadow.json").read_text(encoding="utf-8"))
    assert report["exception_type"] == "RuntimeError"
    assert report["exit_code"] is None


def test_local_observer_error_does_not_replace_result(tmp_path, monkeypatch):
    observer = LocalShadow(tmp_path)
    def fail(*_args):
        raise OSError("diagnostic failure")
    monkeypatch.setattr(observer.journal, "observe", fail)
    image = np.zeros((20, 30, 3), dtype=np.uint8)
    observer("x", image, image, 0.9, None, None, "raw", None)
    assert observer.extra_counts["observer_errors"] == 1


def test_invalid_budget_or_existing_directory_never_runs_route(tmp_path):
    def route(_args):
        pytest.fail("route must not start")

    with pytest.raises(ValueError):
        run_observed(route, [], tmp_path / "bad", limit=0)
    with pytest.raises(FileExistsError):
        run_observed(route, [], tmp_path)
