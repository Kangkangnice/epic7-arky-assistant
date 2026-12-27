from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from auto_game_unified.core.runtime import Runtime
from auto_game_unified.core.failure_history import FAILURE_WINDOW_ENV


class RuntimeLoggingTests(unittest.TestCase):
    def test_writes_and_streams_timestamped_log_entries(self):
        with TemporaryDirectory() as directory:
            log_path = Path(directory) / "arena.log"
            messages: list[str] = []
            runtime = Runtime(
                lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
                lambda _: None,
                log_path=log_path,
                emit=messages.append,
            )

            runtime.log("state=team action=battle-start")

            self.assertIn("state=team action=battle-start", log_path.read_text(encoding="utf-8"))
            self.assertTrue(any("state=team action=battle-start" in message for message in messages))
            self.assertRegex(messages[0], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} ")

    def test_log_file_error_is_reported_once_and_recovers(self):
        with TemporaryDirectory() as directory:
            blocked = Path(directory) / "blocked"
            blocked.write_text("not a directory", encoding="utf-8")
            messages = []
            clicks = []
            runtime = Runtime(
                lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
                clicks.append,
                log_path=blocked / "run.log",
                emit=messages.append,
            )
            runtime.capture()
            runtime.click((1, 2), "first")
            runtime.click((1, 2), "second")
            self.assertEqual([(1, 2), (1, 2)], clicks)
            self.assertEqual(1, sum("运行日志写入失败" in line for line in messages))
            blocked.unlink()
            runtime.log("third")
            self.assertTrue((blocked / "run.log").is_file())
            self.assertEqual(1, sum("运行日志写入恢复" in line for line in messages))

    def test_diagnostic_cache_rejection_is_not_reported_as_success(self):
        with TemporaryDirectory() as directory:
            messages = []
            runtime = Runtime(
                lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
                lambda _: None,
                diagnostic_dir=Path(directory),
                emit=messages.append,
            )
            screen = runtime.capture()
            with patch.dict("os.environ", {FAILURE_WINDOW_ENV: str(Path(directory) / "session.zip")}), \
                    patch.object(runtime.failure_history, "retain_image", return_value=False):
                path = runtime.save_diagnostic("test", screen)
            self.assertTrue(any("诊断证据未缓存" in line for line in messages))
            self.assertFalse(any("已缓存诊断证据" in line for line in messages))
            self.assertIsNone(runtime.failure_history.evidence_frame)
            self.assertFalse(path.exists())

    def test_rotates_logs_at_the_configured_size(self):
        with TemporaryDirectory() as directory:
            log_path = Path(directory) / "story.log"
            runtime = Runtime(
                lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
                lambda _: None,
                log_path=log_path,
                max_log_bytes=80,
                log_backups=2,
                emit=lambda _: None,
            )

            for index in range(12):
                runtime.log(f"message-{index}-" + "x" * 30)

            self.assertTrue(log_path.exists())
            self.assertTrue(Path(f"{log_path}.1").exists())
            self.assertLessEqual(len(list(Path(directory).glob("story.log*"))), 3)


if __name__ == "__main__":
    unittest.main()
