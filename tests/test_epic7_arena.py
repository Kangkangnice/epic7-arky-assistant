from pathlib import Path
import unittest

import cv2
import numpy as np
from PIL import Image

from auto_game_unified.tests.arena_selected_observation import controlled_selected_screen
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.battle_supervisor import AutoBattleState
from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7.battle_controls import (
    BattleControls,
    observe_battle_controls,
)
from auto_game_unified.games.epic7.arena import (
    ArenaState,
    ArenaStateMachine,
    TicketExhausted,
    build_templates,
)
from auto_game_unified.games.epic7 import arena as arena_module
from auto_game_unified.games.epic7.evidence.arena import (
    WEEKLY_REWARD_DOT_MIN_PIXELS,
    WEEKLY_REWARD_DOT_REGION,
    weekly_reward_dot_pixels,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"
TEMPLATES = ROOT / "games" / "epic7" / "templates"
GLOBAL_TEMPLATES = TEMPLATES / "global"


def load_fixture(name: str) -> np.ndarray:
    image = np.asarray(Image.open(FIXTURES / f"{name}.png").convert("RGB"))
    frame_geometry.require_render_frame(image)
    return image


def make_all_failed_screen(machine: ArenaStateMachine) -> np.ndarray:
    screen = load_fixture("failed_first_opponent").copy()
    first_x, first_y, first_width, first_height = machine._OPPONENT_STATUS_REGIONS[0]
    failed = screen[
        first_y : first_y + first_height,
        first_x : first_x + first_width,
    ].copy()
    for region in machine._OPPONENT_STATUS_REGIONS[1:]:
        x, y, width, height = region
        screen[y : y + height, x : x + width] = cv2.resize(
            failed,
            (width, height),
        )
    return screen


class Epic7ArenaStateMachineTests(unittest.TestCase):
    def test_team_page_uses_the_emulator_baseline_threshold(self):
        """队伍准备页 battle_start 的阈值统一为 0.90；双端共享运行模板，不另设 PC 阈值。"""
        machine = ArenaStateMachine(build_templates(TEMPLATES))

        self.assertEqual(0.90, machine._THRESHOLDS["battle_start"])
        self.assertEqual(
            0.90,
            machine.templates.evidence.atom("battle_start").threshold,
        )

    def test_free_refresh_confirmation_requires_title_free_offer_and_button(self):
        screen = load_fixture("free_refresh_confirm_live_20260814")
        title = screen[283:363, 800:1140].copy()
        free_offer = screen[718:778, 970:1090].copy()
        confirm = screen[718:778, 1160:1300].copy()
        match = arena_module.find_free_refresh_confirm(
            screen, title, free_offer, confirm
        )

        self.assertIsNotNone(match)
        self.assertTrue(1160 <= match.center[0] <= 1300)
        self.assertTrue(718 <= match.center[1] <= 778)

        for region in (
            (800, 283, 340, 80),
            (970, 718, 120, 60),
            (1160, 718, 140, 60),
        ):
            without_anchor = screen.copy()
            x, y, width, height = region
            without_anchor[y : y + height, x : x + width] = 0
            self.assertIsNone(
                arena_module.find_free_refresh_confirm(
                    without_anchor, title, free_offer, confirm
                )
            )

    def test_machine_recognizes_live_free_refresh_confirmation(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        match = machine.free_refresh_confirm(
            load_fixture("free_refresh_confirm_live_20260814")
        )

        self.assertIsNotNone(match)
        self.assertTrue(1160 <= match.center[0] <= 1300)

    def test_gold_refresh_does_not_depend_on_quote_amount(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        screen = load_fixture("gold_refresh_confirm_live_20261207").copy()
        # 报价数字会随等级和次数变化；抹掉整块数字后仍必须认出金币刷新。
        screen[668:723, 980:1090] = 0

        match = machine.paid_refresh_confirm(screen)

        self.assertIsNotNone(match)
        self.assertTrue(1160 <= match.center[0] <= 1300)
        self.assertTrue(648 <= match.center[1] <= 778)

    def test_gold_refresh_rejects_free_offer_and_missing_confirm(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        gold_screen = load_fixture("gold_refresh_confirm_live_20261207").copy()
        without_confirm = gold_screen.copy()
        without_confirm[648:778, 1200:1280] = 0

        self.assertIsNone(machine.paid_refresh_confirm(without_confirm))
        self.assertIsNone(
            machine.paid_refresh_confirm(
                load_fixture("free_refresh_confirm_live_20260814")
            )
        )
        self.assertIsNone(
            machine.paid_refresh_confirm(
                load_fixture("free_refresh_confirm_pc_live_20261107")
            )
        )

    def test_failed_row_classifier_uses_background_color_only(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))

        failed = machine.opponent_availability(
            load_fixture("failed_first_opponent")
        )
        normal = machine.opponent_availability(load_fixture("weekly_reward_claimed_live_20261117"))

        self.assertEqual((False, True, True), failed)
        self.assertEqual((True, True, True), normal)

    def test_ambiguous_row_is_not_exposed_as_a_safe_opponent(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        screen = load_fixture("weekly_reward_claimed_live_20261117").copy()
        x, y, width, height = machine._OPPONENT_STATUS_REGIONS[1]
        failed_screen = load_fixture("failed_first_opponent")
        failed_x, failed_y, failed_width, failed_height = machine._OPPONENT_STATUS_REGIONS[0]
        failed = failed_screen[
            failed_y : failed_y + failed_height,
            failed_x : failed_x + failed_width,
        ]
        screen[y : y + height // 4, x : x + width] = cv2.resize(
            failed,
            (width, height // 4),
        )

        availability = machine.opponent_availability(screen)

        self.assertIsNone(availability[1])

    def test_failed_first_opponent_selects_from_the_other_two(self):
        choices = []
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            choose_opponent=lambda safe: choices.append(tuple(safe)) or safe[-1],
        )
        screen = load_fixture("failed_first_opponent")

        action = machine.next_action(screen)

        self.assertEqual("select-opponent", action.name)
        self.assertEqual((1, 2), choices[0])
        self.assertEqual(machine._opponent_point(screen, 2), action.point)
        self.assertEqual(ArenaState.LIST, machine.state)
        self.assertEqual(ArenaState.LIST, action.source_state)
        self.assertEqual((ArenaState.SELECTED,), action.target_states)

        machine.commit(action, ArenaState.SELECTED)

        self.assertEqual(ArenaState.SELECTED, machine.state)

    def test_challenge_state_is_committed_only_after_target_evidence(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            initial_state=ArenaState.SELECTED,
        )

        action = machine.next_action(controlled_selected_screen(self))

        self.assertEqual("challenge", action.name)
        self.assertEqual(ArenaState.SELECTED, machine.state)
        self.assertEqual(ArenaState.SELECTED, action.source_state)
        self.assertEqual((ArenaState.TEAM,), action.target_states)

        machine.commit(action, ArenaState.TEAM)

        self.assertEqual(ArenaState.TEAM, machine.state)

    def test_selected_state_retries_same_opponent_when_list_is_still_visible(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            initial_state=ArenaState.SELECTED,
            choose_opponent=lambda safe: self.fail("不应重新随机选择对手"),
        )
        machine._selected_opponent = 1
        screen = load_fixture("weekly_reward_claimed_live_20261117")

        action = machine.next_action(screen)

        self.assertEqual(ArenaState.LIST, machine.state)
        self.assertEqual("select-opponent", action.name)
        self.assertEqual(ArenaState.LIST, action.source_state)
        self.assertEqual(machine._opponent_point(screen, 1), action.point)

    def test_result_and_rank_actions_do_not_advance_without_commit(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            initial_state=ArenaState.RESULT,
        )

        result_action = machine.next_action(load_fixture("result_defeat_live_20260925"))

        self.assertEqual(ArenaState.RESULT, machine.state)
        self.assertEqual(
            (ArenaState.CONFIRMING, ArenaState.LIST),
            result_action.target_states,
        )

        machine.commit(result_action, ArenaState.CONFIRMING)
        rank_action = machine.next_action(load_fixture("rank_promotion_master"))

        self.assertEqual(ArenaState.CONFIRMING, machine.state)
        self.assertEqual(ArenaState.CONFIRMING, rank_action.source_state)
        self.assertEqual((ArenaState.LIST,), rank_action.target_states)

    def test_ticket_purchase_state_is_committed_only_after_team_returns(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            initial_state=ArenaState.BATTLE,
        )

        action = machine.next_action(
            load_fixture("friendship_ticket_offer_live_20260826")
        )

        self.assertEqual(ArenaState.BATTLE, machine.state)
        self.assertEqual(ArenaState.BATTLE, action.source_state)
        self.assertEqual((ArenaState.TEAM,), action.target_states)

        machine.commit(action, ArenaState.TEAM)

        self.assertEqual(ArenaState.TEAM, machine.state)

    def test_all_failed_opponents_trigger_refresh_without_advancing_state(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))

        action = machine.next_action(make_all_failed_screen(machine))

        self.assertEqual("refresh-opponents", action.name)
        self.assertEqual(ArenaState.LIST, machine.state)
        self.assertEqual(0, machine.completed_cycles)

    def test_selected_opponent_retry_uses_the_same_row(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            choose_opponent=lambda safe: safe[1],
        )
        screen = load_fixture("weekly_reward_claimed_live_20261117")
        first = machine.next_action(screen)

        retry = machine.next_action(screen)

        self.assertEqual("select-opponent", retry.name)
        self.assertEqual(first.point, retry.point)

    def test_challenge_commit_releases_the_row_for_the_next_cycle(self):
        choices = iter([0, 1])
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            choose_opponent=lambda safe: next(choices),
        )
        first = machine.next_action(load_fixture("weekly_reward_claimed_live_20261117"))
        machine.commit(first, ArenaState.SELECTED)
        challenge = machine.next_action(controlled_selected_screen(self))
        machine.commit(challenge, ArenaState.TEAM)
        machine.state = ArenaState.LIST

        second = machine.next_action(load_fixture("weekly_reward_claimed_live_20261117"))

        self.assertNotEqual(first.point, second.point)

    def test_confirmed_result_counts_once_before_refresh_decision(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            initial_state=ArenaState.CONFIRMING,
        )

        action = machine.next_action(make_all_failed_screen(machine))

        self.assertEqual("refresh-opponents", action.name)
        self.assertEqual(1, machine.completed_cycles)
        self.assertEqual(ArenaState.LIST, machine.state)

    def test_battle_adapter_maps_team_manual_and_result(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            initial_state=ArenaState.TEAM,
        )

        team = machine.observe_battle(load_fixture("normal_battle_ready_live_20260826"), None)
        manual = machine.observe_battle(load_fixture("battle_manual_stuck_live_20260814"), None)
        result = machine.observe_battle(load_fixture("result_defeat_live_20260925"), None)

        self.assertTrue(team.pre_battle_visible)
        self.assertEqual(AutoBattleState.MANUAL, manual.auto_state)
        self.assertIsNotNone(manual.auto_point)
        self.assertTrue(result.result_visible)

    def test_live_manual_battle_uses_controls_when_top_template_misses(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        screen = load_fixture("battle_manual_stuck_live_20260814")

        # Independent frozen original-frame match (both endpoints), not a missing glyph.
        match = machine._locate(screen, "auto_off")
        self.assertIsNotNone(match)
        self.assertEqual((1693, 41), match.center)
        self.assertAlmostEqual(0.9999256134033203, match.score, places=6)
        observation = machine.observe_battle(screen, None)
        self.assertTrue(observation.battle_visible)
        self.assertEqual(AutoBattleState.MANUAL, observation.auto_state)
        self.assertEqual(match.center, observation.auto_point)

        # Explicitly controlled missing-glyph case; the real source above remains untouched.
        masked = screen.copy()
        x, y, w, h = machine._REGIONS["auto_off"]
        masked[y:y+h, x:x+w] = 0
        np.testing.assert_array_equal(screen[888:1080, 1400:1920], masked[888:1080, 1400:1920])
        self.assertIsNone(machine._locate(masked, "auto_off"))
        self.assertIs(BattleControls.MANUAL_CONTROLS, observe_battle_controls(masked))
        fallback = machine.observe_battle(masked, None)
        self.assertTrue(fallback.battle_visible)
        self.assertEqual(AutoBattleState.MANUAL, fallback.auto_state)
        self.assertEqual((1690, 44), fallback.auto_point)

    def test_enemy_turn_auto_off_icon_alone_does_not_authorize_auto_toggle(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        screen = load_fixture("battle_auto_off_enemy_turn_live_20260826")

        observation = machine.observe_battle(screen, None)

        self.assertEqual(BattleControls.TRANSITION, observe_battle_controls(screen))
        self.assertFalse(observation.battle_visible)
        self.assertEqual(AutoBattleState.UNKNOWN, observation.auto_state)
        self.assertIsNone(observation.auto_point)

    def test_rank_promotion_requires_arrow_and_confirm_anchor(self):
        screen = load_fixture("rank_promotion_master")
        arrow = np.asarray(
            Image.open(GLOBAL_TEMPLATES / "arena_rank_promotion_arrow.png").convert(
                "RGB"
            )
        )
        confirm = np.asarray(Image.open(TEMPLATES / "rank_confirm.png").convert("RGB"))
        without_arrow = screen.copy()
        without_arrow[708:878, 850:1130] = 0
        without_confirm = screen.copy()
        without_confirm[878:1080, 700:1220] = 0

        self.assertIsNotNone(
            arena_module.find_rank_promotion_confirm(screen, arrow, confirm)
        )
        self.assertIsNone(
            arena_module.find_rank_promotion_confirm(without_arrow, arrow, confirm)
        )
        self.assertIsNone(
            arena_module.find_rank_promotion_confirm(without_confirm, arrow, confirm)
        )

    def test_latest_rank_promotion_is_acknowledged(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES), initial_state=ArenaState.CONFIRMING
        )

        action = machine.next_action(load_fixture("rank_promotion_master"))

        self.assertEqual("confirm-rank", action.name)

    def test_confirm_button_without_rank_arrow_is_rejected(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES), initial_state=ArenaState.CONFIRMING
        )
        screen = load_fixture("rank_promotion_master").copy()
        screen[708:878, 850:1130] = 0

        with self.assertRaisesRegex(RuntimeError, "结果确认后应回到对手列表"):
            machine.next_action(screen)

    def test_current_flow_with_controlled_selected_observation_has_only_expected_actions(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            choose_opponent=lambda safe: safe[0],
        )

        selected = controlled_selected_screen(self)
        observed = []
        for fixture_name, target in (
            ("weekly_reward_claimed_live_20261117", ArenaState.SELECTED),
            ("controlled-selected", ArenaState.TEAM),
            ("normal_battle_ready_live_20260826", ArenaState.BATTLE),
            ("battle_manual_stuck_live_20260814", ArenaState.RESULT),
            ("result_defeat_live_20260925", ArenaState.CONFIRMING),
            ("result_defeat_live_20260925", ArenaState.CONFIRMING),
        ):
            frame = selected if fixture_name == "controlled-selected" else load_fixture(fixture_name)
            action = machine.next_action(frame)
            observed.append(action)
            machine.commit(action, target)
        observed.append(machine.next_action(load_fixture("weekly_reward_claimed_live_20261117")))

        self.assertEqual(
            [
                "select-opponent",
                "challenge",
                "battle-start",
                "enable-auto",
                "confirm-result",
                "confirm-result",
                "select-opponent",
            ],
            [action.name for action in observed],
        )
        self.assertEqual((751, 357), observed[0].point)
        self.assertEqual((1748, 996), observed[-2].point)
        self.assertEqual(1, machine.completed_cycles)

    def test_unknown_image_is_rejected_before_any_click(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))

        with self.assertRaisesRegex(SceneEvidenceUnconfirmed, "原图竞技场未确认玩家对手列表，未发送输入"):
            machine.next_action(np.zeros((1080, 1920, 3), dtype=np.uint8))
        self.assertIs(ArenaState.LIST, machine.state)
        self.assertIsNone(machine._selected_opponent)
        self.assertEqual(0, machine.completed_cycles)

    def test_can_resume_from_a_confirmed_team_screen(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES), initial_state=ArenaState.TEAM)

        action = machine.next_action(load_fixture("normal_battle_ready_live_20260826"))

        self.assertEqual("battle-start", action.name)

    def test_rank_change_confirmation_is_acknowledged_before_returning_to_list(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES), initial_state=ArenaState.CONFIRMING)

        action = machine.next_action(load_fixture("rank_promotion_master"))
        follow_up = machine.next_action(load_fixture("weekly_reward_claimed_live_20261117"))

        self.assertEqual("confirm-rank", action.name)
        self.assertEqual("select-opponent", follow_up.name)
        self.assertEqual(1, machine.completed_cycles)

    def test_committed_selected_state_returns_to_list_on_regressed_list(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES), initial_state=ArenaState.SELECTED)

        action = machine.next_action(load_fixture("weekly_reward_claimed_live_20261117"))

        self.assertEqual(ArenaState.LIST, machine.state)
        self.assertEqual("select-opponent", action.name)

    def test_ticket_purchase_accepts_selected_friendship_offer(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES), initial_state=ArenaState.BATTLE)

        action = machine.next_action(load_fixture("friendship_ticket_offer_live_20260826"))

        self.assertEqual("purchase-friendship-ticket", action.name)
        self.assertIn(
            "资源=友情点 报价=100 获得旗帜=5 选择=左侧已确认",
            action.reason,
        )
        self.assertIn("报价匹配=", action.reason)
        self.assertIn("购买按钮匹配=", action.reason)

    def test_ticket_popup_suppresses_background_battle_start_action(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))

        observation = machine.observe_battle(
            load_fixture("friendship_ticket_offer_live_20260826"),
            None,
        )

        self.assertTrue(observation.pre_battle_business_visible)
        self.assertIsNone(observation.allowed_action)

    def test_ticket_purchase_does_not_depend_on_dynamic_friendship_balance(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES), initial_state=ArenaState.BATTLE)
        screen = load_fixture("friendship_ticket_offer_live_20260826").copy()
        screen[608:663, 620:920] = 0

        action = machine.next_action(screen)

        self.assertEqual("purchase-friendship-ticket", action.name)

    def test_independent_original_no_friendship_offer_is_prebattle_and_rejects_purchase(self):
        from auto_game_unified.core.matcher import matching_backend
        from auto_game_unified.games.epic7.template_paths import resolve_template_dir

        # Real original screenshot: friendship is on cooldown and the 30
        # sky-stone offer is selected. This consolidates the two equivalent
        # pre-battle and rejection contracts, verified on both backends.
        frame = load_fixture("ticket_exhausted_popup")
        for backend in ("emulator", "pc"):
            with self.subTest(backend=backend), matching_backend(backend):
                machine = ArenaStateMachine(
                    build_templates(resolve_template_dir(TEMPLATES, backend)),
                    initial_state=ArenaState.BATTLE,
                )
                observation = machine.observe_battle(frame, None)
                self.assertTrue(observation.pre_battle_business_visible)
                self.assertEqual(AutoBattleState.UNKNOWN, observation.auto_state)
                self.assertIsNone(observation.auto_point)
                with self.assertRaisesRegex(TicketExhausted, "旗帜已用尽：未识别到可购买的友情点报价"):
                    machine.next_action(frame)

    def test_ticket_purchase_rejects_missing_fixed_friendship_offer_evidence(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES), initial_state=ArenaState.BATTLE)
        screen = load_fixture("friendship_ticket_offer_live_20260826").copy()
        screen[456:608, 568:920] = 0

        with self.assertRaisesRegex(TicketExhausted, "未识别到可购买的友情点报价"):
            machine.next_action(screen)

    def test_ticket_purchase_rejects_missing_purchase_button_evidence(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES), initial_state=ArenaState.BATTLE)
        screen = load_fixture("friendship_ticket_offer_live_20260826").copy()
        screen[708:968, 900:1400] = 0

        with self.assertRaisesRegex(TicketExhausted, "已确认友情点报价，未识别到购买按钮"):
            machine.next_action(screen)

    def test_ticket_purchase_rejects_both_offer_and_button_evidence(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES), initial_state=ArenaState.BATTLE)
        screen = load_fixture("friendship_ticket_offer_live_20260826").copy()
        screen[456:608, 568:920] = 0
        screen[708:968, 900:1400] = 0

        with self.assertRaisesRegex(TicketExhausted, "未确认友情点报价，未识别到购买按钮"):
            machine.next_action(screen)


class Epic7ArenaWeeklyRewardTests(unittest.TestCase):
    """每周对战奖励存在红点时优先领取。"""

    def setUp(self):
        self.machine = ArenaStateMachine(build_templates(TEMPLATES))

    def test_red_dot_alone_separates_claimable_from_claimed(self):
        claimable = load_fixture("weekly_reward_claimable_live_20261117")
        claimed = load_fixture("weekly_reward_claimed_live_20261117")

        self.assertGreaterEqual(
            weekly_reward_dot_pixels(claimable), WEEKLY_REWARD_DOT_MIN_PIXELS
        )
        self.assertEqual(0, weekly_reward_dot_pixels(claimed))
        # 红点区域要盖住整颗红点（2026-11-18 前只盖到左半边 146 / 完整 241）。
        self.assertGreaterEqual(weekly_reward_dot_pixels(claimable), 240)

    def test_claim_point_lands_on_the_gem_not_on_the_counter_text(self):
        """每周奖励点击落点必须位于青蓝宝石图案内，不能落到次数文字或背景。反例落点 (245,644) 距宝石 74px；宝石蓝通道较红通道高 100 以上。"""
        screen = load_fixture("weekly_reward_claimable_live_20261117")
        x, y = self.machine.next_action(screen).point
        self.assertEqual((319, 657), (x, y))

        def blue_minus_red(point: tuple[int, int]) -> float:
            patch = screen[point[1] - 6 : point[1] + 6, point[0] - 6 : point[0] + 6]
            return float(patch[..., 2].mean() - patch[..., 0].mean())

        self.assertGreater(blue_minus_red((x, y)), 30)
        self.assertLess(blue_minus_red((245, 644)), 30)  # 旧失败点

    def test_claim_precedes_opponent_selection(self):
        action = self.machine.next_action(
            load_fixture("weekly_reward_claimable_live_20261117")
        )

        self.assertEqual("claim-weekly-reward", action.name)
        self.assertTrue(300 <= action.point[0] <= 340)
        self.assertTrue(628 <= action.point[1] <= 678)
        self.assertEqual(ArenaState.LIST, action.source_state)
        self.assertEqual((ArenaState.LIST,), action.target_states)
        self.assertFalse(self.machine.weekly_reward_checked)

    def test_claim_also_precedes_selection_when_regressing_from_selected(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES), initial_state=ArenaState.SELECTED
        )

        action = machine.next_action(
            load_fixture("weekly_reward_claimable_live_20261117")
        )

        self.assertEqual("claim-weekly-reward", action.name)
        self.assertEqual(ArenaState.LIST, machine.state)

    def test_claimed_reward_falls_through_to_normal_battle_flow(self):
        action = self.machine.next_action(
            load_fixture("weekly_reward_claimed_live_20261117")
        )

        self.assertEqual("select-opponent", action.name)
        self.assertEqual(ArenaState.LIST, action.source_state)

    def test_missing_red_dot_is_not_treated_as_claimable(self):
        screen = load_fixture("weekly_reward_claimable_live_20261117").copy()
        x, y, width, height = WEEKLY_REWARD_DOT_REGION
        screen[y : y + height, x : x + width] = 0

        self.assertEqual(0, weekly_reward_dot_pixels(screen))
        self.assertEqual("select-opponent", self.machine.next_action(screen).name)

    def test_claimed_flag_prevents_reclaim_on_a_stale_red_dot_frame(self):
        self.machine.weekly_reward_checked = True

        action = self.machine.next_action(
            load_fixture("weekly_reward_claimable_live_20261117")
        )

        self.assertEqual("select-opponent", action.name)

    def test_preview_does_not_consume_the_claim(self):
        screen = load_fixture("weekly_reward_claimable_live_20261117")

        preview, _ = self.machine.preview(screen)

        self.assertEqual("claim-weekly-reward", preview.name)
        self.assertFalse(self.machine.weekly_reward_checked)
        self.assertEqual(
            "claim-weekly-reward", self.machine.next_action(screen).name
        )

    def test_transition_contract_sees_source_and_target_on_the_same_page(self):
        claimable = load_fixture("weekly_reward_claimable_live_20261117")
        action = self.machine.next_action(claimable)

        self.assertTrue(self.machine.action_source_visible(claimable, action))
        self.assertIsNone(self.machine.action_target_state(claimable, action))

        claimed = load_fixture("weekly_reward_claimed_live_20261117")
        self.assertFalse(self.machine.action_source_visible(claimed, action))
        self.assertEqual(
            ArenaState.LIST, self.machine.action_target_state(claimed, action)
        )


if __name__ == "__main__":
    unittest.main()
