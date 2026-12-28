from pathlib import Path

import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.core.vision_policy import geometry_candidate
from auto_game_unified.core.vision_session import Anchor, ViewportProfile, calibrate


def _scene(scale):
    rng = np.random.default_rng(12)
    template = rng.integers(0, 256, (45, 67, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (120, 220, 3), dtype=np.uint8)
    resized = cv2.resize(template, (round(67 * scale), round(45 * scale)),
                         interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
    h, w = resized.shape[:2]
    screen[20:20 + h, 25:25 + w] = resized
    return screen, Anchor(template, (0, 0, 220, 120), 0.95, (220, 120))


def test_geometry_preserves_native_hot_path():
    screen, anchor = _scene(1.0)
    result = geometry_candidate(screen, anchor)
    assert result.reason == "native_hit"
    assert result.candidate == result.native
    assert len(result.attempts) == 1


def test_geometry_requires_calibration_except_explicit_offline_trial():
    screen, anchor = _scene(0.97)
    rejected = geometry_candidate(screen, anchor)
    assert rejected.reason == "uncalibrated" and rejected.candidate is None
    trial = geometry_candidate(screen, anchor, bounded_trial=True)
    assert trial.reason == "geometry_hit" and not trial.calibrated
    assert trial.candidate is not None and trial.candidate.scale == 0.97
    profile = ViewportProfile((220, 120), 0.97, (0.97, 0.98), 2, (220, 120))
    measured = geometry_candidate(screen, anchor, profile)
    assert measured.calibrated and measured.candidate == trial.candidate


def test_geometry_fallback_rejects_two_distinct_above_threshold_targets():
    screen, anchor = _scene(0.97)
    screen[68:112, 125:190] = screen[20:64, 25:90]
    result = geometry_candidate(screen, anchor, bounded_trial=True)
    assert result.candidate is None and result.reason == "multiple_peaks"


def test_experimental_dispatch_is_explicit_and_restores_after_failure():
    screen, anchor = _scene(1.0)
    args = ("unchanged", screen, anchor.template, anchor.threshold, anchor.region, anchor.reference_size)
    before = matcher.best_match_with_fallback(*args)
    with pytest.raises(RuntimeError):
        with matcher.experimental_match_policy(lambda *_args: None):
            assert matcher.best_match_with_fallback(*args) is None
            raise RuntimeError("trial ended")
    assert matcher.best_match_with_fallback(*args) == before

def test_measured_geometry_does_not_promote_a_single_anchor_peak():
    screen, anchor = _scene(0.97)
    profile = ViewportProfile(
        (220, 120), 1.0, (1.0, 0.99), 2, (220, 120),
        anchor_scales=(1.0, 1.0), anchor_peak_scales=(1.0, 0.97),
        common_scales=(1.0,),
    )
    result = geometry_candidate(screen, anchor, profile)
    assert result.calibrated
    assert result.candidate is None
    assert {scale for scale, _ in result.attempts} == {1.0}
    # The same image is recoverable in an explicitly uncalibrated offline trial.
    trial = geometry_candidate(screen, anchor, bounded_trial=True)
    assert trial.candidate is not None and trial.candidate.scale == 0.97

def test_calibrated_trial_invalidates_on_network_popup_count_change():
    from auto_game_unified.core.vision_session import vision_execution
    from auto_game_unified.tools.vision_policy_replay import Trial

    screen, anchor = _scene(0.97)
    profile = ViewportProfile(
        (220, 120), 0.97, (0.97,), 2, (220, 120),
        anchor_scales=(0.97, 0.97), common_scales=(0.97,),
    )
    trial = Trial(bounded=False)

    def hit():
        return trial.match("control", screen, anchor.template, anchor.threshold,
                           anchor.region, anchor.reference_size, anchor.mode)

    with vision_execution("pc") as tracker:
        tracker.note_capture(screen, 0)
        before = hit()
        assert before is None or before.score < anchor.threshold
        assert tracker.observe_page("lobby", screen, lambda _screen: profile)
        measured = hit()
        assert measured is not None and measured.scale == 0.97
        assert measured.score >= anchor.threshold
        assert hit() == measured
        tracker.note_capture(screen, 1)
        after = hit()
        assert after == before
    counts = trial.report()["profile_counts"]
    assert counts["measured_calls"] == 2
    assert counts["unmeasured_calls"] == 2
    assert counts["measured_native_misses"] == 1
    assert counts["measured_geometry_hits"] == 1
    assert counts["tracker:network_popup_count_changed"] == 1

def test_trial_records_actual_fixture_and_candidate_not_inferred_label():
    from auto_game_unified.tools.vision_policy_replay import Trial

    screen, anchor = _scene(0.97)
    trial = Trial(bounded=True, max_details=1)
    trial.register_fixture("recorded", "frame_a", screen)
    original = screen.copy()
    args = (screen, anchor.template, anchor.threshold, anchor.region,
            anchor.reference_size, anchor.mode)
    result = trial.match("not_whitelisted", *args)
    assert result is not None and result.scale == 0.97
    report = trial.report()
    detail = report["difference_details"][0]
    assert detail["status"] == "trial_only"
    assert detail["fixture_origins"] == ["recorded/frame_a.png"]
    assert detail["native"]["score"] < anchor.threshold
    assert detail["candidate"]["score"] >= anchor.threshold
    assert detail["roi"] == anchor.region
    assert detail["profile"] is None
    assert len(detail["frame_sha256"]) == 64
    assert np.array_equal(screen, original)
    assert trial.match("not_whitelisted", *args) == result
    assert len(trial.report()["difference_details"]) == 1
    trial.match("second_not_whitelisted", *args)
    assert trial.report()["detail_budget_skipped"] == 1

def test_trial_attributes_only_verified_fixture_views():
    from auto_game_unified.tools.vision_policy_replay import Trial

    screen = np.zeros((100, 200, 3), dtype=np.uint8)
    trial = Trial(bounded=True)
    trial.register_fixture("recorded", "source", screen)
    view = screen[11:41, 37:97]
    assert trial.fixture_regions(view) == [
        {"origin": "recorded/source.png", "region": [37, 11, 60, 30]},
    ]
    assert trial.fixture_regions(view.copy()) == []
    assert trial.fixture_regions(view[::-1]) == []
    assert trial.fixture_regions(view[:, ::2]) == []
    assert trial.fixture_regions(view[..., 1:]) == []


def test_trial_only_attributes_verified_original_trace_window():
    from auto_game_unified.tools.vision_policy_replay import Trial

    source = np.zeros((1080, 1920, 3), dtype=np.uint8)
    source[11:41, 37:97] = 7
    trial = Trial(bounded=True)
    trial.register_fixture("recorded", "source", source)
    copied = source.copy()
    view = copied[11:41, 37:97]
    trial.active_window = (view, copied, (37, 11), (1920, 1080))
    assert trial.traced_fixture_regions(view) == [
        {"origin": "recorded/source.png", "region": [37, 11, 60, 30],
         "source_size": [1920, 1080]},
    ]
    assert trial.traced_fixture_regions(view.copy()) == []
    trial.active_window = (view, copied, (38, 11), (1920, 1080))
    assert trial.traced_fixture_regions(view) == []
    trial.active_window = (view, copied, (37, 11), (1919, 1080))
    assert trial.traced_fixture_regions(view) == []


def test_measured_native_support_is_not_evidence_of_scale_drift():
    screen, anchor = _scene(0.97)
    profile = ViewportProfile(
        (220, 120), 1.0, (1.0, 0.99, 1.01), 3, (220, 120),
        anchor_scales=(1.0, 1.0, 1.0), anchor_peak_scales=(1.0, 1.0, 1.0),
        common_scales=(0.97, 0.98, 0.99, 1.0, 1.01, 1.02, 1.03),
    )
    strict = geometry_candidate(screen, anchor, profile)
    assert strict.candidate is None and strict.reason == "native_scale_supported"
    assert len(strict.attempts) == 1
    broad = geometry_candidate(screen, anchor, profile, bounded_trial=True)
    assert broad.candidate is not None and broad.candidate.scale == 0.97


def test_independent_calibration_recovers_third_unseen_scaled_control():
    rng = np.random.default_rng(37)
    screen = rng.integers(0, 256, (180, 320, 3), dtype=np.uint8)
    anchors = []
    for x, y in ((10, 10), (120, 80), (240, 20)):
        template = rng.integers(0, 256, (40, 55, 3), dtype=np.uint8)
        resized = cv2.resize(template, (53, 39), interpolation=cv2.INTER_AREA)
        screen[y:y + 39, x:x + 53] = resized
        anchors.append(Anchor(template, (x - 4, y - 4, 67, 52), 0.95, (320, 180)))
    profile = calibrate(screen, tuple(anchors[:2]))
    assert profile is not None and 1.0 not in profile.common_scales
    recovered = geometry_candidate(screen, anchors[2], profile)
    assert recovered.candidate is not None and recovered.candidate.scale == 0.97
    assert recovered.candidate.center == (266, 39)


def test_recorded_altar_overlay_does_not_gain_native_scale_fallback():
    from auto_game_unified.games.epic7.evidence.penguin_purchase import (
        REGIONS, REFERENCE_SIZE, THRESHOLDS,
    )
    from auto_game_unified.games.epic7.vision_calibration import LobbyCalibration

    root = Path(__file__).resolve().parents[1]
    templates = root / "games" / "epic7" / "templates"
    fixtures = root / "tests" / "fixtures"
    lobby = matcher.load_template(str(fixtures / "epic7_penguin_purchase/lobby.png"))
    frame = matcher.load_template(str(fixtures / "epic7_penguin_purchase/altar_popup.png"))
    profile = LobbyCalibration.load(templates).measure(lobby, foreground_is_lobby=True)
    assert profile is not None and 1.0 in profile.common_scales
    anchor = Anchor(
        matcher.load_template(str(templates / "penguin_purchase/altar_button.png")),
        REGIONS["altar_button"], THRESHOLDS["altar_button"], REFERENCE_SIZE,
    )
    broad = geometry_candidate(frame, anchor, profile, bounded_trial=True)
    assert broad.candidate is not None and broad.candidate.score >= anchor.threshold
    strict = geometry_candidate(frame, anchor, profile)
    assert strict.candidate is None and strict.reason == "native_scale_supported"


def test_actual_pc_confirmation_uses_existing_low_pass_fallback():
    from auto_game_unified.tools.vision_policy_diagnostic import FIXTURE, FRAME_SHA, TEMPLATE_SHA
    from auto_game_unified.tools.vision_shadow_replay import _fingerprint

    root = Path(__file__).resolve().parents[1]
    frame = matcher.load_template(str(root / "tests" / "fixtures" / FIXTURE))
    template = matcher.load_template(str(root / "games" / "epic7" / "templates" / "confirm.png"))
    crop = frame[878:1080, 1500:1920]
    assert _fingerprint(crop) == FRAME_SHA
    assert _fingerprint(template) == TEMPLATE_SHA
    with matcher.matching_backend("pc"):
        raw = matcher.find_best_template(crop, template)
        smooth = matcher.find_best_template(crop, template, mode=matcher.MATCH_MODE_SMOOTH)
        actual = matcher.best_match_with_fallback("confirm", crop, template, 0.9)
    assert raw is not None and raw.score < 0.9
    assert smooth is not None and smooth.score >= 0.9 and smooth.center == (249, 118)
    assert actual == smooth


def _diagnostic_report(policy, *, rejected=True):
    from auto_game_unified.tools.vision_policy_diagnostic import (
        CONFIRM_REJECTIONS, FIXTURE, FRAME_SHA, POLICIES, TEMPLATE_SHA,
    )

    native = {"score": 0.8711, "center": [248, 118], "scale": 1.0}
    legacy = {"score": 0.9759, "center": [249, 118], "scale": 1.0}
    reason = POLICIES[policy]
    detail = {
        "anchor": "confirm", "status": "legacy_only", "reason": reason,
        "backend": "pc", "mode": "raw", "threshold": 0.9, "roi": [0, 0, 420, 202],
        "reference_size": [420, 202], "frame_shape": [202, 420, 3],
        "frame_sha256": FRAME_SHA, "patch_sha256": FRAME_SHA, "template_sha256": TEMPLATE_SHA,
        "fixture_origins": [FIXTURE], "fixture_regions": [
            {"origin": FIXTURE, "region": [1500, 878, 420, 202], "source_size": [1920, 1080]},
        ],
        "profile": None, "candidate": None, "native": native, "legacy": legacy,
        "attempts": [{"scale": 1.0, "match": native}],
    }
    if policy == "bounded_geometry":
        detail["attempts"] += [
            {"scale": scale, "match": {"score": 0.88, "center": [249, 118], "scale": scale}}
            for scale in (0.97, 0.98, 0.99, 1.01, 1.02, 1.03)
        ]
    group = {"anchor": "confirm", "status": "legacy_only", "reason": reason, "count": 1}
    nodes = list(CONFIRM_REJECTIONS)
    return {
        "schema": 3, "scope": "offline experimental action replay, not production approval",
        "collected": nodes, "outcomes": {n: "failed" if rejected else "passed" for n in nodes},
        "failures": {
            n: [{"phase": "call", "message": CONFIRM_REJECTIONS[n] + " recorded cause"}]
            for n in nodes
        } if rejected else {},
        "tests": {
            n: {"counts": {"calls": 1}, "profile_counts": {"measured_native_misses": 1},
                "difference_details": [detail.copy()] if rejected else [],
                "differences": [group.copy()] if rejected else [], "detail_budget_skipped": 0}
            for n in nodes
        },
        "summary": {
            "policy": policy, "pytest_exit_code": int(rejected),
            "test_outcomes": {"failed" if rejected else "passed": 2},
            "unattributed_differences": 0, "detail_budget_skipped": 0,
            "counts": {"calls": 2}, "profile_counts": {"measured_native_misses": 2},
            "differences": [{**group, "count": 2}] if rejected else [],
        },
    }


@pytest.mark.parametrize("policy", ["bounded_geometry", "calibrated_geometry"])
@pytest.mark.parametrize("rejected", [True, False])
def test_geometry_diagnostic_reports_candidate_result_without_approval(policy, rejected):
    from auto_game_unified.tools.vision_policy_diagnostic import verify_report

    result = verify_report(_diagnostic_report(policy, rejected=rejected), policy, int(rejected))
    assert result["experiment_exit_code"] == int(rejected)
    assert result["experiment_result"] == ("candidate_rejected" if rejected else "candidate_replay_passed")
    assert result["production_approved"] is False
    assert result["diagnostic_evidence_valid"] is True


@pytest.mark.parametrize("damage", [
    "execution_error", "missing_collection", "missing_replay", "new_failure", "skip",
    "unexpected_exception", "teardown_failure", "missing_difference", "wrong_fixture",
    "wrong_template", "changed_threshold", "production_miss", "geometry_hit",
    "unattributed", "truncated", "incomplete_attempts", "missing_calibration", "wrong_policy",
    "summary_mismatch",
])
def test_geometry_diagnostic_rejects_unverified_or_new_failure(damage):
    from auto_game_unified.tools.vision_policy_diagnostic import verify_report

    policy = "calibrated_geometry"
    report = _diagnostic_report(policy)
    node = report["collected"][0]
    detail = report["tests"][node]["difference_details"][0]
    exit_code = 1
    if damage == "execution_error":
        exit_code = 2
    elif damage == "missing_collection":
        report["collected"].append(node)
    elif damage == "missing_replay":
        del report["tests"][node]
    elif damage == "new_failure":
        new_node = "tests/test_other.py::test_other"
        report["collected"].append(new_node)
        report["tests"][new_node] = report["tests"][node]
        report["failures"][new_node] = report["failures"][node]
        report["outcomes"][new_node] = "failed"
        report["summary"]["test_outcomes"]["failed"] += 1
    elif damage == "skip":
        report["outcomes"][node] = "skipped"
        report["summary"]["test_outcomes"] = {"failed": 1, "skipped": 1}
        del report["failures"][node]
    elif damage == "unexpected_exception":
        report["failures"][node][0]["message"] = "TypeError: unrelated regression"
    elif damage == "teardown_failure":
        report["failures"][node].append({"phase": "teardown", "message": "RuntimeError: cleanup"})
    elif damage == "missing_difference":
        report["tests"][node]["difference_details"] = []
    elif damage == "wrong_fixture":
        detail["frame_sha256"] = "different"
    elif damage == "wrong_template":
        detail["template_sha256"] = "different"
    elif damage == "changed_threshold":
        detail["threshold"] = 0.8
    elif damage == "production_miss":
        detail["legacy"] = {**detail["legacy"], "score": 0.85}
    elif damage == "geometry_hit":
        detail["native"] = {**detail["native"], "score": 0.91}
    elif damage == "unattributed":
        detail["fixture_origins"] = []
    elif damage == "truncated":
        report["summary"]["detail_budget_skipped"] = 1
    elif damage == "incomplete_attempts":
        detail["attempts"] = []
    elif damage == "missing_calibration":
        for row in report["tests"].values():
            row["profile_counts"] = {}
        report["summary"]["profile_counts"] = {}
    elif damage == "wrong_policy":
        report["summary"]["policy"] = "bounded_geometry"
    elif damage == "summary_mismatch":
        report["summary"]["counts"]["calls"] = 3
    with pytest.raises(ValueError):
        verify_report(report, policy, exit_code)


def test_geometry_diagnostic_entry_requires_fresh_actual_report(monkeypatch, tmp_path):
    import json
    from types import SimpleNamespace
    from auto_game_unified.tools import vision_policy_diagnostic as diagnostic

    path = tmp_path / "trial.json"
    args = ["--policy", "bounded_geometry", "--report", str(path)]

    def run(command, *, check):
        assert command[1:3] == ["-m", "auto_game_unified.tools.vision_policy_replay"]
        assert not check
        path.write_text(json.dumps(_diagnostic_report("bounded_geometry")), encoding="utf-8")
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(diagnostic.subprocess, "run", run)
    assert diagnostic.main(args) == 0
    assert json.loads(path.read_text(encoding="utf-8"))["summary"]["pytest_exit_code"] == 1
    with pytest.raises(SystemExit):
        diagnostic.main(args)
    path.unlink()
    monkeypatch.setattr(diagnostic.subprocess, "run", lambda *_a, **_kw: SimpleNamespace(returncode=1))
    assert diagnostic.main(args) == 1
