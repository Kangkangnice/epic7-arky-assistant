"""竞技场「点击已发出、读回执时截图超时」的收口回归。

## 现场

购买点击已经发出，随后 ``adb exec-out screencap`` 超时 ⇒ ``subprocess.TimeoutExpired``。

## 为什么不能原样冒上去

``TimeoutExpired`` 是 ``SubprocessError``，**不是** ``RuntimeError``：不进路线
``run()`` 的 ``except RuntimeError``，也不带任何「购买已提交」语义，于是一路冒到
``main.run_mode`` 的通用异常分支 ⇒ 回大厅。日志只剩一条通用异常，看不出钱已经花出去。

## 守什么

1. 购旗：点击发出后第一次取图超时 ⇒ 抛 ``PurchaseReceiptUnclear``，``__cause__``
   是可追溯的 ``TimeoutExpired``；不补点、不点取消；
2. 非购旗动作：同样的超时原样抛出，不套「回执未明」语义；
3. 对照组：弹窗关闭、目标页连续两帧稳定时照常 commit 前进。
"""

import subprocess
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from auto_game_unified.core import matcher
from auto_game_unified.core.runtime import PurchaseReceiptUnclear, Runtime
from auto_game_unified.games.epic7.arena import (
    Action,
    ArenaRunner,
    ArenaState,
    ArenaStateMachine,
    build_templates,
)


ROOT = Path(__file__).resolve().parents[1]
ARENA_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"
TEMPLATES = ROOT / "games" / "epic7" / "templates"

# 购买按钮在友情点报价弹窗上的落点 —— 探针实测 ``next_action`` 给的就是它。
PURCHASE_POINT = (1126, 831)


def canvas(path: Path) -> np.ndarray:
    """加载真实游戏原图。"""
    raw = cv2.imread(str(path), cv2.IMREAD_COLOR)
    assert raw is not None, f"读不到帧 {path}"
    rgb = cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)
    assert rgb.shape == (1080, 1920, 3), f"未知尺寸 {rgb.shape}"
    return rgb


class _Clock:
    """单调递增的假时钟：``sleep`` 被换掉之后真时钟几乎不动，超时判据要靠它推进。"""

    def __init__(self) -> None:
        self._t = 0.0

    def __call__(self) -> float:
        self._t += 0.05
        return self._t

    def advance(self, seconds: float) -> None:
        self._t += seconds


class _ReceiptTimeoutWindow:
    """假窗口：点击发出之后，**第一次**取图就抛截图超时。

    点击之前照常回放报价弹窗帧（识别要连续两帧稳定）；点击之后第一拍立刻超时 ——
    顺序就是：点击成功返回 → 读回执 → adb 超时。

    ⚠️ 这里**不抛** ``PurchaseReceiptUnclear``：那只能测「接收方」，
    覆盖不了「读帧边界没有把截图超时当回执未明」这个真原因。
    """

    _CMD = ["adb", "-s", "emulator-5554", "exec-out", "screencap", "-p"]
    TIMEOUT = 20.0

    def __init__(self, frame: np.ndarray) -> None:
        self._frame = frame
        self.clicks: list[tuple[int, int]] = []
        self.captures = 0
        self.timed_out = False

    def capture(self) -> np.ndarray:
        self.captures += 1
        if self.clicks:
            self.timed_out = True
            raise subprocess.TimeoutExpired(self._CMD, self.TIMEOUT)
        return self._frame

    def click(self, point: tuple[int, int]) -> None:
        self.clicks.append(point)


class PurchaseReceiptCaptureTimeoutTests(unittest.TestCase):
    """花资源的动作读回执超时 ⇒ 停下对账；其余动作 ⇒ 原样抛出。"""

    def setUp(self) -> None:
        self._backend = matcher.ACTIVE_BACKEND

    def tearDown(self) -> None:
        matcher.set_active_backend(self._backend)

    def _runner(self, window: _ReceiptTimeoutWindow, logs: list[str]):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        clock = _Clock()
        runtime = Runtime(
            window.capture,
            window.click,
            emit=logs.append,
            diagnostic_dir=Path(directory.name),
            monotonic=clock, raw_landscape_capture=True,
            landscape_input_is_content=True,
        )
        machine = ArenaStateMachine(
            build_templates(TEMPLATES), initial_state=ArenaState.BATTLE
        )
        runtime.capture()  # 真正的原图采集证明，随后才提交输入。
        return ArenaRunner(machine, runtime, sleep=clock.advance)

    def test_purchase_capture_timeout_stops_for_reconciliation(self):
        popup = canvas(ARENA_FIXTURES / "friendship_ticket_offer_live_20260826.png")
        window = _ReceiptTimeoutWindow(popup)
        logs: list[str] = []
        runner = self._runner(window, logs)
        action = Action(
            name="purchase-friendship-ticket",
            point=PURCHASE_POINT,
            source_state=ArenaState.BATTLE,
            target_states=(ArenaState.TEAM,), content_pixels=True,
        )

        with self.assertRaises(PurchaseReceiptUnclear) as caught:
            runner._execute_transition(action)

        self.assertIsInstance(caught.exception.__cause__, subprocess.TimeoutExpired)
        self.assertTrue(window.timed_out, "假窗口根本没超时 —— 用例没走到读回执那一步")
        self.assertEqual(
            [PURCHASE_POINT],
            window.clicks,
            f"这一下确实发出过，且没有补点/取消：{window.clicks}",
        )
        self.assertIn("停下对账", "\n".join(logs), logs)

    def test_other_action_capture_timeout_propagates_unchanged(self):
        popup = canvas(ARENA_FIXTURES / "friendship_ticket_offer_live_20260826.png")
        window = _ReceiptTimeoutWindow(popup)
        logs: list[str] = []
        runner = self._runner(window, logs)
        action = Action(
            name="switch-to-quick-battle",
            point=PURCHASE_POINT,
            source_state=ArenaState.BATTLE,
            target_states=(ArenaState.TEAM,), content_pixels=True,
        )

        with self.assertRaises(subprocess.TimeoutExpired) as caught:
            runner._execute_transition(action)

        self.assertNotIsInstance(caught.exception, PurchaseReceiptUnclear)
        self.assertTrue(window.timed_out, "假窗口根本没超时 —— 用例没走到读回执那一步")


class NormalReceiptStillProceedsTests(unittest.TestCase):
    """对照组：回执正常（弹窗消失 → 队伍页连续两帧）时，转场照旧 commit 前进。"""

    def setUp(self) -> None:
        self._backend = matcher.ACTIVE_BACKEND
        matcher.set_active_backend("emulator")

    def tearDown(self) -> None:
        matcher.set_active_backend(self._backend)

    def test_normal_receipt_commits_and_does_not_raise(self):
        popup = canvas(ARENA_FIXTURES / "friendship_ticket_offer_live_20260826.png")
        team = canvas(ARENA_FIXTURES / "normal_battle_ready_live_20260826.png")
        frames = [popup, popup, team, team]
        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        clock = _Clock()

        def capture() -> np.ndarray:
            return frames.pop(0) if len(frames) > 1 else frames[0]

        runtime = Runtime(
            capture,
            clicks.append,
            emit=logs.append,
            monotonic=clock, raw_landscape_capture=True,
            landscape_input_is_content=True,
        )
        machine = ArenaStateMachine(
            build_templates(TEMPLATES), initial_state=ArenaState.BATTLE
        )
        runtime.capture()
        runner = ArenaRunner(machine, runtime, sleep=clock.advance)

        action = Action(
            name="purchase-friendship-ticket",
            point=PURCHASE_POINT,
            source_state=ArenaState.BATTLE,
            target_states=(ArenaState.TEAM,), content_pixels=True,
        )

        runner._current_action = action
        runner._execute_transition(action)

        self.assertEqual(ArenaState.TEAM, machine.state, "目标页两帧稳定后必须 commit")
        self.assertEqual([PURCHASE_POINT], clicks, clicks)
        self.assertIn("转场确认", "\n".join(logs), logs)


if __name__ == "__main__":
    unittest.main()
