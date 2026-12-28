"""Full opt-in entry with real archive frames and inert PC/ADB boundaries."""

import json
from pathlib import Path

import cv2
import pytest

from auto_game_unified.core import frame_geometry, pc_window
from auto_game_unified.core.image_io import imread
from auto_game_unified.tools import lobby_battle_acceptance as entry
from auto_game_unified.tests import test_content_target as target_fixtures


adb = target_fixtures.adb
actual_lobby_render = target_fixtures.actual_lobby_render
pc = target_fixtures.pc


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("outcome", ["arrived", "still lobby", "blocked source", "blocked arrival", "changed target"])
def test_explicit_cli_first_hop(backend, outcome, pc, adb, actual_lobby_render, monkeypatch, capsys):
    first = target_fixtures._battle_menu_capture()
    second = target_fixtures._battle_menu_capture("battle_menu_season_tab_glow_live_20261210.png")
    initial_second = actual_lobby_render
    if outcome in {"blocked source", "blocked arrival"}:
        label = "pc_live_20261106" if backend == "pc" else "emulator_live_20261122"
        image = imread(Path(__file__).parent / "fixtures" / "epic7_global" / f"tutorial_skip_{label}.png")
        assert image is not None
        overlay = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        frame_geometry.require_render_frame(overlay)
        if outcome == "blocked source":
            initial_second = overlay
        else:
            second = overlay
    elif outcome == "still lobby":
        second = actual_lobby_render
    if backend == "pc":
        window, state, _ = pc
        window._find_window.side_effect = None
        window._find_window.return_value = 123
        window._user32.GetForegroundWindow.return_value = 999
        window._test_capture.side_effect = [actual_lobby_render, initial_second, first, second]
    else:
        window, calls, state = adb

        def encode(frame):
            ok, data = cv2.imencode(".png", cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
            assert ok
            return data.tobytes()

        state["png"] = encode(actual_lobby_render)
        next_source = encode(initial_second)
        first_png, second_png = encode(first), encode(second)
        state["after_capture"] = lambda: state.__setitem__("png", next_source)

        def land():
            state["png"] = first_png
            state["after_capture"] = lambda: state.__setitem__("png", second_png)

        state["after_dispatch"] = land

    def settle(_seconds):
        if outcome == "changed target":
            state["pid" if backend == "pc" else "transport"] = 999

    monkeypatch.setattr(entry, "_build_window", lambda _: window)
    monkeypatch.setattr(entry, "sleep", settle)
    code = entry.main(["--backend", backend, "--confirm", entry._CONFIRM])
    output = capsys.readouterr().out
    assert code == (0 if outcome == "arrived" else 2), output
    report = json.loads(output)
    expected = outcome != "blocked source"
    assert report["dispatch"] == ("sent" if expected else "not_sent")
    assert report["confirmed"] is (outcome == "arrived")
    if outcome == "blocked arrival":
        assert report["status"] == "arrival_blocked"
    if backend == "pc":
        assert [call.args[1] for call in window._user32.PostMessageW.call_args_list] == (
            [pc_window._WM_MOUSEMOVE, pc_window._WM_LBUTTONDOWN, pc_window._WM_LBUTTONUP] if expected else []
        )
        window._user32.SetCursorPos.assert_not_called()
        window._user32.SetForegroundWindow.assert_not_called()
        window._user32.SendInput.assert_not_called()
    else:
        assert sum("input touchscreen" in " ".join(call) for call in calls) == int(expected)
        assert not any(call[0] == "-s" for call in calls)


def test_cli_without_explicit_confirmation_does_not_touch_backend(monkeypatch):
    monkeypatch.setattr(entry, "_build_window", lambda _: pytest.fail("must not create backend"))
    with pytest.raises(SystemExit) as error:
        entry.main(["--backend", "pc"])
    assert error.value.code == 2


def test_pc_refuses_foreground_mode_before_any_capture(pc, monkeypatch, capsys):
    window, _, _ = pc
    window.set_input_mode(pc_window.PC_INPUT_FOREGROUND)
    monkeypatch.setattr(entry, "_build_window", lambda _: window)
    assert entry.main(["--backend", "pc", "--confirm", entry._CONFIRM]) == 2
    assert json.loads(capsys.readouterr().out)["dispatch"] == "not_sent"
    window._test_capture.assert_not_called()
    window._user32.PostMessageW.assert_not_called()


def test_pc_does_not_claim_definite_send_if_release_ack_is_lost(pc, actual_lobby_render, monkeypatch, capsys):
    window, _, _ = pc
    window._find_window.side_effect = None
    window._find_window.return_value = 123
    window._test_capture.side_effect = [actual_lobby_render, actual_lobby_render]
    window._user32.PostMessageW.side_effect = [1, 1, 0]
    monkeypatch.setattr(entry, "_build_window", lambda _: window)
    assert entry.main(["--backend", "pc", "--confirm", entry._CONFIRM]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["dispatch"] == "not_confirmed"
    assert report["confirmed"] is False
    assert window._user32.PostMessageW.call_count == 3
