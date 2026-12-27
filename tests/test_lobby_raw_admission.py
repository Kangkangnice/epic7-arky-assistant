"""Experimental raw-input admission gates; these observations never grant input."""

from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
import pytest

from auto_game_unified.tests import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.content_target import ContentFrameSlot, observe_content_pair
from auto_game_unified.core.image_io import imread
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7.navigation import Epic7Navigator
from auto_game_unified.tools.frame_geometry_check import _read_only_navigator
from auto_game_unified.tools.frame_geometry_pair import _foreground_reader


ROOT = Path(__file__).parent / "fixtures"
BRIGHT_LOBBY = "epic7_navigation/lobby_bright_illustration_live_20261215.png"
NORMAL_LOBBY = "epic7_navigation/lobby.png"


def _original(archive):
    screenshot = imread(ROOT / archive)
    assert screenshot is not None
    frame = cv2.cvtColor(screenshot, cv2.COLOR_BGR2RGB)
    return frame if frame.shape == (1080, 1920, 3) else frame_geometry.render_view(frame)


def _pair(first, second):
    started = perf_counter()
    samples = iter(((first, "archive:test-target", started - 0.01), (second, "archive:test-target", started)))
    return observe_content_pair(lambda: next(samples))


@pytest.fixture(autouse=True)
def _prohibit_legacy_observation_and_input(monkeypatch):
    def not_available(*_args, **_kwargs):
        pytest.fail("raw admission must not use a full legacy canvas, legacy observer, or Runtime action")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", not_available)
    monkeypatch.setattr(Epic7Navigator, "observe", not_available)
    monkeypatch.setattr(Runtime, "capture", not_available)
    monkeypatch.setattr(Runtime, "click", not_available)


@pytest.mark.parametrize(("backend", "archive"), [
    ("pc", "epic7_global/tutorial_skip_pc_live_20261106.png"),
    ("emulator", "epic7_global/tutorial_skip_emulator_live_20261122.png"),
])
def test_real_tutorial_interrupts_lobby_and_known_foreground_takes_precedence(backend, archive):
    pair = _pair(_original(BRIGHT_LOBBY), _original(archive))
    with matching_backend(backend):
        guard = _foreground_reader(backend)
        before = guard.inspect_original(pair.first.rgb)
        current = guard.inspect_original(pair.second.rgb)
    assert (before.status, before.reason) == ("not_covered", "unverified-foreground")
    assert current.name == "tutorial_skip"
    assert current.status in {"confirmed", "unsafe"}  # both veto a route action


def test_real_unknown_scene_cannot_be_promoted_to_lobby_by_foreground_miss():
    pair = _pair(_original(BRIGHT_LOBBY), _original("epic7_labyrinth_stone/unknown_dialog.png"))
    with matching_backend("emulator"):
        guard = _foreground_reader("emulator")
        navigator = _read_only_navigator("emulator", battle_content_pilot=False)
        assert navigator.observe_lobby_anchors_content(pair.first.rgb) is not None
        assert navigator.observe_lobby_anchors_content(pair.second.rgb) is None
        foreground = guard.inspect_original(pair.second.rgb)
    assert (foreground.status, foreground.reason) == ("not_covered", "unverified-foreground")


def test_two_distinct_lobby_archives_are_neither_clear_foreground_nor_an_input_ticket():
    pair = _pair(_original(BRIGHT_LOBBY), _original(NORMAL_LOBBY))
    assert not np.array_equal(pair.first.rgb, pair.second.rgb)
    with matching_backend("emulator"):
        guard = _foreground_reader("emulator")
        navigator = _read_only_navigator("emulator", battle_content_pilot=False)
        for frame in (pair.first, pair.second):
            assert navigator.observe_lobby_anchors_content(frame.rgb) is not None
            evidence = guard.inspect_original(frame.rgb)
            assert (evidence.status, evidence.reason) == ("not_covered", "unverified-foreground")
    # A positive anchor comparison cannot be used to issue input, even with
    # the later frame. Only a fresh capture from the same input endpoint can.
    for frame in (pair.first, pair.second):
        slot = ContentFrameSlot[str]()
        slot.capture(frame.rgb, "archive:test-target", perf_counter())
        with pytest.raises(SceneEvidenceUnconfirmed, match="没有同一后端"):
            slot.claim(frame)


def test_old_action_ticket_cannot_be_used_after_a_new_raw_capture():
    slot = ContentFrameSlot[str]()
    old = slot.capture(_original(BRIGHT_LOBBY), "archive:test-target", perf_counter())
    slot.capture(_original(NORMAL_LOBBY), "archive:test-target", perf_counter())
    with pytest.raises(SceneEvidenceUnconfirmed, match="没有同一后端"):
        slot.claim(old)


def test_an_unreplaced_raw_action_ticket_expires_before_admission(monkeypatch):
    from auto_game_unified.core import content_target

    slot = ContentFrameSlot[str]()
    old = slot.capture(_original(BRIGHT_LOBBY), "archive:test-target", perf_counter())
    original_clock = content_target.perf_counter
    monkeypatch.setattr(content_target, "perf_counter", lambda: original_clock() + 6.0)
    with pytest.raises(SceneEvidenceUnconfirmed, match="截图已过期"):
        slot.claim(old)
