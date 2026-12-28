import inspect
from ctypes.wintypes import RECT
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from auto_game_unified.core import pc_window
from auto_game_unified.core.pc_window import Epic7PcWindow, WindowRect
from auto_game_unified.core.runtime import ManualStop, Runtime
from auto_game_unified.games.epic7.navigation import (
    Epic7Navigator,
    build_navigation_templates,
)

ROOT = Path(__file__).resolve().parents[1]
SHARED_TEMPLATES = ROOT / "games" / "epic7" / "templates"


class PcWindowSafetyTests(unittest.TestCase):
    def setUp(self):
        self.game = Epic7PcWindow()
        # 本类守的是**前台通道**的安全语义（点前必须置前、点完不还原、权限不够绝不点）。
        # 显式选前台，默认通道由 test_pc_window_background.py 验证。
        self.game.set_input_mode(pc_window.PC_INPUT_FOREGROUND)

    def test_activate_rejects_a_window_that_does_not_become_foreground(self):
        self.game._user32 = MagicMock()
        self.game._user32.GetForegroundWindow.return_value = 999
        self.game._user32.GetWindowLongW.return_value = 0x00C00000

        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch("auto_game_unified.core.pc_window.sleep"),
        ):
            with self.assertRaisesRegex(RuntimeError, "未能置前"):
                self.game.activate()

    def test_ensure_render_size_skips_activation_when_client_is_already_exact(self):
        exact = WindowRect(10, 20, 1920, 1080)
        self.game._user32 = MagicMock()
        self.game._user32.IsIconic.return_value = False
        self.game._user32.IsZoomed.return_value = False
        self.game._user32.GetWindowLongW.return_value = 0x00C00000  # WS_CAPTION
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "activate") as activate,
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_rect", return_value=exact),
        ):
            result = self.game.ensure_render_size()

        self.assertEqual(pc_window.WindowCalibration(exact, exact, False), result)
        activate.assert_not_called()
        self.game._user32.SetWindowPos.assert_not_called()

    def test_ensure_render_size_resizes_outer_window_and_verifies_client(self):
        before = WindowRect(152, 294, 1280, 720)
        after = WindowRect(152, 294, 1920, 1080)
        outer = WindowRect(139, 236, 1306, 791)
        self.game._user32 = MagicMock()
        self.game._user32.IsIconic.return_value = False
        self.game._user32.IsZoomed.return_value = False
        self.game._user32.GetWindowLongW.return_value = 0x00C00000
        self.game._user32.SetWindowPos.return_value = 1
        self.game._user32.GetForegroundWindow.return_value = 999
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "activate", return_value=123) as activate,
            patch.object(
                self.game, "_restore_foreground", return_value=True
            ) as restore,
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_rect", side_effect=[before, after]),
            patch.object(self.game, "_outer_rect", return_value=outer, create=True),
            patch("auto_game_unified.core.pc_window.sleep"),
        ):
            result = self.game.ensure_render_size()

        self.assertEqual(pc_window.WindowCalibration(before, after, True), result)
        activate.assert_not_called()
        restore.assert_not_called()
        self.game._user32.SetWindowPos.assert_called_once_with(
            123, 0, 139, 236, 1946, 1151, 0x0014
        )

    def test_ensure_render_size_stops_when_resize_does_not_reach_target(self):
        before = WindowRect(152, 294, 1280, 720)
        self.game._user32 = MagicMock()
        self.game._user32.IsIconic.return_value = False
        self.game._user32.IsZoomed.return_value = False
        self.game._user32.GetWindowLongW.return_value = 0x00C00000
        self.game._user32.SetWindowPos.return_value = 1
        self.game._user32.GetForegroundWindow.return_value = 999
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "activate", return_value=123) as activate,
            patch.object(
                self.game, "_restore_foreground", return_value=True
            ) as restore,
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_rect", side_effect=[before] * 12),
            patch.object(
                self.game,
                "_outer_rect",
                return_value=WindowRect(139, 236, 1306, 791),
                create=True,
            ),
            patch("auto_game_unified.core.pc_window.sleep"),
        ):
            with self.assertRaisesRegex(RuntimeError, "调整后实际仍为 1280x720"):
                self.game.ensure_render_size()
        activate.assert_not_called()
        restore.assert_not_called()

    def test_ensure_render_size_reports_win32_error_when_resize_is_denied(self):
        before = WindowRect(152, 294, 1280, 720)
        self.game._user32 = MagicMock()
        self.game._user32.IsIconic.return_value = False
        self.game._user32.IsZoomed.return_value = False
        self.game._user32.GetWindowLongW.return_value = 0x00C00000
        self.game._user32.SetWindowPos.return_value = 0
        self.game._user32.GetForegroundWindow.return_value = 999
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "activate", return_value=123) as activate,
            patch.object(
                self.game, "_restore_foreground", return_value=True
            ) as restore,
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_rect", return_value=before),
            patch.object(
                self.game,
                "_outer_rect",
                return_value=WindowRect(139, 236, 1306, 791),
                create=True,
            ),
            patch("auto_game_unified.core.pc_window.ctypes.get_last_error", return_value=5),
        ):
            with self.assertRaisesRegex(
                RuntimeError,
                "当前=1280x720.*目标=1920x1080.*Win32错误码=5",
            ):
                self.game.ensure_render_size()
        activate.assert_not_called()
        restore.assert_not_called()

    def test_fullscreen_rejected_at_target_size_before_resize_and_capture(self):
        fullscreen = WindowRect(-1920, 0, 1920, 1080)
        self.game._user32 = MagicMock()
        self.game._user32.IsIconic.return_value = False
        self.game._user32.IsZoomed.return_value = False
        self.game._user32.GetWindowLongW.return_value = 0x80000000  # WS_POPUP
        self.game._user32.MonitorFromWindow.return_value = 42

        def get_monitor_info(_monitor, info):
            info._obj.monitor = RECT(-1920, 0, 0, 1080)
            return True

        self.game._user32.GetMonitorInfoW.side_effect = get_monitor_info
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_rect", return_value=fullscreen),
            patch.object(self.game, "_outer_rect", return_value=fullscreen),
            patch.object(self.game, "_capture_client_wgc") as capture,
        ):
            with self.assertRaisesRegex(RuntimeError, "全屏"):
                self.game.ensure_render_size()
            with self.assertRaisesRegex(RuntimeError, "全屏"):
                self.game.capture()
            with self.assertRaisesRegex(RuntimeError, "全屏"):
                self.game.activate()
            self.game._user32.GetWindowLongW.return_value = 0x00C00000
            self.assertEqual(self.game.ensure_render_size().after, fullscreen)
        self.game._user32.SetWindowPos.assert_not_called()
        self.game._user32.SetForegroundWindow.assert_not_called()
        capture.assert_not_called()

    def test_resize_corrects_for_window_frame_metrics_changed_by_first_resize(self):
        before = WindowRect(110, 129, 1280, 720)
        intermediate = WindowRect(114, 134, 1912, 1070)
        exact = WindowRect(114, 134, 1920, 1080)
        self.game._user32 = MagicMock()
        self.game._user32.IsIconic.return_value = False
        self.game._user32.IsZoomed.return_value = False
        self.game._user32.GetWindowLongW.return_value = 0x00C00000
        self.game._user32.SetWindowPos.return_value = 1
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_sleep"),
            patch.object(self.game, "_rect", side_effect=[before] + [intermediate] * 10 + [exact]),
            patch.object(
                self.game, "_outer_rect",
                side_effect=[WindowRect(100, 100, 1300, 760), WindowRect(100, 100, 1940, 1120)],
            ),
        ):
            result = self.game.ensure_render_size()

        self.assertEqual(pc_window.WindowCalibration(before, exact, True), result)
        self.assertEqual(
            [entry.args[4:6] for entry in self.game._user32.SetWindowPos.call_args_list],
            [(1940, 1120), (1948, 1130)],
        )

    def test_stove_fullscreen_is_not_a_windowed_fit(self):
        self.game.set_input_mode(pc_window.PC_INPUT_BACKGROUND)
        api = self.game._user32 = MagicMock()
        api.IsIconic.return_value = False
        api.IsZoomed.return_value = True
        api.GetWindowLongW.return_value = 0x17000000
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
        ):
            for action in (self.game.ensure_render_size, self.game.capture_content,
                           lambda: self.game.click_content((1, 1)), self.game.back):
                with self.assertRaisesRegex(RuntimeError, "全屏"):
                    action()
        api.ShowWindow.assert_not_called()
        api.SetWindowPos.assert_not_called()
        api.SetForegroundWindow.assert_not_called()
        api.PostMessageW.assert_not_called()

    def test_resize_restores_original_outer_frame_after_windows_clamps_client(self):
        from unittest.mock import call

        before = WindowRect(110, 129, 1280, 720)
        clamped = WindowRect(110, 129, 1600, 980)
        original = WindowRect(100, 100, 1300, 760)
        self.game._user32 = MagicMock()
        self.game._user32.IsIconic.return_value = False
        self.game._user32.IsZoomed.return_value = False
        self.game._user32.GetWindowLongW.return_value = 0x00C00000
        self.game._user32.SetWindowPos.return_value = 1
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_sleep"),
            patch.object(self.game, "_rect", side_effect=[before] + [clamped] * 10),
            patch.object(
                self.game, "_outer_rect",
                side_effect=[original, WindowRect(100, 100, 1620, 1020)],
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "调整后实际仍为 1600x980"):
                self.game.ensure_render_size()
        self.assertEqual(
            self.game._user32.SetWindowPos.call_args_list,
            [call(123, 0, 100, 100, 1940, 1120, 0x0014), call(123, 0, 100, 100, 1300, 760, 0x0014)],
        )

    def test_calibration_restores_maximized_window_before_measuring_client(self):
        exact = WindowRect(10, 20, 1920, 1080)
        self.game._user32 = MagicMock()
        self.game._user32.IsIconic.return_value = False
        self.game._user32.IsZoomed.side_effect = [True, False]
        self.game._user32.GetWindowLongW.return_value = 0x00C00000

        def get_restored_rect(_hwnd):
            self.game._user32.ShowWindow.assert_called_once_with(123, 4)
            return exact

        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_rect", side_effect=get_restored_rect),
        ):
            self.assertEqual(self.game.ensure_render_size().after, exact)
        self.game._user32.SetForegroundWindow.assert_not_called()

    def test_click_does_not_send_desktop_input_when_foreground_confirmation_fails(self):
        with (
            patch.object(
                self.game,
                "activate",
                side_effect=RuntimeError("PC 游戏窗口未能置前"),
            ),
            patch.object(
                self.game,
                "_rect",
                return_value=WindowRect(10, 20, 1982, 1132),
            ),
            patch("auto_game_unified.core.pc_window.pyautogui.click") as click,
        ):
            with self.assertRaisesRegex(RuntimeError, "未能置前"):
                self.game.click_content((991, 514))

        click.assert_not_called()

    def test_click_rejects_when_game_is_elevated_but_automation_is_not(self):
        with (
            patch.object(self.game, "activate", return_value=123),
            patch.object(
                self.game,
                "_ensure_input_allowed",
                side_effect=RuntimeError("客户端以管理员权限运行"),
            ),
            patch("auto_game_unified.core.pc_window.pyautogui.click") as click,
        ):
            with self.assertRaisesRegex(RuntimeError, "管理员权限"):
                self.game.click_content((991, 514))

        click.assert_not_called()

    def test_foreground_capture_uses_visible_client_pixels_and_checks_after_grab(self):
        rect = WindowRect(-1930, 20, 1920, 1080)
        self.game._user32 = MagicMock()
        image = np.full((1080, 1920, 3), (31, 12, 93), dtype=np.uint8)
        with (
            patch.object(self.game, "activate", return_value=123),
            patch.object(self.game, "_validated_rect", return_value=rect),
            patch.object(self.game, "_rect", return_value=rect),
            patch.object(self.game, "_check_visible_client") as visible,
            patch.object(self.game, "_capture_client_wgc") as background,
            patch.object(pc_window.ImageGrab, "grab", return_value=_FakeImage(image)) as grab,
        ):
            canvas = self.game.capture()
            grab.assert_called_once_with(bbox=(-1930, 20, -10, 1100), all_screens=True)
            np.testing.assert_array_equal(image, canvas)
            visible.side_effect = [None, RuntimeError("遮挡")]
            with self.assertRaisesRegex(RuntimeError, "遮挡"):
                self.game.capture()
            background.assert_not_called()

    def test_capture_uses_background_wgc_without_activation(self):
        self.game.set_input_mode(pc_window.PC_INPUT_BACKGROUND)
        source = np.full((1080, 1920, 3), 127, dtype=np.uint8)
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(
                self.game,
                "_validated_rect",
                return_value=WindowRect(10, 20, 1920, 1080),
            ),
            patch.object(
                self.game,
                "_capture_client_wgc",
                return_value=source,
                create=True,
            ),
            patch.object(self.game, "activate") as activate,
            patch("auto_game_unified.core.pc_window.pyautogui.screenshot") as screenshot,
        ):
            canvas = self.game.capture()

        activate.assert_not_called()
        screenshot.assert_not_called()
        np.testing.assert_array_equal(source, canvas)

    def test_capture_stops_without_activation_when_wgc_fails(self):
        self.game.set_input_mode(pc_window.PC_INPUT_BACKGROUND)
        with (
            patch.object(self.game, "_sleep") as wait,
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(
                self.game,
                "_validated_rect",
                return_value=WindowRect(10, 20, 1920, 1080),
            ),
            patch.object(
                self.game,
                "_capture_client_wgc",
                return_value=None,
                create=True,
            ) as bitblt,
            patch.object(self.game, "activate") as activate,
            patch("auto_game_unified.core.pc_window.pyautogui.screenshot") as screenshot,
        ):
            with self.assertRaisesRegex(RuntimeError, "PC 后台截图失败"):
                self.game.capture()

        # 有界重试：拿不到就再试几次，但**绝不**退化成「前置截图」或桌面截图
        # （2026-11-01：偶发失败实测存在，所以从「只试一次」改成 3 次）。
        self.assertEqual(pc_window.CAPTURE_ATTEMPTS, bitblt.call_count)
        self.assertEqual(pc_window.CAPTURE_ATTEMPTS - 1, wait.call_count)
        activate.assert_not_called()
        screenshot.assert_not_called()
        activate.assert_not_called()
        screenshot.assert_not_called()

    def test_click_adds_only_client_origin_before_sending_input(self):
        with (
            patch.object(self.game, "activate", return_value=123),
            patch.object(
                self.game,
                "_ensure_input_allowed",
            ),
            patch.object(
                self.game,
                "_validated_rect",
                return_value=WindowRect(10, 20, 1920, 1080),
            ),
            patch.object(self.game, "_send_click", create=True) as click,
        ):
            self.game.click_content((991, 514))

        click.assert_called_once_with((1001, 534), check_stop=self.game._check_capture_stop)

    def test_click_never_hands_focus_back_after_input(self):
        """PC 前台点击完成后不自动切回先前窗口，避免反复切换焦点。"""
        calls = []
        self.game._user32 = MagicMock()
        self.game._user32.GetForegroundWindow.return_value = 999
        self.game._user32.IsWindow.return_value = 1
        self.game._user32.SetForegroundWindow.side_effect = (
            lambda hwnd: calls.append(("restore", hwnd)) or 1
        )
        with (
            patch.object(self.game, "activate", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(
                self.game,
                "_validated_rect",
                return_value=WindowRect(10, 20, 1920, 1080),
            ),
            patch.object(
                self.game,
                "_send_click",
                side_effect=lambda point, **_: calls.append(("click", point)),
            ),
        ):
            self.game.click_content((991, 514))

        self.assertEqual([("click", (1001, 534))], calls)

    def test_click_reports_the_game_staying_in_front(self):
        events = []
        game = Epic7PcWindow(event_sink=events.append)
        game.set_input_mode(pc_window.PC_INPUT_FOREGROUND)
        game._user32 = MagicMock()
        game._user32.GetForegroundWindow.return_value = 999
        with (
            patch.object(game, "_find_window", return_value=123),
            patch.object(game, "activate", return_value=123),
            patch.object(game, "_ensure_input_allowed"),
            patch.object(
                game,
                "_validated_rect",
                return_value=WindowRect(10, 20, 1920, 1080),
            ),
            patch.object(game, "_send_click"),
            patch.object(game, "_restore_foreground", return_value=True),
        ):
            game.click_content((991, 514))

        self.assertIn("类型=点击", events[-1])
        self.assertIn("前置=成功", events[-1])
        self.assertIn("保持在前台=是", events[-1])

    def test_click_keeps_the_game_in_front_instead_of_flipping_windows(self):
        """前台点击完成后不恢复之前窗口；助手被遮挡不影响日志落盘。"""
        events = []
        game = Epic7PcWindow(event_sink=events.append)
        game.set_input_mode(pc_window.PC_INPUT_FOREGROUND)
        game._user32 = MagicMock()
        game._user32.GetForegroundWindow.return_value = 999
        with (
            patch.object(game, "_find_window", return_value=123),
            patch.object(game, "activate", return_value=123),
            patch.object(game, "_ensure_input_allowed"),
            patch.object(
                game,
                "_validated_rect",
                return_value=WindowRect(10, 20, 1920, 1080),
            ),
            patch.object(game, "_send_click"),
            patch.object(game, "_restore_foreground") as restore,
        ):
            game.click_content((991, 514))

        self.assertIn("类型=点击", events[-1])
        self.assertIn("保持在前台=是", events[-1])
        restore.assert_not_called()

    def test_restore_foreground_reports_failure_when_focus_does_not_return(self):
        delays = []
        game = Epic7PcWindow(sleep_fn=delays.append)
        game._user32 = MagicMock()
        game._user32.IsWindow.return_value = 1
        game._user32.SetForegroundWindow.return_value = 1
        game._user32.GetForegroundWindow.return_value = 123

        restored = game._restore_foreground(999, 123)

        self.assertFalse(restored)
        self.assertEqual([0.05] * 10, delays)

    def test_click_keeps_game_foreground_when_it_was_already_foreground(self):
        self.game._user32 = MagicMock()
        self.game._user32.GetForegroundWindow.return_value = 123
        with (
            patch.object(self.game, "activate", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(
                self.game,
                "_validated_rect",
                return_value=WindowRect(10, 20, 1920, 1080),
            ),
            patch.object(self.game, "_send_click"),
        ):
            self.game.click_content((991, 514))

        self.game._user32.SetForegroundWindow.assert_not_called()

    def test_send_click_holds_the_button_before_releasing(self):
        delays = []
        game = Epic7PcWindow(sleep_fn=delays.append)
        game._user32 = MagicMock()
        game._user32.GetSystemMetrics.side_effect = lambda metric: {
            76: 0, 77: 0, 78: 3200, 79: 2000,
        }[metric]
        batches = []

        def send_input(count, inputs, _size):
            batches.append(
                [inputs[index].data.mouse.flags for index in range(count)]
            )
            return count

        game._user32.SendInput.side_effect = send_input

        game._send_click((1073, 1087))

        self.assertEqual(
            [
                [pc_window._MOUSEEVENTF_MOVE | pc_window._MOUSEEVENTF_ABSOLUTE | pc_window._MOUSEEVENTF_VIRTUALDESK],
                [pc_window._MOUSEEVENTF_LEFTDOWN],
                [pc_window._MOUSEEVENTF_LEFTUP],
            ],
            batches,
        )
        self.assertEqual([0.08], delays)

    def test_click_rejects_a_point_above_the_frame(self):
        with (
            patch.object(self.game, "activate", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(
                self.game,
                "_validated_rect",
                return_value=WindowRect(10, 20, 1920, 1080),
            ),
            patch.object(self.game, "_send_click", create=True) as click,
        ):
            with self.assertRaisesRegex(RuntimeError, "PC 游戏渲染区外"):
                self.game.click_content((100, -1))

        click.assert_not_called()

    def test_back_does_not_send_escape_when_foreground_confirmation_fails(self):
        with (
            patch.object(
                self.game,
                "activate",
                side_effect=RuntimeError("PC 游戏窗口未能置前"),
            ),
            patch("auto_game_unified.core.pc_window.pyautogui.press") as press,
        ):
            with self.assertRaisesRegex(RuntimeError, "未能置前"):
                self.game.back()

        press.assert_not_called()

    def test_back_never_hands_focus_back_after_escape(self):
        """与点击同口径：返回键按完也不还原前台窗口。"""
        calls = []
        self.game._user32 = MagicMock()
        self.game._user32.GetForegroundWindow.return_value = 999
        self.game._user32.IsWindow.return_value = 1
        self.game._user32.SetForegroundWindow.side_effect = (
            lambda hwnd: calls.append(("restore", hwnd)) or 1
        )
        with (
            patch.object(self.game, "activate", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch(
                "auto_game_unified.core.pc_window.pyautogui.press",
                side_effect=lambda key: calls.append(("press", key)),
            ),
        ):
            self.game.back()

        self.assertEqual([("press", "esc")], calls)

    def test_back_reports_the_game_staying_in_front(self):
        events = []
        game = Epic7PcWindow(event_sink=events.append)
        game.set_input_mode(pc_window.PC_INPUT_FOREGROUND)
        game._user32 = MagicMock()
        game._user32.GetForegroundWindow.return_value = 999
        with (
            patch.object(game, "_find_window", return_value=123),
            patch.object(game, "activate", return_value=123),
            patch.object(game, "_ensure_input_allowed"),
            patch.object(game, "_restore_foreground", return_value=True),
            patch("auto_game_unified.core.pc_window.pyautogui.press"),
        ):
            game.back()

        self.assertIn("类型=返回", events[-1])
        self.assertIn("保持在前台=是", events[-1])

    def test_capture_rejects_a_client_that_is_not_exact_render_size(self):
        self.game.set_input_mode(pc_window.PC_INPUT_BACKGROUND)
        self.game._user32 = MagicMock()
        self.game._user32.IsIconic.return_value = False
        self.game._user32.GetWindowLongW.return_value = 0x00C00000
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "activate"),
            patch.object(
                self.game,
                "_rect",
                return_value=WindowRect(10, 20, 1000, 1000),
            ),
            patch("auto_game_unified.core.pc_window.pyautogui.screenshot") as screenshot,
        ):
            screenshot.return_value = _FakeImage(
                np.full((1000, 1000, 3), 127, dtype=np.uint8)
            )
            with self.assertRaisesRegex(RuntimeError, "客户区尺寸.*1920x1080"):
                self.game.capture()

        screenshot.assert_not_called()


class _FakeImage:
    def __init__(self, array: np.ndarray) -> None:
        self.array = array

    def convert(self, _: str) -> "_FakeImage":
        return self

    def __array__(self, dtype=None):
        return self.array.astype(dtype) if dtype is not None else self.array


class PcSharedNavigationContractTests(unittest.TestCase):
    """双端共享运行模板和规范原图；本组为不依赖图片素材的框架级断言。"""

    def test_navigation_builder_has_no_legacy_pc_directory_switch(self):
        self.assertNotIn(
            "templates" + "_pc",
            inspect.getsource(build_navigation_templates),
        )

    def test_black_pc_frame_is_not_recognized_as_lobby(self):
        screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
        navigator = Epic7Navigator(
            build_navigation_templates(SHARED_TEMPLATES),
            Runtime(lambda: screen, lambda _point: None),
        )
        self.assertEqual(navigator.observe(screen).name, "invalid")


class PcCaptureRetryTests(unittest.TestCase):
    """后台抓帧允许有界重试；前台可见时仍可能失败（40 次样本中 2 次），预算耗尽必须失败关闭。"""

    def setUp(self):
        self.game = Epic7PcWindow()
        self.frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        self.frame[100:300, 100:300] = 255

    def _patch(self, bitblt):
        return (
            patch.object(self.game, "_find_window", return_value=1),
            patch.object(self.game, "_validated_rect"),
            patch.object(self.game, "_capture_client_wgc", side_effect=bitblt),
            patch.object(self.game, "_sleep"),
        )

    def test_one_hiccup_is_retried_instead_of_killing_the_route(self):
        calls = {"count": 0}

        def flaky(_hwnd):
            calls["count"] += 1
            return None if calls["count"] == 1 else self.frame

        find, rect, bitblt, sleep = self._patch(flaky)
        with find, rect, bitblt, sleep:
            result = self.game.capture()

        self.assertEqual(2, calls["count"])
        self.assertEqual((1080, 1920, 3), result.shape)

    def test_raw_capture_uses_the_same_wgc_retry_without_embedding_or_input(self):
        from auto_game_unified.core.capture_timing import CaptureTiming

        timing = CaptureTiming()
        find, rect, bitblt, sleep = self._patch([None, self.frame])
        with (
            find, rect, bitblt as grab, sleep as wait,
            patch.object(self.game, "activate") as activate,
            patch("auto_game_unified.core.pc_window.pyautogui.screenshot") as screenshot,
        ):
            with timing.collect():
                result = self.game.capture_content()
        self.assertEqual(timing.calls["wgc_retry"], 1)
        self.assertIs(result, self.frame)
        self.assertEqual(grab.call_count, 2)
        wait.assert_called_once()
        activate.assert_not_called()
        screenshot.assert_not_called()

    def test_raw_capture_respects_stop_after_read_before_return(self):
        find, rect, bitblt, sleep = self._patch([self.frame])
        with (
            find, rect, bitblt as grab, sleep,
            patch.object(self.game, "_check_capture_stop", side_effect=[None, None, RuntimeError("stop")]),
            self.assertRaisesRegex(RuntimeError, "stop"),
        ):
            self.game.capture_content()
        grab.assert_called_once()

    def test_cleanup_failure_stops_instead_of_retrying(self):
        """句柄清理失败必须硬停：重试只会继续堆泄漏的句柄。"""
        from auto_game_unified.core.pc_capture_gdi import GdiCaptureError

        backend = MagicMock()
        backend.capture.side_effect = GdiCaptureError(
            "API_FAILURE:BitBlt;API_FAILURE:cleanup:DeleteDC", cleanup_failed=True
        )
        self.game._gdi_capture = backend

        with self.assertRaisesRegex(RuntimeError, "资源清理异常"):
            self.game._capture_client_bitblt(1)

        self.assertEqual(1, backend.capture.call_count)

    def test_capture_stops_retrying_if_window_switches_to_fullscreen(self):
        find, rect, bitblt, sleep = self._patch([None, self.frame])
        with find, rect as validate, bitblt as capture, sleep:
            validate.side_effect = [
                WindowRect(10, 20, 1920, 1080),
                RuntimeError("PC 游戏处于全屏模式"),
            ]
            with self.assertRaisesRegex(RuntimeError, "全屏"):
                self.game.capture()
        capture.assert_called_once_with(1)

    def test_it_still_fails_closed_when_every_attempt_misses(self):
        calls = {"count": 0}

        def always_miss(_hwnd):
            calls["count"] += 1
            return None

        find, rect, bitblt, sleep = self._patch(always_miss)
        with find, rect, bitblt, sleep:
            # 断言里引用常量而不是写死「3 次」：重试预算随实测调过（3→6），
            # 这条测的是「试满就报错」，不是「试几次」。
            with self.assertRaisesRegex(
                RuntimeError, f"共尝试 {pc_window.CAPTURE_ATTEMPTS} 次"
            ):
                self.game.capture()

        self.assertEqual(pc_window.CAPTURE_ATTEMPTS, calls["count"])

    def test_stop_interrupts_capture_retry_before_next_attempt(self):
        delays = []

        def stop_check():
            if delays:
                raise ManualStop("stop during capture retry")

        self.game.set_capture_stop_check(stop_check)
        with (
            patch.object(self.game, "_find_window", return_value=1),
            patch.object(self.game, "_validated_rect"),
            patch.object(self.game, "_capture_client_wgc", return_value=None) as capture,
            patch.object(self.game, "_sleep", side_effect=delays.append),
        ):
            with self.assertRaises(ManualStop):
                self.game.capture()
        capture.assert_called_once_with(1)
        self.assertEqual([0.05], delays)

    def test_stop_after_native_capture_prevents_frame_delivery(self):
        stopped = False

        def capture(_hwnd):
            nonlocal stopped
            stopped = True
            return self.frame

        def stop_check():
            if stopped:
                raise ManualStop("stop after native capture")

        self.game.set_capture_stop_check(stop_check)
        find, rect, bitblt, sleep = self._patch(capture)
        with find, rect, bitblt, sleep:
            with self.assertRaises(ManualStop):
                self.game.capture()

    def test_the_retry_budget_grows_enough_to_survive_a_reconnect_blackout(self):
        """网络重连可能造成十几秒黑屏；退避测试要求首跳短延迟、总预算超过十秒、单跳有界。固定 0.3 秒×10 次的反例总预算仅 3 秒。"""
        find = patch.object(self.game, "_find_window", return_value=1)
        rect = patch.object(self.game, "_validated_rect")
        bitblt = patch.object(self.game, "_capture_client_wgc", return_value=None)
        with find, rect, bitblt, patch.object(self.game, "_sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError, "PC 后台截图失败"):
                self.game.capture()

        waits = [call.args[0] for call in sleep.call_args_list]
        self.assertTrue(waits, "一次等待都没有，退避根本没生效")
        self.assertEqual(pc_window.CAPTURE_RETRY_DELAY, waits[0])
        self.assertGreaterEqual(sum(waits), 10.0)
        self.assertLessEqual(max(waits), pc_window.CAPTURE_MAX_DELAY)


class PcCaptureLogClassificationTests(unittest.TestCase):
    """转场窗口内的黑帧记「未取得有效画面，等待重试」，真实故障仍记「后台抓帧失败」。"""

    def setUp(self):
        self.events: list[str] = []
        self.game = Epic7PcWindow(event_sink=self.events.append)

    def _retry_events(self, reason, input_at, clock=100.0):
        def miss(_hwnd):
            self.game._last_capture_reason = reason
            return None

        self.events.clear()
        self.game._last_input_at = input_at
        if isinstance(clock, (list, tuple)):
            clock_patch = patch.object(pc_window, "perf_counter", side_effect=clock)
        else:
            clock_patch = patch.object(pc_window, "perf_counter", return_value=clock)
        with (
            clock_patch,
            patch.object(self.game, "_find_window", return_value=1),
            patch.object(self.game, "_validated_rect"),
            patch.object(self.game, "_capture_client_wgc", side_effect=miss),
            patch.object(self.game, "_sleep"),
        ):
            with self.assertRaisesRegex(RuntimeError, "PC 后台截图失败"):
                self.game.capture()
        return [line for line in self.events if "事件=" in line]

    def test_black_frame_right_after_input_is_reported_as_waiting(self):
        lines = self._retry_events("BLACK_OR_INVALID_FRAME", 98.0)
        self.assertTrue(lines)
        self.assertTrue(all("事件=未取得有效画面，等待重试" in line for line in lines))
        self.assertTrue(all("抓帧失败" not in line for line in lines))
        self.assertIn("距上次动作=2.0秒", lines[0])

    def test_black_frame_outside_transition_still_reports_failure(self):
        with self.subTest("没有输入记录"):
            lines = self._retry_events("BLACK_OR_INVALID_FRAME", None)
            self.assertTrue(lines)
            self.assertTrue(all("事件=后台抓帧失败" in line for line in lines))
            self.assertTrue(all("未取得有效画面，等待重试" not in line for line in lines))
        with self.subTest("距上次动作超过窗口"):
            lines = self._retry_events(
                "BLACK_OR_INVALID_FRAME",
                100.0 - pc_window.TRANSITION_WINDOW_SECONDS - 1.0,
            )
            self.assertTrue(lines)
            self.assertTrue(all("事件=后台抓帧失败" in line for line in lines))
            self.assertTrue(all("未取得有效画面，等待重试" not in line for line in lines))

    def test_api_failure_right_after_input_is_still_reported_as_failure(self):
        lines = self._retry_events("API_FAILURE:BitBlt", 99.0)
        self.assertTrue(lines)
        self.assertTrue(all("事件=后台抓帧失败" in line for line in lines))
        self.assertTrue(all("未取得有效画面，等待重试" not in line for line in lines))

    def test_one_blackout_keeps_one_classification_across_window_boundary(self):
        """同一次黑屏：退避把时间推过 12 秒后，整轮分类不能从等待翻回失败。"""
        # 循环开始采样 100.0（距动作 2 秒，窗口内），之后逐次推进跨过窗口。
        # 旧实现每条重试现算距离，后半段就会翻回「失败」。
        ticks = [100.0, 102.0, 106.0, 110.0, 114.0, 118.0, 122.0, 126.0, 130.0, 134.0]
        lines = self._retry_events("BLACK_OR_INVALID_FRAME", 98.0, clock=ticks)
        self.assertTrue(lines)
        self.assertTrue(all("事件=未取得有效画面，等待重试" in line for line in lines))
        self.assertTrue(all("抓帧失败" not in line for line in lines))
        # 整轮沿用循环开始那一次的采样，打印的也是它，不随时间漂移。
        self.assertTrue(all("距上次动作=2.0秒" in line for line in lines))


if __name__ == "__main__":
    unittest.main()


class Epic7PcWindowSwipeTests(unittest.TestCase):
    """PC 滑动窗口层的坐标与输入契约。"""

    def setUp(self):
        self.game = Epic7PcWindow()
        self.game.set_input_mode(pc_window.PC_INPUT_FOREGROUND)

    def test_swipe_translates_both_endpoints_into_client_coordinates(self):
        """原图坐标只叠加窗口客户区左上角。"""
        with (
            patch.object(self.game, "activate", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(
                self.game,
                "_validated_rect",
                return_value=WindowRect(10, 20, 1920, 1080),
            ),
            patch.object(self.game, "_send_swipe", create=True) as send,
        ):
            self.game.swipe_content((400, 748), (400, 148), 300)

        send.assert_called_once_with((410, 768), (410, 168), 300, check_stop=self.game._check_capture_stop)

    def test_swipe_rejects_a_point_above_the_frame(self):
        with (
            patch.object(self.game, "activate", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(
                self.game,
                "_validated_rect",
                return_value=WindowRect(10, 20, 1920, 1080),
            ),
            patch.object(self.game, "_send_swipe", create=True) as send,
        ):
            with self.assertRaises(RuntimeError):
                self.game.swipe_content((400, 800), (400, -1), 300)

        send.assert_not_called()

    def test_send_swipe_holds_the_button_until_the_end(self):
        """轨迹必须是「按下 → 多次移动 → 抬起」，中途不抬键（抬手就成点击了）。"""
        delays = []
        game = Epic7PcWindow(sleep_fn=delays.append)
        game._user32 = MagicMock()
        game._user32.GetSystemMetrics.side_effect = lambda metric: {
            76: 0, 77: 0, 78: 3200, 79: 2000,
        }[metric]
        batches = []

        def send_input(count, inputs, _size):
            batches.append(
                [inputs[index].data.mouse.flags for index in range(count)]
            )
            return count

        game._user32.SendInput.side_effect = send_input

        game._send_swipe((100, 900), (100, 300), 160)

        flags = [batch[0] for batch in batches]
        self.assertEqual(pc_window._MOUSEEVENTF_LEFTDOWN, flags[1])
        self.assertEqual(pc_window._MOUSEEVENTF_LEFTUP, flags[-1])
        self.assertNotIn(pc_window._MOUSEEVENTF_LEFTUP, flags[1:-1])
        self.assertTrue(
            all(
                flag == pc_window._MOUSEEVENTF_MOVE | pc_window._MOUSEEVENTF_ABSOLUTE | pc_window._MOUSEEVENTF_VIRTUALDESK
                for flag in [flags[0], *flags[2:-1]]
            )
        )
        # 160ms 按 16ms 一步 ⇒ 10 步，每步一次 sleep
        self.assertEqual(10, len(delays))


    def test_content_inputs_project_to_screen_once_without_the_old_y_offset(self):
        self.game.set_input_mode(pc_window.PC_INPUT_FOREGROUND)
        self.game._user32 = MagicMock()
        self.game._user32.GetSystemMetrics.side_effect = {76: 0, 77: 0, 78: 2400, 79: 1600}.__getitem__
        self.game._sleep = lambda delay: None
        sent = []
        with (
            patch.object(self.game, "activate", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_validated_rect", return_value=WindowRect(10, 20, 1920, 1080)),
            patch.object(self.game, "_restore_foreground") as restore,
            patch.object(self.game, "_send_mouse_input", side_effect=sent.append),
        ):
            self.game.click_content((0, 0))
            self.game.swipe_content((0, 0), (1919, 1079), 32)
        move = pc_window._MOUSEEVENTF_MOVE | pc_window._MOUSEEVENTF_ABSOLUTE | pc_window._MOUSEEVENTF_VIRTUALDESK
        points = [(event.dx, event.dy) for event in sent if event.flags == move]
        top_left = (round(10 * 65535 / 2399), round(20 * 65535 / 1599))
        bottom_right = (round(1929 * 65535 / 2399), round(1099 * 65535 / 1599))
        self.assertEqual(points[0:2], [top_left, top_left])
        self.assertEqual(points[-1], bottom_right)
        restore.assert_called_once()

    def test_invalid_or_stopped_native_input_does_not_activate_window(self):
        with patch.object(self.game, "activate") as activate:
            for point in ((1920, 0), (0, 1080), (0, -1), (-1, 0), (0, 0, 0), (0, 0.5)):
                with self.subTest(point=point):
                    with self.assertRaisesRegex(RuntimeError, "渲染区外"):
                        self.game.click_content(point)
                    with self.assertRaisesRegex(RuntimeError, "渲染区外"):
                        self.game.swipe_content((0, 0), point, 32)
            with self.assertRaises(ValueError):
                self.game.swipe_content((0, 0), (0, 100), 0)
            self.game.set_capture_stop_check(MagicMock(side_effect=ManualStop()))
            with self.assertRaises(ManualStop):
                self.game.click_content((0, 0))
            activate.assert_not_called()

    def test_stopped_native_swipe_releases_once_and_restores_focus(self):
        self.game.set_input_mode(pc_window.PC_INPUT_FOREGROUND)
        self.game._user32 = MagicMock()
        self.game._user32.GetSystemMetrics.side_effect = {76: 0, 77: 0, 78: 2400, 79: 1600}.__getitem__
        flags = []

        def stop_after_down():
            if pc_window._MOUSEEVENTF_LEFTDOWN in flags:
                raise ManualStop()

        self.game.set_capture_stop_check(stop_after_down)
        with (
            patch.object(self.game, "activate", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_validated_rect", return_value=WindowRect(10, 20, 1920, 1080)),
            patch.object(self.game, "_restore_foreground") as restore,
            patch.object(self.game, "_send_mouse_input", side_effect=lambda event: flags.append(event.flags)),
        ):
            with self.assertRaises(ManualStop):
                self.game.swipe_content((0, 0), (1919, 1079), 32)
        self.assertEqual(
            flags,
            [
                pc_window._MOUSEEVENTF_MOVE | pc_window._MOUSEEVENTF_ABSOLUTE | pc_window._MOUSEEVENTF_VIRTUALDESK,
                pc_window._MOUSEEVENTF_LEFTDOWN,
                pc_window._MOUSEEVENTF_LEFTUP,
            ],
        )
        restore.assert_called_once()


@pytest.mark.parametrize("system_dpi,monitor_dpi", [
    (120, 144),  # Assistant started at 125%, monitor changed to 150%.
    (144, 144),  # Initial 150%.
    (96, 96),    # Initial 100%.
    (96, 144),   # DPI-unaware thread reading a high-DPI window.
])
def test_pc_native_geometry_preflight_wgc_and_background_input(system_dpi, monitor_dpi, monkeypatch, tmp_path):
    """The default thread may see a different size than the physical calibration."""
    import ctypes
    from ctypes import wintypes
    from types import SimpleNamespace

    from auto_game_unified.core.pc_window_fit import Binding, Placement
    from auto_game_unified.core.pc_window_recovery import WindowSession, configure_desktop_session
    from auto_game_unified.desktop.preflight import run_preflight

    game = Epic7PcWindow(sleep_fn=lambda _: None)
    api = game._user32 = MagicMock()
    physical = ctypes.c_void_p(-4).value
    default = ctypes.c_void_p(-2).value
    state = {"context": default, "outer": WindowRect(100, 100, 1216, 721)}
    monitor = WindowRect(0, 0, 2560, 1536)
    binding = Binding(123, 45, 67, 1.0, "stove", monitor, "display-test")
    api.IsIconic.return_value = False
    api.IsZoomed.return_value = False
    api.GetWindowLongW.return_value = 0x16CF0000
    api.PostMessageW.return_value = 1

    def context(value):
        previous = state["context"]
        state["context"] = value.value if isinstance(value, ctypes.c_void_p) else value
        return previous

    def scale(value):
        return value if state["context"] == physical else round(value * system_dpi / monitor_dpi)

    def client_rect(_hwnd, out):
        outer = state["outer"]
        r = ctypes.cast(out, ctypes.POINTER(wintypes.RECT)).contents
        r.left, r.top, r.right, r.bottom = 0, 0, scale(outer.width - 18), scale(outer.height - 47)
        return 1

    def outer_rect(_hwnd, out):
        outer = state["outer"]
        r = ctypes.cast(out, ctypes.POINTER(wintypes.RECT)).contents
        r.left, r.top = scale(outer.left), scale(outer.top)
        r.right, r.bottom = scale(outer.left + outer.width), scale(outer.top + outer.height)
        return 1

    def project(_hwnd, out):
        outer = state["outer"]
        p = ctypes.cast(out, ctypes.POINTER(wintypes.POINT)).contents
        p.x, p.y = scale(outer.left + 9), scale(outer.top + 38)
        return 1

    def resize(_hwnd, _stack, x, y, width, height, _flags):
        assert state["context"] == physical
        state["outer"] = WindowRect(x, y, width, height)
        return 1

    api.SetThreadDpiAwarenessContext.side_effect = context
    api.GetClientRect.side_effect = client_rect
    api.GetWindowRect.side_effect = outer_rect
    api.ClientToScreen.side_effect = project
    api.SetWindowPos.side_effect = resize
    api.GetSystemMetrics.side_effect = lambda key: scale({76: 0, 77: 0, 78: 2560, 79: 1536}[key])
    monkeypatch.setattr(game, "_find_window", lambda: 123)
    monkeypatch.setattr(game, "_binding", lambda _: binding)
    monkeypatch.setattr(game, "_content_owner", lambda _: (binding.pid, binding.thread, binding.started))
    monkeypatch.setattr(game, "_ensure_input_allowed", lambda _: None)
    monkeypatch.setattr(game, "_placement", lambda _: Placement(
        0, 1, (0, 0), (0, 0), (100, 100, 1316, 821)
    ))
    monkeypatch.setattr(game, "_wgc_bounds", lambda _: (
        state["outer"].left, state["outer"].top,
        state["outer"].left + state["outer"].width, state["outer"].top + state["outer"].height,
    ))
    # A non-black, spatially varying DWM frame with distinctive client corners.
    bgra = np.full((1127, 1938, 4), 80, dtype=np.uint8)
    bgra[:, 970:, :3] = 150
    bgra[38, 9, :3] = (10, 20, 30)
    bgra[1117, 1928, :3] = (40, 50, 60)
    game._wgc = MagicMock(hwnd=123, active=True)
    game._wgc.read_after.return_value = SimpleNamespace(bgra=bgra)

    with (tmp_path / "ownership").open("wb") as lock:
        session = WindowSession(tmp_path, "owner", lock)
        configure_desktop_session(session)
        try:
            report = run_preflight(window_backend="pc", pc_window_factory=lambda: game,
                                   platform_name="Windows", pc_manual_check=True)
            assert report.can_start, report.message
            assert game._rect(123).size == (1920, 1080)
            assert game._outer_rect(123).size == (1938, 1127)
            assert state["context"] == default
            # Prove that without an explicit thread context Windows gives the
            # different logical size observed in user logs.
            raw = wintypes.RECT()
            client_rect(123, ctypes.byref(raw))
            assert (raw.right, raw.bottom) == (
                round(1920 * system_dpi / monitor_dpi), round(1080 * system_dpi / monitor_dpi)
            )
            captured = game.capture_bound_content()
            assert tuple(captured.rgb[0, 0]) == (30, 20, 10)
            assert tuple(captured.rgb[-1, -1]) == (60, 50, 40)
            game.click_bound_content(captured, (1919, 1079))
            assert any(call.args[-1] == ((1079 << 16) | 1919) for call in api.PostMessageW.call_args_list)
            api.SetForegroundWindow.assert_not_called()
            game.set_input_mode(pc_window.PC_INPUT_FOREGROUND)
            target = game._content_target(123)
            assert target.rect == WindowRect(109, 138, 1920, 1080)
            assert target.desktop == monitor
            assert state["context"] == default
            # Real size errors still fail, and DPI context is restored on exceptions.
            state["outer"] = WindowRect(100, 100, 1937, 1127)
            with pytest.raises(RuntimeError, match="1919x1080"):
                game._validated_rect(123)
            assert state["context"] == default
        finally:
            configure_desktop_session(None)


def test_physical_dpi_context_is_reentrant_and_thread_local():
    from concurrent.futures import ThreadPoolExecutor

    game = Epic7PcWindow()
    game._user32 = MagicMock()
    other = Epic7PcWindow()
    other._user32 = MagicMock()
    dpi = game._user32.SetThreadDpiAwarenessContext
    other_dpi = other._user32.SetThreadDpiAwarenessContext
    old_context = 1234
    dpi.return_value = old_context
    other_dpi.return_value = old_context

    def other_thread():
        with other._physical_pixels():
            with other._physical_pixels():
                assert other_dpi.call_count == 1
        assert other_dpi.call_count == 2
        assert other_dpi.call_args.args[0] == old_context

    with pytest.raises(RuntimeError, match="test error"):
        with game._physical_pixels():
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(other_thread).result(timeout=10)
            with game._physical_pixels():
                assert dpi.call_count == 1
                raise RuntimeError("test error")
    assert dpi.call_count == 2
    assert dpi.call_args.args[0] == old_context
    # The exception must not leave a stale active marker on this thread.
    with game._physical_pixels():
        assert dpi.call_count == 3
    assert dpi.call_count == 4
    # A failed entry cannot mark this thread active or bypass a subsequent check.
    dpi.return_value = 0
    with pytest.raises(RuntimeError, match="物理像素"):
        with game._physical_pixels():
            pytest.fail("failed DPI entry must not authorize geometry")
    assert dpi.call_count == 5
    dpi.return_value = old_context
    with game._physical_pixels():
        assert dpi.call_count == 6
    assert dpi.call_count == 7
