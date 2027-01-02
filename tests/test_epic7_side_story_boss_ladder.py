"""支线 BOSS 难度阶梯与次数耗尽回归。

验证实际点击才推进档位、地狱级重复进行及次数耗尽判据排他性。
普通段耗尽直接走自然终点；BOSS 与据点的退场推进另由段落回归覆盖。
"""

from pathlib import Path
import unittest

import numpy as np
import pytest

from auto_game_unified.core.runtime import Runtime, StaminaExhausted
from auto_game_unified.games.epic7.side_story import (
    SideStoryCleared,
    SideStoryRunner,
    _SEG_BOSS,
    build_side_story_machine,
)
from auto_game_unified.tests.fixture_images import read_rgb_fixture as _load


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "side_story"
def boss_scene() -> np.ndarray:
    return _load(FIXTURES / "epic7_side_story_boss" / "boss_scene.png")


def exhausted_prep() -> np.ndarray:
    # 「S.摩罗戈拉生长地」0/1 队伍准备页：含「可入场次数已全部耗尽。」
    return _load(FIXTURES / "epic7_side_story" / "exhausted_prep.png")


def ready_prep() -> np.ndarray:
    # 「S.哥布林据点」1/1 队伍准备页：可打态，不应命中 entry_exhausted。
    return _load(FIXTURES / "epic7_side_story" / "ready_prep.png")


class BossLadderTests(unittest.TestCase):
    def test_fresh_machine_advances_tier_on_boss_scene(self):
        """BOSS 段中级结束后请求升档，实际点击后才更新档位。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS
        self.assertEqual(0, machine._boss_advances)

        action = machine.next_action(boss_scene())

        self.assertIsNotNone(action)
        self.assertEqual("next_difficulty", action.name)
        self.assertEqual(0, machine._boss_advances)  # 还没点出去，不算

        machine.action_clicked(action)
        self.assertEqual(1, machine._boss_advances)  # 真的点了，才记一档（中级）

        # 第二档：中级 → 上级
        action = machine.next_action(boss_scene())
        machine.action_clicked(action)
        self.assertEqual(2, machine._boss_advances)

        # 第三档：上级 → 地狱级
        action = machine.next_action(boss_scene())
        machine.action_clicked(action)
        self.assertEqual(3, machine._boss_advances)

        # 到顶（地狱级 = 3）⇒ 改走「重新进行」（终点由 entry_exhausted 判定）
        action = machine.next_action(boss_scene())
        self.assertIsNotNone(action)
        self.assertEqual("replay", action.name)

    def test_idle_decisions_do_not_advance_tier(self):
        """等待转场时反复计算决策不得累计实际推进档位。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._segment = _SEG_BOSS

        for _ in range(5):
            action = machine.next_action(boss_scene())
            self.assertIsNotNone(action)
            self.assertEqual("next_difficulty", action.name)

        self.assertEqual(0, machine._boss_advances)

    def test_at_hell_tier_next_difficulty_is_not_clicked(self):
        """地狱级档位序号3时走重新进行，不再选择下一难度。"""

        machine = build_side_story_machine(TEMPLATES)
        machine._boss_advances = 3  # 已站上地狱级（档位序号 3）

        action = machine.next_action(boss_scene())

        self.assertIsNotNone(action)
        self.assertEqual("replay", action.name)  # 地狱级用「重新进行」打满
        # 「下一个难度」这一支必须被跳过，否则会空转（地狱级已是最高档）。

    def test_entry_exhausted_terminates_route(self):
        """默认普通段检测到次数耗尽时抛 SideStoryCleared。"""

        machine = build_side_story_machine(TEMPLATES)
        with pytest.raises(SideStoryCleared):
            machine.next_action(exhausted_prep())

    def test_runner_reports_confirmed_natural_end_instead_of_leaf_exhaustion(self):
        frame = exhausted_prep()
        messages, clicks, closeout, captures = [], [], [], []
        runtime = Runtime(
            lambda: captures.append(1) or frame,
            clicks.append,
            emit=messages.append,
        )
        subject = build_side_story_machine(TEMPLATES)
        runner = SideStoryRunner(subject, runtime, sleep=lambda _: None)
        runner._finish_home = lambda: closeout.append(1)

        with pytest.raises(SideStoryCleared) as caught:
            subject.next_action(frame)
        expected_detail = str(caught.value)

        assert runner.run(max_cycles=99) == 0
        assert runner.resource_exhausted and runner.natural_end
        assert runner.resource_reason == expected_detail
        assert closeout == [1]
        assert len(captures) >= 2
        assert not clicks
        assert any("停止=本期支线故事已完成" in line and expected_detail in line for line in messages)
        assert not any("停止=生命之叶耗尽" in line for line in messages)

    def test_runner_preserves_leaf_exhaustion_as_resource_limited(self):
        frame = _load(FIXTURES / "epic7_story" / "stamina_popup_after_start_live_20260815.png")
        messages, clicks, closeout, captures = [], [], [], []
        runtime = Runtime(
            lambda: captures.append(1) or frame,
            clicks.append,
            emit=messages.append,
        )
        subject = build_side_story_machine(TEMPLATES)
        runner = SideStoryRunner(subject, runtime, sleep=lambda _: None, stamina_enabled=False)
        runner._finish_home = lambda: closeout.append(1)

        with pytest.raises(StaminaExhausted) as caught:
            subject.next_action(frame)
        assert type(caught.value) is StaminaExhausted

        assert runner.run(max_cycles=99) == 0
        assert runner.resource_exhausted and not runner.natural_end
        assert runner.resource_reason == str(caught.value)
        assert closeout == [1]
        assert len(captures) >= 2
        assert not clicks
        assert any("停止=生命之叶耗尽" in line for line in messages)
        assert not any("停止=本期支线故事已完成" in line for line in messages)

    def test_entry_exhausted_is_specific_to_exhausted_prep(self):
        """可打态队伍准备页（1/1）不得命中 entry_exhausted。"""

        machine = build_side_story_machine(TEMPLATES)
        self.assertIsNone(machine._locate(ready_prep(), "entry_exhausted"))

    def test_entry_exhausted_checked_before_replay(self):
        """耗尽文案必须在 replay 之前判到 —— 否则耗尽页会被当成普通场景页空转。"""

        machine = build_side_story_machine(TEMPLATES)
        # 直接确认顺序：entry_exhausted 命中时，replay 也可能命中，但决策先抛收工。
        self.assertIsNotNone(machine._locate(exhausted_prep(), "entry_exhausted"))
        with pytest.raises(SideStoryCleared):
            machine.next_action(exhausted_prep())


if __name__ == "__main__":
    unittest.main()
