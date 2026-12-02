import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.core.vision_session import (
    Anchor, ViewportProfile, VisionSession, VisualKind, calibrate,
)


def _scene(scale=1.0):
    rng = np.random.default_rng(37)
    screen = rng.integers(0, 256, (160, 220, 3), dtype=np.uint8)
    anchors = []
    for x, y in ((10, 10), (120, 80)):
        template = rng.integers(0, 256, (40, 55, 3), dtype=np.uint8)
        resized = cv2.resize(
            template, (round(55 * scale), round(40 * scale)),
            interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC,
        )
        h, w = resized.shape[:2]
        screen[y:y + h, x:x + w] = resized
        anchors.append(Anchor(template, (x - 4, y - 4, 67, 52), 0.95, (220, 160)))
    return screen, tuple(anchors)


def test_calibration_uses_two_independent_anchors():
    screen, anchors = _scene(0.97)
    profile = calibrate(screen, anchors)
    assert profile is not None
    assert profile.scale == pytest.approx(0.97)
    assert profile.anchor_count == 2
    assert calibrate(screen, anchors[:1]) is None
    assert calibrate(screen, (anchors[0], anchors[0])) is None


def test_native_fast_path_is_backend_independent(monkeypatch):
    screen, anchors = _scene()
    session = VisionSession()
    for backend in ("pc", "emulator"):
        monkeypatch.setattr(matcher, "ACTIVE_BACKEND", backend)
        observed = session.observe(screen, anchors[0], VisualKind.TEXT)
        assert observed.candidate is not None
        assert observed.candidate.center == (37, 30)
        assert observed.strategy == "native"
        assert len(observed.attempts) == 1


def test_unknown_category_and_uncalibrated_are_not_automatically_enabled():
    screen, anchors = _scene(0.97)
    assert VisionSession().observe(screen, anchors[0], VisualKind.TEXT).rejection == "category_not_approved"
    session = VisionSession(approved_kinds=frozenset({VisualKind.TEXT}))
    assert session.observe(screen, anchors[0], VisualKind.TEXT).rejection == "uncalibrated"


def test_calibrated_icon_candidate_preserves_threshold():
    screen, anchors = _scene(0.97)
    profile = calibrate(screen, anchors)
    assert profile is not None
    session = VisionSession(profile, frozenset({VisualKind.ICON}))
    observation = session.observe(screen, anchors[0], VisualKind.ICON)
    assert observation.candidate is not None
    assert observation.candidate.score >= anchors[0].threshold
    assert observation.candidate.scale == 0.97
    assert observation.rejection is None
    assert all(a.mode == anchors[0].mode for a in observation.attempts)


def test_conflicting_candidate_positions_are_rejected(monkeypatch):
    screen, anchors = _scene()
    profile = ViewportProfile((220, 160), 1.0, (0.99, 1.0, 1.01), 2)
    session = VisionSession(profile, frozenset({VisualKind.TEXT}))
    def locate(*args, mode, template_scale, **kwargs):
        if mode == matcher.MATCH_MODE_RAW and template_scale == 1.0:
            return matcher.Match((30, 30), 0.80, 1.0)
        center = (30, 30) if mode == matcher.MATCH_MODE_RAW else (65, 30)
        return matcher.Match(center, 0.97, template_scale)
    monkeypatch.setattr(matcher, "find_best_template", locate)
    result = session.observe(screen, anchors[0], VisualKind.TEXT)
    assert result.candidate is None
    assert result.rejection == "candidate_conflict"


def test_calibration_disagreement_returns_unknown(monkeypatch):
    screen, anchors = _scene()
    def locate(_screen, template, *, mode, template_scale, **kwargs):
        target = 0.97 if template is anchors[0].template else 1.03
        return matcher.Match((30, 30), 0.99 if target == template_scale else 0.50, template_scale)
    monkeypatch.setattr(matcher, "find_best_template", locate)
    assert calibrate(screen, anchors) is None


def test_sessions_do_not_share_approval_or_calibration():
    screen, anchors = _scene(0.97)
    profile = calibrate(screen, anchors)
    assert profile is not None
    approved = VisionSession(profile, frozenset({VisualKind.ICON}))
    unapproved = VisionSession(profile)
    assert approved.observe(screen, anchors[0], VisualKind.ICON).candidate is not None
    assert unapproved.observe(screen, anchors[0], VisualKind.ICON).candidate is None
    assert approved.observe(screen, anchors[0], VisualKind.ICON).candidate is not None
