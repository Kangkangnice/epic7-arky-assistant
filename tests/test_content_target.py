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

from auto_game_unified.tools.lobby_battle_acceptance import make_lobby_battle_review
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
    state = {"transport": 11, "dispatch_code": 0, "physical_id": b"518", "window_session": b"a11:4321:u0a10178"}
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
            response = state["physical_id"] + b"|" + state["window_session"] + b"\n" + state["png"]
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


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("attempt", ["click", "swipe", "duration"])
def test_invalid_default_attempt_still_cancels_a_pending_bound_frame(pc, adb, backend, attempt):
    window = pc[0] if backend == "pc" else adb[0]
    frame = window.capture_bound_content()
    with pytest.raises((RuntimeError, ValueError)):
        if attempt == "click":
            window.click_content((-1, 0))
        elif attempt == "swipe":
            window.swipe_content((0, 0), (0, 1080), 100)
        else:
            window.swipe_content((0, 0), (0, 10), 0)
    with pytest.raises(SceneEvidenceUnconfirmed, match="没有同一后端"):
        window.click_bound_content(frame, (0, 0))
    pc[0]._user32.PostMessageW.assert_not_called()
    assert not any("exec input" in " ".join(command) for command in adb[1])


def test_task_preview_does_not_authorize_or_keep_an_old_action(adb):
    window, calls, _ = adb
    window.bind_task_input(lambda: None)
    window.capture_content()
    assert window.capture_task_preview().shape == (1080, 1920, 3)
    with pytest.raises(SceneEvidenceUnconfirmed):
        window.back()
    assert not any("exec input" in " ".join(command) for command in calls)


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
    assert "pidof" not in operations[-1][3] and "mCurrentFocus" in operations[-1][3]
    assert '[ "$session" = "a11:4321:u0a10178" ]' in operations[-1][3]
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
    game._user32.GetWindowLongW.return_value = 0x00C00000
    game._user32.IsIconic.return_value = False
    game._user32.GetWindowThreadProcessId.side_effect = process_id
    game._user32.GetForegroundWindow.return_value = 999
    monkeypatch.setattr(pc_window.psutil, "Process",
                        lambda _: MagicMock(create_time=lambda: state["started"]))
    monkeypatch.setattr(game, "_rect", lambda _hwnd, **_kwargs: state["rect"])
    monkeypatch.setattr(game, "_find_window", MagicMock(side_effect=[hwnd]))
    game._wgc = MagicMock(hwnd=hwnd, active=True)
    game._test_capture = MagicMock(return_value=raw)

    def read(hwnd):
        if game._wgc.hwnd != hwnd:
            game._wgc = MagicMock(hwnd=hwnd, active=True)
        rgb = game._test_capture(hwnd)
        return None if rgb is None else (rgb, game._wgc)

    monkeypatch.setattr(game, "_read_client_wgc", read)
    monkeypatch.setattr(game, "_ensure_input_allowed", MagicMock())
    return game, state, raw


@pytest.mark.parametrize("message", [pc_window._WM_LBUTTONDOWN, 0x0100])
def test_task_input_never_releases_to_a_recycled_window(pc, message):
    game, state, _ = pc
    game._find_window.side_effect = None
    game._find_window.return_value = 123
    game.bind_task_input(lambda: None)
    with pytest.raises(SceneEvidenceUnconfirmed):
        game.back()
    game.capture_content()

    def post(hwnd, msg, key, point):
        if msg == message:
            state["started"] += 1
        return True

    game._user32.PostMessageW.side_effect = post
    with pytest.raises((PurchaseReceiptUnclear, SceneEvidenceUnconfirmed)):
        if message == 0x0100:
            game.back()
        else:
            game.click_content((100, 100))
    posts = game._user32.PostMessageW.call_args_list
    assert posts[-1].args[1] == message
    state["started"] -= 1
    with pytest.raises(SceneEvidenceUnconfirmed):
        game.back()
    assert len(posts) == (1 if message == 0x0100 else 2)


def test_pc_bound_click_sends_to_the_capture_hwnd_without_reselecting(pc):
    game, _, raw = pc
    frame = game.capture_bound_content()
    raw[0, 0] = 255
    assert not frame.rgb.flags.writeable and not frame.rgb[0, 0].any()
    game.click_bound_content(frame, (1919, 1079))
    game._find_window.assert_called_once_with()
    game._test_capture.assert_called_once_with(123)
    game._user32.SetCursorPos.assert_not_called()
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


def test_pc_display_mode_change_invalidates_bound_click_at_same_origin(pc, monkeypatch):
    game, state, _ = pc
    monkeypatch.setattr(game, "_check_display_mode", MagicMock(return_value=state["rect"]))
    frame = game.capture_bound_content()
    game._check_display_mode.return_value = None
    with pytest.raises(SceneEvidenceUnconfirmed):
        game.click_bound_content(frame, (100, 100))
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
    def post(_hwnd, message, *_args):
        assert message == pc_window._WM_MOUSEMOVE
        state["pid"] = 2000
        return 1

    game._user32.PostMessageW.side_effect = post
    with pytest.raises(SceneEvidenceUnconfirmed):
        game.click_bound_content(frame, (0, 0))
    game._user32.PostMessageW.assert_called_once()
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
    with pytest.raises(SceneEvidenceUnconfirmed, match="没有同一后端"):
        game.click_bound_content(frame, (0, 0))
    game._user32.SetCursorPos.assert_not_called()
    game._user32.PostMessageW.assert_not_called()
    game._user32.SendInput.assert_not_called()


@pytest.mark.skipif(os.name != "nt" and not shutil.which("sha256sum"), reason="POSIX shell harness")
@pytest.mark.parametrize("action", ["read", "tap", "back", "swipe"])
def test_adb_generated_remote_guard_checks_boot_window_session_and_foreground_before_input(adb, tmp_path, action):
    window, calls, _ = adb
    frame = window.capture_bound_content()
    if action == "back":
        window.back_bound_content(frame)
    elif action == "swipe":
        window.swipe_bound_content(frame, (0, 1079), (1919, 0), 350, check_stop=lambda: None)
    elif action == "tap":
        window.click_bound_content(frame, (0, 0))
    script = calls[-1][3]
    assert "pidof" not in script
    boot = tmp_path / "boot"
    boot.write_bytes(BOOT + b"\n")
    script = script.replace("/proc/sys/kernel/random/boot_id", "./boot", 1)
    shell = Path("/bin/sh")
    if os.name == "nt":
        shell = Path(shutil.which("git")).parent.parent / "usr" / "bin" / "sh.exe"
    assert shell.is_file(), "Windows 下需要 Git for Windows 自带的 sh"
    script = 'PATH="$PWD:/usr/bin:/bin"; ' + script
    for name, content in {
        "pidof": 'exit 99',
        "dumpsys": (
            'if [ "$1" = "window" ]; then '
            'if [ "$TEST_DISPLAY" != missing ]; then printf "mTopFocusedDisplayId=%s\n" "$TEST_DISPLAY"; fi; '
            'if [ "$TEST_FOCUS" != missing ]; then '
            'printf "mCurrentFocus=Window{%s u0 %s/.Activity}\n" "$TEST_WIN" "$TEST_FOCUS"; fi; '
            'if [ "$TEST_MULTI" = 1 ]; then printf "mCurrentFocus=Window{f9 u0 other/.Activity}\n"; fi; '
            'if [ "$TEST_KEEP_WINDOW" = 1 ]; then '
            'printf "  Window #0 Window{%s u0 %s/.Activity}:\n" "$TEST_WIN" "$TEST_FOCUS"; '
            'printf "    mDisplayId=%s mSession=Session{%s %s:u0a10178} mClient=test\n" '
            '"$TEST_WINDOW_DISPLAY" "$TEST_SESSION" "$TEST_OWNER_PID"; '
            'printf "    mOwnerUid=10178 package=%s appop=NONE\n" "$TEST_OWNER_PKG"; fi; '
            'elif [ -n "$TEST_VIEWPORT" ]; then printf "%s\\n" "$TEST_VIEWPORT"; '
            'else printf "Viewport INTERNAL: displayId=0, uniqueId=local:%s, port=0, orientation=%s, " "$TEST_PHYSICAL" "$TEST_ROTATION"; '
            'printf "logicalFrame=[0, 0, 1920, 1080], physicalFrame=[0, 0, 1920, 1080], deviceSize=[1920, 1080]\n"; fi'
        ),
        "input": 'printf "%s" "$*"',
        "screencap": 'printf "SIM_PNG"',
    }.items():
        path = tmp_path / name
        path.write_text(f"#!/bin/sh\n{content}\n", encoding="utf-8")
        path.chmod(0o700)

    def run(pid="4321", focus=GAME_PACKAGES[0], display="0", rotation="0", multi="0", physical="518",
            session="a11", win="ab12", keep_window="1", owner_pkg=GAME_PACKAGES[0],
            window_display="0", viewport=""):
        return subprocess.run(
            [shell, "-c", script], cwd=tmp_path,
            env={**os.environ,
                 "TEST_OWNER_PID": pid, "TEST_FOCUS": focus, "TEST_DISPLAY": display,
                 "TEST_ROTATION": rotation, "TEST_MULTI": multi, "TEST_PHYSICAL": physical,
                 "TEST_SESSION": session, "TEST_WIN": win, "TEST_KEEP_WINDOW": keep_window,
                 "TEST_OWNER_PKG": owner_pkg,
                 "TEST_WINDOW_DISPLAY": window_display, "TEST_VIEWPORT": viewport},
            capture_output=True, text=True, check=False,
        )

    good = run()
    missing_display = run(display="missing")
    assert (missing_display.returncode, missing_display.stdout) == (good.returncode, good.stdout)
    for kwargs, code in (
        ({"display": ""}, 44),
        ({"display": "unknown"}, 44),
        ({"display": "2"}, 44),
        ({"display": "0\nmTopFocusedDisplayId=1"}, 44),
        ({"display": "missing", "focus": "com.other"}, 44),
        ({"display": "missing", "focus": "missing"}, 44),
        ({"display": "missing", "multi": "1"}, 44),
        ({"display": "missing", "window_display": "1"}, 46),
        ({"display": "missing", "keep_window": "0"}, 46),
        ({"display": "missing", "owner_pkg": "com.other"}, 46),
        ({"display": "missing", "rotation": "2"}, 45),
    ):
        rejected = run(**kwargs)
        assert (rejected.returncode, rejected.stdout.splitlines()[0]) == (code, f"ARKY_GUARD_{code}")
        assert rejected.stdout.splitlines()[1].startswith("ARKY_CHECK_")
    if action == "read":
        assert (good.returncode, good.stdout) == (0, "518|a11:4321:u0a10178\nSIM_PNG")
        compact = ("Viewport INTERNAL:displayId=0,uniqueId=local:518,port=0,orientation=0,"
                   "logicalFrame=[0,0,1920,1080],physicalFrame=[0,0,1920,1080],deviceSize=[1920,1080]")
        result = run(viewport=compact)
        assert (result.returncode, result.stdout) == (0, good.stdout)
        for invalid in (compact.replace("physicalFrame=[0,0,1920", "physicalFrame=[0,0,1280"),
                        compact + "\n" + compact.replace("INTERNAL", "EXTERNAL")):
            assert run(viewport=invalid).stdout.splitlines() == ["ARKY_GUARD_45",
                "ARKY_CHECK_viewport_count" if "\n" in invalid else "ARKY_CHECK_viewport_geometry"]
        # The first read learns the actual owner, independent of discovery order.
        new = run(pid="9876", session="b22")
        assert (new.returncode, new.stdout) == (0, "518|b22:9876:u0a10178\nSIM_PNG")
        for kwargs, code in (({"keep_window": "0"}, 46), ({"owner_pkg": "com.other"}, 46),
                             ({"focus": "com.other"}, 44), ({"display": "2"}, 44)):
            rejected = run(**kwargs)
            assert (rejected.returncode, rejected.stdout.splitlines()[0]) == (code, f"ARKY_GUARD_{code}")
            assert rejected.stdout.splitlines()[1].startswith("ARKY_CHECK_")
        return
    expected = {
        "back": "keyboard -d 0 keyevent 4",
        "tap": "touchscreen -d 0 tap 0 0",
        "swipe": "touchscreen -d 0 swipe 0 1079 1919 0 350",
    }[action]
    assert (good.returncode, good.stdout) == (0, expected)
    changed_window = run(win="cd34")
    assert (changed_window.returncode, changed_window.stdout) == (0, expected)
    for rotation in ("1", "3"):
        rotated = run(rotation=rotation)
        assert (rotated.returncode, rotated.stdout) == (0, expected)
    for kwargs, code in (({"pid": "8765"}, 46), ({"session": "b22"}, 46),
                         ({"keep_window": "0"}, 46), ({"owner_pkg": "com.other"}, 46),
                         ({"focus": "com.example.other"}, 44), ({"display": "2"}, 44),
                         ({"multi": "1"}, 44), ({"rotation": "2"}, 45), ({"physical": "519"}, 45)):
        rejected = run(**kwargs)
        assert (rejected.returncode, rejected.stdout.splitlines()[0]) == (code, f"ARKY_GUARD_{code}")
        assert rejected.stdout.splitlines()[1].startswith("ARKY_CHECK_")
    boot.write_bytes(b"aaaaaaaa-9be6-4332-a53b-829be93e2ec5\n")
    wrong_boot = run()
    assert (wrong_boot.returncode, wrong_boot.stdout) == (42, "ARKY_GUARD_42\nARKY_CHECK_boot_mismatch\n")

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
    frame = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    frame_geometry.require_render_frame(frame)
    return frame


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_bound_pair_on_archived_lobby_is_read_only_and_has_no_input_authority(
    backend, pc, adb, actual_lobby_render,
):
    from auto_game_unified.tools.frame_geometry_check import inspect_native_lobby_battle

    if backend == "pc":
        window, _, _ = pc
        window._find_window.side_effect = [123, 123, 123]
        window._test_capture.return_value = actual_lobby_render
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
        assert window._test_capture.call_count == 3
        window._user32.PostMessageW.assert_not_called()
        window._user32.SetCursorPos.assert_not_called()
    else:
        assert sum(call[2:3] == ["exec-out"] for call in calls) == 3
        assert not any("input touchscreen" in " ".join(call) for call in calls)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(
    "case", ["allow", "unknown", "obstructed", "tutorial", "full veto", "intervening capture", "target changed", "aged"],
)
def test_reviewed_pair_uses_exact_backend_or_sends_nothing(
    backend, case, pc, adb, actual_lobby_render,
):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.modes import MODE_SPECS
    from auto_game_unified.tools.frame_geometry_check import _read_only_navigator
    from auto_game_unified.tools.frame_geometry_pair import _foreground_reader

    step = MODE_SPECS["expedition"].navigation_plan.steps[0]
    assert step.source == "lobby" and step.anchor == "lobby_battle" and step.fixed_point is None
    if case == "tutorial" and backend == "emulator":
        pytest.skip("archived PC tutorial fixture has no emulator equivalent")
    navigator = _read_only_navigator(backend)
    foreground = _foreground_reader(backend)
    source_review = make_lobby_battle_review(navigator, foreground, step)
    if case == "obstructed":
        second_image = _battle_menu_capture("quick_menu_over_lobby.png")
    elif case == "unknown":
        second_image = _battle_menu_capture()
    elif case == "tutorial":
        path = Path(__file__).parent / "fixtures/epic7_global/tutorial_skip_pc_live_20261106.png"
        second_image = cv2.cvtColor(imread(path), cv2.COLOR_BGR2RGB)
        frame_geometry.require_render_frame(second_image)
    else:
        second_image = actual_lobby_render

    if backend == "pc":
        window, state, _ = pc
        window._find_window.side_effect = None
        window._find_window.return_value = 123
        window._test_capture.side_effect = [actual_lobby_render, second_image, actual_lobby_render]
    else:
        window, calls, state = adb

        def encode(image):
            ok, png = cv2.imencode(".png", cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
            assert ok
            return png.tobytes()

        state["png"] = encode(actual_lobby_render)
        state["after_capture"] = lambda: state.__setitem__("png", encode(second_image))
    reviewed = []

    def review(first, second):
        reviewed.extend((first, second))
        assert not np.shares_memory(first, second)
        assert all(not image.flags.writeable for image in reviewed)
        assert np.array_equal(first, actual_lobby_render) and np.array_equal(second, second_image)
        with matching_backend(backend):
            if case == "tutorial":
                assert foreground.inspect_original(second).name == "tutorial_skip"
                assert navigator._observe_page(second).name == "lobby"
            with patch.object(navigator, "_observe_page", wraps=navigator._observe_page) as full_reader:
                if case == "full veto":
                    with patch.object(foreground, "navigation_is_blocked", side_effect=(False, True)):
                        assert source_review(first, second) is None
                    point = None
                else:
                    point = source_review(first, second)
            if case == "allow":
                assert full_reader.called
            # Every full-page reading uses the unchanged original source frames.
            for observed in full_reader.call_args_list:
                frame = observed.args[0]
                frame_geometry.require_render_frame(frame)
                assert np.array_equal(frame, first) or np.array_equal(frame, second)
        if case in {"unknown", "obstructed", "tutorial", "full veto"}:
            assert point is None
            return None
        assert point == (1818, 486)
        if case == "intervening capture":
            window.capture_bound_content()
        if case == "target changed":
            state["pid" if backend == "pc" else "transport"] = 999
        return point

    if case == "allow":
        window.click_content_after_review(review)
    elif case == "aged":
        from time import perf_counter

        now = perf_counter()

        def clock():
            return now + 10 if reviewed else perf_counter()

        with patch("auto_game_unified.core.content_target.perf_counter", side_effect=clock):
            with pytest.raises(SceneEvidenceUnconfirmed, match="截图已过期"):
                window.click_content_after_review(review)
    elif case == "target changed" and backend == "emulator":
        with pytest.raises(RuntimeError, match="目标已变化"):
            window.click_content_after_review(review)
    else:
        with pytest.raises(SceneEvidenceUnconfirmed):
            window.click_content_after_review(review)

    assert len(reviewed) == 2
    if backend == "pc":
        expected = [123, 123, 123] if case == "allow" else []
        assert [post.args[0] for post in window._user32.PostMessageW.call_args_list] == expected
        window._user32.SendInput.assert_not_called()
    else:
        taps = [call for call in calls if "input touchscreen" in " ".join(call)]
        assert len(taps) == (1 if case == "allow" else 0)
        if taps:
            assert taps[0][:3] == ["-t", "11", "shell"]
            assert taps[0][3].endswith("exec input touchscreen -d 0 tap 1818 486")
    with pytest.raises(SceneEvidenceUnconfirmed, match="没有同一后端"):
        window.click_bound_content(BoundContentFrame(reviewed[1]), (1818, 486))


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("outcome", ["arrived", "still lobby", "other target"])
def test_reviewed_lobby_click_checks_arrival_on_dispatch_target(
    backend, outcome, pc, adb, actual_lobby_render, monkeypatch,
):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.modes import MODE_SPECS
    from auto_game_unified.tools.frame_geometry_check import _read_only_navigator
    from auto_game_unified.tools.frame_geometry_pair import _foreground_reader, _inspect_expected_page_pair

    first = _battle_menu_capture()
    second = _battle_menu_capture("battle_menu_season_tab_glow_live_20261210.png")
    assert not np.array_equal(first, second)
    if outcome == "still lobby":
        second = actual_lobby_render

    if backend == "pc":
        window, state, _ = pc
        window._find_window.side_effect = None
        window._find_window.return_value = 123
        window._test_capture.side_effect = [
            actual_lobby_render, actual_lobby_render, first, second,
        ]
    else:
        window, calls, state = adb

        def png(frame):
            ok, data = cv2.imencode(".png", cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
            assert ok
            return data.tobytes()

        state["png"] = png(actual_lobby_render)
        first_png, second_png = png(first), png(second)

        def land():
            state["png"] = first_png
            state["after_capture"] = lambda: state.__setitem__("png", second_png)

        state["after_dispatch"] = land

    step = MODE_SPECS["expedition"].navigation_plan.steps[0]
    assert "battle_menu" in step.targets
    guard = _foreground_reader(backend)
    navigator = _read_only_navigator(backend)
    with matching_backend(backend):
        observe_arrival = window.click_content_after_review(make_lobby_battle_review(navigator, guard, step))

    if outcome == "other target":
        state["pid" if backend == "pc" else "transport"] = 999
        with pytest.raises(SceneEvidenceUnconfirmed, match="原点击目标已变化"):
            observe_arrival()
    else:
        pair = observe_arrival()
        assert np.array_equal(pair.first.rgb, first)
        assert np.array_equal(pair.second.rgb, second)
        report = _inspect_expected_page_pair(pair, backend=backend, foreground_guard=guard, expected="battle_menu")
        assert report["status"] == (
            "same_battle_menu_anchors_for_comparison" if outcome == "arrived"
            else "expected_battle_menu_anchors_not_confirmed"
        )
        assert report["dispatch"] == "forbidden"
    with pytest.raises(SceneEvidenceUnconfirmed, match="到达验证已失效"):
        observe_arrival()
    if backend == "pc":
        assert [call.args[1] for call in window._user32.PostMessageW.call_args_list] == [
            pc_window._WM_MOUSEMOVE, pc_window._WM_LBUTTONDOWN, pc_window._WM_LBUTTONUP,
        ]
    else:
        assert sum("input touchscreen" in " ".join(call) for call in calls) == 1


def test_review_factory_refuses_route_step_variants_before_observing_any_image():
    from dataclasses import replace

    from auto_game_unified.games.epic7.modes import MODE_SPECS
    from auto_game_unified.tools.frame_geometry_check import _read_only_navigator
    from auto_game_unified.tools.frame_geometry_pair import _foreground_reader

    navigator = _read_only_navigator("emulator")
    guard = _foreground_reader("emulator")
    step = MODE_SPECS["expedition"].navigation_plan.steps[0]
    for variant in (
        replace(step, source="season_menu"),
        replace(step, fixed_point=(1818, 486)),
        replace(step, scroll_before_retry="list"),
        replace(step, targets=("expedition_home",)),
    ):
        with pytest.raises(ValueError, match="不是支持双帧复核"):
            make_lobby_battle_review(navigator, guard, variant)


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
    assert [call.args[0] for call in window._test_capture.call_args_list] == [123, 124]


@pytest.mark.parametrize(("changed", "value"), [("transport", 12), ("physical_id", b"999"), ("window_session", b"b22:4321:u0a10178")])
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
    runtime = Runtime(window.capture_content, window.click_content, back=lambda: window.back_bound_content(frame))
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
        lambda: frame.rgb, window.click_content,
        swipe=lambda start, end, ms: window.swipe_bound_content(
            frame, start, end, ms, check_stop=runtime.check_stop,
        ),
    )
    # Admit the very same pinned frame to Runtime; no additional backend capture.
    assert runtime.capture() is frame.rgb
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

def _battle_menu_capture(name="expedition_battle_menu.png"):
    path = Path(__file__).parent / "fixtures" / "epic7_navigation" / name
    bgr = imread(path)
    assert bgr is not None
    frame = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    frame_geometry.require_render_frame(frame)
    return frame


def _replay_bound_lobby_hop(window, frames, get_phase, before_dispatch):
    """Run Expedition's declared first step, not a hand-picked fake navigation path."""
    from auto_game_unified.games.epic7.lobby_text_evidence import locate_lobby_battle
    from auto_game_unified.games.epic7.modes import MODE_SPECS
    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
    from auto_game_unified.games.epic7.navigation_plan import NavigationPlan

    step = MODE_SPECS["expedition"].navigation_plan.steps[0]
    assert step.source == "lobby" and step.anchor == "lobby_battle"
    plan = NavigationPlan("bound-battle-menu-hop", (step,))
    captures, logs = [], []
    clock = 0.0

    def sleep(seconds):
        nonlocal clock
        clock += seconds

    def capture():
        ticket = window.capture_bound_content()
        phase = get_phase()
        # Normal route observation is bound to the original captured pixels.
        expected = frames[phase]
        frame_geometry.require_render_frame(ticket.rgb)
        assert np.array_equal(ticket.rgb, expected)
        captures.append((phase, ticket))
        return ticket.rgb

    def dispatch(point):
        source, ticket = captures[-1]
        assert source == "lobby" and navigator.observe(frames[source]).name == "lobby"
        match = locate_lobby_battle(ticket.rgb, navigator.templates.lobby_battle)
        assert match is not None
        dx, dy = navigator._click_offset(step.anchor)
        reviewed = (match.center[0] + dx, match.center[1] + dy)
        assert point == reviewed == (1818, 486)
        before_dispatch()
        window.click_bound_content(ticket, point)

    runtime = Runtime(capture, dispatch, emit=logs.append, monotonic=lambda: clock)
    navigator = Epic7Navigator(
        build_navigation_templates(Path(__file__).resolve().parents[1] / "games/epic7/templates"),
        runtime, sleep=sleep, transition_frames=2,
    )
    return navigator, plan, runtime, captures, logs


def _bound_lobby_hop(adb, lobby, destination, *, next_destination=None, invalidate=None, land=True):
    """Replay a declared first hop with an inert ADB runner and two archives."""
    window, calls, state = adb
    raw = {"lobby": lobby, "destination": destination}
    if next_destination is not None:
        raw["destination_stable"] = next_destination
    encoded = {}
    for name, rgb in raw.items():
        ok, png = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
        assert ok
        encoded[name] = png.tobytes()
    state["png"] = encoded["lobby"]
    phase = "lobby"

    def on_dispatch():
        nonlocal phase
        if land:
            phase = "destination"
            state["png"] = encoded[phase]

    state["after_dispatch"] = on_dispatch

    # The fake transport advances the image after returning the first landed
    # capture; the harness checks capture pixels against the phase it requested.
    def sampled_phase():
        nonlocal phase
        sampled = phase
        if phase == "destination" and next_destination is not None:
            phase = "destination_stable"
            state["png"] = encoded[phase]
        return sampled

    def before_dispatch():
        if invalidate == "intervening capture":
            window.capture_bound_content()
        elif invalidate == "other transport":
            state["transport"] = 12

    frames = raw
    navigator, plan, runtime, captures, logs = _replay_bound_lobby_hop(
        window, frames, sampled_phase, before_dispatch,
    )
    return navigator, plan, runtime, calls, captures, logs


def _assert_distinct_native_arrival(monkeypatch, navigator, plan, captures):
    assert [phase for phase, _ in captures[-2:]] == ["destination", "destination_stable"]
    first, second = (ticket.rgb for _, ticket in captures[-2:])
    assert not np.array_equal(first, second)

    for frame in (first, second):
        frame_geometry.require_render_frame(frame)
    pages = [navigator.observe_battle_menu_anchors_content(image).name for image in (first, second)]
    assert pages[0] == pages[1] == "battle_menu"
    assert pages[0] in plan.steps[0].targets


def test_adb_bound_lobby_battle_hop_confirms_actual_destination_on_same_client(
    adb, actual_lobby_render, monkeypatch,
):
    navigator, plan, runtime, calls, captures, logs = _bound_lobby_hop(
        adb, actual_lobby_render, _battle_menu_capture(),
        next_destination=_battle_menu_capture("battle_menu_season_tab_glow_live_20261210.png"),
    )
    navigator.navigate(plan.mode, plan=plan)
    actions = [call for call in calls if "input touchscreen" in " ".join(call)]
    assert len(actions) == 1 and actions[0][:3] == ["-t", "11", "shell"]
    assert actions[0][3].endswith("exec input touchscreen -d 0 tap 1818 486")
    assert all(call[1] == "11" for call in calls if call[0] == "-t")
    assert not any(call[0] == "-s" for call in calls)
    assert navigator.observe(runtime.last_frame()).name in plan.steps[0].targets
    _assert_distinct_native_arrival(monkeypatch, navigator, plan, captures)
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

@pytest.fixture
def pc_lobby_os(monkeypatch):
    """Fake Win32/psutil/GDI boundaries; leave the window adapter itself real."""
    from ctypes import wintypes
    from types import SimpleNamespace

    window = Epic7PcWindow(sleep_fn=lambda _: None)
    os_calls = window._user32 = MagicMock()
    state = {
        "hwnd": 123, "origin": (10, 20), "size": (1920, 1080),
        "phase": "lobby", "foreground": 999, "pid": 1000,
    }
    # Simulate enumeration without a Windows callback trampoline on Linux.
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *_types: lambda cb: cb, raising=False)
    monkeypatch.setattr(
        ctypes, "windll", SimpleNamespace(kernel32=MagicMock(), advapi32=MagicMock()), raising=False,
    )
    monkeypatch.setattr(
        pc_window.psutil, "Process",
        lambda _pid: SimpleNamespace(name=lambda: "epicseven.exe", create_time=lambda: 123.0),
    )
    os_calls.EnumWindows.side_effect = lambda cb, data: cb(state["hwnd"], data)
    os_calls.IsWindow.side_effect = lambda hwnd: hwnd == state["hwnd"]
    os_calls.GetWindowLongW.return_value = 0x00C00000
    os_calls.IsIconic.return_value = False
    title = "第七史詩"
    os_calls.GetWindowTextLengthW.return_value = len(title)

    def read_title(_hwnd, out, _size):
        out.value = title
        return len(out.value)

    def read_process(hwnd, pointer):
        assert hwnd == state["hwnd"]
        ctypes.cast(pointer, ctypes.POINTER(ctypes.c_ulong)).contents.value = state["pid"]
        return 50

    def read_rect(hwnd, pointer):
        assert hwnd == state["hwnd"]
        rect = ctypes.cast(pointer, ctypes.POINTER(wintypes.RECT)).contents
        rect.right, rect.bottom = state["size"]
        return 1

    def translate_point(hwnd, pointer):
        assert hwnd == state["hwnd"]
        point = ctypes.cast(pointer, ctypes.POINTER(wintypes.POINT)).contents
        point.x, point.y = state["origin"]
        return 1

    def read_cursor(pointer):
        cursor = ctypes.cast(pointer, ctypes.POINTER(wintypes.POINT)).contents
        cursor.x, cursor.y = 640, 480
        return 1

    os_calls.GetWindowTextW.side_effect = read_title
    os_calls.GetWindowThreadProcessId.side_effect = read_process
    os_calls.GetClientRect.side_effect = read_rect
    os_calls.ClientToScreen.side_effect = translate_point
    os_calls.GetCursorPos.side_effect = read_cursor
    os_calls.GetForegroundWindow.side_effect = lambda: state["foreground"]
    return window, os_calls, state


def _setup_bound_pc_lobby_hop(pc_lobby_os, lobby, destination, *, next_destination=None, changed=None, land=True):
    window, os_calls, state = pc_lobby_os
    rgb = {"lobby": lobby, "destination": destination}
    if next_destination is not None:
        rgb["destination_stable"] = next_destination
    frames = rgb
    window._wgc = MagicMock(hwnd=123, active=True)
    window._test_capture = MagicMock(side_effect=lambda hwnd: rgb[state["phase"]])
    window._read_client_wgc = lambda hwnd: (window._test_capture(hwnd), window._wgc)

    def post_message(hwnd, message, *_args):
        assert hwnd == 123
        if land and message == pc_window._WM_LBUTTONUP:
            state["phase"] = "destination"
        return 1

    os_calls.PostMessageW.side_effect = post_message

    def before_dispatch():
        if changed == "window replaced":
            state["hwnd"] = 124
        elif changed == "client moved":
            state["origin"] = (11, 20)
        elif changed == "client resized":
            state["size"] = (1919, 1080)
        elif changed == "projection failed":
            os_calls.ClientToScreen.side_effect = lambda *_: 0
        elif changed == "client rect query failed":
            os_calls.GetClientRect.side_effect = lambda *_: 0

    def sampled_phase():
        sampled = state["phase"]
        if sampled == "destination" and next_destination is not None:
            state["phase"] = "destination_stable"
        return sampled

    return _replay_bound_lobby_hop(window, frames, sampled_phase, before_dispatch)


def test_pc_bound_lobby_hop_confirms_actual_destination_on_same_hwnd(
    pc_lobby_os, actual_lobby_render, monkeypatch,
):
    navigator, plan, runtime, captures, logs = _setup_bound_pc_lobby_hop(
        pc_lobby_os, actual_lobby_render, _battle_menu_capture(),
        next_destination=_battle_menu_capture("battle_menu_season_tab_glow_live_20261210.png"),
    )
    window, os_calls, state = pc_lobby_os
    navigator.navigate(plan.mode, plan=plan)
    assert [call.args for call in window._test_capture.call_args_list] == [
        (123,),
    ] * len(captures)
    assert os_calls.EnumWindows.call_count == len(captures)  # No reselect during send.
    assert navigator.observe(runtime.last_frame()).name in plan.steps[0].targets
    _assert_distinct_native_arrival(monkeypatch, navigator, plan, captures)
    assert any("状态=转场确认" in line for line in logs)
    assert any("状态=导航完成" in line for line in logs)
    packed = (486 << 16) | 1818
    assert [call.args for call in os_calls.PostMessageW.call_args_list] == [
        (123, pc_window._WM_MOUSEMOVE, 0, packed),
        (123, pc_window._WM_LBUTTONDOWN, pc_window._MK_LBUTTON, packed),
        (123, pc_window._WM_LBUTTONUP, 0, packed),
    ]
    os_calls.SetCursorPos.assert_not_called()
    assert state["foreground"] == 999
    os_calls.SendInput.assert_not_called()
    os_calls.SetForegroundWindow.assert_not_called()


@pytest.mark.parametrize("changed", ["window replaced", "client moved", "client resized"])
def test_pc_bound_lobby_hop_refuses_changed_target_without_input(pc_lobby_os, actual_lobby_render, changed):
    navigator, plan, _, captures, logs = _setup_bound_pc_lobby_hop(
        pc_lobby_os, actual_lobby_render, _battle_menu_capture(), changed=changed,
    )
    window, os_calls, _ = pc_lobby_os
    with pytest.raises(SceneEvidenceUnconfirmed, match="窗口不可用|位置或进程已变化|客户区尺寸已变化"):
        navigator.navigate(plan.mode, plan=plan)
    assert all(phase == "lobby" for phase, _ in captures)
    assert all(call.args[0] == 123 for call in window._test_capture.call_args_list)
    assert os_calls.EnumWindows.call_count == len(captures)
    assert not any("状态=导航完成" in line for line in logs)
    os_calls.SetCursorPos.assert_not_called()
    os_calls.PostMessageW.assert_not_called()
    os_calls.SendInput.assert_not_called()
    os_calls.SetForegroundWindow.assert_not_called()


def test_pc_bound_lobby_hop_does_not_accept_message_ack_without_arrival(pc_lobby_os, actual_lobby_render):
    navigator, plan, _, captures, logs = _setup_bound_pc_lobby_hop(
        pc_lobby_os, actual_lobby_render, _battle_menu_capture(), land=False,
    )
    _, os_calls, _ = pc_lobby_os
    with pytest.raises(RuntimeError, match="导航转场.*失败"):
        navigator.navigate(plan.mode, plan=plan)
    assert os_calls.PostMessageW.call_count >= 3
    assert all(phase == "lobby" for phase, _ in captures)
    assert not any("状态=转场确认" in line or "状态=导航完成" in line for line in logs)
    os_calls.SendInput.assert_not_called()

@pytest.mark.parametrize(("changed", "reason"), [
    ("projection failed", "无法换算.*屏幕原点"),
    ("client rect query failed", "无法读取.*客户区"),
])
def test_pc_bound_lobby_hop_refuses_failed_client_geometry_from_zero_origin(
    pc_lobby_os, actual_lobby_render, changed, reason,
):
    _, os_calls, state = pc_lobby_os
    # With a genuine origin at (0, 0), a failed ClientToScreen leaves the zero
    # POINT looking like a perfectly unchanged origin unless its result is checked.
    state["origin"] = (0, 0)
    navigator, plan, _, captures, logs = _setup_bound_pc_lobby_hop(
        pc_lobby_os, actual_lobby_render, _battle_menu_capture(), changed=changed,
    )
    with pytest.raises(SceneEvidenceUnconfirmed, match=reason):
        navigator.navigate(plan.mode, plan=plan)
    assert all(phase == "lobby" for phase, _ in captures)
    assert not any("状态=导航完成" in line for line in logs)
    os_calls.SetCursorPos.assert_not_called()
    os_calls.PostMessageW.assert_not_called()
    os_calls.SendInput.assert_not_called()


@pytest.mark.parametrize("replaced_when", ("second sample", "review", "arrival"))
def test_pc_bound_route_rejects_a_restarted_wgc_session_on_same_hwnd(pc, replaced_when):
    game, _, raw = pc
    game._find_window.side_effect = None
    game._find_window.return_value = 123
    original = game._wgc

    def replace_session():
        game._wgc = MagicMock(hwnd=123, active=True)

    def grab(_):
        if replaced_when == "second sample" and game._test_capture.call_count == 2:
            replace_session()
        return raw

    def review(_first, _second):
        if replaced_when == "review":
            replace_session()
        return (0, 0)

    game._test_capture.side_effect = grab
    if replaced_when == "arrival":
        arrival = game.click_content_after_review(review)
        replace_session()
        with pytest.raises(SceneEvidenceUnconfirmed, match="到达验证的原点击目标已变化"):
            arrival()
        assert [call.args[1] for call in game._user32.PostMessageW.call_args_list] == [
            pc_window._WM_MOUSEMOVE, pc_window._WM_LBUTTONDOWN, pc_window._WM_LBUTTONUP,
        ]
    else:
        with pytest.raises(SceneEvidenceUnconfirmed, match="目标已变化|会话已变化"):
            game.click_content_after_review(review)
        game._user32.PostMessageW.assert_not_called()
    assert game._wgc is not original
    game._user32.SetCursorPos.assert_not_called()
    game._user32.SetForegroundWindow.assert_not_called()


def test_pc_bound_route_does_not_reuse_an_old_frame_after_capture_timeout(pc, monkeypatch):
    game, _, raw = pc
    game._find_window.side_effect = None
    game._find_window.return_value = 123
    monkeypatch.setattr(game, "_capture_client_bitblt", MagicMock(side_effect=AssertionError))
    monkeypatch.setattr(game, "_capture_foreground", MagicMock(side_effect=AssertionError))
    game._test_capture.side_effect = [raw, None]
    review = MagicMock(return_value=(0, 0))
    with pytest.raises(SceneEvidenceUnconfirmed, match="新的后台画面"):
        game.click_content_after_review(review)
    review.assert_not_called()
    game._user32.PostMessageW.assert_not_called()


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("case", ["same", "denied", "truthy", "stop", "changed_after"])
def test_reviewed_back_is_single_use_and_same_target(backend, case, pc, adb):
    stop = MagicMock()
    review = MagicMock(return_value=case not in {"denied", "truthy"})
    if case == "truthy":
        review.return_value = 1  # Only the literal authorization is accepted.

    if backend == "pc":
        window, state, _ = pc
        window._find_window.side_effect = None
        window._find_window.return_value = 123
        window.set_capture_stop_check(stop)
        entry = window.back_content_after_review
    else:
        window, calls, state = adb
        entry = lambda authorize: window.back_content_after_review(authorize, check_stop=stop)  # noqa: E731

    if case == "stop":
        def stop_after_review(_first, _second):
            stop.side_effect = ManualStop
            return True

        review.side_effect = stop_after_review

    if case in {"denied", "truthy", "stop"}:
        error = ManualStop if case == "stop" else SceneEvidenceUnconfirmed
        with pytest.raises(error):
            entry(review)
    else:
        arrival = entry(review)
        if case == "changed_after":
            key = "started" if backend == "pc" else "transport"
            state[key] += 1
            with pytest.raises(SceneEvidenceUnconfirmed, match="原返回目标已变化"):
                arrival()
        else:
            pair = arrival()
            assert pair.first is not pair.second
            assert not pair.second.rgb.flags.writeable
        with pytest.raises(SceneEvidenceUnconfirmed, match="到达验证已失效"):
            arrival()

    review.assert_called_once()
    authorized = case in {"same", "changed_after"}
    if backend == "pc":
        assert [call.args for call in window._user32.PostMessageW.call_args_list] == (
            [(123, 0x0100, 0x1B, 0x00010001), (123, 0x0101, 0x1B, 0xC0010001)] if authorized else []
        )
        window._user32.SetCursorPos.assert_not_called()
        window._user32.SetForegroundWindow.assert_not_called()
    else:
        assert sum("keyevent 4" in " ".join(call) for call in calls) == int(authorized)
        assert not any(call[0] == "-s" for call in calls)


@pytest.mark.parametrize("case", ["moved", "new_process", "new_session", "recycled_on_key_down"])
def test_bound_pc_back_never_retargets_or_retries(pc, case):
    window, state, _ = pc
    frame = window.capture_bound_content()
    if case == "moved":
        state["rect"] = WindowRect(11, 20, 1920, 1080)
    elif case == "new_process":
        state["started"] += 1
    elif case == "new_session":
        window._wgc = MagicMock(hwnd=123, active=True)
    else:
        def post(_hwnd, _message, _key, _bits):
            state["started"] += 1
            return True

        window._user32.PostMessageW.side_effect = post

    with pytest.raises(SceneEvidenceUnconfirmed):
        window.back_bound_content(frame)
    with pytest.raises(SceneEvidenceUnconfirmed):
        window.back_bound_content(frame)
    assert [call.args[1] for call in window._user32.PostMessageW.call_args_list] == (
        [0x0100] if case == "recycled_on_key_down" else []
    )
    window._find_window.assert_called_once_with()
    window._user32.SetForegroundWindow.assert_not_called()


@pytest.mark.parametrize("case", [
    "valid", "invalid_start", "invalid_end", "duration", "mode", "stale", "resized",
    "stop_before_down", "stop_in_motion", "recycled_on_down", "session_changed",
])
def test_bound_pc_swipe_stays_on_one_target_and_releases_only_original_owner(pc, case):
    window, state, _ = pc
    frame = window.capture_bound_content()
    start, end, duration = (0, 1079), (1919, 0), 32
    stopped = False

    def stop():
        if stopped:
            raise ManualStop()

    def post(_hwnd, message, flags, _point):
        nonlocal stopped
        if case == "stop_before_down" and message == pc_window._WM_MOUSEMOVE and not flags:
            stopped = True
        elif case == "stop_in_motion" and message == pc_window._WM_MOUSEMOVE and flags:
            stopped = True
        elif case == "recycled_on_down" and message == pc_window._WM_LBUTTONDOWN:
            state["started"] += 1
        return True

    window._user32.PostMessageW.side_effect = post
    error = SceneEvidenceUnconfirmed
    if case == "invalid_start":
        start = (-1, 0)
        error = RuntimeError
    elif case == "invalid_end":
        end = (1920, 0)
        error = RuntimeError
    elif case == "duration":
        duration = True
        error = ValueError
    elif case == "mode":
        window._input_mode = pc_window.PC_INPUT_FOREGROUND
    elif case == "stale":
        window._bound_content.check_age = MagicMock(side_effect=SceneEvidenceUnconfirmed("已过期"))
    elif case == "resized":
        state["rect"] = WindowRect(11, 20, 1920, 1080)
    elif case == "session_changed":
        window._wgc = MagicMock(hwnd=123, active=True)
    elif case.startswith("stop_"):
        error = ManualStop

    def swipe():
        window.swipe_bound_content(frame, start, end, duration, check_stop=stop)

    if case == "valid":
        swipe()
    else:
        with pytest.raises(error):
            swipe()
    with pytest.raises(SceneEvidenceUnconfirmed):
        swipe()

    start_pos, middle, end_pos = 1079 << 16, (540 << 16) | 960, 1919
    move, down, up, hold = (pc_window._WM_MOUSEMOVE, pc_window._WM_LBUTTONDOWN,
                             pc_window._WM_LBUTTONUP, pc_window._MK_LBUTTON)
    actions = [(123, move, 0, start_pos), (123, down, hold, start_pos),
               (123, move, hold, middle), (123, move, hold, end_pos), (123, up, 0, end_pos)]
    expected = {
        "valid": actions,
        "stop_before_down": actions[:1],
        "stop_in_motion": actions[:3] + [(123, up, 0, middle)],
        "recycled_on_down": actions[:2],
    }
    assert [call.args for call in window._user32.PostMessageW.call_args_list] == expected.get(case, [])
    window._find_window.assert_called_once_with()
    window._user32.SendInput.assert_not_called()
    window._user32.SetCursorPos.assert_not_called()
    window._user32.SetForegroundWindow.assert_not_called()


def test_adb_bound_click_stop_rechecked_after_revalidating_device(adb):
    window, calls, _ = adb
    frame = window.capture_bound_content()
    check_stop = MagicMock(side_effect=(None, ManualStop))
    with pytest.raises(ManualStop):
        window.click_bound_content(frame, (0, 0), check_stop=check_stop)
    assert check_stop.call_count == 2
    assert not any("input touchscreen" in " ".join(call) for call in calls)
    with pytest.raises(SceneEvidenceUnconfirmed):
        window.click_bound_content(frame, (0, 0), check_stop=check_stop)


def test_exact_measurements_reuse_only_the_same_frame_inputs():
    from auto_game_unified.core import matcher

    search = np.arange(8 * 8 * 3, dtype=np.uint8).reshape((8, 8, 3))
    template = search[:3, :3].copy()
    changed = search.copy()
    changed[1, 2, 0] ^= 1
    with patch.object(matcher, "_compute_best_match", wraps=matcher._compute_best_match) as compute:
        with matcher.FrameTemplateMeasurements().use():
            best = matcher.best_match(search, template)
            assert matcher.best_match(search.copy(), template.copy()) == best
            assert compute.call_count == 1
            matcher.best_match(changed, template)
            matcher.best_match(search, template, mode=matcher.MATCH_MODE_SMOOTH)
            assert compute.call_count == 3
        with matcher.FrameTemplateMeasurements().use():
            assert matcher.best_match(search, template) == best
        assert compute.call_count == 4


@pytest.mark.parametrize("tracked", [False, True])
def test_review_keeps_the_two_frames_and_matcher_backend_independent(tracked, monkeypatch, actual_lobby_render):
    from contextlib import nullcontext
    from threading import get_ident
    from types import SimpleNamespace

    from auto_game_unified.core import matcher
    from auto_game_unified.games.epic7.modes import MODE_SPECS
    from auto_game_unified.tools import lobby_battle_acceptance

    first, second = actual_lobby_render.copy(), actual_lobby_render.copy()
    first[0, 0, 0] = 17
    second[0, 0, 0] = 42
    first.flags.writeable = second.flags.writeable = False
    observed_native = []
    observed_full = []
    main_thread = get_ident()

    def observe_original(frame):
        observed_native.append((int(frame[0, 0, 0]), matcher.active_backend(), get_ident()))
        return SimpleNamespace(status="not_covered", reason="unverified-foreground")

    def observe_full(frame):
        frame_geometry.require_render_frame(frame)
        observed_full.append((int(frame[0, 0, 0]), matcher.active_backend(), get_ident()))
        return False

    guard = MagicMock(inspect_original=observe_original, navigation_is_blocked=observe_full)
    navigator = MagicMock()
    navigator.observe_navigation_blocker_content.return_value = None
    navigator.observe_lobby_anchors_content.return_value = 1
    navigator._locate.return_value = matcher.Match((1818, 486), 1.0)
    navigator._observe_page.return_value = SimpleNamespace(name="lobby")
    navigator._click_offset.return_value = (0, 0)
    monkeypatch.setattr(lobby_battle_acceptance, "prepare_literal_ocr", lambda: None)
    step = MODE_SPECS["expedition"].navigation_plan.steps[0]
    with matcher.matching_backend("emulator"), (matcher.observe_match_entries() if tracked else nullcontext()):
        assert make_lobby_battle_review(navigator, guard, step)(first, second) == (1818, 486)

    for recorded in (observed_native, observed_full):
        assert sorted((value, backend) for value, backend, _ in recorded) == [(17, "emulator"), (42, "emulator")]
        assert all((thread == main_thread) is tracked for _, _, thread in recorded)


@pytest.mark.parametrize("case", ["fresh", "slow", "slow_dispatch", "changed", "stopped", "missing"])
@pytest.mark.parametrize("action", ["click", "swipe", "back"])
def test_shop_trial_uses_actual_captured_target_without_age_cutoff(adb, monkeypatch, case, action):
    from dataclasses import replace
    from auto_game_unified.core import content_target as ct

    window, calls, _state = adb
    client = window._client
    target = replace(client.content_target(), physical_display="518")
    clock = 10.0
    monkeypatch.setattr(ct, "perf_counter", lambda: clock)
    monkeypatch.setattr(client, "shop_trial_target", lambda: target)
    monkeypatch.setattr(client, "shop_trial_frame_started_at", lambda: 9.0)
    monkeypatch.setattr(client, "capture_render_trial",
                        lambda **_: np.zeros((1080, 1920, 3), dtype=np.uint8))
    def check_stop():
        if case == "stopped" and clock > 10:
            raise ManualStop("stopped")
    window.bind_task_input(check_stop)
    if case != "missing":
        window.capture_shop_trial(check_stop)
    if case == "slow":
        clock = 15.01
    if case == "stopped":
        clock = 10.01
    if case == "changed":
        target = replace(target, physical_display="519")
    operations = []
    def submit(*args, after_validation, shop_trial):
        nonlocal clock
        assert shop_trial
        if case == "slow_dispatch":
            clock = 15.01
        after_validation()
        operations.append(args)
    monkeypatch.setattr(client, "click_content_target", submit)
    monkeypatch.setattr(client, "swipe_content_target", submit)
    monkeypatch.setattr(client, "back_content_target", submit)
    def send():
        if action == "click":
            window.click_shop_trial((100, 28), check_stop)
        elif action == "swipe":
            window.swipe_shop_trial((1300, 798), (1300, 168), 500, check_stop)
        else:
            window.back_shop_trial(check_stop)
    if case in {"fresh", "slow", "slow_dispatch"}:
        send()
        assert len(operations) == 1 and operations[0][0] == target
    else:
        with pytest.raises((SceneEvidenceUnconfirmed, ManualStop)):
            send()
        assert not operations

def test_task_shop_unbound_png_fallback_does_not_repeat_discarded_capture(adb, monkeypatch):
    from dataclasses import replace
    from auto_game_unified.core import content_target

    window, _calls, _state = adb
    client = window._client
    target = replace(client.content_target(), physical_display="518")
    client._render_trial = "png"
    client._render_trial_target = None
    discarded = MagicMock(side_effect=AssertionError("unbound shop PNG must not be recaptured"))
    monkeypatch.setattr(client, "capture_render_trial", discarded)
    bound = MagicMock(return_value=(np.zeros((1080, 1920, 3), np.uint8), target, content_target.perf_counter()))
    monkeypatch.setattr(window, "_read_bound_content", bound)
    window.bind_task_input(lambda: None)
    window.capture_shop_trial(lambda: None)
    window.capture_shop_trial(lambda: None)
    assert bound.call_count == 2
    discarded.assert_not_called()
