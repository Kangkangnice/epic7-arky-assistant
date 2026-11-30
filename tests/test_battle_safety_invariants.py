from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core.battle_supervisor import AutoBattleState
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.modes import get_mode


ROOT = Path(__file__).resolve().parents[1]
RESULT_FIXTURES = {
    "story": "tests/fixtures/epic7_story/results.png",
    "arena": "tests/fixtures/epic7_arena/result.png",
    "expedition": "tests/fixtures/epic7_expedition/result.png",
    "fodder": "tests/fixtures/epic7_fodder/results.png",
}


@pytest.fixture
def adapter_case():
    def build(mode: str, case: str):
        template_root = ROOT / "games" / "epic7" / "templates"
        spec = get_mode(mode)
        machine = spec.build_machine(template_root, spec.default_state)
        if case == "result":
            path = ROOT / RESULT_FIXTURES[mode]
            image = np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]
        else:
            image = np.zeros((1132, 1982, 3), dtype=np.uint8)
        return machine, image

    return build


@pytest.fixture
def runner_case(tmp_path):
    def build(mode: str):
        template_root = ROOT / "games" / "epic7" / "templates"
        spec = get_mode(mode)
        machine = spec.build_machine(template_root, spec.default_state)
        runtime = Runtime(
            lambda: np.zeros((1132, 1982, 3), dtype=np.uint8),
            lambda point: None,
            diagnostic_dir=tmp_path / mode,
            emit=lambda line: None,
        )
        return spec.runner_type(machine, runtime)

    return build


@pytest.mark.parametrize("mode", ["story", "arena", "expedition", "fodder"])
def test_unknown_auto_state_never_exposes_a_click_point(mode, adapter_case):
    machine, screen = adapter_case(mode, "unknown")
    observation = machine.observe_battle(screen, None)
    assert observation.auto_state is AutoBattleState.UNKNOWN
    assert observation.auto_point is None


@pytest.mark.parametrize("mode", ["story", "arena", "expedition", "fodder"])
def test_result_anchor_is_outside_the_committed_battle(mode, adapter_case):
    machine, screen = adapter_case(mode, "result")
    observation = machine.observe_battle(screen, None)
    assert observation.result_visible is True
    assert observation.pre_battle_visible is False


@pytest.mark.parametrize("mode", ["story", "arena", "expedition", "fodder"])
def test_runner_uses_the_same_recovery_gate_as_its_supervisor(mode, runner_case):
    runner = runner_case(mode)
    assert runner.battle_supervisor.gate is runner.recovery_gate


@pytest.mark.parametrize("mode", ["story", "arena", "expedition", "fodder"])
def test_a_committed_battle_has_no_channel_that_can_leave_it(mode, runner_case):
    """已承诺战斗期间：锁必须锁上，而且 runner 上**没有任何**「恢复」入口。

    2026-09-26 之前这条是「锁住各模式的恢复回调」；用户拍板「回家就是结束」之后，
    回调本身已整段删除（``recover()`` / ``RecoveryBlocked``）⇒ 断言换成
    「锁还在 + 那条通道不存在」。这条是跨路线的：四条路线一起守，谁单独加回来都会红。
    """
    runner = runner_case(mode)

    runner.recovery_gate.lock(mode=mode, cycle=1)

    assert runner.recovery_gate.locked is True
    for absent in ("recovery", "recover"):
        assert not hasattr(runner, absent), f"{mode} 又多了一条离开战斗的通道：{absent}"


# ──「战斗开始」确认的授权窗口（2026-11-30 返工）──────────────────────────────
#
# 复验现场：远征点了开战 → 确认框立刻弹出 → 转场还没落到「战斗中」，
# 守卫因此没有授权、点不掉它 → 一直等到超时。授权必须绑在**这一下实际发出的
# 开战动作**上：点之前打开，转场（含守卫点掉确认）走完再关。

from auto_game_unified.games.epic7.expedition import ExpeditionState  # noqa: E402


class _WindowAction:
    """只承载转场合同的最小动作对象（本族 Runner 只看这几个字段）。"""

    def __init__(self, *, name, source_state, target_states, starts_battle=False):
        self.name = name
        self.point = (1, 1)
        self.source_state = source_state
        self.target_states = target_states
        self.starts_battle = starts_battle
        self.source_page = "队伍选择"
        self.target_pages = ()
        self.reason = "窗口测试"


class _ScriptedMachine:
    def __init__(self, action):
        self.state = action.source_state
        self.completed_cycles = 0
        self._action = action
        self._sent = False

    def preview(self, screen):
        return self._action, None

    def next_action(self, screen):
        if self._sent:
            return None
        self._sent = True
        return self._action


def _window_runner(tmp_path, action):
    runtime = Runtime(
        lambda: np.zeros((1132, 1982, 3), dtype=np.uint8),
        lambda point: None,
        diagnostic_dir=tmp_path,
        emit=lambda line: None,
    )
    runner = get_mode("expedition").runner_type(_ScriptedMachine(action), runtime)
    seen: list[bool] = []

    def execute(_action) -> None:
        seen.append(runtime.battle_entry_committed)
        runner.machine.state = ExpeditionState.BATTLE

    def battle(*, cycle: int) -> None:
        seen.append(runtime.battle_entry_committed)
        runner.machine.completed_cycles += 1

    runner._execute_transition = execute
    runner._run_committed_battle = battle
    return runner, runtime, seen


def test_the_battle_window_opens_before_the_transition_is_awaited(tmp_path):
    """开战动作一点下去就要有授权，不能等识别成「战斗中」——那时已经卡死了。"""
    runner, runtime, seen = _window_runner(
        tmp_path,
        _WindowAction(
            name="battle-start",
            source_state=ExpeditionState.TEAM,
            target_states=(ExpeditionState.BATTLE,),
            starts_battle=True,
        ),
    )

    runner.run(max_cycles=1)

    assert seen == [True, True], "转场与移交两段都必须拿到授权"
    assert runtime.battle_entry_committed is False, "跑完之后窗口必须关上"


def test_only_the_start_click_counts_as_a_battle_commitment(tmp_path):
    """去队伍页的中途站不算开战：它不点开战按钮，屏幕上不该有确认。"""
    runner, _runtime, _seen = _window_runner(
        tmp_path,
        _WindowAction(
            name="enter-team",
            source_state=ExpeditionState.TEAM,
            target_states=(ExpeditionState.TEAM,),
        ),
    )
    start = _WindowAction(
        name="battle-start",
        source_state=ExpeditionState.TEAM,
        target_states=(ExpeditionState.BATTLE,),
        starts_battle=True,
    )
    team_entry = _WindowAction(
        name="enter-team",
        source_state=ExpeditionState.READY,
        target_states=(ExpeditionState.TEAM, ExpeditionState.BATTLE),
    )

    assert runner._action_starts_battle(start) is True
    assert runner._action_starts_battle(team_entry) is False


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("route", ["expedition", "fodder"])
def test_taking_over_a_running_battle_never_confirms_a_leftover_dialog(backend, route):
    """开局接力落在「战斗中」→ 喂入残留开战确认帧：两端都不许点「不再显示」。

    这一局不是本轮点开的，真实 Runner 只能监督，不能创建开战授权。
    """
    from unittest.mock import MagicMock

    from auto_game_unified.core.battle_supervisor import BattleOutcome
    from auto_game_unified.games.epic7.expedition import (
        ExpeditionRunner,
        ExpeditionState,
    )
    from auto_game_unified.games.epic7.fodder import FodderRunner, FodderState
    from auto_game_unified.games.epic7.global_popups import (
        Epic7GlobalPopupGuard,
        load_battle_start_confirm_templates,
        load_network_reconnect_templates,
    )
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    popup = np.asarray(
        Image.open(
            ROOT / "tests/fixtures/epic7_global/battle_start_confirm_emulator_live_20261129.png"
        ).convert("RGB")
    )[:1132, :1982]
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    tick = [0.0]

    def now() -> float:
        return tick[0]

    def sleep(seconds: float) -> None:
        tick[0] += seconds

    runtime = Runtime(
        lambda: popup,
        clicks.append,
        monotonic=now,
        emit=logs.append,
    )
    templates = resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend)
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(ROOT / "games/epic7/templates/global"),
            battle_start_confirm_templates=load_battle_start_confirm_templates(
                templates / "global"
            ),
            sleep=sleep,
            now=now,
            poll_seconds=0.1,
        )
    )

    if route == "expedition":
        runner_type, state = ExpeditionRunner, ExpeditionState.BATTLE
    else:
        runner_type, state = FodderRunner, FodderState.BATTLE
    machine = MagicMock()
    machine.state = state
    machine.completed_cycles = 0
    machine.preview.return_value = (None, (state, 0))
    machine.next_action.return_value = None
    supervisor = MagicMock()

    def finish(*_args, **_kwargs):
        machine.completed_cycles = 1
        return BattleOutcome.RESULT_REACHED

    supervisor.run.side_effect = finish
    runner = runner_type(
        machine, runtime, sleep=sleep, battle_supervisor=supervisor
    )

    completed = runner.run(max_cycles=1)

    assert completed == 1
    assert supervisor.run.call_count == 1, "接管战斗时没有监督这一局"
    assert clicks == []
    assert not any("battle-start-confirm" in line for line in logs), logs
    assert runtime.battle_entry_committed is False


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_supervisor_handoff_without_the_start_click_has_no_authorization(backend):
    """狗粮认出「开始战斗」候选、交给监督器但监督器还没点击：残留确认零点击。

    授权必须开在真正发出「开始战斗」输入那一刻，而不是移交的那一刻。
    """
    from unittest.mock import MagicMock

    from auto_game_unified.core.battle_supervisor import BattleOutcome
    from auto_game_unified.games.epic7.fodder import (
        FodderAction,
        FodderRunner,
        FodderState,
    )
    from auto_game_unified.games.epic7.global_popups import (
        Epic7GlobalPopupGuard,
        load_battle_start_confirm_templates,
        load_network_reconnect_templates,
    )
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    popup = np.asarray(
        Image.open(
            ROOT / "tests/fixtures/epic7_global/battle_start_confirm_emulator_live_20261129.png"
        ).convert("RGB")
    )[:1132, :1982]
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    tick = [0.0]

    def now() -> float:
        return tick[0]

    def sleep(seconds: float) -> None:
        tick[0] += seconds

    runtime = Runtime(
        lambda: popup, clicks.append, monotonic=now, emit=logs.append
    )
    templates = resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend)
    runtime.set_capture_guard(
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(ROOT / "games/epic7/templates/global"),
            battle_start_confirm_templates=load_battle_start_confirm_templates(
                templates / "global"
            ),
            sleep=sleep,
            now=now,
            poll_seconds=0.1,
        )
    )

    action = FodderAction(
        "start_battle",
        (100, 100),
        source_page="队伍选择",
        target_pages=("战斗中",),
    )
    machine = MagicMock()
    machine.state = FodderState.TEAM
    machine.completed_cycles = 0
    machine.preview.return_value = (action, (FodderState.TEAM, 0))
    machine.next_action.return_value = action
    supervisor = MagicMock()

    def finish(*_args, **_kwargs):
        machine.completed_cycles = 1
        return BattleOutcome.RESULT_REACHED

    supervisor.run.side_effect = finish
    runner = FodderRunner(
        machine, runtime, sleep=sleep, battle_supervisor=supervisor
    )

    completed = runner.run(max_cycles=1)

    assert completed == 1
    assert supervisor.run.call_count == 1, "认出候选后没有交给监督器"
    assert clicks == []
    assert not any("battle-start-confirm" in line for line in logs), logs
    assert runtime.battle_entry_committed is False
