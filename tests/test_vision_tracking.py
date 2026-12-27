"""Exercise the calibration lifecycle through the existing production navigator."""
from pathlib import Path

import numpy as np

from auto_game_unified.core import matcher
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.core.vision_session import (
    ViewportProfile, VisionTracker, current_tracker, vision_execution,
)
from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]


def test_capture_invalidation_and_lobby_visit_remeasurement():
    frame = np.zeros((60, 90, 3), dtype=np.uint8)
    tracker = VisionTracker()
    tracker.note_capture(frame, 0)

    def measure(screen):
        h, w = screen.shape[:2]
        return ViewportProfile((w, h), 1.0, (1.0,), 2, (w, h))

    assert tracker.observe_page("lobby", frame, measure)
    assert tracker.status == "measured"
    assert not tracker.observe_page("lobby", frame, measure)
    assert tracker.attempts == 1
    tracker.note_capture(frame, 1)
    assert tracker.session.profile is None
    assert tracker.status == "network_popup_count_changed"
    assert tracker.observe_page("lobby", frame, measure)
    tracker.observe_page("arena_ready", frame, measure)
    assert tracker.observe_page("lobby", frame, measure)
    tracker.note_capture(np.zeros((90, 120, 3), dtype=np.uint8), 1)
    assert tracker.session.profile is None
    assert tracker.status == "viewport_changed"


def test_nested_vision_execution_has_no_shared_profile():
    assert current_tracker() is None
    with vision_execution("pc") as first:
        first.status = "outer"
        with vision_execution("emulator") as second:
            assert current_tracker() is second
            assert matcher.active_backend() == "emulator"
            assert second.status == "awaiting_lobby"
        assert current_tracker() is first
        assert matcher.active_backend() == "pc"
        assert first.status == "outer"
    assert current_tracker() is None


def test_actual_pc_lobby_navigation_records_profile_without_input():
    frame = matcher.load_template(str(
        ROOT / "tests/fixtures/epic7_achievement_pc/lobby_pc_live_20261108.png"
    ))
    clicks = []
    logs = []
    with vision_execution("pc") as tracker:
        runtime = Runtime(lambda: frame, clicks.append, emit=logs.append, raw_landscape_capture=True, landscape_input_is_content=True)
        runtime.vision_tracker = tracker
        root = resolve_template_dir(ROOT / "games/epic7/templates", "pc")
        navigator = Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)
        observation = navigator.observe(runtime.capture())
        assert observation.name == "lobby"
        assert tracker.session.profile is not None
        assert tracker.session.profile.scale == 1.0
        assert tracker.session.approved_kinds == frozenset()
        assert navigator.observe(frame).name == "lobby"
        assert tracker.attempts == 1
        assert any("视觉会话标定=measured" in log for log in logs)
        assert clicks == []


def test_calibration_error_never_replaces_legacy_observation():
    tracker = VisionTracker()
    def fail(_screen):
        raise RuntimeError("measurement failed")
    frame = np.zeros((60, 90, 3), dtype=np.uint8)
    assert tracker.observe_page("lobby", frame, fail)
    assert tracker.status == "calibration_error"
    assert tracker.session.profile is None
