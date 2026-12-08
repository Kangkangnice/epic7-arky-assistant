"""社区状态机及实际输入分派的离线回归。

覆盖页到动作、兑换决策、动态定位、任务对账、签到颜色及转屏等待。
发送层验证实际滑动/点击通道，而非仅断言动作字段。
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional
import unittest
import unittest.mock

import cv2
import numpy as np

from auto_game_unified.core.portrait import OrientationError
from auto_game_unified.core.runtime import ManualStop, Runtime
from auto_game_unified.games.epic7 import community as cm
from auto_game_unified.games.epic7 import community_pages as cp


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_community"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "community"


def fixture(name: str) -> np.ndarray:
    image = cv2.imread(str(FIXTURES / f"{name}.png"))
    if image is None:
        raise AssertionError(f"缺夹具 {name}")
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def scrolled_feed(frame: np.ndarray, shift: int, header: int = 420) -> np.ndarray:
    """生成正文整体上移而顶栏不动的信息流夹具，用于验证滑动账本。
    原帧正文带一致；shift=200/480时仍识别feed_home为1.0000，
    未点赞候选仍为空，正文带位移至少192px。底部保持原样以保留页面锚点。
    """
    moved = frame.copy()
    moved[header:-shift] = frame[header + shift :]
    return moved


class CommunityRedeemPlanTests(unittest.TestCase):
    """兑换清单的决策 —— 这块是真机数据最全、最该先钉死的。"""

    @classmethod
    def setUpClass(cls):
        cls.templates, cls.glyphs = cm.build_screen_reader(TEMPLATES)

    def test_reads_the_real_exchange_page(self):
        readout = cm.read_exchange(fixture("exchange_after_redeem_live_20261006"), self.glyphs)
        self.assertEqual(readout.limits[1], (1, 2))
        self.assertEqual(readout.limits[2], (1, 1))
        self.assertEqual(readout.limits[3], (0, 1))
        self.assertEqual(readout.limits[4], (1, 1))

    def test_picks_the_card_that_is_still_short_of_its_daily_limit(self):
        """兑换后那一帧：两件强化石已满，**行动力还差一次** ⇒ 必须挑卡 1。"""
        readout = cm.read_exchange(fixture("exchange_after_redeem_live_20261006"), self.glyphs)
        step = cm.plan_redeem(readout)
        self.assertEqual(step.kind, "open_card")
        self.assertEqual(step.card, 1)
        self.assertEqual(step.point, cm.CARD_POINTS[1])

    def test_stops_when_the_plan_is_full(self):
        full = cm.ExchangeReadout(
            limits={1: (2, 2), 2: (1, 1), 3: (0, 1), 4: (1, 1)},
        )
        self.assertEqual(cm.plan_redeem(full).kind, "done")

    def test_refuses_to_decide_when_a_limit_is_unreadable(self):
        """限购读不出来 ⇒ 报 blocked。**不许默认成 0**（会重复兑换）。"""
        blind = cm.ExchangeReadout(
            limits={1: None, 2: (1, 1), 3: (0, 1), 4: (1, 1)},
        )
        step = cm.plan_redeem(blind)
        self.assertEqual(step.kind, "blocked")
        self.assertEqual(step.card, 1)

    def test_empty_shelf_asks_for_a_retry(self):
        self.assertEqual(cm.plan_redeem(None).kind, "retry_empty")

    def test_flags_a_plan_that_disagrees_with_the_game(self):
        """游戏限购比清单目标还小 ⇒ 两边对不上，必须报出来而不是硬点。"""
        mismatch = cm.ExchangeReadout(
            limits={1: (1, 1), 2: (1, 1), 3: (0, 1), 4: (1, 1)},
        )
        step = cm.plan_redeem(mismatch)
        self.assertEqual(step.kind, "blocked")
        self.assertIn("对不上", step.reason)

    def test_plan_targets_are_daily_limits_not_one_each(self):
        """清单的目标是**每日限购上限**：行动力要 2 次。这是用户纠正过的口径。"""
        by_card = {target.card: target for target in cm.REDEMPTION_PLAN}
        self.assertEqual(by_card[1].daily_limit, 2)
        self.assertEqual(by_card[2].daily_limit, 1)
        self.assertEqual(by_card[4].daily_limit, 1)
        # 金币卡刻意不在清单里
        self.assertNotIn(3, by_card)


class GreenButtonLocatorTests(unittest.TestCase):
    """底部绿按钮**必须每帧现量** —— 它在两个页面上差 49px。"""

    def test_finds_the_button_on_item_detail(self):
        point = cm.locate_green_button(fixture("item_detail_live_20261006"))
        self.assertIsNotNone(point)
        self.assertAlmostEqual(point[0], 520, delta=8)
        self.assertAlmostEqual(point[1], 1795, delta=8)

    def test_finds_the_button_on_order_confirm_at_a_different_height(self):
        """订单确认页上按钮**重排**过 —— 沿用商品详情页的位置就会点空。

        实测两页差 49px（1795 vs 1746），这正是「量到 1795、点下去落空、白等 40 秒」
        那个坑的根因。
        """
        point = cm.locate_green_button(fixture("order_confirm_live_20261006"))
        self.assertIsNotNone(point)
        self.assertAlmostEqual(point[0], 520, delta=8)
        self.assertAlmostEqual(point[1], 1746, delta=8)
        self.assertNotAlmostEqual(point[1], 1795, delta=20)

    def test_finds_nothing_once_the_button_is_disabled(self):
        """点过之后按钮变禁用暗绿 ⇒ 找不到。这是**特性**：不许再点第二次。"""
        self.assertIsNone(cm.locate_green_button(fixture("redeem_success_live_20261006")))


class CommunityStateMachineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.templates, cls.glyphs = cm.build_screen_reader(TEMPLATES)

    def machine(self, **kwargs) -> cm.CommunityStateMachine:
        return cm.CommunityStateMachine(self.templates, self.glyphs, **kwargs)

    # ---- 入口（横屏） ----

    def test_enters_the_community_from_the_landscape_page(self):
        """入口那一下发生在**横屏**链路上，不能因为「不是竖屏」就不动。"""
        landscape = np.zeros((1132, 1982, 3), np.uint8)
        action = self.machine().next_action(landscape)
        self.assertIsNotNone(action)
        self.assertEqual(action.name, "enter_community")
        self.assertEqual(action.point, cm.WEB_COMMUNITY_ENTRY)

    def test_waits_on_an_unexpected_landscape_frame_after_entry(self):
        """已经进过社区之后再来一帧横屏（转屏途中）⇒ 等，不点。"""
        landscape = np.zeros((1132, 1982, 3), np.uint8)
        machine = self.machine(state=cm.CommunityState.FEED)
        self.assertIsNone(machine.next_action(landscape))

    def test_live_shifted_feed_enters_the_signin_branch_from_the_real_entry(self):
        """横屏入口回放到偏移首页夹具，确认首页后直接签到，不发陌生页返回。"""
        machine = self.machine()
        landscape = np.zeros((1132, 1982, 3), np.uint8)
        entry = machine.next_action(landscape)
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.name, "enter_community")
        self.assertEqual(entry.point, cm.WEB_COMMUNITY_ENTRY)
        self.assertEqual(machine.state, cm.CommunityState.ENTERING)

        frame = fixture("feed_home_shifted_live_20261126")
        page = machine.observe(frame)
        self.assertEqual(page.name, "feed_home", page.describe())
        self.assertGreater(page.confidence, 0.99)
        hit = [item for item in page.observations if item.name == "feed_home"]
        self.assertEqual(len(hit), 1)
        self.assertEqual(hit[0].region, (126, 1740, 65, 100))

        action = machine.next_action(frame)
        self.assertIsNotNone(action, "首页已确认后必须进入签到分支，不许原地等")
        assert action is not None
        self.assertNotIn(action.name, cm.STRANGER_ACTIONS, "现场帧被误当陌生页")
        self.assertEqual(action.name, "tap_signin")
        self.assertEqual(action.point, cm.FEED_SIGNIN_CLICK)
        self.assertEqual(action.source_page, "feed_home")
        self.assertEqual(machine.state, cm.CommunityState.FEED)
        self.assertTrue(machine.signin_clicked)

    def test_live_shifted_feed_does_not_escape_when_already_in_feed_state(self):
        """同一现场帧若落在 ``FEED`` 态：也必须是签到动作，不能按返回退出社区。

        日志里的失败发生在 ``FEED`` 态（页面先被认出过、随后两像素漂移变成 unknown），
        上一条从 ``WEB_ENTRY`` 走通证明入口链路，这条单独钉住失败那一帧的状态前提。
        """
        machine = self.machine(state=cm.CommunityState.FEED)
        frame = fixture("feed_home_shifted_live_20261126")
        page = machine.observe(frame)
        self.assertEqual(page.name, "feed_home", page.describe())

        action = machine.next_action(frame)
        self.assertIsNotNone(action)
        assert action is not None
        self.assertNotIn(action.name, cm.STRANGER_ACTIONS)
        self.assertEqual(action.name, "tap_signin")
        self.assertEqual(machine.state, cm.CommunityState.FEED)
        self.assertEqual(machine._stranger_attempts, 0, "陌生页逃生账本被误启动")

    def test_live_shifted_post_detail_continues_the_task_instead_of_escaping(self):
        """帖子详情分享箭头偏移(1,2)像素的夹具，浏览与分享均按脚本推进。"""
        frame = fixture("post_detail_shifted_live_20261126")
        for task, expected in (("browse", "task_browse_2"), ("share", "task_share_2")):
            with self.subTest(task=task):
                machine = self.machine(state=cm.CommunityState.FEED)
                machine.active_task = task
                machine.task_step = 1
                page = machine.observe(frame)
                self.assertEqual(page.name, "post_detail", page.describe())

                action = machine.next_action(frame)
                self.assertIsNotNone(action, "帖子详情已确认后必须继续任务脚本")
                assert action is not None
                self.assertNotIn(action.name, cm.STRANGER_ACTIONS)
                self.assertEqual(action.name, expected)
                self.assertEqual(machine.state, cm.CommunityState.POST_DETAIL)

    def test_shifted_redeem_receipt_is_acknowledged_and_never_reconfirmed(self):
        """兑换回执漂移时只收弹窗，绝不把已发生的兑换再提交一次。

        实跑里回执只拿到 0.6156 ⇒ 被判 unknown ⇒ 按返回当成没发生 ⇒ 又点了一次
        「确认兑换」。这里用等价的 2px 位移场景钉住：连续几帧都只给 ``ack_redeem_done``，
        不回退到 ``order_confirm``、不产生 ``confirm_redeem``。
        """
        frame = np.roll(fixture("redeem_success_live_20261006"), shift=(2, 1), axis=(0, 1))
        machine = self.machine(state=cm.CommunityState.EXCHANGE)
        machine.progress.signed_in = True
        page = machine.observe(frame)
        self.assertEqual(page.name, "redeem_done", page.describe())

        for index in range(5):
            with self.subTest(frame=index):
                action = machine.next_action(frame)
                self.assertIsNotNone(action)
                assert action is not None
                self.assertEqual(action.name, "ack_redeem_done")
                self.assertNotEqual(action.name, "confirm_redeem")
                self.assertNotIn(action.name, cm.STRANGER_ACTIONS)
                self.assertEqual(machine.state, cm.CommunityState.REDEEM_DONE)

    # ---- 兑换流程 ----

    def test_opens_the_card_that_still_has_room(self):
        machine = self.machine(state=cm.CommunityState.EXCHANGE)
        machine.progress.signed_in = True  # 签到已有结论：正常路过兑换中心
        action = machine.next_action(fixture("exchange_after_redeem_live_20261006"))
        self.assertEqual(action.name, "open_item")
        self.assertEqual(action.point, cm.CARD_POINTS[1])
        self.assertEqual(action.source_page, "exchange_center")
        self.assertEqual(action.target_pages, ("item_detail",))

    def test_leaves_the_empty_shelf_instead_of_poking_at_it(self):
        machine = self.machine(state=cm.CommunityState.EXCHANGE)
        action = machine.next_action(fixture("exchange_center_live_20261006"))
        self.assertEqual(action.name, "leave_empty_exchange")
        self.assertEqual(action.point, cm.EXCHANGE_BACK)
        # H5 历史返回可落任务页，不能只接受信息流。
        self.assertEqual(tuple(action.target_pages), ("tasks_page", "feed_home"))

    def test_item_detail_clicks_the_button_it_just_located(self):
        machine = self.machine(state=cm.CommunityState.EXCHANGE)
        action = machine.next_action(fixture("item_detail_live_20261006"))
        self.assertEqual(action.name, "open_order_confirm")
        self.assertAlmostEqual(action.point[1], 1795, delta=8)

    def test_order_confirm_clicks_the_button_at_the_current_height(self):
        machine = self.machine(state=cm.CommunityState.ITEM_DETAIL)
        action = machine.next_action(fixture("order_confirm_live_20261006"))
        self.assertEqual(action.name, "confirm_redeem")
        self.assertAlmostEqual(action.point[1], 1746, delta=8)
        self.assertEqual(action.target_pages, ("redeem_done", "item_detail"))

    def test_success_dialog_is_acknowledged(self):
        machine = self.machine(state=cm.CommunityState.ORDER_CONFIRM)
        action = machine.next_action(fixture("redeem_success_live_20261006"))
        self.assertEqual(action.name, "ack_redeem_done")
        self.assertEqual(action.point, cm.REDEEM_CONFIRM)

    def test_a_redeem_that_cannot_confirm_is_a_business_stop(self):
        """提交前确认键不可用时走资源类退场，不提前置CLOSING。
        完整逐页退出与横屏终点由 test_redeem_failure_retreats_page_by_page_then_exits 验证。
        """
        machine = self.machine(state=cm.CommunityState.ORDER_CONFIRM)
        frame = fixture("order_confirm_live_20261006").copy()
        x, y, width, height = cm.GREEN_BUTTON_BAND
        frame[y : y + height, x : x + width] = 0  # 绿按钮抹掉 = 一进来就是灰的

        action = machine.next_action(frame)
        self.assertEqual(action.name, "back_from_redeem_failed")
        self.assertTrue(action.press_back, "退这一步走系统返回，不猜坐标")
        self.assertTrue(machine.redeem_failed)
        self.assertIn("灰", machine.stop_reason)
        # 退场这一下必须有出口标志，否则被强制契约拦在发出之前
        self.assertEqual(action.target_pages, ("item_detail",))
        # 仍需逐页退出，不能提前进入只等横屏的CLOSING。
        self.assertNotEqual(machine.state, cm.CommunityState.CLOSING)

        # ② 退场中途（还在竖屏、尚未关社区）收到横屏帧：不出手也不抛结论，
        #    等把退场链走完、真的关掉社区才收工（见下一条端到端用例）。
        landscape = np.zeros((1132, 1982, 3), np.uint8)
        self.assertIsNone(machine.next_action(landscape))
        self.assertEqual(cm.RedeemBudgetExhausted.stop_label, "积分不足")

    def test_redeem_failure_retreats_page_by_page_then_exits(self):
        """资源类退场逐页验证来源和出口；实际横屏后才报告结束。"""
        machine = self.machine(state=cm.CommunityState.ORDER_CONFIRM)
        machine.progress.signed_in = True  # 签到已有结论：正常路过兑换中心
        order_frame = fixture("order_confirm_live_20261006").copy()
        x, y, width, height = cm.GREEN_BUTTON_BAND
        order_frame[y : y + height, x : x + width] = 0  # 一进来按钮就是灰的

        # 真正过一遍发送层的准入关（社区开着 _REQUIRE_TRANSITION_CONTRACT）。
        # ⚠️ 上一个版本就是只验动作名、没验这个 ⇒ 两个退场动作缺出口标志
        # 却一路绿到生产，发出前被拦下（测试守住了 A、生产走的是 B）。
        runner = cm.CommunityRunner.__new__(cm.CommunityRunner)

        # ① 订单确认 → 商品详情
        first = machine.next_action(order_frame)
        self.assertEqual(first.name, "back_from_redeem_failed")
        self.assertEqual(first.target_pages, ("item_detail",))
        self.assertEqual(machine.state, cm.CommunityState.ORDER_CONFIRM)
        runner._require_transition_contract(first)

        # ② 商品详情 → 兑换中心
        second = machine.next_action(fixture("item_detail_live_20261006"))
        self.assertEqual(second.name, "back_from_item_failed")
        self.assertEqual(second.target_pages, ("exchange_center", "exchange_empty"))
        self.assertNotEqual(machine.state, cm.CommunityState.CLOSING)
        runner._require_transition_contract(second)

        # ③ 兑换中心 → 点✕关社区（这一步才置 CLOSING，且带目标横屏）
        third = machine.next_action(fixture("exchange_after_redeem_live_20261006"))
        self.assertEqual(third.name, "leave_exchange")
        self.assertEqual(third.target_pages, ("web_activity_list",))
        self.assertEqual(machine.state, cm.CommunityState.CLOSING)
        runner._require_transition_contract(third)

        # ④ 横屏那一帧才抛「积分不足」
        landscape = np.zeros((1132, 1982, 3), np.uint8)
        with self.assertRaises(cm.RedeemBudgetExhausted):
            machine.next_action(landscape)

    def test_the_finished_exchange_closes_the_community_in_one_click(self):
        """兑换完成后点独立关闭控件，直接回横屏网页活动列表。
        标定3秒内回1920×1080；网络异常页关闭后4秒内转横屏。
        关闭坐标独立断言，不从被测常量反推。
        """
        machine = self.machine(state=cm.CommunityState.EXCHANGE)
        machine.progress.signed_in = True  # 签到已有结论：正常路过兑换中心
        # 三条任务的结论是前面几页读出来的；这里只关心**兑换之后**的收尾，
        # 所以直接摆好事实（``_finishing()`` 要它才肯收工）。
        machine.progress.tasks = {"browse": "done", "like": "done", "share": "done"}
        full = cm.ExchangeReadout(
            limits={1: (2, 2), 2: (1, 1), 3: (0, 1), 4: (1, 1)},
        )
        with unittest.mock.patch.object(cm, "read_exchange", return_value=full):
            leaving = machine.next_action(fixture("exchange_after_redeem_live_20261006"))
        self.assertEqual(leaving.name, "leave_exchange")
        self.assertEqual(
            leaving.point,
            (989, 123),
            "退出社区点的是兑换中心右上角的 ✕，不是左上角 <（历史返回）",
        )
        self.assertEqual(
            tuple(leaving.target_pages),
            ("web_activity_list",),
            "这颗 ✕ 关的是整个社区 -> 落点是横屏的网页活动列表",
        )
        self.assertIs(
            machine.state,
            cm.CommunityState.CLOSING,
            "必须与 close_community 同形走 CLOSING：否则横屏帧会被当成「等待画面转过去」，"
            "干等到状态超时（19:58 实跑就是这么卡满 150 秒的）",
        )
        # 横屏那一帧才收工（点完立刻收工会让人还在竖屏时取图）。
        landscape = np.zeros((1132, 1982, 3), np.uint8)
        self.assertIsNone(machine.next_action(landscape))
        self.assertIs(machine.state, cm.CommunityState.DONE)
        self.assertEqual(machine.completed_cycles, 1)

    def test_the_tasks_page_back_arrow_lands_on_the_exchange_center(self):
        """任务页使用右上关闭控件(940,127)，不依赖H5历史返回；标定8秒内转横屏。"""
        machine = self.machine(state=cm.CommunityState.TASKS)
        machine.progress.tasks = {"browse": "done", "like": "done", "share": "done"}
        machine.progress.redeemed = {1: 2, 2: 1, 4: 1}
        back = machine.next_action(fixture("tasks_all_done_live_20261006"))
        self.assertEqual(back.name, "leave_tasks")
        self.assertEqual(back.point, (940, 127), "「我的任务」右上角的 ✕")
        self.assertNotEqual(back.point, cm.TASKS_BACK, "不许退回 H5 历史上一页")
        self.assertEqual(tuple(back.target_pages), ("web_activity_list",))
        self.assertEqual(machine.state, cm.CommunityState.CLOSING)

    def test_points_running_out_does_not_bounce_back_to_the_exchange(self):
        """直接设置已有停止原因，确认任务页不再进入兑换中心。"""
        machine = self.machine(state=cm.CommunityState.TASKS)
        machine.stop_reason = "余额 5 不够换「行动力*30」（要 20 积分）"
        machine.progress.tasks = {"browse": "done", "like": "done", "share": "done"}
        back = machine.next_action(fixture("tasks_all_done_live_20261006"))
        self.assertEqual(
            back.name,
            "leave_tasks",
            "积分够不够已经拍过板了，却还往兑换中心跑 —— 那是死循环",
        )
        self.assertEqual(back.point, (940, 127))

    # ---- 任务枢纽 ----

    def test_tasks_all_done_goes_to_the_exchange(self):
        machine = self.machine(state=cm.CommunityState.FEED)
        action = machine.next_action(fixture("tasks_all_done_live_20261006"))
        self.assertEqual(action.name, "goto_exchange")
        self.assertEqual(action.point, cm.TASKS_GOTO_EXCHANGE)
        self.assertTrue(machine.progress.tasks_all_done())

    def test_pending_task_starts_the_right_row(self):
        """三条任务的脚本齐了 ⇒ 点**那一行**的「去完成」，并把脚本从头排上。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        action = machine.next_action(fixture("tasks_one_browse_done_live_20261006"))
        self.assertEqual(action.name, "start_task")
        self.assertEqual(action.point, (cm.TASKS_BUTTON_X, cm.TASK_BUTTON_Y["browse"]))
        self.assertEqual(machine.active_task, "browse")
        self.assertEqual(machine.task_step, 0)

    def _walk_this_round(self, machine: cm.CommunityStateMachine) -> list[str]:
        """把 ``machine`` 上正在跑的那条任务的**一整轮**推完，返回每一步的动作名。

        每一帧喂哪一页，直接问脚本自己（``step.page``）—— 这正是脚本存在的意义；
        测试再抄一份「第几步该在哪页」就会和脚本一起漂。
        """
        frames = {
            "feed_home": fixture("feed_before_signin_live_20261007"),
            "post_detail": fixture("post_detail_live_20261006"),
        }
        names: list[str] = []
        for step in cm.TASK_SCRIPT[machine.active_task]:
            action = machine.next_action(frames[step.page])
            self.assertIsNotNone(action, f"脚本要求停在 {step.page}，状态机却没出手")
            names.append(action.name)
        return names

    def test_the_browse_round_walks_three_posts_before_reconciling(self):
        """连续浏览三篇后才返回任务页对账；重新进入信息流会回顶部。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        self.assertEqual(
            machine.next_action(fixture("tasks_one_browse_done_live_20261006")).name,
            "start_task",
        )
        self.assertEqual(
            len(cm.TASK_SCRIPT["browse"]), 11, "一轮浏览 = 3 篇 × 3 步 + 2 次换帖"
        )
        names = self._walk_this_round(machine)
        self.assertEqual(names, [f"task_browse_{index}" for index in range(1, 12)])
        # 一轮做完但**还没对账** ⇒ active_task 必须还在，否则对账就认不出是哪一条
        self.assertEqual(machine.active_task, "browse")
        home = machine.next_action(fixture("feed_before_signin_live_20261007"))
        self.assertEqual(home.name, "back_to_tasks_via_exchange")
        self.assertTrue(machine.via_exchange)
        detour = machine.next_action(fixture("exchange_before_redeem_live_20261007"))
        self.assertEqual(detour.name, "goto_tasks_card")
        self.assertEqual(detour.point, cm.EXCHANGE_GAIN_POINTS_CARD)
        machine.next_action(fixture("tasks_one_browse_done_live_20261006"))
        self.assertEqual(machine.active_task, "browse")

    def test_the_browse_round_swipes_between_posts_and_dwells_inside_the_post(self):
        """验证帖内下滑及5~10秒停留、篇间换帖滑动、动态正文落点。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        machine.next_action(fixture("tasks_one_browse_done_live_20261006"))
        feed = fixture("feed_before_signin_live_20261007")
        post = fixture("post_detail_live_20261006")
        opened = machine.next_action(feed)
        expected = cp.locate_feed_post_tap(feed, cm.FEED_FIRST_POST)
        self.assertIsNotNone(expected, "这一帧上找得到正文带，动作才该发出来")
        self.assertEqual(opened.point, expected)
        self.assertEqual(opened.point[0], cm.FEED_FIRST_POST[0], "x 沿用 hint 的")
        self.assertTrue(
            cp.feed_tap_band_is_text(
                feed, opened.point[1] - cp.FEED_TAP_SLAB // 2, cp.FEED_TAP_SLAB
            ),
            "点的必须是「白底 + 有字 + 不是图片」的正文带",
        )
        # 出口集合只写「点了之后会到哪」；另两个是**全局异常态**（签到弹窗、
        # 网络异常页），它们出现时状态机会抢先处理，所以必须放行。
        self.assertEqual(
            opened.target_pages, ("post_detail", "signin_done", "network_error")
        )
        self.assertNotIn("feed_home", opened.target_pages, "不许把来源页写进出口集合")
        scrolled = machine.next_action(post)
        self.assertEqual(
            (scrolled.point, scrolled.swipe_end), (cm.POST_SCROLL_START, cm.POST_SCROLL_END)
        )
        self.assertGreaterEqual(scrolled.dwell_seconds, 5.0)
        self.assertLessEqual(scrolled.dwell_seconds, 10.0)
        for _ in range(2):  # 「退回信息流」那一步（第 3 步）
            back = machine.next_action(post)
        self.assertEqual(back.point, cm.POST_BACK)
        between = machine.next_action(feed)
        self.assertEqual(
            (between.point, between.swipe_end),
            (cm.FEED_TASK_SCROLL_START, cm.FEED_TASK_SCROLL_END),
        )

    def test_every_scroll_gesture_starts_in_the_left_gutter(self):
        """验证内容滑动起点位于左侧白边，避免手势退化为点击时打开图片。
        实测x540彩色占比0.057~0.191，x60为0~0.003。
        """
        gestures = {
            "FEED_TASK_SCROLL_START": cm.FEED_TASK_SCROLL_START,
            "FEED_ICON_SCROLL_START": cm.FEED_ICON_SCROLL_START,
            "POST_SCROLL_START": cm.POST_SCROLL_START,
        }
        for name, start in gestures.items():
            with self.subTest(gesture=name):
                self.assertLessEqual(
                    start[0],
                    cm.SCROLL_GUTTER_X,
                    f"{name} 的 x 跑到页面中间了 —— 这一滑一旦退化成点击就落在插图上",
                )
        for frame in (
            "feed_cards_all_todo_live_20261007",
            "feed_list_live_20261006",
            "post_detail_live_20261006",
        ):
            screen = fixture(frame)
            column = screen[240:1760, cm.SCROLL_GUTTER_X].astype(np.int16)
            colorful = float(
                ((column.max(axis=1) - column.min(axis=1)) > cp.FEED_TAP_SATURATION).mean()
            )
            with self.subTest(frame=frame):
                self.assertLess(
                    colorful,
                    0.05,
                    f"{frame} 上滑动起点那一列（x={cm.SCROLL_GUTTER_X}）穿过彩色内容"
                    f"（占比 {colorful:.3f}）",
                )
        # 反向：页面正中那一列**确实**穿过内容 —— 否则上面那两条可能只是「量了个空白」
        middle = fixture("feed_cards_all_todo_live_20261007")[240:1760, 540].astype(np.int16)
        middle_colorful = float(
            ((middle.max(axis=1) - middle.min(axis=1)) > cp.FEED_TAP_SATURATION).mean()
        )
        self.assertGreater(
            middle_colorful,
            0.05,
            "页面正中那一列居然是干净的 —— 这张帧已经不适合当这条用例的靶子了",
        )

    def test_the_browse_tap_never_falls_back_to_the_blind_point(self):
        """将图片查看器伪装为信息流，正文定位无候选时不得使用固定坐标。"""
        machine = cm.CommunityStateMachine(self.templates, self.glyphs)
        machine.state = cm.CommunityState.FEED
        machine.active_task = "browse"
        machine.task_step = 0
        action = machine._drive_task(
            fixture("image_viewer_live_20261008"),
            cp.PageJudgement("feed_home", 1.0, ()),
        )
        self.assertNotEqual(
            action.name,
            "task_browse_1",
            "找不到正文带还去点盲坐标 —— 又会点开图片查看器，整条路线卡死",
        )

    def test_the_return_step_does_not_accept_its_own_page_as_an_exit(self):
        """换页步骤的目标不得包含来源页，避免以来源仍在代替出口验收。"""
        machine = self.machine(state=cm.CommunityState.POST_DETAIL)
        machine.active_task = "browse"
        machine.task_step = 2  # 「看完退回信息流」：一轮 11 步里的第 3 步（POST_BACK）
        action = machine._drive_task(
            fixture("post_detail_live_20261006"),
            cp.PageJudgement("post_detail", 1.0, ()),
        )
        self.assertEqual(action.name, "task_browse_3")
        self.assertNotIn(
            "post_detail",
            tuple(action.target_pages),
            "出口集合含来源页：点空了也判完成，分不出「点了没生效」与「点了生效了」",
        )
        self.assertIn("feed_home", tuple(action.target_pages))

    def test_task_retries_are_bounded_then_declared_impossible(self):
        """这一行跑完一轮还没变成「已完成」就再来一轮；连试 ``TASK_ATTEMPT_LIMIT`` **轮**
        ⇒ 记一笔「今天做不成」并往下走。

        ⚠️ 账本的粒度是**轮**，不是「一次动作」。旧粒度是一轮 = 1 次，所以上限必须
        大于要求的次数；现在是**一轮 = N 次**（浏览/点赞 3、分享 1），正常第 1 轮
        那行就翻成「已完成」，所以 3 轮是**纯容错**。

        ⚠️ 必须**有上限**：判据失灵时「试到成功为止」会无声转到状态超时，
        日志里只剩一句「页面识别超时」，看不出是哪条任务在磨。
        """
        machine = self.machine(state=cm.CommunityState.FEED)
        tasks = fixture("tasks_one_browse_done_live_20261006")
        feed = fixture("feed_before_signin_live_20261007")
        exchange = fixture("exchange_before_redeem_live_20261007")

        def run_one_round() -> str:
            """跑完整轮 → 经兑换中心回我的任务 → 返回对账那一帧的动作名。"""
            self._walk_this_round(machine)
            machine.next_action(feed)      # 一轮做完 ⇒ 回兑换中心
            machine.next_action(exchange)  # 路过兑换中心 ⇒ 点「获取积分卡」
            return machine.next_action(tasks).name

        machine.next_action(tasks)  # 排上「浏览帖子」
        for _ in range(cm.TASK_ATTEMPT_LIMIT - 1):
            self.assertEqual(run_one_round(), "start_task")   # 这一行还没变成「已完成」⇒ 原地再来
            self.assertIn("再来一轮", machine.last_reason)
        # 最后一轮：到上限 ⇒ 记一笔「今天做不成」，挑下一条待办（这一帧里是「分享帖子」）
        self.assertEqual(run_one_round(), "start_task")
        self.assertIn("browse", machine.stuck_tasks)
        self.assertIn("做不成", machine.last_reason)
        self.assertEqual(machine.active_task, "share")
        self.assertEqual(
            machine.task_attempts["browse"], cm.TASK_ATTEMPT_LIMIT
        )

    def test_a_round_that_stops_halfway_books_an_attempt(self):
        """一轮**没跑完**就回到「我的任务」⇒ 也必须记一笔（否则是死循环）。

        实跑形态：某一下没生效 ⇒ ``_drive_task`` 判「该在 A 页却停在 B 页」、
        把路线带回「我的任务」；回来看计数没涨 ⇒ 再排一轮 ⇒ 又作废……
        这一串动作名相邻两两都不同（``start_task`` / ``task_browse_1`` /
        ``back_to_tasks_via_exchange`` / ``goto_tasks_card``）⇒
        主循环那本「同一动作 4 次」的账**记不到它**，而每次点击都会刷新
        ``absolute_started``、绝对超时也兜不住。项目红线：绝不死循环。
        """
        machine = self.machine(state=cm.CommunityState.FEED)
        tasks = fixture("tasks_one_browse_done_live_20261006")
        feed = fixture("feed_before_signin_live_20261007")
        post = fixture("post_detail_live_20261006")
        exchange = fixture("exchange_before_redeem_live_20261007")

        machine.next_action(tasks)          # 排上浏览
        machine.next_action(feed)           # 第 1 步：点开帖子
        machine.next_action(post)           # 第 2 步：帖内下滑+停留
        # 第 3 步该在帖子详情点「退回」，却把路线带回我的任务 ⇒ 这一轮只走了 2/11
        machine._return_to_tasks(
            post, cp.PageJudgement("post_detail", 1.0, ()), "人为构造：中途作废"
        )
        machine.next_action(exchange)       # 路过兑换中心
        machine.next_action(tasks)          # 回来对账
        self.assertEqual(machine.task_attempts.get("browse"), 1, "没跑完的一轮必须记账")
        self.assertIn("没跑完", machine.last_reason)
        self.assertIn("再来一轮", machine.last_reason)

    def test_stuck_task_still_lets_the_route_finish(self):
        """有一条今天做不成 ⇒ 路线照样要能收工（否则会永远在信息流/任务页之间打转）。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        machine.progress.tasks = {"browse": "todo", "like": "done", "share": "done"}
        machine.progress.redeemed = {1: 2, 2: 1, 4: 1}
        self.assertFalse(machine._finishing())
        machine.stuck_tasks.add("browse")
        self.assertTrue(machine._finishing())

    def test_task_step_that_lands_on_the_wrong_page_does_not_click_blind(self):
        """脚本要求停在 A 页、实际在 B 页 ⇒ 先回信息流，**不许拿错页的坐标硬点**。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        machine.next_action(fixture("tasks_one_browse_done_live_20261006"))
        # 本应在信息流点帖子，却停在帖子详情（上一下没点中/多点了一下）
        action = machine.next_action(fixture("post_detail_live_20261006"))
        self.assertEqual(action.name, "back_to_tasks_from_post")
        self.assertEqual(action.point, cm.POST_BACK)

    # 保留点赞机制回归：动态定位未赞按钮、无候选时有界滑动。

    def test_card_like_reading_box_is_centred_on_the_point_it_was_given(self):
        """读色框必须跟着**实际点下去的那个点**走，不能再是一个写死的框。

        ⚠️ 这是那道验收能不能成立的**唯一**依据：老写法读 (880,700,70,70)，
        而那一块是 tab 栏 ⇒「点完了变绿没有」永远读成「没变」，每遍白等 8 帧作废。
        """
        self.assertEqual(cm.pages.card_like_reading_box((904, 1333)), (881, 1312, 47, 43))
        self.assertEqual(cm.pages.card_like_reading_box((500, 700)), (477, 679, 47, 43))

    def test_the_locator_finds_the_unliked_thumb_and_not_the_liked_one(self):
        """``feed_cards_mixed`` 一屏里**同时**有已点赞（y≈780）和没点过（y≈1333）两颗。

        定位器必须挑中**没点过**那颗 —— 挑错了就是把别人的赞取消掉。
        断言落在「依据」上：返回的点必须离没点过那颗很近、离已点赞那颗很远。
        """
        frame = fixture("feed_cards_mixed_live_20261007")
        found = cp.locate_card_like(frame, self.templates)
        self.assertIsNotNone(found)
        unliked, liked = (904, 1333), (904, 780)
        self.assertLessEqual(abs(found[0] - unliked[0]) + abs(found[1] - unliked[1]), 4)
        self.assertGreater(
            abs(found[1] - liked[1]), 300, "挑中了已点赞那颗 —— 点下去会把赞取消"
        )

    def test_the_locator_does_not_match_an_already_liked_thumb(self):
        """分离度本身：已点赞那颗（实心青绿）在模板下**必须不过阈**。

        ⚠️ 这是「模板命中 = 还没点过」这条推理的**唯一**物证。少了它，
        有人把模板换成一张「两种长相都能匹配」的图，谁都不会红。
        """
        frame = fixture("feed_cards_mixed_live_20261007")
        template = self.templates["card_like_off"]
        strip_x, strip_y, _, _ = cp.CARD_LIKE_STRIP
        # 已点赞那颗的中心是 (904, 780)；把它那一小块单独喂给共享打分函数
        left = 904 - template.shape[1] // 2
        top = 780 - template.shape[0] // 2
        patch = frame[top : top + template.shape[0], left : left + template.shape[1]]
        score, _ = cp.best_match(patch.astype(np.float32), template.astype(np.float32))
        self.assertLess(
            float(score), cp.THRESHOLD,
            f"已点赞那颗在模板下拿到了 {score:.4f}（过阈了）—— 点下去会把赞取消",
        )
        self.assertGreaterEqual(strip_x, 0)  # 顺带确认搜索带常量还是正的
        self.assertGreaterEqual(strip_y, 0)

    def test_the_locator_returns_nothing_when_no_thumb_is_on_screen(self):
        """一屏里没有空心 👍 ⇒ 返回 ``None``，**不是**某个默认坐标。

        ``None`` 是「没找到」；调用方拿到它的正确反应是下滑再找，
        绝不能退回钉死的坐标（那颗 👍 是开关）。
        """
        for name in ("feed_before_signin_live_20261007", "tasks_all_done_live_20261006"):
            self.assertIsNone(
                cp.locate_card_like(fixture(name), self.templates), name
            )

    def _like_machine_at_the_step(self) -> cm.CommunityStateMachine:
        """直接构造待点赞状态并临时注册测试脚本。
        点赞不在生产清单，现有任务夹具也无待点赞行；仅测试执行机制，不改变生产注册。
        """
        patcher = unittest.mock.patch.dict(
            cm.TASK_SCRIPT,
            # 机制测试独立声明3次，不读取生产清单中不存在的点赞次数。
            {"like": cm._round_script(cm._LIKE_ONE, 3)},
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        machine = self.machine(state=cm.CommunityState.FEED)
        machine.active_task = "like"
        machine.task_step = 0
        return machine

    def test_like_step_clicks_the_point_it_just_located(self):
        """点赞那一步**现找**位置再点，并且把找出来的点当成动作的点击点。

        ⚠️ 脚本里那一步的 ``point`` 是 ``None``（= 位置运行时现找）——
        断言动作点 == 定位器给的坐标，才算钉住「真的用了找出来的那个点」。
        """
        machine = self._like_machine_at_the_step()
        expected = cp.locate_card_like(
            fixture("feed_cards_mixed_live_20261007"), self.templates
        )
        action = machine.next_action(fixture("feed_cards_mixed_live_20261007"))
        self.assertEqual(action.name, "task_like_1")
        self.assertEqual(action.point, expected)
        self.assertEqual(machine.task_step, 1)
        # 出手之后要等业务结果：那颗 👍 有没有变绿（下一条用例钉住它读的是哪个框）
        self.assertEqual(machine.pending_verify, cm._VERIFY_LIKE_ON)
        self.assertEqual(machine.like_point, expected)

    def test_the_like_verify_runs_even_when_the_click_was_the_last_step(self):
        """最后一步点赞仍需验证颜色变化，待验期间不能提前回任务页。"""
        machine = self._like_machine_at_the_step()
        machine.task_step = len(cm.TASK_SCRIPT["like"]) - 1  # 最后一步
        mixed = fixture("feed_cards_mixed_live_20261007")
        self.assertEqual(machine.next_action(mixed).name, "task_like_3")
        self.assertEqual(machine.pending_verify, cm._VERIFY_LIKE_ON)
        # 下一帧：那颗 👍 还没变绿 ⇒ 只等，**不**再出手（它是开关），也**不**提前收工
        self.assertIsNone(machine.next_action(mixed))
        self.assertEqual(machine.task_step, len(cm.TASK_SCRIPT["like"]))
        self.assertIn("等看到", machine.last_reason)

    def test_a_like_round_keeps_going_after_the_verify_passes(self):
        """颜色验收通过只推进本轮下一步；已赞青绿夹具约y780模拟回执。"""
        machine = self._like_machine_at_the_step()
        mixed = fixture("feed_cards_mixed_live_20261007")
        first = machine.next_action(mixed)
        self.assertEqual(first.name, "task_like_1")
        self.assertEqual(machine.task_step, 1)
        # 构造「点下去之后那颗真的变绿了」
        machine.like_point = (904, 780)
        action = machine.next_action(mixed)
        self.assertIsNotNone(action, "验收通过后本轮还剩 2 步，状态机必须继续出手")
        self.assertEqual(
            action.name,
            "task_like_2",
            "验收通过后掉头回「我的任务」了 —— 「一轮 N 次」会永远只做第 1 次",
        )
        self.assertEqual(machine.task_step, 2)

    # 返回任务页前确认兑换入口可见。

    def test_the_exchange_icon_is_visible_only_before_the_feed_is_scrolled(self):
        """四宫格入口未滚动y532、回到顶部y275均应识别，滚出视野不应命中。"""
        for name in (
            "feed_before_signin_live_20261007",
            "feed_after_signin_live_20261007",
            "feed_list_live_20261006",
            # 滚回真正顶部的那一屏（图标 y=275）：必须在正向样本里
            "feed_grid_at_top_live_20261009",
        ):
            self.assertTrue(
                cp.feed_exchange_icon_visible(fixture(name), self.templates),
                f"{name}：四宫格明明在视野里，却看不见「兑换」图标",
            )
        for name in (
            "feed_cards_mixed_live_20261007",
            "feed_cards_all_todo_live_20261007",
        ):
            self.assertFalse(
                cp.feed_exchange_icon_visible(fixture(name), self.templates),
                f"{name}：四宫格已经滚出视野，却还说看得见「兑换」图标",
            )

    def test_the_exchange_icon_search_strip_reaches_both_grid_positions(self):
        """搜索区覆盖两处标定高度y532/275，断言不从被测常量反推。"""
        _x, top, _w, height = cp.FEED_ICON_STRIP
        bottom = top + height
        for icon_y, why in ((532, "未滚动的信息流"), (275, "滚回真正顶部")):
            with self.subTest(icon_y=icon_y):
                self.assertLessEqual(
                    top,
                    icon_y,
                    f"搜索带上沿 {top} 比「{why}」的图标中心 y={icon_y} 还低 "
                    "—— 那一屏会被恒判「看不见兑换图标」",
                )
                self.assertGreaterEqual(
                    bottom,
                    icon_y,
                    f"搜索带下沿 {bottom} 够不到「{why}」的图标中心 y={icon_y}",
                )

    def test_the_exchange_icon_strip_stays_clear_of_a_scrolled_away_grid(self):
        """搜索带放得再宽也不许把「四宫格真滚走了」误判成看得见。

        与上一条是一对：上一条防「够不着」，这一条防「放太宽变成永远为真」。
        ⚠️ 期望值独立写死 —— 真滚走那一帧实测 0.7080、阈值 0.82。
        """
        self.assertGreater(cp.THRESHOLD, 0.7080, "阈值高不过「真滚走」那一帧的分数")
        # 带上沿不许一路放到标题栏里（那样任何一页都会蹭到）
        _x, top, _w, _h = cp.FEED_ICON_STRIP
        self.assertGreaterEqual(
            top, 200, f"搜索带上沿 {top} 已经伸进顶部标题栏，容易蹭到别的页"
        )

    def test_returning_to_tasks_rolls_back_when_the_exchange_icon_is_off_screen(self):
        """入口不可见时先回滚，不能点击已被正文占据的固定位置。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        scrolled = fixture("feed_cards_mixed_live_20261007")
        page = cp.PageJudgement("feed_home", 1.0, ())
        action = machine._return_to_tasks(scrolled, page, "任务做完了")
        self.assertEqual(action.name, "feed_scroll_back_for_exchange")
        # 坐标**独立写死**（不用 cm.FEED_ICON_SCROLL_START / _END）：
        # 拿被测常量当自己的输入，常量一改断言跟着改，注入违规纹丝不动。
        # 写死之后，改行程会立刻顶红这条，逼人来看一眼「新行程真的是想要的吗」。
        self.assertEqual(action.point, (60, 360))
        self.assertEqual(action.swipe_end, (60, 1750))
        self.assertIn("看不见", action.reason)

    def test_returning_to_tasks_clicks_once_the_exchange_icon_is_back(self):
        """四宫格在视野里 ⇒ 直接点那个实测有效的坐标（判据只管在不在，点不变）。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        top = fixture("feed_before_signin_live_20261007")
        page = cp.PageJudgement("feed_home", 1.0, ())
        action = machine._return_to_tasks(top, page, "任务做完了")
        self.assertEqual(action.name, "back_to_tasks_via_exchange")
        self.assertEqual(action.point, cm.FEED_ICON_EXCHANGE)
        self.assertEqual(machine.feed_icon_reswipes, 0, "看见并点下去之后计数要归零")

    def test_returning_to_tasks_gives_up_instead_of_rolling_forever(self):
        """真实结构变化累计达到回滚上限仍无入口时留证停止；交替使用不同正文位置夹具。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        scrolled_a = fixture("feed_cards_mixed_live_20261007")
        scrolled_b = fixture("feed_cards_all_todo_live_20261007")
        page = cp.PageJudgement("feed_home", 1.0, ())
        # 每一滑都得让画面真的动过（正文带位置表变了）才准记下一笔 ⇒ 帧要挨着换，
        # 而且**收尾那一下也不能撞回用过的位置**（撞回去 = 画面没动 = 那是「还没落定」，
        # 本来就不该判放弃）。上限 3→4 之后交替两张会错位，所以补第三张。
        frames = [scrolled_a, scrolled_b, scrolled_feed(scrolled_b, 240)]
        # 上限**独立写死 4**（不引 ``cm.FEED_ICON_RESWIPE_LIMIT``）：它是被测常量，
        # 直接引用的话「上限被改大」这条照样绿 —— 等于没护栏。
        for index in range(4):
            self.assertEqual(
                machine._return_to_tasks(
                    frames[index % len(frames)], page, "任务做完了"
                ).name,
                "feed_scroll_back_for_exchange",
            )
        self.assertEqual(machine.feed_icon_reswipes, 4)
        with self.assertRaises(cm.CommunityDataMissing) as ctx:
            machine._return_to_tasks(scrolled_feed(scrolled_a, 360), page, "任务做完了")
        self.assertIn("看不见", str(ctx.exception))

    def test_a_still_frame_does_not_burn_the_scroll_back_ledger(self):
        """同一帧反复观察只保留首次滑动账本，不按决策帧耗尽滚动预算。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        scrolled = fixture("feed_cards_mixed_live_20261007")
        page = cp.PageJudgement("feed_home", 1.0, ())
        for _ in range(cm.FEED_ICON_RESWIPE_LIMIT + 2):
            action = machine._return_to_tasks(scrolled, page, "任务做完了")
            self.assertEqual(action.name, "feed_scroll_back_for_exchange")
        self.assertEqual(
            machine.feed_icon_reswipes,
            1,
            "正文结构未变化，滑动账本应保留首次记录",
        )

    def test_a_step_with_no_point_and_no_locator_result_refuses_to_click(self):
        """通用动态点击步骤无定位结果时抛错，不静默回落到(0,0)。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        machine.active_task = "browse"
        machine.task_step = 0
        with self.assertRaises(RuntimeError) as ctx:
            machine._step_action(
                "task_browse_1", cm.TASK_SCRIPT["browse"][0], machine.last_page or type(
                    "P", (), {"name": "feed_home"}
                )(),
                reason="人为构造：没把找出来的点传进来",
            )
        self.assertIn("没有点击点", str(ctx.exception))

    def test_like_step_scrolls_when_this_screen_has_nothing_to_like(self):
        """无未点赞候选时输出滑动动作，任务步号不推进。"""
        machine = self._like_machine_at_the_step()
        action = machine.next_action(fixture("feed_before_signin_live_20261007"))
        self.assertEqual(action.name, "task_like_reswipe")
        self.assertEqual(action.point, cm.FEED_TASK_SCROLL_START)
        self.assertEqual(action.swipe_end, cm.FEED_TASK_SCROLL_END)
        self.assertEqual(machine.task_step, 0, "还没点下去，不该算完成这一步")
        self.assertEqual(machine.like_reswipes, 1)
        self.assertIn("没有还没点过的", action.reason)

    def test_like_step_gives_up_instead_of_swiping_forever(self):
        """真实滚动达到点赞搜索上限仍无候选时结束本轮。
        使用 scrolled_feed 保留页面锚点；全图np.roll会破坏判页。
        """
        machine = self._like_machine_at_the_step()
        top = fixture("feed_before_signin_live_20261007")
        far_down = scrolled_feed(top, 480)
        near_down = scrolled_feed(top, 200)
        # 顺序：顶 → 滚下去 480 → 滚下去 200 → 回顶。每一滑画面都得动过才准记
        # 下一笔；收尾那帧是「顶部」的样子（兑换图标在视野里）⇒ 交回兑路径。
        frames = [top, far_down, near_down, top]
        names = []
        for index in range(cm.LIKE_RESWIPE_LIMIT + 1):
            names.append(machine.next_action(frames[index]).name)
        self.assertEqual(
            names[: cm.LIKE_RESWIPE_LIMIT],
            ["task_like_reswipe"] * cm.LIKE_RESWIPE_LIMIT,
        )
        self.assertEqual(names[cm.LIKE_RESWIPE_LIMIT], "back_to_tasks_via_exchange")
        self.assertEqual(machine.like_reswipes, cm.LIKE_RESWIPE_LIMIT)

    def test_scrolling_stops_when_the_page_says_it_is_already_at_the_top(self):
        """已有滚动结构变化后连续停滞即停止；与始终未滚动的等待失败区分。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        scrolled_a = fixture("feed_cards_mixed_live_20261007")
        scrolled_b = fixture("feed_cards_all_todo_live_20261007")
        page = cp.PageJudgement("feed_home", 1.0, ())
        machine._return_to_tasks(scrolled_a, page, "任务做完了")  # 立基线，记第 1 笔
        machine._return_to_tasks(scrolled_b, page, "任务做完了")  # 画面动了，记第 2 笔
        self.assertEqual(2, machine.feed_icon_reswipes)
        machine._return_to_tasks(scrolled_b, page, "任务做完了")  # 没动：只是「还没落定」
        with self.assertRaises(cm.CommunityDataMissing) as ctx:
            machine._return_to_tasks(scrolled_b, page, "任务做完了")  # 又没动 ⇒ 到底了
        self.assertIn("滚到顶", str(ctx.exception))
        self.assertEqual(
            2,
            machine.feed_icon_reswipes,
            "到顶就该停：不许把次数预算烧完才收手，白滚那几下每一下都要 3 秒",
        )

    def test_a_swipe_that_never_executes_is_reported_honestly(self):
        """始终未观察到页面滚动时按帧预算报告失败，不冒充已滑满搜索预算。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        scrolled = fixture("feed_cards_mixed_live_20261007")
        page = cp.PageJudgement("feed_home", 1.0, ())
        with self.assertRaises(RuntimeError) as ctx:
            for _ in range(cm.SWIPE_UNEXECUTED_FRAME_LIMIT + 2):
                machine._return_to_tasks(scrolled, page, "任务做完了")
        self.assertIn("没看到页面滚动", str(ctx.exception))
        self.assertEqual(
            machine.feed_icon_reswipes,
            1,
            "从头到尾画面没动过，账本必须停在第一滑",
        )

    def test_the_like_verify_reads_the_box_it_actually_clicked(self):
        """出手之后的验收必须读**刚点的那一颗**：把它涂绿 ⇒ 认「成了」。

        ⚠️ 反过来也成立，而且这才是关键：**不涂**的时候必须认「还没绿」。
        老写法读的是一个写死的框（实际是 tab 栏）⇒ 两边都会读成「没绿」，
        于是每一遍都白等 8 帧再作废 —— 而日志只会说「等了 8 帧没看到变绿」，
        看不出是读错了地方。
        """
        machine = self._like_machine_at_the_step()
        mixed = fixture("feed_cards_mixed_live_20261007")
        action = machine.next_action(mixed)
        # ⚠️ 涂色框要**独立算**（拿点 + 常量），不能调 ``card_like_reading_box`` ——
        # 用被测函数自己算「该涂哪儿」，等于自证：函数挪到哪儿，涂色跟着挪到哪儿，
        # 恒成立（第一版就是这么写的，注入「退回写死框」时纹丝不动）。
        half_w = cm.pages.CARD_LIKE_READ_SIZE[0] // 2
        half_h = cm.pages.CARD_LIKE_READ_SIZE[1] // 2
        x, y = action.point[0] - half_w, action.point[1] - half_h
        w, h = cm.pages.CARD_LIKE_READ_SIZE
        self.assertGreater(y, 200, "读色框得落在卡片区里，不能是顶部那排 tab")
        # ① 原样那一帧：那颗还是空心的 ⇒ 验收必须**不**通过
        self.assertFalse(machine._evidence_seen(mixed, cm._VERIFY_LIKE_ON))
        # ② 把**这一次点的那个框**涂成点赞态的实心青绿 ⇒ 验收必须通过
        painted = mixed.copy()
        painted[y : y + h, x : x + w] = (40, 190, 90)
        self.assertTrue(machine._evidence_seen(painted, cm._VERIFY_LIKE_ON))

    def test_the_like_verify_refuses_to_claim_success_when_nothing_was_clicked(self):
        """没点过任何一颗却要验「变绿了」⇒ 抛，不许猜。

        猜「绿了」会把没做的事记成做成了；猜「没绿」会让本遍静默作废。
        两种都在日志里看不出来 ⇒ 当成接线自检响出来。
        """
        machine = self.machine(state=cm.CommunityState.FEED)
        machine.active_task = "like"
        self.assertIsNone(machine.like_point)
        with self.assertRaises(RuntimeError) as ctx:
            machine._evidence_seen(
                fixture("feed_cards_mixed_live_20261007"), cm._VERIFY_LIKE_ON
            )
        self.assertIn("接线断了", str(ctx.exception))

    def test_the_last_allowed_round_still_gets_checked_before_being_declared_impossible(self):
        """第 ``TASK_ATTEMPT_LIMIT`` 轮**同时**是最后一轮 ⇒ 顺序必须是
        「先看这一行成没成，再考虑判死」。

        ⚠️ 反过来的后果：明明这一轮把 3 次都做完了、那一行也翻成了「已完成」，
        却被「已经跑满 3 轮」先判死 ⇒ 记成「今天做不成」，白做一整轮。

        用「第 3 轮才成」钉住它：前 2 轮读到「未完成」、第 3 轮读到「已完成」
        ⇒ 必须判成，且**不许**进 ``stuck_tasks``。
        """
        machine = self.machine(state=cm.CommunityState.FEED)
        not_done = fixture("tasks_one_browse_done_live_20261006")
        all_done = fixture("tasks_all_done_live_20261006")
        feed = fixture("feed_before_signin_live_20261007")
        exchange = fixture("exchange_before_redeem_live_20261007")

        def run_one_round(tasks_frame) -> str:
            self._walk_this_round(machine)
            machine.next_action(feed)
            machine.next_action(exchange)
            return machine.next_action(tasks_frame).name

        machine.next_action(not_done)  # 排上「浏览帖子」
        for _ in range(cm.TASK_ATTEMPT_LIMIT - 1):
            self.assertEqual(run_one_round(not_done), "start_task")
            self.assertNotIn("browse", machine.stuck_tasks, "最后一轮之前不许判死")
        # 最后一轮：这一行终于变成「已完成」⇒ 成了（不许被「跑满轮数」抢先判死）。
        self.assertNotEqual(run_one_round(all_done), "start_task")
        self.assertNotIn("browse", machine.stuck_tasks)
        self.assertIn("做成了", machine.last_reason)

    def test_retry_log_does_not_claim_the_counter_did_not_move(self):
        """任务对账日志描述已完成按钮状态，不声称读取了计数变化。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        machine.next_action(fixture("tasks_one_browse_done_live_20261006"))
        self._walk_this_round(machine)
        machine.next_action(fixture("feed_before_signin_live_20261007"))
        machine.next_action(fixture("exchange_before_redeem_live_20261007"))
        machine.next_action(fixture("tasks_one_browse_done_live_20261006"))
        self.assertNotIn("计数没动", machine.last_reason)
        self.assertIn("还没变成", machine.last_reason)

    # ---- 信息流 / 签到 ----

    def test_signin_state_reads_colour_not_shape(self):
        """「今天签没签」只看那块的**饱和度**：未签到 ≈49、已签到 =0，中间没有灰带。"""
        self.assertEqual(
            cm.feed_signin_state(fixture("feed_before_signin_live_20261007")), "todo"
        )
        self.assertEqual(
            cm.feed_signin_state(fixture("feed_after_signin_live_20261007")), "done"
        )
        self.assertEqual(
            cm.feed_signin_state(fixture("feed_list_live_20261006")), "done"
        )

    def test_signin_state_is_unknown_when_the_patch_is_dimmed(self):
        """弹窗的压暗背板会把彩色图标也压成 0 饱和度 ⇒ 必须报「不知道」，不许读成「已签」。

        少这道亮度闸门，签到成功弹窗一出现就会被读成「今天已签」——**当天直接漏签**。
        """
        popup = fixture("signin_success_live_20261007")
        self.assertEqual(cm.feed_signin_state(popup), "unknown")
        self.assertEqual(cm.feed_signin_state(popup[:50, :50]), "unknown")

    def test_feed_clicks_signin_when_the_icon_is_colourful(self):
        """彩色签到图标触发有界点击决策；等待预算到期仍彩色才追加决策。"""
        frame = fixture("feed_before_signin_live_20261007")
        machine = self.machine(state=cm.CommunityState.FEED)
        action = machine.next_action(frame)
        self.assertEqual(action.name, "tap_signin")
        self.assertEqual(action.point, cm.FEED_SIGNIN_CLICK)
        self.assertTrue(machine.signin_clicked)
        # 点完画面没变是正常的（弹窗最慢 74 秒才出）⇒ 先等，不重复点
        for _ in range(cm.SIGNIN_RETRY_FRAMES):
            self.assertIsNone(machine.next_action(frame))
        # 彩色持续达到决策间隔，可追加有界点击；不证明上次点击无效。
        retry = machine.next_action(frame)
        self.assertIsNotNone(retry)
        self.assertEqual(retry.name, "tap_signin")
        self.assertEqual(machine.signin_attempts, 2)

    def test_signin_stops_clicking_after_the_retry_limit_but_keeps_waiting(self):
        """签到决策预算耗尽后仍继续等待回执，不以彩色持续证明失败。
        标定回执可延迟74秒，等待上限由FEED状态预算约束。
        """
        frame = fixture("feed_before_signin_live_20261007")
        machine = self.machine(state=cm.CommunityState.FEED)
        page = machine.observe(frame)
        self.assertEqual("feed_home", page.name)
        with unittest.mock.patch.object(machine, "observe", return_value=page):
            for _ in range(cm.SIGNIN_CLICK_LIMIT):
                action = machine.next_action(frame)
                self.assertIsNotNone(action)
                self.assertEqual(action.name, "tap_signin")
                for _ in range(cm.SIGNIN_RETRY_FRAMES):
                    self.assertIsNone(machine.next_action(frame))
            # 次数用满之后：既不点击、也不抛，继续观察
            for _ in range(20):
                self.assertIsNone(machine.next_action(frame))
        self.assertEqual(machine.signin_attempts, cm.SIGNIN_CLICK_LIMIT)

    def test_signin_popup_is_acknowledged_before_anything_else(self):
        """弹窗是模态的：不先关掉，后面点的每一处都会被它吃掉。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        action = machine.next_action(fixture("signin_success_live_20261007"))
        self.assertEqual(action.name, "ack_signin_done")
        self.assertEqual(action.point, cm.SIGNIN_POPUP_CLOSE)

    def test_signed_in_feed_goes_to_tasks_through_the_exchange(self):
        """已签到后经兑换入口及获取积分卡进入任务页，不使用个人主页。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        action = machine.next_action(fixture("feed_after_signin_live_20261007"))
        self.assertEqual(action.name, "goto_tasks_via_exchange")
        self.assertEqual(action.point, cm.FEED_ICON_EXCHANGE)
        self.assertNotEqual(action.point, cm.FEED_TAB_MINE)
        self.assertTrue(machine.via_exchange)

    # ---- 网络异常 ----

    def test_network_error_refreshes_in_place_instead_of_leaving(self):
        """H5 网络异常请求下拉刷新：验证动作名、滑动字段、非关闭坐标及REFRESHING状态。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        action = machine.next_action(fixture("network_error_live_20261006"))
        self.assertEqual(action.name, "refresh_community_page")
        self.assertEqual(action.point, cm.NETWORK_PULL_START)
        self.assertEqual(action.swipe_end, cm.NETWORK_PULL_END)
        self.assertNotEqual(action.point, cm.FEED_CLOSE)
        self.assertNotIn("web_activity_list", action.target_pages)
        self.assertEqual(machine.state, cm.CommunityState.REFRESHING)

    def test_the_refresh_gesture_drags_downwards(self):
        """下拉刷新 = **手指往下移**（起点的 y 小于终点的 y）。

        方向写反就成了「上滑」，那在 webview 里是滚动、不是刷新 —— 页面不会有任何反应，
        而日志上看起来和成功一模一样（动作发出去了、没报错）。所以方向单独钉一条。
        """
        self.assertLess(cm.NETWORK_PULL_START[1], cm.NETWORK_PULL_END[1])
        self.assertGreater(cm.NETWORK_PULL_MS, 300)

    def test_network_error_does_not_count_every_frame(self):
        """同一页连着几帧都报异常 ⇒ 只记**一次**账。

        ⚠️ 这是旧写法实跑抓到的形状：计数器**按帧**涨（实跑 21 秒涨了 3），
        于是「页面刚死两秒」就被判成「拉了 3 次都不行」直接停手。
        """
        machine = self.machine(state=cm.CommunityState.FEED)
        frame = fixture("network_error_live_20261006")
        for _ in range(5):
            self.assertEqual(machine.next_action(frame).name, "refresh_community_page")
        self.assertEqual(machine._network_refreshes, 1)

    def test_network_error_gives_up_after_the_refresh_budget(self):
        """拉活次数用完 ⇒ 响亮停手，不无限刷。

        每一轮先模拟「拉活之后页面活过来了」（状态被别的页改掉）再让它死 ——
        这才是计数器要管的那件事（跨页面的反复横跳）。
        """
        machine = self.machine(state=cm.CommunityState.FEED)
        frame = fixture("network_error_live_20261006")
        for _ in range(cm.NETWORK_REFRESH_LIMIT):
            machine.state = cm.CommunityState.FEED
            self.assertEqual(machine.next_action(frame).name, "refresh_community_page")
        machine.state = cm.CommunityState.FEED
        with self.assertRaises(RuntimeError) as ctx:
            machine.next_action(frame)
        self.assertIn("网络连接异常", str(ctx.exception))
        self.assertEqual(machine.state, cm.CommunityState.BLOCKED)

    # ---- 认不出就不动 ----

    # 陌生页的有界返回恢复。

    def test_an_unrecognized_page_is_left_by_pressing_back_not_by_clicking(self):
        """⚠️ 认不出这一页 ⇒ **按返回键退出它**，既不盲点、也不原地干等。

        两件事必须同时守住：

        - 9-26 删掉的是「认不出就点屏幕中央」（用户抓包「眼睛瞎了一直点中间」）——
          这里不许复辟：唯一的手段是 ``press_back``；
        - 10-18 卡死两分半的形状是「认不出 ⇒ 什么都不做 ⇒ 等满 150 秒」——
          这里也不许：**两帧确认之后就动手**。

        前几帧只确认不动手，是为了排除「点完页面、H5 正在画下一屏」那一段
        （那时整个画面本来就认不出，误按返回会把一次正常转场按掉）。
        日志里「点击 → 目标页确认」的间隔实测是 4~5 秒，所以确认帧数**至少 2**，
        当前常量见 ``cm.STRANGER_WAIT_FRAMES``。
        """
        machine = self.machine(state=cm.CommunityState.FEED)
        frame = fixture("stranger_account_page_live_20261018")
        self.assertGreaterEqual(
            cm.STRANGER_WAIT_FRAMES,
            2,
            "确认帧数降到 2 以下，一次正常的换页转场就会被当成陌生页、按返回按掉",
        )
        for index in range(cm.STRANGER_WAIT_FRAMES):
            self.assertIsNone(
                machine.next_action(frame),
                f"第 {index + 1} 帧就动手了 —— 确认期内一律不动",
            )
        self.assertEqual(machine.state, cm.CommunityState.RECOVERING)
        action = machine.next_action(frame)
        self.assertIsNotNone(action, "确认完两帧还不出手 —— 又变成干等 150 秒")
        assert action is not None
        self.assertEqual(action.name, "stranger_back")
        self.assertTrue(action.press_back, "陌生页的出路是系统返回键，不是在某处点一下")

    def test_the_escape_ladder_is_bounded_then_fails_loudly(self):
        """三级走完还退不出去 ⇒ 响亮报错。

        ⚠️ **不许无限按返回**：连按会把这个社区**整个退出去**（代价是重进 90 秒），
        比现在的错还贵。阶梯的内容与长度都是常量，这里核的就是常量本身。
        """
        machine = self.machine(state=cm.CommunityState.FEED)
        frame = fixture("stranger_account_page_live_20261018")
        issued: list[str] = []
        error: Optional[BaseException] = None
        for _ in range(40):
            try:
                action = machine.next_action(frame)
            except cm.UnrecognizedCommunityScreen as exc:
                error = exc
                break
            if action is not None:
                issued.append(action.name)
        self.assertEqual(
            issued,
            ["stranger_back", "stranger_back", "stranger_back_arrow"],
            "逃生阶梯变了 —— 第 3 级原本是给「返回键按不动」的页（我的任务页）留的",
        )
        self.assertIsNotNone(error, "三级用尽必须抛错收手，不许一直按下去")
        assert error is not None
        self.assertIn("最像的三页", str(error), "报错里必须带上真实分数（诊断用）")

    def test_coming_back_to_the_feed_rewinds_the_failed_step(self):
        """退回已知页之后，**那一步要退回来重做**，不是整轮作废。

        不退的话：``task_step`` 已经翻到「下一步该在帖子详情」，而人在信息流 ⇒
        ``_drive_task`` 判「中间那一下没点中」⇒ 整轮任务作废 ⇒ 白烧一次尝试机会。
        10-18 那次就是「点歪一次 = 一轮白做 = 一天只有三次机会」。
        """
        machine = self.machine(state=cm.CommunityState.FEED)
        machine.active_task = "browse"
        machine.task_step = 1  # task_browse_1（第 1 步 tap_post）刚出手
        stranger = fixture("stranger_account_page_live_20261018")
        for _ in range(cm.STRANGER_WAIT_FRAMES):
            self.assertIsNone(machine.next_action(stranger))
        action = machine.next_action(stranger)
        assert action is not None, "确认期过完就得动手，不许一直不动"
        self.assertEqual(action.name, "stranger_back", "前提：先得发出逃生动作")
        again = machine.next_action(fixture("feed_list_live_20261006"))
        self.assertEqual(machine.state, cm.CommunityState.FEED)
        self.assertIsNotNone(again)
        assert again is not None
        self.assertEqual(
            again.name,
            "task_browse_1",
            "回退之后应当重做刚才那一步；名字不对说明 task_step 没退回来",
        )

    def test_the_same_step_is_never_rewound_twice(self):
        """同一步只准回退一次。

        回退 + 又点歪 = 再回退 ⇒ 那两件事可以互相抵消成一个死循环
        （点歪 → 退回 → 再点同一个位置 → 再点歪…）。所以第二次必须不退了，
        交给「我的任务」对账去判。
        """
        machine = self.machine(state=cm.CommunityState.FEED)
        machine.active_task = "browse"
        machine.task_step = 1
        machine._stranger_task = "browse"
        machine._stranger_step = 1
        machine._stranger_rewound_for = 0  # 第 0 步已经退过一次
        machine.state = cm.CommunityState.RECOVERING
        page = machine.observe(fixture("feed_list_live_20261006"))
        machine._on_recovered(page)
        self.assertEqual(machine.task_step, 1, "同一步被回退了两次 —— 会变成死循环")

    def test_an_unrecognized_frame_still_reports_how_close_each_page_was(self):
        """⚠️ 诊断：认不出时**必须留下真实分数**。

        以前这里只有 ``PageJudgement("unknown", 0.0, ...)`` —— 那个 ``0.0`` 是
        **写死的**，``observations`` 在 unknown 时必然是空列表。于是 11 天 15 次失败
        的日志**字字相同**：``最高分 0.0000；已知观察=[]``。
        事后想查「是陌生页还是差 0.01」根本查不到 —— 每次修都只能猜。

        ``scores`` 是同一趟匹配顺带留下的全部真实分（没有多跑匹配），
        这条用例钉的就是「它不许再是空的」。
        """
        screen = fixture("stranger_account_page_live_20261018")
        page = cp.judge_page(screen, self.templates)
        self.assertEqual(page.name, "unknown", "这一帧必须仍然认不出（它就是账号主页）")
        self.assertEqual(page.observations, (), "不许有锚点过阈，否则它就不是陌生页了")
        self.assertGreaterEqual(
            len(page.scores), len(cp.ANCHORS), "全部锚点的真实分数都要留下来"
        )
        top = page.scores[0]
        self.assertGreater(top.confidence, 0.10, "最像的那一页也该有个非零的真实分")
        self.assertLess(
            top.confidence,
            cp.THRESHOLD,
            "它仍然没过阈 —— 「差多少」正是这条要给的数字",
        )

    # ---- 预览不许改状态 ----

    def test_preview_restores_state(self):
        machine = self.machine(state=cm.CommunityState.EXCHANGE)
        before = (machine.state, dict(machine.progress.redeemed))
        machine.preview(fixture("exchange_after_redeem_live_20261006"))
        self.assertEqual((machine.state, dict(machine.progress.redeemed)), before)

    # ---- 预览快照：同帧幂等 / 试算与真跑一致 / 异常也还原 ----

    @staticmethod
    def _fingerprint(machine) -> dict[str, str]:
        return {name: repr(value) for name, value in machine._snapshot().items()}

    def test_snapshot_covers_completion_and_redeem_flags(self):
        """快照按 ``vars`` 自动生成：以前漏掉的三个业务字段必须在内。"""
        machine = self.machine()
        snapshot = machine._snapshot()
        for name in (
            "completed_cycles",
            "redeem_failed",
            "_confirm_clicked",
            "_pending_swipe_streak",
            "progress",
        ):
            self.assertIn(name, snapshot)

    def test_same_frame_preview_is_idempotent(self):
        cases = [
            ("exchange_after_redeem_live_20261006", cm.CommunityState.EXCHANGE),
            ("order_confirm_live_20261006", cm.CommunityState.ITEM_DETAIL),
            ("tasks_fresh_live_20261006", cm.CommunityState.FEED),
            ("stranger_account_page_live_20261018", cm.CommunityState.FEED),
        ]
        for frame_name, state in cases:
            with self.subTest(frame=frame_name):
                machine = self.machine(state=state)
                before = self._fingerprint(machine)
                frame = fixture(frame_name)
                machine.preview(frame)
                machine.preview(frame)
                self.assertEqual(self._fingerprint(machine), before)

    def test_preview_does_not_commit_a_finished_cycle(self):
        """试算里走到 ``_finish`` 也不许把轮次加一（真跑还要再加一次）。"""
        machine = self.machine(state=cm.CommunityState.FEED)
        machine.next_action = lambda screen: (
            machine._finish("试算收工"),
            None,
        )[1]

        machine.preview(fixture("tasks_all_done_live_20261006"))

        self.assertEqual(machine.completed_cycles, 0)
        self.assertNotEqual(machine.state, cm.CommunityState.DONE)

    def test_multiple_previews_then_execute_match_a_direct_execute(self):
        cases = [
            ("exchange_after_redeem_live_20261006", cm.CommunityState.EXCHANGE),
            ("order_confirm_live_20261006", cm.CommunityState.ITEM_DETAIL),
            ("tasks_fresh_live_20261006", cm.CommunityState.FEED),
        ]
        for frame_name, state in cases:
            with self.subTest(frame=frame_name):
                frame = fixture(frame_name)
                direct = self.machine(state=state)
                previewed = self.machine(state=state)
                for _ in range(3):
                    previewed.preview(frame)

                direct_action = direct.next_action(frame)
                preview_action = previewed.next_action(frame)

                def action_key(action):
                    return None if action is None else (action.name, action.point)

                self.assertEqual(
                    action_key(preview_action), action_key(direct_action)
                )
                self.assertEqual(
                    self._fingerprint(previewed), self._fingerprint(direct)
                )

    def test_preview_restores_state_when_next_action_raises(self):
        machine = self.machine(state=cm.CommunityState.EXCHANGE)
        before = self._fingerprint(machine)

        def explode(screen):
            machine.state = cm.CommunityState.DONE
            machine.completed_cycles += 1
            machine.redeem_failed = True
            raise RuntimeError("试算炸了")

        with unittest.mock.patch.object(machine, "next_action", side_effect=explode):
            with self.assertRaises(RuntimeError):
                machine.preview(fixture("exchange_after_redeem_live_20261006"))

        self.assertEqual(self._fingerprint(machine), before)

    def test_preview_drops_fields_created_during_a_preview(self):
        """审查 E：预览期间首次创建的字段，正常返回后也要撤销。

        ``restore`` 以前只写回旧字段；新字段留在机器上，下一次真跑会把
        试算留下的账本当成上一轮的真实进度。
        """

        machine = self.machine(state=cm.CommunityState.EXCHANGE)
        before = self._fingerprint(machine)

        def add_field(screen):
            machine._preview_only_field = "预览期间新建"
            return None

        with unittest.mock.patch.object(machine, "next_action", side_effect=add_field):
            machine.preview(fixture("exchange_after_redeem_live_20261006"))

        self.assertEqual(self._fingerprint(machine), before)
        self.assertFalse(hasattr(machine, "_preview_only_field"))

    def test_preview_drops_fields_created_before_an_error(self):
        """审查 E：新增字段后抛错，字段集合同样要回到预览前。"""

        machine = self.machine(state=cm.CommunityState.EXCHANGE)
        before = self._fingerprint(machine)

        def add_then_explode(screen):
            machine._preview_only_field = "预览期间新建"
            raise RuntimeError("试算炸了")

        with unittest.mock.patch.object(
            machine, "next_action", side_effect=add_then_explode
        ):
            with self.assertRaises(RuntimeError):
                machine.preview(fixture("exchange_after_redeem_live_20261006"))

        self.assertEqual(self._fingerprint(machine), before)
        self.assertFalse(hasattr(machine, "_preview_only_field"))

    # ---- 动作契约 ----

    def test_every_action_carries_an_exit_check(self):
        """新路线准入：每个动作都要有「去处」或「页内依据」。"""
        frames = [
            ("exchange_after_redeem_live_20261006", cm.CommunityState.EXCHANGE),
            ("exchange_center_live_20261006", cm.CommunityState.EXCHANGE),
            ("item_detail_live_20261006", cm.CommunityState.EXCHANGE),
            ("order_confirm_live_20261006", cm.CommunityState.ITEM_DETAIL),
            ("redeem_success_live_20261006", cm.CommunityState.ORDER_CONFIRM),
            ("tasks_all_done_live_20261006", cm.CommunityState.FEED),
            ("network_error_live_20261006", cm.CommunityState.FEED),
        ]
        for frame_name, state in frames:
            with self.subTest(frame=frame_name):
                machine = self.machine(state=state)
                action = machine.next_action(fixture(frame_name))
                self.assertTrue(action.source_page, "动作缺 source_page")
                self.assertTrue(
                    action.target_pages or action.in_page_evidence,
                    "动作既没写 target_pages 也没写 in_page_evidence",
                )

    def test_action_points_stay_inside_the_portrait_canvas(self):
        frames = [
            ("exchange_after_redeem_live_20261006", cm.CommunityState.EXCHANGE),
            ("exchange_center_live_20261006", cm.CommunityState.EXCHANGE),
            ("item_detail_live_20261006", cm.CommunityState.EXCHANGE),
            ("order_confirm_live_20261006", cm.CommunityState.ITEM_DETAIL),
            ("redeem_success_live_20261006", cm.CommunityState.ORDER_CONFIRM),
            ("tasks_all_done_live_20261006", cm.CommunityState.FEED),
            ("network_error_live_20261006", cm.CommunityState.FEED),
        ]
        width, height = cp.PORTRAIT_CANVAS
        for frame_name, state in frames:
            with self.subTest(frame=frame_name):
                machine = self.machine(state=state)
                action = machine.next_action(fixture(frame_name))
                x, y = action.point
                self.assertTrue(0 <= x < width and 0 <= y < height, f"{action.name} {action.point} 越界")
                # ⚠️ 滑动的**终点**同样要落在画布内：``PortraitChannel.swipe`` 把它
                # 直接拼进 adb 命令，越界那一下由安卓侧静默失败 —— 画面看着没动，
                # 日志上却是一条「执行滑动」，最难查的那种。
                if action.swipe_end:
                    ex, ey = action.swipe_end
                    self.assertTrue(
                        0 <= ex < width and 0 <= ey < height,
                        f"{action.name} 滑动终点 {action.swipe_end} 越界",
                    )

    def test_ack_redeem_done_accepts_landing_back_on_the_exchange_center(self):
        """成功弹窗确认允许返回兑换中心和商品详情；出口声明不等于兑换计数已核对。"""
        machine = self.machine(state=cm.CommunityState.ORDER_CONFIRM)
        action = machine.next_action(fixture("redeem_success_live_20261006"))
        self.assertEqual(action.name, "ack_redeem_done")
        self.assertIn("exchange_center", action.target_pages)
        self.assertIn("item_detail", action.target_pages)


class PreviewKeepsSwipeLedgerTests(unittest.TestCase):
    """验证预览快照完整恢复滑动账本。
    预览和正式决策共用同一帧；基线不能被试算污染。
    直接调用快照、滑动账本及还原入口，确保测试真正经过目标机制。
    """

    #: 手势名**独立写死**：不从 ``community`` 里取常量，免得实现一改断言跟着改。
    SWIPE = "feed_scroll_back_for_exchange"
    #: 两个「滚动位置」的正文带位置表，也独立写死。差 780 > 阈值 120。
    TOP_FRAME_TOPS = [120, 240, 360]
    SCROLLED_FRAME_TOPS = [900, 1020, 1140]

    @classmethod
    def setUpClass(cls):
        cls.templates, cls.glyphs = cm.build_screen_reader(TEMPLATES)

    def machine(self) -> cm.CommunityStateMachine:
        return cm.CommunityStateMachine(self.templates, self.glyphs)

    def preview_this_frame(self, machine: cm.CommunityStateMachine, tops) -> None:
        """把 ``preview`` 的内部三步照原样走一遍（拍快照 → 试算 → 还原）。"""
        snapshot = machine._snapshot()
        try:
            machine._register_swipe_emission(self.SWIPE, tops)
        finally:
            machine._restore(snapshot)

    def real_run_this_frame(self, machine: cm.CommunityStateMachine, tops) -> bool:
        """主循环真正出手的那一次（用的是同一帧、同一份位置表）。"""
        return machine._register_swipe_emission(self.SWIPE, tops)

    def test_the_first_swipe_still_counts_after_the_preview(self):
        """预览恢复后，正式决策仍能正确登记结构变化。"""
        machine = self.machine()
        self.preview_this_frame(machine, self.TOP_FRAME_TOPS)
        self.assertTrue(
            self.real_run_this_frame(machine, self.TOP_FRAME_TOPS),
            "试算把基线留下了：真跑只能拿它跟自己比，恒判「页面没动」",
        )

    def test_a_frame_that_really_moved_still_counts_after_the_preview(self):
        """页面真的滚过了 ⇒ 第二滑也要记上账（别只修好第一滑）。"""
        machine = self.machine()
        self.preview_this_frame(machine, self.TOP_FRAME_TOPS)
        self.assertTrue(self.real_run_this_frame(machine, self.TOP_FRAME_TOPS))
        self.preview_this_frame(machine, self.SCROLLED_FRAME_TOPS)
        self.assertTrue(
            self.real_run_this_frame(machine, self.SCROLLED_FRAME_TOPS),
            "画面动了却没记账：上面那条会变成「永远为真」",
        )

    def test_a_frame_that_did_not_move_is_still_not_counted(self):
        """画面没动的下一帧仍然不许记账 —— 与上面那条成对，防它变成永远为真。"""
        machine = self.machine()
        self.preview_this_frame(machine, self.TOP_FRAME_TOPS)
        self.assertTrue(self.real_run_this_frame(machine, self.TOP_FRAME_TOPS))
        self.preview_this_frame(machine, self.TOP_FRAME_TOPS)
        self.assertFalse(
            self.real_run_this_frame(machine, self.TOP_FRAME_TOPS),
            "画面一动没动却记了账",
        )

    def test_the_preview_does_not_burn_the_unexecuted_streak(self):
        """试算不许消耗「连发 N 帧都没看到页面滚」的那个计数。

        那个计数到 30 会如实报错。若试算每次都 +1，上限会**提前一半烧穿**：
        正常的一帧（试算 + 真跑）被算成两帧。
        """
        machine = self.machine()
        self.real_run_this_frame(machine, self.TOP_FRAME_TOPS)
        for _ in range(5):
            self.preview_this_frame(machine, self.TOP_FRAME_TOPS)
        self.assertEqual(0, machine._pending_swipe_streak)


class CommunityEntryAndCloseTests(unittest.TestCase):
    """进社区 / 出社区这两下的**时序**：两下都必须等画面真的转过去。

    这两下是整条路线里唯一会改变屏幕方向的动作 —— 方向一变，取图与点击的坐标系
    整个换掉（横屏 1982x1132 vs 竖屏 1080x1920）。所以「什么时候算这一下做完了」
    必须以**画面转过去**为准，不能以「点过了」为准。
    """

    LANDSCAPE = np.zeros((1132, 1982, 3), np.uint8)
    PORTRAIT = np.zeros((1920, 1080, 3), np.uint8)

    @classmethod
    def setUpClass(cls):
        cls.templates, cls.glyphs = cm.build_screen_reader(TEMPLATES)

    def machine(self, **kwargs) -> cm.CommunityStateMachine:
        return cm.CommunityStateMachine(self.templates, self.glyphs, **kwargs)

    def test_entry_click_repeats_until_the_screen_turns(self):
        """点了入口却还是横屏 ⇒ 那一下没点中，再点一次（上限由主循环给）。"""
        machine = self.machine()
        first = machine.next_action(self.LANDSCAPE)
        self.assertEqual(first.name, "enter_community")
        self.assertEqual(first.point, cm.WEB_COMMUNITY_ENTRY)
        self.assertEqual(machine.state, cm.CommunityState.ENTERING)
        again = machine.next_action(self.LANDSCAPE)
        self.assertEqual(again.name, "enter_community")

    def test_a_portrait_frame_mid_entry_goes_back_to_page_decisions(self):
        """进入后确认任务页身份，已签到夹具直接进入任务或兑换决策。"""
        machine = self.machine(state=cm.CommunityState.ENTERING)
        action = machine.next_action(fixture("tasks_all_done_live_20261006"))
        self.assertIsNotNone(action, "进了已知的社区页就必须出手，不许发呆")
        self.assertEqual(machine.state, cm.CommunityState.TASKS)
        self.assertTrue(machine.progress.signed_in)

    def test_entry_landing_on_the_tasks_page_signs_in_right_here(self):
        """入口直达未签到任务页时动态定位今日可领格，就地签到。"""
        machine = self.machine(state=cm.CommunityState.ENTERING)
        action = machine.next_action(fixture("tasks_signin_todo_live_20261123"))
        self.assertIsNotNone(action)
        self.assertEqual(action.name, "tap_signin_in_tasks")
        self.assertEqual(machine.state, cm.CommunityState.TASKS)
        # 落点必须是**格子中心**，不是角标中心（角标在格子右上角）。
        badge_x, badge_y = 494, 795
        dx, dy = cp.SIGNIN_CLAIM_CELL_OFFSET
        self.assertEqual(action.point, (badge_x + dx, badge_y + dy))
        self.assertEqual(("signin_done",), tuple(action.target_pages))
        self.assertTrue(machine.signin_clicked)

    def test_the_signin_popup_can_close_back_to_the_tasks_page(self):
        """从「我的任务」签的那一次，弹窗关闭后落回**我的任务**，不是信息流。

        只写 ``feed_home`` 时，这一步会判「转场超时」—— 签到明明成功了，路线却失败。
        """
        machine = self.machine(state=cm.CommunityState.TASKS)
        action = machine.next_action(fixture("signin_success_live_20261007"))
        self.assertEqual(action.name, "ack_signin_done")
        self.assertIn("feed_home", action.target_pages)
        self.assertIn("tasks_page", action.target_pages)
        self.assertTrue(machine.progress.signed_in)

    def test_entry_landing_on_the_exchange_center_goes_to_my_tasks(self):
        """入口直达兑换中心且签到未确认时，经获取积分卡进入任务页。"""
        machine = self.machine(state=cm.CommunityState.ENTERING)
        action = machine.next_action(fixture("exchange_before_redeem_live_20261007"))
        self.assertIsNotNone(action)
        self.assertEqual(action.name, "goto_tasks_card")
        self.assertEqual(action.point, cm.EXCHANGE_GAIN_POINTS_CARD)
        self.assertEqual(tuple(action.target_pages), ("tasks_page",))

    def test_a_normal_exchange_visit_still_goes_to_the_redeem_decision(self):
        """正常流程里路过的兑换中心**不许**被「补签到」抢走（回归护栏）。

        ``entry_page`` 是 ``feed_home``（或空）时，签到那一条不成立 ——
        否则每次去兑换都会被退回信息流，原地打转。
        """
        machine = self.machine(state=cm.CommunityState.ENTERING)
        machine.next_action(fixture("feed_list_live_20261006"))
        self.assertEqual(machine.progress.signed_in is None, False)
        machine.via_exchange = True
        action = machine.next_action(fixture("exchange_before_redeem_live_20261007"))
        self.assertIsNotNone(action)
        self.assertEqual(action.name, "goto_tasks_card")

    def test_a_blank_portrait_frame_mid_entry_waits_instead_of_failing(self):
        """转为竖屏但页面尚未加载时等待，不把未知帧判为入口失败。"""
        machine = self.machine(state=cm.CommunityState.ENTERING)
        blank = np.full((1920, 1080, 3), 255, np.uint8)
        self.assertIsNone(
            machine.next_action(blank),
            "转场中认不出页面应当只等；抛异常会被主循环当成失败收尾",
        )
        self.assertIn("还没加载", machine.last_reason)
        # ⚠️ 关键：状态**不许**被这一帧推进 —— 否则下一步就会当成已经进社区，
        #    拿着一个还没加载出来的页面开始点东西。
        self.assertEqual(machine.state, cm.CommunityState.ENTERING)
        self.assertEqual(machine.completed_cycles, 0)

    def test_the_entry_counts_as_done_only_when_a_known_community_page_shows_up(self):
        """入口出口契约仅接受已登记的社区竖屏页面，排除unknown。"""
        machine = self.machine(state=cm.CommunityState.ENTERING)
        action = machine.next_action(fixture("feed_list_live_20261006"))
        self.assertEqual(machine.state, cm.CommunityState.FEED)
        self.assertIsNotNone(action)
        # 契约字段本身也要钉住：出口只认社区已知页。
        from auto_game_unified.games.epic7 import community as community_module

        entry_actions = []
        probe = self.machine()
        for _ in range(2):
            got = probe.next_action(self.LANDSCAPE)
            if got is not None:
                entry_actions.append(got)
        self.assertTrue(entry_actions)
        for got in entry_actions:
            self.assertEqual(
                community_module._COMMUNITY_ENTRY_PAGES, tuple(got.target_pages)
            )
            self.assertNotIn("unknown", tuple(got.target_pages))
        self.assertIs(community_module, cm)

    def test_closing_finishes_only_after_the_screen_turned_back(self):
        """转回横屏之前不许收工 —— 提前收工会让「回大厅」拿横屏通道取竖屏画面。"""
        machine = self.machine(state=cm.CommunityState.CLOSING)
        self.assertIsNone(machine.next_action(self.PORTRAIT))
        self.assertEqual(machine.completed_cycles, 0)
        self.assertIsNone(machine.next_action(self.LANDSCAPE))
        self.assertEqual(machine.completed_cycles, 1)
        self.assertEqual(machine.state, cm.CommunityState.DONE)
        self.assertIn("横屏", machine.last_reason)

    def test_order_confirm_waits_instead_of_failing_when_the_button_is_disabled(self):
        """按钮禁用（点过了、结果还没出）是**正常等待**，不是故障。

        实测结果要 3~40 秒才弹；这段期间按钮是暗的、颜色定位找不到。
        报错会被主循环当成「画面认不出」去重试 —— 白等一轮，还容易误判方向。
        """
        machine = self.machine(state=cm.CommunityState.ITEM_DETAIL)
        # 提交后按钮不可用只等待回执，不进入提交前失败分支。
        machine._confirm_clicked = True
        frame = fixture("order_confirm_live_20261006").copy()
        x, y, width, height = cm.GREEN_BUTTON_BAND
        frame[y : y + height, x : x + width] = 0
        self.assertIsNone(machine.next_action(frame))
        self.assertIn("等兑换结果", machine.last_reason)
        self.assertEqual(machine.state, cm.CommunityState.ORDER_CONFIRM)

    def test_finished_route_leaves_the_community_before_finishing(self):
        """任务与兑换都做完 ⇒ 点 ✕ 一步关社区，**在竖屏段不许收官**。

        如果这一帧直接收官，主循环会在竖屏下执行「回大厅」，拿到的是横屏通道 ——
        直接抛「render size changed」。任务明明做完了，却报一个看不懂的失败。

        ⚠️ 2026-11-23：``leave_tasks`` 从「点 `<` 退回兑换中心」改成「点 ✕ 一步关社区」，
        所以它之后的状态就是 ``CLOSING``：再喂竖屏帧只等，不发第二个动作
        （旧版会再点一次 ``close_community``，那一跳现在省掉了）。
        """
        machine = self.machine(state=cm.CommunityState.TASKS)
        machine.progress.tasks = {"browse": "done", "like": "done", "share": "done"}
        machine.progress.redeemed = {1: 2, 2: 1, 4: 1}
        action = machine.next_action(fixture("tasks_all_done_live_20261006"))
        self.assertEqual(action.name, "leave_tasks")
        self.assertEqual(machine.completed_cycles, 0)
        self.assertEqual(machine.state, cm.CommunityState.CLOSING)
        self.assertIsNone(
            machine.next_action(fixture("feed_list_live_20261006")),
            "已经点过 ✕ 关社区，竖屏帧只等转横屏，不再发第二个动作",
        )
        self.assertEqual(machine.completed_cycles, 0)


class _FakePortrait:
    """竖屏通道替身：只记「被调了什么」，方向由测试拨。

    ⚠️ 2026-10-07 补了 ``wait_for_landscape`` / ``wait_for_portrait``：
    之前收尾那一步**只点不等**（点完 X 与返回键就 return），所以替身没有等待
    方法也照样全绿 —— 这就是「跑不到的分支」的典型形态。补上之后，那条
    「必须等转回横屏再交棒」才有得测。
    """

    def __init__(self, portrait: bool = True) -> None:
        self.portrait = portrait
        self.calls: list[str] = []
        self.probes = 0
        self.capture_error: Optional[Exception] = None
        # 连续失败几次。``None`` = 一直失败（老行为）；``0`` 起 = 递减到 0 就不失败。
        # ⚠️ 需要它是因为「窗口已是竖屏 ⇒ 不退回横屏、留在竖屏再取一帧」这条新逻辑
        # 会**再取一次**：第一次失败、第二次成功才是它设计的那条路。
        self.capture_failures_left: Optional[int] = None
        # 等方向时调用方给的动作：``"turn"`` = 等的过程中方向会转过来；
        # ``"stay"`` = 一直不变（模拟「等不到」）；``None`` = 不记这个。
        self.turns_while_waiting: Optional[bool] = None
        self.wait_error: Optional[Exception] = None
        # 连着几次「等满超时」（抛 ``OrientationError``、方向也不动），之后才正常。
        # ⚠️ 需要它是因为「收尾挨个试三颗 ⊗」那条新逻辑：要测的出「第一颗点了没用
        # ⇒ 换第二颗」**必须**让第一次 ``wait_for_landscape`` 真的抛超时
        # —— 真机上「点了没用的那颗」正是这个形态（等满 5 秒抛 ``OrientationError``）。
        self.wait_failures_left: Optional[int] = None

    def is_portrait(self) -> bool:
        self.probes += 1
        return self.portrait

    def set_event_sink(self, sink) -> None:
        """``ChannelSwitch`` 装配时会调它（把竖屏通道的等转屏日志接到运行日志上）。

        ⚠️ 2026-10-09 补：以前只有不用 ``runner.run()`` 的测试，替身缺这个方法也照样全绿
        —— 一旦有测试真的跑主循环（装配那一步），缺它就会当场 ``AttributeError``。
        """
        self.sink = sink

    def _wait(self, target_portrait: bool, label: str) -> None:
        self.calls.append(f"wait_{label}")
        if self.wait_failures_left:
            self.wait_failures_left -= 1
            raise OrientationError(
                f"等待模拟器切成{'竖屏' if target_portrait else '横屏'}超时"
                "（已等 5.0 秒）；当前客户区=1920x1080"
            )
        if self.turns_while_waiting:
            self.portrait = target_portrait
        if self.wait_error is not None:
            raise self.wait_error

    def wait_for_portrait(self, timeout: Optional[float] = None) -> None:
        self._wait(True, "portrait")

    def wait_for_landscape(self, timeout: Optional[float] = None) -> None:
        self._wait(False, "landscape")

    def capture(self) -> np.ndarray:
        failing = self.capture_error is not None and (
            self.capture_failures_left is None or self.capture_failures_left > 0
        )
        if failing:
            if self.capture_failures_left is not None:
                self.capture_failures_left -= 1
            raise self.capture_error
        self.calls.append("capture")
        return np.full((1920, 1080, 3), 7, np.uint8)

    def click(self, point) -> None:
        self.calls.append(f"click{point}")

    def swipe(self, start, end, duration_ms) -> None:
        self.calls.append(f"swipe{start}->{end}")

    def back(self) -> None:
        self.calls.append("back")


class _Clock:
    """可注入的假时钟：``sleep`` 推进它、``now`` 读它。

    ⚠️ 为什么必须有：Runner 里跑的是**有界等待**循环（``_capture_frame``），
    用 ``sleep=lambda _: None`` 而 ``now`` 是真时钟，循环条件永远不成立 ⇒
    测试要么真等 30 秒，要么死转。项目里同款的做法见 ``Runtime`` 的
    ``monotonic`` 注入（``runner_base`` 的 ``self.now = runtime.now``）。
    """

    def __init__(self) -> None:
        self.t = 0.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


class ChannelSwitchTests(unittest.TestCase):
    """方向开关：只在**换向的那几秒**里问窗口方向。

    每问一次要跑 `ldconsole list2`（约 100ms 的子进程），每帧都问等于给主循环
    白加一份开销 —— 所以「**锁定竖屏**之后不再问」是一条要有用例钉住的省时约定。

    ⚠️⚠️ 但「锁定**横屏**」不一样：**必须核对真实方向**（2026-10-07 修，用户点 2）。
    原来两个方向都无条件信任记录，于是「记录说横屏、窗口真的竖屏」这个错位
    一路带到取图那一步 ⇒ ``render size changed`` ⇒ 失败收尾**把社区关掉**。
    核对成本是一次 ``GetClientRect``（微秒级），远比事后崩一条路线便宜。
    """

    def test_landscape_by_default_and_asks_nothing(self):
        """默认横屏、窗口**确实**是横屏 ⇒ 判定横屏（问一次以核对）。"""
        fake = _FakePortrait(portrait=False)
        switch = cm.ChannelSwitch(fake)
        self.assertFalse(switch.use_portrait())
        self.assertEqual(fake.probes, 1, "锁定横屏也要核对一次真实方向")

    def test_portrait_lock_never_asks_again(self):
        """锁定竖屏后不再问（省时约定仍然成立）。"""
        fake = _FakePortrait(portrait=True)
        switch = cm.ChannelSwitch(fake)
        switch.expect("portrait")
        self.assertTrue(switch.use_portrait())
        self.assertEqual(fake.probes, 1)
        self.assertTrue(switch.use_portrait())
        self.assertEqual(fake.probes, 1, "锁定竖屏之后不该再问方向")
        self.assertEqual(switch.state, cm.ChannelSwitch.PORTRAIT)

    def test_expect_either_follows_the_real_direction(self):
        """按返回键之后方向不确定（回信息流=竖屏 / 关社区=横屏）⇒ 按真实方向锁定。

        ⚠️ 2026-11-24 00:02 实跑：返回键已经把社区关掉、窗口回到横屏，但开关还停在
        ``PENDING_PORTRAIT`` ⇒ 竖屏通道白等 20 秒，最后判「社区未真正打开」。
        """
        fake = _FakePortrait(portrait=False)
        switch = cm.ChannelSwitch(fake)
        switch.expect_either()
        self.assertFalse(switch.use_portrait())
        self.assertEqual(switch.state, cm.ChannelSwitch.LANDSCAPE)

        fake = _FakePortrait(portrait=True)
        switch = cm.ChannelSwitch(fake)
        switch.expect_either()
        self.assertTrue(switch.use_portrait())
        self.assertEqual(switch.state, cm.ChannelSwitch.PORTRAIT)

    def test_landscape_record_with_a_portrait_window_switches_back(self):
        """⚠️⚠️ 用户点 2 的正样：记录说横屏、**窗口实际已是竖屏** ⇒ 必须改走竖屏。

        实测错位：``switch.state=landscape`` 而 ``is_portrait()=True``
        ⇒ 继续按横屏取图 ⇒ ``RuntimeError: LDPlayer render size changed:
        1023x1820; expected 1920x1080`` ⇒ 失败收尾**把刚打开的社区关掉**。

        错位怎么来的：收尾把开关拨成「等横屏」，可人还在竖屏里；
        而 ``ChannelSwitch`` **只被那两次拨动更新**，从不核对现实。
        """
        fake = _FakePortrait(portrait=True)
        lines: list[str] = []
        switch = cm.ChannelSwitch(fake, log=lines.append)
        self.assertEqual(switch.state, cm.ChannelSwitch.LANDSCAPE)
        self.assertTrue(
            switch.use_portrait(),
            "窗口已经是竖屏了，还按横屏取图必然撞 render size changed",
        )
        self.assertEqual(
            switch.state,
            cm.ChannelSwitch.PENDING_PORTRAIT,
            "纠正后应进入「等竖屏」，下一帧锁上",
        )
        self.assertTrue(lines, "纠正必须出声：这是记录与现实脱节的唯一证据")
        self.assertIn("实际已是竖屏", lines[0])

    def test_a_landscape_record_with_a_landscape_window_stays_quiet(self):
        """窗口**确实**是横屏 ⇒ 老老实实走横屏，且**不啰嗦**（没有纠正就不出声）。"""
        fake = _FakePortrait(portrait=False)
        lines: list[str] = []
        switch = cm.ChannelSwitch(fake, log=lines.append)
        self.assertFalse(switch.use_portrait())
        self.assertEqual(switch.state, cm.ChannelSwitch.LANDSCAPE)
        self.assertEqual(lines, [], "没有错位就不该有纠正日志")

    def test_locks_after_the_screen_turned(self):
        fake = _FakePortrait(portrait=True)
        switch = cm.ChannelSwitch(fake)
        switch.expect("portrait")
        self.assertTrue(switch.use_portrait())
        self.assertEqual(fake.probes, 1)
        self.assertTrue(switch.use_portrait())
        self.assertEqual(fake.probes, 1, "锁定之后不该再问方向")
        self.assertEqual(switch.state, cm.ChannelSwitch.PORTRAIT)

    def test_keeps_using_the_portrait_channel_until_the_screen_really_turns_back(self):
        """转屏动画期间**不能**回横屏：那会儿横屏取图会因为渲染尺寸在变而报错。"""
        fake = _FakePortrait(portrait=True)
        switch = cm.ChannelSwitch(fake)
        switch.expect("landscape")
        self.assertTrue(switch.use_portrait(), "还没转回来，仍该走竖屏通道")
        fake.portrait = False
        self.assertFalse(switch.use_portrait())
        self.assertEqual(switch.state, cm.ChannelSwitch.LANDSCAPE)

    def test_demote_sends_us_back_to_landscape(self):
        fake = _FakePortrait(portrait=False)
        switch = cm.ChannelSwitch(fake)
        switch.expect("portrait")
        self.assertTrue(switch.use_portrait())
        switch.demote_to_landscape()
        self.assertFalse(switch.use_portrait())


class DualChannelTests(unittest.TestCase):
    """把竖屏通道接进 Runtime 的那一层。"""

    def make_runtime(self, *, dry_run: bool = False):
        calls: list[str] = []

        def capture() -> np.ndarray:
            calls.append("landscape-capture")
            return np.full((1132, 1982, 3), 3, np.uint8)

        def click(point) -> None:
            calls.append(f"landscape-click{point}")

        runtime = Runtime(
            capture=capture, click=click, dry_run=dry_run, emit=lambda _: None
        )
        runtime._swipe = lambda start, end, ms: calls.append("landscape-swipe")
        runtime._back = lambda: calls.append("landscape-back")
        return runtime, calls

    def test_landscape_segment_forwards_to_the_window_chain(self):
        """横屏段（窗口**确实**是横屏）⇒ 原样转发给窗口链路。

        ⚠️2026-10-07：替身必须给 ``portrait=False``。默认是 ``True``（竖屏），
        而 ``ChannelSwitch`` 现在会**核对真实方向**（用户点 2 的修复）——
        窗口真是竖屏时它就纠正成竖屏、不再走横屏，那是正确行为、不是这条要测的。
        """
        runtime, calls = self.make_runtime()
        cm.attach_dual_channel(runtime, _FakePortrait(portrait=False))
        runtime.capture()
        runtime.click((10, 20), "x")
        self.assertEqual(calls, ["landscape-capture", "landscape-click(10, 20)"])

    def test_portrait_segment_uses_the_adb_channel(self):
        runtime, calls = self.make_runtime()
        portrait = _FakePortrait(portrait=True)
        switch = cm.attach_dual_channel(runtime, portrait)
        switch.expect("portrait")
        frame = runtime.capture()
        self.assertIn("capture", portrait.calls)
        self.assertEqual(tuple(frame.shape[:2]), (1920, 1080))
        runtime.click((10, 20), "x")
        self.assertIn("click(10, 20)", portrait.calls)
        runtime.back("back")
        self.assertIn("back", portrait.calls)
        runtime.swipe((1, 2), (3, 4), 300, "s")
        self.assertIn("swipe(1, 2)->(3, 4)", portrait.calls)
        self.assertEqual(calls, [], "竖屏段不该再走窗口链路")

    def test_dry_run_never_touches_the_adb_channel(self):
        """干跑不碰 adb、也不该让模拟器转屏（干跑时连方向都不问）。"""
        runtime, calls = self.make_runtime(dry_run=True)
        portrait = _FakePortrait(portrait=True)
        switch = cm.attach_dual_channel(runtime, portrait)
        switch.expect("portrait")
        runtime.capture()
        self.assertEqual(portrait.calls, [])
        self.assertEqual(portrait.probes, 0)
        self.assertEqual(calls, ["landscape-capture"])

    def test_orientation_timeout_falls_back_to_landscape_and_says_so(self):
        """等转屏超时 ⇒ 那一下入口没点中：退回横屏重试，并在日志里说清楚。"""
        runtime, calls = self.make_runtime()
        portrait = _FakePortrait(portrait=False)
        portrait.capture_error = OrientationError("等竖屏超时（假的）")
        lines: list[str] = []
        runtime._emit = lines.append
        switch = cm.attach_dual_channel(runtime, portrait)
        switch.expect("portrait")
        frame = runtime.capture()
        self.assertEqual(tuple(frame.shape[:2]), (1132, 1982))
        self.assertEqual(switch.state, cm.ChannelSwitch.LANDSCAPE)
        self.assertTrue(any("退回横屏" in line for line in lines), lines)

    def test_wrong_canvas_size_also_falls_back_instead_of_crashing(self):
        """截图尺寸不对**且窗口确实还在横屏** ⇒ 退回横屏，不许崩掉整条路线。

        ⚠️ 2026-10-07 10:51 那次实跑崩溃的**原样复现**：
        ``portrait.capture()`` 在截图不是 1080x1920 时抛的是**裸
        ``RuntimeError``**，而 ``attach_dual_channel.capture`` 只 ``except
        OrientationError`` ⇒ 漏过 ⇒ 一路冒到主循环 ⇒ 整条路线崩掉。

        ⚠️⚠️ **窗口方向是这条的前置条件**（2026-10-07 第二次修）。
        这条测试原来写成 ``_FakePortrait(portrait=True)``（窗口**已是竖屏**）
        却断言「退回横屏」—— 那正是用户点 2 的病根：
        窗口已是竖屏时退回横屏 ⇒ 拿竖屏画面撞横屏模板 ⇒ 失败收尾**把刚打开的
        社区又关掉**。所以这里的替身必须是 ``portrait=False``：
        **只有窗口还在横屏**，「社区没打开、回去重点一次入口」才成立。
        窗口已是竖屏的那一支由下面两条测。
        """
        runtime, calls = self.make_runtime()
        portrait = _FakePortrait(portrait=False)
        # 旧行为：尺寸不对时抛的是裸 RuntimeError。
        portrait.capture_error = RuntimeError(
            "竖屏截图尺寸不对：1920x1080，应为 1080x1920；多半是模拟器方向又变了"
        )
        lines: list[str] = []
        runtime._emit = lines.append
        switch = cm.attach_dual_channel(runtime, portrait)
        switch.expect("portrait")
        frame = runtime.capture()  # 旧代码在这里就炸了
        self.assertEqual(
            tuple(frame.shape[:2]),
            (1132, 1982),
            "窗口还在横屏时该退回横屏取图，而不是把异常抛给主循环",
        )
        self.assertEqual(switch.state, cm.ChannelSwitch.LANDSCAPE)
        self.assertTrue(any("退回横屏" in line for line in lines), lines)

    def test_never_falls_back_to_landscape_once_the_window_is_already_portrait(self):
        """⚠️⚠️ 用户点 2 的正样：窗口**已是竖屏**时，取图失败**不许**退回横屏。

        12:45 实跑：12:45:02 点「游戏社区」→ 12:45:05 就
        「收尾=人还在社区竖屏页面里」⇒ 那一刻 ``is_portrait()`` 为真。
        旧代码无条件退回横屏 ⇒ ``RuntimeError: render size changed``
        ⇒ 失败收尾**把刚打开的社区关掉**（用户原话：「进入社区之后又会退回来」）。

        这条钉住「先问方向、再决定退不退」这个**判据本身**：
        - 不许调横屏取图（``calls`` 里不许出现 ``landscape-capture``）；
        - 不许把通道降级（否则后面每帧都拿竖屏画面撞横屏模板）。
        """
        runtime, calls = self.make_runtime()
        portrait = _FakePortrait(portrait=True)
        portrait.capture_error = OrientationError("截图尺寸不对（假的）")
        lines: list[str] = []
        runtime._emit = lines.append
        switch = cm.attach_dual_channel(runtime, portrait)
        switch.expect("portrait")
        with self.assertRaises(OrientationError):
            runtime.capture()
        self.assertEqual(
            calls,
            [],
            "窗口已是竖屏时退回横屏取图，会拿竖屏画面撞横屏模板并触发失败收尾",
        )
        self.assertNotEqual(
            switch.state,
            cm.ChannelSwitch.LANDSCAPE,
            "不许把通道降级成横屏：窗口真的是竖屏",
        )
        self.assertTrue(
            any("不退回横屏" in line for line in lines),
            f"必须说清为什么不退回：{lines}",
        )

    def test_stays_portrait_and_succeeds_when_the_canvas_settles_on_the_retry(self):
        """窗口已竖 + 第一次画幅没跟上 ⇒ **留在竖屏再取一帧**，取到就正常用。

        这是上一条的正向一半：新逻辑不是「反正会抛」，而是先留在竖屏重试一次
        （``core/portrait.py`` 内部已有有界等待），多数情况下这一帧就成了。
        """
        runtime, calls = self.make_runtime()
        portrait = _FakePortrait(portrait=True)
        portrait.capture_error = OrientationError("画幅还没跟上（假的）")
        portrait.capture_failures_left = 1
        lines: list[str] = []
        runtime._emit = lines.append
        switch = cm.attach_dual_channel(runtime, portrait)
        switch.expect("portrait")
        frame = runtime.capture()
        self.assertEqual(
            tuple(frame.shape[:2]),
            (1920, 1080),
            "留在竖屏重试后应当拿到竖屏帧",
        )
        self.assertEqual(calls, [], "全程都不该碰横屏取图")
        self.assertEqual(switch.state, cm.ChannelSwitch.PORTRAIT)

    def test_portrait_capture_reports_a_wrong_size_as_an_orientation_error(self):
        """``core.portrait`` 那一支**必须**抛 ``OrientationError``。

        ⚠️ 为什么单独钉这一条：上面那条用替身模拟「抛什么」，而这一条盯住
        **真的那一行代码**。两层都写错时（例如有人为了「更通用」把它改回
        ``RuntimeError``），上面那条会绿、这一条会红 —— 两层都要有。
        """
        import inspect

        from auto_game_unified.core import portrait as portrait_module

        source = inspect.getsource(portrait_module.PortraitChannel.capture)
        self.assertIn(
            "OrientationError",
            source,
            "PortraitChannel.capture() 在截图尺寸不对时必须抛 OrientationError，"
            "否则上层「等不到转屏就退回横屏」的兜底接不到（2026-10-07 实跑崩溃）",
        )

    def test_refuses_to_attach_when_the_runtime_shape_changed(self):
        """通道属性被改名 ⇒ **开跑前**当场报错，不许静默失效。"""
        runtime, _ = self.make_runtime()
        del runtime._back
        with self.assertRaises(RuntimeError) as ctx:
            cm.attach_dual_channel(runtime, _FakePortrait())
        self.assertIn("_back", str(ctx.exception))


class CommunityRunnerTests(unittest.TestCase):
    """Runner 的接线：契约开关、超时覆盖、方向预期、心跳。"""

    @classmethod
    def setUpClass(cls):
        cls.templates, cls.glyphs = cm.build_screen_reader(TEMPLATES)

    def make_runner(self, *, dry_run: bool = False, portrait=None):
        runtime = Runtime(
            capture=lambda: np.zeros((1132, 1982, 3), np.uint8),
            click=lambda point: None,
            dry_run=dry_run,
            emit=lambda _: None,
        )
        machine = cm.CommunityStateMachine(self.templates, self.glyphs)
        return cm.CommunityRunner(machine, runtime, portrait=portrait, sleep=lambda _: None)

    def test_the_web_dying_ends_the_pending_transition(self):
        """网页死掉时，把「等着的那个转场」判成**已结束**，否则补救动作会被主循环丢掉。

        ⚠️ 这是 2026-10-07 实跑抓到的形状，也是**旧下加拉活（退出去重进）压根没点出去**
        的原因：主循环对「已发出、还没验收的换页动作」有一条规矩 —— ``confirmed_page``
        既不是来源页也不是目标页时，**把状态机这一帧给出的动作丢掉**
        （``runner_base`` 里 `elif last_transition_action is not None` 那一段）。

        实跑日志 20:31:35 点「兑换」→ 20:32:00 连记 3 次「网络异常」，
        中间**一条 ``执行点击 动作=logout_community`` 都没有** —— 全被丢掉了。

        断言：pending 的动作在哪一种 ``confirmed_page`` 下会被判「结束」。
        """
        runner = self.make_runner(dry_run=True)
        pending = cm.CommunityAction(
            "goto_tasks_via_exchange",
            (438, 538),
            source_page="feed_home",
            target_pages=("exchange_center", "exchange_empty"),
        )
        refresh = cm.CommunityAction(
            "refresh_community_page",
            cm.NETWORK_PULL_START,
            swipe_end=cm.NETWORK_PULL_END,
            source_page="network_error",
            in_page_evidence="「网络连接异常，下拉刷新」这一页消失",
        )
        # 网页死了 ⇒ 结束（这才是本条要保的）
        self.assertTrue(runner._transition_completed(pending, refresh, "network_error"))
        # 目标真的到了 ⇒ 照旧结束
        self.assertTrue(runner._transition_completed(pending, refresh, "exchange_center"))
        # 中途认出的别的页 ⇒ **不许**当成结束（老规矩，别为了社区这条路线放宽）
        self.assertFalse(runner._transition_completed(pending, refresh, "tasks_page"))
        self.assertFalse(runner._transition_completed(pending, refresh, "unknown"))

    def test_the_transition_abort_logs_why_it_was_abandoned(self):
        """那行 `完成=... 目标页面=network_error` 会被误读成「本步做成了」，必须补一句说明。"""
        runner = self.make_runner(dry_run=True)
        refresh = cm.CommunityAction(
            "refresh_community_page",
            cm.NETWORK_PULL_START,
            swipe_end=cm.NETWORK_PULL_END,
            source_page="network_error",
            in_page_evidence="「网络连接异常，下拉刷新」这一页消失",
        )
        detail = runner._transition_success_detail(None, refresh)
        self.assertIn("网络连接异常", detail)

    def test_the_image_viewer_ends_the_pending_transition_too(self):
        """图片查看器盖上来时，同样要把「等着的那个转场」判成已结束。

        ⚠️ 这是 2026-10-08 两次实跑（18:58 / 19:10）的死锁：任务「浏览帖子」那一指
        点在帖子的图片上 ⇒ 图被放大成全屏查看器 ⇒ 状态机认出来了、也给出了
        ``dismiss_image_viewer``（按返回键），但主循环一看 ``confirmed_page`` 既不是
        来源页（``feed_home``）也不在目标集合里 ⇒ **把这一下丢掉** ⇒ 干等 150 秒，
        收尾时人还卡在查看器里，连社区都关不掉。

        旧写法只认 ``network_error``，查看器就漏在网里了 —— 所以这条用例存在的意义是
        「名单里每一个都得有」而不是「再补一个特例」。
        """
        runner = self.make_runner(dry_run=True)
        pending = cm.CommunityAction(
            "task_browse_1",
            cm.FEED_FIRST_POST,
            source_page="feed_home",
            target_pages=("post_detail", "signin_done", "network_error"),
        )
        dismiss = cm.CommunityAction(
            "dismiss_image_viewer",
            (540, 960),
            press_back=True,
            source_page="image_viewer",
            in_page_evidence="图片查看器消失（退回社区页面）",
        )
        # ⚠️ 这里**逐个写死**，不从 ``_GLOBAL_OVERLAY_PAGES`` 里遍历 ——
        # 遍历那个集合的话，名单被缩小（例如退回只认 network_error）时循环也跟着缩小，
        # 用例照样全绿：**拿被测常量当自己的输入**是护栏最容易犯的错。
        for page in ("image_viewer", "network_error", "signin_done"):
            with self.subTest(overlay=page):
                self.assertTrue(
                    runner._transition_completed(pending, dismiss, page),
                    f"{page} 盖上来时转场没被终止（收场动作会被主循环丢掉、干等到超时）",
                )
        # 别的页照旧不许放宽（老规矩：转场中途认出的杂页不当真）
        self.assertFalse(runner._transition_completed(pending, dismiss, "tasks_page"))
        self.assertFalse(runner._transition_completed(pending, dismiss, "unknown"))
        self.assertIn(
            "查看器", runner._transition_success_detail(None, dismiss)
        )

    def test_the_machine_uses_the_shared_page_judgement(self):
        """2026-10-08 曾绕开统一判页，导致新加的图片查看器判据进不了主循环。"""
        machine = cm.CommunityStateMachine(self.templates, self.glyphs)
        machine.state = cm.CommunityState.FEED
        screen = np.zeros((1920, 1080, 3), dtype=np.uint8)
        judgement = cp.PageJudgement("image_viewer", 1.0, ())

        with unittest.mock.patch.object(cp, "judge_page", return_value=judgement) as judge:
            action = machine.next_action(screen)

        judge.assert_called_once_with(screen, machine.templates)
        self.assertIs(machine.last_page, judgement)
        self.assertIsNotNone(action)
        self.assertEqual(action.name, "dismiss_image_viewer")
        self.assertTrue(action.press_back)

    def test_the_machine_sees_the_image_viewer(self):
        """真机那一刻（查看器）走的是 ``next_action``，所以**必须从这里也认得出**。

        只测 ``judge_page`` 是不够的 —— 生产路径是 ``next_action`` → ``observe``。
        """
        machine = cm.CommunityStateMachine(self.templates, self.glyphs)
        machine.state = cm.CommunityState.FEED
        action = machine.next_action(fixture("image_viewer_live_20261008"))
        self.assertIsNotNone(action, "认不出查看器（又回到 2026-10-08 那个死锁）")
        assert action is not None
        self.assertEqual(action.name, "dismiss_image_viewer")
        self.assertTrue(action.press_back, "查看器那一屏没有可点控件，只能按返回键")
        self.assertEqual(action.source_page, "image_viewer")
        # 出口只写页内证据、**不写 target_pages** —— 关掉之后落回哪一页并不固定
        self.assertFalse(getattr(action, "target_pages", ()))

    def test_the_image_viewer_is_dismissed_with_the_back_key(self):
        """``press_back`` 必须真的走返回键通道，而且**不许再补一次点击**。

        ⚠️ 少了那个 ``return``，后面会退化成「点在图片正中」—— 等于刚按完返回又去点
        那一屏，正好把要关的东西再打开。这里用假 runtime 记下发过什么。
        """
        runner = self.make_runner(dry_run=False)
        clicks: list[tuple[int, int]] = []
        backs: list[int] = []
        runner.runtime._click = lambda point: clicks.append(point)  # type: ignore[assignment]
        runner.runtime._back = lambda: backs.append(1)  # type: ignore[assignment]
        runner.machine.state = cm.CommunityState.FEED
        action = runner.machine.next_action(fixture("image_viewer_live_20261008"))
        self.assertIsNotNone(action)
        assert action is not None
        runner._perform_action(action)
        self.assertEqual(backs, [1], "返回键没发出去")
        self.assertEqual(clicks, [], f"返回键之后又点了 {clicks} —— 会把查看器再打开")
        self.assertEqual(runner.machine.state, cm.CommunityState.IMAGE_VIEWER)

    def test_every_overlay_page_has_a_way_out(self):
        """``_GLOBAL_OVERLAY_PAGES`` 名单里每一页都必须**真推得动**。

        ⚠️ 放行一个推不动的页，只是把死锁从主循环搬到状态机里 —— 更难看懂。
        所以这条拿**真机夹具**喂进 ``next_action``，要求每一页都能当场给出一发动作：
        ``image_viewer`` → 按返回键、``network_error`` → 下拉刷新、``signin_done`` → 点关闭。
        只断言「名单里有没有它」是不够的 —— 那只看打字，不看行为。
        """
        fixtures = {
            "image_viewer": "image_viewer_live_20261008",
            "network_error": "network_error_live_20261006",
            "signin_done": "signin_success_live_20261007",
        }
        # 名单与夹具表必须一一对上：名单里加人就得同时给证据，不许悄悄放行
        self.assertEqual(set(fixtures), set(cm.CommunityRunner._GLOBAL_OVERLAY_PAGES))
        for page, frame in fixtures.items():
            with self.subTest(overlay=page):
                machine = cm.CommunityStateMachine(self.templates, self.glyphs)
                machine.state = cm.CommunityState.FEED
                action = machine.next_action(fixture(frame))
                self.assertIsNotNone(
                    action, f"{page} 这一页状态机给不出任何动作 —— 放行它等于把死锁搬个家"
                )
                assert action is not None
                self.assertEqual(
                    action.source_page,
                    page,
                    f"收场动作不是在 {page} 这一页上发的，说明判页和收场对不上",
                )
                self.assertTrue(
                    action.name in cm.CommunityRunner._QUICK_ACTIONS,
                    f"{action.name} 不在快重试名单里：收场动作点完立刻能看出效果，"
                    "按默认 45 秒等纯属白等",
                )

    def test_it_declares_the_transition_contract(self):
        self.assertIs(cm.CommunityRunner._REQUIRE_TRANSITION_CONTRACT, True)

    def test_timeouts_cover_every_state(self):
        """漏一个状态，`_timeout_for` 会在实跑那一刻 KeyError —— 这是加载期就该发现的事。"""
        self.assertEqual(
            set(cm.CommunityRunner._TIMEOUT_SECONDS), set(cm.CommunityState)
        )

    def test_order_confirm_window_is_wider_than_the_measured_result_wait(self):
        """兑换结果实测最长约 40 秒；这一档给 45 秒的话，正常等待会被判成超时。"""
        self.assertGreater(
            cm.CommunityRunner._TIMEOUT_SECONDS[cm.CommunityState.ORDER_CONFIRM], 90
        )

    def test_entry_retry_window_is_longer_than_the_orientation_wait(self):
        """⚠️ 重试入口的间隔必须比「等转屏」更宽。

        竖屏通道默认要等满 20 秒才认输；间隔比它短就会在**转屏动画还没走完**时
        再点一次 —— 那时的横屏坐标已经不可信了。
        """
        from auto_game_unified.core.portrait import _DEFAULT_ORIENTATION_TIMEOUT

        runner = self.make_runner()
        self.assertGreater(
            runner._action_retry_seconds("enter_community"),
            _DEFAULT_ORIENTATION_TIMEOUT,
        )

    def test_quick_actions_do_not_wait_45_seconds(self):
        runner = self.make_runner()
        self.assertLess(runner._action_retry_seconds("ack_redeem_done"), 20)
        self.assertEqual(
            runner._action_retry_seconds("open_item"),
            cm.ModeRunnerBase._ACTION_RETRY_SECONDS,
        )

    def test_swipe_actions_get_a_window_short_enough_to_keep_going(self):
        """两个滑动动作的重试间隔必须**远短于**默认那 45 秒。

        ⚠️ 2026-10-09 实跑：``feed_scroll_back_for_exchange`` / ``task_like_reswipe``
        是「发一次手势 → 看画面动没动 → 再发」的循环。走默认 45 秒窗口的话，
        滑完一屏后要干等 45 秒才准再滑 ⇒ 三屏的预算全耗在等待里，日志里只有
        1 次「执行滑动」，结尾却报「往回滚了 3 屏」。

        阈值独立写死（10 秒 / 0.5 秒），**不拿 ``_SWIPE_RETRY_SECONDS`` 自己当尺子**。
        """
        runner = self.make_runner()
        for name in ("feed_scroll_back_for_exchange", "task_like_reswipe"):
            seconds = runner._action_retry_seconds(name)
            self.assertLess(
                seconds, 10, f"{name} 的重试间隔 {seconds} 秒太长，滚不完三屏"
            )
            self.assertGreater(
                seconds, 0.5, f"{name} 的重试间隔 {seconds} 秒太短，手势还没发完就重发"
            )

    def test_clicking_the_entry_and_exit_arms_the_switch(self):
        """进/出社区那几下点击要顺手把**通道方向预期**拨过去。

        ⚠️ ``leave_exchange`` 必须在内（2026-10-09 补）：兑换中心那颗 ✕ 真机实测
        **关的是整个社区**（点完 3 秒内窗口回 1920x1080）。漏了它，通道记录会一直
        停在竖屏 —— 19:58 那次实跑就是这么白等 20 秒「等待切换为竖屏」的：
        窗口明明已经横屏，代码却拿竖屏链路去取图。
        """
        runner = self.make_runner(dry_run=True)
        runner._switch = cm.ChannelSwitch(_FakePortrait())
        runner._after_action_click(cm.CommunityAction("enter_community", (1, 1)))
        self.assertEqual(runner._switch.state, cm.ChannelSwitch.PENDING_PORTRAIT)
        runner._after_action_click(cm.CommunityAction("close_community", (1, 1)))
        self.assertEqual(runner._switch.state, cm.ChannelSwitch.PENDING_LANDSCAPE)
        runner._switch.expect("portrait")
        runner._after_action_click(cm.CommunityAction("leave_exchange", (1, 1)))
        self.assertEqual(
            runner._switch.state,
            cm.ChannelSwitch.PENDING_LANDSCAPE,
            "从兑换中心退出社区那一下同样会转回横屏，方向预期必须跟着拨",
        )

    def test_dry_run_does_not_attach_the_adb_channel(self):
        runner = self.make_runner(dry_run=True)
        runner._attach_channels()
        self.assertIsNone(runner._switch)

    def test_closing_out_waits_for_the_screen_to_turn_back_before_handing_over(self):
        """收尾点完退出社区之后**必须等方向真的转回横屏**，才能交棒给「回首页」。

        ⚠️ 这是 2026-10-07 10:51 那次「异常也回家失败」的**直接原因**：
        旧代码点完 X 与两下返回键就 ``return``，方向转没转完不管 ⇒
        ``super()._close_out()`` 紧接着调 ``return_home`` 取图，那一刻窗口
        往往还在竖屏 ⇒ 横屏模板被喂竖屏画面 ⇒
        ``RuntimeError: 画面宽高比与模板基准不一致``。

        断言的是**顺序**（先点后等、等完才返回），不是「等了几秒」——
        那是实现细节，改秒数不该让这条红。
        """
        portrait = _FakePortrait(portrait=True)
        portrait.turns_while_waiting = True
        runner = self.make_runner(portrait=portrait)
        runner._switch = cm.ChannelSwitch(portrait)
        runner._leave_portrait_if_needed()
        self.assertIn(
            "wait_landscape",
            portrait.calls,
            f"收尾点完退出社区后没有等转回横屏：{portrait.calls}",
        )
        # 顺序：等必须排在最后一次点击之后。
        self.assertLess(
            max(i for i, c in enumerate(portrait.calls) if c.startswith("click")),
            portrait.calls.index("wait_landscape"),
        )
        self.assertFalse(portrait.portrait, "等完之后方向应当已经是横屏")

    def test_closing_out_says_so_when_the_screen_never_turns_back(self):
        """等不到转回横屏：**如实记一笔**，但**绝不抛异常**。

        ⚠️ 收尾抛异常会顶掉基类那步、还会改退出码 —— 而「模拟器没转回来」
        不该让一整条已经跑完的路线变成「故障」（项目规矩：收尾失败不改退出码）。
        """
        portrait = _FakePortrait(portrait=True)
        portrait.turns_while_waiting = False
        lines: list[str] = []
        runner = self.make_runner(portrait=portrait)
        runner._switch = cm.ChannelSwitch(portrait)
        runner.runtime._emit = lines.append
        runner._leave_portrait_if_needed()  # 不许抛
        self.assertTrue(
            any("仍在竖屏" in line for line in lines),
            f"等不到转回横屏却没有如实记一笔：{lines}",
        )

    def test_closing_out_does_nothing_when_the_screen_is_already_landscape(self):
        """已经是横屏 ⇒ 不点、不等（正常路径：状态机在横屏那帧才收工）。"""
        portrait = _FakePortrait(portrait=False)
        runner = self.make_runner(portrait=portrait)
        runner._switch = cm.ChannelSwitch(portrait)
        runner._leave_portrait_if_needed()
        self.assertEqual(portrait.calls, [])

    def test_closing_out_hands_the_landscape_record_to_the_next_step(self):
        """异常收尾把方向等回来了 ⇒ **通道记录也必须跟着回到横屏**。

        ⚠️ 2026-10-09 实跑日志：13:07:52「收尾=人还在社区竖屏页面里」，
        13:07:54「已退出社区且方向已转回横屏」—— 方向明明已经对了，
        13:08:18 却又冒出「竖屏通道 方向=等待切换为竖屏 … 超时」，白等 20 秒
        才由竖屏通道退回横屏。原因正是**方向回来了、记录没回来**：异常收尾时
        没人点过「退出社区」，没人把记录拨成 ``PENDING_LANDSCAPE``，
        它还停在 ``PENDING_PORTRAIT`` ⇒ 下一步回首页取图先等一次不可能的转屏。
        """
        portrait = _FakePortrait(portrait=True)
        portrait.turns_while_waiting = True
        runner = self.make_runner(portrait=portrait)
        switch = cm.ChannelSwitch(portrait)
        switch.expect("portrait")
        runner._switch = switch
        runner._leave_portrait_if_needed()
        self.assertEqual(
            switch.state,
            cm.ChannelSwitch.LANDSCAPE,
            "方向已转回横屏，通道记录却还停在竖屏，下一步取图会白等竖屏超时",
        )

    def test_closing_out_also_winds_the_record_back_when_already_landscape(self):
        """人已经不在竖屏里（进社区那一下没点成）⇒ 记录同样要拨回横屏。"""
        portrait = _FakePortrait(portrait=False)
        runner = self.make_runner(portrait=portrait)
        switch = cm.ChannelSwitch(portrait)
        switch.expect("portrait")
        runner._switch = switch
        runner._leave_portrait_if_needed()
        self.assertEqual(switch.state, cm.ChannelSwitch.LANDSCAPE)

    def test_closing_out_tries_the_other_close_buttons_when_the_first_one_misses(self):
        """收尾点第一颗 ⊗ 关不掉这一屏时，要**换下一颗试**，不能就此认输。

        ⚠️ 2026-10-09 真机量出来社区里有**三颗**同义的 ⊗，位置各不相同
        （信息流 (937,92) / 兑换中心 (989,123) / H5 死掉那屏 (1000,78)；
        外径 44/48/33 互不相等 ⇒ 是三颗不同的钮，不是同一颗挪了位置）。
        异常收尾时状态机可能停在**任意一页**，只点信息流那颗在别的页上等于点空 ⇒
        收尾关不掉 ⇒ 模拟器留在竖屏 ⇒ 紧接着回家报
        「画面宽高比与模板基准不一致」（10-07 / 10-08 连撞多次的就是这条链）。

        断言的是**换了一颗**（点了两次、两次的坐标不同），不是绕过第几颗的写法。
        """
        portrait = _FakePortrait(portrait=True)
        portrait.turns_while_waiting = True
        portrait.wait_failures_left = 1  # 第一颗点了没用（等满超时）
        runner = self.make_runner(portrait=portrait)
        runner._switch = cm.ChannelSwitch(portrait)
        runner._leave_portrait_if_needed()
        clicks = [c for c in portrait.calls if c.startswith("click")]
        self.assertEqual(
            len(clicks), 2, f"第一颗 ⊗ 没关掉就应当换下一颗：{portrait.calls}"
        )
        self.assertNotEqual(
            clicks[0], clicks[1], "换的必须是**另一颗** ⊗，不是把同一颗再点一遍"
        )
        self.assertFalse(portrait.portrait, "第二颗之后方向应当已经转回横屏")

    def test_closing_out_does_not_pretend_landscape_when_it_is_still_portrait(self):
        """等不到转回横屏 ⇒ 记录**不许**动，免得把「人还在竖屏」说成已经出来。"""
        portrait = _FakePortrait(portrait=True)
        portrait.turns_while_waiting = False
        runner = self.make_runner(portrait=portrait)
        switch = cm.ChannelSwitch(portrait)
        switch.expect("portrait")
        runner._switch = switch
        runner._leave_portrait_if_needed()
        self.assertEqual(switch.state, cm.ChannelSwitch.PENDING_PORTRAIT)
        self.assertTrue(portrait.portrait, "等不到的情况下不该把方向改掉")

    def test_it_refuses_a_non_emulator_landscape_channel(self):
        """PC 后端没有 adb。不拦的后果是**静默点错客户端**（去找雷电窗口）。"""

        class _NotTheEmulator:
            def capture(self):
                return np.zeros((1080, 1920, 3), np.uint8)

        other = _NotTheEmulator()
        runtime = Runtime(
            capture=other.capture,
            click=lambda point: None,
            emit=lambda _: None,
        )
        machine = cm.CommunityStateMachine(self.templates, self.glyphs)
        runner = cm.CommunityRunner(machine, runtime, sleep=lambda _: None)
        with self.assertRaises(RuntimeError) as ctx:
            runner._attach_channels()
        self.assertIn("模拟器后端", str(ctx.exception))

    def test_a_swipe_step_is_sent_through_the_swipe_channel_not_as_a_click(self):
        """脚本里的**滑动步**：不许被当成「在起点点一下」。

        ⚠️ 2026-10-07 实跑：主循环只会 ``runtime.click`` ⇒ 滑动变成「在信息流中部
        点一下」⇒ **点开一张帖子** ⇒ 下一步要求 ``feed_home`` 对不上 ⇒ 任务
        三遍机会全废。修法是 Runner 认 ``swipe_end`` 换发 ``runtime.swipe``。
        这条钉的是「脚本 → 动作 → 真的走滑动通道」整条链，不是只看动作字段。

        ⚠️ 2026-10-11：载体从「点赞」换成「浏览」（点赞已摘出生产清单）。
        浏览脚本第 3 步是 ``feed_home`` 上的一次滑动（终点 ``FEED_TASK_SCROLL_END``），
        与点赞原来用的那条滑动是同一条常量 —— 换成浏览后，这条护栏**盯的是
        真在生产跑的路径**，比原来更有意义。
        """
        clicks: list = []
        swipes: list = []
        runtime = Runtime(
            capture=lambda: np.zeros((1132, 1982, 3), np.uint8),
            click=clicks.append,
            emit=lambda _: None,
        )
        runtime._swipe = lambda start, end, ms: swipes.append((start, end, ms))
        machine = cm.CommunityStateMachine(self.templates, self.glyphs)
        runner = cm.CommunityRunner(machine, runtime, sleep=lambda _: None)
        machine.active_task = "browse"
        # 摆到浏览脚本里那一步「在信息流往下滑，把下一篇带上来」。
        swipe_index = next(
            index
            for index, step in enumerate(cm.TASK_SCRIPT["browse"])
            if step.end == cm.FEED_TASK_SCROLL_END
        )
        machine.task_step = swipe_index
        action = machine._drive_task(
            fixture("feed_list_live_20261006"),
            cp.PageJudgement("feed_home", 1.0, ()),
        )
        self.assertEqual(action.swipe_end, cm.FEED_TASK_SCROLL_END, "滑动步没带终点")
        runner._perform_action(action)
        self.assertEqual(
            [
                (
                    cm.FEED_TASK_SCROLL_START,
                    cm.FEED_TASK_SCROLL_END,
                    cm.FEED_TASK_SCROLL_MS,
                )
            ],
            swipes,
            "滑动步没有走 runtime.swipe",
        )
        self.assertEqual([], clicks, "滑动步被当成点击发出去了")

    def test_a_plain_step_still_goes_out_as_a_click(self):
        """没有 ``swipe_end`` 的动作照旧是点击 —— 换发只对滑动那几步生效。"""
        clicks: list = []
        runtime = Runtime(
            capture=lambda: np.zeros((1132, 1982, 3), np.uint8),
            click=clicks.append,
            emit=lambda _: None,
        )
        runner = cm.CommunityRunner(
            cm.CommunityStateMachine(self.templates, self.glyphs),
            runtime,
            sleep=lambda _: None,
        )
        runner._perform_action(cm.CommunityAction("open_item", (250, 639)))
        self.assertEqual([(250, 639)], clicks)

    def test_capture_waits_out_a_rotation_instead_of_failing_the_route(self):
        """换向那一两秒取不到图 ⇒ **有界等待**，不是秒失败收尾。

        ⚠️ 主循环取图那一行在 ``try`` 之外 ⇒ 取图一抛，整条路线立刻失败收尾，
        把**刚打开的社区**又关掉（2026-10-07 一天 8 次、连诊断帧都没留下）。
        所以断言：前两帧抛方向错、第三帧好 ⇒ 正常拿到画面。
        """
        clock = _Clock()
        left = [2]

        def capture() -> np.ndarray:
            if left[0] > 0:
                left[0] -= 1
                raise OrientationError("画幅还没跟上（假的）")
            return np.full((1920, 1080, 3), 9, np.uint8)

        runtime = Runtime(
            capture=capture,
            click=lambda _: None,
            emit=lambda _: None,
            monotonic=clock.now,
        )
        runner = cm.CommunityRunner(
            cm.CommunityStateMachine(self.templates, self.glyphs),
            runtime,
            sleep=clock.sleep,
        )
        runner._switch = cm.ChannelSwitch(_FakePortrait(portrait=True))
        frame = runner._capture_frame()
        self.assertEqual((1920, 1080), tuple(frame.shape[:2]))
        self.assertEqual(0, left[0], "还有失败没恢复，取图却没走到成功那一帧")

    def test_capture_fails_only_after_the_settle_budget_is_spent(self):
        """等满 ``_CAPTURE_SETTLE_SECONDS`` 还不行才允许失败，且要**说清在等什么**。"""
        clock = _Clock()
        logs: list[str] = []

        def capture() -> np.ndarray:
            raise OrientationError("一直没跟上（假的）")

        runtime = Runtime(
            capture=capture,
            click=lambda _: None,
            emit=logs.append,
            monotonic=clock.now,
        )
        runner = cm.CommunityRunner(
            cm.CommunityStateMachine(self.templates, self.glyphs),
            runtime,
            sleep=clock.sleep,
        )
        runner._switch = cm.ChannelSwitch(_FakePortrait(portrait=True))
        with self.assertRaises(OrientationError):
            runner._capture_frame()
        self.assertGreaterEqual(
            clock.t, runner._CAPTURE_SETTLE_SECONDS, "没等满就判失败了"
        )
        self.assertTrue(any("等满" in line for line in logs), f"失败时没说清原因：{logs}")

    def test_capture_does_not_swallow_a_manual_stop(self):
        """用户按 P（``ManualStop``）**不许**被取图的兜底吞掉。

        全线统一口径：喊停就把控制权交回去，绝不在「停」的路径上继续等待 ——
        兜底只该接「方向类」异常（``OrientationError``），不能顺手把停止也接掉。
        """

        clock = _Clock()

        def capture() -> np.ndarray:
            raise ManualStop("用户按了停止")

        runtime = Runtime(
            capture=capture,
            click=lambda _: None,
            emit=lambda _: None,
            monotonic=clock.now,
        )
        runner = cm.CommunityRunner(
            cm.CommunityStateMachine(self.templates, self.glyphs),
            runtime,
            sleep=clock.sleep,
        )
        runner._switch = cm.ChannelSwitch(_FakePortrait(portrait=True))
        with self.assertRaises(ManualStop):
            runner._capture_frame()

    def test_the_run_loop_is_delegated_to_the_base_class(self):
        """覆写 run() 只为了装配通道；主循环必须委托回基类。

        自己写循环会同时丢掉「收尾回首页」与「结论门槛」——
        `finish_home` 与 `modes` 两处的加载期自查就是拦这个的。
        """
        import inspect

        source = inspect.getsource(cm.CommunityRunner.run)
        self.assertIn("super().run(", source)
        modifiers = inspect.getsource(cm.CommunityRunner._stable_next_action)
        self.assertIn("super()._stable_next_action", modifiers)


class _ExhaustedAfterFirstLook:
    """社区状态机替身：**第一次观察之后**就报「兑换积分不够」。

    形状照着 ``ModeRunnerBase`` 的鸭子类型造（主循环只要 ``state`` /
    ``completed_cycles`` / ``preview`` / ``next_action``）。

    ⚠️ 为什么从**第二次**开始抛：``preview`` 抛出的终止性结论要过**结论门槛**
    （``runner_base._stable_next_action``：连续两帧一致才采信），第一次只会被记成
    「结论待确认」并返回 ``NOT_STABLE``。只抛一次的话主循环永远走不到收尾那一段，
    这条测试就变成了「跑不到的分支」—— 看着绿，其实什么都没验。
    """

    def __init__(self) -> None:
        self.state = cm.CommunityState.FEED
        self.completed_cycles = 0
        self._confirmed_page = ""
        self.preview_calls = 0

    def preview(self, screen):
        self.preview_calls += 1
        if self.preview_calls > 1:
            raise cm.RedeemBudgetExhausted("测试：兑换积分不够了")
        return None, (self.state, self.completed_cycles)

    def next_action(self, screen):
        return None


class CommunityEndpointMustBeHomeTests(unittest.TestCase):
    """终点契约：社区这条路跑完**必须停在大厅**（用户 2026-10-09 明确补充）。

    原话：「这条路线它的终点有点特殊，它一定要回到首页，因为不然的话，它很多按键
    都没有掉了」—— 社区走完停的是**横屏的网页活动列表**（H5），大厅那套按钮一个都
    不在；收尾那一棒没接上，整条路线照样报「成功」，人却留在网页上，下一个任务接不上。

    ⚠️ 与 ``CommunityRunnerTests.test_the_run_loop_is_delegated_to_the_base_class``
    的分工：那条是**静态**读源码（覆写了 run 有没有委托回基类）；这里补的是**动态**
    那一半 —— 真跑一轮主循环，看退出口上「回家」那一棒有没有**真的被调到**。
    两者都不能省：静态能拦住「没委托」，拦不住「委托了但回家钩子没装 / 被跳过」。

    守两件，判据**独立写死、不读被测常量**：

    ① 这条路线不该躺在「不回首页」的豁免名单里；
    ② 真跑一轮到「积分不够」（正常业务退出，退出码 2）：末棒**确实是回家**。
    """

    @classmethod
    def setUpClass(cls):
        cls.templates, cls.glyphs = cm.build_screen_reader(TEMPLATES)

    def test_the_route_is_not_exempt_from_going_home(self):
        """豁免名单里一旦出现社区，这条终点契约就没了 —— 断言是它的门栓。"""
        from auto_game_unified.games.epic7.finish_home import FINISH_HOME_EXEMPT

        self.assertNotIn(
            "community",
            FINISH_HOME_EXEMPT,
            "社区路线被划进了「不回首页」的豁免名单：它的终点契约就是大厅，不能豁免",
        )

    def test_a_finished_run_walks_all_the_way_home(self):
        """跑完一轮（按「积分不够」收）⇒ 收尾必须**走到回家这一棒**。

        ⚠️ 只断言「退出了社区」是不够的：退出社区只到网页活动列表，**那不是终点**。
        所以这里记的是 ``_finish_home``（通用回家流程）有没有被调到。
        """
        home_calls: list[str] = []

        def hook() -> Optional[str]:
            home_calls.append("finish_home")
            return None

        runtime = Runtime(
            capture=lambda: np.zeros((1132, 1982, 3), np.uint8),
            click=lambda point: None,
            emit=lambda text: None,
        )
        runner = cm.CommunityRunner(
            _ExhaustedAfterFirstLook(),
            runtime,
            portrait=_FakePortrait(portrait=False),
            sleep=lambda _: None,
        )
        runner._finish_home = hook

        completed = runner.run(max_cycles=3)

        self.assertEqual(0, completed)
        self.assertEqual(
            ["finish_home"],
            home_calls,
            "社区收尾没有走到「回家」这一棒 —— 只退了社区就收手，"
            "人会留在网页活动列表上（大厅那套按钮一个都不在）",
        )


if __name__ == "__main__":
    unittest.main()
