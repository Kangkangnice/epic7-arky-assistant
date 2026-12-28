from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pytest

from auto_game_unified.core.runtime import ManualStop, PortraitCapture, PortraitInput, Runtime, SceneEvidenceUnconfirmed


class RuntimeTests(unittest.TestCase):
    def test_poll_clock_belongs_to_current_capture_and_does_not_credit_popup_handling(self):
        now = 0.0

        def grab():
            nonlocal now
            now += 1.0
            return np.zeros((1080, 1920, 3), dtype=np.uint8)

        def clear_guard(_runtime, frame):
            nonlocal now
            now += .25
            return frame, False

        runtime = Runtime(grab, lambda _: None, monotonic=lambda: now)
        runtime.set_capture_guard(clear_guard)
        first = runtime.capture()
        self.assertEqual(runtime.capture_returned_at(first), 1.0)
        self.assertEqual(runtime.capture_elapsed(first), 1.0)
        self.assertEqual(now, 1.25)
        self.assertIsNone(runtime.capture_returned_at(first.copy()))
        self.assertIsNone(runtime.capture_elapsed(first.copy()))

        def recapture(_runtime, _frame):
            return runtime.capture_unguarded(), True

        runtime.set_capture_guard(recapture)
        second = runtime.capture()
        self.assertIsNone(runtime.capture_returned_at(first))
        self.assertIsNone(runtime.capture_returned_at(second))
        self.assertIsNone(runtime.capture_elapsed(second))

        runtime.set_capture_guard(lambda _runtime, frame: (frame.copy(), False))
        third = runtime.capture()
        self.assertIsNone(runtime.capture_returned_at(third))
        self.assertIsNone(runtime.capture_elapsed(third))

    def test_swipe_is_logged_and_sent_once(self):
        swipes: list[tuple[tuple[int, int], tuple[int, int], int]] = []
        lines: list[str] = []
        runtime = Runtime(
            lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
            lambda _: None,
            swipe=lambda start, end, duration: swipes.append((start, end, duration)),
            emit=lines.append,
        )

        runtime.capture()
        runtime.swipe((1300, 850), (1300, 220), 500, "shop-scroll-bottom")

        self.assertEqual([((1300, 850), (1300, 220), 500)], swipes)
        self.assertTrue(
            any(
                "发起滑动 动作=shop-scroll-bottom" in line
                and "起点=(1300, 850)" in line
                and "终点=(1300, 220)" in line
                for line in lines
            )
        )

    def test_dry_run_swipe_logs_without_sending(self):
        swipes: list[tuple[tuple[int, int], tuple[int, int], int]] = []
        lines: list[str] = []
        runtime = Runtime(
            lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
            lambda _: None,
            swipe=lambda start, end, duration: swipes.append((start, end, duration)),
            dry_run=True,
            emit=lines.append,
        )

        runtime.capture()
        runtime.swipe((1300, 850), (1300, 220), 500, "shop-scroll-bottom")

        self.assertEqual([], swipes)
        self.assertTrue(any("空跑 发起滑动" in line for line in lines))

    def test_capture_guard_time_is_excluded_from_runtime_clock(self):
        clock = [10.0]
        guarded = np.full((1080, 1920, 3), 127, dtype=np.uint8)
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

    def test_capture_breakdown_names_nested_guard_recapture_and_does_not_leak(self):
        from auto_game_unified.core.capture_timing import CaptureTiming

        captured = []
        def grab():
            captured.append(len(captured) + 1)
            return np.full((1080, 1920, 3), captured[-1], dtype=np.uint8)

        runtime = Runtime(grab, lambda _: self.fail("measurement must not send input"))
        runtime.set_capture_guard(lambda rt, _: (rt.capture_unguarded(), False))
        timing = CaptureTiming()
        with timing.collect():
            frame = runtime.capture()
        self.assertTrue(np.all(frame == 2))
        self.assertEqual({"callback": 2, "runtime_guard": 1}, timing.calls)
        runtime.capture()
        self.assertEqual([1, 2, 3, 4], captured)
        self.assertEqual({"callback": 2, "runtime_guard": 1}, timing.calls)

    def test_p_stop_saves_last_frame_and_prevents_the_next_click(self):
        stop_states = iter([False, True])
        clicks: list[tuple[int, int]] = []
        lines: list[str] = []
        with TemporaryDirectory() as directory:
            runtime = Runtime(
                lambda: np.full((1080, 1920, 3), 127, dtype=np.uint8),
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
            sum("收到停止请求，正在中断自动化" in line for line in lines),
        )

    def test_back_is_logged_and_not_sent_in_dry_run(self):
        backs: list[bool] = []
        lines: list[str] = []
        runtime = Runtime(
            lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
            lambda _: None,
            back=lambda: backs.append(True),
            dry_run=True,
            emit=lines.append,
        )

        runtime.back("return-home")

        self.assertEqual([], backs)
        self.assertTrue(any("发起返回操作 动作=return-home" in line for line in lines))

    def test_dry_run_streams_but_does_not_click(self):
        clicks: list[tuple[int, int]] = []
        messages: list[str] = []
        runtime = Runtime(
            lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
            clicks.append,
            dry_run=True,
            emit=messages.append,
        )

        runtime.capture()
        runtime.click((12, 34), "select-first-row")

        self.assertEqual([], clicks)
        self.assertTrue(any("空跑" in message and "动作=select-first-row" in message for message in messages))

    def test_click_failure_logs_attempt_not_success(self):
        lines = []

        def fail(_point):
            raise RuntimeError("input failed")

        runtime = Runtime(
            lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
            fail,
            emit=lines.append,
        )
        runtime.capture()
        with self.assertRaisesRegex(RuntimeError, "input failed"):
            runtime.click((12, 34), "challenge")
        self.assertEqual(1, len(lines))
        self.assertIn("发起点击 动作=challenge", lines[0])
        self.assertNotIn("成功", lines[0])

    def test_live_run_clicks_and_diagnostic_is_saved(self):
        clicks: list[tuple[int, int]] = []
        with TemporaryDirectory() as directory:
            runtime = Runtime(
                lambda: np.full((1080, 1920, 3), 127, dtype=np.uint8),
                clicks.append,
                diagnostic_dir=Path(directory),
            )

            runtime.capture()
            runtime.click((12, 34), "challenge")
            path = runtime.save_diagnostic("unknown")

            self.assertEqual([(12, 34)], clicks)
            self.assertTrue(path.exists())
            self.assertTrue(path.name.endswith("_unknown.png"))

    def test_diagnostics_keep_only_the_newest_limit(self):
        with TemporaryDirectory() as directory:
            runtime = Runtime(
                lambda: np.full((1080, 1920, 3), 127, dtype=np.uint8),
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
                np.zeros((1080, 1920, 3), dtype=np.uint8),
                np.full((1080, 1920, 3), 255, dtype=np.uint8),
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


    def test_current_frame_skips_identical_pixels_but_not_changed_shape(self):
        from unittest.mock import patch

        frame = np.zeros((3, 4, 3), dtype=np.uint8)
        with TemporaryDirectory() as directory:
            runtime = Runtime(lambda: frame, lambda _: None,
                              diagnostic_dir=Path(directory), emit=lambda _: None)
            with patch.object(runtime, "_write_image", wraps=runtime._write_image) as writer:
                runtime.save_current_frame(frame)
                runtime.save_current_frame(frame.copy())
                self.assertEqual(writer.call_count, 1)
                runtime.save_current_frame(frame.reshape(4, 3, 3))
                self.assertEqual(writer.call_count, 2)


    def test_original_capture_is_required_and_bad_channels_cannot_send_input(self):
        valid = np.zeros((1080, 1920, 3), np.uint8)
        captures = iter((valid, np.zeros((1132, 1982, 3), np.uint8), valid))
        calls = []
        runtime = Runtime(lambda: next(captures), calls.append, emit=lambda _: None)
        with self.assertRaises(SceneEvidenceUnconfirmed):
            runtime.click((0, 0), "before-capture")
        runtime.capture()
        runtime.require_action_frame((1920, 1080))
        with self.assertRaises(SceneEvidenceUnconfirmed):
            runtime.require_action_frame((1080, 1920))
        for point in ((-1, 0), (1920, 1079), (1919, 1080), (1.0, 2)):
            with self.subTest(point=point), self.assertRaises(SceneEvidenceUnconfirmed):
                runtime.click(point, "outside")
        runtime.click((1919, 1079), "valid")
        with self.assertRaises(SceneEvidenceUnconfirmed):
            runtime.capture()
        with self.assertRaises(SceneEvidenceUnconfirmed):
            runtime.click((0, 0), "after-failed-capture")
        runtime.capture()
        runtime.click((0, 0), "fresh")
        self.assertEqual([(1919, 1079), (0, 0)], calls)

    def test_registered_portrait_keeps_its_own_physical_bounds_and_direction(self):
        frame = np.zeros((1920, 1080, 3), np.uint8)
        portrait = [True]
        calls = []
        runtime = Runtime(lambda: PortraitCapture(frame), lambda _: self.fail("horizontal input"), emit=lambda _: None)
        with self.assertRaises(SceneEvidenceUnconfirmed):
            runtime.capture()
        runtime.bind_portrait_input(PortraitInput(lambda: portrait[0], calls.append, lambda *_: None))
        self.assertIs(runtime.capture(), frame)
        runtime.require_action_frame((1080, 1920))
        with self.assertRaises(SceneEvidenceUnconfirmed):
            runtime.require_action_frame((1920, 1080))
        runtime.click((1079, 1919), "portrait-last-pixel")
        with self.assertRaises(SceneEvidenceUnconfirmed):
            runtime.click((1080, 1919), "outside-portrait")
        portrait[0] = False
        with self.assertRaises(SceneEvidenceUnconfirmed):
            runtime.click((1, 1), "stale-direction")
        self.assertEqual([(1079, 1919)], calls)

    def test_current_frame_no_file_does_not_interrupt_route(self):
        from unittest.mock import patch

        frame = np.zeros((3, 4, 3), dtype=np.uint8)
        with TemporaryDirectory() as directory:
            runtime = Runtime(lambda: frame, lambda _: None,
                              diagnostic_dir=Path(directory), emit=lambda _: None)
            with patch.object(runtime, "_write_image", return_value=None):
                runtime.save_current_frame(frame)
            self.assertIsNone(runtime._current_frame_identity)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_unsupported_capture_option_never_reaches_live_runtime(monkeypatch, backend):
    from auto_game_unified import main

    def no_device():
        pytest.fail("An unsupported capture option touched the live device")

    monkeypatch.setattr(main, "Epic7PcWindow" if backend == "pc" else "Epic7Window", no_device)
    with pytest.raises(TypeError, match="unsupported_capture_mode"):
        main._build_runtime("sanctuary", False, window_backend=backend, unsupported_capture_mode=False)


if __name__ == "__main__":
    unittest.main()
