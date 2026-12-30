"""模拟器窗口层验收（统一 ADB 后端）。

覆盖画布与坐标换算、取图失败与坐标越界，以及目标 ADB 通道自检。
ADB 设备发现及命令协议由 test_emulator_adb.py 覆盖。
"""

import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from auto_game_unified.core.adb_connection import AdbConnection
from auto_game_unified.core.emulator_adb import GAME_PACKAGES, EmulatorNotFound
from auto_game_unified.core.window import (
    Epic7Window,
    WindowRect,
    WindowViewport,
)


@pytest.mark.parametrize("title", ["第七史诗", "第七史詩", "MuMu 模擬器"])
@pytest.mark.parametrize("game_running", [True, False])
def test_emulator_device_discovery_does_not_depend_on_window_title(monkeypatch, title, game_running):
    from auto_game_unified.core import window

    serial = "emulator-5554"
    package = GAME_PACKAGES[0]
    commands = []

    def runner(_adb, args, **_kwargs):
        commands.append(args)
        if args == ["devices"]:
            stdout = f"{serial}\tdevice\n".encode()
        elif args[:4] == ["-s", serial, "shell", "dumpsys"]:
            foreground = package if game_running else "com.example.notagame"
            stdout = f"topResumedActivity: ActivityRecord{{abc u0 {foreground}/.Main t42}}\n".encode()
        elif args == ["-s", serial, "shell", "pidof", package]:
            stdout = b"4321\n"
        elif args == ["-s", serial, "shell", "cat", "/proc/sys/kernel/random/boot_id"]:
            stdout = b"12345678-1234-1234-1234-123456789abc\n"
        else:
            raise AssertionError(args)
        return subprocess.CompletedProcess(args, 0, stdout, b"")

    monkeypatch.setattr(window, "_adb_version", lambda _: "1.0.41")
    monkeypatch.setattr(window.maa_discovery, "active_server_protocol", lambda *_: None)
    monkeypatch.setattr(window, "_run", runner)
    adb = Path("adb.exe").resolve()
    connection = AdbConnection(adb_path=str(adb), serial=serial)
    if not game_running:
        with pytest.raises(EmulatorNotFound, match="未找到正在运行第七史诗"):
            Epic7Window(title, adb_path=adb, connection=connection)
        assert not any("pidof" in args for args in commands)
        return
    emulator = Epic7Window(title, adb_path=adb, connection=connection)
    assert emulator.connection.serial == serial
    assert emulator.connection.expected_package == package
    assert emulator.connection.expected_boot_identity


def _client(adb_path="D:/epic7/adb.exe", serial="emulator-5554", pid=4321):
    """造一个假 ADB client，让窗口层测试不碰真机。"""
    from auto_game_unified.core.emulator_adb import (
        GAME_PACKAGES,
        AdbDeviceSpec,
        AdbEmulatorClient,
    )

    device = AdbDeviceSpec(
        serial=serial, game_pid=pid, game_package=GAME_PACKAGES[0]
    )
    client = AdbEmulatorClient(
        Path(adb_path), device,
        runner=lambda *_a, **_kw: None,
        sleep_fn=lambda _: None,
    )
    return client


class WindowGeometryTests(unittest.TestCase):
    """纯几何换算，与后端无关。"""

    def test_capture_crops_only_the_game_window(self):
        desktop = np.zeros((10, 16, 3), dtype=np.uint8)
        desktop[3:7, 4:9] = 127
        viewport = WindowViewport(lambda: WindowRect(4, 3, 5, 4))
        captured = viewport.crop(desktop)
        self.assertEqual((4, 5, 3), captured.shape)
        self.assertTrue(np.all(captured == 127))

    def test_click_coordinate_is_translated_back_to_desktop(self):
        viewport = WindowViewport(lambda: WindowRect(40, 30, 960, 540))
        self.assertEqual((140, 230), viewport.to_desktop((100, 200)))

    def test_scale_is_relative_to_the_template_capture_size(self):
        viewport = WindowViewport(lambda: WindowRect(40, 30, 960, 540))
        self.assertEqual((0.5, 0.5), viewport.scale_for((1920, 1080)))

    def test_rejects_a_window_with_a_different_aspect_ratio(self):
        viewport = WindowViewport(lambda: WindowRect(40, 30, 900, 900))
        with self.assertRaisesRegex(RuntimeError, "游戏窗口宽高比发生变化"):
            viewport.scale_for((1920, 1080))



class WindowInputSafetyTests(unittest.TestCase):
    """坐标越界必须拒绝 —— 这条不变量与品牌无关，任何后端都要守住。"""

    def setUp(self):
        self.client = _client()
        self.window = Epic7Window(client=self.client)

    def test_click_uses_the_captured_pixel(self):
        with patch.object(self.client, "tap") as tap:
            self.window.click_content((1790, 274))
        tap.assert_called_once_with(1790, 274)

    def test_click_rejects_coordinates_outside_render_area(self):
        for point in ((10, -1), (1950, 500)):
            with self.subTest(point=point):
                with self.assertRaisesRegex(RuntimeError, "渲染区外点击"):
                    self.window.click_content(point)

    def test_swipe_preserves_pixels_and_rejects_invalid_start(self):
        with patch.object(self.client, "swipe") as swipe:
            self.window.swipe_content((1300, 798), (1300, 168), 500)
        swipe.assert_called_once_with(1300, 798, 1300, 168, 500)
        with self.assertRaisesRegex(RuntimeError, "渲染区外滑动"):
            self.window.swipe_content((1300, -1), (1300, 220), 500)

    def test_content_dispatches_raw_adb_pixels_including_both_corners(self):
        with patch.object(self.client, "_runner") as run:
            run.return_value = subprocess.CompletedProcess([], 0, b"", b"")
            self.window.click_content((0, 0))
            self.window.wake_content((1919, 1079))
            self.window.swipe_content((0, 0), (1919, 1079), 400)
        self.assertEqual(
            [call.args[1] for call in run.call_args_list],
            [
                ["-s", "emulator-5554", "shell", "input", "tap", "0", "0"],
                ["-s", "emulator-5554", "shell", "input", "tap", "1919", "1079"],
                ["-s", "emulator-5554", "shell", "input", "swipe", "0", "0", "1919", "1079", "400"],
            ],
        )

    def test_content_rejects_invalid_input_before_adb_and_does_not_retry_failure(self):
        with patch.object(self.client, "_runner") as run:
            for point in ((1920, 0), (0, 1080), (-1, 0), (0, -1), (0, 0, 0), (False, 0)):
                with self.subTest(point=point):
                    with self.assertRaisesRegex(RuntimeError, "渲染区外点击"):
                        self.window.click_content(point)
                    with self.assertRaisesRegex(RuntimeError, "渲染区外滑动"):
                        self.window.swipe_content((0, 0), point, 400)
            with self.assertRaises(ValueError):
                self.window.swipe_content((0, 0), (0, 100), 0)
            run.assert_not_called()
            run.return_value = subprocess.CompletedProcess([], 1, b"", b"device offline")
            with self.assertRaises(RuntimeError):
                self.window.click_content((0, 0))
            run.assert_called_once()

    def test_content_action_respects_runtime_stop_before_adb_dispatch(self):
        from auto_game_unified.core.runtime import ManualStop, Runtime

        stop_checks = iter((False, True))
        runtime = Runtime(
            lambda: np.zeros((1080, 1920, 3), dtype=np.uint8), self.window.click_content,
        )
        runtime.capture()
        runtime._stop_requested = lambda: next(stop_checks)
        with patch.object(self.client, "_runner") as run:
            with self.assertRaises(ManualStop):
                runtime.click((0, 0), "content")
            run.assert_not_called()

    def test_back_never_waits_for_foreground_focus(self):
        # ADB 注入不依赖前台；activate 是空操作，返回键不受焦点影响。
        with (
            patch.object(self.window, "activate", side_effect=AssertionError("must not activate")),
            patch.object(self.client, "back") as back,
        ):
            self.window.back()
        back.assert_called_once_with()

    def test_click_does_not_activate_the_window(self):
        with (
            patch.object(self.window, "activate", side_effect=AssertionError("must not activate")),
            patch.object(self.client, "tap"),
        ):
            self.window.click_content((1000, 600))

    def test_wake_is_a_plain_click(self):
        with patch.object(self.client, "tap") as tap:
            self.window.wake_content((1000, 548))
        tap.assert_called_once_with(1000, 548)


class WindowCaptureTests(unittest.TestCase):
    """抓图：黑屏是正常画面；调用失败重试后仍失败必须显式报错。"""

    def setUp(self):
        self.client = _client()
        self.window = Epic7Window(client=self.client)

    def test_black_frame_is_returned_not_treated_as_failure(self):
        black = np.zeros((1080, 1920, 3), dtype=np.uint8)
        with patch.object(self.client, "capture_render", return_value=black) as capture:
            canvas = self.window.capture()
        capture.assert_called_once_with()
        self.assertEqual((1080, 1920, 3), canvas.shape)
        self.assertTrue(np.all(canvas == 0))

    def test_capture_returns_rgb_not_bgr(self):
        """画布必须是 **RGB**，不是 ADB 解码出来的 BGR。

        模板（`load_template` 转 RGB）、诊断存盘（`save_diagnostic` 按 RGB 转 BGR）
        与全库模板都是 RGB 口径。2026-11-22 这次直接透传 BGR，代价是原样匹配整体掉分：
        橙金「进行任务」0.7516 不过 0.80 阈值，主线在队伍页干等 45 秒后退出；
        同时诊断图被写成反色，看上去像「游戏换了配色」——查了半天才发现是这里。
        竖屏通道 `portrait.py` 早就有这一次转换，横屏这条与它对齐。
        """
        render = np.zeros((1080, 1920, 3), dtype=np.uint8)
        # 按 ADB 的 BGR 含义摆：B=10、G=20、R=30
        render[:, :] = (10, 20, 30)
        with patch.object(self.client, "capture_render", return_value=render):
            canvas = self.window.capture()
        # 换回 RGB 之后，画布上这一点的三元组应为 (R, G, B) = (30, 20, 10)
        self.assertEqual((30, 20, 10), tuple(int(channel) for channel in canvas[100, 100]))

    def test_native_capture_changes_channel_order_once_and_does_not_write_padding(self):
        bgr = np.zeros((1080, 1920, 3), dtype=np.uint8)
        bgr[0, 0], bgr[-1, -1] = (10, 15, 25), (50, 60, 70)
        with (
            patch.object(self.client, "capture_render", return_value=bgr) as capture,
        ):
            raw = self.window.capture_content()
        capture.assert_called_once_with()
        self.assertEqual(raw.shape, bgr.shape)
        np.testing.assert_array_equal(raw, bgr[:, :, ::-1])
        with patch.object(self.client, "capture_render", return_value=bgr):
            canvas = self.window.capture()
        np.testing.assert_array_equal(raw, canvas)

    def test_native_capture_rejects_unexpected_geometry(self):
        bgr = np.zeros((1024, 1920, 3), dtype=np.uint8)
        with (
            patch.object(self.client, "capture_render", return_value=bgr),
            self.assertRaisesRegex(ValueError, "raw game RGB frame"),
        ):
            self.window.capture_content()

    def test_capture_surfaces_failure_instead_of_guessing(self):
        with (
            patch.object(
                self.client,
                "capture_render",
                side_effect=RuntimeError("连续 3 次取不到画面"),
            ),
            self.assertRaisesRegex(RuntimeError, "连续 3 次取不到画面"),
        ):
            self.window.capture()


class InputChannelSelfCheckTests(unittest.TestCase):
    """Channel recovery uses the selected target only."""

    def setUp(self):
        self.client = _client()

    def test_healthy_channel_probes_once_without_recovery(self):
        with (
            patch.object(self.client, "probe") as probe,
            patch.object(self.client, "recover_target") as recovery,
        ):
            Epic7Window(client=self.client).ensure_input_channel()
        probe.assert_called_once()
        recovery.assert_not_called()

    def test_offline_channel_recovers_same_target(self):
        with (
            patch.object(self.client, "probe", side_effect=RuntimeError("device offline")),
            patch.object(self.client, "recover_target") as recovery,
        ):
            Epic7Window(client=self.client).ensure_input_channel()
        recovery.assert_called_once()

    def test_unrecoverable_channel_reports_recovery_failure_and_cause(self):
        recovery_error = RuntimeError("target offline")
        with (
            patch.object(self.client, "probe", side_effect=RuntimeError("probe offline")) as probe,
            patch.object(self.client, "recover_target", side_effect=recovery_error) as recovery,
            self.assertRaisesRegex(
                RuntimeError, r"^模拟器目标连接复查失败。（底层信息：target offline）$"
            ) as raised,
        ):
            Epic7Window(client=self.client).ensure_input_channel()
        probe.assert_called_once()
        recovery.assert_called_once()
        self.assertIs(raised.exception.__cause__, recovery_error)


if __name__ == "__main__":
    unittest.main()
