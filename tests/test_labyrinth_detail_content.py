"""Archived maze detail arrivals without Runtime or shop actions."""
from pathlib import Path

import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7.labyrinth_stone import LabyrinthStoneState, LabyrinthStoneStateMachine, state_label
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "labyrinth_stone"
CASES = (
    ("epic7_labyrinth_stone/labyrinth_detail.png", True),
    ("epic7_labyrinth_stone/detail_after_giveup.png", True),
    ("epic7_labyrinth_stone/labyrinth_list.png", False),
    ("epic7_labyrinth_stone_pc/labyrinth_list_pc_20261106_live.png", False),
    ("epic7_labyrinth_stone_pc/labyrinth_list_pc_20261106_timeout.png", False),
    ("epic7_labyrinth_stone_pc/season_menu_pc_20261104.png", False),
    ("epic7_labyrinth_stone/team_ready.png", False),
)


def _screen(name):
    return read_rgb_fixture(FIXTURES / name, crop_to_reference=False)


@pytest.fixture(params=["pc", "emulator"])
def machine(request):
    profile = request.param
    with matching_backend(profile):
        yield LabyrinthStoneStateMachine(resolve_template_dir(TEMPLATES, profile))


@pytest.mark.parametrize(("name", "detail"), CASES)
def test_maze_detail_original_pixels_keep_classifier_precedence(machine, name, detail):
    frame = _screen(name)
    after = machine.observe_page(frame)
    assert (after is LabyrinthStoneState.LABYRINTH_DETAIL) is detail
    if detail:
        candidate = machine._locate(frame, "select_team_button")
        assert candidate is not None and frame_geometry.is_content_point(candidate.center)


def test_observed_maze_arrival_matches_existing_open_labyrinth_transition(machine):
    battle = _screen("epic7_labyrinth_stone/battle_menu.png")
    action = machine.next_action(battle)
    assert action is not None and action.name == "open-labyrinth"
    for name, expected in (
        (CASES[0][0], LabyrinthStoneState.LABYRINTH_DETAIL),
        (CASES[2][0], LabyrinthStoneState.LABYRINTH_LIST),
    ):
        landing = _screen(name)
        arrived = machine.observe_page(landing)
        assert arrived is expected and state_label(arrived) in action.target_pages


def test_missing_original_select_team_button_is_not_recovered_from_old_frame(machine):
    frame = _screen(CASES[0][0])
    raw = frame.copy()
    atom = machine.templates.evidence.atom("select_team_button")
    rect = atom.region
    assert rect is not None
    x, y, w, h = rect
    raw[y:y + h, x:x + w] = 0
    assert machine.observe_page(frame) is LabyrinthStoneState.LABYRINTH_DETAIL
    assert machine.observe_page(raw) is not LabyrinthStoneState.LABYRINTH_DETAIL
