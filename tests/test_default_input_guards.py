"""Offline safety expectations for the default runtime. Red cases are release blockers."""
import subprocess
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from auto_game_unified import main
from auto_game_unified.core import pc_window as win
from auto_game_unified.core import content_target, window, vision_ocr
from auto_game_unified.core.pc_window_recovery import WindowSession, configure_desktop_session
from auto_game_unified.core.failure_history import operation_basis
from auto_game_unified.core.runtime import ManualStop, PurchaseReceiptUnclear, SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7 import shared_text
from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
from auto_game_unified.games.epic7.navigation_plan import NavigationPlan, NavigationStep
from auto_game_unified.tests import test_pc_window_fit as fit
from auto_game_unified.tests import test_content_target as bound

adb_channel = bound.adb
pc_channel = bound.pc
actual_lobby_render = bound.actual_lobby_render
managed_window = fit.managed_window


@pytest.fixture
def rig(monkeypatch, tmp_path, request):
    pc, owner, raw = request.getfixturevalue("pc_channel")
    adb, _, device = request.getfixturevalue("adb_channel")
    sent = []
    state = SimpleNamespace(stop=False, hwnd=123, pc=pc, owner=owner, adb=adb,
                            device=device, sent=sent, display=raw, reads=[], commands=[],
                            after_dispatch=lambda: None)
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

    transport_runner = adb._client._runner

    def runner(executable, args):
        state.commands.append(list(args))
        if args == ["-s", "emulator-5554", "shell", "echo", "ping"]:
            return subprocess.CompletedProcess(args, 0, b"ping", b"")
        if args == ["devices", "-l"] or args[2:4] == ["shell", "cat"]:
            return transport_runner(executable, args)
        if args[:3] == ["-s", "emulator-5554", "shell"]:
            assert args[3] == "input"
            sent.append((device["transport"], state.display.shape[0] > state.display.shape[1], args[4:]))
            return subprocess.CompletedProcess(args, 0, b"", b"")
        assert args[:2] == ["-t", str(device["transport"])]
        script = args[3]
        # 当前会话契约：启动摘要 + 前台窗口/显示 + WindowManager 会话段。
        assert "boot_id" in script and "sha256sum" in script
        assert "mCurrentFocus" in script and "mTopFocusedDisplayId=0" in script
        assert "mSession=Session{" in script
        assert "for o in 0 1 3" in script and "sort -u" in script
        assert "orientation=$o, logicalFrame=[0, 0, 1920, 1080]" in script
        assert "physicalFrame=[0, 0, 1920, 1080]" in script
        if args[2] == "exec-out":
            state.reads.append(state.display.shape)
            return transport_runner(executable, args)
        assert args[2] == "shell"
        if state.display.shape != (1080, 1920, 3) or (
            f'[ "$physical" = "{device["physical_id"].decode()}" ]' not in script
        ):
            return subprocess.CompletedProcess(args, 45, b"", b"")
        if device["dispatch_code"]:
            return subprocess.CompletedProcess(args, device["dispatch_code"], b"", b"")
        command = script.split("exec input ")[-1].split()
        assert command[:3] in (["touchscreen", "-d", "0"], ["keyboard", "-d", "0"])
        sent.append((device["transport"], False, command[3:]))
        state.after_dispatch()
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(adb._client, "_runner", runner)
    monkeypatch.setattr(adb._client, "capture_render", read_render)
    monkeypatch.setattr(main, "Epic7Window", lambda: adb)
    monkeypatch.setattr(main, "Epic7PcWindow", lambda: pc)
    monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main, "_make_stop_requested", lambda *_: lambda: state.stop)

    def build(backend, *, dry=False, mode="background", route="shop_refresh"):
        monkeypatch.setenv(main.PC_INPUT_ENV, mode)
        runtime = main._build_runtime(route, dry, backend)
        if mode == "background":
            assert runtime.capture().shape == (1080, 1920, 3)
        return runtime

    state.build = build
    state.posts = pc._user32.PostMessageW
    return state


def test_community_web_transition_uses_existing_dual_channel(rig, monkeypatch):
    # Opening the game-owned webpage can leave the game package's focus.
    original = rig.adb._client._run_content_target
    web_open = False

    def foreground_gated(*args, **kwargs):
        if web_open:
            raise SceneEvidenceUnconfirmed("模拟器同会话操作失败，校验阶段=前台窗口或逻辑显示器，未重试")
        return original(*args, **kwargs)

    gate = Mock(side_effect=foreground_gated)
    monkeypatch.setattr(rig.adb._client, "_run_content_target", gate)
    rt = rig.build("emulator", route="community")
    rt.click((1722, 933), "打开网页活动列表", content_pixels=True)
    web_open = True
    rig.display[0, 0] = [30, 20, 10]
    page = rt.capture()
    assert page[0, 0].tolist() == [10, 20, 30]
    rt.click((100, 100), "进入社区", content_pixels=True)
    rt.swipe((100, 100), (130, 128), 80, "活动页滑动", content_pixels=True)
    rt.back()
    assert [args for _, _, args in rig.sent] == [
        ["tap", "1722", "933"], ["tap", "100", "100"],
        ["swipe", "100", "100", "130", "128", "80"], ["keyevent", "4"],
    ]
    assert all(cmd[:2] == ["-s", "emulator-5554"] for cmd in rig.commands if cmd[2:3] == ["shell"])
    gate.assert_not_called()
    rig.stop = True
    with pytest.raises(ManualStop):
        rt.click((100, 100), "停止后不得输入", content_pixels=True)
    assert len(rig.sent) == 4


@pytest.mark.parametrize("route", ["shop_refresh", "sanctuary", "daily_probe"])
def test_other_emulator_routes_retain_default_bound_channel(rig, route):
    rt = rig.build("emulator", route=route)
    assert rig.adb._bound_content.task_bound
    rig.device["transport"] += 1
    with pytest.raises(SceneEvidenceUnconfirmed):
        rt.click((100, 100), "invalidated", content_pixels=True)
    assert not rig.sent


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_default_and_raw_coordinates(rig, backend):
    rt = rig.build(backend)
    window = rig.pc if backend == "pc" else rig.adb
    rt.click((100, 100), "entry", content_pixels=True)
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
        rt.click((100, -1), "outside", content_pixels=True)
    for bad in ((1920, 0), (0, 1080), (-1, 0), (0, -1)):
        with pytest.raises(RuntimeError, match="拒绝"):
            window.click_content(bad)
        with pytest.raises(RuntimeError, match="拒绝"):
            window.swipe_content((0, 0), bad, 100)
        with pytest.raises(RuntimeError, match="拒绝"):
            rt.swipe((100, 100), bad, 100, "bad-end", content_pixels=True)
    assert not rig.posts.called and not rig.sent


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("dry", [True, False])
def test_no_input_after_stop_or_dry_run(rig, backend, dry):
    rt = rig.build(backend, dry=dry)
    rig.stop = not dry
    for send in (lambda: rt.click((100, 100), "entry", content_pixels=True),
                 lambda: rt.click((100, 100), "wake-campfire-ui", content_pixels=True),
                 lambda: rt.swipe((100, 100), (140, 118), 80, "scroll", content_pixels=True), rt.back):
        if dry:
            send()
        else:
            with pytest.raises(ManualStop):
                send()
    assert not rig.posts.called and not rig.sent and not rig.pc._user32.SendInput.called


@pytest.mark.parametrize("change", ["same-size-window", "same-process-window", "reused-hwnd",
                                    "restore", "fullscreen", "reconnect", "portrait"])
def test_invalidated_capture_must_not_click(rig, change):
    backend = "emulator" if change in ("reconnect", "portrait") else "pc"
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
            rt.click((100, 100), "stale", content_pixels=True)
        assert not rig.posts.called and not rig.sent and not pc._user32.SendInput.called
        return
    elif change == "reconnect":
        rig.device["transport"] += 1
    elif change == "portrait":
        rig.display = rig.display.transpose(1, 0, 2).copy()
        assert rig.display.shape == (1920, 1080, 3)
    try:
        rt.click((100, 100), "stale", content_pixels=True)
    except SceneEvidenceUnconfirmed:
        pass
    if backend == "emulator":
        print("display", rig.display.shape, "additional reads", rig.reads[1:],
              "fixture transport", rig.device["transport"], "queries and commands", [cmd[:3] for cmd in rig.commands])
    print(change, rig.owner, rig.posts.call_args_list, rig.sent)
    assert not rig.posts.called and not rig.sent


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("action", ["click", "swipe", "back"])
def test_default_input_does_not_expire_by_elapsed_time_alone(rig, backend, action, monkeypatch):
    rt = rig.build(backend)
    now = content_target.perf_counter()
    monkeypatch.setattr(content_target, "perf_counter", lambda: now + 6)
    if action == "click":
        rt.click((100, 100), "entry", content_pixels=True)
    elif action == "swipe":
        rt.swipe((100, 100), (130, 128), 80, "scroll", content_pixels=True)
    else:
        rt.back()
    if backend == "pc":
        assert rig.posts.called and not rig.sent
        assert rig.pc._test_capture.call_count == 1
    else:
        assert len(rig.sent) == 1 and not rig.posts.called
        assert len(rig.reads) == 1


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
        rt.swipe((100, 100), (130, 128), 80, "scroll", content_pixels=True)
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


@pytest.mark.parametrize("change", ["moved", "session", "input-mode", "failed-read", "read-only"])
@pytest.mark.parametrize("action", ["back", "wake", "drag"])
def test_pc_invalidated_target_cannot_be_reused(rig, change, action):
    rt = rig.build("pc")
    if change == "moved":
        rig.owner["rect"] = win.WindowRect(99, 20, 1920, 1080)
    elif change == "session":
        rig.pc._wgc = Mock(hwnd=123, active=True)
    elif change == "input-mode":
        rig.pc.set_input_mode("foreground")
        rig.pc.set_input_mode("background")
    elif change == "failed-read":
        rig.pc._test_capture.side_effect = RuntimeError("capture failed")
        with pytest.raises(RuntimeError, match="capture failed"):
            rt.capture()
        rig.pc._test_capture.side_effect = None
    else:
        rig.pc.capture_matching_content_pair()
    with pytest.raises(SceneEvidenceUnconfirmed):
        if action == "back":
            rt.back()
        elif action == "wake":
            rt.click((100, 100), "wake-campfire-ui", content_pixels=True)
        else:
            rt.swipe((100, 100), (130, 128), 80, "scroll", content_pixels=True)
    rig.owner["rect"] = win.WindowRect(10, 20, 1920, 1080)
    with pytest.raises(SceneEvidenceUnconfirmed):
        rt.click((100, 100), "no retry", content_pixels=True)
    assert not rig.posts.called and not rig.pc._user32.SendInput.called
    rt.capture()
    rt.click((100, 100), "fresh", content_pixels=True)
    assert rig.posts.call_count == 3


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("change", ["guard", "legacy-click", "legacy-drag"])
def test_task_cannot_bypass_rejected_source(rig, backend, change):
    rt = rig.build(backend)
    window = rig.pc if backend == "pc" else rig.adb

    def reject(runtime, frame):
        raise SceneEvidenceUnconfirmed("rejected by guard")

    if change == "guard":
        rt.set_capture_guard(reject)
        with pytest.raises(SceneEvidenceUnconfirmed, match="rejected by guard"):
            rt.capture()
        with pytest.raises(SceneEvidenceUnconfirmed):
            rt.click((100, 100), "stale", content_pixels=True)
    elif change == "legacy-click":
        with pytest.raises(SceneEvidenceUnconfirmed):
            window.click((100, 152))
    else:
        with pytest.raises(SceneEvidenceUnconfirmed):
            window.swipe((100, 152), (130, 180), 80)
    with pytest.raises(SceneEvidenceUnconfirmed):
        rt.back()
    assert not rig.sent and not rig.posts.called and not rig.pc._user32.SendInput.called


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_double_tap_rechecks_without_refreshing_the_frame(rig, backend, monkeypatch):
    rt = rig.build(backend)
    now = content_target.perf_counter()
    monkeypatch.setattr(content_target, "perf_counter", lambda: now)
    rt.click((100, 100), "node", content_pixels=True)
    now += 0.15
    rt.click((100, 100), "node_2", content_pixels=True)
    now += 4.90
    if backend == "pc":
        rig.owner["started"] += 1
    else:
        rig.device["transport"] += 1
    with pytest.raises(SceneEvidenceUnconfirmed):
        rt.click((100, 100), "changed-target", content_pixels=True)
    if backend == "pc":
        assert rig.posts.call_count == 6 and rig.pc._test_capture.call_count == 1
    else:
        assert rig.sent == [(11, False, ["tap", "100", "100"])] * 2 and len(rig.reads) == 1
    print("double tap", backend, rig.sent, rig.posts.call_args_list)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("delay", ["constructor", "recognition"])
def test_default_lobby_hop_tolerates_valid_slow_recognition(
    rig, backend, delay, actual_lobby_render, monkeypatch,
):
    # Advance the bound backends' clock deterministically; retain real OCR,
    # navigation, target checks, and two distinct archived frames.
    now = 50.0
    for module in (content_target, win, window):
        monkeypatch.setattr(module, "perf_counter", lambda: now)
    monkeypatch.setattr(vision_ocr, "_ENGINES", {})
    shared_text._read_region.cache_clear()
    engine = shared_text._engine
    initializations = []

    def engine_with_delay():
        nonlocal now
        if not initializations:
            initializations.append(now)
            if delay == "constructor":
                now += 5.1
        return engine()

    monkeypatch.setattr(shared_text, "_engine", engine_with_delay)

    destination = bound._battle_menu_capture()

    def show(rgb):
        rig.pc._test_capture.return_value = rgb
        ok, png = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
        assert ok
        rig.device["png"] = png.tobytes()

    show(actual_lobby_render)
    rt = rig.build(backend)
    navigator = Epic7Navigator(
        build_navigation_templates(main.ROOT / "games/epic7/templates"), rt,
        sleep=lambda _: None, transition_frames=3,
    )
    plan = NavigationPlan("arena", (
        NavigationStep("lobby", ("battle_menu", "season_menu"), "lobby_battle", "进入战斗"),
    ))
    navigate = navigator.navigate
    monkeypatch.setattr(navigator, "navigate", lambda mode, **kw: navigate(mode, plan=plan, **kw))
    spec = replace(main.MODE_SPECS["arena"], resume_probe=None)
    if backend == "pc":
        def post(_hwnd, message, *_args):
            if message == win._WM_LBUTTONUP:
                show(destination)
            return 1
        rig.posts.side_effect = post
    else:
        rig.after_dispatch = lambda: show(destination)

    def home():
        nonlocal now
        screen = rt.capture()
        assert navigator.observe(screen).name == "lobby"
        if delay == "recognition":
            now += 5.1
        return screen

    try:
        main._enter_mode(spec, None, navigator, rt, home)
        packed = (486 << 16) | 1818
        if backend == "pc":
            assert [call.args[1:] for call in rig.posts.call_args_list] == [
                (win._WM_MOUSEMOVE, 0, packed),
                (win._WM_LBUTTONDOWN, win._MK_LBUTTON, packed),
                (win._WM_LBUTTONUP, 0, packed),
            ]
            rig.pc._user32.SendInput.assert_not_called()
        else:
            assert rig.sent == [(11, False, ["tap", "1818", "486"])]
        assert navigator.observe(rt.last_frame()).name in plan.steps[0].targets
    finally:
        shared_text._read_region.cache_clear()


@pytest.mark.parametrize("already_stopped", [False, True])
def test_navigation_preparation_honors_stop_without_capture(rig, monkeypatch, already_stopped):
    rt = rig.build("pc")
    rig.pc._test_capture.reset_mock()
    rig.stop = already_stopped
    warm = Mock(side_effect=lambda: setattr(rig, "stop", True))
    monkeypatch.setattr(main, "prepare_literal_ocr", warm)
    home = Mock()
    with pytest.raises(ManualStop):
        main._enter_mode(main.MODE_SPECS["arena"], None, Mock(), rt, home)
    assert warm.call_count == (0 if already_stopped else 1)
    home.assert_not_called()
    rig.pc._test_capture.assert_not_called()
    rig.posts.assert_not_called()


def test_emulator_swipe_received_once(rig):
    rt = rig.build("emulator")
    rt.swipe((100, 100), (130, 128), 80, "scroll", content_pixels=True)
    print("emulator swipe", rig.sent)
    assert rig.sent == [(11, False, ["swipe", "100", "100", "130", "128", "80"])]
    assert not rig.posts.called


def test_interrupted_adb_swipe_is_never_retried(rig, monkeypatch):
    rt = rig.build("emulator")
    calls = []

    original = rig.adb._client._runner

    def interrupt(executable, args):
        if args == ["devices", "-l"]:
            return original(executable, args)
        calls.append(args)
        rig.stop = True
        raise subprocess.TimeoutExpired("offline", 1)

    monkeypatch.setattr(rig.adb._client, "_runner", interrupt)
    with pytest.raises(subprocess.TimeoutExpired):
        rt.swipe((100, 100), (130, 128), 80, "scroll", content_pixels=True)
    assert len(calls) == 1 and calls[0][:3] == ["-t", "11", "shell"]
    assert calls[0][3].endswith("exec input touchscreen -d 0 swipe 100 100 130 128 80")
    with pytest.raises(SceneEvidenceUnconfirmed):
        rig.stop = False
        rig.adb.back()
    assert len(calls) == 1


def foreground_capture(rig, monkeypatch, left):
    rt = rig.build("pc", mode="foreground")
    rig.owner["rect"] = win.WindowRect(left, 80, 1920, 1080)
    api = rig.pc._user32
    api.GetForegroundWindow.return_value = 123
    api.GetAncestor.return_value = 123
    api.GetWindow.return_value = 0
    if left == 100:
        api.GetSystemMetrics.side_effect = {0: 1920, 1: 1080, 76: 0, 77: 0, 78: 1920, 79: 1080}.get
    if left == 1920:
        api.GetSystemMetrics.side_effect = {0: 1920, 1: 1080, 76: 0, 77: -360, 78: 4480, 79: 1440}.get
    image = Mock()
    image.convert.return_value = rig.pc._test_capture.return_value
    monkeypatch.setattr(win.ImageGrab, "grab", Mock(return_value=image))
    rt.capture()
    return rt


@pytest.mark.parametrize("change", ["focus", "move", "layout", "unavailable"])
def test_foreground_refuses_changed_target(rig, monkeypatch, change):
    rt = foreground_capture(rig, monkeypatch, -1920)
    api = rig.pc._user32
    if change == "focus":
        api.GetForegroundWindow.return_value = 234
    elif change == "move":
        rig.owner["rect"] = win.WindowRect(0, 0, 1920, 1080)
    elif change == "layout":
        api.GetSystemMetrics.side_effect = {0: 1920, 1: 1080, 76: -2560, 77: 0, 78: 4480, 79: 1440}.get
    else:
        api.SetThreadDpiAwarenessContext.return_value = 0
    with pytest.raises(RuntimeError):
        rt.click((100, 100), "changed", content_pixels=True)
    api.SendInput.assert_not_called()
    rig.posts.assert_not_called()


@pytest.mark.parametrize("left", [100, -1920, 1920])
@pytest.mark.parametrize("action", ["click", "swipe"])
def test_foreground_desktop_mapping(rig, monkeypatch, left, action):
    rt = foreground_capture(rig, monkeypatch, left)
    events = []
    api = rig.pc._user32
    api.SetThreadDpiAwarenessContext.reset_mock()

    def send(count, inputs, size):
        mouse = inputs[0].data.mouse
        events.append((mouse.dx, mouse.dy, mouse.flags))
        return 1

    rig.pc._user32.SendInput.side_effect = send
    if action == "swipe":
        rt.swipe((100, 100), (130, 128), 32, "scroll", content_pixels=True)
    else:
        rt.click((100, 100), "entry", content_pixels=True)
    print(action, left, events)
    assert all(0 <= x <= 65535 and 0 <= y <= 65535 for x, y, _ in events)
    if left < 0:
        assert events[0][2] & 0x4000
        assert events[0][0] == round(100 * 65535 / 3839)
        origin, size = (0, 80), (3840, 1080)
    elif left == 1920:
        origin, size = (1920, 440), (4480, 1440)
    else:
        assert events[0][:2] == (round(200 * 65535 / 1919), round(180 * 65535 / 1079))
        origin, size = (100, 80), (1920, 1080)
    for index, (x, y) in [(0, (100, 100)), (-2, (130, 128))] if action == "swipe" else [(0, (100, 100))]:
        assert events[index][:2] == (round((x + origin[0]) * 65535 / (size[0] - 1)),
                                     round((y + origin[1]) * 65535 / (size[1] - 1)))
    assert events[1][2] == win._MOUSEEVENTF_LEFTDOWN and events[-1][2] == win._MOUSEEVENTF_LEFTUP
    dpi = api.SetThreadDpiAwarenessContext
    assert dpi.call_count == 2 and dpi.call_args_list[0].args[0].value == win.ctypes.c_void_p(-4).value
    assert dpi.call_args.args[0] is dpi.return_value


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


@pytest.mark.parametrize("code", [42, 43, 44, 45])
@pytest.mark.parametrize("action", ["back", "wake", "swipe"])
def test_device_guard_refusal_invalidates_even_if_target_returns(rig, code, action):
    rt = rig.build("emulator")
    rig.commands.clear()
    rig.device["dispatch_code"] = code
    with pytest.raises(SceneEvidenceUnconfirmed):
        if action == "back":
            rt.back()
        elif action == "wake":
            rt.click((100, 100), "wake-campfire-ui", content_pixels=True)
        else:
            rt.swipe((100, 100), (140, 118), 80, "scroll", content_pixels=True)
    assert len(rig.commands) == 2 and rig.commands[-1][:3] == ["-t", "11", "shell"]
    rig.device["dispatch_code"] = 0
    with pytest.raises(SceneEvidenceUnconfirmed):
        rt.back()
    assert not rig.sent and len(rig.commands) == 2
    rt.capture()
    rt.back()
    assert rig.sent == [(11, False, ["keyevent", "4"])]


def test_device_change_after_discovery_does_not_send(rig):
    rt = rig.build("emulator")
    rig.device["physical_id"] = b"519"
    with pytest.raises(SceneEvidenceUnconfirmed):
        rt.click((100, 100), "wrong display", content_pixels=True)
    assert not rig.sent
    rt.capture()
    rig.device["after_discovery"] = lambda: setattr(rig, "stop", True)
    with pytest.raises(ManualStop):
        rt.back()
    assert not rig.sent


def test_emulator_unchanged_display(rig):
    rt = rig.build("emulator")
    assert rig.reads == [(1080, 1920, 3)]
    rt.click((100, 100), "unchanged", content_pixels=True)
    assert rig.commands[-1][:3] == ["-t", "11", "shell"]
    print("landscape", rig.reads, rig.commands[-1][:3], rig.sent)
    assert rig.sent == [(11, False, ["tap", "100", "100"])]
    assert not rig.posts.called


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_operation_basis_rejects_action_after_new_decision_frame(rig, backend):
    rt = rig.build(backend)
    first = rt.capture()
    if backend == "emulator":
        rig.device["transport"] += 1
        rig.device["window_session"] = b"b22:4321:u0a10178"
        rig.device["png"] = cv2.imencode(".png", np.full_like(first, 100))[1].tobytes()
    else:
        rig.owner["started"] += 1
        rig.pc._test_capture.return_value = np.full_like(first, 100)
    second = rt.capture()
    assert not np.array_equal(first, second)
    with operation_basis(rt, first):
        with pytest.raises(SceneEvidenceUnconfirmed, match="动作依据不是当前授权截图"):
            rt.click((111, 222), "stale", content_pixels=True)
    assert not rig.sent and not rig.posts.called and not rig.pc._user32.SendInput.called



@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("scenario", ["after_click", "during_basis", "nested_basis"])
def test_old_basis_cannot_use_new_capture_even_after_valid_click(rig, backend, scenario):
    rt = rig.build(backend)
    first = rt.capture()
    if backend == "emulator":
        rig.device["transport"] += 1
        rig.device["window_session"] = b"b22:4321:u0a10178"
    else:
        rig.owner["started"] += 1
        rig.pc._test_capture.return_value = np.full_like(first, 100)

    if scenario == "after_click":
        current = rt.capture()
        with operation_basis(rt, current):
            rt.click((111, 222), "current", content_pixels=True)
    with operation_basis(rt, first):
        if scenario != "after_click":
            current = rt.capture()
        if scenario == "nested_basis":
            with operation_basis(rt, current):
                rt.click((111, 222), "current", content_pixels=True)
        delivered = len(rig.sent), rig.posts.call_count
        with pytest.raises(SceneEvidenceUnconfirmed, match="动作依据不是当前授权截图"):
            rt.click((333, 444), "stale", content_pixels=True)
        assert (len(rig.sent), rig.posts.call_count) == delivered
