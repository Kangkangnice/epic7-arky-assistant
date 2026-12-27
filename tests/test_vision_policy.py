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
