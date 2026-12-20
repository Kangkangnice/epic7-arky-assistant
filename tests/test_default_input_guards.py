"""Offline safety expectations for the default runtime. Red cases are release blockers."""
import subprocess
import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from auto_game_unified import main
from auto_game_unified.core import pc_window as win
from auto_game_unified.core.pc_window_recovery import WindowSession, configure_desktop_session
from auto_game_unified.core.runtime import ManualStop, PurchaseReceiptUnclear, SceneEvidenceUnconfirmed
from auto_game_unified.tests import test_pc_window_fit as fit
from auto_game_unified.tests import test_content_target as bound

adb_channel = bound.adb
pc_channel = bound.pc
managed_window = fit.managed_window


@pytest.fixture
def rig(monkeypatch, tmp_path, request):
    pc, owner, raw = request.getfixturevalue("pc_channel")
    adb, _, device = request.getfixturevalue("adb_channel")
    sent = []
    state = SimpleNamespace(stop=False, hwnd=123, pc=pc, owner=owner, adb=adb,
                            device=device, sent=sent, display=raw, reads=[], commands=[])
    pc._find_window.side_effect = lambda: state.hwnd
    pc.ensure_render_size = Mock(return_value=None)
    pc.activate = Mock(side_effect=lambda: state.hwnd)
    pc._restore_foreground = Mock(return_value=True)
    pc._user32.SendInput.return_value = 1
    pc._user32.GetSystemMetrics.side_effect = {0: 1920, 1: 1080, 76: -1920, 77: 0,
                                             78: 3840, 79: 1080}.get
    adb.activate = Mock()

    def read_render():
        state.reads.append(state.display.shape)
        return state.display.copy()

    def runner(_, args):
        state.commands.append(list(args))
        assert args[:3] == ["-s", "emulator-5554", "shell"]
        if args[3] == "input":
            sent.append((device["transport"], state.display.shape[0] > state.display.shape[1], args[4:]))
        return subprocess.CompletedProcess(args, 0, b"ping", b"")

    monkeypatch.setattr(adb._client, "_runner", runner)
    monkeypatch.setattr(adb._client, "capture_render", read_render)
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
    if backend == "emulator":
        assert rig.reads == [(1080, 1920, 3)]
        rig.commands.clear()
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
        rig.display = rig.display.transpose(1, 0, 2).copy()
        assert rig.display.shape == (1920, 1080, 3)
    else:
        time.sleep(5.05)
    try:
        rt.click((100, 152), "stale")
    except SceneEvidenceUnconfirmed:
        pass
    if backend == "emulator":
        print("display", rig.display.shape, "additional reads", rig.reads[1:],
              "fixture transport", rig.device["transport"], "queries and commands", rig.commands)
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
        assert_drag(events, 123.0, 1000)
    if change != "stable":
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


def assert_drag(events, started, pid):
    """Check the recipient and trajectory without prescribing interpolation frequency."""
    origin, end = (100 << 16) | 100, (128 << 16) | 130
    assert events[:2] == [(123, message, started, pid, origin)
                          for message in (win._WM_MOUSEMOVE, win._WM_LBUTTONDOWN)]
    assert events[-1] == (123, win._WM_LBUTTONUP, started, pid, end)
    previous = (100, 100)
    for hwnd, message, time_started, process, point in events[2:-1]:
        assert (hwnd, message, time_started, process) == (123, win._WM_MOUSEMOVE, started, pid)
        x, y = point & 0xffff, point >> 16
        assert previous[0] <= x <= 130 and previous[1] <= y <= 128
        previous = (x, y)
    assert previous == (130, 128)


@pytest.mark.parametrize("mode", ["ordinary", "managed"])
@pytest.mark.parametrize("action", ["click", "drag"])
@pytest.mark.parametrize("when", ["stable", "before", "during"])
def test_approved_owner(managed_window, monkeypatch, mode, action, when):
    game, parent, state = managed_window
    binding = game._binding(123)
    if mode == "ordinary":
        state.style, state.zoomed = 0x16CF0000, False
        state.outer = fit.Rect(0, 0, 1938, 1127)
        binding = replace(binding, monitor=fit.Rect(0, 0, 2560, 1440))
    current = binding
    monkeypatch.setattr(game, "_binding", lambda _: current)
    monkeypatch.setattr(game, "_content_owner", lambda _: (current.pid, current.thread, current.started))
    game.ensure_render_size()
    game.finish_window_probe(passed=True)
    assert (parent.read() is not None) == (mode == "managed")
    assert (parent.approved.marker is not None) == (mode == "managed")
    child = WindowSession(parent.path.parent, parent.token)
    child.approved = parent.approved
    monkeypatch.setattr(child, "parent_alive", lambda: True)
    configure_desktop_session(child)
    game.ensure_render_size()
    changed = replace(binding, started=binding.started + 1)
    events = []

    def post(hwnd, message, key, point):
        nonlocal current
        events.append((hwnd, message, current.started, current.pid, point))
        if when == "during" and message == win._WM_LBUTTONDOWN:
            current = changed
        return True

    game._user32.PostMessageW.side_effect = post
    if when == "before":
        current = changed
    try:
        if action == "click":
            game.click_content((100, 100))
        else:
            game.swipe_content((100, 100), (130, 128), 80)
    except (SceneEvidenceUnconfirmed, PurchaseReceiptUnclear) as error:
        print("refused", error)
        if when == "stable":
            raise
    print(mode, action, when, events)
    game._user32.SendInput.assert_not_called()
    if when == "stable" and action == "drag":
        assert_drag(events, binding.started, binding.pid)
        return
    expected = [] if when == "before" else [win._WM_MOUSEMOVE, win._WM_LBUTTONDOWN]
    if when == "stable":
        expected.append(win._WM_LBUTTONUP)
    assert events == [(123, msg, binding.started, binding.pid, (100 << 16) | 100) for msg in expected]


def test_emulator_unchanged_display(rig):
    rt = rig.build("emulator")
    assert rig.reads == [(1080, 1920, 3)]
    rt.click((100, 152), "unchanged")
    print("landscape", rig.reads, rig.commands, rig.sent)
    assert rig.sent == [(11, False, ["tap", "100", "100"])]
    assert not rig.posts.called
