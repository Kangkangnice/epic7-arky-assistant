"""Offline original-pixel observation of the season-menu expedition card."""
from pathlib import Path

import numpy as np
import pytest

from auto_game_unified.tests import legacy_frame_archive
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
    ("epic7_navigation/expedition_season_menu.png", "season_menu", (1080, 357)),
    ("epic7_navigation/expedition_season_menu_live_20260917.png", "season_menu", (1540, 357)),
    ("epic7_labyrinth_stone_pc/season_menu_pc_20261104.png", "season_menu", None),
    ("epic7_tower/season.png", "season_menu", None),
    ("epic7_navigation/expedition_battle_menu.png", "battle_menu", None),
    ("epic7_navigation/battle_menu_third_tab_20261012.png", "battle_other_menu", None),
    ("epic7_navigation/arena_mode_regular_20261005.png", "arena_mode", None),
    ("epic7_navigation/expedition_home.png", "expedition_home", None),
    ("epic7_expedition/difficulty_pc_live_20261205_phase1.png", "unknown", None),
)


def _forbidden(*_args):
    pytest.fail("expedition entry observation cannot capture, click or embed a full canvas")


@pytest.fixture(params=["pc", "emulator"])
def navigator(request):
    profile = request.param
    root = resolve_template_dir(TEMPLATES, profile)
    runtime = Runtime(_forbidden, _forbidden, swipe=_forbidden, wake=_forbidden, back=_forbidden)
    with matching_backend(profile):
        yield Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)


@pytest.mark.parametrize(("name", "page", "center"), CASES)
def test_archived_expedition_entry_is_distinct_from_season_page(navigator, name, page, center, monkeypatch):
    legacy = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    if legacy.shape == (1080, 1920, 3):
        navigator.runtime.raw_landscape_capture = True
        assert navigator.observe(legacy).name == page
        assert navigator._locate(legacy, "expedition_entry", content_render=legacy) is None
        return
    raw = frame_geometry.render_view(legacy).copy()
    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", _forbidden)
    assert navigator.observe(legacy).name == page
    expected = navigator._locate(legacy, "expedition_entry")
    candidate = navigator._locate(raw, "expedition_entry", content_render=raw)
    assert candidate == expected
    if center is None:
        assert candidate is None
    else:
        assert candidate is not None and candidate.center == center
        assert frame_geometry.to_render_point(candidate.center) == (center[0], center[1] - 52)


def test_expedition_entry_reads_only_visible_columns(navigator, monkeypatch):
    legacy = read_rgb_fixture(FIXTURES / CASES[1][0], crop_to_reference=False)
    raw = frame_geometry.render_view(legacy).copy()
    region = navigator._REGIONS["expedition_entry"]
    with pytest.raises(ValueError, match="padding"):
        frame_geometry.ContentSearchRegion.from_legacy(region)
    original = frame_geometry.render_roi_for_legacy_region
    observed = []

    def record(frame, box, **kwargs):
        result = original(frame, box, **kwargs)
        assert result is not None and box == region
        observed.append(result.pixels.shape)
        assert np.shares_memory(result.pixels, raw)
        np.testing.assert_array_equal(result.pixels, raw[188:448, 400:])
        return result

    monkeypatch.setattr(frame_geometry, "render_roi_for_legacy_region", record)
    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", _forbidden)
    assert navigator._locate(raw, "expedition_entry", content_render=raw) is not None
    assert observed == [(260, 1520, 3)]
