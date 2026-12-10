from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import numpy as np

from auto_game_unified.core.runtime import ManualStop, Runtime


class RuntimeTests(unittest.TestCase):
    def test_swipe_is_logged_and_sent_once(self):
        swipes: list[tuple[tuple[int, int], tuple[int, int], int]] = []
        lines: list[str] = []
        runtime = Runtime(
            lambda: np.zeros((10, 10, 3), dtype=np.uint8),
            lambda _: None,
            swipe=lambda start, end, duration: swipes.append((start, end, duration)),
            emit=lines.append,
        )

        runtime.swipe((1300, 850), (1300, 220), 500, "shop-scroll-bottom")

        self.assertEqual([((1300, 850), (1300, 220), 500)], swipes)
        self.assertTrue(
            any(
                "执行滑动 动作=shop-scroll-bottom" in line
                and "起点=(1300, 850)" in line
                and "终点=(1300, 220)" in line
                for line in lines
            )
        )

    def test_dry_run_swipe_logs_without_sending(self):
        swipes: list[tuple[tuple[int, int], tuple[int, int], int]] = []
        lines: list[str] = []
        runtime = Runtime(
            lambda: np.zeros((10, 10, 3), dtype=np.uint8),
            lambda _: None,
            swipe=lambda start, end, duration: swipes.append((start, end, duration)),
            dry_run=True,
            emit=lines.append,
        )

        runtime.swipe((1300, 850), (1300, 220), 500, "shop-scroll-bottom")

        self.assertEqual([], swipes)
        self.assertTrue(any("空跑 执行滑动" in line for line in lines))

    def test_wheel_is_logged_and_sent_once(self):
        """滚轮通道是主线补星新增的能力，老路线没有它也不该被改到。"""
        wheels: list[tuple[tuple[int, int], int]] = []
        lines: list[str] = []
        runtime = Runtime(
            lambda: np.zeros((10, 10, 3), dtype=np.uint8),
            lambda _: None,
            wheel=lambda point, notches: wheels.append((point, notches)),
            emit=lines.append,
        )

        runtime.wheel((200, 700), -3, "scroll-chapters")

        self.assertEqual([((200, 700), -3)], wheels)
        self.assertTrue(
            any(
                "执行滚轮 动作=scroll-chapters" in line
                and "点=(200, 700)" in line
                and "格数=-3" in line
                for line in lines
            )
        )

    def test_dry_run_wheel_logs_without_sending(self):
        wheels: list[tuple[tuple[int, int], int]] = []
        lines: list[str] = []
        runtime = Runtime(
            lambda: np.zeros((10, 10, 3), dtype=np.uint8),
            lambda _: None,
            wheel=lambda point, notches: wheels.append((point, notches)),
            dry_run=True,
            emit=lines.append,
        )

        runtime.wheel((200, 700), -3, "scroll-stages")

        self.assertEqual([], wheels)
        self.assertTrue(any("空跑 执行滚轮" in line for line in lines))

    def test_wheel_without_a_channel_fails_loudly(self):
        runtime = Runtime(lambda: np.zeros((10, 10, 3), dtype=np.uint8), lambda _: None)
        with self.assertRaises(RuntimeError) as caught:
            runtime.wheel((200, 700), -3, "scroll-chapters")
        self.assertIn("未配置滚轮动作", str(caught.exception))

    def test_capture_guard_time_is_excluded_from_runtime_clock(self):
        clock = [10.0]
        guarded = np.full((3, 4, 3), 127, dtype=np.uint8)
        runtime = Runtime(
            lambda: guarded,
            lambda _: None,
            monotonic=lambda: clock[0],
        )

        def guard(runtime, screen):
            clock[0] += 7.0
            return screen, True

        runtime.set_capture_guard(guard)
        before = runtime.now()

        assert np.array_equal(runtime.capture(), guarded)
        assert runtime.now() == before

    def test_p_stop_saves_last_frame_and_prevents_the_next_click(self):
        stop_states = iter([False, True])
        clicks: list[tuple[int, int]] = []
        lines: list[str] = []
        with TemporaryDirectory() as directory:
            runtime = Runtime(
                lambda: np.full((3, 4, 3), 127, dtype=np.uint8),
                clicks.append,
                diagnostic_dir=Path(directory),
                emit=lines.append,
                stop_requested=lambda: next(stop_states),
            )

            runtime.capture()
            with self.assertRaises(ManualStop):
                runtime.click((12, 34), "must-not-click")

            diagnostics = list(Path(directory).glob("*_manual_stop.png"))

        self.assertEqual([], clicks)
        self.assertEqual(1, len(diagnostics))
        self.assertEqual(
            1,
            sum("用户按下 P，正在中断自动化" in line for line in lines),
        )

    def test_stop_is_latched_when_hotkey_only_reports_once(self):
        signal = Mock(side_effect=[True, False])
        click = Mock()
        runtime = Runtime(
            lambda: np.zeros((3, 4, 3), dtype=np.uint8),
            click,
            emit=lambda _: None,
            stop_requested=signal,
        )

        for _ in range(3):
            with self.assertRaises(ManualStop):
                runtime.click((12, 34), "must-not-click")

        click.assert_not_called()
        signal.assert_called_once()

    def test_stop_survives_log_or_diagnostic_failure(self):
        for log_failure, diagnostic_failure, emit_failure in (
            (True, False, False),
            (False, True, False),
            (True, True, True),
        ):
            with self.subTest(
                log_failure=log_failure, diagnostic_failure=diagnostic_failure,
                emit_failure=emit_failure,
            ), TemporaryDirectory() as directory:
                signal = Mock(side_effect=[False, True, False])
                capture = Mock(return_value=np.zeros((3, 4, 3), dtype=np.uint8))
                click, swipe, wheel, back, wake = (Mock() for _ in range(5))
                emit = Mock(side_effect=BrokenPipeError("output closed") if emit_failure else None)
                runtime = Runtime(
                    capture, click, swipe=swipe, wheel=wheel, back=back, wake=wake,
                    diagnostic_dir=Path(directory),
                    stop_requested=signal, emit=emit,
                )
                frame = runtime.capture()
                log_error = OSError("disk full") if log_failure else None
                diagnostic_error = RuntimeError("PNG failed") if diagnostic_failure else None
                with (
                    patch.object(runtime, "log", side_effect=log_error) as log,
                    patch.object(runtime, "save_diagnostic", side_effect=diagnostic_error) as diagnostic,
                ):
                    for operation in (
                        lambda runtime=runtime: runtime.click((1, 2), "click"),
                        lambda runtime=runtime: runtime.click((1, 2), "wake-campfire-ui"),
                        lambda runtime=runtime: runtime.swipe((1, 2), (3, 4), 200, "swipe"),
                        lambda runtime=runtime: runtime.wheel((1, 2), 1, "wheel"),
                        runtime.back,
                        runtime.capture,
                        runtime.check_stop,
                    ):
                        with self.assertRaises(ManualStop):
                            operation()
                    log.assert_called_once_with("用户按下 P，正在中断自动化")
                    diagnostic.assert_called_once_with("manual_stop", frame)
                for channel in (click, swipe, wheel, back, wake):
                    channel.assert_not_called()
                capture.assert_called_once()
                self.assertEqual(2, signal.call_count)
                emit.assert_called_once()
                self.assertIn("人工停止附加产物留存失败", emit.call_args.args[0])

    def test_back_is_logged_and_not_sent_in_dry_run(self):
        backs: list[bool] = []
        lines: list[str] = []
        runtime = Runtime(
            lambda: np.zeros((10, 10, 3), dtype=np.uint8),
            lambda _: None,
            back=lambda: backs.append(True),
            dry_run=True,
            emit=lines.append,
        )

        runtime.back("return-home")

        self.assertEqual([], backs)
        self.assertTrue(any("执行返回 动作=return-home" in line for line in lines))

    def test_dry_run_streams_but_does_not_click(self):
        clicks: list[tuple[int, int]] = []
        messages: list[str] = []
        runtime = Runtime(
            lambda: np.zeros((3, 4, 3), dtype=np.uint8),
            clicks.append,
            dry_run=True,
            emit=messages.append,
        )

        runtime.click((12, 34), "select-first-row")

        self.assertEqual([], clicks)
        self.assertTrue(any("空跑" in message and "动作=select-first-row" in message for message in messages))

    def test_live_run_clicks_and_diagnostic_is_saved(self):
        clicks: list[tuple[int, int]] = []
        with TemporaryDirectory() as directory:
            runtime = Runtime(
                lambda: np.full((3, 4, 3), 127, dtype=np.uint8),
                clicks.append,
                diagnostic_dir=Path(directory),
            )

            runtime.click((12, 34), "challenge")
            path = runtime.save_diagnostic("unknown")

            self.assertEqual([(12, 34)], clicks)
            self.assertTrue(path.exists())
            self.assertTrue(path.name.endswith("_unknown.png"))

    def test_diagnostics_keep_only_the_newest_limit(self):
        with TemporaryDirectory() as directory:
            runtime = Runtime(
                lambda: np.full((3, 4, 3), 127, dtype=np.uint8),
                lambda _: None,
                diagnostic_dir=Path(directory),
                diagnostic_limit=2,
                emit=lambda _: None,
            )

            runtime.save_diagnostic("first")
            runtime.save_diagnostic("second")
            runtime.save_diagnostic("third")

            diagnostics = list(Path(directory).glob("*_*.png"))
            self.assertEqual(2, len(diagnostics))
            self.assertFalse(any("first" in path.name for path in diagnostics))

    def test_current_frame_is_overwritten_instead_of_accumulated(self):
        frames = iter(
            [
                np.zeros((3, 4, 3), dtype=np.uint8),
                np.full((3, 4, 3), 255, dtype=np.uint8),
            ]
        )
        with TemporaryDirectory() as directory:
            runtime = Runtime(
                lambda: next(frames),
                lambda _: None,
                diagnostic_dir=Path(directory),
                emit=lambda _: None,
            )

            first = runtime.save_current_frame()
            second = runtime.save_current_frame()

            self.assertEqual(first, second)
            self.assertEqual("current.png", second.name)
            self.assertEqual(1, len(list(Path(directory).glob("current*.png"))))


if __name__ == "__main__":
    unittest.main()
