from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.battle_supervisor import BattleOutcome
from auto_game_unified.core.runtime import Runtime, StaminaExhausted
from auto_game_unified.games.epic7.repeat import (
    RepeatAction,
    RepeatRunner,
    RepeatState,
    RepeatStateMachine,
    build_repeat_templates,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_repeat"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "repeat"


def fixture(name: str):
    frame = cv2.cvtColor(
        cv2.imread(str(FIXTURES / f"{name}.png")), cv2.COLOR_BGR2RGB
    )
    frame_geometry.require_render_frame(frame)
    return frame


class RepeatRunnerTests(unittest.TestCase):
    def runner_for(self, names, *, clicks, supervisor, logs=None):
        screens = iter(fixture(name) for name in names for _ in range(2))
        return RepeatRunner(
            RepeatStateMachine(build_repeat_templates(TEMPLATES)),
            Runtime(
                lambda: next(screens),
                clicks.append,
                raw_landscape_capture=True,
                landscape_input_is_content=True,
                emit=(logs if logs is not None else []).append,
            ),
            sleep=lambda _: None,
            battle_supervisor=supervisor,
        )

    def test_committed_battle_returns_control_to_results_state(self):
        machine = MagicMock()
        machine.state = RepeatState.BATTLE
        supervisor = MagicMock()
        supervisor.run.return_value = BattleOutcome.RESULT_REACHED
        runner = RepeatRunner(
            machine,
            Runtime(
                lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
                lambda _: None,
                raw_landscape_capture=True,
                landscape_input_is_content=True,
            ),
            sleep=lambda _: None,
            battle_supervisor=supervisor,
        )

        runner._run_committed_battle(cycle=1)

        supervisor.run.assert_called_once_with(machine.observe_battle, cycle=1)
        self.assertEqual(RepeatState.RESULTS, machine.state)

    def test_pre_battle_stamina_handoff_keeps_battle_state(self):
        machine = MagicMock()
        machine.state = RepeatState.BATTLE
        supervisor = MagicMock()
        supervisor.run.return_value = BattleOutcome.PRE_BATTLE_BUSINESS
        runner = RepeatRunner(
            machine,
            Runtime(
                lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
                lambda _: None,
                raw_landscape_capture=True,
                landscape_input_is_content=True,
            ),
            sleep=lambda _: None,
            battle_supervisor=supervisor,
        )

        runner._run_committed_battle(cycle=1)

        self.assertEqual(RepeatState.BATTLE, machine.state)

    def test_visible_battle_after_business_handoff_resumes_supervision_without_click(self):
        machine = MagicMock()
        machine.state = RepeatState.BATTLE
        machine.completed_cycles = 0
        machine.preview.return_value = (None, (RepeatState.BATTLE, 0))
        machine.next_action.return_value = None
        supervisor = MagicMock()

        def finish_cycle(*args, **kwargs):
            machine.completed_cycles = 1
            return BattleOutcome.RESULT_REACHED

        supervisor.run.side_effect = finish_cycle
        clicks = []
        runner = RepeatRunner(
            machine,
            Runtime(
                lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
                clicks.append,
                raw_landscape_capture=True,
                landscape_input_is_content=True,
            ),
            sleep=lambda _: None,
            battle_supervisor=supervisor,
        )

        completed = runner.run(max_cycles=1)

        self.assertEqual(1, completed)
        self.assertEqual([], clicks)
        supervisor.run.assert_called_once_with(machine.observe_battle, cycle=1)

    def test_target_cycle_is_counted_without_clicking_replay(self):
        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        supervisor = MagicMock()
        supervisor.run.return_value = BattleOutcome.RESULT_REACHED
        runner = self.runner_for(
            ["team", "clear", "results", "replay"],
            clicks=clicks,
            supervisor=supervisor,
            logs=logs,
        )

        completed = runner.run(max_cycles=1)

        self.assertEqual(1, completed)
        self.assertEqual(2, len(clicks))
        self.assertFalse(any("动作=start_battle 坐标=" in line for line in logs))
        self.assertFalse(any("动作=replay 坐标=" in line for line in logs))
        supervisor.run.assert_called_once()

    def test_two_cycles_click_replay_once_then_continue(self):
        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        supervisor = MagicMock()
        supervisor.run.return_value = BattleOutcome.RESULT_REACHED
        runner = self.runner_for(
            [
                "team", "clear", "results", "replay",
                "team", "clear", "results", "replay",
            ],
            clicks=clicks,
            supervisor=supervisor,
            logs=logs,
        )

        completed = runner.run(max_cycles=2)

        self.assertEqual(2, completed)
        self.assertEqual(5, len(clicks))
        self.assertEqual(1, sum("动作=replay 坐标=" in line for line in logs))
        self.assertEqual(2, supervisor.run.call_count)

    def test_persistent_replay_does_not_finish_second_cycle_early(self):
        clicks = []
        logs = []
        supervisor = MagicMock()
        supervisor.run.return_value = BattleOutcome.RESULT_REACHED
        runner = self.runner_for(
            ["team", "clear", "results", "replay", "replay",
             "team", "clear", "results", "replay"],
            clicks=clicks, supervisor=supervisor, logs=logs,
        )
        self.assertEqual(2, runner.run(max_cycles=2))
        self.assertEqual(2, supervisor.run.call_count)
        self.assertEqual(1, sum("动作=replay 坐标=" in line for line in logs))

    def test_stamina_exhaustion_is_a_normal_resource_stop(self):
        machine = MagicMock()
        machine.state = RepeatState.TEAM
        machine.completed_cycles = 0
        machine.preview.side_effect = StaminaExhausted("no leaves")
        runner = RepeatRunner(
            machine,
            Runtime(
                lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
                lambda _: None,
                raw_landscape_capture=True,
                landscape_input_is_content=True,
                emit=lambda _: None,
            ),
            sleep=lambda _: None,
        )

        completed = runner.run(max_cycles=3)

        self.assertEqual(0, completed)
        self.assertTrue(runner.resource_exhausted)

    def test_stamina_confirm_persisting_after_four_clicks_is_resource_exhaustion(self):
        machine = MagicMock()
        machine.state = RepeatState.BATTLE
        machine.completed_cycles = 0
        action = RepeatAction("stamina_confirm", (1, 1), content_pixels=True)
        machine.preview.return_value = (action, (RepeatState.BATTLE, 0))
        machine.next_action.return_value = action
        clicks = []
        runner = RepeatRunner(
            machine,
            Runtime(
                lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
                clicks.append,
                raw_landscape_capture=True,
                landscape_input_is_content=True,
                emit=lambda _: None,
            ),
            sleep=lambda _: None,
        )
        runner._ACTION_RETRY_SECONDS = 0

        completed = runner.run(max_cycles=1)

        self.assertEqual(0, completed)
        self.assertTrue(runner.resource_exhausted)
        self.assertEqual(4, len(clicks))

    def test_dry_run_rejects_unknown_screen_without_polling(self):
        sleeps: list[float] = []
        with TemporaryDirectory() as directory:
            runner = RepeatRunner(
                RepeatStateMachine(build_repeat_templates(TEMPLATES)),
                Runtime(
                    lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
                    lambda _: None,
                    raw_landscape_capture=True,
                    landscape_input_is_content=True,
                    dry_run=True,
                    diagnostic_dir=Path(directory),
                ),
                sleep=sleeps.append,
            )

            with self.assertRaisesRegex(RuntimeError, r"空跑未识别画面\[开战前\]"):
                runner.run(max_cycles=1)

        self.assertEqual([], sleeps)


if __name__ == "__main__":
    unittest.main()
