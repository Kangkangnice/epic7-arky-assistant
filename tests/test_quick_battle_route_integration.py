from pathlib import Path

import numpy as np
from PIL import Image

from auto_game_unified.core.battle_supervisor import AutoBattleState

from auto_game_unified.games.epic7.arena import (
    ArenaState,
    ArenaStateMachine,
    build_templates,
)
from auto_game_unified.games.epic7.expedition import (
    ExpeditionState,
    ExpeditionStateMachine,
)
from auto_game_unified.games.epic7.repeat import (
    RepeatState,
    RepeatStateMachine,
    build_repeat_templates,
)
from auto_game_unified.games.epic7.story import (
    StoryState,
    StoryStateMachine,
    build_story_templates,
)


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def fixture(group: str, name: str) -> np.ndarray:
    path = ROOT / "tests" / "fixtures" / group / f"{name}.png"
    return np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]


def test_quick_page_is_a_shared_pre_battle_action_for_supervised_routes():
    quick = fixture("epic7_arena", "quick_battle_selected_live_20260826")
    machines = (
        ArenaStateMachine(build_templates(TEMPLATES)),
        StoryStateMachine(build_story_templates(TEMPLATES / "story")),
        RepeatStateMachine(build_repeat_templates(TEMPLATES / "repeat")),
        ExpeditionStateMachine(TEMPLATES / "expedition"),
    )

    for machine in machines:
        observation = machine.observe_battle(quick, None)
        assert observation.pre_battle_visible is True
        assert observation.allowed_action is not None
        assert observation.allowed_action[0] == "switch-to-normal-battle"
        x, y = observation.allowed_action[1]
        assert 1380 <= x <= 1490
        assert 995 <= y <= 1100


def test_story_wide_quick_page_switches_back_to_normal_battle():
    """主线队伍准备页（PC）的快速战斗版：宽按钮 0.7341 过不了阈，只有右侧切换控件
    0.9883 能认出来。这条守住「主线遇到它就跟竞技场一样切回普通战斗」——
    2026-09-18 15:34 实跑就是在这里把开始按钮连点 4 次、无进展后安全停止的。
    """
    quick = fixture("epic7_story", "team_quick_battle_live_20260918")
    machine = StoryStateMachine(
        build_story_templates(TEMPLATES / "story"), initial_state=StoryState.TEAM
    )

    observation = machine.observe_battle(quick, None)
    assert observation.pre_battle_visible is True
    assert observation.allowed_action is not None
    assert observation.allowed_action[0] == "switch-to-normal-battle"
    switch_x, switch_y = observation.allowed_action[1]
    assert 1800 <= switch_x <= 1930
    assert 995 <= switch_y <= 1100

    action = machine.next_action(quick)
    assert action is not None
    assert action.name == "switch_to_normal_battle"
    assert action.point == observation.allowed_action[1]
    assert machine.state is StoryState.TEAM
    assert action.target_states == (StoryState.TEAM,)


def test_normal_pages_keep_each_route_start_action():
    cases = (
        (
            ArenaStateMachine(build_templates(TEMPLATES)),
            fixture("epic7_arena", "normal_battle_ready_live_20260826"),
            "battle-start",
        ),
        (
            StoryStateMachine(build_story_templates(TEMPLATES / "story")),
            fixture("epic7_story", "team"),
            "start_mission",
        ),
        (
            RepeatStateMachine(build_repeat_templates(TEMPLATES / "repeat")),
            fixture("epic7_repeat", "team"),
            "start_battle",
        ),
        (
            ExpeditionStateMachine(TEMPLATES / "expedition"),
            fixture("epic7_expedition", "team"),
            "battle-start",
        ),
    )

    for machine, screen, action_name in cases:
        observation = machine.observe_battle(screen, None)
        assert observation.pre_battle_visible is True
        assert observation.allowed_action is not None
        assert observation.allowed_action[0] == action_name


def test_supervised_route_quick_pages_switch_before_the_real_battle_start():
    quick = fixture("epic7_arena", "quick_battle_selected_live_20260826")
    cases = (
        (
            ArenaStateMachine(build_templates(TEMPLATES), initial_state=ArenaState.TEAM),
            "switch-to-normal-battle",
            (ArenaState.TEAM, ArenaState.BATTLE),
            False,
            ArenaState.TEAM,
        ),
        (
            StoryStateMachine(
                build_story_templates(TEMPLATES / "story"),
                initial_state=StoryState.TEAM,
            ),
            "switch_to_normal_battle",
            (StoryState.TEAM,),
            False,
            StoryState.TEAM,
        ),
        (
            RepeatStateMachine(
                build_repeat_templates(TEMPLATES / "repeat"),
                initial_state=RepeatState.TEAM,
            ),
            "switch-to-normal-battle",
            (),
            False,
            RepeatState.TEAM,
        ),
        (
            ExpeditionStateMachine(
                TEMPLATES / "expedition",
                initial_state=ExpeditionState.TEAM,
            ),
            "switch-to-normal-battle",
            (ExpeditionState.TEAM, ExpeditionState.BATTLE),
            False,
            ExpeditionState.TEAM,
        ),
    )

    for machine, action_name, target_states, starts_battle, final_state in cases:
        action = machine.next_action(quick)
        assert action is not None
        assert action.name == action_name
        assert tuple(getattr(action, "target_states", ())) == target_states
        assert bool(getattr(action, "starts_battle", False)) is starts_battle
        assert machine.state is final_state


def test_simulator_routes_use_auto_off_icon_before_player_skill_turn():
    screen = fixture(
        "epic7_arena",
        "battle_auto_off_enemy_turn_live_20260826",
    )
    machines = (
        ArenaStateMachine(build_templates(TEMPLATES)),
        StoryStateMachine(build_story_templates(TEMPLATES / "story")),
        ExpeditionStateMachine(TEMPLATES / "expedition"),
    )

    for machine in machines:
        observation = machine.observe_battle(screen, None)
        assert observation.auto_state is AutoBattleState.MANUAL
        assert observation.auto_point is not None
