"""社区兑换事务的离线回归。

确认键仍有效时按公共预算补点；已进入处理或离开来源后禁止重发、返回或开新单。
提交前缺少可用确认键与提交后回执未明分别处理；后者超时保留对账现场。
使用真实 CommunityRunner 与 Runtime、替代窗口输入，验证实际点击/返回序列，
而非仅检查动作字段。
"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import cv2
import numpy as np

from auto_game_unified.core.portrait import OrientationError
from auto_game_unified.core.runtime import ManualStop, PortraitCapture, PortraitInput, PurchaseReceiptUnclear, Runtime
from auto_game_unified.games.epic7 import community as cm
from auto_game_unified.games.epic7.daily_tasks import run_daily_tasks
from auto_game_unified.main import RunResult, _make_stop_requested


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_community"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "community"

# 三张现成的真机帧：兑换中心（卡 1 还差一次）→ 商品详情 → 订单确认。
EXCHANGE = "exchange_after_redeem_live_20261006"
ITEM = "item_detail_live_20261006"
CONFIRM = "order_confirm_live_20261006"
SUCCESS = "redeem_success_live_20261006"
STRANGER = "stranger_account_page_live_20261018"


def fixture(name: str) -> np.ndarray:
    image = cv2.imread(str(FIXTURES / f"{name}.png"))
    if image is None:
        raise AssertionError(f"缺夹具 {name}")
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


class _SceneDone(RuntimeError):
    """假窗口把这批帧放完了 —— 用例用它给「只跑到这里」画一条终点线。"""


class _Clock:
    """假时钟：``sleep`` 被换掉之后真时钟几乎不动，等回执要靠它推进。"""

    def __init__(self) -> None:
        self._t = 0.0

    def __call__(self) -> float:
        self._t += 0.05
        return self._t

    def advance(self, seconds: float) -> None:
        self._t += seconds


class _Scene:
    """假窗口：喂哪一帧由 ``index`` 决定，收到输入后由子类决定推进到哪一帧。

    ⚠️ ``capture`` 恒定返回当前帧（不自动前进）：主循环要求同一页**连续两帧稳定**
    才会出手，一取图就翻页会让任何动作都发不出去。
    """

    def __init__(self, frames: list[np.ndarray], *, cap: int = 200) -> None:
        self.frames = frames
        self.index = 0
        self.cap = cap
        self.clicks: list[tuple[int, int]] = []
        self.backs = 0
        self.captures = 0
        self.timeout_after_click = False

    # ---- 假窗口接口 ----
    def capture(self) -> np.ndarray:
        self.captures += 1
        if self.timeout_after_click and self.clicks:
            raise subprocess.TimeoutExpired(["adb", "exec-out", "screencap", "-p"], 20.0)
        if self.captures > self.cap:
            raise _SceneDone(f"假窗口帧数用尽（{self.cap} 帧）")
        return self.frames[self.index]

    def click(self, point: tuple[int, int]) -> None:
        self.clicks.append(point)
        self.on_click(point)

    def back(self) -> None:
        self.backs += 1
        self.on_back()

    def stop_requested(self) -> bool:
        return False

    # ---- 由用例覆写的推进规则 ----
    def on_click(self, point: tuple[int, int]) -> None:
        raise NotImplementedError

    def on_back(self) -> None:
        raise NotImplementedError


class _OfflineCommunityRunner(cm.CommunityRunner):
    """只替代设备装配及通知栏准备，主循环全用真的。"""

    def _attach_channels(self) -> None:
        return

    def _collapse_status_bar(self) -> None:
        return


class _NoInputPortrait:
    """竖屏通道替身：只记账，不碰设备。

    ``is_portrait()`` 恒真 ⇒ 收尾那条链（``_leave_portrait_if_needed``）**会真的**
    去点 ⊗、按返回。于是「回执未明时一个字都不发」这条可以被断言看见，
    而不是靠「反正没接通道」蒙过去。
    """

    def __init__(self) -> None:
        self.clicks: list[tuple[int, int]] = []
        self.backs = 0

    def is_portrait(self) -> bool:
        return True

    def click(self, point: tuple[int, int]) -> None:
        self.clicks.append(point)

    def back(self) -> None:
        self.backs += 1

    def wait_for_landscape(self, timeout: float | None = None) -> None:
        raise OrientationError("假的：一直没转回横屏")

    def wait_for_portrait(self, timeout: float | None = None) -> None:
        return


class _RedeemCase(unittest.TestCase):
    """公共装配：模板、四个真实落点、真 Runtime + 假窗口。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.templates, cls.glyphs = cm.build_screen_reader(TEMPLATES)
        machine = cm.CommunityStateMachine(cls.templates, cls.glyphs)
        machine.progress.signed_in = True
        step = cm.plan_redeem(cm.read_exchange(fixture(EXCHANGE), cls.glyphs))
        assert step.kind == "open_card" and step.point is not None, step
        cls.open_point = step.point
        cls.order_point = cm.locate_bottom_green_button(fixture(ITEM))
        cls.confirm_point = cm.locate_green_button(fixture(CONFIRM))
        cls.ack_point = cm.REDEEM_CONFIRM

    def build(self, scene: _Scene, *, portrait: _NoInputPortrait | None = None):
        clock = _Clock()
        logs: list[str] = []
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.diagnostic_dir = Path(directory.name)
        def capture():
            pixels = scene.capture()
            return PortraitCapture(pixels) if cm.is_portrait_frame(pixels) else pixels

        runtime = Runtime(
            capture,
            scene.click,
            back=scene.back,
            emit=logs.append,
            diagnostic_dir=self.diagnostic_dir,
            # 用 lambda 现查属性：用例可以在跑起来之后再换掉「停止请求」的实现，
            # 直接传 ``scene.stop_requested`` 会把构造那一刻的绑定方法焊死。
            stop_requested=lambda: scene.stop_requested(),
            monotonic=clock,
        )
        runtime.bind_portrait_input(PortraitInput(
            lambda: cm.is_portrait_frame(scene.frames[scene.index]),
            scene.click,
            lambda *_: self.fail("兑换回放不应发送滑动"),
        ))
        machine = cm.CommunityStateMachine(
            self.templates, self.glyphs, state=cm.CommunityState.EXCHANGE,
            web_entry_template=cm.load_template(str(TEMPLATES.parent / "navigation/web_community.png")),
        )
        machine.progress.signed_in = True
        # 睡眠按 5 秒/帧推进假时钟：等回执 60 秒 ≈ 12 帧，用例才不会跑成分钟级。
        runner = _OfflineCommunityRunner(
            machine, runtime, sleep=lambda seconds: clock.advance(max(seconds, 5.0))
        )
        if portrait is not None:
            runner._switch = cm.ChannelSwitch(portrait)
            runner._switch.expect("portrait")
        self.logs = logs
        return runner, machine

    def shots(self) -> list[str]:
        return sorted(path.name for path in self.diagnostic_dir.glob("*.png"))


class FrozenConfirmPageTests(_RedeemCase):
    """原确认键持续有效时最多四次输入，之后等待回执。"""

    def test_a_frozen_confirm_page_retries_four_times_then_waits_for_reconciliation(self):
        class Frozen(_Scene):
            def on_click(self, point: tuple[int, int]) -> None:
                if point == case.open_point:
                    self.index = 1
                elif point == case.order_point:
                    self.index = 2
                elif point == case.confirm_point:
                    # 确认页**一直不动**：这是现场最贵的那一种画面
                    # （兑换结果还没弹出来，或者弹出来了但判据认不出）。
                    return
                else:  # pragma: no cover - 出现第三种点击就是行为变了
                    raise AssertionError(f"没预料到的点击 {point}")

            def on_back(self) -> None:
                raise AssertionError("回执未明时不许按返回")

        case = self
        portrait = _NoInputPortrait()
        scene = Frozen([fixture(EXCHANGE), fixture(ITEM), fixture(CONFIRM)], cap=120)
        runner, machine = self.build(scene, portrait=portrait)

        with self.assertRaises(PurchaseReceiptUnclear) as caught:
            runner.run(max_cycles=1)

        # 开单、进入确认页各一次；原确认键持续有效时最多四次。
        self.assertEqual(
            [self.open_point, self.order_point] + [self.confirm_point] * 4,
            scene.clicks,
        )
        self.assertEqual(0, scene.backs, "回执未明时按了返回键")
        # ② 退场链一个字都没发（竖屏通道替身全程可点，这是真的「没发」）。
        self.assertEqual([], portrait.clicks, "回执未明时仍去点了退出社区的 ⊗")
        self.assertEqual(0, portrait.backs, "回执未明时仍去按了返回键")
        # ③ 对账现场：商品名 + 最后页面 + 一张可用画面。
        message = str(caught.exception)
        self.assertIn("行动力*30", message, message)
        self.assertIn("人工对账", message, message)
        self.assertIn("订单确认", message, message)
        self.assertTrue(
            any("receipt_unclear" in name for name in self.shots()),
            f"超时对账必须留一张现场帧：{self.shots()}",
        )
        joined = "\n".join(self.logs)
        self.assertIn("兑换回执未明", joined, joined)

    def test_a_capture_timeout_after_submit_is_also_receipt_unclear(self):
        """截图超时不是「页面认不出」，更不是「兑换失败」——同样是未拿到回执。"""

        class TimesOut(_Scene):
            def on_click(self, point: tuple[int, int]) -> None:
                if point == case.open_point:
                    self.index = 1
                elif point == case.order_point:
                    self.index = 2
                elif point == case.confirm_point:
                    self.timeout_after_click = True
                else:  # pragma: no cover
                    raise AssertionError(f"没预料到的点击 {point}")

            def on_back(self) -> None:
                raise AssertionError("截图超时后不许按返回")

        case = self
        portrait = _NoInputPortrait()
        scene = TimesOut([fixture(EXCHANGE), fixture(ITEM), fixture(CONFIRM)])
        runner, _machine = self.build(scene, portrait=portrait)

        with self.assertRaises(PurchaseReceiptUnclear) as caught:
            runner.run(max_cycles=1)

        self.assertIsInstance(
            caught.exception.__cause__,
            subprocess.TimeoutExpired,
            "必须用异常链保留原始截图超时，否则事后看不出是取图挂了",
        )
        self.assertEqual(
            [self.open_point, self.order_point, self.confirm_point], scene.clicks
        )
        self.assertEqual(0, scene.backs)
        self.assertEqual([], portrait.clicks)
        self.assertEqual(0, portrait.backs)
        message = str(caught.exception)
        self.assertIn("截图超时", message, message)
        self.assertIn("对账", message, message)
        self.assertTrue(
            any("receipt_capture_timeout" in name for name in self.shots()),
            self.shots(),
        )


class StrangerAfterConfirmTests(_RedeemCase):
    """旧失败路径二：确认后落陌生页 ⇒ 旧代码按返回、重新开单、再确认一次。"""

    def test_a_stranger_page_after_submit_is_not_dismissed_nor_reordered(self):
        class StrangerAfterConfirm(_Scene):
            def on_click(self, point: tuple[int, int]) -> None:
                if point == case.open_point:
                    self.index = 1
                elif point == case.order_point:
                    self.index = 2
                elif point == case.confirm_point:
                    # 现场：兑换成功弹窗判据漂移 ⇒ 这一帧判页 unknown。
                    self.index = 3
                else:  # pragma: no cover
                    raise AssertionError(f"重新开单了：{point}")

            def on_back(self) -> None:
                # 旧代码：陌生页逃生按返回 ⇒ 回兑换中心 ⇒ 再开单。
                self.index = 0

        case = self
        portrait = _NoInputPortrait()
        scene = StrangerAfterConfirm(
            [fixture(EXCHANGE), fixture(ITEM), fixture(CONFIRM), fixture(STRANGER)],
            cap=120,
        )
        runner, machine = self.build(scene, portrait=portrait)

        with self.assertRaises(PurchaseReceiptUnclear) as caught:
            runner.run(max_cycles=1)

        self.assertEqual(
            [self.open_point, self.order_point, self.confirm_point],
            scene.clicks,
            f"确认之后又发过输入：{scene.clicks}",
        )
        self.assertEqual(0, scene.backs, "陌生页被当成逃生门按了返回")
        self.assertEqual(1, scene.clicks.count(self.confirm_point))
        self.assertNotIn(self.order_point, scene.clicks[2:], "重新开了单")
        self.assertEqual([], portrait.clicks)
        message = str(caught.exception)
        self.assertIn("行动力*30", message, message)
        self.assertIn("认不出", message, message)
        self.assertTrue(machine.redeem_pending, "对账停机时在途标记必须留着")


class TrustedReceiptTests(_RedeemCase):
    """对照组：可信回执到了才继续下一笔；每笔仍然只提交一次。"""

    def test_each_purchase_is_submitted_once_and_a_trusted_receipt_unlocks_the_next(self):
        class TwoPurchases(_Scene):
            def on_click(self, point: tuple[int, int]) -> None:
                if point == case.open_point:
                    self.index = 1
                elif point == case.order_point:
                    self.index = 2
                elif point == case.confirm_point:
                    self.index = 3
                elif point == case.ack_point:
                    if self.clicks.count(case.ack_point) == 1:
                        self.index = 1  # 有时收起回执会落在商品详情页。
                    else:
                        self.frames[0] = fixture("exchange_balance_950_live_20261115")
                        self.index = 0
                elif point == cm.EXCHANGE_CLOSE:
                    self.index = 4
                else:  # pragma: no cover
                    raise AssertionError(f"没预料到的点击 {point}")

            def on_back(self) -> None:
                case.assertEqual(1, self.clicks.count(case.ack_point))
                self.frames[0] = fixture(EXCHANGE)
                self.index = 0

        case = self
        scene = TwoPurchases(
            [fixture("exchange_before_redeem_live_20261007"), fixture(ITEM),
             fixture(CONFIRM), fixture(SUCCESS),
             cv2.cvtColor(cv2.imread(str(ROOT / "tests/fixtures/epic7_navigation/web_activity_list_live_20261006.png")), cv2.COLOR_BGR2RGB)]
        )
        runner, machine = self.build(scene)

        self.assertEqual(1, runner.run(max_cycles=1))

        self.assertEqual(
            [self.open_point, self.order_point, self.confirm_point, self.ack_point] * 2
            + [cm.EXCHANGE_CLOSE],
            scene.clicks,
            f"两笔兑换的输入序列不对：{scene.clicks}",
        )
        self.assertEqual(1, scene.backs)
        self.assertFalse(machine.redeem_pending, "回执到了必须清掉在途标记")
        joined = "\n".join(self.logs)
        # 两笔都走到了「回执 → 收起 → 回到兑换中心 → 再开单」这条正常链上。
        self.assertEqual(2, joined.count("发起点击 动作=confirm_redeem"), joined)
        self.assertEqual(2, joined.count("完成=confirm_redeem 目标页面=redeem_done"), joined)
        self.assertEqual(2, machine.progress.redeemed[1])

    def test_a_stale_count_after_success_does_not_unlock_another_purchase(self):
        case = self

        class StaleCount(_Scene):
            def on_click(self, point):
                self.index = {
                    case.open_point: 1, case.order_point: 2,
                    case.confirm_point: 3, case.ack_point: 0,
                }[point]

            def on_back(self):
                raise AssertionError("限购读数未更新时不应离开兑换中心")

        scene = StaleCount(
            [fixture(name) for name in (EXCHANGE, ITEM, CONFIRM, SUCCESS)], cap=80
        )
        portrait = _NoInputPortrait()
        runner, _ = self.build(scene, portrait=portrait)
        with self.assertRaises(PurchaseReceiptUnclear) as caught:
            runner.run(max_cycles=1)
        self.assertEqual(
            [self.open_point, self.order_point, self.confirm_point, self.ack_point],
            scene.clicks,
        )
        self.assertIn("限购", str(caught.exception))
        self.assertEqual([], portrait.clicks)


class ReceiptInputBoundaryTests(_RedeemCase):
    def test_an_order_without_a_planned_item_is_never_submitted(self):
        scene = _Scene([fixture(CONFIRM)])
        runner, _ = self.build(scene)
        with self.assertRaisesRegex(RuntimeError, "商品来源"):
            runner.run(max_cycles=1)
        self.assertEqual([], scene.clicks)

    def test_only_read_only_capture_is_used_after_submit(self):
        case = self

        class AwaitingReceipt(_Scene):
            def on_click(self, point):
                self.index = {
                    case.open_point: 1, case.order_point: 2, case.confirm_point: 2,
                }[point]

            def on_back(self):
                raise AssertionError("全局弹窗守卫不应在等待回执时发输入")

        scene = AwaitingReceipt([fixture(name) for name in (EXCHANGE, ITEM, CONFIRM)])
        runner, _ = self.build(scene)

        def guard(runtime, screen):
            if self.confirm_point in scene.clicks:
                runtime.back("global-popup-recovery")
            return screen, False

        runner.runtime.set_capture_guard(guard)
        with self.assertRaises(PurchaseReceiptUnclear):
            runner.run(max_cycles=1)
        self.assertEqual(0, scene.backs)

    def test_adb_failure_at_the_confirm_input_preserves_the_scene(self):
        case = self

        class AmbiguousClick(_Scene):
            def on_click(self, point):
                if point == case.confirm_point:
                    raise subprocess.TimeoutExpired(["adb", "shell", "input", "tap"], 20)
                self.index = {case.open_point: 1, case.order_point: 2}[point]

        portrait = _NoInputPortrait()
        scene = AmbiguousClick([fixture(name) for name in (EXCHANGE, ITEM, CONFIRM)])
        runner, _ = self.build(scene, portrait=portrait)
        with self.assertRaises(PurchaseReceiptUnclear) as caught:
            runner.run(max_cycles=1)
        self.assertIsInstance(caught.exception.__cause__, subprocess.TimeoutExpired)
        self.assertEqual([self.open_point, self.order_point, self.confirm_point], scene.clicks)
        self.assertEqual([], portrait.clicks)
        self.assertEqual(0, portrait.backs)


class BoundedRecoveryTests(_RedeemCase):
    """「打开商品 → 陌生页 → 返回 → 再打开」必须有上界。"""

    def test_the_open_item_stranger_loop_stops_within_the_attempt_limit(self):
        class OpenLoop(_Scene):
            def on_click(self, point: tuple[int, int]) -> None:
                if point == case.open_point:
                    self.index = 1
                else:  # pragma: no cover
                    raise AssertionError(f"循环里出现了开单以外的点击：{point}")

            def on_back(self) -> None:
                self.index = 0

        case = self
        scene = OpenLoop([fixture(EXCHANGE), fixture(STRANGER)], cap=200)
        runner, _machine = self.build(scene)

        # 与「陌生页阶梯用尽」同一条失败路径：结论经门槛采信后，主循环在
        # ``RECOVERING`` 超时时把它包成一句「页面无进展：<原因>」抛出来。
        with self.assertRaises(RuntimeError) as caught:
            runner.run(max_cycles=1)
        self.assertNotIsInstance(caught.exception, PurchaseReceiptUnclear)

        self.assertEqual(
            cm.REDEEM_OPEN_ATTEMPT_LIMIT,
            scene.clicks.count(self.open_point),
            f"循环没有被上界收住：{scene.clicks}",
        )
        self.assertNotIn(self.confirm_point, scene.clicks)
        self.assertIn(str(cm.REDEEM_OPEN_ATTEMPT_LIMIT), str(caught.exception))


class StopRequestTests(_RedeemCase):
    """正式停止入口：收到停止请求之后不再发任何输入。"""

    def test_a_stop_request_while_waiting_for_the_receipt_sends_nothing_more(self):
        class Frozen(_Scene):
            def on_click(self, point: tuple[int, int]) -> None:
                if point == case.open_point:
                    self.index = 1
                elif point == case.order_point:
                    self.index = 2
                elif point == case.confirm_point:
                    return
                else:  # pragma: no cover
                    raise AssertionError(f"没预料到的点击 {point}")

            def on_back(self) -> None:
                raise AssertionError("停止请求之后不许按返回")

        case = self
        portrait = _NoInputPortrait()
        scene = Frozen([fixture(EXCHANGE), fixture(ITEM), fixture(CONFIRM)])
        runner, _machine = self.build(scene, portrait=portrait)

        stop_file = self.diagnostic_dir / "stop.signal"
        clicks_at_stop = []
        with patch("auto_game_unified.main.WindowsPStopHotkey") as hotkey:
            hotkey.return_value.pressed.return_value = False
            check_stop_file = _make_stop_requested(False, stop_file)
            assert check_stop_file is not None

            def stop_requested() -> bool:
                if case.confirm_point in scene.clicks and scene.captures > 12 and not stop_file.exists():
                    clicks_at_stop.extend(scene.clicks)
                    stop_file.touch(exist_ok=True)
                return check_stop_file()

            scene.stop_requested = stop_requested  # type: ignore[method-assign]
            with self.assertRaises(ManualStop):
                runner.run(max_cycles=1)

        self.assertEqual(clicks_at_stop, scene.clicks)
        self.assertEqual([self.open_point, self.order_point], scene.clicks[:2])
        self.assertTrue(1 <= scene.clicks.count(self.confirm_point) <= 4)
        self.assertTrue(all(point == self.confirm_point for point in scene.clicks[2:]))
        self.assertEqual(0, scene.backs)
        self.assertEqual([], portrait.clicks, "停止之后仍去点了退出社区的 ⊗")
        self.assertEqual(0, portrait.backs, "停止之后仍按了返回键")
        self.assertTrue(stop_file.is_file())


class DailyBatchKeepsGoingTests(_RedeemCase):
    """每日编排：社区回执未明 ⇒ 只停这一条，下一条照常跑。"""

    def test_the_daily_batch_marks_community_pending_and_still_runs_the_next_route(self):
        class Frozen(_Scene):
            def on_click(self, point: tuple[int, int]) -> None:
                if point == case.open_point:
                    self.index = 1
                elif point == case.order_point:
                    self.index = 2
                elif point == case.confirm_point:
                    return
                else:  # pragma: no cover
                    raise AssertionError(f"没预料到的点击 {point}")

            def on_back(self) -> None:
                raise AssertionError("回执未明时不许按返回")

        case = self
        scene = Frozen([fixture(EXCHANGE), fixture(ITEM), fixture(CONFIRM)])
        runner, _machine = self.build(scene)
        started: list[str] = []
        inspected: list[bool] = []

        def run_mode(**kwargs: Any) -> object:
            started.append(kwargs["spec"].name)
            if kwargs["spec"].name == "community":
                return runner.run(max_cycles=1)
            return RunResult(completed_cycles=1)

        report = run_daily_tasks(
            selected=["community", "arena"],
            cycles_override={"community": 1},
            dry_run=False,
            run_mode=run_mode,
            inspect=lambda: inspected.append(True),
        )

        self.assertEqual(["community", "arena"], started, f"少跑或多跑了一条：{started}")
        self.assertEqual(
            ["community", "arena"],
            [outcome.mode for outcome in report.outcomes],
        )
        outcome = report.outcomes[0]
        self.assertEqual("awaiting_confirmation", outcome.status)
        self.assertIn("PurchaseReceiptUnclear", outcome.detail, outcome.detail)
        self.assertIn("对账", outcome.detail, outcome.detail)
        self.assertIsNone(report.aborted_reason)
        self.assertEqual([True], inspected, "其余任务跑完后照常收尾巡检")
        self.assertEqual(
            [self.open_point, self.order_point] + [self.confirm_point] * 4, scene.clicks
        )


class PendingDecisionTests(unittest.TestCase):
    """状态机层：在途期间任何一页都只返回 None，只有回执页能收场。

    ⚠️ 这一组不跑主循环，跑得快，守的是**规矩本身**：以后有人往
    ``next_action`` 里加处理函数、或者把闸门挪到各处理函数里去，它会立刻红。
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls.templates, cls.glyphs = cm.build_screen_reader(TEMPLATES)

    def machine(self) -> cm.CommunityStateMachine:
        machine = cm.CommunityStateMachine(
            self.templates, self.glyphs, state=cm.CommunityState.ORDER_CONFIRM
        )
        machine.progress.signed_in = True
        machine.redeem_pending = True
        machine.redeem_pending_card = 1
        return machine

    def test_candidate_confirmation_does_not_register_a_pending_input(self):
        machine = self.machine()
        machine.redeem_pending = False
        machine.redeem_pending_card = None
        machine.redeem_card = 1
        machine.progress.redeemed[1] = 1
        for _ in range(2):
            action = machine.next_action(fixture(CONFIRM))
            self.assertIsNotNone(action)
            assert action is not None
            self.assertEqual("confirm_redeem", action.name)
            self.assertFalse(machine.redeem_pending)
            self.assertIsNone(machine.redeem_pending_card)
            self.assertFalse(machine._confirm_clicked)
            self.assertEqual(1, machine.progress.redeemed[1])

    def test_disabled_confirmation_latches_processing(self):
        machine = self.machine()
        machine.redeem_card = 1
        machine.progress.redeemed[1] = 1
        action = machine.next_action(fixture(CONFIRM))
        self.assertIsNotNone(action)
        disabled = fixture(CONFIRM).copy()
        x, y, width, height = cm.GREEN_BUTTON_BAND
        disabled[y:y + height, x:x + width] = 0
        self.assertIsNone(machine.next_action(disabled))
        self.assertTrue(machine._redeem_processing)
        self.assertIsNone(machine.next_action(fixture(CONFIRM)))

    def test_no_page_produces_an_input_while_a_receipt_is_pending(self):
        for name in (
            "order_confirm_live_20261006",
            "item_detail_live_20261006",
            "exchange_after_redeem_live_20261006",
            "feed_list_live_20261006",
            "stranger_account_page_live_20261018",
            "network_error_live_20261006",
            "share_sheet_live_20261006",
        ):
            with self.subTest(frame=name):
                machine = self.machine()
                action = machine.next_action(fixture(name))
                self.assertIsNone(action, f"「{name}」这一页在回执未明时出了手")
                self.assertIn("只等这一笔的回执", machine.last_reason)

    def test_only_the_receipt_page_closes_the_transaction(self):
        machine = self.machine()
        action = machine.next_action(fixture(SUCCESS))
        self.assertIsNotNone(action)
        self.assertEqual("ack_redeem_done", action.name)
        self.assertFalse(machine.redeem_pending, "回执到了必须清掉在途标记")
        self.assertIsNone(machine.redeem_pending_card)

    def test_the_pending_flag_survives_a_preview_round_trip(self):
        """``preview`` 会快照/还原：在途标记与循环账都必须活得下来。"""
        machine = self.machine()
        machine.redeem_open_attempts = 2
        machine.preview(fixture(CONFIRM))
        self.assertTrue(machine.redeem_pending)
        self.assertEqual(1, machine.redeem_pending_card)
        self.assertEqual(2, machine.redeem_open_attempts)


if __name__ == "__main__":
    unittest.main()
