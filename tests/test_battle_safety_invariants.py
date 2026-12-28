from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core.battle_supervisor import AutoBattleState
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.modes import get_mode


ROOT = Path(__file__).resolve().parents[1]
RESULT_FIXTURES = {
    "story": "tests/fixtures/epic7_side_story/results.png",
    "arena": "tests/fixtures/epic7_arena/result_defeat_live_20260925.png",
    "expedition": "tests/fixtures/epic7_expedition/result.png",
    "repeat": "tests/fixtures/epic7_repeat/results.png",
}


@pytest.fixture
def adapter_case():
    def build(mode: str, case: str):
        template_root = ROOT / "games" / "epic7" / "templates"
        spec = get_mode(mode)
        machine = spec.build_machine(template_root, spec.default_state)
        if case == "result":
            path = ROOT / RESULT_FIXTURES[mode]
            image = np.asarray(Image.open(path).convert("RGB"))
        else:
            size = (1080, 1920, 3)
            image = np.zeros(size, dtype=np.uint8)
        return machine, image

    return build


@pytest.fixture
def runner_case(tmp_path):
    def build(mode: str):
        template_root = ROOT / "games" / "epic7" / "templates"
        spec = get_mode(mode)
        machine = spec.build_machine(template_root, spec.default_state)
        runtime = Runtime(
            lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
            lambda point: None,
            diagnostic_dir=tmp_path / mode,
            emit=lambda line: None,
        )
        return spec.runner_type(machine, runtime)

    return build


@pytest.mark.parametrize("mode", ["story", "arena", "expedition", "repeat"])
def test_unknown_auto_state_never_exposes_a_click_point(mode, adapter_case):
    machine, screen = adapter_case(mode, "unknown")
    observation = machine.observe_battle(screen, None)
    assert observation.auto_state is AutoBattleState.UNKNOWN
    assert observation.auto_point is None


@pytest.mark.parametrize("mode", ["story", "arena", "expedition", "repeat"])
def test_result_anchor_is_outside_the_committed_battle(mode, adapter_case):
    machine, screen = adapter_case(mode, "result")
    observation = machine.observe_battle(screen, None)
    assert observation.result_visible is True
    assert observation.pre_battle_visible is False


@pytest.mark.parametrize("mode", ["story", "arena", "expedition", "repeat"])
def test_runner_uses_the_same_recovery_gate_as_its_supervisor(mode, runner_case):
    runner = runner_case(mode)
    assert runner.battle_supervisor.gate is runner.recovery_gate


@pytest.mark.parametrize("mode", ["story", "arena", "expedition", "repeat"])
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
        self.frame_size = (1920, 1080)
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
        lambda: np.zeros((1080, 1920, 3), dtype=np.uint8),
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
@pytest.mark.parametrize("route", ["expedition", "repeat", "arena"])
def test_taking_over_a_running_battle_never_confirms_a_leftover_dialog(backend, route):
    """开局接力落在「战斗中」→ 喂入残留开战确认帧：两端都不许点「不再显示」。

    这一局不是本轮点开的，真实 Runner 只能监督，不能创建开战授权。
    """
    from unittest.mock import MagicMock

    from auto_game_unified.core.battle_supervisor import BattleOutcome
    from auto_game_unified.games.epic7.arena import ArenaRunner, ArenaState
    from auto_game_unified.games.epic7.expedition import (
        ExpeditionRunner,
        ExpeditionState,
    )
    from auto_game_unified.games.epic7.repeat import RepeatRunner, RepeatState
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
    )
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
    elif route == "repeat":
        runner_type, state = RepeatRunner, RepeatState.BATTLE
    else:
        runner_type, state = ArenaRunner, ArenaState.BATTLE
    machine = MagicMock()
    machine.state = state
    # 竞技场有自己的开局接力入口，只看 ``resumed_from``。
    machine.resumed_from = state if route == "arena" else None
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
    if route == "arena":
        # 接力测试只核对授权与点击；竞技场战绩记账另有专门用例。
        runner._after_result_state = lambda **_kwargs: None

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
    from auto_game_unified.games.epic7.repeat import (
        RepeatAction,
        RepeatRunner,
        RepeatState,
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
    )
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

    action = RepeatAction(
        "start_battle",
        (100, 100),
        source_page="队伍选择",
        target_pages=("战斗中",),
    )
    machine = MagicMock()
    machine.state = RepeatState.TEAM
    machine.completed_cycles = 0
    machine.preview.return_value = (action, (RepeatState.TEAM, 0))
    machine.next_action.return_value = action
    supervisor = MagicMock()

    def finish(*_args, **_kwargs):
        machine.completed_cycles = 1
        return BattleOutcome.RESULT_REACHED

    supervisor.run.side_effect = finish
    runner = RepeatRunner(
        machine, runtime, sleep=sleep, battle_supervisor=supervisor
    )

    completed = runner.run(max_cycles=1)

    assert completed == 1
    assert supervisor.run.call_count == 1, "认出候选后没有交给监督器"
    assert clicks == []
    assert not any("battle-start-confirm" in line for line in logs), logs
    assert runtime.battle_entry_committed is False


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_prepare_battle_landing_in_battle_never_confirms_leftover_dialog(tmp_path, backend):
    """远征点「准备战斗」直接进局内：移交监督不产生开战授权。

    这一下没有点开战按钮，屏幕上的旧确认不属于这一局；两端都只允许记录
    `prepare-battle`，零 `dismiss-battle-start-confirm`。
    """
    from unittest.mock import MagicMock

    from auto_game_unified.core.battle_supervisor import BattleOutcome
    from auto_game_unified.games.epic7.expedition import (
        ExpeditionRunner,
        ExpeditionState,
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
    )
    clicks: list[tuple[tuple[int, int], str]] = []
    logs: list[str] = []
    tick = [0.0]

    def now() -> float:
        return tick[0]

    def sleep(seconds: float) -> None:
        tick[0] += seconds

    # 前两帧稳定候选动作，再次两帧验收转场，第五、六帧落在监督期内的授权窗口。
    frames = iter([popup] * 6)

    def capture():
        return next(frames, np.zeros((1080, 1920, 3), dtype=np.uint8))

    runtime = Runtime(
        capture,
        lambda point: None,
        monotonic=now,
        diagnostic_dir=tmp_path / backend,
        emit=logs.append,
    )
    original_click = runtime.click

    def record(point, action):
        clicks.append((point, action))
        original_click(point, action)

    runtime.click = record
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
    action = _WindowAction(
        name="prepare-battle",
        source_state=ExpeditionState.READY,
        target_states=(ExpeditionState.TEAM, ExpeditionState.BATTLE),
        starts_battle=False,
    )
    action.source_page = "准备战斗"
    action.target_pages = ("队伍选择", "战斗中")

    machine = MagicMock()
    machine.state = ExpeditionState.READY
    machine.completed_cycles = 0
    machine.preview.return_value = (action, (ExpeditionState.READY, 0))
    machine.next_action.side_effect = [action, None]
    machine.action_target_state.return_value = ExpeditionState.BATTLE
    machine.action_source_visible.return_value = False

    def commit(_action, target):
        machine.state = target

    machine.commit.side_effect = commit
    supervisor = MagicMock()

    def finish(*_args, **_kwargs):
        # 真监督器进入后一定会抓帧；授权期间这一帧就是残留确认框。
        runtime.capture()
        machine.completed_cycles = 1
        return BattleOutcome.RESULT_REACHED

    supervisor.run.side_effect = finish
    runner = ExpeditionRunner(
        machine, runtime, sleep=sleep, battle_supervisor=supervisor
    )

    completed = runner.run(max_cycles=1)

    assert completed == 1
    assert supervisor.run.call_count == 1, "落入局内后没有监督这一局"
    assert clicks == [(action.point, "prepare-battle")], clicks
    assert not any("battle-start-confirm" in line for line in logs), logs
    assert runtime.battle_entry_committed is False


def _load_battle_matrix_fixture(group: str, name: str) -> np.ndarray:
    path = ROOT / "tests" / "fixtures" / group / f"{name}.png"
    return np.asarray(Image.open(path).convert("RGB"))


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("landing", ["normal", "battle", "late-confirm"])
@pytest.mark.parametrize("battle_witness", [
    "battle_auto_dead_one_live_20260814",
    "battle_manual_stuck_live_20260814",
])
def test_arena_quick_switch_and_battle_authorization(tmp_path, backend, landing, battle_witness):
    """快速页可切到普通页或直进局内，结算采样也必须遵守授权边界。"""
    from auto_game_unified.games.epic7.arena import (
        ArenaRunner,
        ArenaState,
        ArenaStateMachine,
        build_templates,
    )
    from auto_game_unified.games.epic7.global_popups import (
        Epic7GlobalPopupGuard,
        load_battle_start_confirm_templates,
        load_network_reconnect_templates,
    )
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    quick = _load_battle_matrix_fixture(
        "epic7_arena", "quick_battle_selected_live_20260826"
    )
    normal = _load_battle_matrix_fixture(
        "epic7_arena", "normal_battle_ready_live_20260826"
    )
    popup = _load_battle_matrix_fixture(
        "epic7_global", "battle_start_confirm_emulator_live_20261129"
    )
    # Different independently recorded battle controls exercise the same authorization gate.
    # Use the actual PC victory confirmation only on PC; native emulator victory receipt
    # remains a separate original-frame requirement in test_arena_original_contracts.
    result_witness = (
        "result_victory_pc_live_20261101"
        if backend == "pc" and battle_witness == "battle_manual_stuck_live_20260814"
        else "result_defeat_live_20260925"
    )
    battle = _load_battle_matrix_fixture("epic7_arena", battle_witness)
    result = _load_battle_matrix_fixture("epic7_arena", result_witness)
    assert battle.shape == (1080, 1920, 3), f"缺少可信竞技场战斗原图：{battle_witness}"
    assert result.shape == (1080, 1920, 3), f"缺少可信竞技场结算原图：{result_witness}"
    blank = np.zeros((1080, 1920, 3), dtype=np.uint8)
    before_battle = [quick, quick, popup, popup]
    if landing == "battle":
        before_battle.extend([battle, battle, popup])
    else:
        before_battle.extend([normal, normal, normal, normal])
    if landing == "normal":
        before_battle.extend([popup, popup])
    # late-confirm 的弹窗只出现在结算采样时，两帧足以触发守卫。
    after_result = [popup, popup, result] if landing == "late-confirm" else [result]
    frames = iter([*before_battle, result, result, *after_result])
    clicks: list[tuple[tuple[int, int], str]] = []
    logs: list[str] = []
    tick = [0.0]

    def now() -> float:
        return tick[0]

    def sleep(seconds: float) -> None:
        tick[0] += seconds

    def capture():
        return next(frames, blank)

    runtime = Runtime(
        capture,
        lambda point: None,
        monotonic=now,
        diagnostic_dir=tmp_path / backend,
        emit=logs.append,
    )
    original_click = runtime.click

    def record(point, action):
        clicks.append((point, action))
        original_click(point, action)

    runtime.click = record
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

    machine = ArenaStateMachine(
        build_templates(templates), initial_state=ArenaState.TEAM
    )
    runner = ArenaRunner(machine, runtime, sleep=sleep)

    def finish(**_kwargs):
        runtime.capture()
        machine.completed_cycles = 1

    runner._after_result_state = finish
    completed = runner.run(max_cycles=1)

    assert completed == 1
    expected = ["switch-to-normal-battle"]
    if landing != "battle":
        expected.append("battle-start")
    if landing == "normal":
        expected.append("dismiss-battle-start-confirm")
    assert [action for _point, action in clicks] == expected, clicks
    assert runtime.battle_entry_committed is False


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_story_resume_closes_authorization_if_supervisor_starts_a_battle(backend):
    from auto_game_unified.games.epic7.story import (
        StoryRunner,
        StoryState,
        StoryStateMachine,
        build_story_templates,
    )
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    team = _load_battle_matrix_fixture("epic7_story", "team_live_20260917")
    result = _load_battle_matrix_fixture("epic7_side_story", "results")
    frames = iter([team, team, result, result])
    clicks = []
    runtime = Runtime(lambda: next(frames), clicks.append, emit=lambda _line: None)
    templates = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    machine = StoryStateMachine(
        build_story_templates(templates / "story"), initial_state=StoryState.WAIT_BATTLE
    )
    runner = StoryRunner(machine, runtime, sleep=lambda _seconds: None)

    runner._resume_into_committed_battle()

    assert len(clicks) == 1  # 战斗监督退回队伍页后确实发出了开战输入。
    assert machine.state is StoryState.WAIT_RESULTS
    assert runtime.battle_entry_committed is False


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_expedition_quick_switch_then_real_start_confirms_once(tmp_path, backend):
    """远征快速页：切换 → 普通开战 → 确认；切换本身不授权。"""
    from unittest.mock import MagicMock

    from auto_game_unified.core.battle_supervisor import BattleOutcome
    from auto_game_unified.games.epic7.expedition import (
        ExpeditionRunner,
        ExpeditionState,
        ExpeditionStateMachine,
    )
    from auto_game_unified.games.epic7.global_popups import (
        Epic7GlobalPopupGuard,
        load_battle_start_confirm_templates,
        load_network_reconnect_templates,
    )
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    def raw_frame(frame: np.ndarray) -> np.ndarray:
        from auto_game_unified.core.frame_geometry import require_render_frame
        require_render_frame(frame)
        return frame

    quick = raw_frame(_load_battle_matrix_fixture(
        "epic7_arena", "quick_battle_selected_live_20260826"
    ))
    team = raw_frame(_load_battle_matrix_fixture("epic7_expedition", "team"))
    battle = raw_frame(_load_battle_matrix_fixture("epic7_expedition", "battle"))
    popup = raw_frame(_load_battle_matrix_fixture(
        "epic7_global", "battle_start_confirm_emulator_live_20261129"
    ))
    blank = np.zeros((1080, 1920, 3), dtype=np.uint8)
    frames = iter(
        [
            quick, quick,
            popup, popup,
            team, team,
            team, team,
            battle, battle,
            popup, popup,
        ]
    )
    clicks: list[tuple[tuple[int, int], str]] = []
    logs: list[str] = []
    tick = [0.0]

    def now() -> float:
        return tick[0]

    def sleep(seconds: float) -> None:
        tick[0] += seconds

    def capture():
        return next(frames, blank)

    runtime = Runtime(
        capture,
        lambda point: None,
        monotonic=now,
        diagnostic_dir=tmp_path / backend,
        emit=logs.append,
    )
    original_click = runtime.click

    def record(point, action, **kwargs):
        clicks.append((point, action))
        original_click(point, action, **kwargs)

    runtime.click = record
    templates = resolve_template_dir(ROOT / "games" / "epic7" / "templates", backend)
    guard = Epic7GlobalPopupGuard(
        load_network_reconnect_templates(ROOT / "games/epic7/templates/global"),
        battle_start_confirm_templates=load_battle_start_confirm_templates(
            templates / "global"
        ),
        sleep=sleep,
        now=now,
        poll_seconds=0.1,
    )
    runtime.set_capture_guard(guard)

    machine = ExpeditionStateMachine(
        templates / "expedition", initial_state=ExpeditionState.TEAM
    )
    supervisor = MagicMock()

    def finish(*_args, **_kwargs):
        runtime.capture()
        machine.completed_cycles = 1
        return BattleOutcome.RESULT_REACHED

    supervisor.run.side_effect = finish
    runner = ExpeditionRunner(
        machine, runtime, sleep=sleep, battle_supervisor=supervisor
    )

    completed = runner.run(max_cycles=1)

    assert completed == 1
    assert [action for _point, action in clicks] == [
        "switch-to-normal-battle",
        "battle-start",
        "dismiss-battle-start-confirm",
    ], clicks
    assert runtime.battle_entry_committed is False


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_prepare_battle_to_team_then_real_start_confirms_once(tmp_path, backend):
    """远征「准备战斗 → 队伍页 → 开战」：中途不点确认，真正的开战才点一次。"""
    from unittest.mock import MagicMock

    from auto_game_unified.core.battle_supervisor import BattleOutcome
    from auto_game_unified.games.epic7.expedition import (
        ExpeditionRunner,
        ExpeditionState,
    )
    from auto_game_unified.games.epic7.global_popups import (
        Epic7GlobalPopupGuard,
        load_battle_start_confirm_templates,
        load_network_reconnect_templates,
    )
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    popup = _load_battle_matrix_fixture(
        "epic7_global", "battle_start_confirm_emulator_live_20261129"
    )
    battle = _load_battle_matrix_fixture("epic7_expedition", "battle")
    blank = np.zeros((1080, 1920, 3), dtype=np.uint8)
    frames = iter([popup] * 6 + [battle, battle, popup, popup])
    clicks: list[tuple[tuple[int, int], str]] = []
    logs: list[str] = []
    tick = [0.0]

    def now() -> float:
        return tick[0]

    def sleep(seconds: float) -> None:
        tick[0] += seconds

    def capture():
        return next(frames, blank)

    runtime = Runtime(
        capture,
        lambda point: None,
        monotonic=now,
        diagnostic_dir=tmp_path / backend,
        emit=logs.append,
    )
    original_click = runtime.click

    def record(point, action):
        clicks.append((point, action))
        original_click(point, action)

    runtime.click = record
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

    prepare = _WindowAction(
        name="prepare-battle",
        source_state=ExpeditionState.READY,
        target_states=(ExpeditionState.TEAM, ExpeditionState.BATTLE),
        starts_battle=False,
    )
    prepare.source_page = "准备战斗"
    prepare.target_pages = ("队伍选择", "战斗中")
    start = _WindowAction(
        name="battle-start",
        source_state=ExpeditionState.TEAM,
        target_states=(ExpeditionState.BATTLE,),
        starts_battle=True,
    )
    start.source_page = "队伍选择"
    start.target_pages = ("战斗中",)

    machine = MagicMock()
    machine.state = ExpeditionState.READY
    machine.completed_cycles = 0

    def next_action(_screen):
        if machine.state is ExpeditionState.READY:
            return prepare
        if machine.state is ExpeditionState.TEAM:
            return start
        return None

    machine.preview.side_effect = lambda screen: (
        next_action(screen),
        (machine.state, machine.completed_cycles),
    )
    machine.next_action.side_effect = next_action
    machine.action_source_visible.return_value = False
    machine.action_target_state.side_effect = (
        lambda _screen, action: (
            ExpeditionState.TEAM
            if action.name == "prepare-battle"
            else ExpeditionState.BATTLE
        )
    )
    machine.commit.side_effect = lambda _action, target: setattr(machine, "state", target)
    supervisor = MagicMock()

    def finish(*_args, **_kwargs):
        runtime.capture()
        machine.completed_cycles = 1
        return BattleOutcome.RESULT_REACHED

    supervisor.run.side_effect = finish
    runner = ExpeditionRunner(
        machine, runtime, sleep=sleep, battle_supervisor=supervisor
    )

    completed = runner.run(max_cycles=1)

    assert completed == 1
    assert [action for _point, action in clicks] == [
        "prepare-battle",
        "battle-start",
        "dismiss-battle-start-confirm",
    ], clicks
    assert runtime.battle_entry_committed is False
