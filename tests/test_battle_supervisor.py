from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from auto_game_unified.tests import legacy_frame_archive
from auto_game_unified.core.battle_supervisor import (
    AutoBattleState,
    BattleConfig,
    BattleObservation,
    BattleOutcome,
    BattleSupervisor,
    valid_game_frame,
    valid_game_frame_content,
)
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import Runtime, SceneEvidenceUnconfirmed


@pytest.mark.parametrize(("dark", "light", "expected"), [(2, 13, True), (3, 12, False), (0, 0, False)])
def test_frame_statistics_keep_the_rgb_cutoffs_without_numpy_variance(monkeypatch, dark, light, expected):
    frame = np.full((40, 50, 3), dark, dtype=np.uint8)
    frame[1::2] = light

    def reject_float_buffer(*args, **kwargs):
        raise AssertionError("RGB frame checks should not build a float64 variance buffer")

    monkeypatch.setattr(np, "std", reject_float_buffer)
    assert valid_game_frame(frame) is expected


def test_frame_statistics_keep_numpy_rounding_at_the_variance_cutoff():
    frame = np.array([0] * 10 + [14] * 52 + [16] * 10, dtype=np.uint8).reshape(2, 12, 3)
    expected = bool(np.std(frame) >= 5.0)
    assert valid_game_frame(frame) is expected



def test_content_validity_keeps_legacy_physical_edges_without_building_canvas(monkeypatch):

    render = np.zeros((1080, 1920, 3), dtype=np.uint8)
    render[:, 1862:] = 255
    legacy = legacy_frame_archive.embed_render_frame(render)
    assert valid_game_frame(legacy)
    assert not valid_game_frame(render)  # Old implicit ratios would crop away all evidence.

    def forbid_canvas(*_args):
        pytest.fail("content validation must not allocate an entire legacy canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    assert valid_game_frame_content(render)
    assert not valid_game_frame_content(np.zeros_like(render))
    with pytest.raises(ValueError, match="raw game RGB"):
        valid_game_frame_content(legacy)


def test_uniform_game_frame_cannot_gain_contrast_from_a_virtual_black_border():
    render = np.full((1080, 1920, 3), 200, dtype=np.uint8)
    assert not valid_game_frame_content(render)


def _raw_battle_runtime(clicks):
    base = np.zeros((1080, 1920, 3), dtype=np.uint8)
    base[::40, ::40] = 200
    counter = iter(range(200))

    def frame():
        index = next(counter)
        current = base.copy()
        current[40:80, 40:80] = (index * 23) % 255
        return current

    runtime = Runtime(
        frame, clicks.append, raw_landscape_capture=True,
        landscape_input_is_content=True, emit=lambda _: None,
    )
    runtime.failure_history = Mock()
    runtime.capture()
    return runtime


def _raw_supervisor(runtime, observations):
    clock = FakeClock()
    config = BattleConfig(
        mode="test",
        poll_seconds=1,
        entry_absolute_seconds=5,
        no_activity_seconds=5,
        no_business_progress_seconds=15,
        absolute_seconds=20,
        unrecognized_seconds=3,
        black_seconds=3,
        heartbeat_seconds=2,
    )
    supervisor = BattleSupervisor(
        runtime, RecoveryGate(), config, now=clock.now, sleep=clock.sleep,
    )
    iterator = iter(observations)
    return supervisor, lambda screen, previous: next(iterator)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("fixture", "action"), [("story", "skip"), ("skip_confirm", "skip_confirm")])
def test_raw_battle_story_skip_clicks_the_detected_button_once(backend, fixture, action):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.story import StoryStateMachine, build_story_templates
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = Path(__file__).resolve().parents[1]
    screen = read_rgb_fixture(root / "tests" / "fixtures" / "epic7_story" / f"{fixture}.png")
    raw = frame_geometry.render_view(screen)
    with matching_backend(backend):
        templates = build_story_templates(root / "games" / "epic7" / "templates" / "story")
        machine = StoryStateMachine(templates, content_pixels=True)
        button = machine._locate(raw, action)
        observed = machine.observe_battle(raw, None)
    assert button is not None
    assert observed.allowed_action == (action, button.center)
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    result = replace(auto, battle_visible=False, result_visible=True)
    clicks = []
    supervisor, observe = _raw_supervisor(
        _raw_battle_runtime(clicks), [observed, observed, auto, auto, result, result],
    )
    assert supervisor.run(observe, cycle=1) is BattleOutcome.RESULT_REACHED
    assert clicks == [button.center]


def test_raw_supervisor_sends_auto_and_allowed_action_as_content_points():
    manual = BattleObservation(
        False, True, False, True, AutoBattleState.MANUAL, auto_point=(1690, 44), content_pixels=True,
    )
    auto = replace(manual, auto_state=AutoBattleState.AUTO, auto_point=None)
    result = replace(auto, battle_visible=False, result_visible=True)
    clicks = []
    runtime = _raw_battle_runtime(clicks)
    supervisor, observe = _raw_supervisor(
        runtime, [manual, manual, auto, auto, result, result],
    )
    assert supervisor.run(observe, cycle=1) is BattleOutcome.RESULT_REACHED
    assert clicks == [(1690, 44)]
    ops = runtime.failure_history.record_operation.call_args_list
    assert [(op.args[2]["point"], op.kwargs["point_coordinate_space"]) for op in ops] == [
        ((1690, 44), "game_content_px"),
    ]

    start = BattleObservation(
        True, False, False, True, AutoBattleState.UNKNOWN,
        allowed_action=("battle-start", (1258, 991)), content_pixels=True,
    )
    auto_start = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    result_start = replace(auto_start, battle_visible=False, result_visible=True)
    clicks = []
    runtime = _raw_battle_runtime(clicks)
    supervisor, observe = _raw_supervisor(
        runtime, [start, start, auto_start, auto_start, result_start, result_start],
    )
    assert supervisor.run(observe, cycle=1) is BattleOutcome.RESULT_REACHED
    assert clicks == [(1258, 991)]
    ops = runtime.failure_history.record_operation.call_args_list
    assert [(op.args[2]["point"], op.kwargs["point_coordinate_space"]) for op in ops] == [
        ((1258, 991), "game_content_px"),
    ]


@pytest.mark.parametrize(("point", "content_pixels", "reason"), [
    ((1690, 96), False, "坐标来源"),
    ((1690, 1080), True, "原图之外"),
])
def test_raw_supervisor_rejects_invalid_battle_point_without_input(point, content_pixels, reason):
    bad = BattleObservation(
        False, True, False, True, AutoBattleState.MANUAL, auto_point=point, content_pixels=content_pixels,
    )
    clicks = []
    runtime = _raw_battle_runtime(clicks)
    supervisor, observe = _raw_supervisor(runtime, [bad, bad, bad])
    with pytest.raises(SceneEvidenceUnconfirmed, match=reason):
        supervisor.run(observe, cycle=1)
    assert clicks == []


def test_rejected_battle_start_does_not_authorize_confirmation():
    start = BattleObservation(
        True, False, False, True, AutoBattleState.UNKNOWN, allowed_action=("battle-start", (1258, 1043)),
    )
    clicks = []
    runtime = _raw_battle_runtime(clicks)
    supervisor, observe = _raw_supervisor(runtime, [start, start])
    supervisor.config = replace(supervisor.config, battle_start_action_name="battle-start")
    with pytest.raises(SceneEvidenceUnconfirmed, match="坐标来源"):
        supervisor.run(observe, cycle=1)
    assert not runtime.battle_entry_committed
    assert clicks == []


def test_auto_already_on_ignores_a_stray_auto_point():
    auto = BattleObservation(
        False, True, False, True, AutoBattleState.AUTO, auto_point=(1690, 96),
    )
    result = replace(auto, battle_visible=False, result_visible=True, auto_point=None)
    supervisor, gate, observe, clicks, _logs, _diagnostics = make_supervisor(
        [auto, auto, result, result],
    )
    assert supervisor.run(observe, cycle=1) is BattleOutcome.RESULT_REACHED
    assert clicks == []

def test_default_battle_budgets():
    config = BattleConfig(mode="test")
    assert config.entry_absolute_seconds == 120
    assert config.absolute_seconds == 15 * 60
    assert config.no_business_progress_seconds == 15 * 60
    assert config.auto_confirm_wait_seconds == 15


class FakeClock:
    def __init__(self) -> None:
        self.value = 0.0

    def now(self) -> float:
        return self.value

    def sleep(self, seconds: float) -> None:
        self.value += seconds


def make_supervisor(
    observations,
    *,
    changing_frames=True,
    still_valid_frames=False,
    config_overrides=None,
):
    clock = FakeClock()
    if still_valid_frames:
        # 「画面有效但完全静止」：有结构（std > 5）所以 frame_valid 为真，
        # 但逐字节相同，meaningful_change 为假。
        base = np.full((720, 1280, 3), 40, dtype=np.uint8)
        base[::8, ::8] = 220
        frames = iter(base.copy() for _ in range(50))
    else:
        frames = iter(
            np.full(
                (720, 1280, 3),
                index * 7 % 255 if changing_frames else 30,
                dtype=np.uint8,
            )
            for index in range(50)
        )
    clicks: list[tuple[tuple[int, int], str]] = []
    logs: list[str] = []
    diagnostics: list[str] = []
    runtime = Runtime(
        capture=lambda: next(frames),
        click=lambda point: None,
        diagnostic_dir=Path("diagnostics"),
        emit=logs.append,
    )
    runtime.click = lambda point, action: clicks.append((point, action))
    runtime.save_current_frame = lambda screen=None: Path("current.png")
    runtime.save_diagnostic = (
        lambda label, screen=None: diagnostics.append(label) or label
    )
    gate = RecoveryGate()
    iterator = iter(observations)
    config = BattleConfig(
        mode="test",
        poll_seconds=1,
        entry_absolute_seconds=5,
        no_activity_seconds=5,
        no_business_progress_seconds=15,
        absolute_seconds=20,
        unrecognized_seconds=3,
        black_seconds=3,
        heartbeat_seconds=2,
    )
    if config_overrides:
        config = replace(config, **config_overrides)
    supervisor = BattleSupervisor(
        runtime,
        gate,
        config,
        now=clock.now,
        sleep=clock.sleep,
    )
    def observe(screen, previous):
        return next(iterator)
    return supervisor, gate, observe, clicks, logs, diagnostics


def test_committed_battle_locks_recovery_until_stable_result():
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [auto, auto, result, result]
    )

    assert supervisor.run(observe, cycle=1) is BattleOutcome.RESULT_REACHED
    assert gate.locked is False
    assert clicks == []
    assert diagnostics == []


def test_known_pre_battle_business_popup_returns_control_without_clicking():
    popup = BattleObservation(
        False,
        False,
        False,
        True,
        AutoBattleState.UNKNOWN,
        pre_battle_business_visible=True,
    )
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [popup, popup]
    )

    assert supervisor.run(observe, cycle=1) is BattleOutcome.PRE_BATTLE_BUSINESS
    assert gate.locked is False
    assert clicks == []
    assert diagnostics == []


@pytest.mark.parametrize("control", ["auto", "allowed_action"])
def test_first_result_frame_vetoes_background_input_before_confirmation(control):
    if control == "auto":
        background = BattleObservation(False, True, False, True, AutoBattleState.MANUAL,
                                       auto_point=(1800, 70))
    else:
        background = BattleObservation(True, False, False, True, AutoBattleState.UNKNOWN,
                                       allowed_action=("battle-start", (1258, 1043)))
    conflict = replace(background, result_visible=True)
    supervisor, gate, observe, clicks, _, diagnostics = make_supervisor(
        [background, conflict, conflict],
        config_overrides={"battle_start_action_name": "battle-start"},
    )

    assert supervisor.run(observe, cycle=1) is BattleOutcome.RESULT_REACHED
    assert not supervisor.runtime.battle_entry_committed
    assert not gate.locked and not clicks and not diagnostics


def test_transient_result_cannot_join_two_manual_frames_into_stable_input():
    manual = BattleObservation(False, True, False, True, AutoBattleState.MANUAL,
                               auto_point=(1800, 70))
    conflict = replace(manual, result_visible=True)
    result = replace(manual, battle_visible=False, result_visible=True,
                     auto_state=AutoBattleState.UNKNOWN, auto_point=None)
    supervisor, _, observe, clicks, _, _ = make_supervisor([manual, conflict, manual, result, result])
    assert supervisor.run(observe, cycle=1) is BattleOutcome.RESULT_REACHED
    assert not clicks


def test_pre_battle_business_first_frame_freezes_stable_background_action():
    normal = BattleObservation(
        True,
        False,
        False,
        True,
        AutoBattleState.UNKNOWN,
        allowed_action=("battle-start", (1258, 1043)),
    )
    popup = replace(normal, pre_battle_business_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [normal, normal, popup, popup],
        config_overrides={"allowed_action_retry_seconds": 1},
    )

    assert supervisor.run(observe, cycle=1) is BattleOutcome.PRE_BATTLE_BUSINESS
    assert clicks == [((1258, 1043), "battle-start")]
    assert any(
        "业务弹窗首帧已识别" in line and "冻结背景操作" in line
        for line in logs
    )
    assert diagnostics == []


def test_transient_pre_battle_business_resets_background_action_stability():
    normal = BattleObservation(
        True,
        False,
        False,
        True,
        AutoBattleState.UNKNOWN,
        allowed_action=("battle-start", (1258, 1043)),
    )
    popup = replace(normal, pre_battle_business_visible=True)
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [normal, popup, normal, auto, auto, result, result]
    )

    assert supervisor.run(observe, cycle=1) is BattleOutcome.RESULT_REACHED
    assert clicks == []
    assert diagnostics == []


def test_manual_auto_state_clicks_once_and_requires_confirmation():
    manual = BattleObservation(
        False, True, False, True, AutoBattleState.MANUAL, (900, 80)
    )
    auto = replace(manual, auto_state=AutoBattleState.AUTO, auto_point=None)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [manual, manual, auto, auto, result, result]
    )

    assert supervisor.run(observe, cycle=2) is BattleOutcome.RESULT_REACHED
    assert clicks == [((900, 80), "enable-auto-battle")]


def test_auto_toggle_waits_for_target_confirmation_before_another_click():
    """开自动点击后未确认目标时，MANUAL 再现不得立即重复输入。1215 次点击的确认最长 13 秒，15 秒窗口覆盖该样本；3 秒冷却反例会产生 4 次点击。"""
    manual = BattleObservation(
        False, True, False, True, AutoBattleState.MANUAL, (1693, 93)
    )
    auto = replace(manual, auto_state=AutoBattleState.AUTO, auto_point=None)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [manual] * 10 + [auto, auto, result, result]
    )

    assert supervisor.run(observe, cycle=7) is BattleOutcome.RESULT_REACHED
    assert clicks == [((1693, 93), "enable-auto-battle")], clicks
    assert any(
        "等待确认=自动战斗" in line and "来源=自动关闭仍在" in line for line in logs
    ), logs
    assert diagnostics == []


def test_auto_toggle_does_not_repeat_after_source_leaves_without_target():
    """来源消失而目标尚未连续两帧稳定时，即使 MANUAL 再现也只等待目标确认，不重发旧动作。"""
    manual = BattleObservation(
        False, True, False, True, AutoBattleState.MANUAL, (1693, 93)
    )
    unknown = replace(manual, auto_state=AutoBattleState.UNKNOWN, auto_point=None)
    auto = replace(manual, auto_state=AutoBattleState.AUTO, auto_point=None)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [manual, manual]
        + [unknown] * 6
        + [manual] * 5
        + [auto, auto, result, result],
        config_overrides={"no_business_progress_seconds": 30},
    )

    assert supervisor.run(observe, cycle=2) is BattleOutcome.RESULT_REACHED
    assert clicks == [((1693, 93), "enable-auto-battle")], clicks
    assert any("来源=自动关闭已离开 目标=人物头像待确认" in line for line in logs)
    assert diagnostics == []


def test_manual_auto_state_retries_once_when_first_click_is_swallowed():
    manual = BattleObservation(
        False, True, False, True, AutoBattleState.MANUAL, (900, 80)
    )
    auto = replace(manual, auto_state=AutoBattleState.AUTO, auto_point=None)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [manual] * 5 + [auto, auto, result, result],
        config_overrides={"auto_confirm_wait_seconds": 3},
    )

    assert supervisor.run(observe, cycle=2) is BattleOutcome.RESULT_REACHED
    assert clicks == [
        ((900, 80), "enable-auto-battle"),
        ((900, 80), "enable-auto-battle"),
    ]
    assert diagnostics == []


def test_four_failed_auto_clicks_stop_clicking_but_keep_supervising():
    """自动开关点击预算 4 次耗尽只停止追加输入，不直接判整场失败；画面恢复后仍可完成战斗。"""
    manual = BattleObservation(
        False, True, False, True, AutoBattleState.MANUAL, (900, 80)
    )
    auto = replace(manual, auto_state=AutoBattleState.AUTO, auto_point=None)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [manual] * 8 + [auto, auto, result, result],
        config_overrides={
            "allowed_action_retry_seconds": 1,
            "auto_action_failure_seconds": 2,
            "allowed_action_failure_seconds": 120,
            "auto_confirm_wait_seconds": 1,
        },
    )

    assert supervisor.run(observe, cycle=2) is BattleOutcome.RESULT_REACHED
    assert len(clicks) == 4, "停手之后不许再拨第 5 次"
    assert diagnostics == []


def test_persisted_manual_state_is_still_bounded_by_the_watchdog():
    """画面一直不恢复时，仍然由看门狗有界收尾，不是无限等、也不是冒充成功。"""
    manual = BattleObservation(
        False, True, False, True, AutoBattleState.MANUAL, (900, 80)
    )
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [manual] * 40,
        config_overrides={
            "allowed_action_retry_seconds": 1,
            "auto_action_failure_seconds": 2,
            "allowed_action_failure_seconds": 120,
            "auto_confirm_wait_seconds": 1,
            "no_business_progress_seconds": 30,
        },
    )

    with pytest.raises(RuntimeError) as error:
        supervisor.run(observe, cycle=2)
    assert "点击4次后仍为手动战斗" not in str(error.value)
    assert len(clicks) == 4
    assert "auto_not_confirmed" not in diagnostics
    assert any("停手继续监督" in line for line in logs)


def test_auto_click_log_names_the_evidence_that_triggered_it():
    """只记「依据=连续2帧」不够用：下次要能一眼看出是布局还是右上角图标说的。"""
    manual = BattleObservation(
        False,
        True,
        False,
        True,
        AutoBattleState.MANUAL,
        (900, 80),
        auto_evidence="布局=transition 自动关图标=0.9321 来源=右上角自动关闭图标",
    )
    auto = replace(manual, auto_state=AutoBattleState.AUTO, auto_point=None)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [manual, manual, auto, auto, result, result]
    )

    assert supervisor.run(observe, cycle=2) is BattleOutcome.RESULT_REACHED
    assert any(
        "动作=开启自动战斗" in line
        and "证据=布局=transition 自动关图标=0.9321" in line
        for line in logs
    )


def test_repeated_auto_recovery_stops_interfering_with_the_toggle():
    """三次补开均获确认后，再识别到关闭也只继续监督，不追加点击。"""
    manual = BattleObservation(
        False, True, False, True, AutoBattleState.MANUAL, (900, 80)
    )
    auto = replace(manual, auto_state=AutoBattleState.AUTO, auto_point=None)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [manual, manual, auto, auto] * 3 + [manual, manual, result, result]
    )

    assert supervisor.run(observe, cycle=2) is BattleOutcome.RESULT_REACHED
    assert clicks == [((900, 80), "enable-auto-battle")] * 3
    stop_lines = [line for line in logs if "处理=停止操作自动开关" in line]
    assert len(stop_lines) == 1
    assert (
        "状态=识别到自动战斗关闭 此前开启确认次数=3 "
        "处理=停止操作自动开关，继续监督本场战斗" in stop_lines[0]
    )
    assert diagnostics == []


def test_business_progress_does_not_falsely_confirm_unknown_auto_state():
    unknown = BattleObservation(
        False,
        True,
        False,
        True,
        AutoBattleState.UNKNOWN,
        business_progress=True,
    )
    result = replace(unknown, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [unknown] * 8 + [result, result]
    )

    assert supervisor.run(observe, cycle=2) is BattleOutcome.RESULT_REACHED
    assert not any("状态=自动战斗已开启" in line for line in logs)
    assert diagnostics == []


def test_mode_whitelist_action_is_clicked_once_until_it_disappears():
    story = BattleObservation(
        False,
        False,
        False,
        True,
        AutoBattleState.UNKNOWN,
        business_progress=True,
        allowed_action=("skip", (640, 80)),
    )
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [story, story, auto, auto, result, result]
    )

    supervisor.run(observe, cycle=3)
    assert clicks == [((640, 80), "skip")]


def test_persisted_allowed_action_is_retried_once_before_result():
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    story = BattleObservation(
        False,
        False,
        False,
        True,
        AutoBattleState.UNKNOWN,
        business_progress=True,
        allowed_action=("skip_confirm", (640, 500)),
    )
    result = BattleObservation(
        False, False, True, True, AutoBattleState.UNKNOWN
    )
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [auto, auto] + [story] * 6 + [result, result],
        config_overrides={"entry_absolute_seconds": 12},
    )

    assert supervisor.run(observe, cycle=3) is BattleOutcome.RESULT_REACHED
    assert clicks == [
        ((640, 500), "skip_confirm"),
        ((640, 500), "skip_confirm"),
    ]
    assert diagnostics == []


def test_persisted_allowed_action_stops_after_four_failed_clicks():
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    story = BattleObservation(
        False,
        False,
        False,
        True,
        AutoBattleState.UNKNOWN,
        business_progress=True,
        allowed_action=("skip_confirm", (640, 500)),
    )
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [auto, auto] + [story] * 40,
        config_overrides={
            "entry_absolute_seconds": 20,
            "allowed_action_retry_seconds": 1,
            "allowed_action_failure_seconds": 2,
            "absolute_seconds": 40,
        },
    )

    with pytest.raises(RuntimeError, match="允许动作 skip_confirm 点击4次后画面未推进"):
        supervisor.run(observe, cycle=3)
    assert clicks == [
        ((640, 500), "skip_confirm"),
        ((640, 500), "skip_confirm"),
        ((640, 500), "skip_confirm"),
        ((640, 500), "skip_confirm"),
    ]
    assert diagnostics == ["allowed_action_skip_confirm_failed"]


def test_quick_battle_switch_retries_then_confirms_normal_start_action():
    quick = BattleObservation(
        True,
        False,
        False,
        True,
        AutoBattleState.UNKNOWN,
        allowed_action=("switch-to-normal-battle", (1435, 1045)),
    )
    normal = replace(
        quick,
        allowed_action=("battle-start", (1258, 1043)),
    )
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [quick] * 5 + [normal, normal, auto, auto, result, result],
        config_overrides={"entry_absolute_seconds": 15},
    )

    assert supervisor.run(observe, cycle=1) is BattleOutcome.RESULT_REACHED
    assert clicks == [
        ((1435, 1045), "switch-to-normal-battle"),
        ((1435, 1045), "switch-to-normal-battle"),
        ((1258, 1043), "battle-start"),
    ]
    assert any(
        "阶段=战前 动作=switch-to-normal-battle 尝试=2/4" in line
        for line in logs
    )
    assert any(
        "阶段=战前 转场确认 动作=switch-to-normal-battle "
        "目标动作=battle-start" in line
        for line in logs
    )
    assert diagnostics == []


def test_auto_source_disappears_then_enemy_actions_do_not_timeout():
    manual = BattleObservation(
        False, True, False, True, AutoBattleState.MANUAL, (1693, 93)
    )
    unknown = replace(
        manual,
        auto_state=AutoBattleState.UNKNOWN,
        auto_point=None,
        business_progress=True,
    )
    auto = replace(manual, auto_state=AutoBattleState.AUTO, auto_point=None)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [manual, manual] + [unknown] * 6 + [auto, auto, result, result]
    )

    assert supervisor.run(observe, cycle=2) is BattleOutcome.RESULT_REACHED
    assert clicks == [((1693, 93), "enable-auto-battle")]
    assert any(
        "来源=自动关闭已离开 目标=人物头像待确认" in line
        for line in logs
    )
    assert diagnostics == []


def test_prep_disappearing_without_battle_hud_never_claims_battle():
    """战前页消失、画面变化而无 HUD 不足以确认进入战斗；剧情过场属于反例。"""
    transition = BattleObservation(
        False,
        False,
        False,
        True,
        AutoBattleState.UNKNOWN,
        business_progress=True,
    )
    result = replace(transition, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [transition, transition, result, result]
    )

    assert supervisor.run(observe, cycle=4) is BattleOutcome.RESULT_REACHED
    assert not any("状态=已进入" in line for line in logs)
    assert diagnostics == []


def test_battle_hud_is_the_only_entry_signal():
    """只有战斗 HUD 真的出现，才写「已进入战斗」。"""
    hud = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    result = replace(hud, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [hud, hud, result, result]
    )

    assert supervisor.run(observe, cycle=4) is BattleOutcome.RESULT_REACHED
    assert any("阶段=战斗 状态=已进入" in line for line in logs)


def test_motion_grace_keeps_waiting_while_the_screen_keeps_moving():
    """认不出但画面在动（剧情演出）：启用 grace 后不报「战斗画面无法识别」。"""
    blind = BattleObservation(False, False, False, True, AutoBattleState.UNKNOWN)
    result = replace(blind, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [blind] * 10 + [result, result],
        config_overrides={"unrecognized_motion_grace_seconds": 30},
    )

    assert supervisor.run(observe, cycle=1) is BattleOutcome.RESULT_REACHED
    assert not any("战斗画面持续无法识别" in line for line in logs)


def test_motion_grace_still_fails_when_the_screen_is_frozen():
    """认不出且画面完全静止（真卡死）：启用 grace 也要按原口径报错。"""
    blind = BattleObservation(False, False, False, True, AutoBattleState.UNKNOWN)
    result = replace(blind, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [blind] * 10 + [result, result],
        still_valid_frames=True,
        config_overrides={"unrecognized_motion_grace_seconds": 30},
    )

    with pytest.raises(RuntimeError, match="战斗画面持续无法识别超时"):
        supervisor.run(observe, cycle=1)
    assert diagnostics == ["battle_unrecognized"]


def test_motion_grace_has_a_hard_ceiling_for_endless_playback():
    """画面一直在动却永远认不出：到 grace 上限要报 scene_unrecognized，不许无限等。"""
    blind = BattleObservation(False, False, False, True, AutoBattleState.UNKNOWN)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [blind] * 40,
        config_overrides={
            "unrecognized_motion_grace_seconds": 12,
            "absolute_seconds": 60,
        },
    )

    with pytest.raises(RuntimeError, match="画面持续变化但长时间无可识别界面"):
        supervisor.run(observe, cycle=1)
    assert diagnostics == ["scene_unrecognized"]


def test_unknown_auto_state_never_clicks_and_safely_stops():
    unknown = BattleObservation(False, True, False, True, AutoBattleState.UNKNOWN)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [unknown] * 30
    )

    with pytest.raises(RuntimeError, match="战斗业务无进展超时"):
        supervisor.run(observe, cycle=5)
    assert clicks == []
    assert diagnostics == ["battle_no_business_progress"]
    assert gate.locked is False


def test_skill_animation_does_not_start_auto_click_confirmation_timeout():
    transition = BattleObservation(
        False, False, False, True, AutoBattleState.UNKNOWN
    )
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [transition] * 5 + [auto, auto, result, result],
        config_overrides={
            "unrecognized_seconds": 10,
            "entry_absolute_seconds": 10,
        },
    )

    assert supervisor.run(observe, cycle=5) is BattleOutcome.RESULT_REACHED
    assert clicks == []
    assert diagnostics == []


def test_confirmed_auto_tolerates_short_transition_and_resumes():
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    transition = BattleObservation(
        False, False, False, True, AutoBattleState.UNKNOWN
    )
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [auto, auto] + [transition] * 5 + [auto, auto, result, result],
        config_overrides={"unrecognized_seconds": 8},
    )

    assert supervisor.run(observe, cycle=13) is BattleOutcome.RESULT_REACHED
    assert clicks == []
    assert diagnostics == []


def test_valid_but_unrecognized_frame_safely_stops_without_recovery():
    unknown = BattleObservation(False, False, False, True, AutoBattleState.UNKNOWN)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [unknown] * 10
    )

    with pytest.raises(RuntimeError, match="战斗画面持续无法识别超时"):
        supervisor.run(observe, cycle=6)
    assert diagnostics == ["battle_unrecognized"]
    assert gate.locked is False


def test_black_transition_uses_first_black_frame_timeout():
    black = BattleObservation(False, False, False, False, AutoBattleState.UNKNOWN)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor([black] * 10)

    with pytest.raises(RuntimeError, match="战斗画面持续黑屏超时"):
        supervisor.run(observe, cycle=7)
    assert diagnostics == ["battle_black_timeout"]


def test_brief_black_transition_can_reach_result():
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    black = BattleObservation(False, False, False, False, AutoBattleState.UNKNOWN)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [auto, auto, black, black, result, result]
    )

    assert supervisor.run(observe, cycle=8) is BattleOutcome.RESULT_REACHED
    assert diagnostics == []


def test_heartbeat_is_emitted_while_battle_progresses():
    auto = BattleObservation(
        False, True, False, True, AutoBattleState.AUTO, business_progress=True
    )
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [auto, auto, auto, auto, result, result]
    )

    supervisor.run(observe, cycle=9)
    assert any("状态=心跳" in line for line in logs)


def test_static_valid_battle_stops_on_no_activity_without_recovery():
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [auto] * 10, changing_frames=False
    )

    with pytest.raises(RuntimeError, match="战斗画面无变化超时"):
        supervisor.run(observe, cycle=10)
    assert diagnostics == ["battle_no_activity"]


def test_dynamic_battle_still_has_an_absolute_limit():
    auto = BattleObservation(
        False, True, False, True, AutoBattleState.AUTO, business_progress=True
    )
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor([auto] * 30)

    with pytest.raises(RuntimeError, match="战斗绝对超时"):
        supervisor.run(observe, cycle=11)
    assert diagnostics == ["battle_absolute_timeout"]


def test_the_battle_lock_is_engaged_while_observing():
    """战斗观察期间每一帧均须保持恢复锁，禁止无授权打断已承诺战斗。"""
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, base_observe, clicks, logs, diagnostics = make_supervisor(
        [auto, auto, result, result]
    )
    observed_locked: list[bool] = []

    def observe(screen, previous):
        observed_locked.append(gate.locked)
        return base_observe(screen, previous)

    assert supervisor.run(observe, cycle=12) is BattleOutcome.RESULT_REACHED
    assert observed_locked, "观察器一次都没被调到，这条用例就没测到东西"
    assert all(observed_locked), "战斗中闸门松了 —— 这一局随时可能被打断"
    # 认出结算页之后必须解锁，否则下一局永远动不了。
    assert gate.locked is False


def test_manual_without_a_toggle_point_waits_instead_of_failing_at_once():
    """手动布局但无自动开关坐标的三帧暂态不得立即判失败；待证据恢复后再按合法坐标启用自动。"""
    manual_no_point = BattleObservation(
        False, True, False, True, AutoBattleState.MANUAL, None
    )
    manual = replace(manual_no_point, auto_point=(900, 80))
    auto = replace(manual, auto_state=AutoBattleState.AUTO, auto_point=None)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [manual_no_point] * 3 + [manual] * 2 + [auto, auto, result, result],
        config_overrides={"auto_point_grace_seconds": 12},
    )

    assert supervisor.run(observe, cycle=3) is BattleOutcome.RESULT_REACHED
    assert diagnostics == [], f"不该判失败，却存了诊断：{diagnostics}"
    assert clicks == [((900, 80), "enable-auto-battle")], clicks
    assert any("缺开关坐标" in line for line in logs), logs


def test_manual_without_a_toggle_point_still_fails_after_the_grace_window():
    """成对：判据一直抖不回来时，**必须**在窗口用完后收手，不能无限干等。

    没有这一条，把上面那条"修"成「永远不判死」也照样绿 —— 而那样会在
    真正拿不到开关的场景里一路空转到整场超时，比立刻停下更糟。
    """
    manual_no_point = BattleObservation(
        False, True, False, True, AutoBattleState.MANUAL, None
    )
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [manual_no_point] * 10,
        config_overrides={
            "auto_point_grace_seconds": 4,
            "no_business_progress_seconds": 300,
            "absolute_seconds": 300,
            "no_activity_seconds": 300,
        },
    )

    with pytest.raises(RuntimeError, match="缺少自动开关坐标"):
        supervisor.run(observe, cycle=4)
    assert diagnostics == ["auto_point_missing"]
    assert clicks == [], "拿不到坐标时一次都不许点"


class TestNoBusyLoop:
    """BattleSupervisor.run 的 while True 不得以 continue 绕过轮询 sleep；静态结构检查防止假时钟测试漏掉截图忙循环。"""

    def test_the_observation_loop_never_continues_past_the_sleep(self):
        import ast
        import inspect
        import textwrap

        from auto_game_unified.core import battle_supervisor as module

        source = textwrap.dedent(inspect.getsource(module.BattleSupervisor.run))
        tree = ast.parse(source)

        offenders: list[int] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.While) and isinstance(node.test, ast.Constant):
                if node.test.value is True:
                    for inner in ast.walk(node):
                        if isinstance(inner, ast.Continue):
                            offenders.append(inner.lineno)

        assert offenders == [], (
            "主循环里出现 continue —— 会跳过末尾的 sleep 变成忙循环；"
            "改用 if/else 包住后续逻辑"
        )


def test_battle_start_input_opens_the_authorization_at_click_time():
    """狗粮代点开战：授权开在**真正发送输入**的那一刻，不是移交时。

    反例由主线回放覆盖（认出候选但监督器还没点击 ⇒ 零确认点击）。
    这里守住正例：监督器点「开始战斗」时，全局守卫确实拿到授权。
    """
    team = BattleObservation(
        True,
        False,
        False,
        True,
        AutoBattleState.UNKNOWN,
        allowed_action=("start_battle", (1258, 1043)),
    )
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [team, team, auto, auto, result, result],
        config_overrides={"battle_start_action_name": "start_battle"},
    )
    seen_at_click: list[bool] = []
    original_click = supervisor.runtime.click

    def record(point, action):
        seen_at_click.append(supervisor.runtime.battle_entry_committed)
        original_click(point, action)

    supervisor.runtime.click = record

    assert supervisor.run(observe, cycle=1) is BattleOutcome.RESULT_REACHED
    assert clicks == [((1258, 1043), "start_battle")]
    assert seen_at_click == [True], "点开战时守卫没有拿到授权"
    assert gate.locked is False


def test_supervisor_authorizes_only_the_exact_battle_start_action():
    """快速页切换不授权；看到真正普通开战按钮并点下去才授权。"""
    switch = BattleObservation(
        True,
        False,
        False,
        True,
        AutoBattleState.UNKNOWN,
        allowed_action=("switch-to-normal-battle", (1400, 1043)),
    )
    start = replace(switch, allowed_action=("start_battle", (1258, 1043)))
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    result = replace(auto, battle_visible=False, result_visible=True)
    supervisor, gate, observe, clicks, _logs, _diagnostics = make_supervisor(
        [switch, switch, start, start, auto, auto, result, result],
        config_overrides={"battle_start_action_name": "start_battle"},
    )
    seen_at_click: list[bool] = []
    original_click = supervisor.runtime.click

    def record(point, action):
        seen_at_click.append(supervisor.runtime.battle_entry_committed)
        original_click(point, action)

    supervisor.runtime.click = record

    assert supervisor.run(observe, cycle=1) is BattleOutcome.RESULT_REACHED
    assert clicks == [
        ((1400, 1043), "switch-to-normal-battle"),
        ((1258, 1043), "start_battle"),
    ]
    assert seen_at_click == [False, True], "切换误授权或真正开战没拿到授权"
    assert gate.locked is False


def test_default_validity_keeps_nonzero_sampled_margin_and_matches_archives(monkeypatch):
    from auto_game_unified.core import battle_supervisor, frame_geometry
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
    files = (
        "epic7_navigation/lobby.png",
        "epic7_navigation/lobby_battle_event_badge_pc_live_20261203.png",
        "epic7_story/battle_auto_on_live_20260809.png",
        "epic7_tower/battle_failed.png",
    )
    ready = []
    original = battle_supervisor.valid_game_frame_content

    def note_content(rgb):
        ready.append(rgb.shape)
        return original(rgb)

    monkeypatch.setattr(battle_supervisor, "valid_game_frame_content", note_content)
    for path in files:
        recorded = read_rgb_fixture(root / path, crop_to_reference=False)
        if recorded.shape == (1080, 1920, 3):
            assert battle_supervisor.valid_game_frame_content(recorded)
            continue
        raw = frame_geometry.render_view(recorded)
        for legacy in (recorded, legacy_frame_archive.embed_render_frame(raw)):
            start, stop = round(legacy.shape[0] * 0.05), round(legacy.shape[1] * 0.97)
            exact_old_sample = legacy[start:, :stop]
            expected = bool(np.mean(exact_old_sample) >= 3.0 and np.std(exact_old_sample) >= 5.0)
            assert valid_game_frame(legacy) is expected
    assert ready and set(ready) == {(1080, 1920, 3)}

    invented_margin = legacy_frame_archive.embed_render_frame(np.full((1080, 1920, 3), 3, dtype=np.uint8))
    invented_margin[:, 1920:1923] = 255
    n = len(ready)
    assert valid_game_frame(invented_margin)
    assert len(ready) == n  # Nonzero sampled margin uses the preserved historical rule.


@pytest.mark.parametrize("after_entry", [False, True])
def test_missing_battle_ui_never_authorizes_auto_input(after_entry):
    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    blind = BattleObservation(
        False, False, False, True, AutoBattleState.MANUAL, auto_point=(1690, 96),
    )
    result = replace(blind, auto_state=AutoBattleState.UNKNOWN, auto_point=None, result_visible=True)
    frames = ([auto, auto] if after_entry else []) + [blind, blind, result, result]
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(frames)
    assert supervisor.run(observe, cycle=1) is BattleOutcome.RESULT_REACHED
    assert clicks == []
    assert diagnostics == []
    assert any("阶段=战斗 状态=已进入" in line for line in logs) is after_entry
    assert not gate.locked


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("raw", [False, True])
def test_confirmed_battle_observes_real_hudless_animation_without_input(backend, raw):
    """Use real story captures and real route recognition through the shared supervisor."""
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7.battle_controls import probe_partial_battle_ui
    from auto_game_unified.games.epic7.story import StoryStateMachine, build_story_templates
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = Path(__file__).resolve().parents[1]
    def frame(group, filename):
        image = read_rgb_fixture(root / "tests" / "fixtures" / group / filename)
        return frame_geometry.render_view(image) if raw else image

    active = frame("epic7_story", "battle_auto_on_live_20260809.png")
    animation = frame("epic7_story", "skill_animation_live_20260813.png")
    spectator = frame("epic7_navigation", "lobby_spectator_live_20261122.png")
    result = frame("epic7_side_story", "results.png")
    popup = frame("epic7_story", "stamina_popup_after_start_live_20260815.png")
    # At startup even a changing no-HUD image is not proof of battle. The same
    # real animation becomes a candidate only after two recognized HUD frames.
    sequence = iter([spectator, animation, active, active, popup, animation, animation,
                     active, active, result, result])
    logs, clicks, calls = [], [], []
    runtime = Runtime(
        capture=lambda: next(sequence), click=clicks.append, emit=logs.append,
        raw_landscape_capture=raw, landscape_input_is_content=raw,
    )
    clock = FakeClock()
    def probe(screen, content):
        calls.append((screen, content))
        return probe_partial_battle_ui(screen, content)
    with matching_backend(backend):
        machine = StoryStateMachine(
            build_story_templates(resolve_template_dir(root / "games" / "epic7" / "templates", backend) / "story"),
            content_pixels=raw,
        )
        # The ordinary HUD and recognized result do not need the extra probe.
        supervisor = BattleSupervisor(
            runtime, RecoveryGate(), BattleConfig(mode="story"), now=clock.now,
            sleep=clock.sleep, partial_ui_probe=probe,
        )
        assert machine.observe_battle(popup, active).pre_battle_business_visible
        assert supervisor.run(machine.observe_battle, cycle=1) is BattleOutcome.RESULT_REACHED
    assert not clicks
    assert len(calls) == 1
    assert np.array_equal(calls[0][0], animation) and calls[0][1] is raw
    assert sum("状态=技能演示观察" in line for line in logs) == 1
    assert not supervisor.gate.locked


@pytest.mark.parametrize("raw", [False, True])
def test_real_partial_ui_veto_and_full_canvas_contract(raw):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.battle_supervisor import BattleUiPresence
    from auto_game_unified.games.epic7.battle_controls import probe_partial_battle_ui
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
    for name, expected in (
        ("epic7_arena/battle_skill_animation_live_20260825.png", BattleUiPresence.PRESENT),
        ("epic7_arena/battle_auto_off_enemy_turn_live_20260826.png", BattleUiPresence.PRESENT),
        ("epic7_battle_hud_pc/battle_dark_effect.png", BattleUiPresence.PRESENT),
        ("epic7_world_boss/battle_skill_anim.png", BattleUiPresence.NOT_RECOGNIZED),
        ("epic7_story/skill_animation_live_20260813.png", BattleUiPresence.NOT_RECOGNIZED),
    ):
        image = read_rgb_fixture(root / name)
        screen = (image if image.shape == (1080, 1920, 3) else frame_geometry.render_view(image)) if raw else (legacy_frame_archive.embed_render_frame(image) if image.shape == (1080, 1920, 3) else image)
        assert probe_partial_battle_ui(screen, raw) is expected
        assert probe_partial_battle_ui(screen[:500], raw) is BattleUiPresence.UNAVAILABLE



@pytest.mark.parametrize("raw", [False, True])
@pytest.mark.parametrize("name", [
    "epic7_story/battle_auto_on_live_20260809.png",
    "epic7_arena/battle_auto_off_enemy_turn_live_20260826.png",
])
def test_original_top_edge_auto_glyph_vetoes_hudless_observation_without_pause(raw, name):
    """Real auto glyph pixels must remain detectable without the old top margin."""
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.battle_supervisor import BattleUiPresence
    from auto_game_unified.games.epic7.battle_controls import probe_partial_battle_ui
    from auto_game_unified.games.epic7.evidence.labyrinth_stone import REGIONS
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
    observed = frame_geometry.render_view(read_rgb_fixture(root / name))
    no_hud = frame_geometry.render_view(read_rgb_fixture(
        root / "epic7_story" / "skill_animation_live_20260813.png",
    ))
    screen = observed.copy()
    # Substitute only the pause ROI with real nonmatching pixels. The auto
    # glyph stays untouched; use a finite nonmatch rather than a uniform crop.
    x, y, w, h = REGIONS["pause_icon"]
    screen[y:y+h, x:x+w] = no_hud[y:y+h, x:x+w]
    if not raw:
        # This test-only archive adapter has canonical blank margins.
        archive = np.zeros((*frame_geometry.REFERENCE_SIZE[::-1], 3), dtype=np.uint8)
        frame_geometry.render_view(archive)[:] = screen
        screen = archive
    assert probe_partial_battle_ui(screen, raw) is BattleUiPresence.PRESENT


def test_contextual_skill_state_cannot_replace_known_page_or_extend_timeout():
    from auto_game_unified.core.battle_supervisor import BattleScreenState, BattleUiPresence

    auto = BattleObservation(False, True, False, True, AutoBattleState.AUTO)
    unknown = BattleObservation(False, False, False, True, AutoBattleState.UNKNOWN)
    supervisor, gate, observe, clicks, logs, diagnostics = make_supervisor(
        [auto, auto] + [unknown] * 10,
        config_overrides={"unrecognized_seconds": 3, "no_activity_seconds": 10},
    )
    probe = Mock(return_value=BattleUiPresence.NOT_RECOGNIZED)
    supervisor.partial_ui_probe = probe
    screen = np.zeros((720, 1280, 3), dtype=np.uint8)
    for obs, confirmed, recognized, moving, expected in (
        (unknown, False, False, True, BattleScreenState.UNRECOGNIZED),
        (unknown, True, False, False, BattleScreenState.UNRECOGNIZED),
        (replace(unknown, frame_valid=False), True, False, True, BattleScreenState.INVALID),
        (replace(unknown, result_visible=True), True, True, True, BattleScreenState.RECOGNIZED),
        (replace(unknown, pre_battle_business_visible=True), True, True, True, BattleScreenState.RECOGNIZED),
        (replace(unknown, allowed_action=("skip", (20, 20))), True, True, True, BattleScreenState.RECOGNIZED),
    ):
        assert supervisor._screen_state(screen, obs, entry_confirmed=confirmed,
                                        recognized=recognized, moving=moving) is expected
    probe.assert_not_called()
    probe.return_value = BattleUiPresence.PRESENT
    assert supervisor._screen_state(screen, unknown, entry_confirmed=True,
                                    recognized=False, moving=True) is BattleScreenState.PARTIAL_UI
    probe.reset_mock(return_value=True)
    probe.return_value = BattleUiPresence.NOT_RECOGNIZED
    # A real watchdog is still in charge; this candidate must not delay
    # the preexisting 3-second test budget nor release the recovery lock.
    with pytest.raises(RuntimeError, match="战斗画面持续无法识别超时"):
        supervisor.run(observe, cycle=1)
    assert diagnostics == ["battle_unrecognized"]
    assert not clicks
    assert sum("状态=技能演示观察" in line for line in logs) == 1
    assert probe.call_count == 4
    assert not gate.locked
