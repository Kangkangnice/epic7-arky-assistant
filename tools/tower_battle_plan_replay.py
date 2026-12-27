"""Developer-only Tower supervisor plan replay on original frames.

The ordering is a controlled offline sequence, not a recording of a live run.
There is no capture device or input dispatch callback.
"""
from collections.abc import Sequence
import math
from pathlib import Path

import numpy as np

from auto_game_unified.core import frame_geometry as geometry
from auto_game_unified.core.battle_supervisor import (
    BattleConfig,
    BattleSupervisor,
)
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import Runtime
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


def replay_tower_battle_plan(
    samples: Sequence[tuple[float, np.ndarray]], *, backend: str,
) -> dict:
    """Run production supervision on original fixture frames, recording but never dispatching actions."""
    if not samples:
        raise ValueError("Tower plan replay requires a nonempty fixture sequence")
    previous_at = -1.0
    for at, frame in samples:
        if not math.isfinite(at) or at < 0 or at <= previous_at:
            raise ValueError("Tower plan replay requires increasing nonnegative fixture times")
        geometry.require_render_frame(frame)
        previous_at = at

    def replay() -> dict:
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
            def click(self, point: tuple[int, int], action: str, *, content_pixels: bool = False) -> None:
                # The shared supervisor can propose actions, never dispatch them.
                assert content_pixels and geometry.is_content_point(point)
                plans.append({
                    "frame_index": index, "action": action, "battle_locked": gate.locked,
                    "content_point": point,
                })

        runtime = Recorder(sample, forbidden, swipe=forbidden, wake=forbidden,
                           back=forbidden, emit=lambda _: None, raw_landscape_capture=True, landscape_input_is_content=True)
        unknown = UnknownScreenWake(runtime, recovery_gate=gate)
        spectator = LobbySpectatorWake(runtime, recovery_gate=gate)

        def observe(frame, previous):
            reading = machine.observe_battle(frame, previous)
            frames.append({
                "frame_index": index, "battle_locked": gate.locked,
                "result_visible": reading.result_visible, "frame_valid": reading.frame_valid,
                "battle_visible": reading.battle_visible, "auto_state": reading.auto_state.value,
                "has_auto_point": reading.auto_point is not None,
                "unknown_recovery": unknown.handle_content(frame, context="战斗中").value,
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
        result = replay()
    return {
        "source": "constructed_offline_sequence", "continuous_capture": False,
        "supervisor_transport": "original_game_pixels",
        "dispatch": "forbidden", "retirement_ready": False, **result,
    }
