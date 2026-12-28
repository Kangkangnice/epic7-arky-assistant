from dataclasses import replace
import itertools
from pathlib import Path
import unittest
from unittest.mock import MagicMock

import cv2
import numpy as np
from PIL import Image

from auto_game_unified.tests.arena_selected_observation import controlled_selected_screen
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.battle_supervisor import BattleOutcome
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7.arena import (
    Action,
    ArenaOutcome,
    ArenaRunner,
    ArenaState,
    ArenaStateMachine,
    FreeRefreshCooling,
    NoEligibleOpponent,
    build_templates,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def _npc_machine() -> ArenaStateMachine:
    return ArenaStateMachine(build_templates(TEMPLATES))


def _settled(*screens: np.ndarray, repeat: int = 3) -> list[np.ndarray]:
    """把每种画面连放三帧，模拟「画面已经落定」。

    刷新等待器只认落定的帧：首帧没有可比的前一帧、只当参照，之后要连续两帧
    没有可辨认的变化才允许下结论 ⇒ 一种画面至少三帧。单帧画面代表还在动。
    """
    return [screen for screen in screens for _ in range(repeat)]


def fixture(name: str) -> np.ndarray:
    image = np.asarray(Image.open(FIXTURES / f"{name}.png").convert("RGB"))
    frame_geometry.require_render_frame(image)
    return image


class ArenaRunnerTests(unittest.TestCase):
    def test_capture_failure_propagates_without_click_or_stale_frame_recovery(self):
        original = np.zeros((1080, 1920, 3), dtype=np.uint8)
        invalid = np.zeros((1080, 1919, 3), dtype=np.uint8)
        for preceding in ((), (original,)):
            with self.subTest(previous_success=bool(preceding)):
                frames = iter((*preceding, invalid))
                clicked = []
                machine = MagicMock()
                machine.resumed_from = None
                machine.state = ArenaState.LIST
                machine.completed_cycles = 0
                machine.preview.return_value = Action("select-opponent", (100, 100)), None
                sleep = MagicMock()
                runtime = Runtime(lambda frames=frames: next(frames), clicked.append, emit=lambda _: None)
                runner = ArenaRunner(machine, runtime, sleep=sleep)
                with self.assertRaisesRegex(SceneEvidenceUnconfirmed, "原图取图通道收到不兼容画面"):
                    runner.run(max_cycles=1)
                self.assertEqual(machine.preview.call_count, len(preceding))
                self.assertEqual(sleep.call_count, len(preceding))
                machine.next_action.assert_not_called()
                self.assertEqual(clicked, [])

    def test_transition_failure_log_reports_machine_wait_scores(self):
        """失败行区分未测和最近一次状态机测得的三项分数。"""
        machine = _npc_machine()
        lines: list[str] = []
        runner = ArenaRunner(
            machine,
            Runtime(lambda: None, lambda *_: None, emit=lines.append),
            sleep=lambda seconds: None,
        )
        action = Action(
            "start-quick-battle",
            (1257, 1045),
            source_state=ArenaState.TEAM,
            target_states=(ArenaState.QUICK_WAIT, ArenaState.BATTLE, ArenaState.RESULT),
        )

        runner._log_transition_failed(action, 1, "diag")
        self.assertIn("等待页=未取得测量", lines[-1])
        self.assertNotIn("邻域255", lines[-1])

        machine._quick_wait_last_scores = (0.612, 18.0, 0.41)
        runner._log_transition_failed(action, 1, "diag")
        line = lines[-1]
        self.assertIn("等待页最近测量=", line)
        self.assertIn("上边框0.612", line)
        self.assertIn("邻域18", line)
        self.assertIn("火焰0.410", line)

    def test_quick_battle_transition_probe_logs_wait_scores_every_two_seconds(self):
        """开战转场期间每 2 秒打一行等待页得分，覆盖「失败日志只剩最后一张图」的空档。"""
        machine = _npc_machine()
        machine._quick_wait_last_scores = (0.41, 120.0, 0.05)
        clock = [100.0]
        lines: list[str] = []
        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: None,
                lambda *_: None,
                emit=lines.append,
                monotonic=lambda: clock[0],
            ),
            sleep=lambda seconds: None,
        )
        action = Action(
            "start-quick-battle",
            (1257, 1045),
            source_state=ArenaState.TEAM,
            target_states=(ArenaState.QUICK_WAIT, ArenaState.BATTLE, ArenaState.RESULT),
        )

        runner._log_transition_start(action)
        runner._on_transition_poll(action, None, True)
        probes = [line for line in lines if "等待页探测" in line]
        self.assertEqual([], probes)

        clock[0] += 2.5
        runner._on_transition_poll(action, None, True)
        probes = [line for line in lines if "等待页探测" in line]
        self.assertEqual(1, len(probes))
        self.assertIn("上边框0.410(需0.90)", probes[0])
        self.assertIn("邻域120(需<=40)", probes[0])
        self.assertIn("火焰0.050(需0.35)", probes[0])
        self.assertIn("已等待=2秒", probes[0])

        runner._on_transition_poll(action, None, False)
        clock[0] += 10.0
        runner._on_transition_poll(action, None, True)
        probes = [line for line in lines if "等待页探测" in line]
        self.assertEqual(2, len(probes))

    def test_challenge_retries_same_click_when_selected_source_remains(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            initial_state=ArenaState.SELECTED,
        )
        selected = controlled_selected_screen(self)
        action = machine.next_action(selected)
        team = fixture("normal_battle_ready_live_20260826")
        clock = [0.0]
        clicks: list[tuple[int, int]] = []
        times = []

        def click(point):
            clicks.append(point)
            times.append(clock[0])

        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: selected if len(clicks) < 2 else team,
                click, emit=lambda line: None, monotonic=lambda: clock[0],
            ),
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
            poll_seconds=0.5,
        )

        runner.runtime.capture()
        runner._execute_transition(action)

        self.assertEqual([action.point, action.point], clicks)
        self.assertGreaterEqual(times[1] - times[0], 5.0)
        self.assertEqual(ArenaState.TEAM, machine.state)

    def test_challenge_retries_at_fresh_coordinate_not_old_point(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES), initial_state=ArenaState.SELECTED,
        )
        selected = controlled_selected_screen(self)
        team = fixture("normal_battle_ready_live_20260826")
        current = machine.next_action(selected)
        old = replace(current, point=(10, 10))
        clock = [0.0]
        clicks = []
        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: selected if len(clicks) < 2 else team,
                clicks.append, emit=lambda _: None, monotonic=lambda: clock[0],
            ),
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
            poll_seconds=0.5,
        )
        runner.runtime.capture()
        runner._execute_transition(old)
        self.assertEqual([old.point, current.point], clicks)
        self.assertEqual(ArenaState.TEAM, machine.state)

    def test_first_target_frame_blocks_retry_even_when_source_also_matches(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            initial_state=ArenaState.SELECTED,
        )
        selected = controlled_selected_screen(self)
        action = machine.next_action(selected)
        screens = iter([selected, selected, fixture("normal_battle_ready_live_20260826"), fixture("normal_battle_ready_live_20260826")])
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(lambda: next(screens), clicks.append, emit=lambda _: None),
            sleep=lambda _: None,
        )
        # 模拟目标与来源判据重叠，不允许在目标第一帧补点。
        from unittest.mock import patch

        with patch.object(machine, "action_source_visible", return_value=True):
            runner.runtime.capture()
            runner._execute_transition(action)

        self.assertEqual([action.point], clicks)
        self.assertEqual(ArenaState.TEAM, machine.state)

    def test_challenge_does_not_reclick_after_selected_source_disappears(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            initial_state=ArenaState.SELECTED,
        )
        selected = controlled_selected_screen(self)
        action = machine.next_action(selected)
        loading = np.zeros_like(selected)
        screens = iter([selected, loading, loading, fixture("normal_battle_ready_live_20260826"), fixture("normal_battle_ready_live_20260826")])
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(lambda: next(screens), clicks.append, emit=lambda line: None),
            sleep=lambda seconds: None,
        )

        runner.runtime.capture()
        runner._execute_transition(action)

        self.assertEqual([action.point], clicks)
        self.assertEqual(ArenaState.TEAM, machine.state)

    def test_challenge_requires_two_consecutive_target_frames_before_commit(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            initial_state=ArenaState.SELECTED,
        )
        selected = controlled_selected_screen(self)
        action = machine.next_action(selected)
        loading = np.zeros_like(selected)
        screens = iter(
            [selected, fixture("normal_battle_ready_live_20260826"), loading, fixture("normal_battle_ready_live_20260826"), fixture("normal_battle_ready_live_20260826")]
        )
        runner = ArenaRunner(
            machine,
            Runtime(lambda: next(screens), lambda point: None, emit=lambda line: None),
            sleep=lambda seconds: None,
        )

        runner.runtime.capture()
        runner._execute_transition(action)

        self.assertEqual(ArenaState.TEAM, machine.state)

    def test_result_confirmation_retries_and_counts_after_stable_list(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            initial_state=ArenaState.RESULT,
        )
        action = machine.next_action(fixture("result_defeat_live_20260925"))
        result, lobby = fixture("result_defeat_live_20260925"), fixture("weekly_reward_claimed_live_20261117")
        clock = [0.0]
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: result if len(clicks) < 2 else lobby,
                clicks.append, emit=lambda line: None, monotonic=lambda: clock[0],
            ),
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
            poll_seconds=0.5,
        )

        runner.runtime.capture()
        runner._execute_transition(action)

        self.assertEqual([action.point, action.point], clicks)
        self.assertEqual(ArenaState.LIST, machine.state)
        self.assertEqual(1, machine.completed_cycles)

    def test_ticket_purchase_retries_only_while_purchase_popup_remains(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            initial_state=ArenaState.BATTLE,
        )
        popup, team = fixture("friendship_ticket_offer_live_20260826"), fixture("normal_battle_ready_live_20260826")
        current = machine.next_action(popup)
        action = replace(current, point=(10, 10))
        clock = [0.0]
        clicks: list[tuple[int, int]] = []
        times = []

        def click(point):
            clicks.append(point)
            times.append(clock[0])

        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: popup if len(clicks) < 2 else team,
                click, emit=lambda line: None, monotonic=lambda: clock[0],
            ),
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
            poll_seconds=0.5,
        )

        runner.runtime.capture()
        runner._execute_transition(action)

        self.assertEqual([action.point, current.point], clicks)
        self.assertGreaterEqual(times[1] - times[0], 5)
        self.assertEqual(ArenaState.TEAM, machine.state)

    def test_refresh_confirms_once_and_requires_stable_safe_list_from_all_failed_roster(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        failed = fixture("failed_first_opponent").copy()
        first_x, first_y, first_width, first_height = machine._OPPONENT_STATUS_REGIONS[0]
        failed_row = failed[
            first_y : first_y + first_height,
            first_x : first_x + first_width,
        ].copy()
        for region in machine._OPPONENT_STATUS_REGIONS[1:]:
            x, y, width, height = region
            failed[y : y + height, x : x + width] = cv2.resize(
                failed_row,
                (width, height),
            )
        action = machine.next_action(failed)
        screens = iter([failed, *_settled(fixture("free_refresh_confirm_live_20260814"), fixture("weekly_reward_claimed_live_20261117"))])
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(lambda: next(screens), clicks.append, emit=lambda line: None),
            sleep=lambda seconds: None,
        )
        runner.runtime.capture()
        runner.runtime.click(action.point, action.name)

        self.assertTrue(runner._wait_until_safe_list(action, source_list=failed))
        self.assertEqual([action.point, (1230, 748)], clicks)

    def test_committed_battle_returns_control_to_result_state(self):
        machine = MagicMock()
        machine.state = ArenaState.BATTLE
        # 结算页的胜负判读是这一趟的副作用（见 ArenaRunner._record_outcome）；
        # 本用例只关心状态回到 RESULT，所以给替身一个明确的「认不出」。
        machine.observe_outcome.return_value = ArenaOutcome.UNKNOWN
        supervisor = MagicMock()
        supervisor.run.return_value = BattleOutcome.RESULT_REACHED
        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
                lambda point: None,
            ),
            battle_supervisor=supervisor,
            sleep=lambda seconds: None,
        )

        runner._run_committed_battle(cycle=1)

        supervisor.run.assert_called_once_with(machine.observe_battle, cycle=1)
        self.assertEqual(ArenaState.RESULT, machine.state)

    def test_pre_battle_business_handoff_keeps_battle_state_for_ticket_handling(self):
        machine = MagicMock()
        machine.state = ArenaState.BATTLE
        supervisor = MagicMock()
        supervisor.run.return_value = BattleOutcome.PRE_BATTLE_BUSINESS
        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
                lambda point: None,
            ),
            battle_supervisor=supervisor,
            sleep=lambda seconds: None,
        )

        runner._run_committed_battle(cycle=1)

        self.assertEqual(ArenaState.BATTLE, machine.state)

    def test_quick_battle_click_retries_when_quick_page_remains(self):
        """来源仍是快速页时按基类口径补点（最多 4 次），不原地干等。"""
        quick = fixture("quick_battle_selected_live_20260826")
        machine = ArenaStateMachine(
            build_templates(TEMPLATES), initial_state=ArenaState.TEAM
        )
        machine.quick_battle_enabled = True
        action = machine.next_action(quick)
        screens = iter(
            [quick, quick, quick, fixture("battle_manual_stuck_live_20260814"), fixture("battle_manual_stuck_live_20260814")]
        )
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(lambda: next(screens), clicks.append, emit=lambda line: None),
            sleep=lambda seconds: None,
        )
        runner._current_action = action

        runner.runtime.capture()
        runner._execute_transition(action)

        self.assertEqual(2, len(clicks))
        self.assertEqual({action.point}, set(clicks))
        self.assertEqual(ArenaState.BATTLE, machine.state)

    def test_quick_battle_can_land_directly_on_result(self):
        quick = fixture("quick_battle_selected_live_20260826")
        machine = ArenaStateMachine(
            build_templates(TEMPLATES), initial_state=ArenaState.TEAM
        )
        machine.quick_battle_enabled = True
        action = machine.next_action(quick)
        screens = iter(
            [quick, quick, fixture("result_defeat_live_20260925"), fixture("result_defeat_live_20260925")]
        )
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(lambda: next(screens), clicks.append, emit=lambda line: None),
            sleep=lambda seconds: None,
        )
        runner._current_action = action

        runner.runtime.capture()
        runner._execute_transition(action)

        self.assertEqual([action.point], clicks)
        self.assertEqual(ArenaState.RESULT, machine.state)

    def test_controlled_selected_cycle_clicks_each_action_once(self):
        machine = ArenaStateMachine(
            build_templates(TEMPLATES),
            choose_opponent=lambda safe: safe[0],
        )
        selected = controlled_selected_screen(self)
        visual_state = "weekly_reward_claimed_live_20261117"
        clicks: list[tuple[int, int]] = []

        def capture():
            return selected if visual_state == "controlled-selected" else fixture(visual_state)

        def click(point):
            nonlocal visual_state
            clicks.append(point)
            visual_state = {
                (751, 357): "controlled-selected",
                (958, 994): "normal_battle_ready_live_20260826",
                (1258, 991): "battle_manual_stuck_live_20260814",
                (1693, 41): "result_defeat_live_20260925",
                (1748, 996): "weekly_reward_claimed_live_20261117",
            }.get(point, visual_state)

        runtime = Runtime(capture, click)
        runner = ArenaRunner(machine, runtime, sleep=lambda _: None)

        completed = runner.run(max_cycles=1)

        self.assertEqual(1, completed)
        self.assertEqual(
            [(751, 357), (958, 994), (1258, 991), (1693, 41), (1748, 996)],
            clicks,
        )

    def test_refresh_waits_for_a_list_with_a_safe_opponent(self):
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.completed_cycles = 0
        refresh = Action("refresh-opponents", (1344, 225))
        machine.preview.return_value = (refresh, None)
        machine.next_action.return_value = refresh
        machine.is_in_state.return_value = False
        clicks = []
        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: np.full((1080, 1920, 3), 30, dtype=np.uint8),
                clicks.append,
                emit=lambda line: None,
            ),
            sleep=lambda seconds: None,
        )

        def refreshed(action: Action, *, source_list: np.ndarray | None) -> bool:
            machine.completed_cycles = 1
            return True

        runner._wait_until_safe_list = MagicMock(side_effect=refreshed)

        completed = runner.run(max_cycles=1)

        self.assertEqual(1, completed)
        self.assertEqual([(1344, 225)], clicks)
        runner._wait_until_safe_list.assert_called_once()
        self.assertEqual(refresh, runner._wait_until_safe_list.call_args.args[0])
        source = runner._wait_until_safe_list.call_args.kwargs["source_list"]
        self.assertEqual((1080, 1920, 3), source.shape)
        self.assertTrue(np.all(source == 30))
        self.assertEqual(ArenaState.LIST, machine.state)

    def test_safe_list_waiter_requires_both_list_and_available_opponent(self):
        machine = MagicMock()
        machine.is_in_state.return_value = True
        machine.has_safe_opponent.side_effect = [False, True, True]
        confirmation = np.full((1080, 1920, 3), 10, dtype=np.uint8)
        roster = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        machine.free_refresh_confirm.side_effect = lambda frame: (
            MagicMock(center=(1230, 748), score=1.0) if frame is confirmation else None
        )
        machine.paid_refresh_confirm.return_value = None
        machine._refresh_point.return_value = (1344, 173)
        machine._capture_point.side_effect = lambda point: point
        frames = iter(_settled(confirmation, roster, confirmation, roster))
        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: next(frames),
                lambda point: None,
                emit=lambda line: None,
            ),
            sleep=lambda seconds: None,
        )
        action = Action("refresh-opponents", (1344, 173))
        source = np.full((1080, 1920, 3), 5, dtype=np.uint8)
        self.assertTrue(runner._wait_until_safe_list(action, source_list=source))
        # 只在「画面已落定」的帧上判：首帧没有可比的前一帧，第二帧才落定，
        # 所以是「落定那两帧各判一次」，不是「每帧都判」。
        self.assertEqual(2, machine.has_safe_opponent.call_count)

    def test_safe_list_waiter_confirms_free_refresh_then_accepts_new_list(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        confirmation = fixture("free_refresh_confirm_live_20260814")
        screens = iter(_settled(confirmation, fixture("weekly_reward_claimed_live_20261117")))
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: next(screens),
                clicks.append,
                emit=lambda line: None,
            ),
            sleep=lambda seconds: None,
        )

        source = fixture("failed_first_opponent")
        action = Action("refresh-opponents", machine._refresh_point(source),
                        source_state=ArenaState.LIST, target_states=(ArenaState.LIST,))
        self.assertTrue(runner._wait_until_safe_list(action, source_list=source))
        self.assertEqual(1, len(clicks))
        self.assertTrue(1160 <= clicks[0][0] <= 1300)
        self.assertTrue(718 <= clicks[0][1] <= 778)


    def test_safe_list_waiter_spends_gold_only_up_to_limit(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        confirmation = fixture("gold_refresh_confirm_live_20261207")
        screens = iter(_settled(confirmation, fixture("weekly_reward_claimed_live_20261117")))
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: next(screens),
                clicks.append,
                emit=lambda line: None,
            ),
            sleep=lambda seconds: None,
            refresh_mode="gold",
            max_gold_refreshes=1,
        )

        source = fixture("failed_first_opponent")
        action = Action("refresh-opponents", machine._refresh_point(source),
                        source_state=ArenaState.LIST, target_states=(ArenaState.LIST,))
        self.assertTrue(runner._wait_until_safe_list(action, source_list=source))
        self.assertEqual(1, len(clicks))
        self.assertEqual(1, machine.gold_refresh_count)

    def test_gold_refresh_ignores_previous_list_after_confirmation_closes(self):
        machine = MagicMock()
        machine.gold_refresh_count = 0
        source = np.full((1080, 1920, 3), 20, dtype=np.uint8)
        confirmation = np.full_like(source, 10)
        outside_roster = source.copy()
        outside_roster[:, :600] = 90
        new_batch = source.copy()
        for cy in (338, 531):
            for cx in (917, 1045):
                new_batch[cy-56:cy+56, cx-56:cx+56] = 90
        machine._opponent_region.side_effect = ArenaStateMachine._opponent_region
        machine._native_refresh_has_new_roster.side_effect = (
            lambda before, after: ArenaStateMachine._native_refresh_has_new_roster(machine, before, after)
        )
        from auto_game_unified.core.supervisor import meaningful_change
        assert meaningful_change(source, outside_roster)
        assert not machine._native_refresh_has_new_roster(source, outside_roster)
        assert machine._native_refresh_has_new_roster(source, new_batch)
        machine.free_refresh_confirm.return_value = None
        machine.paid_refresh_confirm.side_effect = (
            lambda frame: MagicMock(center=(90, 50), score=1.0)
            if frame is confirmation else None
        )
        machine.is_in_state.side_effect = lambda frame, _: frame is not confirmation
        machine.has_safe_opponent.return_value = True
        clicks = []

        def capture():
            yield from _settled(confirmation)
            yield from _settled(source, outside_roster, repeat=5)
            self.assertEqual(0, machine.gold_refresh_count)
            yield from _settled(new_batch, repeat=5)

        frames = capture()
        runner = ArenaRunner(
            machine,
            Runtime(lambda: next(frames), clicks.append, emit=lambda _: None),
            sleep=lambda _: None, refresh_mode="gold", max_gold_refreshes=1,
        )
        action = Action("refresh-opponents", (80, 40))
        self.assertTrue(runner._wait_until_safe_list(action, source_list=source))
        self.assertEqual([(90, 50)], clicks)
        self.assertEqual(1, machine.gold_refresh_count)
        machine.has_safe_opponent.assert_called_once()
        self.assertIs(new_batch, machine.has_safe_opponent.call_args.args[0])

    def test_safe_list_waiter_stops_when_gold_limit_is_reached(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        confirmation = fixture("gold_refresh_confirm_live_20261207")
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: confirmation,
                clicks.append,
                emit=lambda line: None,
            ),
            sleep=lambda seconds: None,
            refresh_mode="gold",
            max_gold_refreshes=0,
        )

        source = fixture("weekly_reward_claimed_live_20261117")
        action = Action("refresh-opponents", machine._refresh_point(source),
                        source_state=ArenaState.LIST, target_states=(ArenaState.LIST,))
        with self.assertRaises(NoEligibleOpponent):
            runner._wait_until_safe_list(action, source_list=source)
        self.assertEqual([], clicks)
        self.assertEqual(0, machine.gold_refresh_count)

    def test_safe_list_waiter_refreshes_again_when_new_batch_still_rejected(self):
        """刷一批查一批：新一批仍全被名单否掉就继续刷，不是刷一次就停。"""
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.gold_refresh_count = 0
        action = Action("refresh-opponents", (1344, 173))
        machine._refresh_point.return_value = action.point
        machine._capture_point.side_effect = lambda point: point
        confirm_screen = np.full((1080, 1920, 3), 10, dtype=np.uint8)
        failed_screen = np.full((1080, 1920, 3), 20, dtype=np.uint8)
        safe_screen = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        confirm_mark = MagicMock()
        confirm_mark.center = (1200, 800)
        confirm_mark.score = 0.9
        machine.free_refresh_confirm.return_value = None
        machine.paid_refresh_confirm.side_effect = (
            lambda screen: confirm_mark if screen is confirm_screen else None
        )
        machine.is_in_state.return_value = True
        machine.has_safe_opponent.side_effect = lambda screen: screen is safe_screen
        # 真实「能打但全被名单否掉」场景：来源判据看不到失败列表，不能靠它继续刷
        machine.action_source_visible.return_value = False
        screens = iter(_settled(confirm_screen, failed_screen, confirm_screen, safe_screen))
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(lambda: next(screens), clicks.append, emit=lambda line: None),
            sleep=lambda seconds: None,
            refresh_mode="gold",
            max_gold_refreshes=3,
        )
        runner._TIMEOUT_SECONDS = {**runner._TIMEOUT_SECONDS, ArenaState.LIST: 10}

        self.assertTrue(runner._wait_until_safe_list(action, source_list=np.full((1080, 1920, 3), 5, dtype=np.uint8)))
        self.assertEqual(2, machine.gold_refresh_count)
        self.assertEqual([action.point], [c for c in clicks if c == action.point])

    def test_safe_list_waiter_keeps_refreshing_until_gold_limit(self):
        """每次确认后重新查列表，仍无合适对手就继续刷，次数用尽按业务空态收工。"""
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.gold_refresh_count = 0
        action = Action("refresh-opponents", (1344, 173))
        machine._refresh_point.return_value = action.point
        machine._capture_point.side_effect = lambda point: point
        confirm_screen = np.full((1080, 1920, 3), 10, dtype=np.uint8)
        failed_screen = np.full((1080, 1920, 3), 20, dtype=np.uint8)
        confirm_mark = MagicMock()
        confirm_mark.center = (1200, 800)
        confirm_mark.score = 0.9
        machine.free_refresh_confirm.return_value = None
        machine.paid_refresh_confirm.side_effect = (
            lambda screen: confirm_mark if screen is confirm_screen else None
        )
        machine.is_in_state.return_value = True
        machine.has_safe_opponent.return_value = False
        # 真实「能打但全被名单否掉」场景：来源判据看不到失败列表，不能靠它继续刷
        machine.action_source_visible.return_value = False
        screens = iter(_settled(confirm_screen, failed_screen, confirm_screen, np.full_like(failed_screen, 30)))
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(lambda: next(screens), clicks.append, emit=lambda line: None),
            sleep=lambda seconds: None,
            refresh_mode="gold",
            max_gold_refreshes=2,
        )
        runner._TIMEOUT_SECONDS = {**runner._TIMEOUT_SECONDS, ArenaState.LIST: 10}

        with self.assertRaises(NoEligibleOpponent):
            runner._wait_until_safe_list(action, source_list=np.full((1080, 1920, 3), 5, dtype=np.uint8))
        self.assertEqual(2, machine.gold_refresh_count)
        # 金币预算耗尽后不再试探免费刷新；调用方已发首批，这里仅开第二批。
        self.assertEqual(
            [action.point],
            [c for c in clicks if c == action.point],
        )

    def test_free_refresh_keeps_going_when_new_batch_still_rejected(self):
        """免费模式真机场景：确认免费刷新后新一批仍全否，要继续刷而不是停。"""
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.gold_refresh_count = 0
        action = Action("refresh-opponents", (1344, 173))
        machine._refresh_point.return_value = action.point
        machine._capture_point.side_effect = lambda point: point
        confirm_screen = np.full((1080, 1920, 3), 10, dtype=np.uint8)
        failed_screen = np.full((1080, 1920, 3), 20, dtype=np.uint8)
        safe_screen = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        confirm_mark = MagicMock()
        confirm_mark.center = (1230, 800)
        confirm_mark.score = 0.999
        machine.free_refresh_confirm.side_effect = (
            lambda screen: confirm_mark if screen is confirm_screen else None
        )
        machine.paid_refresh_confirm.return_value = None
        machine.is_in_state.return_value = True
        machine.has_safe_opponent.side_effect = lambda screen: screen is safe_screen
        machine.action_source_visible.return_value = False
        screens = iter(_settled(confirm_screen, failed_screen, confirm_screen, safe_screen))
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(lambda: next(screens), clicks.append, emit=lambda line: None),
            sleep=lambda seconds: None,
        )
        runner._TIMEOUT_SECONDS = {**runner._TIMEOUT_SECONDS, ArenaState.LIST: 10}

        self.assertTrue(runner._wait_until_safe_list(action, source_list=np.full((1080, 1920, 3), 5, dtype=np.uint8)))
        self.assertEqual(0, machine.gold_refresh_count)
        self.assertEqual([action.point], [c for c in clicks if c == action.point])

    def test_animation_frames_do_not_produce_a_verdict(self):
        """翻牌动画在「有一行可用」和「全否」之间跳时，不判、不点，等落定才收结论。

        真机证据（2026-12-07 22:15:01 / 22:15:33）：刷新后三秒内的帧会读出一行
        「可用」，下一帧又全否。动画帧里英雄立绘没画完，认不出的头像按 `judge_row`
        不计入任何一边 ⇒ 名单被静默放宽。所以这一批必须在画面落定后才下结论。
        """
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.gold_refresh_count = 0
        action = Action("refresh-opponents", (1344, 173))
        machine._refresh_point.return_value = action.point
        machine._capture_point.side_effect = lambda point: point
        confirm_screen = np.full((1080, 1920, 3), 10, dtype=np.uint8)
        failed_screen = np.full((1080, 1920, 3), 20, dtype=np.uint8)
        safe_screen = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        confirm_mark = MagicMock()
        confirm_mark.center = (1230, 800)
        confirm_mark.score = 0.999
        machine.free_refresh_confirm.return_value = None
        machine.paid_refresh_confirm.side_effect = (
            lambda screen: confirm_mark if screen is confirm_screen else None
        )
        machine.is_in_state.return_value = True
        machine.has_safe_opponent.side_effect = lambda screen: screen is safe_screen
        machine.action_source_visible.return_value = False
        screens = iter(
            [
                *_settled(confirm_screen),
                # 翻牌动画：每帧都在变，一帧「可用」夹在两帧「全否」之间
                safe_screen, failed_screen, safe_screen, failed_screen,
                # 落定：这一批确实全否
                *_settled(failed_screen),
                # 新一批落定后有一行可用
                *_settled(confirm_screen),
                *_settled(safe_screen),
            ]
        )
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(lambda: next(screens), clicks.append, emit=lambda line: None),
            sleep=lambda seconds: None,
            refresh_mode="gold",
            max_gold_refreshes=5,
        )
        runner._TIMEOUT_SECONDS = {**runner._TIMEOUT_SECONDS, ArenaState.LIST: 10}

        self.assertTrue(runner._wait_until_safe_list(action, source_list=np.full((1080, 1920, 3), 5, dtype=np.uint8)))
        # 动画里那一帧「可用」不产生成功结论，也不打断这一批：只点 1 次刷新。
        self.assertEqual([action.point], [c for c in clicks if c == action.point])
        self.assertEqual(2, machine.gold_refresh_count)

    def test_free_mode_stops_without_clicking_when_free_cooling_shows_gold_confirm(self):
        """免费模式遇金币框（免费冷却未到）：不点、按业务空态收工，绝不花金币。"""
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.gold_refresh_count = 0
        action = Action("refresh-opponents", (1344, 173))
        machine._refresh_point.return_value = action.point
        machine._capture_point.side_effect = lambda point: point
        gold_screen = np.full((1080, 1920, 3), 10, dtype=np.uint8)
        gold_mark = MagicMock()
        gold_mark.center = (1230, 800)
        gold_mark.score = 0.999
        machine.free_refresh_confirm.return_value = None
        machine.paid_refresh_confirm.return_value = gold_mark
        runner = ArenaRunner(
            machine,
            Runtime(lambda: gold_screen, lambda point: None, emit=lambda line: None),
            sleep=lambda seconds: None,
        )

        with self.assertRaises(FreeRefreshCooling):
            runner._wait_until_safe_list(action, source_list=np.full((1080, 1920, 3), 5, dtype=np.uint8))
        self.assertEqual(0, machine.gold_refresh_count)

    def test_gold_mode_can_spend_all_five_gold_refreshes(self):
        """金币上限 5：确认框连点计数按批重置，能连刷 6 批、花满 5 次金币才停。"""
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.gold_refresh_count = 0
        action = Action("refresh-opponents", (1344, 173))
        machine._refresh_point.return_value = action.point
        machine._capture_point.side_effect = lambda point: point
        confirm_screen = np.full((1080, 1920, 3), 10, dtype=np.uint8)
        failed_screen = np.full((1080, 1920, 3), 20, dtype=np.uint8)
        confirm_mark = MagicMock()
        confirm_mark.center = (1230, 800)
        confirm_mark.score = 0.999
        machine.free_refresh_confirm.return_value = None
        machine.paid_refresh_confirm.side_effect = (
            lambda screen: confirm_mark if screen is confirm_screen else None
        )
        machine.is_in_state.return_value = True
        machine.has_safe_opponent.return_value = False
        machine.action_source_visible.return_value = False
        # 每批：2 帧确认框 + 2 帧失败列表，共 6 批
        screens = iter(_settled(*(frame for value in range(20, 80, 10)
                                  for frame in (confirm_screen, np.full_like(failed_screen, value)))))
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(lambda: next(screens), clicks.append, emit=lambda line: None),
            sleep=lambda seconds: None,
            refresh_mode="gold",
            max_gold_refreshes=5,
        )
        runner._TIMEOUT_SECONDS = {**runner._TIMEOUT_SECONDS, ArenaState.LIST: 10}

        with self.assertRaises(NoEligibleOpponent):
            runner._wait_until_safe_list(action, source_list=np.full((1080, 1920, 3), 5, dtype=np.uint8))
        self.assertEqual(5, machine.gold_refresh_count)
        # 5 次金币 = 首批由调用方点 + 这里再点 4 次；第 6 批不再点
        # （金币已花满，不再拿最后一次去试探是不是免费）。
        self.assertEqual(
            4, len([c for c in clicks if c == action.point])
        )

    def test_refresh_window_covers_every_batch(self):
        """等待窗口按批数推导，必须装得下「批数 × 单批耗时」。

        2026-12-07 22:15:37 那次报错就是窗口写死 40 秒、只装下 4 批；23:02 实跑
        六批各 16 秒（等落定要多两帧，比改前贵），第一版窗口 95 秒只差 1 秒没够。
        这条是纯算术，不碰真实时钟 —— 现有等待器用例都把超时改成 10、sleep 换
        空函数，这类缺陷在它们眼里不存在。
        """
        measured_batch_seconds = 16.0
        machine = MagicMock()
        runtime = Runtime(lambda: None, lambda point: None, emit=lambda line: None)
        gold = ArenaRunner(
            machine,
            runtime,
            sleep=lambda seconds: None,
            refresh_mode="gold",
            max_gold_refreshes=5,
        )
        self.assertGreaterEqual(
            gold._refresh_window_seconds(),
            (1 + 5) * measured_batch_seconds,
        )
        free = ArenaRunner(machine, runtime, sleep=lambda seconds: None)
        self.assertGreaterEqual(
            free._refresh_window_seconds(),
            2 * measured_batch_seconds,
        )

    def test_refresh_batch_timeout_is_independent_of_total_batch_allowance(self):
        clock = [0.0]
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.gold_refresh_count = 0
        action = Action("refresh-opponents", (1344, 173))
        machine._refresh_point.return_value = action.point
        machine._capture_point.side_effect = lambda point: point
        frames = itertools.cycle([
            np.full((1080, 1920, 3), 10, dtype=np.uint8),
            np.full((1080, 1920, 3), 100, dtype=np.uint8),
        ])
        clicks = []
        runtime = Runtime(
            lambda: next(frames), clicks.append, emit=lambda _: None,
            monotonic=lambda: clock[0],
        )
        runner = ArenaRunner(
            machine, runtime,
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
            poll_seconds=0.5, refresh_mode="gold", max_gold_refreshes=5,
        )
        self.assertFalse(runner._wait_until_safe_list(action, source_list=np.full((1080, 1920, 3), 5, dtype=np.uint8)))
        self.assertEqual(30.0, clock[0])
        self.assertEqual([], clicks)
        self.assertEqual(0, machine.gold_refresh_count)

    def test_new_refresh_batch_gets_its_own_observation_window(self):
        clock = [0.0]
        batch_clicks = []
        confirmations = []
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.gold_refresh_count = 0
        confirmation = np.full((1080, 1920, 3), 10, dtype=np.uint8)
        mark = MagicMock(center=(1230, 748), score=1.0)
        machine.free_refresh_confirm.side_effect = lambda frame: mark if frame is confirmation else None
        machine.paid_refresh_confirm.return_value = None
        machine.is_in_state.return_value = True
        action = Action("refresh-opponents", (1344, 173))
        machine._refresh_point.return_value = action.point
        machine._capture_point.side_effect = lambda point: point
        rejected = np.full((1080, 1920, 3), 20, dtype=np.uint8)
        safe = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        moving = itertools.cycle([
            np.full((1080, 1920, 3), 100, dtype=np.uint8),
            np.full((1080, 1920, 3), 200, dtype=np.uint8),
        ])

        def capture():
            # Every batch has its own actual confirmation receipt.
            if len(confirmations) == len(batch_clicks):
                return confirmation
            if not batch_clicks:
                return next(moving) if clock[0] < 20 else rejected
            return next(moving) if clock[0] - batch_clicks[-1] < 20 else safe

        def click(point):
            if point == action.point:
                batch_clicks.append(clock[0])
            else:
                assert point == mark.center
                confirmations.append(clock[0])

        machine.has_safe_opponent.side_effect = lambda frame: frame is safe
        runtime = Runtime(
            capture, click, emit=lambda _: None,
            monotonic=lambda: clock[0],
        )
        runner = ArenaRunner(
            machine, runtime,
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
            poll_seconds=0.5, refresh_mode="gold", max_gold_refreshes=5,
        )
        self.assertTrue(runner._wait_until_safe_list(action, source_list=np.full((1080, 1920, 3), 5, dtype=np.uint8)))
        self.assertEqual(1, len(batch_clicks))
        self.assertEqual(2, len(confirmations))
        self.assertGreater(clock[0], 30)
        self.assertLess(clock[0] - batch_clicks[0], 30)
        self.assertEqual(0, machine.gold_refresh_count)
        machine.commit.assert_called_once_with(action, ArenaState.LIST)

    def test_batches_exhausted_finishes_as_resource_stop_not_failure(self):
        """批次用尽是业务空态：收成 resource_exhausted，不抛 RuntimeError、不留失败诊断。

        2026-12-07 17:28:43 的日志把「今天名单条件下没对手」写成了
        ``原异常类型=NoEligibleOpponent`` 的失败（退出码 1），就是因为
        ``NoEligibleOpponent`` 从 run() 直接冒到了 main 的 ``except BaseException``。
        """
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.completed_cycles = 2
        refresh = Action("refresh-opponents", (1344, 225))
        machine.preview.return_value = (refresh, None)
        machine.next_action.return_value = refresh
        runtime = MagicMock()
        runtime.dry_run = False
        runtime.diagnostic_dir = Path("diagnostics")
        runtime.capture.return_value = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        runner = ArenaRunner(
            machine,
            runtime,
            sleep=lambda seconds: None,
            refresh_mode="gold",
            max_gold_refreshes=5,
        )
        runner._wait_until_safe_list = MagicMock(
            side_effect=NoEligibleOpponent("刷新批次已用尽（6/6），仍无安全对手")
        )

        completed = runner.run(max_cycles=5)

        self.assertEqual(2, completed)
        self.assertTrue(runner.resource_exhausted)
        self.assertEqual(
            "刷新批次已用尽（6/6），仍无安全对手", runner.resource_reason
        )
        runtime.save_diagnostic.assert_not_called()

    def test_safe_list_waiter_clicks_persisted_free_confirmation_exactly_once(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        confirmation = fixture("free_refresh_confirm_live_20260814")
        clock = [0.0]
        times = []
        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: confirmation,
                lambda _: times.append(clock[0]),
                emit=lambda line: None,
                monotonic=lambda: clock[0],
            ),
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
            poll_seconds=0.5,
        )

        source = fixture("weekly_reward_claimed_live_20261117")
        action = Action("refresh-opponents", machine._refresh_point(source),
                        source_state=ArenaState.LIST, target_states=(ArenaState.LIST,))
        self.assertFalse(runner._wait_until_safe_list(action, source_list=source))
        self.assertEqual(1, len(times))

    def test_original_refresh_rejects_missing_or_unconfirmed_source(self):
        machine = MagicMock()
        machine._opponent_list_allowed.return_value = False
        action = Action("refresh-opponents", (1344, 173))
        source = np.full((1080, 1920, 3), 20, dtype=np.uint8)
        capture = MagicMock(return_value=source)
        clicks = []
        runner = ArenaRunner(machine, Runtime(capture, clicks.append), sleep=lambda _: None)

        self.assertFalse(runner._wait_until_safe_list())
        self.assertFalse(runner._wait_until_safe_list(action))
        self.assertFalse(runner._wait_until_safe_list(action, source_list=source))
        capture.assert_not_called()
        self.assertEqual([], clicks)

    def test_original_refresh_never_repeats_persisted_confirmation(self):
        # Pure controlled test, not a replacement for the real confirmation recording.
        machine = MagicMock()
        machine.gold_refresh_count = 0
        machine._opponent_list_allowed.return_value = True
        confirmation = np.full((1080, 1920, 3), 10, dtype=np.uint8)
        source = np.full((1080, 1920, 3), 20, dtype=np.uint8)
        mark = MagicMock(center=(1230, 748), score=1.0)
        machine.free_refresh_confirm.return_value = mark
        action = Action("refresh-opponents", (1344, 173))
        clock = [0.]
        clicks = []
        runtime = Runtime(lambda: confirmation, clicks.append, monotonic=lambda: clock[0],
                          emit=lambda _: None)
        runner = ArenaRunner(machine, runtime,
                             sleep=lambda seconds: clock.__setitem__(0, clock[0]+seconds),
                             poll_seconds=0.5)

        self.assertFalse(runner._wait_until_safe_list(action, source_list=source))
        self.assertEqual([(1230, 748)], clicks)
        self.assertEqual(0, machine.gold_refresh_count)
        machine.has_safe_opponent.assert_not_called()

    def test_refresh_confirmation_is_not_replayed_after_confirmed_list_exit(self):
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.gold_refresh_count = 0
        confirmation = np.full((1080, 1920, 3), 10, dtype=np.uint8)
        opponents = np.full((1080, 1920, 3), 100, dtype=np.uint8)
        mark = MagicMock(center=(1230, 800), score=1.0)
        machine.free_refresh_confirm.side_effect = (
            lambda screen: mark if screen is confirmation else None
        )
        machine.paid_refresh_confirm.return_value = None
        machine.is_in_state.side_effect = lambda screen, _: screen is opponents
        machine.has_safe_opponent.return_value = False
        clock = [0.0]
        clicks = []

        def capture():
            return opponents if 6 <= clock[0] < 10 else confirmation

        runner = ArenaRunner(
            machine,
            Runtime(
                capture, clicks.append, emit=lambda _: None,
                monotonic=lambda: clock[0],
            ),
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
            poll_seconds=0.5,
        )
        action = Action("refresh-opponents", (1344, 173))
        source = np.full((1080, 1920, 3), 5, dtype=np.uint8)
        self.assertFalse(runner._wait_until_safe_list(action, source_list=source))
        self.assertEqual([(1230, 800)], clicks)

    def test_refresh_that_never_produces_a_safe_opponent_stops_with_diagnostic(self):
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.completed_cycles = 0
        refresh = Action("refresh-opponents", (1344, 225))
        machine.preview.return_value = (refresh, None)
        machine.next_action.return_value = refresh
        machine.is_in_state.return_value = False
        runtime = MagicMock()
        runtime.dry_run = False
        runtime.diagnostic_dir = Path("diagnostics")
        runtime.capture.return_value = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        runtime.save_diagnostic.return_value = Path("refresh.png")
        runner = ArenaRunner(machine, runtime, sleep=lambda seconds: None)
        runner._TIMEOUT_SECONDS = {**runner._TIMEOUT_SECONDS, ArenaState.LIST: 0}
        runner._wait_until_safe_list = MagicMock(return_value=False)

        with self.assertRaisesRegex(RuntimeError, "未确认刷新后的对手列表可挑战"):
            runner.run(max_cycles=1)

        runtime.save_diagnostic.assert_called_once()


class ArenaWeeklyRewardRunnerTests(unittest.TestCase):
    """周奖励领取不换页，靠红点消失证伪；失败留诊断，不猜着连点。"""

    def test_claim_sets_the_one_shot_flag_after_red_dot_clears(self):
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.completed_cycles = 0
        machine.weekly_reward_checked = False
        claim = Action("claim-weekly-reward", (245, 696))
        machine.preview.return_value = (claim, None)
        machine.next_action.return_value = claim
        clicks: list[tuple[int, int]] = []
        runner = ArenaRunner(
            machine,
            Runtime(
                lambda: np.full((1080, 1920, 3), 30, dtype=np.uint8),
                clicks.append,
                emit=lambda line: None,
            ),
            sleep=lambda seconds: None,
        )

        def claimed(action: Action) -> bool:
            machine.completed_cycles = 1
            return True

        runner._wait_until_weekly_reward_claimed = MagicMock(side_effect=claimed)

        completed = runner.run(max_cycles=1)

        self.assertEqual(1, completed)
        self.assertEqual([(245, 696)], clicks)
        self.assertTrue(machine.weekly_reward_checked)
        runner._wait_until_weekly_reward_claimed.assert_called_once_with(claim)

    def test_waiter_requires_two_stable_frames_without_the_red_dot(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        action = Action("claim-weekly-reward", (245, 696))
        claimed = fixture("weekly_reward_claimed_live_20261117")
        screens = iter([claimed, claimed])
        runner = ArenaRunner(
            machine,
            Runtime(lambda: next(screens), lambda point: None, emit=lambda line: None),
            sleep=lambda seconds: None,
        )

        self.assertTrue(runner._wait_until_weekly_reward_claimed(action))

    def test_waiter_rejects_a_persistent_red_dot(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        action = Action("claim-weekly-reward", (245, 696))
        claimable = fixture("weekly_reward_claimable_live_20261117")
        runner = ArenaRunner(
            machine,
            Runtime(lambda: claimable, lambda point: None, emit=lambda line: None),
            sleep=lambda seconds: None,
        )
        runner._TIMEOUT_SECONDS = {**runner._TIMEOUT_SECONDS, ArenaState.LIST: 0}

        self.assertFalse(runner._wait_until_weekly_reward_claimed(action))
        self.assertFalse(machine.weekly_reward_checked)

    def test_claim_that_never_clears_stops_with_a_diagnostic(self):
        machine = MagicMock()
        machine.state = ArenaState.LIST
        machine.completed_cycles = 0
        machine.weekly_reward_checked = False
        claim = Action("claim-weekly-reward", (245, 696))
        machine.preview.return_value = (claim, None)
        machine.next_action.return_value = claim
        runtime = MagicMock()
        runtime.dry_run = False
        runtime.diagnostic_dir = Path("diagnostics")
        runtime.capture.return_value = np.full((1080, 1920, 3), 30, dtype=np.uint8)
        runtime.save_diagnostic.return_value = Path("claim.png")
        runner = ArenaRunner(machine, runtime, sleep=lambda seconds: None)
        runner._TIMEOUT_SECONDS = {**runner._TIMEOUT_SECONDS, ArenaState.LIST: 0}
        runner._wait_until_weekly_reward_claimed = MagicMock(return_value=False)

        with self.assertRaisesRegex(RuntimeError, "领取每周对战奖励后红点未消失"):
            runner.run(max_cycles=1)

        runtime.save_diagnostic.assert_called_once()
        self.assertFalse(machine.weekly_reward_checked)


if __name__ == "__main__":
    unittest.main()


class NpcTabTests(unittest.TestCase):
    """「交战对手」与「NPC对战」是同一页的两个页签，只差入口那一下点击。

    2026-11-16 用户口径：结算日「交战对手」页签变灰点不动，那就退回 NPC 对战；
    两者后面的选行 / 挑战 / 队伍选择 / 结算完全一样（实机逐帧核对过）。
    """

    def test_npc_tab_is_switched_back_to_challenge_first(self):
        machine = _npc_machine()
        action = machine.next_action(fixture("npc_list"))

        self.assertEqual("switch-to-challenge-tab", action.name)
        # 交战对手页签实测落点 (1661,176)。
        self.assertEqual((1661, 176), action.point)
        # 目标仍写列表：NPC 页也满足这条判据 ⇒ 点不动时转场照样成立，不报超时。
        self.assertEqual((ArenaState.LIST,), action.target_states)

    def test_after_the_tab_check_the_npc_page_plays_like_a_normal_list(self):
        """切不过去（结算日变灰）时，第二次问就该按 NPC 页直接选行。"""
        machine = _npc_machine()
        machine.next_action(fixture("npc_list"))
        action = machine.next_action(fixture("npc_list"))

        self.assertEqual("select-opponent", action.name)
        self.assertEqual(ArenaState.LIST, action.source_state)

    def test_a_normal_list_never_triggers_the_tab_switch(self):
        machine = _npc_machine()
        action = machine.next_action(fixture("weekly_reward_claimed_live_20261117"))

        self.assertEqual("select-opponent", action.name)

    def test_preview_does_not_consume_the_one_shot_tab_check(self):
        machine = _npc_machine()
        machine.preview(fixture("npc_list"))

        self.assertFalse(machine._npc_tab_checked)
        self.assertEqual(
            "switch-to-challenge-tab", machine.next_action(fixture("npc_list")).name
        )

    def test_the_machine_records_which_tab_the_round_came_from(self):
        """结算应保留玩家或 NPC 对战类别。"""
        npc_machine = _npc_machine()
        npc_machine.next_action(fixture("npc_list"))          # 先试切页签
        npc_machine.next_action(fixture("npc_list"))          # 切不过去 ⇒ 按 NPC 页选行

        normal_machine = _npc_machine()
        normal_machine.next_action(fixture("weekly_reward_claimed_live_20261117"))

        self.assertEqual({"npc"}, npc_machine.battle_kinds)
        self.assertEqual({"player"}, normal_machine.battle_kinds)

    def test_current_ranked_npc_list_selects_and_records_an_npc(self):
        screen = fixture("npc_ranked_list_pc_live_20261203")
        for backend in ("emulator", "pc"):
            with self.subTest(backend=backend), matching_backend(backend):
                self.assertTrue(_npc_machine()._on_npc_page(screen))
        with matching_backend("pc"):
            machine = _npc_machine()
            machine.opponent_source = "npc"
            action = machine.next_action(screen)
            self.assertEqual("select-opponent", action.name)
            self.assertEqual({"npc"}, machine.battle_kinds)

    def test_preview_does_not_pollute_the_battle_kinds(self):
        machine = _npc_machine()
        machine.preview(fixture("weekly_reward_claimed_live_20261117"))

        self.assertEqual(set(), machine.battle_kinds)

    def test_choosing_npc_switches_a_player_list_over_to_the_npc_tab(self):
        """设置里选「NPC 对战」后，停在交战对手页要先点「NPC对战」页签。"""
        machine = _npc_machine()
        machine.opponent_source = "npc"
        action = machine.next_action(fixture("weekly_reward_claimed_live_20261117"))

        self.assertEqual("switch-to-npc-tab", action.name)
        # npc_list.png 标定 NPC 页签落点 (1661,326)。
        self.assertEqual((1661, 326), action.point)
        self.assertEqual((ArenaState.LIST,), action.target_states)

    def test_choosing_npc_leaves_an_already_npc_page_alone(self):
        machine = _npc_machine()
        machine.opponent_source = "npc"
        action = machine.next_action(fixture("npc_list"))

        self.assertEqual("select-opponent", action.name)

    def test_the_tab_alignment_is_attempted_once_per_round(self):
        """点一次切不过去就按当前页签打，不许每帧都点。"""
        machine = _npc_machine()
        machine.opponent_source = "npc"
        machine.next_action(fixture("weekly_reward_claimed_live_20261117"))
        action = machine.next_action(fixture("weekly_reward_claimed_live_20261117"))

        self.assertEqual("select-opponent", action.name)

    def test_the_tab_is_never_touched_after_the_list_is_left(self):
        """队伍选择页上「不在 NPC 页」恒成立，不许因此去点右菜单。

        2026-11-21 实跑：选完对手进队伍选择后又点「NPC对战」，
        画面被点乱、转场超时，整条路线失败。
        """
        for source in ("npc", "player"):
            with self.subTest(source=source):
                machine = _npc_machine()
                machine.opponent_source = source
                machine.state = ArenaState.TEAM

                action = machine.next_action(fixture("normal_battle_ready_live_20260826"))

                self.assertNotEqual("switch-to-npc-tab", action.name)
                self.assertNotEqual("switch-to-challenge-tab", action.name)

    def test_player_preferences_are_disabled_on_the_npc_tab(self):
        """积分偏好与英雄名单只服务于玩家对战，不能套到 NPC 固定阵容上。"""
        machine = _npc_machine()
        machine.opponent_preference = "highest"
        frame = fixture("npc_list")

        self.assertFalse(machine._player_preferences_active(frame))
        self.assertEqual((None, None, None), machine.opponent_points(frame))
        ranked, _why = machine.rank_opponents(frame, [0, 1, 2])
        self.assertEqual([], ranked)

    def test_switching_tabs_disables_player_preferences_for_the_round(self):
        """显式切到 NPC、或试图从 NPC 切回玩家页，都不再用玩家偏好选人。"""
        for source, frame in (("npc", "weekly_reward_claimed_live_20261117"), ("player", "npc_list")):
            with self.subTest(source=source):
                machine = _npc_machine()
                machine.opponent_source = source
                machine.opponent_preference = "highest"
                action = machine.next_action(fixture(frame))

                self.assertIn(action.name, ("switch-to-npc-tab", "switch-to-challenge-tab"))
                self.assertTrue(machine._npc_fallback)
                self.assertFalse(machine._player_preferences_active(fixture(frame)))

    def test_missing_npc_title_still_requires_positive_tab_evidence(self):
        """原图页签亮条独立确证 NPC；没有标题模板也不把 NPC 当成玩家。"""
        templates = build_templates(TEMPLATES)
        without = replace(templates, npc_title=None)
        machine = ArenaStateMachine(without)
        screen = fixture("npc_list")

        self.assertEqual("npc", machine._confirmed_opponent_tab(screen))
        self.assertTrue(machine._on_npc_page(screen))
        self.assertFalse(machine._player_preferences_active(screen))
        action = machine.next_action(screen)
        self.assertEqual("switch-to-challenge-tab", action.name)
        self.assertEqual((1661, 176), action.point)
        self.assertEqual((ArenaState.LIST,), action.target_states)
        self.assertEqual((1920, 1080), action.frame_size)

        # Controlled negative: remove only the NPC strip, without inventing a
        # replacement genuine frame. Neither tab can then authorize a choice.
        ambiguous = screen.copy()
        ambiguous[268:383, 1501:1515] = 0
        machine = ArenaStateMachine(without)
        self.assertIsNone(machine._confirmed_opponent_tab(ambiguous))
        self.assertFalse(machine._player_preferences_active(ambiguous))
        with self.assertRaises(SceneEvidenceUnconfirmed):
            machine.next_action(ambiguous)
        self.assertIsNone(machine._selected_opponent)
