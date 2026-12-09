from dataclasses import replace

import pytest

from auto_game_unified.tools.background_input_evidence import Sample, evaluate_trial


def _input(action, *samples, **overrides):
    params = {
        "target_window": 123,
        "original_page": "list",
        "original_foreground_window": 456,
        "input_completed_ticks": 10,
        "watch_complete": True,
        "foreground_changed": False,
        "cursor_moved": False,
        "source_clock_verified": True,
        "samples": samples,
        "expected_page": "lobby" if action == "escape" else None,
        "expected_direction": 1,
        "minimum_displacement_px": 8,
    }
    params.update(overrides)
    return evaluate_trial(action, **params)


@pytest.mark.parametrize("action", ["wheel", "drag"])
def test_background_motion_requires_two_new_observations(action):
    first = Sample(123, 11, "list", 8)
    assert _input(action, first, replace(first, source_ticks=12)) == "confirmed"
    assert _input(action, first, first) == "unknown"
    assert _input(action, replace(first, displacement_px=0),
                  replace(first, source_ticks=12, displacement_px=0)) == "no_effect"


def test_escape_must_reach_the_particular_target_page_in_fresh_frames():
    good = Sample(123, 11, "lobby")
    assert _input("escape", good, replace(good, source_ticks=12)) == "confirmed"
    stale = replace(good, source_ticks=10)
    assert _input("escape", stale, stale) == "unknown"
    assert _input("escape", good, replace(good, source_ticks=12, page="unrelated")) == "unexpected_effect"


@pytest.mark.parametrize("setting", ["foreground_changed", "cursor_moved"])
def test_a_successful_visual_result_cannot_hide_foreground_or_cursor_change(setting):
    first = Sample(123, 11, "lobby")
    assert _input("escape", first, replace(first, source_ticks=12),
                  **{setting: True}) == "changed_desktop"


@pytest.mark.parametrize("setting", ["watch_complete", "source_clock_verified"])
def test_missing_capture_guards_do_not_pass(setting):
    first = Sample(123, 11, "lobby")
    assert _input("escape", first, replace(first, source_ticks=12),
                  **{setting: False}) == "unknown"


def test_frames_from_the_wrong_window_never_pass():
    assert _input("escape", Sample(123, 11, "lobby"), Sample(124, 12, "lobby")) == "unknown"


def test_foreground_trial_cannot_prove_background_behavior():
    first = Sample(123, 11, "lobby")
    assert _input("escape", first, replace(first, source_ticks=12),
                  original_foreground_window=123) == "unknown"
