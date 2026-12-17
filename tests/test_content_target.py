"""Only mock Win32 and ADB; exercise the backends' opt-in bound click entry."""

import ctypes
import os
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import cv2
import numpy as np
import pytest

from auto_game_unified.core import frame_geometry, pc_window
from auto_game_unified.core.content_target import BoundContentFrame, observe_content_pair
from auto_game_unified.core.emulator_adb import GAME_PACKAGES, AdbDeviceSpec, AdbEmulatorClient
from auto_game_unified.core.image_io import imread
from auto_game_unified.core.pc_window import Epic7PcWindow, WindowRect
from auto_game_unified.core.runtime import ManualStop, PurchaseReceiptUnclear, Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.core.window import Epic7Window


BOOT = b"12fafdd5-9be6-4332-a53b-829be93e2ec5"


@pytest.fixture
def adb():
    calls = []
    state = {"transport": 11, "dispatch_code": 0, "physical_id": b"518"}
    bgr = np.zeros((1080, 1920, 3), dtype=np.uint8)
    bgr[0, 0] = [3, 2, 1]
    _, png = cv2.imencode(".png", bgr)
    state["png"] = png.tobytes()

    def runner(_adb, args):
        calls.append(args)
        if args == ["devices", "-l"]:
            output = f"List of devices attached\nemulator-5554 device transport_id:{state['transport']}\n"
            callback = state.get("after_discovery")
            if callback is not None:
                callback()
            return subprocess.CompletedProcess(args, 0, output.encode(), b"")
        if args[2:] == ["shell", "cat", "/proc/sys/kernel/random/boot_id"]:
            return subprocess.CompletedProcess(args, 0, BOOT, b"")
        if args[2] == "exec-out":
            response = state["physical_id"] + b"\n" + state["png"]
            after_capture = state.get("after_capture")
            if after_capture is not None:
                after_capture()
            return subprocess.CompletedProcess(args, 0, response, b"")
        if args[2] == "shell" and (
            args[3].endswith("exec input touchscreen -d 0 tap 0 0")
            or args[3].endswith("exec input touchscreen -d 0 tap 1818 486")
            or args[3].endswith("exec input keyboard -d 0 keyevent 4")
            or args[3].endswith("exec input touchscreen -d 0 swipe 0 1079 1919 0 350")
        ):
            callback = state.get("after_dispatch")
            if callback is not None and state["dispatch_code"] == 0:
                callback()
            return subprocess.CompletedProcess(args, state["dispatch_code"], b"", b"")
        pytest.fail(f"Unexpected ADB command: {args[:3]}")

    client = AdbEmulatorClient(
        Path("adb.exe"), AdbDeviceSpec("emulator-5554", 4321, GAME_PACKAGES[0]), runner=runner,
    )
    return Epic7Window(client=client), calls, state


def test_adb_bound_playback_has_same_transport_and_one_dispatch(adb):
    window, calls, _ = adb
    frame = window.capture_bound_content()
    assert list(frame.rgb[0, 0]) == [1, 2, 3] and not frame.rgb.flags.writeable
    window.click_bound_content(frame, (0, 0))
    operations = [call for call in calls if call[0] == "-t"]
    assert [line[:3] for line in operations] == [
        ["-t", "11", "shell"], ["-t", "11", "exec-out"], ["-t", "11", "shell"],
    ]
    assert operations[-2][3].endswith('exec screencap -d "$physical" -p')
    assert '[ "$physical" = "518" ]' in operations[-1][3]
    assert "pidof" in operations[-1][3] and "mCurrentFocus" in operations[-1][3]
    assert "boot_id" in operations[-1][3] and "sha256sum" in operations[-1][3]
    assert operations[-1][3].endswith("exec input touchscreen -d 0 tap 0 0")
    with pytest.raises(SceneEvidenceUnconfirmed):
        window.click_bound_content(frame, (0, 0))
    assert len(calls) == 6


def test_adb_reconnect_same_serial_is_not_the_same_transport(adb):
    window, calls, state = adb
    frame = window.capture_bound_content()
    state["transport"] = 12
    with pytest.raises(RuntimeError, match="目标已变化"):
        window.click_bound_content(frame, (0, 0))
    assert calls[-1] == ["devices", "-l"]
    assert not any("input touchscreen" in " ".join(call) for call in calls)


def test_adb_dispatch_guard_failure_does_not_retry_or_fallback(adb):
    window, calls, state = adb
    frame = window.capture_bound_content()
    state["dispatch_code"] = 42
    with pytest.raises(RuntimeError, match="未重试"):
        window.click_bound_content(frame, (0, 0))
    with pytest.raises(SceneEvidenceUnconfirmed):
        window.click_bound_content(frame, (0, 0))
    assert sum("input touchscreen" in " ".join(call) for call in calls) == 1
    assert not any(call[0] == "-s" for call in calls)


@pytest.fixture
def pc(monkeypatch):
    game = Epic7PcWindow(sleep_fn=lambda _: None)
    game._user32 = MagicMock()
    hwnd, pid, tid = 123, 1000, 50
    state = {"pid": pid, "exists": True, "started": 123.0,
             "rect": WindowRect(10, 20, 1920, 1080)}
    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)

    def process_id(handle, out):
        assert handle == hwnd
        ctypes.cast(out, ctypes.POINTER(ctypes.c_ulong)).contents.value = state["pid"]
        return tid

    game._user32.IsWindow.side_effect = lambda _: state["exists"]
    game._user32.IsIconic.return_value = False
    game._user32.GetWindowThreadProcessId.side_effect = process_id
    game._user32.GetForegroundWindow.return_value = 999
    monkeypatch.setattr(pc_window.psutil, "Process",
                        lambda _: MagicMock(create_time=lambda: state["started"]))
    monkeypatch.setattr(game, "_rect", lambda _: state["rect"])
    monkeypatch.setattr(game, "_find_window", MagicMock(side_effect=[hwnd]))
    monkeypatch.setattr(game, "_capture_client_bitblt", MagicMock(return_value=raw))
    monkeypatch.setattr(game, "_ensure_input_allowed", MagicMock())
    monkeypatch.setattr(game, "_background_cursor_begin", lambda: (640, 480))
    return game, state, raw


def test_pc_bound_click_sends_to_the_capture_hwnd_without_reselecting(pc):
    game, _, raw = pc
    frame = game.capture_bound_content()
    raw[0, 0] = 255
    assert not frame.rgb.flags.writeable and not frame.rgb[0, 0].any()
    game.click_bound_content(frame, (1919, 1079))
    game._find_window.assert_called_once_with()
    game._capture_client_bitblt.assert_called_once_with(123)
    game._user32.SetCursorPos.assert_any_call(1929, 1099)
    posts = game._user32.PostMessageW.call_args_list
    assert [post.args[0] for post in posts] == [123, 123, 123]
    assert [post.args[-1] for post in posts] == [(1079 << 16) | 1919] * 3
    game._user32.SendInput.assert_not_called()


@pytest.mark.parametrize(("key", "value"), [
    ("pid", 9999), ("started", 123.1), ("exists", False), ("rect", WindowRect(40, 20, 1920, 1080)),
])
def test_pc_restart_or_rect_change_refuses_input(pc, key, value):
    game, state, _ = pc
    frame = game.capture_bound_content()
    state[key] = value
    with pytest.raises(SceneEvidenceUnconfirmed):
        game.click_bound_content(frame, (0, 0))
    game._user32.SetCursorPos.assert_not_called()
    game._user32.PostMessageW.assert_not_called()


def test_pc_stale_or_forged_frames_refused(pc):
    game, _, _ = pc
    frame = game.capture_bound_content()
    with pytest.raises(SceneEvidenceUnconfirmed):
        game.click_bound_content(BoundContentFrame(frame.rgb), (0, 0))
    with pytest.raises(SceneEvidenceUnconfirmed):
        game.click_bound_content(frame, (0, 0))
    game._user32.PostMessageW.assert_not_called()


def test_pc_target_change_while_preparing_input_never_presses_down(pc):
    game, state, _ = pc
    frame = game.capture_bound_content()
    game._sleep = lambda _: state.__setitem__("pid", 2000)
    with pytest.raises(SceneEvidenceUnconfirmed):
        game.click_bound_content(frame, (0, 0))
    game._user32.PostMessageW.assert_not_called()
    game._user32.SendInput.assert_not_called()


def test_pc_stop_does_not_fall_back(pc):
    game, _, _ = pc
    frame = game.capture_bound_content()
    game.set_capture_stop_check(MagicMock(side_effect=ManualStop))
    with pytest.raises(ManualStop):
        game.click_bound_content(frame, (0, 0))
    game._user32.SetCursorPos.assert_not_called()
    game._user32.PostMessageW.assert_not_called()


def test_emulator_frame_timeout_consumes_one_use(adb):
    window, calls, _ = adb
    frame = window.capture_bound_content()
    with (
        patch("auto_game_unified.core.content_target.perf_counter", return_value=float("inf")),
        pytest.raises(SceneEvidenceUnconfirmed, match="过期"),
    ):
        window.click_bound_content(frame, (0, 0))
    assert not any("input touchscreen" in " ".join(call) for call in calls)

def test_pc_foreground_request_does_not_silently_change_channels(pc):
    game, _, _ = pc
    frame = game.capture_bound_content()
    game.set_input_mode(pc_window.PC_INPUT_FOREGROUND)
    with pytest.raises(SceneEvidenceUnconfirmed, match="窗口身份的内容点击通道"):
        game.click_bound_content(frame, (0, 0))
    game._user32.SetCursorPos.assert_not_called()
    game._user32.PostMessageW.assert_not_called()
    game._user32.SendInput.assert_not_called()


@pytest.mark.skipif(os.name == "nt" or not shutil.which("sha256sum"), reason="POSIX shell harness")
@pytest.mark.parametrize("action", ["tap", "back", "swipe"])
def test_adb_generated_remote_guard_checks_boot_pid_and_foreground_before_input(adb, tmp_path, action):
    window, calls, _ = adb
    frame = window.capture_bound_content()
    if action == "back":
        window.back_bound_content(frame)
    elif action == "swipe":
        window.swipe_bound_content(frame, (0, 1079), (1919, 0), 350, check_stop=lambda: None)
    else:
        window.click_bound_content(frame, (0, 0))
    script = calls[-1][3]
    boot = tmp_path / "boot"
    boot.write_bytes(BOOT + b"\n")
    script = script.replace("/proc/sys/kernel/random/boot_id", str(boot), 1)
    for name, content in {
        "pidof": 'printf "%s\n" "$TEST_PID"',
        "dumpsys": (
            'if [ "$1" = "window" ]; then '
            'printf "mTopFocusedDisplayId=%s\n" "$TEST_DISPLAY"; '
            'printf "mCurrentFocus=Window{ u0 %s/.Activity }\n" "$TEST_FOCUS"; '
            'if [ "$TEST_MULTI" = 1 ]; then printf "mCurrentFocus=Window{ u0 other/.Activity }\n"; fi; '
            'else printf "Viewport INTERNAL: displayId=0, uniqueId=local:%s, port=0, orientation=%s, " "$TEST_PHYSICAL" "$TEST_ROTATION"; '
            'printf "logicalFrame=[0, 0, 1920, 1080], physicalFrame=[0, 0, 1920, 1080], deviceSize=[1920, 1080]\n"; fi'
        ),
        "input": 'printf "%s" "$*"',
    }.items():
        path = tmp_path / name
        path.write_text(f"#!/bin/sh\n{content}\n", encoding="utf-8")
        path.chmod(0o700)

    def run(pid="4321", focus=GAME_PACKAGES[0], display="0", rotation="0", multi="0", physical="518"):
        return subprocess.run(
            ["/bin/sh", "-c", script],
            env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}",
                 "TEST_PID": pid, "TEST_FOCUS": focus, "TEST_DISPLAY": display,
                 "TEST_ROTATION": rotation, "TEST_MULTI": multi, "TEST_PHYSICAL": physical},
            capture_output=True, text=True, check=False,
        )

    good = run()
    expected = {
        "back": "keyboard -d 0 keyevent 4",
        "tap": "touchscreen -d 0 tap 0 0",
        "swipe": "touchscreen -d 0 swipe 0 1079 1919 0 350",
    }[action]
    assert (good.returncode, good.stdout) == (0, expected)
    wrong_pid = run(pid="8765")
    assert (wrong_pid.returncode, wrong_pid.stdout) == (43, "")
    wrong_app = run(focus="com.example.other")
    assert (wrong_app.returncode, wrong_app.stdout) == (44, "")
    for kwargs, code in (({"display": "2"}, 44), ({"multi": "1"}, 44), ({"rotation": "1"}, 45), ({"physical": "519"}, 45)):
        rejected = run(**kwargs)
        assert (rejected.returncode, rejected.stdout) == (code, "")
    boot.write_bytes(b"aaaaaaaa-9be6-4332-a53b-829be93e2ec5\n")
    wrong_boot = run()
    assert (wrong_boot.returncode, wrong_boot.stdout) == (42, "")

def test_pc_window_recycled_after_down_does_not_send_up_to_new_owner(pc):
    game, state, _ = pc
    frame = game.capture_bound_content()

    def post_message(_window, message, *_args):
        if message == pc_window._WM_LBUTTONDOWN:
            state["started"] = 999.0
        return 1

    game._user32.PostMessageW.side_effect = post_message
    with pytest.raises(PurchaseReceiptUnclear, match="点击结果待确认"):
        game.click_bound_content(frame, (0, 0))
    assert [call.args[1] for call in game._user32.PostMessageW.call_args_list] == [
        pc_window._WM_MOUSEMOVE, pc_window._WM_LBUTTONDOWN,
    ]

@pytest.fixture(scope="module")
def actual_lobby_render():
    path = Path(__file__).parent / "fixtures" / "epic7_navigation" / "lobby_bright_illustration_live_20261215.png"
    bgr = imread(path)
    assert bgr is not None
    return frame_geometry.render_view(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_bound_pair_on_archived_lobby_is_read_only_and_has_no_input_authority(
    backend, pc, adb, actual_lobby_render,
):
    from auto_game_unified.tools.frame_geometry_check import inspect_native_lobby_battle

    if backend == "pc":
        window, _, _ = pc
        window._find_window.side_effect = [123, 123, 123]
        window._capture_client_bitblt.return_value = actual_lobby_render
    else:
        window, calls, state = adb
        _, png = cv2.imencode(".png", cv2.cvtColor(actual_lobby_render, cv2.COLOR_RGB2BGR))
        state["png"] = png.tobytes()

    previously_armed = window.capture_bound_content()
    pair = window.capture_matching_content_pair()
    assert pair.first is not pair.second
    assert not pair.first.rgb.flags.writeable and not pair.second.rgb.flags.writeable
    assert not np.shares_memory(pair.first.rgb, pair.second.rgb)

    # Replay the actual archived image in two backend samples, not two live captures.
    for frame in (pair.first, pair.second):
        report = inspect_native_lobby_battle(frame.rgb, backend=backend)
        assert report["status"] == "same_fallback_and_point"
        assert report["verified_point_in_content"] == [1818, 486]

    # Pair frames never arm a new click; the preexisting ticket is also invalid.
    for frame in (previously_armed, pair.first, pair.second):
        with pytest.raises(SceneEvidenceUnconfirmed, match="没有同一后端"):
            window.click_bound_content(frame, (1818, 486))
    if backend == "pc":
        assert window._capture_client_bitblt.call_count == 3
        window._user32.PostMessageW.assert_not_called()
        window._user32.SetCursorPos.assert_not_called()
    else:
        assert sum(call[2:3] == ["exec-out"] for call in calls) == 3
        assert not any("input touchscreen" in " ".join(call) for call in calls)


def test_pc_read_only_pair_refuses_a_new_hwnd_when_game_process_is_the_same(pc):
    window, state, _ = pc
    window._find_window.side_effect = [123, 124]

    def get_same_owner(_hwnd, pointer):
        ctypes.cast(pointer, ctypes.POINTER(ctypes.c_ulong)).contents.value = state["pid"]
        return 50

    window._user32.GetWindowThreadProcessId.side_effect = get_same_owner
    with pytest.raises(SceneEvidenceUnconfirmed, match="目标已变化"):
        window.capture_matching_content_pair()
    window._user32.PostMessageW.assert_not_called()
    assert [call.args[0] for call in window._capture_client_bitblt.call_args_list] == [123, 124]


@pytest.mark.parametrize(("changed", "value"), [("transport", 12), ("physical_id", b"999")])
def test_adb_read_only_pair_refuses_transport_or_physical_display_change(adb, changed, value):
    window, calls, state = adb
    state["after_capture"] = lambda: state.__setitem__(changed, value)
    with pytest.raises(SceneEvidenceUnconfirmed, match="目标已变化"):
        window.capture_matching_content_pair()
    transport_ids = [call[1] for call in calls if call[2:3] == ["exec-out"]]
    assert transport_ids == (["11", "12"] if changed == "transport" else ["11", "11"])
    assert not any("input touchscreen" in " ".join(call) for call in calls)


def test_pair_rejects_first_frame_expiring_while_second_is_still_fresh():
    rgb = np.zeros((1080, 1920, 3), dtype=np.uint8)
    frames = iter(((rgb, "same-target", 1.0), (rgb, "same-target", 4.0)))
    # First capture is fresh when tested, then ages past 5 s during the second.
    with (
        patch("auto_game_unified.core.content_target.perf_counter", side_effect=[1.5, 6.1]),
        pytest.raises(SceneEvidenceUnconfirmed, match="截图已过期"),
    ):
        observe_content_pair(lambda: next(frames))


def test_pair_freezes_first_observation_before_reusing_capture_buffer():
    shared = np.zeros((1080, 1920, 3), dtype=np.uint8)
    sequence = iter((1, 2))

    def capture():
        number = next(sequence)
        shared[0, 0] = number
        return shared, "same-target", float(number)

    with patch("auto_game_unified.core.content_target.perf_counter", return_value=2.5):
        pair = observe_content_pair(capture)
    assert pair.first.rgb[0, 0].tolist() == [1, 1, 1]
    assert pair.second.rgb[0, 0].tolist() == [2, 2, 2]


def test_pair_refuses_duplicate_or_reversed_sample_timestamp():
    rgb = np.zeros((1080, 1920, 3), dtype=np.uint8)
    for second in (1.0, 0.9):
        captures = iter(((rgb, "same-target", 1.0), (rgb, "same-target", second)))
        with (
            patch("auto_game_unified.core.content_target.perf_counter", return_value=2.0),
            pytest.raises(SceneEvidenceUnconfirmed, match="未取得第二次抓图"),
        ):
            observe_content_pair(captures.__next__)

def test_adb_bound_back_can_be_used_by_runtime_without_replay(adb):
    window, calls, _ = adb
    frame = window.capture_bound_content()
    runtime = Runtime(window.capture, window.click, back=lambda: window.back_bound_content(frame))
    runtime.back("受控返回大厅")
    assert calls[-1][:3] == ["-t", "11", "shell"]
    assert calls[-1][3].endswith("exec input keyboard -d 0 keyevent 4")
    with pytest.raises(SceneEvidenceUnconfirmed):
        runtime.back("不重复返回")
    assert sum("keyevent 4" in " ".join(call) for call in calls) == 1
    assert not any(call[0] == "-s" for call in calls)


@pytest.mark.parametrize("failure", ["transport_changed", "android_guard", "stale_frame"])
def test_adb_bound_back_does_not_fall_back_or_retry(adb, failure):
    window, calls, state = adb
    frame = window.capture_bound_content()
    if failure == "transport_changed":
        state["transport"] += 1
    elif failure == "android_guard":
        state["dispatch_code"] = 44  # remote shell refuses focus, before executing keyevent
    with patch.object(window._bound_content, "check_age", wraps=window._bound_content.check_age) as check_age:
        if failure == "stale_frame":
            check_age.side_effect = SceneEvidenceUnconfirmed("截图已过期")
        with pytest.raises(RuntimeError):
            window.back_bound_content(frame)
    with pytest.raises(SceneEvidenceUnconfirmed):
        window.back_bound_content(frame)
    expected_remote_attempts = 1 if failure == "android_guard" else 0
    assert sum("keyevent 4" in " ".join(call) for call in calls) == expected_remote_attempts
    assert not any(call[0] == "-s" for call in calls)


def test_adb_bound_back_rejects_both_frames_from_the_read_only_pair(adb):
    window, calls, _ = adb
    pair = window.capture_matching_content_pair()
    for frame in (pair.first, pair.second):
        with pytest.raises(SceneEvidenceUnconfirmed):
            window.back_bound_content(frame)
    assert not any("keyevent 4" in " ".join(call) for call in calls)

def _gesture(window, frame, *, check_stop=lambda: None):
    window.swipe_bound_content(frame, (0, 1079), (1919, 0), 350, check_stop=check_stop)


def _swipe_commands(calls):
    return [call for call in calls if "swipe" in " ".join(call)]


def test_adb_bound_swipe_calls_only_the_pinned_transport_and_uses_raw_corners(adb):
    window, calls, _ = adb
    frame = window.capture_bound_content()
    runtime = Runtime(
        window.capture, window.click,
        swipe=lambda start, end, ms: window.swipe_bound_content(
            frame, start, end, ms, check_stop=runtime.check_stop,
        ),
    )
    runtime.swipe((0, 1079), (1919, 0), 350, "bound-scroll")
    commands = _swipe_commands(calls)
    assert len(commands) == 1
    assert commands[0][:3] == ["-t", "11", "shell"]
    assert commands[0][3].endswith("exec input touchscreen -d 0 swipe 0 1079 1919 0 350")
    assert '[ "$physical" = "518" ]' in commands[0][3]
    with pytest.raises(SceneEvidenceUnconfirmed):
        runtime.swipe((0, 1079), (1919, 0), 350, "refuse-replay")
    assert len(_swipe_commands(calls)) == 1
    assert not any(call[0] == "-s" for call in calls)


@pytest.mark.parametrize(("start", "end", "duration", "error"), [
    ((0, 1080), (0, 0), 300, RuntimeError),
    ((0, 0), (1920, 0), 300, RuntimeError),
    ((-1, 0), (0, 0), 300, RuntimeError),
    ((0, 0), (False, 1), 300, RuntimeError),
    ((0, 0), (0, 1), 0, ValueError),
    ((0, 0), (0, 1), -1, ValueError),
    ((0, 0), (0, 1), 3.5, ValueError),
    ((0, 0), (0, 1), True, ValueError),
])
def test_adb_bound_swipe_rejects_either_bad_endpoint_or_duration(adb, start, end, duration, error):
    window, calls, _ = adb
    frame = window.capture_bound_content()
    before = calls.copy()
    with pytest.raises(error):
        window.swipe_bound_content(frame, start, end, duration, check_stop=lambda: None)
    with pytest.raises(SceneEvidenceUnconfirmed):
        _gesture(window, frame)
    assert calls == before


@pytest.mark.parametrize("failure", ["transport", "late_stop", "initial_stop", "late_age"])
def test_adb_bound_swipe_rejects_lost_identity_or_stop_before_shell_dispatch(adb, failure):
    window, calls, state = adb
    frame = window.capture_bound_content()
    stopped = failure == "initial_stop"
    clock = {"offset": 0.0}

    def check_stop():
        if stopped:
            raise ManualStop()

    def after_discovery():
        nonlocal stopped
        stopped = failure == "late_stop"
        if failure == "late_age":
            clock["offset"] = 6.0

    if failure == "transport":
        state["transport"] += 1
    state["after_discovery"] = after_discovery
    from auto_game_unified.core import content_target

    clock_fn = content_target.perf_counter
    with patch.object(content_target, "perf_counter", side_effect=lambda: clock_fn() + clock["offset"]):
        expected = ManualStop if "stop" in failure else RuntimeError
        with pytest.raises(expected):
            _gesture(window, frame, check_stop=check_stop)
    with pytest.raises(SceneEvidenceUnconfirmed):
        _gesture(window, frame)
    assert not _swipe_commands(calls)
    assert not any(call[0] == "-s" for call in calls)


def test_adb_bound_swipe_does_not_repeat_a_rejected_remote_guard(adb):
    window, calls, state = adb
    frame = window.capture_bound_content()
    state["dispatch_code"] = 45  # remote viewport/physical display guard; no gesture delivered
    with pytest.raises(RuntimeError, match="未重试"):
        _gesture(window, frame)
    with pytest.raises(SceneEvidenceUnconfirmed):
        _gesture(window, frame)
    assert len(_swipe_commands(calls)) == 1  # one shell invocation, stopped before fake input
    assert not any(call[0] == "-s" for call in calls)

def _battle_menu_capture():
    path = Path(__file__).parent / "fixtures" / "epic7_navigation" / "expedition_battle_menu.png"
    bgr = imread(path)
    assert bgr is not None
    return frame_geometry.render_view(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))


def _bound_lobby_hop(adb, lobby, destination, *, invalidate=None, land=True):
    """Replay just Expedition's actual first navigation step through bound ADB."""
    from auto_game_unified.games.epic7.lobby_text_evidence import locate_battle_in_render
    from auto_game_unified.games.epic7.modes import MODE_SPECS
    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
    from auto_game_unified.games.epic7.navigation_plan import NavigationPlan

    window, calls, state = adb
    step = MODE_SPECS["expedition"].navigation_plan.steps[0]
    assert step.source == "lobby" and step.anchor == "lobby_battle"
    plan = NavigationPlan("bound-battle-menu-hop", (step,))
    initial = "lobby"
    frames = {}
    for name, rgb in ((initial, lobby), ("destination", destination)):
        ok, png = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
        assert ok
        frames[name] = (png.tobytes(), frame_geometry.embed_render_frame(rgb))
    state["png"] = frames[initial][0]
    captures, logs = [], []
    clock = 0.0
    phase = initial

    def sleep(seconds):
        nonlocal clock
        clock += seconds

    def on_dispatch():
        nonlocal phase
        if land:
            phase = "destination"
            state["png"] = frames[phase][0]

    state["after_dispatch"] = on_dispatch

    def capture():
        ticket = window.capture_bound_content()
        # Feed normal page observation the very same pixels as the native ticket.
        canvas = frames[phase][1]
        assert np.array_equal(ticket.rgb, frame_geometry.render_view(canvas))
        captures.append((phase, ticket))
        return canvas

    def dispatch(legacy_point):
        source, ticket = captures[-1]
        assert source == "lobby" and navigator.observe(frames[source][1]).name == "lobby"
        match = locate_battle_in_render(ticket.rgb, navigator.templates.lobby_battle)
        assert match is not None
        dx, dy = navigator._click_offset(step.anchor)
        native_point = (match.center[0] + dx, match.center[1] + dy)
        # Oracle comparison only: the actual tap is not calculated from the legacy point.
        assert native_point == frame_geometry.to_render_point(legacy_point) == (1818, 486)
        if invalidate == "intervening capture":
            window.capture_bound_content()
        elif invalidate == "other transport":
            state["transport"] = 12
        window.click_bound_content(ticket, native_point)

    runtime = Runtime(capture, dispatch, emit=logs.append, monotonic=lambda: clock)
    navigator = Epic7Navigator(
        build_navigation_templates(Path(__file__).resolve().parents[1] / "games/epic7/templates"),
        runtime, sleep=sleep, transition_frames=2,
    )
    return navigator, plan, runtime, calls, captures, logs


def test_adb_bound_lobby_battle_hop_confirms_actual_destination_on_same_client(adb, actual_lobby_render):
    navigator, plan, runtime, calls, captures, logs = _bound_lobby_hop(
        adb, actual_lobby_render, _battle_menu_capture(),
    )
    navigator.navigate(plan.mode, plan=plan)
    actions = [call for call in calls if "input touchscreen" in " ".join(call)]
    assert len(actions) == 1 and actions[0][:3] == ["-t", "11", "shell"]
    assert actions[0][3].endswith("exec input touchscreen -d 0 tap 1818 486")
    assert all(call[1] == "11" for call in calls if call[0] == "-t")
    assert not any(call[0] == "-s" for call in calls)
    assert [phase for phase, _ in captures[-2:]] == ["destination", "destination"]
    assert captures[-1][1] is not captures[-2][1]
    assert navigator.observe(runtime.last_frame()).name in plan.steps[0].targets
    assert any("状态=转场确认" in line for line in logs)
    assert any("状态=导航完成" in line for line in logs)


@pytest.mark.parametrize("invalidate", ["intervening capture", "other transport"])
def test_adb_bound_lobby_hop_refuses_displaced_source_without_input(adb, actual_lobby_render, invalidate):
    navigator, plan, _, calls, captures, logs = _bound_lobby_hop(
        adb, actual_lobby_render, _battle_menu_capture(), invalidate=invalidate,
    )
    with pytest.raises(RuntimeError, match="没有同一后端|目标已变化"):
        navigator.navigate(plan.mode, plan=plan)
    assert not any("input touchscreen" in " ".join(call) for call in calls)
    assert not any(call[0] == "-s" for call in calls)
    assert all(name == "lobby" for name, _ in captures)
    assert not any("状态=导航完成" in line for line in logs)


def test_adb_bound_lobby_hop_does_not_accept_shell_ack_without_destination(adb, actual_lobby_render):
    navigator, plan, _, calls, captures, logs = _bound_lobby_hop(
        adb, actual_lobby_render, _battle_menu_capture(), land=False,
    )
    with pytest.raises(RuntimeError, match="导航转场.*失败"):
        navigator.navigate(plan.mode, plan=plan)
    assert any("input touchscreen" in " ".join(call) for call in calls)
    assert all(name == "lobby" for name, _ in captures)
    assert not any("状态=转场确认" in line or "状态=导航完成" in line for line in logs)
