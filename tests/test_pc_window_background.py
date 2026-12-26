"""PC 窗口消息、严格后台边界、坐标换算和输入通道接线。"""

import os
import unittest
from unittest.mock import MagicMock, Mock, patch

import numpy as np

from auto_game_unified.core.pc_window import (
    PC_INPUT_BACKGROUND,
    PC_INPUT_ENV,
    PC_INPUT_FOREGROUND,
    PC_INPUT_MODES,
    Epic7PcWindow,
    WindowRect,
    _MK_LBUTTON,
    _WM_LBUTTONDOWN,
    _WM_LBUTTONUP,
    _WM_MOUSEMOVE,
)
from auto_game_unified import main as main_module


class InputModeSwitchTests(unittest.TestCase):
    def setUp(self):
        self.game = Epic7PcWindow()

    def test_default_is_background(self):
        self.assertEqual(self.game.input_mode, PC_INPUT_BACKGROUND)

    def test_unknown_mode_is_rejected_instead_of_silently_falling_back(self):
        with self.assertRaisesRegex(ValueError, "未知的 PC 输入通道"):
            self.game.set_input_mode("backgroundd")

    def test_switching_to_background_is_reported(self):
        messages: list[str] = []
        self.game.set_event_sink(messages.append)
        self.game.set_input_mode(PC_INPUT_BACKGROUND)
        self.assertEqual(self.game.input_mode, PC_INPUT_BACKGROUND)
        self.assertTrue(any("通道=background" in line for line in messages))

    def test_minimized_window_is_restored_before_touching_it(self):
        """最小化导致客户区 0×0 时需还原；先 SW_SHOWNOACTIVATE，失败再 SW_RESTORE。"""
        messages: list[str] = []
        self.game.set_event_sink(messages.append)
        self.game._user32 = MagicMock()
        states = [True, False]  # 第一次问：最小化；ShowWindow 之后再问：已还原

        def iconic(_hwnd):
            return states.pop(0) if states else False

        self.game._user32.IsIconic.side_effect = iconic
        self.game._restore_if_minimized(123)
        self.game._user32.ShowWindow.assert_called_once_with(123, 0x0004)
        self.assertTrue(any("已最小化" in line for line in messages))

    def test_click_dispatches_to_background_when_selected(self):
        self.game.set_input_mode(PC_INPUT_BACKGROUND)
        with patch.object(self.game, "_background_click") as background:
            self.game.click_content((900, 1000))
        background.assert_called_once_with((900, 1000), target=None, check_target=self.game._check_capture_stop)


class BackgroundClickMessageTests(unittest.TestCase):
    def _run(self, point):
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_validated_rect", return_value=self.rect),
        ):
            self.game.click_content(point)

    def test_stop_before_down_and_release_after_down(self):
        from auto_game_unified.core.runtime import ManualStop

        user32 = self.game._user32
        self.game.set_capture_stop_check(Mock(side_effect=[None, None, None, ManualStop()]))
        with self.assertRaises(ManualStop):
            self._run((900, 1000))
        self.assertEqual(user32.PostMessageW.call_count, 1)
        self.game.set_capture_stop_check(lambda: None)
        self.game._sleep = Mock(side_effect=ManualStop())
        with self.assertRaises(ManualStop):
            self._run((900, 1000))
        self.assertEqual(user32.PostMessageW.call_args.args[1], _WM_LBUTTONUP)

    def test_failed_background_input_stops_at_failed_stage(self):
        from auto_game_unified.core.runtime import PurchaseReceiptUnclear, SceneEvidenceUnconfirmed

        for stage in range(3):
            with self.subTest(stage=stage):
                post = self.game._user32.PostMessageW
                post.reset_mock()
                post.side_effect = [1] * stage + [0]
                error = PurchaseReceiptUnclear if stage == 2 else SceneEvidenceUnconfirmed
                with self.assertRaises(error):
                    self._run((900, 1000))
                self.assertEqual(post.call_count, stage + 1)
                self.game._user32.SetCursorPos.assert_not_called()

    def setUp(self):
        self.game = Epic7PcWindow()
        self.game.set_input_mode(PC_INPUT_BACKGROUND)
        self.game._user32 = MagicMock()
        self.rect = WindowRect(100, 200, 1920, 1080)

    def test_click_and_back_use_only_target_window_messages(self):
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_validated_rect", return_value=self.rect),
            patch.object(self.game, "_sleep"),
            patch.object(self.game, "activate") as activate,
        ):
            self.game.click_content((900, 1000))
            self.game.back()
        pos = (1000 << 16) | 900
        self.assertEqual([c.args for c in self.game._user32.PostMessageW.call_args_list],
                         [(123, _WM_MOUSEMOVE, 0, pos), (123, _WM_LBUTTONDOWN, _MK_LBUTTON, pos),
                          (123, _WM_LBUTTONUP, 0, pos), (123, 0x100, 27, 0x10001),
                          (123, 0x101, 27, 0xC0010001)])
        activate.assert_not_called()
        self.game._user32.SetCursorPos.assert_not_called()
        self.game._user32.SendMessageW.assert_not_called()
        self.game._user32.SendInput.assert_not_called()

    def test_background_mode_keeps_working_when_game_is_foreground(self):
        user32 = self.game._user32
        user32.GetForegroundWindow.return_value = 123
        user32.IsIconic.return_value = False
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_check_display_mode", return_value=None),
            patch.object(self.game, "_rect", return_value=self.rect),
            patch.object(self.game, "_capture_client_wgc", return_value=frame),
            patch.object(self.game, "_sleep"),
            patch.object(self.game, "activate") as activate,
        ):
            canvas = self.game.capture()
            self.game.click_content((900, 1000))
            self.game.swipe_content((1380, 447), (710, 447), 48)
            self.game.back()
        self.assertEqual(canvas.shape, (1080, 1920, 3))
        self.assertEqual(
            [call.args[1] for call in user32.PostMessageW.call_args_list],
            [_WM_MOUSEMOVE, _WM_LBUTTONDOWN, _WM_LBUTTONUP,
             _WM_MOUSEMOVE, _WM_LBUTTONDOWN, _WM_MOUSEMOVE,
             _WM_MOUSEMOVE, _WM_MOUSEMOVE, _WM_LBUTTONUP, 0x100, 0x101],
        )
        activate.assert_not_called()
        user32.SetForegroundWindow.assert_not_called()
        user32.SetCursorPos.assert_not_called()
        user32.SendInput.assert_not_called()
        user32.SendMessageW.assert_not_called()

    def test_background_calibration_restores_maximized_without_activation(self):
        user32 = self.game._user32
        user32.GetForegroundWindow.return_value = 999
        user32.IsIconic.return_value = False
        user32.IsZoomed.side_effect = [True, False]
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_check_display_mode", return_value=None),
            patch.object(self.game, "_rect", return_value=self.rect),
            patch.object(self.game, "activate") as activate,
        ):
            self.assertEqual(self.game.ensure_render_size().after, self.rect)
        user32.ShowWindow.assert_called_once_with(123, 4)
        activate.assert_not_called()
        user32.SetForegroundWindow.assert_not_called()
        user32.SetCursorPos.assert_not_called()
        user32.SendInput.assert_not_called()

    def _swipe(self, start, end):
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_validated_rect", return_value=self.rect),
            patch.object(self.game, "activate", side_effect=AssertionError("后台禁止置前")),
        ):
            self.game.swipe_content(start, end, 48)

    def test_drag_routes_use_client_messages_in_both_axes(self):
        user32 = self.game._user32
        for start, end in (
            ((1300, 850), (1300, 220)), ((1700, 380), (1700, 900)),
            ((1180, 500), (1180, 920)), ((300, 620), (676, 917)),
            ((1380, 447), (710, 447)),
        ):
            with self.subTest(start=start):
                user32.PostMessageW.reset_mock()
                self._swipe(start, end)
                events = [call.args for call in user32.PostMessageW.call_args_list]
                first = ((start[1]) << 16) | start[0]
                last = ((end[1]) << 16) | end[0]
                self.assertEqual(events[0], (123, _WM_MOUSEMOVE, 0, first))
                self.assertEqual(events[1], (123, _WM_LBUTTONDOWN, _MK_LBUTTON, first))
                self.assertEqual(events[-2], (123, _WM_MOUSEMOVE, _MK_LBUTTON, last))
                self.assertEqual(events[-1], (123, _WM_LBUTTONUP, 0, last))
                self.assertEqual(len(events), 6)
                user32.SetCursorPos.assert_not_called()
                user32.SendInput.assert_not_called()
                user32.SetForegroundWindow.assert_not_called()

    def test_drag_releases_last_sent_position_on_stop(self):
        from auto_game_unified.core.runtime import ManualStop

        self.game._sleep = Mock(side_effect=ManualStop())
        with self.assertRaises(ManualStop):
            self._swipe((1300, 850), (1300, 220))
        events = self.game._user32.PostMessageW.call_args_list
        self.assertEqual(len(events), 4)
        self.assertEqual(events[-1].args, (123, _WM_LBUTTONUP, 0, events[-2].args[3]))

    def test_drag_rejects_invalid_endpoint_before_press(self):
        with self.assertRaisesRegex(RuntimeError, "渲染区外"):
            self._swipe((1200, 850), (1200, -1))
        self.game._user32.PostMessageW.assert_not_called()

    def test_out_of_bounds_is_rejected_even_when_game_is_foreground(self):
        self.game._user32.GetForegroundWindow.return_value = 123
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_validated_rect", return_value=self.rect),
            self.assertRaisesRegex(RuntimeError, "渲染区外"),
        ):
            self.game.click_content((900, -1))
        self.game._user32.PostMessageW.assert_not_called()


class InputModeConstantsTests(unittest.TestCase):
    def test_only_two_modes_are_supported(self):
        self.assertEqual(PC_INPUT_MODES, (PC_INPUT_FOREGROUND, PC_INPUT_BACKGROUND))


class InputModeWiringTests(unittest.TestCase):
    """CLI、环境变量与 PC 窗口输入模式接线：未显式指定 CLI 时不得覆盖桌面进程传入的 background。"""

    def test_cli_without_flag_does_not_claim_a_mode(self):
        self.assertIsNone(main_module.parse_args([]).pc_input_mode)

    def test_cli_accepts_explicit_background(self):
        args = main_module.parse_args(["--pc-input-mode", "background"])
        self.assertEqual(args.pc_input_mode, PC_INPUT_BACKGROUND)

    def test_env_background_survives_when_cli_is_silent(self):
        with (
            patch.dict(os.environ, {PC_INPUT_ENV: PC_INPUT_BACKGROUND}),
            patch.object(main_module, "_run_daily", return_value=0),
        ):
            code = main_module.main(["--daily", "--live", "--confirm", "RUN"])
            self.assertEqual(code, 0)
            self.assertEqual(os.environ[PC_INPUT_ENV], PC_INPUT_BACKGROUND)

    def test_explicit_cli_flag_overrides_env(self):
        with (
            patch.dict(os.environ, {PC_INPUT_ENV: PC_INPUT_BACKGROUND}),
            patch.object(main_module, "_run_daily", return_value=0),
        ):
            main_module.main(
                [
                    "--daily",
                    "--live",
                    "--confirm",
                    "RUN",
                    "--pc-input-mode",
                    PC_INPUT_FOREGROUND,
                ]
            )
            self.assertEqual(os.environ[PC_INPUT_ENV], PC_INPUT_FOREGROUND)

    def test_build_runtime_hands_env_mode_to_pc_window(self):
        fake_window = MagicMock()
        with (
            patch.dict(os.environ, {PC_INPUT_ENV: PC_INPUT_BACKGROUND}),
            patch.object(main_module, "Epic7PcWindow", return_value=fake_window),
            patch.object(main_module, "Runtime"),
            patch.object(main_module, "WindowsPStopHotkey"),
        ):
            main_module._build_runtime(
                "arena", dry_run=False, window_backend="pc"
            )
        fake_window.set_input_mode.assert_called_once_with(PC_INPUT_BACKGROUND)

    def test_build_runtime_defaults_to_background_when_env_missing(self):
        """CLI 与环境变量均未指定时默认 background；窗口层和入口兜底一致。"""
        fake_window = MagicMock()
        with (
            patch.dict(os.environ, {}, clear=False),
            patch.object(main_module, "Epic7PcWindow", return_value=fake_window),
            patch.object(main_module, "Runtime"),
            patch.object(main_module, "WindowsPStopHotkey"),
        ):
            os.environ.pop(PC_INPUT_ENV, None)
            main_module._build_runtime("arena", dry_run=False, window_backend="pc")
        fake_window.set_input_mode.assert_called_once_with(PC_INPUT_BACKGROUND)


if __name__ == "__main__":
    unittest.main()


def test_raw_background_drag_uses_client_pixels_without_moving_system_cursor():
    game = Epic7PcWindow(sleep_fn=lambda _: None)
    game._user32 = MagicMock()
    with (
        patch.object(game, "_find_window", return_value=123),
        patch.object(game, "_ensure_input_allowed"),
        patch.object(game, "_validated_rect", return_value=WindowRect(100, 200, 1920, 1080)),
        patch.object(game, "activate", side_effect=AssertionError("后台禁止置前")),
    ):
        game.swipe_content((0, 1079), (1919, 0), 32)
    posts = game._user32.PostMessageW.call_args_list
    assert posts[0].args == (123, _WM_MOUSEMOVE, 0, 1079 << 16)
    assert posts[-1].args == (123, _WM_LBUTTONUP, 0, 1919)
    game._user32.SetCursorPos.assert_not_called()
    game._user32.SendInput.assert_not_called()
