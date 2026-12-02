import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.core.vision_policy import geometry_candidate
from auto_game_unified.core.vision_session import Anchor, ViewportProfile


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
