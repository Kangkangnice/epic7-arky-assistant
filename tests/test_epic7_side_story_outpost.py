"""支线据点状态与段落推进回归。

据点场景与普通段结束场景外观相同，依靠据点队伍页证据保持模式。
地狱级队伍也有次数气泡，因此 BOSS 段不得进入据点模式。
摩罗戈拉、哥布林依次推进，BOSS 完成后才收尾；地图气泡支持重建段落进度。
"""

from pathlib import Path
import unittest

import numpy as np

from auto_game_unified.games.epic7.side_story import (
    SideStoryCleared,
    build_side_story_machine,
)
from auto_game_unified.games.epic7.side_story import (
    _SEG_BOSS,
    _SEG_NORMAL,
    _SEG_OUTPOST_1,
    _SEG_OUTPOST_2,
)
from auto_game_unified.tests.fixture_images import read_rgb_fixture as _load


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "side_story"
def outpost_team() -> np.ndarray:
    # 哥布林据点队伍页（03_team_ready）：含「1/1 可完成1次。」白气泡 + 「战斗开始」。
    return _load(FIXTURES / "epic7_side_story" / "outpost_team.png")


def outpost_scene() -> np.ndarray:
    # 哥布林据点打完确认后的据点场景页（05_after_confirm）：离开/大厅/重新进行，无箭头。
    return _load(FIXTURES / "epic7_side_story" / "outpost_scene.png")


def normal_team() -> np.ndarray:
    # ① 普通主线队伍页（team.png）：「进行任务」，无「可完成1次」。
    return _load(FIXTURES / "epic7_side_story" / "team.png")


def map_page() -> np.ndarray:
    # 关卡地图（map.png）。
    return _load(FIXTURES / "epic7_side_story" / "map.png")


def map_one_outpost_done() -> np.ndarray:
    # 打完摩罗戈拉的地图（`map_default_view`）：只有一处「入场限制 0/1」。
    return _load(FIXTURES / "epic7_side_story" / "map_default_view.png")


def map_two_outposts_done() -> np.ndarray:
    # 两处据点都打完的地图（`map_no_cursor`）：两个「入场限制 0/1」。
    return _load(FIXTURES / "epic7_side_story" / "map_no_cursor.png")


def exhausted_prep() -> np.ndarray:
    # 「S.摩罗戈拉生长地」0/1 队伍准备页：含「可入场次数已全部耗尽。」
    return _load(FIXTURES / "epic7_side_story" / "exhausted_prep.png")


def results_page() -> np.ndarray:
    # 战斗结算确认页（results.png）：底部确认按钮。
    return _load(FIXTURES / "epic7_side_story" / "results.png")


class OutpostTests(unittest.TestCase):
    def test_outpost_team_detection_sets_mode(self):
        """据点队伍页命中 `outpost_team` ⇒ 置位 `_in_outpost`（副作用）。"""

        machine = build_side_story_machine(TEMPLATES)
        self.assertFalse(machine._in_outpost)

        handled, _action = machine._side_decision(outpost_team())

        # 队伍页本身交给主线处理（不归支线独有判据管），但模式位已置。
        self.assertFalse(handled)
        self.assertTrue(machine._in_outpost)

    def test_outpost_team_is_specific_to_outpost(self):
        """① 普通队伍页不得命中 `outpost_team`（否则①会被误判成据点）。"""

        machine = build_side_story_machine(TEMPLATES)
        self.assertIsNone(machine._locate(normal_team(), "outpost_team"))

    def test_outpost1_scene_clicks_leave_and_advances_segment(self):
        """据点①模式里，据点场景页点「离开」，段落推进到 `_SEG_OUTPOST_2`。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._in_outpost = True
        machine._segment = _SEG_OUTPOST_1

        action = machine.next_action(outpost_scene())

        self.assertIsNotNone(action)
        self.assertEqual("outpost_leave", action.name)
        self.assertEqual(_SEG_OUTPOST_2, machine._segment)
        self.assertTrue(machine._leaving)
        self.assertFalse(machine._final_leave)

    def test_outpost2_scene_clicks_leave_switches_to_boss(self):
        """哥布林场景页离开后推进至 BOSS，不提前收尾。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._in_outpost = True
        machine._segment = _SEG_OUTPOST_2

        action = machine.next_action(outpost_scene())

        self.assertIsNotNone(action)
        self.assertEqual("outpost_leave", action.name)
        self.assertTrue(machine._leaving)
        self.assertEqual(_SEG_BOSS, machine._segment)
        self.assertFalse(machine._final_leave)

    def test_outpost_scene_no_leave_without_mode(self):
        """**没有**据点模式时，据点场景页被当成①（箭头缺失→等待/收工逻辑），绝不误点「离开」。

        这正是状态制的意义：纯页面识别分不出据点场景页与①「打完」场景页，
        所以必须靠 `_in_outpost` 门控，不能让 `outpost_leave` 在①上乱触发。
        ① 在「无箭头场景页」上的行为是返回 None（累计缺失帧，凑满门槛才接力），
        关键是它**绝不**返回 ``"outpost_leave"``。
        """

        machine = build_side_story_machine(TEMPLATES)
        self.assertFalse(machine._in_outpost)

        action = machine.next_action(outpost_scene())

        self.assertIsNone(action)  # ① 的等待逻辑，不是「离开」
        self.assertFalse(machine._leaving)
        self.assertFalse(machine._final_leave)
        self.assertFalse(machine._in_outpost)

    def test_outpost2_leave_then_map_navigates_boss(self):
        """哥布林离开回地图后继续定位 BOSS 骷髅节点。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._in_outpost = True
        machine._segment = _SEG_OUTPOST_2
        machine.next_action(outpost_scene())  # 点「离开」，段落切 ④

        try:
            action = machine.next_action(map_page())
        except SideStoryCleared:
            self.fail("哥布林离开回地图不应收工（后面还有 BOSS）")
        self.assertIsNotNone(action)
        self.assertTrue(action.name.startswith(("pick_node_boss_node", "pan_map_")))

    def test_outpost1_leave_then_map_navigates_next_outpost(self):
        """据点①离开回地图 ⇒ 不收工，导航去下一个据点（连打链路核心语义）。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._in_outpost = True
        machine._segment = _SEG_OUTPOST_1
        machine.next_action(outpost_scene())  # 点「离开」，段落已切 ③哥布林

        # 回到地图：段落是 _SEG_OUTPOST_2 ⇒ 应去找哥布林节点，而不是收工。
        # map.png 这张夹具里找不到目标节点 ⇒ 走有界平移扫寻（也不收工）。
        try:
            action = machine.next_action(map_page())
        except SideStoryCleared:
            self.fail("据点①离开回地图不应触发收工")
        self.assertIsNotNone(action)
        self.assertTrue(action.name.startswith(("pick_node_goblin_node", "pan_map_")))

    def test_normal_map_resets_outpost_mode_without_terminating(self):
        """正常地图页（未离开）重置 `_in_outpost`、不收工。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._in_outpost = True
        machine._final_leave = False

        # 不应抛收工；模式位应被重置。
        try:
            machine.next_action(map_page())
        except SideStoryCleared:
            self.fail("正常地图页不应触发收工")
        self.assertFalse(machine._in_outpost)

    def test_boss_segment_never_enters_outpost_mode(self):
        """BOSS 地狱级的次数气泡不得置据点模式。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS

        machine.next_action(outpost_team())

        self.assertFalse(machine._in_outpost)

    def test_results_confirm_accepts_side_scene_pages(self):
        """结算确认必须包含据点、地狱级及难度场景三个合法出口。"""

        machine = build_side_story_machine(TEMPLATES)

        action = machine.next_action(results_page())

        self.assertIsNotNone(action)
        self.assertEqual("results_confirm", action.name)
        self.assertIn("据点场景页", action.target_pages)
        self.assertIn("地狱级场景页", action.target_pages)
        # 难度场景页同样是合法结算出口。
        self.assertIn("难度场景页", action.target_pages)
        # 助手选择不是合法结算出口。
        self.assertNotIn("助手选择", action.target_pages)


class SegmentLedgerTests(unittest.TestCase):
    """据点段落由地图 0/1 气泡重建；上下文未知时退场后重新确认。"""

    def test_map_bubbles_tell_which_segment_is_next(self):
        machine = build_side_story_machine(TEMPLATES)

        # 0 个 0/1 ⇒ 还没动过 ⇒ 先打摩罗戈拉
        self.assertEqual(_SEG_OUTPOST_1, machine._segment_from_map(map_page()))
        # 1 个 ⇒ 摩罗戈拉打完了 ⇒ 哥布林
        self.assertEqual(_SEG_OUTPOST_2, machine._segment_from_map(map_one_outpost_done()))
        # 2 个 ⇒ 两处都完了 ⇒ BOSS
        self.assertEqual(_SEG_BOSS, machine._segment_from_map(map_two_outposts_done()))

    def test_untrusted_ledger_does_not_guess_and_rebuilds_from_the_map(self):
        machine = build_side_story_machine(TEMPLATES)
        machine._in_outpost = True
        self.assertEqual(_SEG_NORMAL, machine._segment)

        action = machine.next_action(outpost_scene())

        # 不猜下一段：只点「离开」，并挂上「回地图重判」。
        self.assertEqual("outpost_leave", action.name)
        self.assertTrue(machine._recheck_segment)
        self.assertEqual(_SEG_NORMAL, machine._segment)

        # 回地图：第一帧先等画面画出来，第二帧按气泡重判 ⇒ 1 个气泡 = 哥布林。
        self.assertIsNone(machine.next_action(map_one_outpost_done()))
        machine.next_action(map_one_outpost_done())

        self.assertFalse(machine._recheck_segment)
        self.assertEqual(_SEG_OUTPOST_2, machine._segment)


class OutpostExhaustedTests(unittest.TestCase):
    """据点次数耗尽后退场并推进下一段，不提前结束整期。"""

    def test_outpost1_exhausted_backs_out_and_advances_to_outpost2(self):
        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_OUTPOST_1

        action = machine.next_action(exhausted_prep())

        self.assertIsNotNone(action)
        self.assertEqual("outpost_done_back", action.name)
        self.assertTrue(machine._outpost_done)
        self.assertFalse(machine._final_leave)

        # 「返回」直接落回地图：推进到据点②，且**不**收工。
        try:
            machine.next_action(map_page())
        except SideStoryCleared:
            self.fail("据点①次数用尽后退场回地图不应收工（会跳过据点②）")
        self.assertEqual(_SEG_OUTPOST_2, machine._segment)
        self.assertFalse(machine._final_leave)

    def test_outpost2_exhausted_backs_out_then_map_switches_to_boss(self):
        """哥布林次数耗尽退场后仍须推进 BOSS。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_OUTPOST_2

        action = machine.next_action(exhausted_prep())
        self.assertEqual("outpost_done_back", action.name)
        self.assertTrue(machine._outpost_done)

        try:
            machine.next_action(map_page())
        except SideStoryCleared:
            self.fail("哥布林用尽后退场回地图不应收工（后面还有 BOSS）")
        self.assertEqual(_SEG_BOSS, machine._segment)
        self.assertFalse(machine._final_leave)

    def test_outpost_scene_after_exhaustion_advances_only_once(self):
        """「返回」落回据点场景页时，段落只推进一次（否则据点②会被跳过）。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_OUTPOST_1
        machine._in_outpost = True
        machine.next_action(exhausted_prep())

        action = machine.next_action(outpost_scene())

        self.assertEqual("outpost_leave", action.name)
        self.assertEqual(_SEG_OUTPOST_2, machine._segment)
        self.assertFalse(machine._outpost_done)  # 场景页那条路已经消化掉退场标记

        try:
            machine.next_action(map_page())
        except SideStoryCleared:
            self.fail("据点①退场回地图不应收工")
        self.assertEqual(_SEG_OUTPOST_2, machine._segment)


if __name__ == "__main__":
    unittest.main()
