import dataclasses
import unittest
import pytest
from pathlib import Path

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
from auto_game_unified.core.battle_supervisor import AutoBattleState
from auto_game_unified.core.matcher import find_best_template, matching_backend
from auto_game_unified.games.epic7.expedition import (
    ExpeditionState,
    ExpeditionStateMachine,
    ExpeditionTemplates,
    PostersExhausted,
    build_expedition_templates,
)
from auto_game_unified.games.epic7.evidence.expedition import (
    build_expedition_evidence,
)
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen


SIZE = (1080, 1920, 3)
ROOT = Path(__file__).resolve().parents[1]


def test_expedition_profile_declares_current_thresholds():
    """远征门槛只有一档（模拟器基线）—— 以前这里还对比过一份「PC 同样值」的
    证据档案，用来证明 PC 没被门槛表放松。门槛表删掉之后，那份对比也没了。"""
    template_dir = ROOT / "games" / "epic7" / "templates" / "expedition"
    profile = build_expedition_evidence(template_dir)

    assert profile.atom("campfire_idle").threshold == 0.82
    assert profile.atom("battle_start").threshold == 0.88


def pattern(seed: int) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, 256, (24, 48, 3), dtype=np.uint8)


TEMPLATES = ExpeditionTemplates(
    home=pattern(1),
    poster_embark=pattern(2),
    empty_posters=pattern(3),
    difficulty_title=pattern(4),
    difficulty_3_selected=pattern(5),
    difficulty_confirm=pattern(6),
    prepare_battle=pattern(7),
    battle_start=pattern(8),
    auto_off=pattern(19),
    result_confirm=pattern(10),
    victory_title=pattern(20),
    victory_close=pattern(21),
    public_recruit=pattern(12),
    public_title=pattern(13),
    public_confirm=pattern(14),
    public_recruited=pattern(15),
    campfire_idle=pattern(16),
    expedition_list=pattern(17),
    back=pattern(18),
)


def screen_with(*items: tuple[np.ndarray, tuple[int, int]]) -> np.ndarray:
    screen = np.zeros(SIZE, dtype=np.uint8)
    for template, (x, y) in items:
        height, width = template.shape[:2]
        screen[y : y + height, x : x + width] = template
    return screen


def recorded_screen(name: str, group: str = "epic7_expedition") -> np.ndarray:
    path = ROOT / "tests" / "fixtures" / group / f"{name}.png"
    frame = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
    frame_geometry.require_render_frame(frame)
    return frame


def real_machine(state=ExpeditionState.HOME) -> ExpeditionStateMachine:
    return ExpeditionStateMachine(
        build_expedition_templates(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        ),
        initial_state=state,
    )


class ExpeditionStateMachineTests(unittest.TestCase):
    def machine(self, state=ExpeditionState.HOME):
        return ExpeditionStateMachine(
            TEMPLATES,
            initial_state=state,
        )

    def test_battle_adapter_maps_team_manual_and_result(self):
        machine = ExpeditionStateMachine(
            build_expedition_templates(
                ROOT / "games" / "epic7" / "templates" / "expedition"
            ),
            initial_state=ExpeditionState.TEAM,
        )

        team = machine.observe_battle(recorded_screen("team"), None)
        manual = machine.observe_battle(
            recorded_screen("battle_manual_waiting_live"), None
        )
        automatic = machine.observe_battle(recorded_screen("battle"), None)
        result = machine.observe_battle(recorded_screen("result"), None)

        self.assertTrue(team.pre_battle_visible)
        self.assertEqual(AutoBattleState.MANUAL, manual.auto_state)
        self.assertIsNotNone(manual.auto_point)
        self.assertEqual(AutoBattleState.AUTO, automatic.auto_state)
        self.assertTrue(automatic.battle_visible)
        self.assertTrue(result.result_visible)

    def test_battle_adapter_treats_dynamic_valid_frames_as_progress_without_hud(self):
        machine = self.machine(ExpeditionState.BATTLE)
        before = np.random.default_rng(1).integers(
            0, 256, SIZE, dtype=np.uint8
        )
        after = np.random.default_rng(2).integers(
            0, 256, SIZE, dtype=np.uint8
        )

        observation = machine.observe_battle(after, before)

        self.assertFalse(observation.battle_visible)
        self.assertTrue(observation.business_progress)
        self.assertEqual(AutoBattleState.UNKNOWN, observation.auto_state)

    def test_home_opens_my_wanted_posters(self):
        machine = self.machine()

        action = machine.next_action(screen_with((TEMPLATES.home, (1600, 928))))

        self.assertEqual("open-my-posters", action.name)
        self.assertEqual(ExpeditionState.HOME, machine.state)

    def test_pc_live_home_frame_opens_my_wanted_posters(self):
        """PC 赛季菜单正例须识别远征入口并继续打开传单。"""
        machine = real_machine()
        screen = recorded_screen("home_pc_live_20261204")

        self.assertTrue(machine.is_in_state(screen, ExpeditionState.HOME))
        action = machine.next_action(screen)
        self.assertEqual("open-my-posters", action.name)
        self.assertEqual(ExpeditionState.HOME, machine.state)

    def test_poster_list_selects_first_card_button_top_to_bottom(self):
        machine = self.machine(ExpeditionState.POSTERS)
        screen = screen_with(
            (TEMPLATES.poster_embark, (1050, 568)),
            (TEMPLATES.poster_embark, (1050, 228)),
        )

        action = machine.next_action(screen)

        self.assertEqual("select-first-poster", action.name)
        self.assertEqual((1074, 240), action.point)

    def test_bottom_right_global_embark_is_never_a_poster(self):
        machine = self.machine(ExpeditionState.POSTERS)
        screen = screen_with((TEMPLATES.poster_embark, (1760, 958)))

        with self.assertRaisesRegex(RuntimeError, "未识别到远征队出发按钮"):
            machine.next_action(screen)

    def test_empty_poster_list_is_resource_exhaustion(self):
        machine = self.machine(ExpeditionState.POSTERS)

        with self.assertRaises(PostersExhausted):
            machine.next_action(screen_with((TEMPLATES.empty_posters, (850, 428))))

    def test_home_recognizes_posters_list_when_home_button_absent(self):
        # 实机：状态仍是主页，但画面已是通缉传单列表（返回落点偏差/转场动画），
        # 主页锚点缺失。修复前会误判为未知画面进入唤醒死循环。
        machine = self.machine(ExpeditionState.HOME)
        screen = screen_with(
            (TEMPLATES.poster_embark, (517, 698)),
            (TEMPLATES.back, (0, 0)),
        )

        action = machine.next_action(screen)

        self.assertEqual("select-first-poster", action.name)
        self.assertEqual(ExpeditionState.POSTERS, machine.state)

    def test_posters_list_during_embark_animation_returns_none(self):
        # 实机帧 20260826_081147：列表标题+返回键已就位（~0.99），但“出发”
        # 按钮仍在滑入动画中未命中。修复前会抛 RuntimeError，导致转场失败。
        machine = self.machine(ExpeditionState.POSTERS)
        screen = screen_with(
            (TEMPLATES.expedition_list, (1100, 48)),
            (TEMPLATES.back, (0, 0)),
        )

        self.assertIsNone(machine.next_action(screen))

    def test_campfire_idle_relaxed_threshold_matches_real_drift_frame(self):
        # 实机帧 20260826_081022 中营地待机锚点仅 ~0.835，旧阈值 0.88 漏识。
        path = (
            ROOT
            / "runtime_diagnostics"
            / "epic7_expedition"
            / "20260826_081022_069178_unknown_before_wake.png"
        )
        if not path.exists():
            self.skipTest("real drift frame not available")
        templates = build_expedition_templates(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        )
        machine = ExpeditionStateMachine(templates, initial_state=ExpeditionState.OUTCOME)
        screen = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)

        self.assertIsNotNone(machine._locate(screen, "campfire_idle"))

    def test_phase_one_live_frame_confirms_without_switching_phase(self):
        """仅阶段一解锁且已选中时，须凭阶段文字、选中槽和确认按钮直接确认；第三阶段样本分数 0.1881（门槛 0.88），不发选第三阶段动作。"""
        machine = real_machine(ExpeditionState.DIFFICULTY)
        frame = recorded_screen("difficulty_pc_live_20261205_phase1")

        self.assertTrue(machine.is_in_state(frame, ExpeditionState.DIFFICULTY))
        self.assertTrue(machine.is_in_state(frame, ExpeditionState.DIFFICULTY_CONFIRM))
        action = machine.next_action(frame)
        self.assertEqual("confirm-difficulty-1", action.name)
        self.assertIn("阶段:1", action.reason)
        machine.commit(action, ExpeditionState.READY)
        self.assertEqual(ExpeditionState.READY, machine.state)

    def test_selected_stage_three_confirms_without_toggling(self):
        templates = build_expedition_templates(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        )
        machine = ExpeditionStateMachine(
            templates, initial_state=ExpeditionState.DIFFICULTY
        )

        action = machine.next_action(recorded_screen("difficulty_3_selected"))

        self.assertEqual("confirm-difficulty-3", action.name)
        self.assertEqual(ExpeditionState.DIFFICULTY, machine.state)

    # ---- 「阶段:N」槽位读取：选择优先级 / 回退 / 锁定与未知 ----------------------

    def _slot_patch(self, frame, cx, cy):
        return frame[cy - 41 : cy + 41, cx - 55 : cx + 55].copy()

    def _paint_slot(self, frame, cx, cy, patch):
        frame[cy - 41 : cy + 41, cx - 55 : cx + 55] = patch

    def _emu_slot_materials(self):
        emu = recorded_screen("difficulty_3_selected")
        pc = recorded_screen("difficulty_pc_live_20261205_phase1")
        # 模拟器第三阶段帧：槽1/槽2 是「可用」亮红爪痕，槽3 是「已选」白底。
        available = self._slot_patch(emu, 805, 676)
        selected = self._slot_patch(emu, 1115, 676)
        # PC 阶段一帧：槽2 是「锁定」压暗爪痕。
        locked = self._slot_patch(pc, 960, 636)
        # 弹窗内部没有控件的深色底，用来抹掉槽位、构造「未知」。
        blank = self._slot_patch(pc, 600, 636)
        return emu, available, selected, locked, blank

    def test_all_phases_unlocked_still_prefers_phase_three(self):
        emu, available, _selected, _locked, _blank = self._emu_slot_materials()
        frame = emu.copy()
        # 把已选的槽3 换成「可用」⇒ 三槽都可用、没有选中项。
        self._paint_slot(frame, 1115, 676, available)
        machine = real_machine(ExpeditionState.DIFFICULTY)

        action = machine.next_action(frame)

        self.assertEqual("select-difficulty-3", action.name)
        self.assertEqual(1115, action.point[0])
        self.assertLessEqual(abs(action.point[1] - 676), 6)

    def test_falls_back_to_phase_two_when_three_and_one_are_locked(self):
        emu, available, _selected, locked, _blank = self._emu_slot_materials()
        frame = emu.copy()
        self._paint_slot(frame, 1115, 676, locked)  # 第三阶段锁定
        self._paint_slot(frame, 805, 676, locked)  # 第一阶段锁定
        machine = real_machine(ExpeditionState.DIFFICULTY)

        action = machine.next_action(frame)

        self.assertEqual("select-difficulty-2", action.name)
        self.assertEqual(960, action.point[0])
        self.assertLessEqual(abs(action.point[1] - 676), 6)

    def test_preselected_one_does_not_override_available_three(self):
        _emu, available, _selected, _locked, _blank = self._emu_slot_materials()
        frame = recorded_screen("difficulty_pc_live_20261205_phase1").copy()
        self._paint_slot(frame, 1115, 636, available)
        machine = real_machine(ExpeditionState.DIFFICULTY)

        self.assertFalse(machine.is_in_state(frame, ExpeditionState.DIFFICULTY_CONFIRM))
        self.assertEqual("select-difficulty-3", machine.next_action(frame).name)

    def test_two_selected_slots_are_conflicting_evidence(self):
        emu, _available, selected, _locked, _blank = self._emu_slot_materials()
        frame = emu.copy()
        self._paint_slot(frame, 805, 676, selected)
        machine = real_machine(ExpeditionState.DIFFICULTY)

        self.assertFalse(machine.is_in_state(frame, ExpeditionState.DIFFICULTY_CONFIRM))
        with self.assertRaisesRegex(SceneEvidenceUnconfirmed, "证据冲突"):
            machine.next_action(frame)

    def test_select_three_does_not_accept_phase_one_as_its_target(self):
        emu, available, _selected, _locked, _blank = self._emu_slot_materials()
        frame = emu.copy()
        self._paint_slot(frame, 1115, 676, available)
        machine = real_machine(ExpeditionState.DIFFICULTY)
        action = machine.next_action(frame)
        self.assertEqual("select-difficulty-3", action.name)

        low_phase = recorded_screen("difficulty_pc_live_20261205_phase1")
        self.assertIsNone(machine.action_target_state(low_phase, action))
        self.assertFalse(machine.action_source_visible(low_phase, action))

    def test_unknown_three_blocks_available_two(self):
        emu, _available, _selected, _locked, blank = self._emu_slot_materials()
        frame = emu.copy()
        self._paint_slot(frame, 1115, 676, blank)
        machine = real_machine(ExpeditionState.DIFFICULTY)

        with self.assertRaisesRegex(SceneEvidenceUnconfirmed, "读不出可确认的阶段"):
            machine.next_action(frame)

    def test_unknown_slots_stop_at_the_popup_instead_of_guessing(self):
        emu, _available, _selected, _locked, blank = self._emu_slot_materials()
        frame = emu.copy()
        for cx in (805, 960, 1115):
            self._paint_slot(frame, cx, 676, blank)
        machine = real_machine(ExpeditionState.DIFFICULTY)

        self.assertTrue(machine.is_in_state(frame, ExpeditionState.DIFFICULTY))
        self.assertFalse(machine.is_in_state(frame, ExpeditionState.DIFFICULTY_CONFIRM))
        with self.assertRaisesRegex(SceneEvidenceUnconfirmed, "读不出可确认的阶段"):
            machine.next_action(frame)

    def test_matching_confirm_text_with_grey_surface_cannot_submit(self):
        frame = recorded_screen("difficulty_pc_live_20261205_phase1").copy()
        strip = frame[910:931, 1083:1167]
        strip[:] = cv2.cvtColor(strip, cv2.COLOR_RGB2GRAY)[:, :, None]
        machine = real_machine(ExpeditionState.DIFFICULTY)

        self.assertIsNotNone(machine._locate(frame, "difficulty_confirm"))
        self.assertTrue(machine.is_in_state(frame, ExpeditionState.DIFFICULTY))
        self.assertFalse(machine.is_in_state(frame, ExpeditionState.DIFFICULTY_CONFIRM))
        with self.assertRaisesRegex(SceneEvidenceUnconfirmed, "确认条件"):
            machine.next_action(frame)

    def test_selected_phase_without_enabled_confirm_is_not_submitted(self):
        frame = recorded_screen("difficulty_pc_live_20261205_phase1").copy()
        frame[780:1080, 800:1300] = frame[600:620, 400:420].mean(axis=(0, 1))
        machine = real_machine(ExpeditionState.DIFFICULTY)

        self.assertFalse(machine.is_in_state(frame, ExpeditionState.DIFFICULTY_CONFIRM))
        with self.assertRaisesRegex(UnrecognizedScreen, "弹窗未确认"):
            machine.next_action(frame)

    def test_departure_action_does_not_advance_before_target_is_confirmed(self):
        machine = self.machine(ExpeditionState.POSTERS)

        action = machine.next_action(
            screen_with((TEMPLATES.poster_embark, (517, 698)))
        )

        self.assertEqual("select-first-poster", action.name)
        self.assertEqual(ExpeditionState.POSTERS, machine.state)

    def test_one_public_recruit_cycle_counts_only_after_return_home(self):
        machine = self.machine(ExpeditionState.READY)

        def act(screen, target):
            action = machine.next_action(screen)
            machine.commit(action, target)
            return action.name

        self.assertEqual("prepare-battle", act(
            screen_with((TEMPLATES.prepare_battle, (1650, 928))), ExpeditionState.TEAM
        ))
        self.assertEqual("battle-start", act(
            screen_with((TEMPLATES.battle_start, (1400, 928))), ExpeditionState.BATTLE
        ))
        self.assertEqual(0, machine.completed_cycles)
        self.assertEqual("confirm-result", act(
            screen_with((TEMPLATES.result_confirm, (1700, 928))), ExpeditionState.OUTCOME
        ))
        self.assertEqual("public-recruit", act(
            screen_with((TEMPLATES.public_recruit, (900, 928))), ExpeditionState.RECRUIT_CONFIRM
        ))
        self.assertEqual("confirm-public-recruit", act(screen_with(
            (TEMPLATES.public_title, (850, 298)),
            (TEMPLATES.public_confirm, (930, 748)),
        ), ExpeditionState.RECRUIT_RETURN))
        self.assertEqual("return-from-expedition", act(screen_with(
            (TEMPLATES.public_recruited, (950, 948)),
            (TEMPLATES.back, (45, 18)),
        ), ExpeditionState.RETURNING))
        self.assertEqual(0, machine.completed_cycles)
        self.assertEqual("return-to-expedition-home", act(screen_with(
            (TEMPLATES.expedition_list, (1250, 128)),
            (TEMPLATES.back, (45, 18)),
        ), ExpeditionState.HOME))
        self.assertEqual(1, machine.completed_cycles)
        self.assertEqual(ExpeditionState.HOME, machine.state)

    def test_prepare_battle_may_land_directly_on_the_battle_page(self):
        """准备战斗可直接进入战斗（已保存队伍时）；四张真实局内帧均满足 battle_scene_visible，须作为合法转场目标。"""
        machine = real_machine(ExpeditionState.READY)
        action = machine.next_action(recorded_screen("ready"))

        self.assertEqual("prepare-battle", action.name)
        self.assertEqual(
            (ExpeditionState.TEAM, ExpeditionState.BATTLE),
            action.target_states,
        )

        # 队伍页仍优先判 TEAM（走原来的流程）
        self.assertEqual(
            ExpeditionState.TEAM,
            machine.action_target_state(recorded_screen("team"), action),
        )
        # 战斗页判 BATTLE
        self.assertEqual(
            ExpeditionState.BATTLE,
            machine.action_target_state(recorded_screen("battle"), action),
        )
        machine.commit(action, ExpeditionState.BATTLE)
        self.assertEqual(ExpeditionState.BATTLE, machine.state)

    def test_quick_team_page_is_recognized_by_its_switch_control(self):
        """队伍页的快速战斗变体：`battle_start` 只剩 0.1378，靠切换控件才认得出来。

        全库 197 张夹具里切换控件过阈的只有 2 张（0.9883 / 1.0000），其余最高 0.5577。
        认不出这一页，`next_action` 里已有的「切回普通战斗」分支就永远走不到。
        """
        machine = real_machine(ExpeditionState.TEAM)
        quick = recorded_screen("team_quick_battle_live_20260918", "epic7_story")

        self.assertIsNone(machine._locate(quick, "battle_start"))
        self.assertTrue(machine.is_quick_battle_team_page(quick))
        self.assertTrue(machine.is_in_state(quick, ExpeditionState.TEAM))

        action = machine.next_action(quick)
        # 切换控件不是开战按钮：先切回普通战斗，下一轮才发真正的 battle-start。
        self.assertEqual("switch-to-normal-battle", action.name)
        self.assertFalse(action.starts_battle)
        self.assertEqual(
            (ExpeditionState.TEAM, ExpeditionState.BATTLE), action.target_states
        )

        # 反例：远征自己的准备战斗 / 队伍选择两页不得误判成快速页
        for name in ("ready", "team"):
            with self.subTest(fixture=name):
                self.assertFalse(
                    machine.is_quick_battle_team_page(recorded_screen(name))
                )

    def test_campfire_idle_is_woken_without_advancing_outcome_state(self):
        machine = self.machine(ExpeditionState.OUTCOME)

        action = machine.next_action(
            screen_with((TEMPLATES.campfire_idle, (800, 98)))
        )

        self.assertEqual("wake-campfire-ui", action.name)
        self.assertEqual((1000, 548), action.point)
        self.assertEqual(ExpeditionState.OUTCOME, machine.state)
        self.assertTrue(machine.is_in_state(
            screen_with((TEMPLATES.campfire_idle, (800, 98))),
            ExpeditionState.OUTCOME,
        ))

    def test_campfire_idle_is_woken_before_returning_from_recruitment(self):
        machine = self.machine(ExpeditionState.RECRUIT_RETURN)

        action = machine.next_action(
            screen_with((TEMPLATES.campfire_idle, (800, 98)))
        )

        self.assertEqual("wake-campfire-ui", action.name)
        self.assertEqual((1000, 548), action.point)
        self.assertEqual(ExpeditionState.RECRUIT_RETURN, machine.state)
        self.assertTrue(machine.is_in_state(
            screen_with((TEMPLATES.campfire_idle, (800, 98))),
            ExpeditionState.RECRUIT_RETURN,
        ))

    def test_preview_does_not_mutate_state_or_count(self):
        machine = self.machine()

        action, outcome = machine.preview(screen_with((TEMPLATES.home, (1600, 928))))

        self.assertEqual("open-my-posters", action.name)
        self.assertEqual((ExpeditionState.HOME, 0), outcome)
        self.assertEqual(ExpeditionState.HOME, machine.state)
        self.assertEqual(0, machine.completed_cycles)

    def test_current_templates_load_without_uncaptured_optional_branches(self):
        templates = build_expedition_templates(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        )

        # 空传单与其他必要模板均须装配；当前远征无可选模板。
        self.assertIsNotNone(templates.empty_posters)
        self.assertEqual(frozenset(), ExpeditionStateMachine._OPTIONAL_TEMPLATES)

    def test_empty_posters_matches_the_live_empty_list_and_nothing_else(self):
        """空传单正例 empty_posters_live.png（来源诊断帧 20261003_193135_215503_no_transition_open-my-posters）；持有传单的 posters.png 与其余反例不得命中。"""
        templates = build_expedition_templates(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        )
        machine = ExpeditionStateMachine(templates)
        region = machine._REGIONS["empty_posters"]

        fixture_dir = ROOT / "tests" / "fixtures" / "epic7_expedition"
        positive = fixture_dir / "empty_posters_live.png"
        screen = cv2.cvtColor(cv2.imread(str(positive)), cv2.COLOR_BGR2RGB)
        match = find_best_template(
            screen, templates.empty_posters, region=region, reference_size=(1920, 1080)
        )
        self.assertIsNotNone(match)
        self.assertGreater(match.score, 0.88)

        for path in sorted(fixture_dir.glob("*.png")):
            if path == positive:
                continue
            with self.subTest(fixture=path.name):
                other = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
                best = find_best_template(
                    other, templates.empty_posters, region=region, reference_size=(1920, 1080)
                )
                self.assertLess(best.score, 0.88)

    def test_empty_poster_list_stops_as_resource_exhaustion_on_the_live_frame(self):
        """端到端：现场帧上的 `next_action` 必须抛出 `PostersExhausted`。

        ⚠️ 断言到「依据」而不只是「抛没抛」：判据失灵时这里**不会报错**，
        只会返回 None 继续空等 —— 那正是实机发生的形态。所以额外断言机器
        确实认到了这个锚点。
        """
        templates = build_expedition_templates(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        )
        machine = ExpeditionStateMachine(templates, initial_state=ExpeditionState.POSTERS)
        screen = cv2.cvtColor(
            cv2.imread(
                str(
                    ROOT
                    / "tests"
                    / "fixtures"
                    / "epic7_expedition"
                    / "empty_posters_live.png"
                )
            ),
            cv2.COLOR_BGR2RGB,
        )

        self.assertIsNotNone(machine._locate(screen, "empty_posters"))
        with self.assertRaises(PostersExhausted):
            machine.next_action(screen)

    def test_poster_text_replaces_a_missed_empty_template_without_stopping_an_active_list(self):
        template_dir = ROOT / "games" / "epic7" / "templates" / "expedition"
        templates = dataclasses.replace(
            build_expedition_templates(template_dir), empty_posters=pattern(3),
        )
        machine = ExpeditionStateMachine(templates, initial_state=ExpeditionState.POSTERS)
        empty = recorded_screen("empty_posters_live")

        self.assertIsNone(machine._locate(empty, "empty_posters"))
        self.assertTrue(machine.is_in_state(empty, ExpeditionState.POSTERS))
        with self.assertRaises(PostersExhausted):
            machine.next_action(empty)

        active = recorded_screen("posters")
        self.assertEqual("select-first-poster", machine.next_action(active).name)

    def test_home_recognition_ignores_changed_wanted_poster_badge(self):
        templates = build_expedition_templates(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        )
        machine = ExpeditionStateMachine(
            templates, initial_state=ExpeditionState.RETURNING
        )
        path = (
            ROOT
            / "tests"
            / "fixtures"
            / "epic7_expedition"
            / "home_changed_badge.png"
        )
        screen = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)

        self.assertTrue(machine.is_in_state(screen, ExpeditionState.HOME))
        self.assertEqual(0, machine.completed_cycles)

    def test_recorded_current_client_pages_match_their_states(self):
        templates = build_expedition_templates(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        )
        machine = ExpeditionStateMachine(templates)

        cases = (
            ("home", ExpeditionState.HOME),
            ("posters", ExpeditionState.POSTERS),
            ("difficulty_3_selected", ExpeditionState.DIFFICULTY_CONFIRM),
            ("ready", ExpeditionState.READY),
            ("team", ExpeditionState.TEAM),
            ("battle", ExpeditionState.BATTLE),
            ("result", ExpeditionState.RESULT),
            ("outcome_public", ExpeditionState.OUTCOME),
            ("public_confirm", ExpeditionState.RECRUIT_CONFIRM),
            ("recruited", ExpeditionState.RECRUIT_RETURN),
            ("expedition_list", ExpeditionState.RETURNING),
        )
        for fixture_name, state in cases:
            with self.subTest(fixture=fixture_name, state=state):
                self.assertTrue(machine.is_in_state(recorded_screen(fixture_name), state))

    def test_recorded_campfire_idle_produces_only_the_safe_wake_click(self):
        templates = build_expedition_templates(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        )
        machine = ExpeditionStateMachine(
            templates, initial_state=ExpeditionState.RECRUIT_RETURN
        )

        action = machine.next_action(recorded_screen("campfire_idle"))

        self.assertEqual("wake-campfire-ui", action.name)
        self.assertEqual((1000, 548), action.point)

    def test_public_recruit_derived_mask_keeps_exact_original_measurements(self):
        from auto_game_unified.core.matcher import find_template, matching_backend
        from auto_game_unified.games.epic7.template_paths import resolve_template_dir

        region = (800, 848, 500, 232)
        x, y, w, h = region
        lower = np.array([0, 0, 145])
        upper = np.array([179, 105, 255])

        def bright(pixels):
            return cv2.inRange(cv2.cvtColor(pixels, cv2.COLOR_RGB2HSV), lower, upper)

        for backend in ("emulator", "pc"):
            with self.subTest(backend=backend), matching_backend(backend):
                root = resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend)
                machine = ExpeditionStateMachine(build_expedition_templates(root / "expedition"),
                                                 initial_state=ExpeditionState.OUTCOME)
                template = machine.templates.public_recruit
                negatives = (
                    "battle", "battle_auto_already_on_live", "battle_manual_waiting_live", "campfire_idle",
                    "difficulty_3_selected", "difficulty_pc_live_20261205_phase1", "empty_posters_live",
                    "expedition_list", "home", "home_changed_badge", "home_pc_live_20261204", "posters",
                    "posters_nonempty_pc_live_20261205", "public_confirm", "ready", "recruited",
                    "result", "team", "victory_popup_live",
                )
                for name, expected in (("outcome_public", 1.0),
                                       ("outcome_public_highlighted", .9139097332954407),
                                       *((name, None) for name in negatives)):
                    with self.subTest(frame=name):
                        frame = recorded_screen(name)
                        derived = bright(frame)
                        local = bright(frame[y:y+h, x:x+w])
                        np.testing.assert_array_equal(derived[y:y+h, x:x+w], local)
                        # Full-size grayscale is not a game original, even
                        # though its valid source was an original RGB frame.
                        self.assertIsNone(find_template(derived, bright(template), .85, region, (1920, 1080)))
                        actual = machine._locate_bright_foreground(frame, template, "public_recruit")
                        independent = find_template(local, bright(template), .85, (0, 0, w, h), (w, h))
                        if expected is None:
                            self.assertIsNone(actual)
                            self.assertIsNone(independent)
                        else:
                            self.assertIsNotNone(actual)
                            self.assertEqual((1062, 993), actual.center)
                            self.assertAlmostEqual(expected, actual.score, places=5)
                            self.assertIsNotNone(independent)
                            self.assertEqual(actual.center, (x+independent.center[0], y+independent.center[1]))
                            self.assertAlmostEqual(actual.score, independent.score, places=6)
                        with self.assertRaises(ValueError):
                            machine._locate_bright_foreground(derived, template, "public_recruit")

    def test_current_highlighted_public_recruit_button_is_recognized(self):
        templates = build_expedition_templates(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        )
        machine = ExpeditionStateMachine(
            templates, initial_state=ExpeditionState.OUTCOME
        )

        action = machine.next_action(recorded_screen("outcome_public_highlighted"))

        self.assertEqual("public-recruit", action.name)
        self.assertEqual(ExpeditionState.OUTCOME, machine.state)

    def test_battle_page_never_enables_auto_battle_by_itself(self):
        """手动布局与自动布局的局内帧均移交战斗监督，不由状态机重复发开自动动作；白闪背景 battle_anchor 在正常战斗帧得分 0.5080（门槛 0.88），不可作为唯一验收依据。"""
        machine = real_machine(ExpeditionState.BATTLE)

        for name in ("battle_manual_waiting_live", "battle"):
            with self.subTest(fixture=name):
                screen = recorded_screen(name)
                self.assertIsNone(machine.next_action(screen))
                self.assertIsNone(machine.preview(screen)[0])

        live = recorded_screen("battle_auto_already_on_live")
        self.assertIsNone(machine.next_action(live))

    def test_victory_popup_skips_public_recruitment(self):
        templates = build_expedition_templates(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        )
        machine = ExpeditionStateMachine(
            templates, initial_state=ExpeditionState.OUTCOME
        )

        action = machine.next_action(recorded_screen("victory_popup_live"))

        self.assertEqual("close-expedition-victory", action.name)
        self.assertEqual(ExpeditionState.OUTCOME, machine.state)


class OptionalTemplateGuardTests(unittest.TestCase):
    """必要模板缺失必须明确失败，不能将资源缺失解释为画面未命中。"""

    def test_locator_refuses_a_missing_template_that_is_not_whitelisted(self):
        """未登记为可选的模板若为 None，`_locate` 必须**报错点名**，不许静默。

        反向喂违规：把 `empty_posters` 粗暴置 None（模拟模板被删）⇒ 必须红。
        """
        templates = build_expedition_templates(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        )
        broken = dataclasses.replace(templates, empty_posters=None)
        machine = ExpeditionStateMachine(broken)

        with self.assertRaisesRegex(RuntimeError, "empty_posters"):
            machine._locate(np.zeros(SIZE, dtype=np.uint8), "empty_posters")

    def test_every_template_is_now_required(self):
        """远征当前没有可选模板；任何必要模板缺失须报告名称并失败关闭。"""
        templates = build_expedition_templates(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        )
        self.assertEqual(frozenset(), ExpeditionStateMachine._OPTIONAL_TEMPLATES)

        # 逐个把模板置 None，`_locate` 都必须报错（拿两个不同锚点演示）。
        for name in ("empty_posters", "victory_title", "campfire_idle"):
            with self.subTest(anchor=name):
                broken = dataclasses.replace(templates, **{name: None})
                machine = ExpeditionStateMachine(broken)
                with self.assertRaisesRegex(RuntimeError, name):
                    machine._locate(np.zeros(SIZE, dtype=np.uint8), name)

    def test_whitelist_matches_the_evidence_profile(self):
        """`_OPTIONAL_TEMPLATES` 必须与证据画像的 `required` 逐字一致。

        两处各写一份是刻意的（一个管加载、一个管校验），但没有钉子就会漂移。
        """
        profile = build_expedition_evidence(
            ROOT / "games" / "epic7" / "templates" / "expedition"
        )
        from_evidence = {
            name for name, atom in profile.atoms.items() if not atom.required
        }

        self.assertEqual(
            from_evidence, set(ExpeditionStateMachine._OPTIONAL_TEMPLATES)
        )


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_expedition_activity_tab_empty_posters_and_return(monkeypatch, tmp_path, backend):
    from auto_game_unified.tests.fixture_images import require_original_frame
    from auto_game_unified.tests.test_shared_pc_business_replay import _replay_expedition_empty_posters

    require_original_frame(monkeypatch)
    _replay_expedition_empty_posters(monkeypatch, tmp_path, backend)


if __name__ == "__main__":
    unittest.main()


# ---- 2026-12-04 现场：赛季菜单的「远征队」卡（原仓库诊断帧，未入库）--------
PC_SEASON_LIVE = (
    ROOT / "runtime_logs" / "pc-visual-migration" / "round3-20261204"
    / "expedition-season-pc-095058.png"
)
NAV_TEMPLATES = ROOT / "games" / "epic7" / "templates"


def _navigator():
    import types

    from auto_game_unified.games.epic7.navigation import (
        Epic7Navigator,
        build_navigation_templates,
    )
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    root = resolve_template_dir(NAV_TEMPLATES, "pc")
    return Epic7Navigator(
        build_navigation_templates(root), types.SimpleNamespace(now=lambda: 0.0),
        template_root=root,
    )


def _live_screen(path: Path) -> np.ndarray:
    raw = cv2.imread(str(path), cv2.IMREAD_COLOR)
    assert raw is not None, f"读不到现场帧 {path}"
    rgb = cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)
    frame_geometry.require_render_frame(rgb)
    return rgb


class PcSeasonEntryTests(unittest.TestCase):
    """09:50 实跑：赛季菜单报「缺少 expedition_entry」，卡其实就在画面里。

    原样 0.7606 不过阈，同一行的「远征队」文字佐证后匹配 0.9434；
    页面身份仍是赛季菜单，入口只负责点在哪张卡上。
    """

    def setUp(self) -> None:
        if not PC_SEASON_LIVE.is_file():
            self.skipTest("本机没有 2026-12-04 的 PC 赛季菜单帧")
        self.screen = _live_screen(PC_SEASON_LIVE)
        self.navigator = _navigator()

    def test_the_live_season_menu_offers_the_expedition_card(self) -> None:
        with matching_backend("pc"):
            entry = self.navigator._locate(self.screen, "expedition_entry")
            page = self.navigator.observe(self.screen).name

        assert entry is not None
        # 「远征队」卡在「星座考验」与「降临」之间，落点必须在卡片内。
        assert 960 <= entry.center[0] < 1384 and 315 <= entry.center[1] < 410
        assert page == "season_menu"

    def test_a_season_menu_without_the_card_cannot_be_entered(self) -> None:
        covered = self.screen.copy()
        # 只盖掉那一张卡（「星座考验」与「降临」之间），其余卡片保持原样：
        # 若判据认的是别的卡，这条就会失败。
        covered[230:510, 870:1300] = self.screen[230:510, 1400:1830]

        with matching_backend("pc"):
            assert self.navigator._locate(covered, "expedition_entry") is None


def test_content_actions_land_on_physical_points():
    templates = build_expedition_templates(
        ROOT / "games" / "epic7" / "templates" / "expedition"
    )
    machine = ExpeditionStateMachine(templates, initial_state=ExpeditionState.POSTERS)

    action = machine.next_action(recorded_screen("posters"))

    assert action is not None and action.name == "select-first-poster"
    assert action.frame_size == frame_geometry.RENDER_SIZE
    assert frame_geometry.is_content_point(action.point)
