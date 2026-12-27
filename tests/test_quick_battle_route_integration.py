from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core import frame_geometry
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
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def fixture(group: str, name: str) -> np.ndarray:
    path = ROOT / "tests" / "fixtures" / group / f"{name}.png"
    return np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]


def test_quick_page_is_a_shared_pre_battle_action_for_supervised_routes():
    quick = fixture("epic7_arena", "quick_battle_selected_live_20260826")
    machines = (
        (ArenaStateMachine(build_templates(TEMPLATES)), quick),
        (StoryStateMachine(build_story_templates(TEMPLATES / "story")), quick),
        (RepeatStateMachine(build_repeat_templates(TEMPLATES / "repeat")), quick),
        (ExpeditionStateMachine(TEMPLATES / "expedition"), frame_geometry.render_view(quick)),
    )

    for machine, frame in machines:
        observation = machine.observe_battle(frame, None)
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
    raw_quick = frame_geometry.render_view(quick)
    cases = (
        (
            ArenaStateMachine(build_templates(TEMPLATES), initial_state=ArenaState.TEAM),
            quick,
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
            quick,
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
            quick,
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
            raw_quick,
            "switch-to-normal-battle",
            (ExpeditionState.TEAM, ExpeditionState.BATTLE),
            False,
            ExpeditionState.TEAM,
        ),
    )

    for machine, frame, action_name, target_states, starts_battle, final_state in cases:
        action = machine.next_action(frame)
        assert action is not None
        assert action.name == action_name
        assert tuple(getattr(action, "target_states", ())) == target_states
        assert bool(getattr(action, "starts_battle", False)) is starts_battle
        assert machine.state is final_state


def test_arena_quick_option_uses_the_quick_button_when_enabled():
    quick = fixture("epic7_arena", "quick_battle_selected_live_20260826")
    machine = ArenaStateMachine(
        build_templates(TEMPLATES), initial_state=ArenaState.TEAM
    )
    machine.quick_battle_enabled = True

    action = machine.next_action(quick)

    assert action is not None
    assert action.name == "start-quick-battle"
    assert action.target_states == (
        ArenaState.QUICK_WAIT,
        ArenaState.BATTLE,
        ArenaState.QUICK_RESULT,
        ArenaState.RESULT,
        ArenaState.TEAM,
    )
    # 只有开战被购旗弹窗拒绝时才交回队伍页决策，按钮仍在原位不算生效。
    popup = fixture("epic7_arena", "ticket_exhausted_popup")
    assert machine.action_target_state(popup, action) is ArenaState.TEAM
    assert machine.action_target_state(quick, action) is None
    # 快速战斗点击是真实开战输入，但不打开「战斗开始」确认授权窗口。
    assert action.starts_battle is False
    assert 1200 <= action.point[0] <= 1320
    assert 1000 <= action.point[1] <= 1090
    assert machine.state is ArenaState.TEAM


def test_arena_quick_option_fails_closed_when_quick_button_is_missing():
    """选项开启但认不出快速按钮：不猜坐标、不静默降级成普通战斗。"""
    quick = fixture("epic7_arena", "quick_battle_selected_live_20260826").copy()
    quick[995:1105, 1000:1380] = 0
    machine = ArenaStateMachine(
        build_templates(TEMPLATES), initial_state=ArenaState.TEAM
    )
    machine.quick_battle_enabled = True

    with pytest.raises(UnrecognizedScreen):
        machine.next_action(quick)


def test_option_on_switches_normal_page_to_quick_battle():
    """选项优先于队伍页现状：普通页 + 选项开 ⇒ 先点暗闪电切到快速战斗。"""
    normal = fixture("epic7_arena", "normal_battle_ready_live_20260826")
    machine = ArenaStateMachine(
        build_templates(TEMPLATES), initial_state=ArenaState.TEAM
    )
    machine.quick_battle_enabled = True

    action = machine.next_action(normal)

    assert action is not None
    assert action.name == "switch-to-quick-battle"
    assert action.target_states == (ArenaState.TEAM, ArenaState.BATTLE)
    assert action.starts_battle is False
    assert 1380 <= action.point[0] <= 1480
    assert 990 <= action.point[1] <= 1080
    assert machine.state is ArenaState.TEAM


def test_option_on_falls_back_to_normal_battle_when_counts_exhausted():
    """次数用尽（「+」角标）不是错误：自动打普通战斗，不停下来。"""
    exhausted = fixture("epic7_arena", "quick_exhausted_team_live_20261209")
    machine = ArenaStateMachine(
        build_templates(TEMPLATES), initial_state=ArenaState.TEAM
    )
    machine.quick_battle_enabled = True

    action = machine.next_action(exhausted)

    assert action is not None
    assert action.name == "battle-start"
    assert action.target_states == (ArenaState.BATTLE,)
    assert "快速战斗次数已用尽" in action.reason
    assert "改用普通战斗" in action.reason
    assert machine.state is ArenaState.TEAM


def test_arena_quick_option_does_not_change_supervisor_allowed_action():
    """监督器代点路径仍只允许切回普通：次数弹窗无法识别时不得在浮层上补点。"""
    quick = fixture("epic7_arena", "quick_battle_selected_live_20260826")
    machine = ArenaStateMachine(
        build_templates(TEMPLATES), initial_state=ArenaState.TEAM
    )
    machine.quick_battle_enabled = True

    observation = machine.observe_battle(quick, None)

    assert observation.allowed_action is not None
    assert observation.allowed_action[0] == "switch-to-normal-battle"


def test_simulator_routes_require_confirmed_battle_ui_before_auto_toggle():
    enemy_turn = fixture("epic7_arena", "battle_auto_off_enemy_turn_live_20260826")
    raw_enemy_turn = frame_geometry.render_view(enemy_turn)
    cases = (
        (ArenaStateMachine(build_templates(TEMPLATES)), enemy_turn,
         "epic7_arena", "battle_manual_stuck_live_20260814"),
        (StoryStateMachine(build_story_templates(TEMPLATES / "story")), enemy_turn,
         "epic7_story", "battle_manual_skill_variant_live_20260815"),
        (ExpeditionStateMachine(TEMPLATES / "expedition"), raw_enemy_turn,
         "epic7_expedition", "battle_manual_waiting_live"),
    )

    for machine, turn, group, name in cases:
        unknown = machine.observe_battle(turn, None)
        assert unknown.battle_visible is False
        assert unknown.auto_state is AutoBattleState.UNKNOWN
        assert unknown.auto_point is None

        confirmed = machine.observe_battle(fixture(group, name), None)
        assert confirmed.battle_visible is True
        assert confirmed.auto_state is AutoBattleState.MANUAL
        assert confirmed.auto_point is not None
