"""竞技场快速战斗的离线回放：等待页、快速结算、次数用尽弹窗与接力。

全部证据来自 ``tests/fixtures/epic7_arena`` 的实机帧，不读 ``runtime_diagnostics``。
"""
import itertools
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.arena import (
    Action,
    ArenaOutcome,
    ArenaRunner,
    ArenaState,
    ArenaStateMachine,
    QuickCountExhausted,
    build_templates,
    detect_resume_state,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def fixture(name: str) -> np.ndarray:
    image = np.asarray(Image.open(FIXTURES / f"{name}.png").convert("RGB"))
    assert image.shape == (1080, 1920, 3)
    return image


def make_runner(
    frames: list[np.ndarray],
    *,
    clicks: list[tuple[int, int]] | None = None,
    logs: list[str] | None = None,
    state: ArenaState = ArenaState.QUICK_WAIT,
) -> ArenaRunner:
    clicks = [] if clicks is None else clicks
    logs = [] if logs is None else logs
    screens = iter(
        itertools.chain(frames, itertools.repeat(frames[-1], 50))
    )
    machine = ArenaStateMachine(build_templates(TEMPLATES), initial_state=state)
    return ArenaRunner(
        machine,
        Runtime(lambda: next(screens), clicks.append, emit=logs.append,
                raw_landscape_capture=True, landscape_input_is_content=True),
        sleep=lambda seconds: None,
    )


def make_retry_runner(
    frames: list[np.ndarray],
    *,
    clicks: list[tuple[int, int]] | None = None,
    logs: list[str] | None = None,
) -> tuple[ArenaRunner, ArenaStateMachine]:
    """队伍页起步的 Runner + 状态机，用来验证转场补点行为。"""
    clicks = [] if clicks is None else clicks
    logs = [] if logs is None else logs
    screens = iter(itertools.chain(frames, itertools.repeat(frames[-1], 50)))
    machine = ArenaStateMachine(
        build_templates(TEMPLATES), initial_state=ArenaState.TEAM
    )
    runner = ArenaRunner(
        machine,
        Runtime(lambda: next(screens), clicks.append, emit=logs.append,
                raw_landscape_capture=True, landscape_input_is_content=True),
        sleep=lambda seconds: None,
    )
    return runner, machine


def test_quick_wait_enters_quick_result_and_records_outcome_once():
    wait = fixture("quick_wait_live_20261209")
    victory = fixture("quick_result_victory_live_20261209")
    logs: list[str] = []
    runner = make_runner([wait, wait, victory, victory], logs=logs)

    runner._await_quick_result()

    assert runner.machine.state is ArenaState.QUICK_RESULT
    assert runner.outcome_tally[ArenaOutcome.WIN] == 1
    assert runner.outcome_tally[ArenaOutcome.LOSE] == 0
    assert any("战斗=快速" in line for line in logs)


def test_quick_wait_accepts_normal_result_and_records_once():
    wait = fixture("quick_wait_live_20261209")
    result = fixture("result_victory_pc_live_20261101")
    clicks: list[tuple[int, int]] = []
    runner = make_runner([wait, wait, result, result, result], clicks=clicks)
    runner._await_quick_result()
    assert runner.machine.state is ArenaState.RESULT
    assert sum(runner.outcome_tally.values()) == 1
    assert runner.machine.completed_cycles == 0
    assert clicks == []


def test_quick_wait_accepts_normal_battle_and_hands_off_once():
    wait = fixture("quick_wait_live_20261209")
    battle = fixture("battle_auto_dead_one_live_20260814")
    clicks: list[tuple[int, int]] = []
    runner = make_runner([wait, wait, battle, battle], clicks=clicks)
    handoffs: list[int] = []
    runner._run_committed_battle = lambda *, cycle: handoffs.append(cycle)
    runner._await_quick_result()
    assert runner.machine.state is ArenaState.BATTLE
    assert handoffs == [1]
    assert clicks == []
    assert sum(runner.outcome_tally.values()) == 0


def test_quick_wait_detects_purchase_popup_and_never_touches_it():
    popup = fixture("quick_count_purchase_popup_live_20261209")
    clicks: list[tuple[int, int]] = []
    runner = make_runner(
        [fixture("quick_wait_live_20261209"), popup], clicks=clicks
    )

    with pytest.raises(QuickCountExhausted) as caught:
        runner._await_quick_result()

    assert caught.value.screen is not None
    assert clicks == []


def test_quick_wait_times_out_on_its_own_absolute_budget():
    wait = fixture("quick_wait_live_20261209")
    runner = make_runner([wait])
    clock = [0.0]
    runner.now = lambda: clock[0]

    def sleep(seconds: float) -> None:
        clock[0] += 60.0

    runner.sleep = sleep

    with pytest.raises(RuntimeError, match="快速战斗等待页超时"):
        runner._await_quick_result()


def test_quick_wait_ended_on_known_page_stops_without_reclick():
    wait = fixture("quick_wait_live_20261209")
    opponents = fixture("weekly_reward_claimed_live_20261117")
    runner = make_runner([wait, wait, opponents, opponents])

    with pytest.raises(RuntimeError, match="落回已知页面"):
        runner._await_quick_result()


def test_quick_wait_unknown_page_waits_for_public_timeout():
    """认不出画面不自行判死：断网交给全局守卫，其余等到本段 120 秒公共上限。"""
    wait = fixture("quick_wait_live_20261209")
    blank = np.zeros_like(wait)
    runner = make_runner([wait, blank, blank])
    clock = [0.0]
    runner.now = lambda: clock[0]
    runner.sleep = lambda seconds: clock.__setitem__(0, clock[0] + 60.0)

    with pytest.raises(RuntimeError, match="快速战斗等待页超时"):
        runner._await_quick_result()
    assert clock[0] == 120.0


def test_quick_wait_unknown_screen_recovers_when_result_arrives():
    """等待页判据掉线不等于战斗结束：结算页到了就正常记账，不等宽限期。"""
    wait = fixture("quick_wait_live_20261209")
    victory = fixture("quick_result_victory_live_20261209")
    blank = np.zeros_like(wait)
    runner = make_runner([wait, blank, blank, victory, victory])

    runner._await_quick_result()

    assert runner.machine.state is ArenaState.QUICK_RESULT
    assert runner.outcome_tally[ArenaOutcome.WIN] == 1


def test_start_quick_battle_accepts_quick_result_for_both_outcomes():
    """等待页只亮 1~3 秒；错过窗口时直接落在快速结算页，胜/负都要能落地。"""
    team = fixture("quick_battle_selected_live_20260826")
    machine = ArenaStateMachine(
        build_templates(TEMPLATES), initial_state=ArenaState.TEAM
    )
    machine.quick_battle_enabled = True
    action = machine.next_action(team)
    assert action is not None and action.name == "start-quick-battle"

    for name in (
        "quick_result_victory_live_20261209",
        "quick_result_defeat_live_20261209",
    ):
        assert (
            machine.action_target_state(fixture(name), action)
            is ArenaState.QUICK_RESULT
        )


def test_quick_entry_direct_landing_records_outcome_once_and_continues():
    """错过等待页亮帧、直接落在快速结算页：提交后主循环补记一次战绩并继续确认。"""
    team = fixture("quick_battle_selected_live_20260826")
    victory = fixture("quick_result_victory_live_20261209")
    opponents = fixture("weekly_reward_claimed_live_20261117")
    frames = [team] * 6 + [victory] * 24 + [opponents] * 12
    screens = iter(
        itertools.chain(frames, itertools.repeat(frames[-1], 50))
    )
    machine = ArenaStateMachine(
        build_templates(TEMPLATES), initial_state=ArenaState.TEAM
    )
    logs: list[str] = []
    runner = ArenaRunner(
        machine,
        Runtime(lambda: next(screens), lambda point: None, emit=logs.append,
                raw_landscape_capture=True, landscape_input_is_content=True),
        sleep=lambda seconds: None,
        quick_battle=True,
    )

    cycles = runner.run(max_cycles=1)

    assert cycles == 1
    assert machine.state is ArenaState.LIST
    assert runner.outcome_tally[ArenaOutcome.WIN] == 1
    assert runner.outcome_tally[ArenaOutcome.LOSE] == 0
    assert any("战绩=胜 战斗=快速" in line for line in logs)


def test_quick_entry_retries_when_click_has_no_effect():
    """开战/切换点击被卡顿吞掉时，来源页仍成立应像其他动作一样补点。"""
    team = fixture("quick_battle_selected_live_20260826")
    wait = fixture("quick_wait_live_20261209")
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    runner, machine = make_retry_runner(
        [team, team, team, team, wait, wait, wait], clicks=clicks, logs=logs
    )
    machine.quick_battle_enabled = True
    action = machine.next_action(team)
    assert action is not None and action.name == "start-quick-battle"

    runner._current_action = action
    runner.runtime.capture()
    runner._execute_transition(action)

    assert len(clicks) >= 2
    assert machine.state is ArenaState.QUICK_WAIT


def test_quick_entry_blocks_retry_when_purchase_popup_is_up():
    """画面已是次数购买弹窗时不得补点；同坐标下可能是购买入口。"""
    popup = fixture("quick_count_purchase_popup_live_20261209")
    team = fixture("quick_battle_selected_live_20260826")
    runner, machine = make_retry_runner([team])
    machine.quick_battle_enabled = True
    action = machine.next_action(team)
    assert action is not None

    runner._current_action = action
    reason = runner._retry_block_reason(popup, frozen=False)

    assert reason is not None
    assert "禁止补点" in reason


def test_quick_entry_blocks_retry_when_counts_exhausted_badge_is_up():
    """次数用尽角标（「+」）出现时同样禁止补点，避免打开钻石购买框。"""
    exhausted = fixture("quick_exhausted_team_live_20261209")
    team = fixture("quick_battle_selected_live_20260826")
    runner, machine = make_retry_runner([team])
    machine.quick_battle_enabled = True
    action = machine.next_action(team)
    assert action is not None

    runner._current_action = action
    reason = runner._retry_block_reason(exhausted, frozen=False)

    assert reason is not None
    assert "禁止补点" in reason


def test_run_stops_on_purchase_popup_and_only_cancels_it():
    wait = fixture("quick_wait_live_20261209")
    popup = fixture("quick_count_purchase_popup_live_20261209")
    clicks: list[tuple[int, int]] = []
    runner = make_runner([wait, popup, popup, wait], clicks=clicks)

    cycles = runner.run()

    assert cycles == 0
    assert runner.resource_exhausted is True
    assert runner.natural_end is False
    assert len(clicks) == 1
    cancel_x, cancel_y = clicks[0]
    assert 573 <= cancel_x <= 869
    assert 718 <= cancel_y <= 806


def test_purchase_popup_gives_no_action_and_is_raised_by_next_action():
    popup = fixture("quick_count_purchase_popup_live_20261209")
    machine = ArenaStateMachine(
        build_templates(TEMPLATES), initial_state=ArenaState.TEAM
    )
    machine.quick_battle_enabled = True

    observation = machine.observe_battle(popup, None)
    assert observation.allowed_action is None

    with pytest.raises(QuickCountExhausted):
        machine.next_action(popup)


def test_resume_detection_covers_quick_pages_and_refuses_purchase_popup():
    machine = ArenaStateMachine(build_templates(TEMPLATES))

    wait = detect_resume_state(
        machine, fixture("quick_wait_live_20261209")
    )
    result = detect_resume_state(
        machine, fixture("quick_result_victory_live_20261209")
    )
    popup = detect_resume_state(
        machine, fixture("quick_count_purchase_popup_live_20261209")
    )

    assert wait is not None and wait[0] is ArenaState.QUICK_WAIT
    assert result is not None and result[0] is ArenaState.QUICK_RESULT
    assert popup is None


def pc_machine(state: ArenaState = ArenaState.TEAM) -> ArenaStateMachine:
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    root = resolve_template_dir(TEMPLATES, "pc")
    return ArenaStateMachine(build_templates(root), initial_state=state)


def test_pc_shared_mapping_has_no_quick_page_false_positives():
    """PC 原图实机帧不得误判等待/快速结算/次数弹窗。"""
    from auto_game_unified.core.matcher import matching_backend

    frames = sorted(FIXTURES.glob("*pc*.png"))
    assert frames, "PC 实机夹具缺失，映射无法离线校验"
    with matching_backend("pc"):
        machine = pc_machine()
        for path in frames:
            screen = np.asarray(Image.open(path).convert("RGB"))
            if path.name in {
                "arena_vs_confirm_pc_live_20261102.png",
                "arena_purchase_popup_team_pc_live_20261102.png",
                "npc_ranked_list_pc_live_20261203.png",
            }:
                with pytest.raises(ValueError):
                    machine.next_action(screen)
                continue
            assert screen.shape == (1080, 1920, 3), path.name
            assert not machine._quick_wait_visible(screen), path.name
            assert not machine._quick_result_visible(screen), path.name
            assert not machine._quick_count_popup_visible(screen), path.name


def test_pc_shared_mapping_detects_purchase_popup_and_stays_fail_closed():
    """PC 后端走「取消低通 + 标题精确文字」同类型映射识别次数用尽弹窗。"""
    from auto_game_unified.core.matcher import matching_backend

    popup = fixture("quick_count_purchase_popup_live_20261209")
    with matching_backend("pc"):
        machine = pc_machine()
        assert machine._quick_count_popup_visible(popup)
        assert detect_resume_state(machine, popup) is None
        assert machine.observe_battle(popup, None).allowed_action is None
        with pytest.raises(QuickCountExhausted):
            machine.next_action(popup)

        runner = ArenaRunner(
            machine,
            Runtime(lambda: popup, lambda point: None, emit=lambda line: None),
            sleep=lambda seconds: None,
        )
        cancel = runner._quick_count_cancel(popup)
        assert cancel is not None
        x, y = cancel.center
        assert 573 <= x <= 869 and 718 <= y <= 806


QUICK_TARGETS = (
    ArenaState.QUICK_WAIT,
    ArenaState.BATTLE,
    ArenaState.QUICK_RESULT,
    ArenaState.RESULT,
)


def start_quick_action() -> Action:
    return Action(
        name="start-quick-battle",
        point=(1257, 993), content_pixels=True,
        source_state=ArenaState.TEAM,
        target_states=QUICK_TARGETS + (ArenaState.TEAM,),
    )


def test_start_quick_battle_lands_back_on_team_when_ticket_popup_appears():
    """旗帜用完时客户端不切页，只在队伍页上弹「购买旗帜」——这一下已被拒绝。

    现场：2026-12-12 13:16:46 模拟器点快速战斗后连点 4 次、47 秒后才报转场超时，
    画面一直是压着购买浮层的队伍页。落点必须当场确认并交回决策，由
    ``next_action`` 顶上那套「买 / 不买 / 体面停」按用户选项收尾。
    """
    frame = fixture("ticket_exhausted_popup")
    machine = ArenaStateMachine(
        build_templates(TEMPLATES), initial_state=ArenaState.TEAM
    )

    assert machine._ticket_popup_visible(frame)
    assert machine.action_target_state(frame, start_quick_action()) is ArenaState.TEAM


def test_start_quick_battle_does_not_land_on_plain_team_page():
    """守卫：没有购买浮层的普通队伍页仍不算落点，不许把「没点动」当生效。"""
    frame = fixture("normal_battle_ready_live_20260826")
    machine = ArenaStateMachine(
        build_templates(TEMPLATES), initial_state=ArenaState.TEAM
    )

    assert not machine._ticket_popup_visible(frame)
    assert machine.action_target_state(frame, start_quick_action()) is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_original_arena_list_and_fast_result_keep_reference_click_points(backend):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    machine = ArenaStateMachine(build_templates(resolve_template_dir(TEMPLATES, backend)))
    original = fixture("weekly_reward_claimed_live_20261117")
    # 迁移前实际生产路径核定的原图落点及结算图分数。
    assert tuple(machine._opponent_point(original, index) for index in range(3)) == (
        (751, 357), (751, 548), (751, 740),
    )
    assert machine._refresh_point(original) == (1344, 173)
    for name in ("quick_result_victory_live_20261209", "quick_result_defeat_live_20261209"):
        match = machine._locate(fixture(name), "quick_result_confirm")
        assert match is not None
        assert match.center == (1117, 955)
        assert match.score == pytest.approx(1.0, abs=1e-6)


@pytest.mark.parametrize(
    "name, expected, scores",
    [
        ("quick_wait_live_20261209", True, (0.9993527508090615, 17.50029873039582, 0.6635061224489796)),
        ("quick_wait_early_live_20261209", True, (0.9993527508090615, 17.50029873039582, 0.7497591836734694)),
        ("weekly_reward_claimed_live_20261117", False, (0.19805825242718447, 44.744012944983815, 0.017351020408163265)),
        ("quick_result_victory_live_20261209", False, (0.26019417475728157, 68.6294498381877, 0.006204081632653061)),
        ("quick_count_purchase_popup_live_20261209", False, (0.1656957928802589, 41.345631067961165, 0.017057142857142858)),
    ],
)
def test_original_arena_quick_wait_measures_same_edge_and_fire(name, expected, scores):
    original = fixture(name)
    assert original.shape == (1080, 1920, 3)
    machine = ArenaStateMachine(build_templates(TEMPLATES))
    assert machine._quick_wait_visible(original) is expected
    assert machine._quick_wait_frame_scores(original) == pytest.approx(scores, abs=1e-9)


@pytest.mark.parametrize(("name", "expected"), [
    ("weekly_reward_claimed_live_20261117", (True, True, True)),
    ("failed_first_opponent", (False, True, True)),
    ("npc_list", (True, True, True)),
])
def test_original_arena_opponent_rows_keep_reference_pixels(name, expected):
    machine = ArenaStateMachine(build_templates(TEMPLATES))
    original = fixture(name)
    assert machine.opponent_availability(original) == expected
    for region in ((600, 268, 220, 135), (600, 458, 220, 140), (600, 653, 220, 140)):
        x, y, w, h = region
        np.testing.assert_array_equal(
            machine._opponent_region(original, region),
            original[y:y+h, x:x+w],
        )
    with pytest.raises(ValueError):
        machine.opponent_availability(original[:-1])


def test_original_arena_refresh_ignores_changes_outside_the_roster():
    machine = ArenaStateMachine(build_templates(TEMPLATES))
    original = fixture("weekly_reward_claimed_live_20261117")
    stale = original.copy()
    stale[:, :40] = 90
    assert not machine._native_refresh_has_new_roster(original, stale)
    one_portrait = original.copy()
    one_portrait[282:394, 861:973] = 0
    assert not machine._native_refresh_has_new_roster(original, one_portrait)
    one_row = original.copy()
    one_row[282:394, 861:1348] = 0
    assert not machine._native_refresh_has_new_roster(original, one_row)
    changed = fixture("weekly_reward_claimable_live_20261117")
    assert not machine._native_refresh_has_new_roster(original, changed)
    changed = fixture("failed_first_opponent")
    assert machine._native_refresh_has_new_roster(original, changed)
    assert not machine._native_refresh_has_new_roster(original[:-1], changed)
