"""Offline battle-menu return using independent historical frames."""
from pathlib import Path
import subprocess

import cv2
import pytest

from auto_game_unified.core import frame_geometry, matcher
from auto_game_unified.core.runtime import ManualStop, SceneEvidenceUnconfirmed
from auto_game_unified.tests import test_content_target as fixtures
from auto_game_unified.tests.fixture_images import read_rgb_fixture
from auto_game_unified.tools.battle_return_probe import verify_battle_return


pc = fixtures.pc
adb = fixtures.adb
_SCREENS = Path(__file__).parent / "fixtures" / "epic7_navigation"


def _screen(name):
    frame = read_rgb_fixture(_SCREENS / f"{name}.png")
    frame_geometry.require_render_frame(frame)
    return frame


@pytest.mark.parametrize("source", [
    "expedition_battle_menu", "expedition_season_menu", "battle_menu_third_tab_20261012",
])
@pytest.mark.parametrize("arrival", ["lobby", "lobby_activity_updated_live_20261105_1909"])
def test_returns_to_lobby_using_the_two_production_clicks(pc, source, arrival):
    game, _, _ = pc
    battle, menu, lobby = (_screen(name) for name in (source, "quick_menu_over_lobby", arrival))
    game._find_window.side_effect = None
    game._find_window.return_value = 123
    game._test_capture.side_effect = [battle, battle, menu, menu, menu, menu, lobby, lobby]
    assert verify_battle_return("pc", game, check_stop=lambda: None, settle=lambda: None) == ("quick_menu", "lobby")
    msgs = [call.args for call in game._user32.PostMessageW.call_args_list]
    assert [(msg[1], msg[3]) for msg in msgs] == [
        (kind, (y << 16) | x)
        for x, y in ((1858, 51), (1689, 893))
        for kind in (0x0200, 0x0201, 0x0202)
    ]
    game._user32.SetForegroundWindow.assert_not_called()
    game._user32.SetCursorPos.assert_not_called()


@pytest.mark.parametrize("case", ["wrong_arrival", "pet_gift", "recycled_after_first", "stop_after_first"])
def test_does_not_continue_when_first_hop_is_not_proven(pc, case):
    game, state, _ = pc
    battle = _screen("expedition_battle_menu")
    if case == "wrong_arrival":
        landing = battle
    else:
        landing = _screen("quick_menu_over_arena_live_20261030" if case == "pet_gift" else "quick_menu_over_lobby")
    game._find_window.side_effect = None
    game._find_window.return_value = 123
    game._test_capture.side_effect = [battle, battle, landing, landing]
    stopped = False

    def settle():
        nonlocal stopped
        if case == "recycled_after_first":
            state["started"] += 1
        if case == "stop_after_first":
            stopped = True

    def check_stop():
        if stopped:
            raise ManualStop

    with pytest.raises(ManualStop if case == "stop_after_first" else SceneEvidenceUnconfirmed):
        verify_battle_return("pc", game, check_stop=check_stop, settle=settle)
    assert [call.args[1] for call in game._user32.PostMessageW.call_args_list] == [0x0200, 0x0201, 0x0202]
    game._user32.SetForegroundWindow.assert_not_called()


def test_exit_dialog_never_gets_a_back_or_click(pc):
    game, _, _ = pc
    game._find_window.side_effect = None
    game._find_window.return_value = 123
    game._test_capture.return_value = _screen("exit_dialog")
    with pytest.raises(SceneEvidenceUnconfirmed):
        verify_battle_return("pc", game, check_stop=lambda: None, settle=lambda: None)
    game._user32.PostMessageW.assert_not_called()


@pytest.mark.parametrize("arrival", ["lobby", "lobby_activity_updated_live_20261105_1909"])
def test_adb_return_never_leaves_the_original_transport(adb, monkeypatch, arrival):
    game, calls, state = adb
    original = game._client._runner
    expected = iter(("1858 51", "1689 893"))
    taps = []

    def png(name):
        ok, encoded = cv2.imencode(".png", cv2.cvtColor(_screen(name), cv2.COLOR_RGB2BGR))
        assert ok
        return encoded.tobytes()

    state["png"] = png("expedition_battle_menu")
    pages = iter((png("quick_menu_over_lobby"), png(arrival)))

    def runner(executable, args):
        if len(args) == 4 and args[2] == "shell" and "input touchscreen -d 0 tap" in args[3]:
            assert args[:3] == ["-t", "11", "shell"]
            assert args[3].endswith("exec input touchscreen -d 0 tap " + next(expected))
            taps.append(args[3])
            state["png"] = next(pages)
            return subprocess.CompletedProcess(args, 0, b"", b"")
        return original(executable, args)

    monkeypatch.setattr(game._client, "_runner", runner)
    assert verify_battle_return("emulator", game, check_stop=lambda: None, settle=lambda: None) == ("quick_menu", "lobby")
    assert len(taps) == 2
    assert not any(command[0] == "-s" for command in calls)


def test_target_changes_between_confirmed_menu_and_next_action(pc):
    game, state, _ = pc
    battle, menu = _screen("expedition_battle_menu"), _screen("quick_menu_over_lobby")
    lookups = 0

    def lookup():
        nonlocal lookups
        lookups += 1
        if lookups == 5:
            # First arrival has already been confirmed. The next source frame
            # comes from a new process assigned the same window handle.
            state["started"] += 1
        return 123

    game._find_window.side_effect = lookup
    game._test_capture.side_effect = [battle, battle, menu, menu, menu]
    with pytest.raises(SceneEvidenceUnconfirmed, match="原窗口或设备已变化"):
        verify_battle_return("pc", game, check_stop=lambda: None, settle=lambda: None)
    assert lookups == 5
    assert [call.args[1] for call in game._user32.PostMessageW.call_args_list] == [0x0200, 0x0201, 0x0202]


def test_distinct_recorded_source_and_lobby_frames_hold_the_same_target(pc, monkeypatch):
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", False)
    game, _, _ = pc
    first = _screen("expedition_season_menu")
    second = _screen("expedition_season_menu_live_20260917")
    lobby_a = _screen("lobby_battle_event_badge_pc_live_20261203")
    lobby_b = _screen("lobby_bright_20261212")
    menu = _screen("quick_menu_over_lobby")
    game._find_window.side_effect = None
    game._find_window.return_value = 123
    game._test_capture.side_effect = [first, second, menu, menu, menu, menu, lobby_a, lobby_b]
    assert verify_battle_return("pc", game, check_stop=lambda: None, settle=lambda: None) == ("quick_menu", "lobby")
    assert [call.args[1] for call in game._user32.PostMessageW.call_args_list] == [0x0200, 0x0201, 0x0202] * 2
    game._user32.SetForegroundWindow.assert_not_called()


def test_distinct_blocked_second_frame_never_authorizes_a_click(pc, monkeypatch):
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", False)
    game, _, _ = pc
    clean = _screen("expedition_season_menu")
    blocked = _screen("quick_menu_over_arena_live_20261030")
    game._find_window.side_effect = None
    game._find_window.return_value = 123
    game._test_capture.side_effect = [clean, blocked]
    with pytest.raises(SceneEvidenceUnconfirmed, match="前景阻止返回试点"):
        verify_battle_return("pc", game, check_stop=lambda: None, settle=lambda: None)
    game._user32.PostMessageW.assert_not_called()
    game._user32.SetForegroundWindow.assert_not_called()
