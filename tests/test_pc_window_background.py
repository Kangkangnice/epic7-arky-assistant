"""PC 后台输入通道（SetCursorPos + WM_ACTIVATE + PostMessage）的行为测试。

只测「消息序列与坐标换算」这一层：真实的游戏是否响应，必须用
``tools/probe_background_input.py`` 在真机上量，测不出来不算通过。
"""

import ctypes
from ctypes import wintypes
import os
import unittest
from unittest.mock import MagicMock, Mock, patch

from auto_game_unified.core.pc_window import (
    LEGACY_TOP,
    PC_INPUT_BACKGROUND,
    PC_INPUT_ENV,
    PC_INPUT_FOREGROUND,
    PC_INPUT_MODES,
    Epic7PcWindow,
    WindowRect,
    _MK_LBUTTON,
    _WA_ACTIVE,
    _WM_ACTIVATE,
    _WM_LBUTTONDOWN,
    _WM_LBUTTONUP,
    _WM_MOUSEMOVE,
    _CURSOR_RESTORE_DELAY,
)
from auto_game_unified import main as main_module


class InputModeSwitchTests(unittest.TestCase):
    def setUp(self):
        self.game = Epic7PcWindow()

    def test_default_is_background(self):
        # 此断言验证默认点击通道；拖动和 ESC 由各自的执行方法处理。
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
        """最小化导致客户区 0×0 时需还原；先 SW_SHOWNOACTIVATE，失败再 SW_RESTORE。遮挡不是最小化，真实全遮挡样本仍可 BitBlt 抓帧。"""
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
            self.game.click((900, 1000))
        background.assert_called_once_with((900, 1000))


class BackgroundClickMessageTests(unittest.TestCase):
    def test_stop_before_down_and_release_after_down(self):
        from auto_game_unified.core.runtime import ManualStop

        user32 = self.game._user32
        self.game.set_capture_stop_check(Mock(side_effect=ManualStop()))
        with self.assertRaises(ManualStop):
            self._run((900, 1000))
        self.assertEqual(user32.PostMessageW.call_count, 1)
        self.game.set_capture_stop_check(lambda: None)
        self.game._sleep = Mock(side_effect=[None, None, None, ManualStop()])
        with self.assertRaises(ManualStop):
            self._run((900, 1000))
        self.assertEqual(user32.PostMessageW.call_args.args[1], _WM_LBUTTONUP)

    def test_restore_failure_is_reported_without_repeating_click(self):
        self.game._user32.SetCursorPos.side_effect = [1, 0]
        self.game._emit = Mock()
        self._run((900, 1000))
        self.assertIn("光标已还原=失败", self.game._emit.call_args.args[0])
        self.assertEqual(self.game._user32.PostMessageW.call_count, 3)

    def test_failed_background_input_stops_at_failed_stage(self):
        for cursor, posts, expected in [(0, [], 0), (1, [0], 1), (1, [1, 0], 2), (1, [1, 1, 0], 3)]:
            with self.subTest(expected=expected):
                user32 = self.game._user32
                user32.SetCursorPos.side_effect = [cursor, 1]
                user32.PostMessageW.reset_mock()
                user32.PostMessageW.side_effect = posts
                with self.assertRaises(RuntimeError):
                    self._run((900, 1000))
                self.assertEqual(user32.PostMessageW.call_count, expected)

    def setUp(self):
        self.game = Epic7PcWindow()
        self.game.set_input_mode(PC_INPUT_BACKGROUND)
        self.game._user32 = MagicMock()
        self.rect = WindowRect(100, 200, 1920, 1080)

    def _run(self, point, *, content=False):
        def fill_cursor(pointer):
            point = ctypes.cast(pointer, ctypes.POINTER(wintypes.POINT)).contents
            point.x, point.y = 640, 480
            return 1

        self.game._user32.GetCursorPos.side_effect = fill_cursor
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_validated_rect", return_value=self.rect),
        ):
            if content:
                self.game.click_content(point)
            else:
                self.game._background_click(point)
        return self.game._user32

    def test_canvas_point_is_converted_to_client_and_screen(self):
        user32 = self._run((900, 1000 + LEGACY_TOP))
        # 画布 y 减去顶部偏移后是客户区坐标；屏幕坐标 = 客户区原点 + 客户区坐标。
        self.assertEqual(user32.SetCursorPos.call_args_list[0].args, (1000, 1200))

    def test_message_sequence_moves_then_clicks(self):
        user32 = self._run((900, 1000 + LEGACY_TOP))
        expected_lparam = (1000 << 16) | 900
        posts = [call.args for call in user32.PostMessageW.call_args_list]
        self.assertEqual(
            posts,
            [
                (123, _WM_MOUSEMOVE, 0, expected_lparam),
                (123, _WM_LBUTTONDOWN, _MK_LBUTTON, expected_lparam),
                (123, _WM_LBUTTONUP, 0, expected_lparam),
            ],
        )
        user32.SendMessageW.assert_called_once_with(123, _WM_ACTIVATE, _WA_ACTIVE, 0)

    def test_content_click_packs_client_pixels_without_canvas_offset(self):
        with patch.object(self.game, "activate") as activate:
            user32 = self._run((1919, 1079), content=True)
        activate.assert_not_called()
        self.assertEqual(user32.SetCursorPos.call_args_list[0].args, (2019, 1279))
        packed = (1079 << 16) | 1919
        self.assertEqual(
            [call.args for call in user32.PostMessageW.call_args_list],
            [
                (123, _WM_MOUSEMOVE, 0, packed),
                (123, _WM_LBUTTONDOWN, _MK_LBUTTON, packed),
                (123, _WM_LBUTTONUP, 0, packed),
            ],
        )

    def test_unclear_content_click_is_not_replayed_or_routed_to_foreground(self):
        self.game._user32.PostMessageW.side_effect = [1, 1, 0]
        with patch.object(self.game, "activate") as activate:
            with self.assertRaisesRegex(RuntimeError, "抬起消息发送失败"):
                self._run((0, 0), content=True)
        activate.assert_not_called()
        self.assertEqual(
            [call.args[1] for call in self.game._user32.PostMessageW.call_args_list],
            [_WM_MOUSEMOVE, _WM_LBUTTONDOWN, _WM_LBUTTONUP],
        )

    def test_cursor_is_moved_before_messages_and_restored_after(self):
        user32 = self._run((900, 1000 + LEGACY_TOP))
        moves = user32.SetCursorPos.call_args_list
        self.assertEqual(moves[0].args, (1000, 1200))
        self.assertEqual(moves[-1].args, (640, 480))

    def test_point_outside_render_area_is_rejected(self):
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_validated_rect", return_value=self.rect),
            self.assertRaisesRegex(RuntimeError, "渲染区外"),
        ):
            self.game._background_click((900, LEGACY_TOP - 1))

    def test_swipe_goes_foreground_even_in_background_mode(self):
        """PC 拖拽须激活窗口走 SendInput，不以 PostMessage 轨迹替代。后台实测商品行不动，画面差 25.8 来自气泡；前台连续 5 次滚动成功，画面差 30~33。"""
        self.game.set_input_mode(PC_INPUT_BACKGROUND)
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_validated_rect", return_value=self.rect),
            patch.object(self.game, "activate", return_value=123) as activate,
            patch.object(self.game, "_send_swipe") as send_swipe,
            patch.object(self.game, "_restore_foreground", return_value=True) as restore,
        ):
            self.game.swipe((100, 100 + LEGACY_TOP), (200, 200 + LEGACY_TOP), 160)

        activate.assert_called_once()
        send_swipe.assert_called_once()
        # 滑完必须把前台还给用户原来的窗口（刷书签一轮滑 2 次，不还不行的）
        restore.assert_called_once()
        self.game._user32.PostMessageW.assert_not_called()
        self.game._user32.SetCursorPos.assert_not_called()

    def test_second_click_skips_restore_when_user_did_not_move_mouse(self):
        """连续点击只做一次瞬移（不来回还原），抖动砍半。"""
        self._run((900, 1000 + LEGACY_TOP))
        self.game._user32.reset_mock()
        self._run((900, 1000 + LEGACY_TOP))
        self.assertEqual(len(self.game._user32.SetCursorPos.call_args_list), 1)

    def test_cursor_is_restored_when_user_moves_mouse_between_clicks(self):
        """用户一动鼠标，下一次动作后就把光标还到他的新位置。"""
        self._run((900, 1000 + LEGACY_TOP))

        def moved(pointer):
            point = ctypes.cast(pointer, ctypes.POINTER(wintypes.POINT)).contents
            point.x, point.y = 10, 20
            return 1

        self.game._user32.GetCursorPos.side_effect = moved
        self.game._user32.reset_mock()
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_validated_rect", return_value=self.rect),
        ):
            self.game._background_click((900, 1000 + LEGACY_TOP))
        self.assertEqual(
            self.game._user32.SetCursorPos.call_args_list[-1].args, (10, 20)
        )

    def _trace_click(self, cursor=(640, 480)):
        """把等待与消息调用按真实先后记进同一条时间线，用来断言顺序。"""
        trace: list[tuple] = []

        def fill_cursor(pointer):
            point = ctypes.cast(pointer, ctypes.POINTER(wintypes.POINT)).contents
            point.x, point.y = cursor
            return 1

        self.game._user32.GetCursorPos.side_effect = fill_cursor
        self.game._user32.SetCursorPos.side_effect = (
            lambda x, y: trace.append(("SetCursorPos", x, y)) or 1
        )
        self.game._user32.PostMessageW.side_effect = (
            lambda _hwnd, msg, _wparam, _lparam: trace.append(("PostMessageW", msg)) or 1
        )
        self.game._sleep = lambda seconds: trace.append(("sleep", seconds))
        with (
            patch.object(self.game, "_find_window", return_value=123),
            patch.object(self.game, "_ensure_input_allowed"),
            patch.object(self.game, "_validated_rect", return_value=self.rect),
        ):
            self.game._background_click((900, 1000 + LEGACY_TOP))
        return trace

    def test_restore_delay_waits_after_button_up_before_restoring_cursor(self):
        """抬起后先等 0.12 秒，再把光标还给用户。"""
        trace = self._trace_click(cursor=(10, 20))
        up = trace.index(("PostMessageW", _WM_LBUTTONUP))
        restore = trace.index(("SetCursorPos", 10, 20))
        self.assertIn(("sleep", _CURSOR_RESTORE_DELAY), trace)
        self.assertLess(up, trace.index(("sleep", _CURSOR_RESTORE_DELAY)))
        self.assertLess(trace.index(("sleep", _CURSOR_RESTORE_DELAY)), restore)

    def test_no_restore_delay_when_cursor_is_not_restored(self):
        """用户没动鼠标时没有还原动作，也就不该多等这 0.12 秒。"""
        # 光标仍在上一发的落点上 ⇒ _background_cursor_begin 返回 None。
        self.game._cursor_anchor = (1000, 1200)
        trace = self._trace_click(cursor=(1000, 1200))
        self.assertEqual(
            [entry[1] for entry in trace if entry[0] == "SetCursorPos"],
            [1000],
        )
        self.assertNotIn(("sleep", _CURSOR_RESTORE_DELAY), trace)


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
