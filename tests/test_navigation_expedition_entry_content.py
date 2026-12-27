"""Offline original-pixel observation of the season-menu expedition card."""
from pathlib import Path

import numpy as np
import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates"
CASES = (
    ("epic7_navigation/expedition_season_menu.png", "season_menu", (1080, 305)),
    ("epic7_navigation/expedition_season_menu_live_20260917.png", "season_menu", (1540, 305)),
    ("epic7_labyrinth_stone_pc/season_menu_pc_20261104.png", "season_menu", None),
    ("epic7_tower/season.png", "season_menu", None),
    ("epic7_navigation/expedition_battle_menu.png", "battle_menu", None),
    ("epic7_navigation/battle_menu_third_tab_20261012.png", "battle_other_menu", None),
    ("epic7_navigation/arena_mode_regular_20261005.png", "arena_mode", None),
    ("epic7_navigation/expedition_home.png", "expedition_home", None),
    ("epic7_expedition/difficulty_pc_live_20261205_phase1.png", "unknown", None),
)


def _forbidden(*_args):
    pytest.fail("expedition entry observation cannot capture, click or issue other input")


@pytest.fixture(params=["pc", "emulator"])
def navigator(request):
    profile = request.param
    root = resolve_template_dir(TEMPLATES, profile)
    runtime = Runtime(_forbidden, _forbidden, swipe=_forbidden, wake=_forbidden, back=_forbidden)
    with matching_backend(profile):
        yield Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)


@pytest.mark.parametrize(("name", "page", "center"), CASES)
def test_original_expedition_entry_is_distinct_from_season_page(navigator, name, page, center):
    raw = read_rgb_fixture(FIXTURES / name)
    frame_geometry.require_render_frame(raw)
    assert navigator.observe(raw).name == page
    candidate = navigator._locate(raw, "expedition_entry")
    if center is None:
        assert candidate is None
    else:
        assert candidate is not None and candidate.center == center
        assert frame_geometry.is_content_point(center)


def test_expedition_entry_reads_only_visible_columns(navigator, monkeypatch):
    from contextlib import contextmanager
    from auto_game_unified.games.epic7 import navigation

    raw = read_rgb_fixture(FIXTURES / CASES[1][0])
    frame_geometry.require_render_frame(raw)
    region = (400, 188, 1520, 260)
    assert navigator._REGIONS["expedition_entry"] == region
    original = navigation.trace_content_search
    observed = []

    @contextmanager
    def record(frame, box):
        with original(frame, box) as pixels:
            assert frame is raw and box.rect == region
            observed.append(pixels.shape)
            assert np.shares_memory(pixels, raw)
            np.testing.assert_array_equal(pixels, raw[188:448, 400:])
            yield pixels

    monkeypatch.setattr(navigation, "trace_content_search", record)
    assert navigator._locate(raw, "expedition_entry") is not None
    assert observed and set(observed) == {(260, 1520, 3)}
