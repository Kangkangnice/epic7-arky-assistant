"""Archived fixtures separate a route receipt from the shared close affordance."""

from pathlib import Path

import pytest

from auto_game_unified import main
from auto_game_unified.tests import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7.evidence.moonlight_receipt_content import moonlight_viewing_receipt_content
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.games.epic7.moonlight_theater import MoonlightStateMachine, build_moonlight_templates
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games/epic7/templates"
FIXTURES = ROOT / "tests/fixtures"


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_original_receipt_does_not_inherit_generic_close(backend, monkeypatch):
    root = resolve_template_dir(TEMPLATES, backend)
    spec = get_mode("moonlight_theater")
    guard = main.build_route_popup_guard(spec, {}, root, allow_battle_start_confirm=False)
    machine = MoonlightStateMachine(build_moonlight_templates(root / "moonlight_theater"))
    archives = (
        ("epic7_moonlight_theater/reward_popup.png", True),
        ("epic7_global/unregistered_click_close_live_20261122.png", False),
        ("epic7_global/unregistered_click_close_with_arrow_live_20261122.png", False),
        ("epic7_global/unregistered_click_close_with_arrow_second_live_20261122.png", False),
    )

    def no_canvas(*_args):
        pytest.fail("Receipt identification must not reconstruct the full compatibility canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", no_canvas)
    with matching_backend(backend):
        for name, viewing_receipt in archives:
            frame = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)[:1132, :1982]
            raw = frame_geometry.render_view(frame).copy()
            local_close = machine._locate(frame, "reward_popup_close")
            generic_point = guard.find_unknown_close(frame, original_pixels=False)
            assert local_close is not None and generic_point is not None
            assert guard._find_popup(frame)[0] is None
            if viewing_receipt:
                # Receipt and generic closure are not interchangeable actions.
                assert local_close.center[1] < generic_point[1]
            assert moonlight_viewing_receipt_content(raw) is viewing_receipt

def _original_receipt_runner(backend, frame_box, clicks, *, emit=lambda _: None):
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.moonlight_theater import MoonlightRunner, MoonlightState

    root = resolve_template_dir(TEMPLATES, backend)
    machine = MoonlightStateMachine(
        build_moonlight_templates(root / "moonlight_theater"),
        initial_state=MoonlightState.EPISODE, content_pixels=True,
    )
    runtime = Runtime(
        capture=lambda: frame_box[0].copy(), click=clicks.append,
        raw_landscape_capture=True, landscape_input_is_content=True, emit=emit,
    )
    return machine, runtime, MoonlightRunner(machine, runtime, sleep=lambda _: None)


def _original(name):
    return frame_geometry.render_view(read_rgb_fixture(FIXTURES / f"{name}.png"))


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_original_moonlight_receipt_accepts_only_bound_claim_and_verified_exit(backend, monkeypatch):
    from dataclasses import replace

    from auto_game_unified.core.runtime import PurchaseReceiptUnclear
    from auto_game_unified.games.epic7.moonlight_theater import MoonlightAction, MoonlightState, state_label

    def no_canvas(*_args):
        pytest.fail("original receipt rebuilt the full compatibility canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", no_canvas)
    reward = _original("epic7_moonlight_theater/reward_popup")
    episode = _original("epic7_moonlight_theater/episode_reward")
    claimed = _original("epic7_moonlight_theater/episode_claimed")
    blocker = _original("epic7_global/unregistered_click_close_with_arrow_live_20261122")
    frame_box, clicks = [reward], []
    with matching_backend(backend):
        machine, runtime, runner = _original_receipt_runner(backend, frame_box, clicks)

        # A valid viewing reward is not owned before an actual claim input.
        assert machine.next_action(runtime.capture()) is None
        with pytest.raises(PurchaseReceiptUnclear):
            runner._perform_action(
                MoonlightAction(name="close-reward", point=frame_geometry.to_render_point((959, 842)))
            )
        assert not clicks

        frame_box[0] = episode
        screen = runtime.capture()
        action, _ = machine.preview(screen)
        assert action is not None and action.name == "claim-reward"
        assert machine._claim_sent_at is None and not machine.claimed_current
        assert machine.next_action(screen) == action
        claim_point = frame_geometry.to_render_point((1307, 932))
        close_point = frame_geometry.to_render_point((964, 842))
        runner._perform_action(action)
        assert clicks == [claim_point]
        assert machine._claim_sent_at is not None and not machine.claimed_current
        with pytest.raises(PurchaseReceiptUnclear):
            runner._perform_action(action)
        with pytest.raises(PurchaseReceiptUnclear):
            runner._close_out()
        assert clicks == [claim_point]

        frame_box[0] = blocker
        assert machine.next_action(runner._capture_frame()) is None
        with pytest.raises(PurchaseReceiptUnclear):
            runner._perform_action(
                MoonlightAction(name="close-reward", point=frame_geometry.to_render_point((959, 893)))
            )
        assert clicks == [claim_point]

        frame_box[0] = reward
        close = machine.next_action(runner._capture_frame())
        assert close is not None and close.name == "close-reward"
        assert close.point == close_point
        with pytest.raises(PurchaseReceiptUnclear):
            runner._perform_action(replace(close, point=frame_geometry.to_render_point((959, 893))))
        runner._perform_action(close)
        assert clicks == [claim_point, close_point]
        assert not machine.claimed_current
        with pytest.raises(PurchaseReceiptUnclear):
            runner._perform_action(close)

        frame_box[0] = episode  # Still marked claimable, not proof of a completed dismissal.
        assert machine.next_action(runner._capture_frame()) is None
        assert not runner._transition_completed(close, None, machine._confirmed_page)
        assert not machine.claimed_current
        frame_box[0] = claimed
        assert machine.next_action(runner._capture_frame()) is None
        assert machine._confirmed_page == state_label(MoonlightState.EPISODE)
        assert runner._transition_completed(close, None, machine._confirmed_page)
        assert machine.claimed_current and machine._claim_sent_at is None
        assert runtime.find_unknown_popup(runtime.last_frame()) is None


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_original_moonlight_runner_dispatches_owned_reward_once(backend, monkeypatch):
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.moonlight_theater import MoonlightRunner, MoonlightState

    def no_canvas(*_args):
        pytest.fail("original receipt rebuilt the full compatibility canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", no_canvas)
    sequence = tuple(_original(f"epic7_moonlight_theater/{name}") for name in (
        "episode_reward", "reward_popup", "episode_claimed", "list_no_free",
    ))
    root = resolve_template_dir(TEMPLATES, backend)
    spec = get_mode("moonlight_theater")
    guard = main.build_route_popup_guard(spec, {}, root, allow_battle_start_confirm=False)
    ticks = 0
    calls = []
    logs = []

    def capture():
        nonlocal ticks
        ticks += 1
        assert ticks < 40, logs[-16:]
        return sequence[len(calls)].copy()

    with matching_backend(backend):
        runtime = Runtime(
            capture=capture, click=calls.append, raw_landscape_capture=True,
            landscape_input_is_content=True,
            monotonic=lambda: float(ticks), emit=logs.append,
        )
        runtime.set_capture_guard(guard.handle_original)
        machine = MoonlightStateMachine(
            root / "moonlight_theater", initial_state=MoonlightState.EPISODE,
            content_pixels=True,
        )
        runner = MoonlightRunner(machine, runtime, sleep=lambda _: None)
        assert runner.run(max_cycles=1) == 1
        expected_calls = [
            frame_geometry.to_render_point((1307, 932)),
            frame_geometry.to_render_point((964, 842)),
        ]
        assert calls[:2] == expected_calls
        assert calls.count(expected_calls[0]) == calls.count(expected_calls[1]) == 1
        assert any("完成=close-reward" in line for line in logs)
        assert machine._claim_sent_at is None and machine.claimed_current
        assert runtime.find_unknown_popup(runtime.last_frame()) is None


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_original_moonlight_runner_ticket_to_owned_reward(backend, monkeypatch):
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.moonlight_theater import MoonlightRunner, MoonlightState

    sequence = (
        ("entry_side_story", "open-theater"),
        ("list_free", "prev-theater"),
        ("list_free", "enter-theater"),
        ("episode_fresh", "watch-episode"),
        ("ticket", "accept-ticket"),
        ("guide", "confirm-guide"),
        ("story", "advance-story"),
        ("clear", "advance-clear"),
        ("episode_reward", "claim-reward"),
        ("reward_popup", "close-reward"),
        ("episode_claimed", "leave-theater"),
        ("list_no_free", None),
    )
    frames = tuple(_original(f"epic7_moonlight_theater/{name}") for name, _ in sequence)
    root = resolve_template_dir(TEMPLATES, backend)
    spec = get_mode("moonlight_theater")
    guard = main.build_route_popup_guard(spec, {}, root, allow_battle_start_confirm=False)
    ticks = 0
    calls = []
    logs = []

    def capture():
        nonlocal ticks
        ticks += 1
        assert ticks < 120, logs[-24:]
        return frames[len(calls)].copy()

    def click(point):
        _, expected = sequence[len(calls)]
        assert f"动作={expected}" in logs[-1], (len(calls), logs[-10:])
        calls.append((expected, point))

    def no_canvas(*_args):
        pytest.fail("original theater rebuilt the full compatibility canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", no_canvas)
    with matching_backend(backend):
        runtime = Runtime(
            capture=capture, click=click, raw_landscape_capture=True,
            landscape_input_is_content=True,
            monotonic=lambda: float(ticks), emit=logs.append,
        )
        runtime.set_capture_guard(guard.handle_original)
        machine = MoonlightStateMachine(
            root / "moonlight_theater", initial_state=MoonlightState.ENTRY,
            content_pixels=True,
        )
        runner = MoonlightRunner(machine, runtime, sleep=lambda _: None)
        assert runner.run(max_cycles=1) == 1
        names = [name for name, _ in calls]
        assert names.count("accept-ticket") == 1
        assert names.count("claim-reward") == names.count("close-reward") == 1
        assert machine._ticket_submitted_at is None
        assert machine._claim_sent_at is None and machine.claimed_current
        assert runtime.find_unknown_popup(runtime.last_frame()) is None
