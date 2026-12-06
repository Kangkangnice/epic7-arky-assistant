"""Guard independent representation calibration and fail-closed reporting."""
import json

import pytest

from auto_game_unified.core import matcher
from auto_game_unified.core.visual_evidence import VisualKind
from auto_game_unified.tools import vision_category_probe as probe


def _row(split, route, expected, score, native=False, proposed=False):
    return {"split": split, "route": route, "expected": expected,
            "smooth_score": score, "native_truth": native, "proposed_truth": proposed}


def test_threshold_uses_calibration_only_not_held_out_scores():
    rows = [
        _row("calibration", "one", True, 0.93),
        _row("calibration", "two", True, 0.95),
        _row("calibration", "one", False, 0.60),
        _row("calibration", "two", False, 0.75),
    ]
    first = probe.fit_threshold(rows)
    assert first["reason"] == "calibration_separated"
    assert first["proposed_threshold"] == (0.93 + 0.75) / 2
    rows += [_row("holdout", "other", False, 0.99), _row("holdout", "other", True, 0.10)]
    assert probe.fit_threshold(rows) == first


def test_overlap_or_missing_negative_route_cannot_propose_threshold():
    rows = [_row("calibration", "one", True, 0.80),
            _row("calibration", "two", True, 0.85),
            _row("calibration", "one", False, 0.90)]
    assert probe.fit_threshold(rows)["proposed_threshold"] is None
    rows.append(_row("calibration", "two", False, 0.60))
    assert probe.fit_threshold(rows)["reason"] == "overlapping_scores"


def test_unknown_and_false_hit_do_not_count_as_holdout_success():
    rows = [
        _row("holdout", "other", True, 0.95, proposed=True),
        _row("holdout", "other", False, 0.20, proposed=False),
        _row("holdout", "other", False, 0.99, proposed=True),
        _row("holdout", "other", True, 0.99, proposed=None),
    ]
    result = probe.summarize(rows, 0.90)
    assert result["holdout"]["new_false_hits"] == 1
    assert result["holdout"]["proposed"]["UNKNOWN_POSITIVE"] == 1
    assert not result["candidate_classification_pass"]
    assert not result["production_approved"]
    assert probe.scan_truth(matcher.CandidateScan(None, rejection="invalid_response"), 0.90) is None


def test_category_manifest_has_independent_declared_labels_and_real_files():
    cases = probe._read_cases(probe.MANIFEST)
    root = probe.ROOT / "games" / "epic7" / "templates"
    assert {c["route"] for c in cases if c["split"] == "holdout"} == {"tower", "world_boss"}
    assert not ({c["route"] for c in cases if c["split"] == "holdout"}
                & {c["route"] for c in cases if c["split"] == "calibration"})
    for case in cases:
        assert (probe.ROOT / "tests" / "fixtures" / case["frame"]).is_file()
        profile = probe._profile(case["route"], root)
        for name, expected in case["atoms"].items():
            atom = profile.atom(name)
            assert type(expected) is bool
            assert atom.visual_kind in (VisualKind.TEXT, VisualKind.COMPOSITE)
            assert atom.cardinality == "single"
            assert not atom.alt_template_paths
            assert probe._LITERAL_LABELS[(case["route"], name)].strip()

def test_corroboration_unknown_is_not_negative_or_production_approval():
    rows = [
        {**_row("holdout", "route", False, 0.78), "ocr_attempted": True,
         "corroborated_truth": None},
        {**_row("holdout", "route", True, 0.95), "ocr_attempted": True,
         "corroborated_truth": True},
    ]
    report = probe.summarize_corroboration(rows)
    assert report["summary"]["holdout"]["counts"] == {"UNKNOWN_NEGATIVE": 1, "TP": 1}
    assert report["summary"]["holdout"]["ocr_attempts"] == 2
    assert report["summary"]["holdout"]["ocr_accepted"] == 1
    assert not report["production_approved"]


def test_transfer_route_scores_are_reported_separately_and_never_fit():
    calibration = [_row("calibration", route, expected, score)
                   for route in ("one", "two") for expected, score in ((True, 0.95), (False, 0.65))]
    extra = [_row("transfer", "three", False, 0.99, proposed=True)]
    assert probe.fit_threshold(calibration + extra) == probe.fit_threshold(calibration)
    summary = probe.summarize(calibration + extra, 0.80)
    assert summary["transfer"]["proposed"] == {"FP": 1}
    assert summary["holdout"]["cases"] == 0
    assert not summary["candidate_classification_pass"]

def test_transfer_manifest_cannot_reuse_an_old_holdout_route(tmp_path):
    case = next(c for c in probe._read_cases(probe.MANIFEST) if c["split"] == "holdout")
    manifest = tmp_path / "transfer.json"
    manifest.write_text(json.dumps({"schema": 1, "cases": [case]}), encoding="utf-8")
    with pytest.raises(ValueError, match="separate from all previous routes"):
        probe.evaluate(probe.MANIFEST, transfer_manifest=manifest)
