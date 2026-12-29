"""支线四段连打及段间转场回归。

普通关卡连续 _ARROW_MISS_LIMIT 帧未见箭头后离开，回地图先检查跨图门；
无门则进入摩罗戈拉、哥布林及 BOSS 阶梯。覆盖节点定位、有界平移、
移动稳定验收、难度选择、实际点击记账及最终退场。
"""

from pathlib import Path
import unittest

import numpy as np
import pytest

from auto_game_unified.games.epic7.side_story import (
    SideStoryCleared,
    SideStoryRunner,
    build_side_story_machine,
)
from auto_game_unified.games.epic7.side_story import (
    _ARROW_MISS_LIMIT,
    _PAN_LIMIT,
    _PAN_SAFE,
    _PAN_START,
    _PAN_SWEEPS,
    _SEG_BOSS,
    _SEG_NORMAL,
    _SEG_OUTPOST_1,
    _SEG_OUTPOST_2,
    _pan_endpoint,
)
from auto_game_unified.tests.fixture_images import read_rgb_fixture as _load


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "side_story"
def scene_without_arrow() -> np.ndarray:
    # ① 打完后的场景页：有「离开/大厅/重新进行」，无蓝箭头。
    return _load(FIXTURES / "epic7_side_story" / "scene_without_arrow.png")


def map_default_view() -> np.ndarray:
    # 默认视角地图：骷髅可见、摩罗戈拉为雾态，哥布林被顶栏挡住。
    return _load(FIXTURES / "epic7_side_story" / "map_default_view.png")


def map_none_done() -> np.ndarray:
    # 一处据点都没打过的地图（map.png）：没有任何「入场限制 0/1」气泡。
    return _load(FIXTURES / "epic7_side_story" / "map.png")


def map_boss_selected() -> np.ndarray:
    # 角色走到 BOSS 节点后的地图，骷髅及「准备战斗」可见。
    return _load(FIXTURES / "epic7_side_story" / "map_boss_selected.png")


def map_goblin_selected() -> np.ndarray:
    # 哥布林节点在视野内的地图，中心 (717,305)。
    return _load(FIXTURES / "epic7_side_story" / "map_goblin_selected.png")


def map_without_any_node() -> np.ndarray:
    # map.png 三个节点均不命中；map_default_view 哥布林分数0.856，不适用于无候选分支。
    return _load(FIXTURES / "epic7_side_story" / "map.png")


def boss_helper_page() -> np.ndarray:
    # 选择辅助英雄页：左下「变更」与右下「选择队伍」。
    return _load(FIXTURES / "epic7_side_story" / "boss_helper_page.png")


def boss_difficulty_list() -> np.ndarray:
    # 难度列表页：中级行、中下「变更」与右下「选择队伍」。
    return _load(FIXTURES / "epic7_side_story" / "boss_difficulty_list.png")


def exhausted_prep() -> np.ndarray:
    # 「可入场次数已全部耗尽。」队伍准备页（摩罗戈拉 0/1 同族页面）。
    return _load(FIXTURES / "epic7_side_story" / "exhausted_prep.png")


def boss_scene() -> np.ndarray:
    # BOSS 场景页（中级打完）：下一个难度 + 重新进行 + 离开/大厅。
    return _load(FIXTURES / "epic7_side_story_boss" / "boss_scene.png")


class _Runtime:
    """够 `SideStoryRunner` 构造用的最小替身。

    本文件只在**转场判定**这一层用它（`_transition_completed` 不碰 runtime），
    不跑主循环。未知弹窗观察器在构造时绑定 click；提供若被调用就失败的只读替身。
    """

    diagnostic_dir = None
    dry_run = False

    def now(self) -> float:
        return 0.0

    def click(self, point, action) -> None:
        raise AssertionError(f"read-only transition inspection must not dispatch input: {action} {point}")


class NormalToBossChainTests(unittest.TestCase):
    def test_normal_done_clicks_leave_and_switches_to_first_outpost(self):
        """普通段离开后先查跨图门，确认无门才推进至摩罗戈拉。"""

        machine = build_side_story_machine(TEMPLATES)
        action = None
        for _ in range(_ARROW_MISS_LIMIT):
            action = machine.next_action(scene_without_arrow())
        self.assertIsNotNone(action)
        self.assertEqual("scene_leave", action.name)
        self.assertTrue(machine._leaving)
        self.assertTrue(machine._pending_submap)
        self.assertEqual(_SEG_NORMAL, machine._segment)

        # 没有跨图传送门：先查两帧门，再按地图上的「入场限制 0/1」气泡判下一段
        # （`map` 一个气泡都没有 ⇒ ②摩罗戈拉）。
        for _ in range(4):
            machine.next_action(map_none_done())
        self.assertEqual(_SEG_OUTPOST_1, machine._segment)
        self.assertFalse(machine._pending_submap)

    def test_map_after_normal_done_picks_boss_node(self):
        """② 段地图：定位骷髅节点 → 点它，置 `_node_clicked`（等走路）。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS

        action = machine.next_action(map_default_view())

        self.assertIsNotNone(action)
        self.assertEqual("pick_node_boss_node", action.name)
        # 骷髅本体40×40模板的中心。
        self.assertEqual((1021, 534), action.point)
        self.assertTrue(machine._node_clicked)
        # 节点双击可留在地图或直接进入难度页，使用 advance_any。
        self.assertTrue(action.advance_any)
        self.assertEqual(("关卡地图",), action.target_pages)

    def test_node_click_waits_for_settle_then_clicks_prepare(self):
        """点了节点之后：画面未稳定绝不点「准备战斗」；连续稳定 2 帧后才点。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS
        machine.next_action(map_default_view())  # pick_node，_prev_screen 已存副本
        self.assertTrue(machine._node_clicked)

        # 同一帧再喂：diff=0 → streak=1，还差一帧，必须等待。
        self.assertIsNone(machine.next_action(map_default_view()))
        # 再喂一帧：streak=2 ⇒ 稳定 ⇒ 「准备战斗」常显可见 ⇒ 点它。
        action = machine.next_action(map_default_view())
        self.assertIsNotNone(action)
        self.assertEqual("enter_selected_node", action.name)
        self.assertFalse(machine._node_clicked)

    def test_difficulty_list_after_the_node_tap_takes_over_and_clears_the_walk(self):
        """双击后直接进入难度列表时，接管选档并清除节点移动等待标记。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS
        machine.next_action(map_default_view())
        self.assertTrue(machine._node_clicked)

        action = machine.next_action(boss_difficulty_list())

        self.assertIsNotNone(action)
        self.assertEqual("boss_pick_tier", action.name)
        self.assertEqual("选择难度", action.source_page)
        self.assertFalse(machine._node_clicked)

    def test_node_click_counts_as_done_on_either_landing(self):
        """节点双击的开放式验收接受已识别地图和难度页。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS
        pick = machine.next_action(map_default_view())
        runner = SideStoryRunner(
            machine, _Runtime(), sleep=lambda _: None, poll_seconds=0.0
        )

        # ① 站在节点上双击 ⇒ 游戏直接弹难度列表
        tier = machine.next_action(boss_difficulty_list())
        self.assertEqual("boss_pick_tier", tier.name)
        self.assertEqual("选择难度", machine._confirmed_page)
        self.assertTrue(
            runner._transition_completed(pick, tier, machine._confirmed_page)
        )

        # ② 离节点有距离 ⇒ 只瞬移，画面仍是关卡地图（这一步还没走完，但不是失败）
        self.assertTrue(runner._transition_completed(pick, None, "关卡地图"))

        # ③ 一页都认不出来 ⇒ 仍然不算完成（开放口径不等于不验收）
        self.assertFalse(runner._transition_completed(pick, None, ""))

    def test_actions_without_the_open_exit_still_use_their_target_list(self):
        """没开 `advance_any` 的动作，验收口径一个字都不变。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS
        machine.next_action(map_default_view())
        machine.next_action(map_default_view())  # 稳定 1 帧，还差一帧
        enter = machine.next_action(map_default_view())
        self.assertEqual("enter_selected_node", enter.name)
        self.assertFalse(enter.advance_any)

        runner = SideStoryRunner(
            machine, _Runtime(), sleep=lambda _: None, poll_seconds=0.0
        )
        self.assertFalse(runner._transition_completed(enter, None, "剧情播放"))
        self.assertTrue(runner._transition_completed(enter, None, "队伍准备"))

    def test_next_difficulty_lands_on_the_mainline_page_name(self):
        """推进难度后的助手页使用主线共享身份。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS
        action = machine.next_action(boss_scene())

        self.assertIsNotNone(action)
        self.assertEqual("next_difficulty", action.name)
        self.assertIn("助手选择", action.target_pages)
        self.assertNotIn("选择辅助英雄", action.target_pages)

        runner = SideStoryRunner(
            machine, _Runtime(), sleep=lambda _: None, poll_seconds=0.0
        )
        self.assertTrue(runner._transition_completed(action, None, "助手选择"))

    def test_the_self_invented_page_alias_never_comes_back(self):
        """来源和目标使用统一页面身份「助手选择」，不使用按钮文案代替。"""

        import ast

        tree = ast.parse(
            (ROOT / "games" / "epic7" / "side_story.py").read_text(encoding="utf-8")
        )
        offenders = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                if keyword.arg == "source_page" and isinstance(
                    keyword.value, ast.Constant
                ):
                    if keyword.value.value == "选择辅助英雄":
                        offenders.append("source_page")
                if keyword.arg == "target_pages" and isinstance(
                    keyword.value, ast.Tuple
                ):
                    for item in keyword.value.elts:
                        if (
                            isinstance(item, ast.Constant)
                            and item.value == "选择辅助英雄"
                        ):
                            offenders.append("target_pages")

        self.assertEqual([], offenders, "页面名要写主线的「助手选择」")

    def test_node_not_on_screen_pans_with_bounded_attempts(self):
        """哥布林节点不可见时有界平移扫寻；使用三个节点均未命中的地图帧。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_OUTPOST_2  # 找哥布林，map.png 上没有

        names = []
        first_point = None
        for _ in range(_PAN_LIMIT):
            action = machine.next_action(map_without_any_node())
            self.assertIsNotNone(action)
            self.assertTrue(action.name.startswith("pan_map_"), action.name)
            if first_point is None:
                first_point = action.point
            names.append(action.name)
        # 第一次平移 = 扫寻序列第 1 步（往下拖 340）：point = 起点 + 增量
        # （终点语义，由 Runner 的 _perform_action 换发成 swipe）。
        self.assertEqual((990, 848), first_point)
        # 超过上限 ⇒ 返回 None（原地等状态超时兜底，绝不瞎点）。
        self.assertIsNone(machine.next_action(map_without_any_node()))
        self.assertEqual(len(set(names)), _PAN_LIMIT)  # 每次动作名都不同，防重发

    def test_panned_map_picks_goblin_when_visible(self):
        """哥布林节点可见时直接选择该节点。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_OUTPOST_2

        action = machine.next_action(map_goblin_selected())

        self.assertIsNotNone(action)
        self.assertEqual("pick_node_goblin_node", action.name)
        self.assertEqual((717, 305), action.point)


class PanSweepGeometryTests(unittest.TestCase):
    """平移扫寻的每个终点须位于原图安全区。"""

    def test_every_pan_endpoint_stays_inside_the_canvas(self):
        for index, delta in enumerate(_PAN_SWEEPS, start=1):
            with self.subTest(step=index, delta=delta):
                x, y = _pan_endpoint(delta)
                self.assertGreaterEqual(x, _PAN_SAFE[0])
                self.assertGreaterEqual(y, _PAN_SAFE[1])
                self.assertLessEqual(x, _PAN_SAFE[2])
                self.assertLessEqual(y, _PAN_SAFE[3])

    def test_every_pan_actually_moves_the_view(self):
        # 位移为 0 的「拖动」是空操作，白耗一次有界重试。
        for index, delta in enumerate(_PAN_SWEEPS, start=1):
            with self.subTest(step=index, delta=delta):
                self.assertNotEqual(_PAN_START, _pan_endpoint(delta))

    def test_the_configured_increments_are_legal_without_clamping(self):
        # 夹取是兜底，不是许可证：配置本身就必须让终点落在安全区里。
        # 这一条对旧配置（(0, -680) / (0, 680)）会直接变红 —— 它才是真正的回归护栏；
        # 上面那条 `stays_inside` 只证明「就算写错也不会送出去」。
        for index, delta in enumerate(_PAN_SWEEPS, start=1):
            with self.subTest(step=index, delta=delta):
                raw = (_PAN_START[0] + delta[0], _PAN_START[1] + delta[1])
                self.assertEqual(raw, _pan_endpoint(delta))

    def test_out_of_map_increments_are_rejected_before_input(self):
        for delta in ((0, -680), (0, 680), (932, 0), (-990, 0)):
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                _pan_endpoint(delta)

    def test_sweep_preserves_each_physical_endpoint(self):
        self.assertEqual((990, 508), _PAN_START)
        self.assertEqual(
            [(990, 848), (990, 28), (1410, 508), (150, 508), (990, 988), (990, 168)],
            [_pan_endpoint(delta) for delta in _PAN_SWEEPS],
        )

    def test_the_sweep_is_symmetric_in_y(self):
        # 扫完一轮 y 方向回到原点（注释里承诺过）：净位移必须为 0，
        # 否则每轮扫寻都会把视角往上/下推一截，越扫越偏。
        self.assertEqual(0, sum(delta[1] for delta in _PAN_SWEEPS))


class BossExhaustedChainTests(unittest.TestCase):
    def test_boss_exhausted_clicks_back_instead_of_stop(self):
        """② 段「次数用尽」⇒ 点「返回」退场接③（**不再就地收工**）。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS

        action = machine.next_action(exhausted_prep())

        self.assertIsNotNone(action)
        self.assertEqual("boss_done_back", action.name)
        self.assertTrue(machine._boss_done)

    def test_boss_done_scene_clicks_leave_and_terminates(self):
        """BOSS 打满后离开地狱级场景页，置最终退场标记。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS
        machine._boss_advances = 3  # 已站上地狱级（档位序号 3）：⓪b 不再点「下一个难度」
        machine._boss_done = True

        action = machine.next_action(boss_scene())

        self.assertIsNotNone(action)
        self.assertEqual("boss_scene_leave", action.name)
        self.assertTrue(machine._final_leave)
        self.assertFalse(machine._boss_done)
        self.assertTrue(machine._leaving)

    def test_exhausted_outside_boss_segment_still_terminates(self):
        """普通段命中入场次数耗尽时走自然终点；本用例未设置据点或 BOSS 段。"""

        machine = build_side_story_machine(TEMPLATES)
        with pytest.raises(SideStoryCleared):
            machine.next_action(exhausted_prep())


class BossFirstEntryTests(unittest.TestCase):
    def test_helper_page_clicks_change(self):
        """BOSS 辅助页第一帧建立稳定基准，第二帧稳定后点变更。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS
        frame = boss_helper_page()

        # 稳定判定要连续 2 帧一致（第一帧只建基准）⇒ 前两帧不点，第三帧才点。
        self.assertIsNone(machine.next_action(frame))
        self.assertIsNone(machine.next_action(frame))

        action = machine.next_action(frame)

        self.assertIsNotNone(action)
        self.assertEqual("boss_open_difficulty", action.name)
        self.assertFalse(machine._boss_entered)

    def test_difficulty_list_clicks_the_unchecked_tier_then_confirm(self):
        """初级和中级已有绿勾的列表应选择上级，再选择队伍。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS

        pick = machine.next_action(boss_difficulty_list())
        self.assertIsNotNone(pick)
        self.assertEqual("boss_pick_tier", pick.name)
        self.assertIn("上级", pick.reason)
        self.assertTrue(machine._boss_row_clicked)

        confirm = machine.next_action(boss_difficulty_list())
        self.assertIsNotNone(confirm)
        self.assertEqual("boss_confirm_team", confirm.name)
        self.assertEqual((1682, 1018), confirm.point)
        self.assertEqual((1920, 1080), confirm.frame_size)
        self.assertEqual("选择难度", confirm.source_page)
        self.assertEqual(("队伍准备", "助手选择"), confirm.target_pages)
        self.assertFalse(confirm.starts_battle)
        self.assertTrue(machine._boss_entered)

    def test_no_check_at_all_means_judgement_broken(self):
        """四档绿勾均未识别时停手，不默认选择初级。"""

        machine = build_side_story_machine(TEMPLATES)
        screen = boss_difficulty_list().copy()
        bg = screen[248, 900].copy()  # 面板底色
        for y0 in (236, 453):        # 抹掉初级/中级那两颗勾
            screen[y0 - 8 : y0 + 40, 925:990] = bg

        self.assertIsNone(machine._first_unchecked_tier(screen))

    def test_helper_page_is_taken_over_without_segment_state(self):
        """BOSS 进场页证据成立时即接管并恢复段位，不依赖接力初值。"""

        machine = build_side_story_machine(TEMPLATES)
        self.assertNotEqual(_SEG_BOSS, machine._segment)  # 新机器默认是①段

        handled, _action = machine._side_decision(boss_helper_page())

        self.assertTrue(handled)
        self.assertEqual(_SEG_BOSS, machine._segment)  # 段位自愈


class LedgerHygieneTests(unittest.TestCase):
    def test_preview_does_not_mutate_ledger(self):
        """preview 只是观察：连打账本（段落/平移次数/稳定帧）必须原样还原。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_OUTPOST_2

        machine.preview(map_default_view())

        self.assertEqual(_SEG_OUTPOST_2, machine._segment)
        self.assertEqual(0, machine._pan_attempts)
        self.assertFalse(machine._node_clicked)
        self.assertIsNone(machine._prev_screen)

    def test_map_boss_selected_picks_boss_node_at_panned_position(self):
        """平移后的地图帧（骷髅在 (1221,742)）同样能定位，模板不依赖固定坐标。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS

        action = machine.next_action(map_boss_selected())

        self.assertIsNotNone(action)
        self.assertEqual("pick_node_boss_node", action.name)
        self.assertEqual((1221, 742), action.point)


class MapEntryWithoutCursorTests(unittest.TestCase):
    """普通地图无光标时使用准备战斗兜底；样本青色最大面积102低于150。"""

    def test_map_without_cursor_clicks_prepare_battle(self):
        machine = build_side_story_machine(TEMPLATES)
        screen = _load(FIXTURES / "epic7_side_story" / "map_no_cursor.png")

        self.assertIsNone(machine._cursor_point(screen))
        prep = machine._locate(screen, "prepare_battle_map")
        self.assertIsNotNone(prep)

        action = machine.next_action(screen)

        self.assertIsNotNone(action)
        self.assertEqual("pick_stage", action.name)
        self.assertEqual(prep.center, action.point)

    def test_map_with_cursor_still_prefers_the_cursor(self):
        """有光标的旧帧不能被「准备战斗」抢走（原路径零改动）。"""

        machine = build_side_story_machine(TEMPLATES)
        screen = _load(FIXTURES / "epic7_side_story" / "map.png")

        action = machine.next_action(screen)

        self.assertEqual("pick_stage", action.name)
        self.assertEqual((1180, 553), action.point)


if __name__ == "__main__":
    unittest.main()
