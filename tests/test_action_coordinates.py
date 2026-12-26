"""Offline dispatch across both landscape adapters and the community channel."""
from dataclasses import replace
from unittest.mock import Mock, call

import numpy as np
import pytest

from auto_game_unified.core.runtime import ManualStop, Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.core.supervisor import StableObservation
from auto_game_unified.games.epic7 import arena
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.runner_base import NOT_STABLE, ConclusionGateBypassed, ModeRunnerBase
from auto_game_unified.games.epic7.transactional_runner_base import TransactionalRunnerBase
from auto_game_unified.tests import test_community_original_channel as community_tests
from auto_game_unified.tests.test_default_raw_cutover_gate import _runtime


channels = community_tests.channels


@pytest.fixture(params=["pc", "emulator"])
def landscape(monkeypatch, tmp_path, request):
    runtime, window = _runtime(monkeypatch, tmp_path, request.param, np.zeros((1080, 1920, 3), np.uint8))
    runtime.failure_history = Mock()
    runtime.capture()
    return runtime, window


def test_mixed_clicks_and_wake(landscape):
    runtime, window = landscape
    runtime.click((100, 20), "top", content_pixels=True)
    for point in ((100, 20), (100, 152)):
        with pytest.raises(SceneEvidenceUnconfirmed, match="坐标来源"):
            runtime.click(point, "old")
    runtime.click((100, 100), "new", content_pixels=True)
    runtime.click((100, 20), "wake-campfire-ui", content_pixels=True)
    with pytest.raises(SceneEvidenceUnconfirmed, match="坐标来源"):
        runtime.click((100, 72), "wake-campfire-ui")
    assert window.click_content.call_args_list == [call((100, 20)), call((100, 100))]
    assert window.wake_content.call_args_list == [call((100, 20))]
    ops = runtime.failure_history.record_operation.call_args_list
    assert [(op.args[2]["point"], op.kwargs["point_coordinate_space"]) for op in ops] == [
        ((100, 20), "game_content_px"), ((100, 100), "game_content_px"),
        ((100, 20), "game_content_px"),
    ]


def test_drag_and_bounds(landscape):
    runtime, window = landscape
    for p in ((0, 0), (1919, 0), (0, 1079), (1919, 1079)):
        runtime.click(p, "corner", content_pixels=True)
        window.click_content.assert_called_with(p)
    window.click_content.reset_mock()
    for p in ((-1, 1), (0, -1), (1920, 1), (0, 1080), (True, 1), (1, 1.5)):
        with pytest.raises(SceneEvidenceUnconfirmed):
            runtime.click(p, "invalid", content_pixels=True)
        for start, end in ((p, (0, 0)), ((0, 0), p)):
            with pytest.raises(SceneEvidenceUnconfirmed):
                runtime.swipe(start, end, 200, "invalid", content_pixels=True)
    window.click_content.assert_not_called()
    window.swipe_content.assert_not_called()
    with pytest.raises(SceneEvidenceUnconfirmed, match="坐标来源"):
        runtime.swipe((0, 52), (1919, 1131), 200, "old")
    runtime.swipe((0, 0), (1919, 1079), 200, "new", content_pixels=True)
    assert window.swipe_content.call_args_list == [call((0, 0), (1919, 1079), 200)]
    op = runtime.failure_history.record_operation.call_args
    assert op.kwargs["point_coordinate_space"] == "game_content_px"
    assert op.args[2] == dict(start=(0, 0), end=(1919, 1079), duration_ms=200)


def test_legacy_callback_never_assumed_to_accept_content():
    callback = Mock()
    runtime = Runtime(Mock(), callback, swipe=callback, raw_landscape_capture=True)
    runtime.click((100, 152), "old")
    callback.assert_called_once_with((100, 152))
    with pytest.raises(RuntimeError):
        runtime.click((100, 100), "new", content_pixels=True)
    with pytest.raises(RuntimeError):
        runtime.swipe((0, 0), (1, 1), 200, "new", content_pixels=True)
    assert callback.call_count == 1


def test_rejected_capture_cannot_authorize_new_content_action(landscape):
    runtime, window = landscape
    window.capture_content.return_value = np.zeros((1920, 1080, 3), np.uint8)
    with pytest.raises(SceneEvidenceUnconfirmed):
        runtime.capture()
    with pytest.raises(SceneEvidenceUnconfirmed):
        runtime.click((100, 100), "stale", content_pixels=True)
    window.click_content.assert_not_called()


def test_stop_and_dry_run(landscape):
    runtime, window = landscape
    runtime.dry_run = True
    runtime.click((100, 20), "new", content_pixels=True)
    runtime.swipe((0, 0), (1, 1), 200, "new", content_pixels=True)
    runtime.dry_run = False
    runtime._stop_requested = Mock(side_effect=[False, True])
    with pytest.raises(ManualStop):
        runtime.click((100, 20), "new", content_pixels=True)
    with pytest.raises(ManualStop):
        runtime.swipe((0, 0), (1, 1), 200, "new", content_pixels=True)
    window.click_content.assert_not_called()
    window.swipe_content.assert_not_called()


def test_landscape_action_never_reaches_portrait(channels):
    runtime, switch, phone, window, portrait, *_ = channels
    phone.is_portrait.return_value = True
    switch.expect("portrait")
    assert runtime.capture() is portrait
    with pytest.raises(SceneEvidenceUnconfirmed):
        runtime.click((100, 100), "landscape", content_pixels=True)
    with pytest.raises(SceneEvidenceUnconfirmed):
        runtime.swipe((0, 0), (1, 1), 200, "landscape", content_pixels=True)
    phone.click.assert_not_called()
    phone.swipe.assert_not_called()
    window.click_content.assert_not_called()
    window.swipe_content.assert_not_called()


def test_shared_and_instant_clicks(landscape):
    runtime, window = landscape
    action = RouteAction("test", (100, 20), content_pixels=True)
    machine = Mock()
    runner = ModeRunnerBase(machine, runtime)
    runner._perform_action(action)
    with pytest.raises(SceneEvidenceUnconfirmed, match="坐标来源"):
        runner._perform_action(RouteAction("popup", (100, 152)))
    machine.preview.return_value = action, None
    machine.next_action.return_value = replace(action, point=(120, 30))
    runner._is_instant_action = lambda name: True
    runner._stable_next_action(runtime.last_frame(), Mock())
    machine.next_action.return_value = replace(action, content_pixels=False, point=(120, 82))
    with pytest.raises(ConclusionGateBypassed, match="坐标来源与试算不一致") as denied:
        runner._stable_next_action(runtime.last_frame(), Mock())
    assert isinstance(denied.value, SceneEvidenceUnconfirmed)
    assert window.click_content.call_args_list == [call((100, 20)), call((120, 30))]


def test_changed_space_requires_fresh_stable_decision(landscape):
    runtime, window = landscape
    old = RouteAction("test", (100, 152))
    new = replace(old, content_pixels=True, point=(100, 100))
    machine = Mock()
    runner = ModeRunnerBase(machine, runtime)
    stable = StableObservation()
    machine.preview.side_effect = [(old, None), (new, None), (new, None), (new, None), (new, None)]
    machine.next_action.side_effect = [old, new]
    for _ in range(2):
        runner._stable_next_action(runtime.last_frame(), stable)
    machine.next_action.assert_not_called()
    with pytest.raises(ConclusionGateBypassed, match="坐标来源与试算不一致") as denied:
        runner._stable_next_action(runtime.last_frame(), stable)
    assert isinstance(denied.value, SceneEvidenceUnconfirmed)
    # The state machine may have already committed a new state, so the runner
    # must not retry/continue it. A distinct, consistent fresh operation is fine.
    fresh_machine = Mock()
    fresh_machine.preview.return_value = new, None
    fresh_machine.next_action.return_value = new
    fresh_runner = ModeRunnerBase(fresh_machine, runtime)
    stable = StableObservation()
    assert fresh_runner._stable_next_action(runtime.last_frame(), stable) is NOT_STABLE
    assert fresh_runner._stable_next_action(runtime.last_frame(), stable) is new
    window.click_content.assert_not_called()


def test_transaction_retry_uses_fresh_point_in_same_space(landscape):
    runtime, window = landscape
    action = arena.Action("test", (100, 20), source_state=arena.ArenaState.LIST,
                          target_states=(arena.ArenaState.LIST,), content_pixels=True)
    machine = Mock()
    machine.preview.return_value = replace(action, point=(120, 30)), None
    machine.action_source_visible.return_value = True
    machine.action_target_state.side_effect = [None, None, arena.ArenaState.LIST, arena.ArenaState.LIST]
    clock = iter(range(0, 1000, 2))
    runner = TransactionalRunnerBase(machine, runtime, sleep=lambda _: None, now=clock.__next__)
    runner._ORDINARY_TRANSITION_ACTIONS = {"test"}
    runtime.diagnostic_dir = None
    runner._execute_transition(action)
    assert window.click_content.call_args_list == [call((100, 20)), call((120, 30))]
    machine.preview.return_value = replace(action, content_pixels=False), None
    assert runner._retry_point(action, runtime.last_frame()) is None
