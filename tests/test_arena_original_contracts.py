"""Independent original-frame replay of the arena's production decision and input contracts."""
from dataclasses import asdict, is_dataclass
from functools import lru_cache
import json
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.image_io import imread
from auto_game_unified.core.matcher import Match, matching_backend
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.arena import (
    ArenaState, ArenaStateMachine, build_templates, detect_resume_point,
)
from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
ARENA = FIXTURES / "epic7_arena"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def _jsonable(value):
    return json.loads(json.dumps(value, default=lambda v: asdict(v) if is_dataclass(v) else v.value))


def _read(path):
    pixels = cv2.cvtColor(imread(path), cv2.COLOR_BGR2RGB)
    frame_geometry.require_render_frame(pixels)
    return pixels


@lru_cache(maxsize=2)
def _templates(backend):
    return build_templates(resolve_template_dir(TEMPLATES, backend))


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_actual_original_arena_replay_keeps_every_decision_and_point(backend):
    """Independent, frozen before-migration evidence: 35 real frames on each endpoint."""
    expected = json.loads((ARENA / "original_expectations.json").read_text(encoding="utf-8"))
    cases = {name.split("/", 1)[1]: case for name, case in expected.items() if name.startswith(backend + "/")}
    assert len(cases) == 35
    with matching_backend(backend):
        for name, case in sorted(cases.items()):
            pixels = _read(ARENA / name)
            templates = _templates(backend)
            machine = ArenaStateMachine(templates)
            assert machine._confirmed_opponent_tab(pixels) == case["tab"], name
            assert machine._has_overlay(pixels) == case["overlay"], name
            assert _jsonable(detect_resume_point(machine, pixels)) == case["resume"], name
            for anchor, target in case["anchors"].items():
                result = machine._locate(pixels, anchor)
                if target is None:
                    assert result is None, (name, anchor)
                    continue
                assert result is not None, (name, anchor)
                assert list(result.center) == target["center"], (name, anchor)
                assert result.scale == pytest.approx(target["scale"], abs=1e-6), (name, anchor)
                assert result.score == pytest.approx(target["score"], abs=1e-5), (name, anchor)
            assert machine.observe_outcome(pixels).value == case["outcome"], name
            assert machine.observe_outcome(pixels, quick=True).value == case["quick_outcome"], name
            battle = ArenaStateMachine(templates, initial_state=ArenaState.BATTLE).observe_battle(pixels, None)
            observed = _jsonable(battle)
            observed.pop("auto_evidence", None)  # diagnostic score precision is checked by the matching assertion above
            assert observed == case["battle"], name
            for state in ArenaState:
                state_machine = ArenaStateMachine(templates, initial_state=state, choose_opponent=lambda choices: choices[0])
                assert state_machine.is_in_state(pixels, state) == case["states"][state.value], (name, state)
                target = case["action"][state.value]
                try:
                    action = state_machine.next_action(pixels)
                except RuntimeError as error:
                    observed = {"error": type(error).__name__}
                else:
                    observed = _jsonable(action)
                    if observed is not None:
                        assert action.frame_size == frame_geometry.RENDER_SIZE
                        observed.pop("reason", None)
                assert observed == target, (name, state)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_arena_resume_navigation_entry_and_selected_contract(backend):
    """Real mode-choice frame plus explicit synthetic selected-anchor proof, not a real selected screenshot."""
    with matching_backend(backend):
        root = resolve_template_dir(TEMPLATES, backend)
        machine = ArenaStateMachine(_templates(backend))
        for name, expected in (
            ("arena_mode_regular_rank_20261005", "arena_mode"),
            ("quick_menu_over_arena_live_20261030", None),
            ("lobby_bright_illustration_live_20261215", None),
        ):
            frame = _read(FIXTURES / "epic7_navigation" / f"{name}.png")
            navigator = Epic7Navigator(
                build_navigation_templates(root),
                Runtime(lambda frame=frame: frame, lambda _: None),
            )
            observation = navigator.observe(frame)
            found = detect_resume_point(machine, frame, observed_page=observation.name)
            assert (found.entry if found is not None else None) == expected, name
        frame = _read(ARENA / "weekly_reward_claimed_live_20261117.png")
        assert detect_resume_point(machine, frame).state is ArenaState.LIST
        actual = machine._locate

        def selected_score(screen, key):
            if key == "challenge":
                return Match((959, 994), 1.0)
            if key == "list_ready":
                return Match((961, 996), .95)
            return actual(screen, key)

        with patch.object(machine, "_locate", side_effect=selected_score):
            assert detect_resume_point(machine, frame).state is ArenaState.SELECTED
            assert not machine.is_in_state(frame, ArenaState.LIST)
            with patch.object(machine, "_confirmed_opponent_tab", return_value=None):
                assert detect_resume_point(machine, frame) is None
            with patch.object(machine, "_shared_refresh_popup_visible", return_value=True):
                assert detect_resume_point(machine, frame) is None


@pytest.mark.parametrize("height,width", [(1132, 1982), (1080, 1919), (1080, 1921)])
def test_non_original_capture_geometry_is_rejected(height, width):
    """Invalid transport geometry is rejected independently of screenshot contents."""
    frame = np.full((height, width, 3), 127, dtype=np.uint8)
    machine = ArenaStateMachine(_templates("emulator"))
    with pytest.raises(ValueError):
        machine.next_action(frame)
    assert machine._confirmed_opponent_tab(frame) is None

def test_authentic_emulator_victory_receipt_requires_a_native_source():
    """The PC victory frame proves outcome, but not the emulator confirmation control."""
    with matching_backend("emulator"):
        frame = _read(ARENA / "result.png")
        machine = ArenaStateMachine(_templates("emulator"), initial_state=ArenaState.RESULT)
        point = detect_resume_point(machine, frame)
        assert point is not None and point.state is ArenaState.RESULT
        assert machine.observe_outcome(frame).value == "win"
        action = machine.next_action(frame)
        assert action.name == "confirm-result"
        assert action.frame_size == (1920, 1080)
        assert frame_geometry.is_content_point(action.point)
