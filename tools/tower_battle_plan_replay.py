"""Developer-only Tower supervisor plan replay on separately archived frames.

The ordering is a controlled offline sequence, not a recording of a live run.
There is no capture device or input dispatch callback.
"""
from collections.abc import Sequence
import math
from pathlib import Path

import numpy as np

from auto_game_unified.core import frame_geometry as geometry
from auto_game_unified.core.battle_supervisor import (
    AutoBattleState,
    BattleConfig,
    BattleObservation,
    BattleSupervisor,
    valid_game_frame_content,
)
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.core.supervisor import meaningful_change_content
from auto_game_unified.games.epic7 import tower
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.games.epic7.unknown_screen import LobbySpectatorWake, UnknownScreenWake


class _EndOfSamples(Exception):
    pass


class _ExpectedStop(Exception):
    pass


class _ReplaySupervisor(BattleSupervisor):
    def _fail(self, label, message, screen):
        try:
            super()._fail(label, message, screen)
        except RuntimeError as error:
            raise _ExpectedStop(label) from error


def compare_tower_battle_plans(
    samples: Sequence[tuple[float, np.ndarray]], *, backend: str,
) -> dict:
    """Run the actual supervisor over each observer; record attempted actions only.

    Both supervisors receive the same compatibility frame stream so the
    unchanged supervisor's internal motion reading is held constant. The
    original-frame shadow only adapts known evidence fields: it has no action
    point and is not a native replacement for the production observer.
    """
    if not samples:
        raise ValueError("Tower plan replay requires a nonempty fixture sequence")
    previous_at = -1.0
    for at, frame in samples:
        if not math.isfinite(at) or at < 0 or at <= previous_at:
            raise ValueError("Tower plan replay requires increasing nonnegative fixture times")
        if frame.shape != (*geometry.REFERENCE_SIZE[::-1], 3) or frame.dtype != np.uint8:
            raise ValueError("Tower plan replay requires legacy RGB archives")
        if frame[:geometry.LEGACY_TOP].any() or frame[:, geometry.RENDER_SIZE[0]:].any():
            raise ValueError("Tower plan replay cannot reconstruct noncanonical historical padding")
        previous_at = at

    def replay(*, shadow: bool) -> dict:
        root = Path(__file__).resolve().parents[1] / "games/epic7/templates/tower"
        machine = tower.TowerStateMachine(
            resolve_template_dir(root, backend), initial_state=tower.TowerState.BATTLE,
        )
        gate = RecoveryGate()
        frames: list[dict] = []
        plans: list[dict] = []
        index = -1
        clock = samples[0][0]

        def sample():
            nonlocal index, clock
            index += 1
            if index >= len(samples):
                raise _EndOfSamples
            clock, saved = samples[index]
            frame = saved.view()
            frame.setflags(write=False)
            return frame

        def forbidden(*_args):
            raise AssertionError("Tower replay attempted a real input channel")

        class Recorder(Runtime):
            def click(self, point: tuple[int, int], action: str) -> None:
                # The shared supervisor can propose actions, never dispatch them.
                plans.append({
                    "frame_index": index, "action": action, "battle_locked": gate.locked,
                    "content_point": geometry.to_render_point(point),
                })

        runtime = Recorder(sample, forbidden, swipe=forbidden, wake=forbidden,
                           back=forbidden, emit=lambda _: None)
        unknown = UnknownScreenWake(runtime, recovery_gate=gate)
        spectator = LobbySpectatorWake(runtime, recovery_gate=gate)

        def observe(frame, previous):
            if shadow:
                render = geometry.render_view(frame)
                previous_render = None if previous is None else geometry.render_view(previous)
                kind = machine.observe_battle_content(render)
                evidence = tower.TowerContentBattleEvidence
                state = {
                    evidence.MANUAL_HUD: AutoBattleState.MANUAL,
                    evidence.AUTO_HUD: AutoBattleState.AUTO,
                }.get(kind, AutoBattleState.UNKNOWN)
                valid = valid_game_frame_content(render)
                reading = BattleObservation(
                    pre_battle_visible=False,
                    battle_visible=state is not AutoBattleState.UNKNOWN,
                    result_visible=kind in (evidence.FAILED, evidence.CLEAR, evidence.CARD),
                    frame_valid=valid,
                    auto_state=state,
                    # Do not borrow the legacy auto point: a raw point is not validated here.
                    business_progress=valid and meaningful_change_content(previous_render, render),
                )
            else:
                reading = machine.observe_battle(frame, previous)
            frames.append({
                "frame_index": index, "battle_locked": gate.locked,
                "result_visible": reading.result_visible, "frame_valid": reading.frame_valid,
                "battle_visible": reading.battle_visible, "auto_state": reading.auto_state.value,
                "has_auto_point": reading.auto_point is not None,
                "unknown_recovery": unknown.handle(frame, context="战斗中").value,
                # Also check a badly labeled caller cannot enter spectator while the lock is held.
                "spectator_recovery": spectator.handle(frame, context="等大厅").value,
            })
            return reading

        supervisor = _ReplaySupervisor(
            runtime, gate, BattleConfig(mode="tower"), now=lambda: clock, sleep=lambda _: None,
        )
        try:
            outcome = supervisor.run(observe, cycle=1).value
        except _EndOfSamples:
            outcome = "fixture_sequence_exhausted"
        except _ExpectedStop as error:
            outcome = str(error)
        return {
            "outcome": outcome, "frames": frames, "planned_clicks": plans,
            "battle_lock_released": not gate.locked,
        }

    with matching_backend(backend):
        legacy = replay(shadow=False)
        shadow = replay(shadow=True)
    return {
        "source": "constructed_offline_sequence", "continuous_capture": False,
        "supervisor_transport": "compatibility_frames_for_both_observers",
        "dispatch": "forbidden", "retirement_ready": False,
        "legacy": legacy, "original_observer_shadow": shadow,
        "same_action_plan": legacy["planned_clicks"] == shadow["planned_clicks"],
    }
