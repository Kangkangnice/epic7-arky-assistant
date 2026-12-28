from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

from auto_game_unified.core.battle_supervisor import AutoBattleState
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import Match, matching_backend, white_mask
from auto_game_unified.games.epic7 import story as story_module
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.games.epic7.story import (
    StoryState,
    StoryStateMachine,
    build_story_templates,
)
from auto_game_unified.tests.fixture_images import story_fixture as load_fixture


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "story"
GLOBAL_TEMPLATES = ROOT / "games" / "epic7" / "templates" / "global"


class Epic7StoryStateMachineTests(unittest.TestCase):
    def test_shared_failed_result_stops_without_retry_and_resumes_terminal(self):
        # Independent simulator tower fixture: identical shared FAILED glyph
        # and layout, not a generated crop or a fabricated success frame.
        image = Image.open(ROOT / "tests/fixtures/epic7_tower/battle_failed.png").convert("RGB")
        frame = np.asarray(image)
        for backend in ("emulator", "pc"):
            with self.subTest(backend=backend):
                root = resolve_template_dir(TEMPLATES.parent, backend)
                machine = StoryStateMachine(
                    build_story_templates(root / "story"), StoryState.WAIT_RESULTS
                )
                self.assertIsNotNone(machine.templates.battle_failed)
                self.assertTrue(machine.observe_battle(frame, None).result_visible)
                self.assertEqual(
                    story_module.detect_resume_point(machine, frame).state,
                    StoryState.WAIT_RESULTS,
                )
                before = machine.completed_cycles
                with self.assertRaises(story_module.StageTooHard):
                    machine.next_action(frame)
                self.assertEqual(machine.completed_cycles, before)
                for name in ("stage_battle_ready_updated", "team_live_20260809", "battle_auto_on_live_20260809",
                             "results", "complete_story_live_20261122", "stamina_popup_live_20260809"):
                    self.assertIsNone(machine._battle_failed(load_fixture(name)), name)

    def test_battle_guide_warning_requires_title_and_dont_show_button(self):
        popup = load_fixture("battle_guide_warning_live_20260815")
        title = np.asarray(
            Image.open(TEMPLATES / "battle_guide_title.png").convert("RGB")
        )
        dont_show = np.asarray(
            Image.open(TEMPLATES / "battle_guide_dont_show.png").convert("RGB")
        )

        match = story_module.find_battle_guide_dont_show(
            popup, title, dont_show
        )
        without_title = popup.copy()
        without_title[198:378, 780:1200] = 0
        without_button = popup.copy()
        without_button[708:898, 1080:1500] = 0

        self.assertIsNotNone(match)
        self.assertTrue(1240 <= match.center[0] <= 1300)
        self.assertTrue(778 <= match.center[1] <= 828)
        self.assertIsNone(
            story_module.find_battle_guide_dont_show(
                without_title, title, dont_show
            )
        )
        self.assertIsNone(
            story_module.find_battle_guide_dont_show(
                without_button, title, dont_show
            )
        )
        for fixture in ("team_live_20260809", "battle_auto_on_live_20260809", "results"):
            with self.subTest(fixture=fixture):
                self.assertIsNone(
                    story_module.find_battle_guide_dont_show(
                        load_fixture(fixture), title, dont_show
                    )
                )


    def test_battle_guide_warning_on_pc_uses_the_title_literal(self):
        """PC 标题原样分数 0.7374，低于 0.85；限区文字佐证仅在原样失败后使用，不再显示按钮仍须独立通过白字判据。"""
        frame = load_fixture("battle_guide_warning_pc_live_20261107")
        machine = StoryStateMachine(build_story_templates(TEMPLATES), pc_rules=True)

        observation = machine.observe_battle(frame, None)

        self.assertIsNotNone(observation.allowed_action)
        action, point = observation.allowed_action
        self.assertEqual("dismiss-battle-guide-warning", action)
        # 落点仍须落在「不再显示」按钮框内，不被 OCR 中心替换
        left, top, width, height = story_module._BATTLE_GUIDE_DONT_SHOW_REGION
        self.assertTrue(left <= point[0] <= left + width, point)
        self.assertTrue(top <= point[1] <= top + height, point)

    def test_battle_guide_warning_on_pc_blocks_the_underlying_start_button(self):
        """PC 弹窗在场时底层开战按钮不得作为依据：标题走限区文字后保护必须生效。"""
        machine = StoryStateMachine(build_story_templates(TEMPLATES), pc_rules=True)

        popup = load_fixture("battle_guide_warning_pc_live_20261107")
        self.assertIsNotNone(machine._locate(popup, "battle_guide_title"))
        self.assertIsNone(machine._locate(popup, "start_mission"))

        for name in ("stamina_popup_pc_live_20261101", "team_green_start_live_20261211"):
            with self.subTest(name=name):
                frame = load_fixture(name)
                self.assertIsNone(machine._locate(frame, "battle_guide_title"))

    def test_stamina_popup_blocks_battle_start(self):
        """体力不足覆盖层存在时不得发出开战动作；补给由上层处理，不能点透遮罩。"""
        frame = load_fixture("stamina_popup_pc_live_20261101")
        machine = StoryStateMachine(build_story_templates(TEMPLATES), pc_rules=True)

        observation = machine.observe_battle(frame, None)

        self.assertTrue(observation.pre_battle_business_visible)
        action = None if observation.allowed_action is None else observation.allowed_action[0]
        self.assertIsNone(action)

    def test_stamina_popup_is_not_read_as_battle_guide(self):
        """反例：体力不足弹窗的同位置文字是「行动力不足」，不得被判成战斗指南。"""
        frame = load_fixture("stamina_popup_pc_live_20261101")
        machine = StoryStateMachine(build_story_templates(TEMPLATES), pc_rules=True)

        observation = machine.observe_battle(frame, None)

        action = None if observation.allowed_action is None else observation.allowed_action[0]
        self.assertNotEqual("dismiss-battle-guide-warning", action)

    def test_battle_adapter_exposes_battle_guide_dont_show_action(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        observation = machine.observe_battle(
            load_fixture("battle_guide_warning_live_20260815"), None
        )

        self.assertIsNotNone(observation.allowed_action)
        self.assertEqual(
            "dismiss-battle-guide-warning", observation.allowed_action[0]
        )
        self.assertTrue(1240 <= observation.allowed_action[1][0] <= 1300)
        self.assertTrue(778 <= observation.allowed_action[1][1] <= 828)
        self.assertFalse(observation.battle_visible)
        self.assertFalse(observation.result_visible)

    def test_battle_adapter_uses_background_independent_control_classifier(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        manual = machine.observe_battle(
            load_fixture("battle_auto_off_live_20260809"), None
        )
        auto = machine.observe_battle(
            load_fixture("battle_auto_on_live_20260809"), None
        )
        result = machine.observe_battle(load_fixture("results"), None)

        self.assertEqual(AutoBattleState.MANUAL, manual.auto_state)
        self.assertIsNotNone(manual.auto_point)
        self.assertEqual(AutoBattleState.AUTO, auto.auto_state)
        self.assertTrue(result.result_visible)

    def test_battle_adapter_reports_which_evidence_decided_auto_state(self):
        """排查「自动被反复关掉」时，日志里这一行必须说清到底是谁做的决定。"""
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        manual = machine.observe_battle(
            load_fixture("battle_auto_off_live_20260809"), None
        )
        auto = machine.observe_battle(
            load_fixture("battle_auto_on_live_20260809"), None
        )

        self.assertIn("布局=manual_controls", manual.auto_evidence)
        self.assertNotIn("来源=", manual.auto_evidence)
        self.assertIn("布局=auto_controls", auto.auto_evidence)
        self.assertNotIn("来源=", auto.auto_evidence)

    def test_auto_layout_is_not_overridden_by_a_stray_auto_off_icon(self):
        """自动布局是强证据：右上关闭图标即便达到 0.8268（门槛 0.80），也不得覆盖自动布局结论。仅 transition 布局允许图标补充判定。"""
        machine = StoryStateMachine(build_story_templates(TEMPLATES), pc_rules=True)
        frame = load_fixture("battle_auto_on_live_20260809")

        # 伪造「图标擦线命中」：底下的布局仍是该帧真实的 auto_controls。
        real_locate = machine._locate

        def locate_with_stray_icon(screen, name):
            if name == "auto_off":
                return SimpleNamespace(score=0.8268, center=(1650, 90))
            return real_locate(screen, name)

        machine._locate = locate_with_stray_icon

        observation = machine.observe_battle(frame, None)

        self.assertEqual(AutoBattleState.AUTO, observation.auto_state)
        self.assertIsNone(observation.auto_point)
        self.assertIn("布局=auto_controls", observation.auto_evidence)
        self.assertIn("自动关图标=0.8268", observation.auto_evidence)
        # 日志里不该再说「是图标决定的」—— 那种说法正是旧写法留下的。
        self.assertNotIn("来源=右上角自动关闭图标", observation.auto_evidence)

    def test_battle_adapter_whitelists_post_start_story_actions(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        story = machine.observe_battle(load_fixture("epic7_navigation/story_playing_live_20260813"), None)
        skip_confirm = machine.observe_battle(load_fixture("skip_confirm_persisted_live_20260813"), None)

        self.assertEqual("skip", story.allowed_action[0])
        self.assertEqual("skip_confirm", skip_confirm.allowed_action[0])

    def test_friendship_points_popup_requires_title_and_close_anchor(self):
        popup = load_fixture("friendship_points_popup")
        title = np.asarray(
            Image.open(GLOBAL_TEMPLATES / "friendship_points_title.png").convert("RGB")
        )
        close = np.asarray(
            Image.open(GLOBAL_TEMPLATES / "friendship_points_close.png").convert("RGB")
        )
        without_title = popup.copy()
        without_title[98:278, 600:1400] = 0
        without_close = popup.copy()
        without_close[788:978, 750:1200] = 0

        self.assertIsNotNone(
            story_module.find_friendship_points_popup_close(popup, title, close)
        )
        self.assertIsNone(
            story_module.find_friendship_points_popup_close(
                without_title, title, close
            )
        )
        self.assertIsNone(
            story_module.find_friendship_points_popup_close(
                without_close, title, close
            )
        )

    def test_lower_right_controls_distinguish_auto_manual_and_transition(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        self.assertEqual(
            story_module.BattleControls.AUTO_CONTROLS,
            machine.observe_battle_controls(
                load_fixture("battle_auto_on_live_20260809")
            ),
        )
        self.assertEqual(
            story_module.BattleControls.MANUAL_CONTROLS,
            machine.observe_battle_controls(
                load_fixture("battle_auto_off_live_20260809")
            ),
        )
        self.assertEqual(
            story_module.BattleControls.TRANSITION,
            machine.observe_battle_controls(
                np.zeros((1080, 1920, 3), dtype=np.uint8)
            ),
        )

    def test_manual_skill_variant_is_a_battle_and_requests_auto_enable(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        observation = machine.observe_battle(
            load_fixture("battle_manual_skill_variant_live_20260815"), None
        )

        self.assertTrue(observation.battle_visible)
        self.assertEqual(AutoBattleState.MANUAL, observation.auto_state)
        self.assertIsNotNone(observation.auto_point)

    def test_lower_right_control_classification_ignores_battle_background(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))
        auto = load_fixture("battle_auto_on_live_20260809")
        manual = load_fixture("battle_auto_off_live_20260809")
        frame_geometry.require_render_frame(auto)
        frame_geometry.require_render_frame(manual)
        gradient = np.zeros_like(auto)
        gradient[:, :, 0] = np.linspace(10, 170, auto.shape[1], dtype=np.uint8)
        gradient[:, :, 1] = np.linspace(160, 20, auto.shape[0], dtype=np.uint8)[:, None]
        gradient[:, :, 2] = 70

        yy, xx = np.ogrid[: auto.shape[0], : auto.shape[1]]
        auto_composite = gradient.copy()
        auto_mask = np.zeros(auto.shape[:2], dtype=bool)
        for center_x in (1505, 1623, 1740, 1858):
            auto_mask |= (xx - center_x) ** 2 + (yy - 973) ** 2 <= 68 ** 2
            auto_mask |= (
                (xx >= center_x - 55)
                & (xx <= center_x + 55)
                & (yy >= 973)
                & (yy < 1080)
            )
        auto_composite[auto_mask] = auto[auto_mask]

        manual_composite = gradient.copy()
        manual_mask = np.zeros(manual.shape[:2], dtype=bool)
        for center_x in (1534, 1683, 1834):
            manual_mask |= (xx - center_x) ** 2 + (yy - 988) ** 2 <= 82 ** 2
        manual_composite[manual_mask] = manual[manual_mask]

        self.assertEqual(
            story_module.BattleControls.AUTO_CONTROLS,
            machine.observe_battle_controls(auto_composite),
        )
        self.assertEqual(
            story_module.BattleControls.MANUAL_CONTROLS,
            machine.observe_battle_controls(manual_composite),
        )

    def test_auto_controls_tolerate_one_portrait_obscured_by_battle_effect(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))
        screen = load_fixture("battle_auto_on_live_20260809").copy()
        screen[898:1006, 1440:1568] = [245, 245, 245]

        controls = machine.observe_battle_controls(screen)

        self.assertEqual(story_module.BattleControls.AUTO_CONTROLS, controls)

    def test_next_stage_variant_still_recognizes_prepare_battle(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        action = machine.next_action(load_fixture("stage_pc_live_20261101"))

        self.assertEqual("prepare_battle", action.name)

    def test_prepare_battle_does_not_advance_until_target_is_committed(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        action = machine.next_action(load_fixture("stage_battle_ready_updated"))

        self.assertEqual("prepare_battle", action.name)
        self.assertEqual(StoryState.STAGE, machine.state)
        self.assertEqual(StoryState.STAGE, action.source_state)
        self.assertEqual((StoryState.TEAM,), action.target_states)

        machine.commit(action, StoryState.TEAM)

        self.assertEqual(StoryState.TEAM, machine.state)

    def test_episode5_stage_recognizes_prepare_battle_without_background(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        action = machine.next_action(load_fixture("stage_prepare_battle_ep5"))

        self.assertEqual("prepare_battle", action.name)

    def test_prepare_battle_glyph_does_not_match_other_bottom_right_actions(self):
        templates = build_story_templates(TEMPLATES)

        for name in ("story_watch_next_ep4", "assistant_live_20260809", "team_live_20260809", "results"):
            with self.subTest(name=name):
                match = story_module.find_prepare_battle_button(
                    load_fixture(name),
                    templates.prepare_battle,
                    templates.prepare_battle_updated,
                )
                self.assertIsNone(match)

    def test_live_fixed_story_team_can_start_from_the_current_green_button(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))
        machine.state = StoryState.TEAM

        action = machine.next_action(load_fixture("story_team_stage_five_pc_live_20261203"))

        self.assertIsNotNone(action)
        self.assertEqual("start_mission", action.name)

    def test_optional_assistant_screen_selects_team_before_team_configuration(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))
        machine.next_action(load_fixture("stage_pc_live_20261101"))

        select_team = machine.next_action(load_fixture("assistant_live_20260809"))
        start_mission = machine.next_action(load_fixture("team_live_20260809"))

        self.assertEqual("select_team", select_team.name)
        self.assertEqual("start_mission", start_mission.name)

    def test_can_resume_directly_from_assistant_screen(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        select_team = machine.next_action(load_fixture("assistant_live_20260809"))
        start_mission = machine.next_action(load_fixture("team_live_20260809"))

        self.assertEqual("select_team", select_team.name)
        self.assertEqual("start_mission", start_mission.name)

    def test_team_page_survives_the_start_button_reskin(self):
        """队伍准备页绿色战斗开始按钮须命中；橙底旧版样本模板在该帧仅 0.36（门槛 0.80），用于区分渲染变体。"""
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        start_mission = machine.next_action(load_fixture("team_live_20260917"))

        self.assertIsNotNone(start_mission)
        self.assertEqual("start_mission", start_mission.name)

    def test_both_start_button_skins_are_accepted(self):
        """两版皮肤都要认：加了新模板不能把老画面顶掉。"""
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        for name in ("team_live_20260809", "team_live_20260917"):
            with self.subTest(name=name):
                action = machine.next_action(load_fixture(name))
                self.assertIsNotNone(action)
                self.assertEqual("start_mission", action.name)

    def test_start_button_does_not_match_other_bottom_right_actions(self):
        templates = build_story_templates(TEMPLATES)

        for name in ("assistant_live_20260809", "stage_pc_live_20261101", "results"):
            with self.subTest(name=name):
                match = story_module.find_start_mission_button(
                    load_fixture(name),
                    templates.start_mission,
                    templates.start_mission_updated,
                    story_module.STORY_THRESHOLDS.get("start_mission", 0.80),
                    story_module.STORY_REGIONS["start_mission"],
                    story_module.STORY_REFERENCE_SIZE,
                    team_template=templates.start_mission_team,
                )
                self.assertIsNone(match)

    def test_green_start_mission_skin_is_recognized(self):
        """编队绿底进行任务这一档长相须命中；模板文件缺失会当场报错，不许静默降级。"""
        templates = build_story_templates(TEMPLATES)
        self.assertIsNotNone(templates.start_mission_team)

        match = story_module.find_start_mission_button(
            load_fixture("team_green_start_live_20261211"),
            templates.start_mission,
            templates.start_mission_updated,
            story_module.STORY_THRESHOLDS.get("start_mission", 0.80),
            story_module.STORY_REGIONS["start_mission"],
            story_module.STORY_REFERENCE_SIZE,
            team_template=templates.start_mission_team,
        )

        self.assertIsNotNone(match)

    def test_green_start_mission_needs_its_own_text(self):
        """抹掉按钮文字后整条开战判据必须落空：判的是字，不是绿底形状。"""
        templates = build_story_templates(TEMPLATES)
        frame = load_fixture("team_green_start_live_20261211").copy()
        x, y, width, height = 1581, 939, 200, 110
        button = frame[y:y + height, x:x + width]
        glyphs = white_mask(button) > 0
        button[glyphs] = np.median(button[~glyphs], axis=0).astype(np.uint8)

        match = story_module.find_start_mission_button(
            frame,
            templates.start_mission,
            templates.start_mission_updated,
            story_module.STORY_THRESHOLDS.get("start_mission", 0.80),
            story_module.STORY_REGIONS["start_mission"],
            story_module.STORY_REFERENCE_SIZE,
            team_template=templates.start_mission_team,
        )

        self.assertIsNone(match)

    def test_stamina_popup_selects_only_the_leaf_then_confirms_purchase(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))
        popup = load_fixture("stamina_popup_live_20260809")

        select_leaf = machine.next_action(popup)
        machine.action_clicked(select_leaf)
        confirm = machine.next_action(popup)

        self.assertEqual("stamina_material", select_leaf.name)
        self.assertLess(select_leaf.point[0], 960)
        self.assertEqual("stamina_confirm", confirm.name)

    def test_stamina_popup_after_start_is_handed_back_to_story_runner(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        observation = machine.observe_battle(
            load_fixture("stamina_popup_after_start_live_20260815"), None
        )

        self.assertTrue(observation.pre_battle_business_visible)
        self.assertIsNone(observation.allowed_action)

    def test_stamina_purchase_stops_if_the_selected_leaf_offer_is_not_visible(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))
        popup = load_fixture("stamina_popup_live_20260809")
        machine.action_clicked(machine.next_action(popup))
        without_leaf = popup.copy()
        without_leaf[428:678, 500:960] = 0

        with self.assertRaises(RuntimeError):
            machine.next_action(without_leaf)

    def test_stamina_purchase_count_waits_for_popup_to_leave_after_confirm_click(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))
        popup = load_fixture("stamina_popup_live_20260809")

        machine.action_clicked(machine.next_action(popup))
        confirm = machine.next_action(popup)
        machine.action_clicked(confirm)

        self.assertEqual(0, machine.stamina_replenished)
        for _ in range(2):
            machine.preview(load_fixture("team_live_20260809"))
        self.assertEqual(0, machine.stamina_budget.used)
        self.assertEqual(0, machine.stamina_replenished)
        machine.next_action(load_fixture("team_live_20260809"))
        self.assertEqual(1, machine.stamina_replenished)
        self.assertEqual(1, machine.stamina_budget.used)

    def test_story_background_variant_still_recognizes_skip(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        action = machine.next_action(load_fixture("epic7_side_story/story_skip"))

        self.assertEqual("skip", action.name)

    def test_story_only_stage_starts_the_story(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        action = machine.next_action(load_fixture("story_watch_ready_live_20260810"))

        self.assertEqual("watch_story", action.name)
        self.assertEqual(StoryState.STAGE, machine.state)

    def test_episode4_story_next_stage_is_recognized_and_counts_previous_cycle(self):
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES),
            initial_state=StoryState.WAIT_NEXT_STAGE,
        )

        action = machine.next_action(load_fixture("story_watch_next_ep4"))

        self.assertEqual("watch_story", action.name)
        self.assertEqual(StoryState.STAGE, machine.state)
        self.assertEqual(1, machine.completed_cycles)

    def test_wait_complete_counts_cycle_when_next_battle_map_is_already_visible(self):
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES),
            initial_state=StoryState.WAIT_COMPLETE,
        )

        action = machine.next_action(load_fixture("stage_prepare_battle_ep5"))

        self.assertIsNone(action)
        self.assertEqual(StoryState.STAGE, machine.state)
        self.assertEqual(1, machine.completed_cycles)

    def test_wait_complete_counts_cycle_when_next_story_stage_is_already_visible(self):
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES),
            initial_state=StoryState.WAIT_COMPLETE,
        )

        action = machine.next_action(load_fixture("story_watch_next_ep4"))

        self.assertEqual("watch_story", action.name)
        self.assertEqual(StoryState.STAGE, machine.state)
        self.assertEqual(1, machine.completed_cycles)

    def test_episode4_story_stage_does_not_count_when_it_is_the_initial_page(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        action = machine.next_action(load_fixture("story_watch_next_ep4"))

        self.assertEqual("watch_story", action.name)
        self.assertEqual(StoryState.STAGE, machine.state)
        self.assertEqual(0, machine.completed_cycles)

    def test_watch_story_glyph_does_not_match_other_bottom_right_actions(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        for name in [
            "stage_battle_ready_updated",
            "stage_pc_live_20261101",
            "stage_prepare_battle_ep5",
            "team_live_20260809",
            "results",
        ]:
            with self.subTest(name=name):
                self.assertIsNone(machine._locate(load_fixture(name), "watch_story"))
        self.assertIsNone(
            machine._locate(
                np.zeros((1080, 1920, 3), dtype=np.uint8), "watch_story"
            )
        )

    def test_skip_detection_ignores_the_changing_story_background(self):
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES), initial_state=StoryState.ACTIVE
        )
        story = load_fixture("epic7_navigation/story_playing_live_20260813").copy()
        x, y, width, height = story_module.STORY_REGIONS["skip"]
        area = story[y : y + height, x : x + width]
        hsv = cv2.cvtColor(area, cv2.COLOR_RGB2HSV)
        glyph = (hsv[:, :, 1] <= 70) & (hsv[:, :, 2] >= 120)
        area[~glyph] = [30, 180, 220]

        action = machine.next_action(story)

        self.assertEqual("skip", action.name)

    def test_desktop_contaminated_battle_frame_is_not_clicked(self):
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES), initial_state=StoryState.ACTIVE
        )

        # Malformed content geometry, independent of historical screenshot pixels.
        frame = np.zeros((1080, 1919, 3), dtype=np.uint8)
        with self.assertRaises(ValueError):
            machine.observe_battle_controls(frame)
        with self.assertRaises(ValueError):
            machine.next_action(frame)
        with self.assertRaises(ValueError):
            story_module.detect_resume_point(machine, frame)

    def test_skill_animation_is_valid_but_battle_ui_unconfirmed(self):
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES), initial_state=StoryState.ACTIVE
        )

        observation = machine.observe_battle(
            load_fixture("skill_animation_live_20260813"), None
        )

        self.assertTrue(observation.frame_valid)
        self.assertEqual(AutoBattleState.UNKNOWN, observation.auto_state)
        self.assertFalse(observation.battle_visible)
        self.assertIsNone(observation.auto_point)
        self.assertFalse(observation.result_visible)

    def test_auto_off_click_is_not_treated_as_auto_enabled(self):
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES), initial_state=StoryState.WAIT_BATTLE
        )

        action = machine.next_action(load_fixture("battle_auto_off_live_20260809"))

        self.assertEqual("enable_auto", action.name)
        self.assertFalse(machine.auto_enabled)

    def test_enable_auto_reports_the_plain_battle_page_name(self):
        """enable_auto 的 source_page 必须保持「战斗中」，与转场 target_pages 身份一致。自动开关状态写入 reason，不参与页面命名；断言独立期望值，不以实际值自比。"""
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES),
            initial_state=StoryState.WAIT_BATTLE,
            pc_rules=True,
        )

        action = machine.next_action(load_fixture("battle_auto_off_live_20260809"))

        self.assertEqual("enable_auto", action.name)
        self.assertEqual("战斗中", action.source_page)
        self.assertIn(action.source_page, action.target_pages)
        # 也要能在「上一个动作」的目标名单里找到 —— 那才是它被采信的前提。
        skip_confirm = StoryStateMachine(
            build_story_templates(TEMPLATES),
            initial_state=StoryState.WAIT_SKIP_CONFIRM,
            pc_rules=True,
        ).next_action(load_fixture("skip_confirm_persisted_live_20260813"))
        self.assertEqual("skip_confirm", skip_confirm.name)
        self.assertIn(action.source_page, skip_confirm.target_pages)

    def test_simulator_uses_same_battle_page_name(self):
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES), initial_state=StoryState.WAIT_BATTLE
        )
        action = machine.next_action(load_fixture("battle_auto_off_live_20260809"))
        self.assertEqual("enable_auto", action.name)
        self.assertEqual("战斗中", action.source_page)
        self.assertIn(action.source_page, action.target_pages)
        skip = StoryStateMachine(
            build_story_templates(TEMPLATES), initial_state=StoryState.WAIT_SKIP_CONFIRM
        ).next_action(load_fixture("skip_confirm_persisted_live_20260813"))
        self.assertIn(action.source_page, skip.target_pages)

    def test_simulator_rejects_stray_auto_off_icon(self):
        """Both clients preserve strong layout evidence over a stray icon."""
        machine = StoryStateMachine(build_story_templates(TEMPLATES))
        frame = load_fixture("battle_auto_on_live_20260809")
        real_locate = machine._locate

        def locate_with_stray_icon(screen, name):
            if name == "auto_off":
                return SimpleNamespace(score=0.8268, center=(1650, 90))
            return real_locate(screen, name)

        machine._locate = locate_with_stray_icon
        observation = machine.observe_battle(frame, None)
        self.assertEqual(AutoBattleState.AUTO, observation.auto_state)
        self.assertNotIn("来源=", observation.auto_evidence)
        self.assertIsNone(observation.auto_point)

    def test_auto_on_frame_confirms_enabled_without_another_click(self):
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES), initial_state=StoryState.WAIT_BATTLE
        )

        action = machine.next_action(load_fixture("battle_auto_on_live_20260809"))

        self.assertIsNone(action)
        self.assertEqual(StoryState.ACTIVE, machine.state)
        self.assertTrue(machine.auto_enabled)

    def test_manual_controls_remain_an_enable_auto_candidate_until_confirmed(self):
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES), initial_state=StoryState.WAIT_BATTLE
        )
        manual = load_fixture("battle_auto_off_live_20260809")

        first = machine.next_action(manual)
        second = machine.next_action(manual)

        self.assertEqual("enable_auto", first.name)
        self.assertEqual("enable_auto", second.name)

    def test_recorded_stage_completes_with_one_auto_enable(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        actions = [
            machine.next_action(load_fixture("stage_battle_ready_updated")),
            machine.next_action(load_fixture("team_live_20260809")),
            machine.next_action(load_fixture("epic7_navigation/story_playing_live_20260813")),
            machine.next_action(load_fixture("skip_confirm_persisted_live_20260813")),
            machine.next_action(load_fixture("battle_auto_off_live_20260809")),
            machine.next_action(load_fixture("battle_auto_on_live_20260809")),
            machine.next_action(load_fixture("clear")),
            machine.next_action(load_fixture("results")),
            machine.next_action(load_fixture("complete_story_live_20261122")),
            machine.next_action(load_fixture("stage_prepare_battle_ep5")),
        ]

        self.assertEqual(
            [
                "prepare_battle",
                "start_mission",
                "skip",
                "skip_confirm",
                "enable_auto",
                "clear",
                "results_confirm",
                "complete",
            ],
            [action.name for action in actions if action is not None],
        )
        self.assertEqual(1, machine.completed_cycles)

    def test_mid_battle_story_is_skipped_without_toggling_auto_again(self):
        machine = StoryStateMachine(build_story_templates(TEMPLATES))

        for name in [
            "stage_battle_ready_updated", "team_live_20260809", "epic7_navigation/story_playing_live_20260813", "skip_confirm_persisted_live_20260813",
            "battle_auto_off_live_20260809", "battle_auto_on_live_20260809",
        ]:
            machine.next_action(load_fixture(name))
        skip = machine.next_action(load_fixture("epic7_navigation/story_playing_live_20260813"))
        confirm = machine.next_action(load_fixture("skip_confirm_persisted_live_20260813"))
        resumed_battle = machine.next_action(load_fixture("battle_auto_on_live_20260809"))

        self.assertEqual("skip", skip.name)
        self.assertEqual("skip_confirm", confirm.name)
        self.assertIsNone(resumed_battle)

    def test_skip_confirmation_allows_the_next_story_segment_to_be_skipped(self):
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES),
            initial_state=StoryState.WAIT_SKIP_CONFIRM,
        )

        action = machine.next_action(load_fixture("skip_confirm_persisted_live_20260813"))

        self.assertEqual("skip_confirm", action.name)
        self.assertIn("剧情播放", action.target_pages)

    def test_skip_confirmation_may_end_the_story_on_the_clear_prompt(self):
        """真实通关提示是 skip_confirm 的合法目标页。"""
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES),
            initial_state=StoryState.WAIT_SKIP_CONFIRM,
        )

        action = machine.next_action(load_fixture("skip_confirm_persisted_live_20260813"))

        self.assertEqual("skip_confirm", action.name)
        self.assertIn("通关提示", action.target_pages)
        self.assertIn(StoryState.WAIT_COMPLETE, action.target_states)

        endpoint = machine.next_action(load_fixture("complete_story_live_20261122"))

        self.assertEqual("complete", endpoint.name)
        self.assertEqual("通关提示", machine._confirmed_page)
        self.assertEqual(StoryState.WAIT_COMPLETE, machine.state)

    def test_skip_confirmation_may_end_the_story_on_the_results_page(self):
        """跳过战后剧情可直接到结算确认，无需经过战斗中；其他锚点未过阈。转场验收须接受该目标页。"""
        machine = StoryStateMachine(
            build_story_templates(TEMPLATES),
            initial_state=StoryState.WAIT_SKIP_CONFIRM,
        )

        action = machine.next_action(load_fixture("skip_confirm_persisted_live_20260813"))

        self.assertEqual("skip_confirm", action.name)
        self.assertIn("结算确认", action.target_pages)
        self.assertIn(StoryState.WAIT_RESULTS, action.target_states)

        # 落点真的能接着往下跑：结算确认页给出的下一动作是"确认"
        on_results = machine.next_action(load_fixture("results"))
        self.assertEqual("results_confirm", on_results.name)


    def test_reward_and_bonus_reward_independent_business_contracts(self):
        # These are explicitly constructed recognition results, not real captures.
        # They protect distinct page identity/action, receipt and completion semantics
        # while the authenticated original-frame recordings are still required below.
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        machine = StoryStateMachine(build_story_templates(TEMPLATES), StoryState.WAIT_RESULTS)
        evidence = {"reward": Match((1000, 540), .99)}
        with (
            patch.object(machine, "_locate", side_effect=lambda _, name: evidence.get(name)),
            patch.object(machine, "_battle_failed", return_value=None),
            patch.object(machine, "_battle_visible", return_value=False),
        ):
            point = story_module.detect_resume_point(machine, frame)
            self.assertEqual(("奖励结算", StoryState.WAIT_RESULTS), (point.page, point.state))
            reward = machine.next_action(frame)
            self.assertEqual(("reward", (1000, 540), "奖励结算"),
                             (reward.name, reward.point, reward.source_page))
            self.assertEqual(("剧情播放", "通关结算", "结算确认"), reward.target_pages)
            self.assertEqual((1920, 1080), reward.frame_size)
            self.assertFalse(reward.starts_battle)
            self.assertEqual(0, machine.completed_cycles)

            # A distinct post-clear bonus popup must close before recording the cycle.
            machine.state = StoryState.WAIT_NEXT_STAGE
            evidence.clear()
            evidence["bonus_reward"] = Match((950, 523), .99)
            point = story_module.detect_resume_point(machine, frame)
            self.assertEqual(("额外奖励", StoryState.WAIT_NEXT_STAGE), (point.page, point.state))
            bonus = machine.next_action(frame)
            self.assertEqual(("bonus_reward", (950, 835), "额外奖励"),
                             (bonus.name, bonus.point, bonus.source_page))
            self.assertEqual(("下一关入口", "关卡入口", "剧情关卡入口"), bonus.target_pages)
            self.assertEqual((1920, 1080), bonus.frame_size)
            self.assertFalse(bonus.starts_battle)
            self.assertEqual(0, machine.completed_cycles)
            machine.action_clicked(bonus)
            self.assertEqual(0, machine.completed_cycles)
            evidence.clear()
            evidence["next_stage"] = Match((1650, 970), .99)
            self.assertIsNone(machine.next_action(frame))
            self.assertEqual(1, machine.completed_cycles)
            self.assertIs(StoryState.STAGE, machine.state)

    def test_independent_live_star_bonus_retains_route_owned_receipt(self):
        # A separate genuine 2026-11-22 scene, not the missing historical
        # reward screenshot: reward contents and story background differ.
        source = ROOT / "tests/fixtures/epic7_global/unregistered_click_close_with_arrow_second_live_20261122.png"
        frame = np.asarray(Image.open(source).convert("RGB"))
        frame_geometry.require_render_frame(frame)
        for backend in ("emulator", "pc"):
            with self.subTest(backend=backend), matching_backend(backend):
                root = resolve_template_dir(TEMPLATES.parent, backend)
                machine = StoryStateMachine(
                    build_story_templates(root / "story"), StoryState.WAIT_NEXT_STAGE,
                    pc_rules=(backend == "pc"),
                )
                match = machine._locate(frame, "bonus_reward")
                self.assertIsNotNone(match)
                self.assertEqual((951, 526), match.center)
                self.assertGreaterEqual(match.score, .80)
                point = story_module.detect_resume_point(machine, frame)
                self.assertIsNotNone(point)
                self.assertEqual(("额外奖励", StoryState.WAIT_NEXT_STAGE), (point.page, point.state))
                action = machine.next_action(frame)
                self.assertIsNotNone(action)
                self.assertEqual(("bonus_reward", (951, 838), "额外奖励"),
                                 (action.name, action.point, action.source_page))
                self.assertEqual(("下一关入口", "关卡入口", "剧情关卡入口"), action.target_pages)
                self.assertEqual((1920, 1080), action.frame_size)
                self.assertTrue(frame_geometry.is_content_point(action.point))
                self.assertFalse(action.starts_battle)
                self.assertEqual(0, machine.completed_cycles)

    def test_independent_pc_and_emulator_completion_closes_on_real_original_control(self):
        """Distinct actual renderer samples, including the near-threshold PC title."""
        sources = (
            ("emulator", "epic7_story/complete_story_live_20261122.png", (964, 722)),
            ("pc", "epic7_story_pc/complete_popup_live_20261104.png", (965, 718)),
        )
        for backend, relative, close_point in sources:
            with self.subTest(backend=backend), matching_backend(backend):
                pixels = np.asarray(Image.open(ROOT / "tests/fixtures" / relative).convert("RGB"))
                frame_geometry.require_render_frame(pixels)
                root = resolve_template_dir(TEMPLATES.parent, backend)
                machine = StoryStateMachine(
                    build_story_templates(root / "story"), StoryState.WAIT_COMPLETE,
                    pc_rules=(backend == "pc"),
                )
                point = story_module.detect_resume_point(machine, pixels)
                self.assertIsNotNone(point)
                self.assertEqual(("通关提示", StoryState.WAIT_COMPLETE), (point.page, point.state))
                action = machine.next_action(pixels)
                self.assertIsNotNone(action)
                self.assertEqual(("complete", close_point), (action.name, action.point))
                self.assertFalse(action.starts_battle)
                self.assertEqual(0, machine.completed_cycles)

    def test_actual_loading_and_mid_battle_currency_frames_never_authorize_story_reward(self):
        """Generic loading and a currency notice during an active battle are not a story result."""
        from auto_game_unified.main import build_route_popup_guard
        from auto_game_unified.core.runtime import Runtime
        from auto_game_unified.games.epic7.modes import get_mode
        from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
        from auto_game_unified.games.epic7.unknown_screen import UnknownPage, UnrecognizedScreen

        sources = (
            ("epic7_pet_adoption/house_loading_pc_live_20261203.png", False),
            ("epic7_shop_refresh/shop_frame_blackout_pc_live_20261126.png", False),
            # Authentic mid-battle 2/5 frame: "获得的货币" appears during attack
            # animation, with no actionable reward confirmation or completion.
            ("epic7_repeat/battle.png", True),
        )
        spec = get_mode("story")
        for backend in ("pc", "emulator"):
            with matching_backend(backend):
                root = resolve_template_dir(TEMPLATES.parent, backend)
                for name, active_battle in sources:
                    with self.subTest(backend=backend, source=name):
                        source = np.asarray(Image.open(ROOT / "tests/fixtures" / name).convert("RGB"))
                        frame_geometry.require_render_frame(source)
                        runtime = Runtime(lambda source=source: source,
                                          lambda point: self.fail(f"loading frame dispatched {point}"),
                                          emit=lambda _line: None)
                        guard = build_route_popup_guard(spec, {}, root, allow_battle_start_confirm=True)
                        runtime.set_capture_guard(guard)
                        runtime.set_unknown_popup_finder(guard.find_unknown_close)
                        frame = runtime.capture()
                        navigator = Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)
                        resume_machine = spec.build_machine(root, spec.default_state)
                        point = spec.resume_probe(resume_machine, frame, navigator)
                        entry = StoryState.WAIT_BATTLE if active_battle else StoryState.WAIT_RESULTS
                        result_machine = spec.build_machine(root, entry.value)
                        observation = result_machine.observe_battle(frame, None)
                        try:
                            action = result_machine.next_action(frame)
                        except (UnknownPage, UnrecognizedScreen):
                            action = None
                        # Evaluate the capture guard, registered resume probe, battle
                        # observation and actual state-machine decision together.
                        details = (point, observation.result_visible,
                                   observation.allowed_action, action, result_machine.state)
                        self.assertFalse(observation.result_visible, details)
                        self.assertIsNone(observation.allowed_action, details)
                        if active_battle:
                            self.assertIsNotNone(point, details)
                            self.assertEqual(("战斗中", StoryState.WAIT_BATTLE), (point.page, point.state), details)
                            self.assertTrue(observation.battle_visible, details)
                            self.assertTrue(action is None or action.name == "enable_auto", details)
                        else:
                            self.assertIsNone(point, details)
                            self.assertIsNone(action, details)
                            self.assertIs(result_machine.state, StoryState.WAIT_RESULTS, details)
                        self.assertEqual(0, result_machine.completed_cycles)

    def test_authentic_original_regular_reward_frame_remains_required(self):
        # The historical ordinary currency notification was covered by a generic
        # loading diamond. This missing-source gate is not proof that a click is
        # actually required. Before changing the historical contract, obtain a
        # native sequence showing the currency notice, loading disappearing, and
        # subsequent CLEAR/confirmation; distinguish natural progression from
        # an explicit actionable foreground control. The separate star bonus is
        # an independently verified different business page.
        required = (
            ("reward", "奖励结算", StoryState.WAIT_RESULTS,
             "fe39906e58942261e246e587b0051991f59c9ea2d07c7877b06f67c92f6242a7"),
        )
        for name, page, state, archived_sha in required:
            for backend in ("emulator", "pc"):
                with self.subTest(name=name, backend=backend), matching_backend(backend):
                    source = ROOT / "tests/fixtures/epic7_story" / f"{name}.png"
                    self.assertTrue(source.is_file(), f"需要可信真实原图：{source.name}; 历史 SHA256={archived_sha}")
                    frame = np.asarray(Image.open(source).convert("RGB"))
                    frame_geometry.require_render_frame(frame)
                    root = resolve_template_dir(TEMPLATES.parent, backend)
                    machine = StoryStateMachine(build_story_templates(root / "story"), state, pc_rules=(backend == "pc"))
                    point = story_module.detect_resume_point(machine, frame)
                    self.assertIsNotNone(point)
                    self.assertEqual((page, state), (point.page, point.state))
                    action = machine.next_action(frame)
                    self.assertIsNotNone(action)
                    self.assertEqual(name, action.name)
                    self.assertEqual(page, action.source_page)
                    self.assertEqual((1920, 1080), action.frame_size)
                    self.assertTrue(frame_geometry.is_content_point(action.point))
                    self.assertFalse(action.starts_battle)
                    self.assertEqual(0, machine.completed_cycles)

    def test_results_actions_allow_a_post_battle_cutscene(self):
        """通关和结算确认点击均可能进入战后剧情播放，目标页契约必须包含该合法出口。"""
        for fixture, name in (
            ("clear", "clear"),
            ("results", "results_confirm"),
        ):
            with self.subTest(action=name):
                machine = StoryStateMachine(
                    build_story_templates(TEMPLATES),
                    initial_state=StoryState.WAIT_RESULTS,
                )
                action = machine.next_action(load_fixture(fixture))
                self.assertIsNotNone(action)
                self.assertEqual(name, action.name)
                self.assertIn("剧情播放", action.target_pages)


if __name__ == "__main__":
    unittest.main()


class TeamPageParityTests(unittest.TestCase):
    """真实满员队伍页双端须给出相同动作和落点。三张真实整屏样本均无紫加号；空位补人目前只有 test_story_team_configure.py 的合成帧覆盖。缺少带紫加号的真实 PC 队伍页，不能据此宣称空位分支实机一致。"""

    FRAMES = (
        "team_live_20260809",
        "team_live_20260917",
        "team_quick_battle_live_20260918",
    )

    def machines(self):
        from auto_game_unified.games.epic7.template_paths import resolve_template_dir

        return {
            backend: StoryStateMachine(
                build_story_templates(resolve_template_dir(TEMPLATES.parent, backend) / "story"),
                StoryState.TEAM,
                pc_rules=(backend == "pc"),
            )
            for backend in ("emulator", "pc")
        }

    def test_both_backends_take_the_same_action_on_a_full_team_page(self):
        machines = self.machines()
        for name in self.FRAMES:
            frame = load_fixture(name)
            actions = {backend: machine.next_action(frame) for backend, machine in machines.items()}
            for backend, action in actions.items():
                self.assertIsNotNone(action, (name, backend))
            self.assertEqual(actions["emulator"].name, actions["pc"].name, name)
            self.assertEqual(actions["emulator"].point, actions["pc"].point, name)
            self.assertEqual(actions["emulator"].frame_size, (1920, 1080), name)
            self.assertEqual(actions["pc"].frame_size, (1920, 1080), name)
            self.assertTrue(frame_geometry.is_content_point(actions["pc"].point), name)

    def test_no_recorded_team_frame_has_an_empty_slot(self):
        """把「素材里没有空位帧」写成断言：哪天补了空位帧，这里会红，逼着补两端比对。"""
        machine = self.machines()["emulator"]
        for name in self.FRAMES:
            frame = load_fixture(name)
            with self.subTest(name=name):
                self.assertIsNone(machine._team_slot_point(frame))
