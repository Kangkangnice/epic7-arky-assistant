from pathlib import Path

import pytest

from auto_game_unified.tools.pc_background_messages import (
    MK_LBUTTON,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
    WM_MOUSEMOVE,
    WM_MOUSEWHEEL,
    dispatch_one,
    drag,
    escape,
    main,
    wheel,
)


def test_wheel_preserves_signed_notch_and_screen_coordinates():
    (event,) = wheel((-4, 9), -1)
    assert event.msg == WM_MOUSEWHEEL
    assert (event.wparam >> 16).to_bytes(2, "little", signed=False) == (-120).to_bytes(2, "little", signed=True)
    assert event.lparam & 0xFFFF == 0xFFFC
    assert event.lparam >> 16 == 9


def test_drag_and_escape_have_explicit_release():
    mouse = drag((2, 3), (12, 14))
    keys = escape(1)
    assert mouse[0].msg == WM_LBUTTONDOWN
    assert all(m.msg == WM_MOUSEMOVE and m.wparam == MK_LBUTTON for m in mouse[1:-1])
    assert mouse[-1].msg == WM_LBUTTONUP
    assert (keys[0].msg, keys[-1].msg) == (WM_KEYDOWN, WM_KEYUP)
    assert keys[-1].lparam >> 30 == 3


def test_foreground_change_aborts_and_sends_only_one_safe_release():
    plan = drag((0, 1), (10, 12))
    sent = []

    def check():
        if len(sent) == 2:
            raise RuntimeError("FOREGROUND_CHANGED")

    def post(event):
        sent.append(event)
        return True

    with pytest.raises(RuntimeError, match="FOREGROUND_CHANGED"):
        dispatch_one(plan, check, post, lambda: True, delay=lambda n: None)
    assert [m.msg for m in sent] == [WM_LBUTTONDOWN, WM_MOUSEMOVE, WM_LBUTTONUP]
    assert sent[-1].lparam == sent[-2].lparam


def test_changed_target_blocks_a_cleanup_release():
    sent = []

    def check():
        if sent:
            raise RuntimeError("TARGET_WINDOW_CHANGED")

    def post(event):
        sent.append(event)
        return True

    with pytest.raises(RuntimeError, match="TARGET_WINDOW_CHANGED"):
        dispatch_one(escape(1), check, post, lambda: False)
    assert [m.msg for m in sent] == [WM_KEYDOWN]


def test_send_failure_is_not_retried_or_counted():
    calls = []

    def post(event):
        calls.append(event)
        return False

    with pytest.raises(RuntimeError, match="MESSAGE_NOT_ACCEPTED"):
        dispatch_one(wheel((0, 0), 1), lambda: None, post, lambda: True)
    assert len(calls) == 1


def test_non_windows_cli_stops_before_creating_output(monkeypatch, tmp_path: Path):
    monkeypatch.setattr("auto_game_unified.tools.pc_background_messages.sys.platform", "linux")
    report = tmp_path / "trace.json"
    with pytest.raises(SystemExit) as exc:
        main(["escape", "--out", str(report)])
    assert exc.value.code == 2
    assert not report.exists()
