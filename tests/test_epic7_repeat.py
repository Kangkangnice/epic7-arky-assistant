from pathlib import Path
import unittest

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.battle_supervisor import AutoBattleState
from auto_game_unified.core.runtime import StaminaExhausted
from auto_game_unified.games.epic7.repeat import (
    RepeatState,
    RepeatStateMachine,
    build_repeat_templates,
)
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_repeat"
STORY_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_story"
ARENA_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "repeat"


def _read(path: Path):
    frame = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    frame_geometry.require_render_frame(frame)
    return frame


def fixture(name: str):
    return _read(FIXTURES / f"{name}.png")


def story_fixture(name: str):
    return _read(STORY_FIXTURES / f"{name}.png")


def arena_fixture(name: str):
    return _read(ARENA_FIXTURES / f"{name}.png")


class RepeatStateMachineTests(unittest.TestCase):
    def machine(self):
        return RepeatStateMachine(build_repeat_templates(TEMPLATES))

    def test_assistant_page_selects_the_team(self):
        """有辅助队伍的副本：第一页是「选择辅助英雄」，点右下「选择队伍」。"""
        machine = self.machine()

        action = machine.next_action(fixture("assistant"))

        self.assertEqual("select_team", action.name)
        self.assertEqual(RepeatState.TEAM, machine.state)

    def test_assistant_page_recovers_when_the_white_mask_misses_the_button(self):
        machine = self.machine()
        screen = fixture("assistant")
        button = screen[938:1058, 1380:1900]
        button[:] = cv2.GaussianBlur(button, (0, 0), 3.3)

        action = machine.next_action(screen)
        self.assertEqual("select_team", action.name)
        self.assertFalse(action.starts_battle)
        self.assertEqual(0, machine.completed_cycles)

        screen[107:196, 322:667] = 0
        with self.assertRaises(UnrecognizedScreen):
            machine.next_action(screen)

    def test_team_page_starts_the_battle(self):
        machine = self.machine()

        action = machine.next_action(fixture("team"))

        self.assertEqual("start_battle", action.name)
        self.assertEqual(RepeatState.BATTLE, machine.state)

    def test_team_page_recovers_when_the_white_mask_misses_the_start_button(self):
        machine = self.machine()
        screen = fixture("team")
        button = screen[938:1058, 1380:1900]
        button[:] = cv2.GaussianBlur(button, (0, 0), 3.3)

        action = machine.next_action(screen)
        self.assertEqual("start_battle", action.name)
        self.assertEqual((action.name, action.point), machine.observe_battle(screen, None).allowed_action)

    def test_pc_stamina_popup_is_handed_back_without_a_battle_action(self):
        machine = self.machine()
        screen = story_fixture("stamina_popup_pc_live_20261101")

        observation = machine.observe_battle(screen, None)
        self.assertTrue(observation.pre_battle_business_visible)
        self.assertIsNone(observation.allowed_action)

    def test_result_pages_are_consumed_in_order_and_count_one_cycle(self):
        machine = self.machine()

        actions = [
            machine.next_action(fixture("clear")),
            machine.next_action(fixture("results")),
            machine.next_action(fixture("replay")),
        ]

        self.assertEqual(
            ["dismiss_clear", "confirm_results", "replay"],
            [action.name for action in actions],
        )
        self.assertEqual(1, machine.completed_cycles)
        self.assertEqual(RepeatState.TEAM, machine.state)

    def test_persistent_replay_counts_only_one_cycle_until_another_battle(self):
        machine = self.machine()
        replay = fixture("replay")
        self.assertEqual("replay", machine.next_action(replay).name)
        self.assertEqual("replay", machine.next_action(replay).name)
        self.assertEqual(1, machine.completed_cycles)
        machine.next_action(fixture("battle"))
        machine.next_action(replay)
        self.assertEqual(2, machine.completed_cycles)

    def test_stamina_receipt_preview_does_not_spend_budget(self):
        machine = self.machine()
        popup = story_fixture("stamina_popup_after_start_live_20260815")
        machine.next_action(popup)
        machine.next_action(popup)
        for _ in range(2):
            machine.preview(fixture("team"))
        self.assertEqual(0, machine.stamina_budget.used)
        self.assertEqual(0, machine.stamina_replenished)
        machine.next_action(fixture("team"))
        self.assertEqual(1, machine.stamina_budget.used)
        self.assertEqual(1, machine.stamina_replenished)

    def test_main_story_clear_page_uses_the_shared_story_template(self):
        """主线 CLEAR 位置变体使用共享 story/clear.png 及主线搜索区。"""
        machine = self.machine()

        action = machine.next_action(fixture("main_story_clear"))

        self.assertEqual("dismiss_clear", action.name)
        self.assertEqual(RepeatState.RESULTS, machine.state)

    def test_the_two_clear_templates_do_not_cross_match(self):
        """两种 CLEAR 版式互不误命中：狗粮帧只认狗粮那张，主线帧只认主线那张。"""
        machine = self.machine()

        fodder_clear = fixture("clear")
        self.assertIsNotNone(machine._locate(fodder_clear, "clear"))
        self.assertIsNone(machine._locate(fodder_clear, "clear_story"))

        story_clear = fixture("main_story_clear")
        self.assertIsNotNone(machine._locate(story_clear, "clear_story"))
        self.assertIsNone(machine._locate(story_clear, "clear"))

    def test_main_story_replay_page_uses_the_repeat_template(self):
        """主线重开按钮更宽；本路线自己的模板在狗粮与主线两页都过阈。"""
        machine = self.machine()

        action = machine.next_action(fixture("main_story_replay"))

        self.assertEqual("replay", action.name)
        self.assertEqual(RepeatState.TEAM, machine.state)
        self.assertEqual(1, machine.completed_cycles)
        # 点固定原图落点（1791, 1046），不点模板命中中心（1830，贴右边界）。
        self.assertEqual((1791, 994), action.point)

    def test_next_difficulty_replay_page_is_recognised(self):
        """带「下一个难度」的重开页：PC 客户端把同一段文字栅格化在别的亚像素位置。

        认不出来时路线停在重开页直到 45 秒超时收尾 —— 2026-12-10 22:16 实跑就是这样结束的。
        """
        machine = self.machine()

        for name in (
            "replay_next_difficulty_pc_live_20261210",
            "replay_next_difficulty_animated_pc_live_20261210",
        ):
            with self.subTest(fixture=name):
                action = machine.next_action(fixture(name))

                self.assertEqual("replay", action.name)
                self.assertEqual(RepeatState.TEAM, machine.state)
                self.assertEqual(1, machine.completed_cycles)

    def test_replay_anchor_never_fires_on_other_pages(self):
        """文字兜底会抬分，负例必须逐张守：非重开页不许出现重开命中。"""
        machine = self.machine()

        for path in sorted(FIXTURES.glob("*.png")):
            if "replay" in path.stem:
                continue
            with self.subTest(fixture=path.stem):
                self.assertIsNone(machine._locate(fixture(path.stem), "replay"))

    def test_replay_page_wins_over_battle_scene_for_resume(self):
        """重开页残留战斗 UI 时优先判重开，不能误认局内。"""
        machine = self.machine()

        action = machine.next_action(fixture("replay"))

        self.assertEqual("replay", action.name)
        self.assertEqual(RepeatState.TEAM, machine.state)

    def test_battle_frame_hands_off_without_an_action(self):
        """停在战斗中启动：不发动作，状态落 BATTLE，由基类交给战斗监督。"""
        machine = self.machine()

        self.assertIsNone(machine.next_action(fixture("battle")))
        self.assertEqual(RepeatState.BATTLE, machine.state)

    def test_quick_battle_switch_never_counts_as_starting_the_battle(self):
        """照竞技场口径：快速战斗只切回普通模式，不算开战、不换状态。"""
        machine = self.machine()

        action = machine.next_action(
            arena_fixture("quick_battle_selected_live_20260826")
        )

        self.assertEqual("switch-to-normal-battle", action.name)
        self.assertFalse(action.starts_battle)
        self.assertEqual(RepeatState.TEAM, machine.state)

    def test_preview_does_not_commit_cycle_or_state(self):
        machine = self.machine()
        machine.state = RepeatState.REPLAY

        action, outcome = machine.preview(fixture("replay"))

        self.assertEqual("replay", action.name)
        self.assertEqual((RepeatState.TEAM, 1), outcome)
        self.assertEqual(RepeatState.REPLAY, machine.state)
        self.assertEqual(0, machine.completed_cycles)

    def test_unchanged_forward_page_repeats_the_same_action(self):
        machine = self.machine()

        select_team = [
            machine.next_action(fixture("assistant")).name,
            machine.next_action(fixture("assistant")).name,
        ]
        start_battle = [
            machine.next_action(fixture("team")).name,
            machine.next_action(fixture("team")).name,
        ]

        self.assertEqual(["select_team", "select_team"], select_team)
        self.assertEqual(["start_battle", "start_battle"], start_battle)

    def test_battle_observation_reuses_shared_auto_controls_and_result_anchor(self):
        machine = self.machine()

        battle = machine.observe_battle(fixture("battle"), None)
        clear = machine.observe_battle(fixture("clear"), fixture("battle"))

        self.assertEqual(AutoBattleState.AUTO, battle.auto_state)
        self.assertTrue(battle.battle_visible)
        self.assertFalse(battle.result_visible)
        self.assertTrue(clear.result_visible)

    def test_battle_supervisor_can_retry_start_and_handoff_stamina_popup(self):
        machine = self.machine()

        team = machine.observe_battle(fixture("team"), None)
        stamina = machine.observe_battle(
            story_fixture("stamina_popup_after_start_live_20260815"), None
        )

        self.assertTrue(team.pre_battle_visible)
        self.assertEqual(
            (
                "start_battle",
                machine._locate(fixture("team"), "battle_start").center,
            ),
            team.allowed_action,
        )
        self.assertTrue(stamina.pre_battle_business_visible)
        self.assertIsNone(stamina.allowed_action)

    def test_stamina_popup_only_selects_leaf_then_confirms(self):
        machine = self.machine()
        popup = story_fixture("stamina_popup_after_start_live_20260815")

        first = machine.next_action(popup)
        second = machine.next_action(popup)
        repeated = machine.next_action(popup)

        self.assertEqual("stamina_material", first.name)
        self.assertEqual("stamina_confirm", second.name)
        self.assertEqual("stamina_confirm", repeated.name)
        self.assertLess(first.point[0], 1000)
        self.assertGreater(second.point[0], 900)
        self.assertEqual(0, machine.stamina_replenished)

        machine.next_action(fixture("team"))

        self.assertEqual(1, machine.stamina_replenished)

    def test_missing_leaf_offer_is_resource_exhaustion_not_a_sky_stone_click(self):
        machine = self.machine()
        popup = story_fixture("stamina_popup_after_start_live_20260815").copy()
        popup[428:668, 450:950] = 0

        with self.assertRaises(StaminaExhausted):
            machine.next_action(popup)

    def test_the_two_buttons_do_not_cross_match(self):
        """同一开战前状态的选择队伍与开始战斗按钮必须互斥；标定本页 1.0000、另一按钮约 0.53，门槛 0.70，防止误开战。"""
        machine = self.machine()

        for page, own, other in (
            ("assistant", "select_team", "battle_start"),
            ("team", "battle_start", "select_team"),
        ):
            with self.subTest(page=page):
                screen = fixture(page)
                self.assertIsNotNone(machine._locate(screen, own))
                self.assertIsNone(machine._locate(screen, other))

    def test_template_directory_carries_no_pc_overlays(self):
        """PC 红线（0009 冻结）：本路线只吃共享模板，目录里不许出现 pc/ 覆盖图。

        旧的四跳重放测试随导航链一起撤销；这条守住它当年真正守的那件事。
        """
        self.assertEqual([], list(TEMPLATES.rglob("pc")))

    def test_black_and_wrong_stage_never_produce_an_action(self):
        machine = self.machine()
        black = np.zeros_like(fixture("team"))

        with self.assertRaises(RuntimeError):
            machine.next_action(black)
        with self.assertRaises(RuntimeError):
            machine.next_action(story_fixture("stage_battle_ready_updated"))


if __name__ == "__main__":
    unittest.main()
