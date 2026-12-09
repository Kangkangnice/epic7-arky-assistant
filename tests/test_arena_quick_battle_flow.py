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
    return image[:1132, :1982]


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
        Runtime(lambda: next(screens), clicks.append, emit=logs.append),
        sleep=lambda seconds: None,
    )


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
    runner = make_runner([wait, wait, fixture("list"), fixture("list")])

    with pytest.raises(RuntimeError, match="落回已知页面"):
        runner._await_quick_result()


def test_quick_wait_ended_on_unknown_page_fails_closed():
    wait = fixture("quick_wait_live_20261209")
    blank = np.zeros_like(wait)
    runner = make_runner([wait, blank, blank])

    with pytest.raises(RuntimeError, match="未能识别"):
        runner._await_quick_result()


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
    assert 770 <= cancel_y <= 858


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
    """PC 暂用公共映射：现有 PC 实机帧上不得误判等待/快速结算/次数弹窗。

    说明：`arena_purchase_popup_team_pc_live_20261102`（买票弹窗压住队伍页）
    的快速开关图标会命中，但队伍分支前已有买票弹窗拦截，不会点。
    """
    from auto_game_unified.core.matcher import matching_backend

    frames = sorted(FIXTURES.glob("*pc*.png"))
    assert frames, "PC 实机夹具缺失，映射无法离线校验"
    with matching_backend("pc"):
        machine = pc_machine()
        for path in frames:
            screen = np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]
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
        assert 573 <= x <= 869 and 770 <= y <= 858

