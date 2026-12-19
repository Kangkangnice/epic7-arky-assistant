"""Archived maze detail arrivals without Runtime or shop actions."""
from pathlib import Path

import pytest

from auto_game_unified.tools import legacy_frame_archive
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
def test_maze_detail_original_pixels_keep_classifier_precedence(machine, name, detail, monkeypatch):
    legacy = _screen(name)
    raw = frame_geometry.render_view(legacy).copy()

    def forbid_canvas(*_args):
        pytest.fail("maze detail recognition must not embed an original frame")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    before = machine.observe_page(legacy)
    after = machine.observe_page(legacy, detail_render=raw)
    assert after == before
    assert (after is LabyrinthStoneState.LABYRINTH_DETAIL) is detail
    reference = machine._locate(legacy, "select_team_button")
    candidate = machine._locate(raw, "select_team_button", content_render=raw)
    assert candidate == reference
    if detail:
        assert candidate is not None and frame_geometry.to_render_point(candidate.center) is not None


def test_observed_maze_arrival_matches_existing_open_labyrinth_transition(machine):
    battle = _screen("epic7_labyrinth_stone/battle_menu.png")
    action = machine.next_action(battle)
    assert action is not None and action.name == "open-labyrinth"
    for name, expected in (
        (CASES[0][0], LabyrinthStoneState.LABYRINTH_DETAIL),
        (CASES[2][0], LabyrinthStoneState.LABYRINTH_LIST),
    ):
        landing = _screen(name)
        arrived = machine.observe_page(landing, detail_render=frame_geometry.render_view(landing))
        assert arrived is expected and state_label(arrived) in action.target_pages


def test_missing_original_select_team_button_is_not_recovered_from_old_frame(machine):
    legacy = _screen(CASES[0][0])
    raw = frame_geometry.render_view(legacy).copy()
    atom = machine.templates.evidence.atom("select_team_button")
    rect = frame_geometry.clip_legacy_region_to_render(atom.region)
    assert rect is not None
    x, y, w, h = rect
    raw[y:y + h, x:x + w] = 0
    assert machine.observe_page(legacy) is LabyrinthStoneState.LABYRINTH_DETAIL
    assert machine.observe_page(legacy, detail_render=raw) is not LabyrinthStoneState.LABYRINTH_DETAIL
