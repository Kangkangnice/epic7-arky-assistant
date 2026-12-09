"""异常收尾日志的原始异常字段。

回归目标：异常已经把游戏带回大厅时，运行日志仍要能按首个故障归类。
普通收尾失败保留首个异常；人工停止必须传播并保留原始故障。
"""

import unittest
from unittest.mock import Mock

from auto_game_unified import main as main_module
from auto_game_unified.core.safety_reporting import RecoveryStopped


class _LogCollector:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def log(self, line: str) -> None:
        self.lines.append(str(line))

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


class FailureRecoveryLogTests(unittest.TestCase):
    def test_success_branch_records_the_original_exception(self):
        runtime = _LogCollector()
        cause = RuntimeError("首个故障：列表锚点丢失")

        main_module._try_return_home_after_failure(
            Mock(), runtime, mode="arena", cause=cause
        )

        self.assertIn("异常收尾=已回到首页", runtime.text)
        self.assertIn("原异常类型=RuntimeError", runtime.text)
        self.assertIn("原异常摘要=首个故障：列表锚点丢失", runtime.text)

    def test_home_failure_branch_records_both_the_home_error_and_the_cause(self):
        runtime = _LogCollector()
        home_return = Mock(side_effect=OSError("回首页超时"))
        cause = RuntimeError("首个故障：结算锚点认不出")

        main_module._try_return_home_after_failure(
            home_return, runtime, mode="arena", cause=cause
        )

        self.assertIn("回首页失败", runtime.text)
        self.assertIn("原因=OSError: 回首页超时", runtime.text)
        self.assertIn("原异常类型=RuntimeError", runtime.text)
        self.assertIn("原异常摘要=首个故障：结算锚点认不出", runtime.text)

    def test_manual_stop_branch_records_the_original_exception(self):
        runtime = _LogCollector()
        cause = RuntimeError("首个故障：周奖励红点未消失")

        stop = main_module.ManualStop()
        with self.assertRaises(RecoveryStopped) as caught:
            main_module._try_return_home_after_failure(
                Mock(side_effect=stop),
                runtime,
                mode="arena",
                cause=cause,
            )
        self.assertIs(cause, caught.exception.__cause__)
        self.assertIs(cause, caught.exception.original)
        self.assertIsInstance(caught.exception, main_module.ManualStop)

        self.assertIn("回首页被手动停止", runtime.text)
        self.assertIn("原异常类型=RuntimeError", runtime.text)
        self.assertIn("原异常摘要=首个故障：周奖励红点未消失", runtime.text)

    def test_missing_cause_keeps_the_legacy_log(self):
        runtime = _LogCollector()

        main_module._try_return_home_after_failure(Mock(), runtime, mode="arena")

        self.assertIn("异常收尾=已回到首页", runtime.text)
        self.assertNotIn("原异常类型=", runtime.text)

    def test_multiline_cause_is_recorded_as_one_summary_line(self):
        runtime = _LogCollector()
        cause = RuntimeError("第一行\n第二行")

        main_module._try_return_home_after_failure(
            Mock(), runtime, mode="arena", cause=cause
        )

        self.assertIn("原异常摘要=第一行 第二行", runtime.text)
        self.assertEqual(1, len(runtime.lines))


if __name__ == "__main__":
    unittest.main()
