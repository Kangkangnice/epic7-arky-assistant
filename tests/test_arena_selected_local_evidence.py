"""Independent original local-pixel assertions for the archived detail page."""
from hashlib import sha256
from pathlib import Path

import numpy as np
import pytest

from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7.arena import ArenaState, ArenaStateMachine, build_templates, detect_resume_point
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.arena_selected_observation import (
    selected_anchor, selected_carrier, selected_observation, selected_roi,
)


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_intact_selected_control_pixels_and_business_decision(backend):
    with matching_backend(backend):
        machine = ArenaStateMachine(
            build_templates(resolve_template_dir(TEMPLATES, backend)), initial_state=ArenaState.SELECTED,
        )
        ready = selected_anchor(machine, "list_ready")
        challenge = selected_anchor(machine, "challenge")
        assert ready.score == pytest.approx(.9552567743, abs=1e-5)
        assert challenge.score == pytest.approx(1.0, abs=1e-5)
        assert ready.center == (960, 996)
        assert challenge.center == (958, 994)
        frame = selected_carrier()
        with selected_observation(frame):
            assert machine.is_in_state(frame, ArenaState.SELECTED)
            assert not machine.is_in_state(frame, ArenaState.LIST)
            assert detect_resume_point(machine, frame).state is ArenaState.SELECTED
            action = machine.next_action(frame)
            assert (action.name, action.point, action.source_state, action.target_states) == (
                "challenge", challenge.center, ArenaState.SELECTED, (ArenaState.TEAM,),
            )


def test_selected_local_source_integrity_and_real_active_tab_pixels():
    # Source public archive SHA256 562e139c81407605a78dcbb7ae815e0e3959672d8feaaee87e1c42cb49e4bacb.
    # Exact unscaled crop offsets and RGB digests preserve the provenance of each witness.
    expected = {
        "bottom": ((229, 520, 3), "a88cc2a24825d0e5190654cbef9d9c8acb8eb280ef7ffd02494ca8955fb83b13"),
        "tab": ((265, 14, 3), "b2c210d723d888a033110f926c9c3f2e4c558a9719d678cbe65bcad4d52f5770"),
        "popup_title": ((205, 560, 3), "8859bb86608dfe68d31022729080b535dc52684450de4765faeb2d15951dd462"),
        "hub_title": ((60, 95, 3), "56eaedb970f00827af4675d593e4a2f130193ffa4f7b6e49b2d59395e2efad5c"),
    }
    for name, (shape, digest) in expected.items():
        pixels = selected_roi(name)
        assert pixels.shape == shape
        assert sha256(pixels.tobytes()).hexdigest() == digest

    rgb = selected_roi("tab").astype(np.int16)
    red, green, blue = (rgb[..., channel] for channel in range(3))
    mask = (blue >= 130) & (blue - red >= 65) & (green - red >= 22)
    assert np.count_nonzero(mask[:115].any(axis=1)) == 115
    assert np.count_nonzero(mask[150:265].any(axis=1)) == 0
