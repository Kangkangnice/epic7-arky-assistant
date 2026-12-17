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

from auto_game_unified.core import pc_window
from auto_game_unified.core.content_target import BoundContentFrame
from auto_game_unified.core.emulator_adb import GAME_PACKAGES, AdbDeviceSpec, AdbEmulatorClient
from auto_game_unified.core.pc_window import Epic7PcWindow, WindowRect
from auto_game_unified.core.runtime import ManualStop, PurchaseReceiptUnclear, SceneEvidenceUnconfirmed
from auto_game_unified.core.window import Epic7Window


BOOT = b"12fafdd5-9be6-4332-a53b-829be93e2ec5"


@pytest.fixture
def adb():
    calls = []
    state = {"transport": 11, "dispatch_code": 0, "physical_id": b"518"}
    bgr = np.zeros((1080, 1920, 3), dtype=np.uint8)
    bgr[0, 0] = [3, 2, 1]
    _, png = cv2.imencode(".png", bgr)

    def runner(_adb, args):
        calls.append(args)
        if args == ["devices", "-l"]:
            output = f"List of devices attached\nemulator-5554 device transport_id:{state['transport']}\n"
            return subprocess.CompletedProcess(args, 0, output.encode(), b"")
        if args[2:] == ["shell", "cat", "/proc/sys/kernel/random/boot_id"]:
            return subprocess.CompletedProcess(args, 0, BOOT, b"")
        if args[2] == "exec-out":
            return subprocess.CompletedProcess(args, 0, state["physical_id"] + b"\n" + png.tobytes(), b"")
        if args[2] == "shell" and args[3].endswith("exec input touchscreen -d 0 tap 0 0"):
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
def test_adb_generated_remote_guard_checks_boot_pid_and_foreground_before_input(adb, tmp_path):
    window, calls, _ = adb
    window.click_bound_content(window.capture_bound_content(), (0, 0))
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
        path.write_text(f"#!/bin/sh\n{content}\n")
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
    assert (good.returncode, good.stdout) == (0, "touchscreen -d 0 tap 0 0")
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
