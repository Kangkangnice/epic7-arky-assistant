"""Recorded Side Story and Activity Story behavior on the original-frame Runtime."""

import json
from dataclasses import asdict
from enum import Enum
from pathlib import Path

import pytest

from auto_game_unified.core import matcher
from auto_game_unified.games.epic7.activity_story import ActivityStoryStateMachine
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.tests.test_epic7_side_story import PERIOD, fixture, templates
from auto_game_unified.tests.test_shared_pc_business_replay import (
    BACKENDS,
    TEMPLATES,
    _frame,
)


@pytest.mark.parametrize("backend", BACKENDS)
def test_side_story_original_period_actions_keep_physical_targets(backend):
    from auto_game_unified.games.epic7.side_story import SideStoryStateMachine

    def normalize(value):
        if isinstance(value, Enum):
            return value.value
        if isinstance(value, dict):
            return {k: normalize(v) for k, v in value.items()}
        if isinstance(value, (tuple, list)):
            return [normalize(v) for v in value]
        return value

    expectations = Path(__file__).parent / "fixtures/epic7_side_story/original_period_expectations.json"
    expected = json.loads(expectations.read_text(encoding="utf-8"))[backend]
    with matcher.matching_backend(backend):
        native = SideStoryStateMachine(templates())
        observed = []
        for name in PERIOD:
            action = native.next_action(fixture(name))
            observed.append({
                "frame": name, "action": normalize(asdict(action)) if action else None,
                "state": native.state.value, "completed": native.completed_cycles,
            })
        assert observed == expected
        assert native.completed_cycles == 4


@pytest.mark.parametrize("backend", BACKENDS)
def test_activity_original_keeps_battle_clear_distinct_from_cutscene_clear(backend):
    spec = get_mode("activity_story")
    with matcher.matching_backend(backend):
        machine = spec.build_machine(TEMPLATES, spec.default_state)
        assert isinstance(machine, ActivityStoryStateMachine)
        battle = _frame("epic7_activity_story", "battle_clear_live_20261031")
        assert machine._locate(battle, "battle_clear") is not None
        scene = _frame("epic7_side_story", "story_clear")
        assert machine._locate(scene, "battle_clear") is None
