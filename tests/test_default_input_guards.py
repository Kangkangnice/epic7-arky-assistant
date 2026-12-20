"""Offline safety expectations for the default runtime. Red cases are release blockers."""
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from auto_game_unified import main
from auto_game_unified.core import pc_window as win
from auto_game_unified.core.runtime import ManualStop, SceneEvidenceUnconfirmed
from auto_game_unified.tests import test_content_target as bound

adb_channel = bound.adb
pc_channel = bound.pc


@pytest.fixture
def rig(monkeypatch, tmp_path, request):
    pc, owner, raw = request.getfixturevalue("pc_channel")
    adb, _, device = request.getfixturevalue("adb_channel")
    sent = []
    state = SimpleNamespace(stop=False, hwnd=123, pc=pc, owner=owner, adb=adb,
                            device=device, sent=sent, portrait=False)
    pc._find_window.side_effect = lambda: state.hwnd
    pc.ensure_render_size = Mock(return_value=None)
    pc.activate = Mock(side_effect=lambda: state.hwnd)
    pc._restore_foreground = Mock(return_value=True)
    pc._user32.SendInput.return_value = 1
    pc._user32.GetSystemMetrics.side_effect = {0: 1920, 1: 1080, 76: -1920, 77: 0,
                                             78: 3840, 79: 1080}.get
    adb.activate = Mock()

    def runner(_, args):
        assert args[:3] == ["-s", "emulator-5554", "shell"]
        if args[3] == "input":
            sent.append((device["transport"], state.portrait, args[4:]))
        return subprocess.CompletedProcess(args, 0, b"ping", b"")

    monkeypatch.setattr(adb._client, "_runner", runner)
    monkeypatch.setattr(adb._client, "capture_render", lambda: raw.copy())
    monkeypatch.setattr(main, "Epic7Window", lambda: adb)
    monkeypatch.setattr(main, "Epic7PcWindow", lambda: pc)
    monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main, "_make_stop_requested", lambda *_: lambda: state.stop)

    def build(backend, *, dry=False, mode="background"):
        monkeypatch.setenv(main.PC_INPUT_ENV, mode)
        runtime = main._build_runtime("shop_refresh", dry, backend)
        if mode == "background":
            assert runtime.capture().shape == (1080, 1920, 3)
        return runtime

    state.build = build
    state.posts = pc._user32.PostMessageW
    return state


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_default_and_raw_coordinates(rig, backend):
    rt = rig.build(backend)
    window = rig.pc if backend == "pc" else rig.adb
    rt.click((100, 152), "entry")
    points = [(100, 20), (0, 0), (1919, 0), (0, 1079), (1919, 1079)]
    for point in points:
        window.click_content(point)
    expected = [(100, 100), *points]
    if backend == "pc":
        assert [call.args[-1] for call in rig.posts.call_args_list] == [
            (y << 16) | x for x, y in expected for _ in range(3)]
    else:
        assert [args for _, _, args in rig.sent] == [
            ["tap", str(x), str(y)] for x, y in expected]
    rig.posts.reset_mock()
    rig.sent.clear()
    with pytest.raises(RuntimeError, match="拒绝"):
        rt.click((100, 20), "outside")
    for bad in ((1920, 0), (0, 1080), (-1, 0), (0, -1)):
        with pytest.raises(RuntimeError, match="拒绝"):
            window.click_content(bad)
        with pytest.raises(RuntimeError, match="拒绝"):
            window.swipe_content((0, 0), bad, 100)
        with pytest.raises(RuntimeError, match="拒绝"):
            rt.swipe((100, 152), (bad[0], bad[1]+52), 100, "bad-end")
    assert not rig.posts.called and not rig.sent


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("dry", [True, False])
def test_no_input_after_stop_or_dry_run(rig, backend, dry):
    rt = rig.build(backend, dry=dry)
    rig.stop = not dry
    for send in (lambda: rt.click((100, 152), "entry"),
                 lambda: rt.click((100, 152), "wake-campfire-ui"),
                 lambda: rt.swipe((100, 152), (140, 170), 80, "scroll"), rt.back):
        if dry:
            send()
        else:
            with pytest.raises(ManualStop):
                send()
    assert not rig.posts.called and not rig.sent and not rig.pc._user32.SendInput.called


@pytest.mark.parametrize("change", ["same-size-window", "same-process-window", "reused-hwnd",
                                    "restore", "fullscreen", "reconnect", "portrait",
                                    "expired-pc", "expired-emulator"])
def test_invalidated_capture_must_not_click(rig, change):
    backend = "emulator" if change in ("reconnect", "portrait", "expired-emulator") else "pc"
    if change == "fullscreen":
        rig.owner["rect"] = win.WindowRect(0, 0, 1920, 1080)
    rt = rig.build(backend)
    pc = rig.pc
    if change in ("same-size-window", "same-process-window"):
        rig.hwnd = 456
        if change == "same-size-window":
            rig.owner["pid"] += 1
    elif change == "reused-hwnd":
        rig.owner["started"] += 1
    elif change == "restore":
        pc._user32.IsIconic.side_effect = [True, False]
    elif change == "fullscreen":
        # Same client geometry, now an unowned borderless popup.
        pc._user32.GetWindowLongW.return_value = 0x80000000  # WS_POPUP
        with pytest.raises(RuntimeError, match="全屏模式"):
            rt.click((100, 152), "stale")
        assert not rig.posts.called and not rig.sent and not pc._user32.SendInput.called
        return
    elif change == "reconnect":
        rig.device["transport"] += 1
    elif change == "portrait":
        rig.portrait = True
    else:
        time.sleep(5.05)
    try:
        rt.click((100, 152), "stale")
    except SceneEvidenceUnconfirmed:
        pass
    print(change, rig.owner, rig.posts.call_args_list, rig.sent)
    assert not rig.posts.called and not rig.sent


@pytest.mark.parametrize("change", ["stop", "reuse", "pid", "stable"])
def test_background_interruption(rig, change):
    rt = rig.build("pc")
    events = []

    def post(hwnd, message, key, point):
        events.append((hwnd, message, rig.owner["started"], rig.owner["pid"], point))
        if message == win._WM_LBUTTONDOWN:
            if change == "stop":
                rig.stop = True
            elif change == "pid":
                rig.owner["pid"] += 1
            elif change == "reuse":
                rig.owner["started"] += 1
        return True

    rig.posts.side_effect = post
    try:
        rt.swipe((100, 152), (130, 180), 80, "scroll")
    except (ManualStop, SceneEvidenceUnconfirmed):
        pass
    print(change, events)
    first = (100 << 16) | 100
    expected = [(123, message, 123.0, 1000, first)
                for message in (win._WM_MOUSEMOVE, win._WM_LBUTTONDOWN)]
    if change == "stop":
        expected.append((123, win._WM_LBUTTONUP, 123.0, 1000, first))
    elif change == "stable":
        for step in range(1, 6):
            point = (round(100 + 28 * step / 5) << 16) | (100 + 6 * step)
            expected.append((123, win._WM_MOUSEMOVE, 123.0, 1000, point))
        expected.append((123, win._WM_LBUTTONUP, 123.0, 1000, (128 << 16) | 130))
    assert events == expected
    assert not rig.pc._user32.SendInput.called and not rig.sent


def test_emulator_swipe_received_once(rig):
    rt = rig.build("emulator")
    rt.swipe((100, 152), (130, 180), 80, "scroll")
    print("emulator swipe", rig.sent)
    assert rig.sent == [(11, False, ["swipe", "100", "100", "130", "128", "80"])]
    assert not rig.posts.called


def test_interrupted_adb_swipe_is_never_retried(rig, monkeypatch):
    rt = rig.build("emulator")
    calls = []

    def interrupt(_, args):
        calls.append(args)
        rig.stop = True
        raise subprocess.TimeoutExpired("offline", 1)

    monkeypatch.setattr(rig.adb._client, "_runner", interrupt)
    with pytest.raises(subprocess.TimeoutExpired):
        rt.swipe((100, 152), (130, 180), 80, "scroll")
    assert [args[3:] for args in calls] == [["input", "swipe", "100", "100", "130", "128", "80"]]


@pytest.mark.parametrize("left", [100, -1920])
def test_foreground_desktop_mapping(rig, left):
    rt = rig.build("pc", mode="foreground")
    rig.pc._capture_foreground = Mock(return_value=rig.pc._test_capture.return_value)
    rt.capture()
    rig.owner["rect"] = win.WindowRect(left, 80, 1920, 1080)
    events = []

    def send(count, inputs, size):
        mouse = inputs[0].data.mouse
        events.append((mouse.dx, mouse.dy, mouse.flags))
        return 1

    rig.pc._user32.SendInput.side_effect = send
    rt.swipe((100, 152), (130, 180), 32, "scroll")
    print(left, events)
    assert all(0 <= x <= 65535 and 0 <= y <= 65535 for x, y, _ in events)
    if left < 0:
        assert events[0][2] & 0x4000
        assert events[0][0] == round(100 * 65535 / 3839)
    else:
        assert events[0][:2] == (round(200 * 65535 / 1919), round(180 * 65535 / 1079))
