"""Archived checks for the Moon Tower arrival anchors in original pixels."""
from pathlib import Path

import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
from auto_game_unified.games.epic7.shared_text import find_exact_content_text
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
CASES = (
    ("epic7_tower/home.png", True),
    ("epic7_tower/home_2.png", True),
    ("epic7_tower/home_alt.png", True),
    ("epic7_tower/conquered.png", False),
    ("epic7_tower/floor_list.png", False),
    ("epic7_moonlight_theater/episode_fresh.png", False),
    ("epic7_navigation/expedition_season_menu.png", False),
    ("epic7_expedition/home_pc_live_20261204.png", False),
)


def _read(name):
    return read_rgb_fixture(ROOT / "tests" / "fixtures" / name)


def _forbidden(*_args, **_kwargs):
    pytest.fail("content arrival evidence must not capture, send input or issue other input")


@pytest.fixture(params=["pc", "emulator"])
def navigator(request):
    root = resolve_template_dir(ROOT / "games" / "epic7" / "templates", request.param)
    runtime = Runtime(_forbidden, _forbidden, swipe=_forbidden, wake=_forbidden, back=_forbidden)
    with matching_backend(request.param):
        yield Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)


@pytest.mark.parametrize(("name", "landed"), CASES)
def test_tower_home_original_archives(navigator, name, landed):
    raw = _read(name)
    frame_geometry.require_render_frame(raw)
    before = navigator.observe(raw)
    assert (before.name == "tower_home") is landed
    after = navigator.observe_tower_home_anchors_content(raw)
    assert after.name == ("tower_home" if landed else "unknown")
    if landed:
        assert after.confidence == pytest.approx(before.confidence, abs=1e-6, rel=0)


def test_tower_home_content_requires_both_anchors(navigator):
    tower = _read(CASES[0][0]).copy()
    button_only = _read("epic7_moonlight_theater/episode_fresh.png").copy()
    frame_geometry.require_render_frame(tower)
    frame_geometry.require_render_frame(button_only)
    title_only = tower.copy()
    # Constructed counterexamples: one visual anchor, never an actual capture.
    button_band = (slice(898, 1080), slice(1400, 1920))
    button_only[button_band] = tower[button_band]
    title_only[button_band] = 0

    title_roi = frame_geometry.ContentSearchRegion((0, 178, 500, 125))
    for frame, button, title in ((button_only, True, False), (title_only, False, True)):
        assert (navigator._locate(frame, "tower_home") is not None) is button
        assert (find_exact_content_text(frame, title_roi, "欧多马顿塔") is not None) is title
        assert navigator.observe_tower_home_anchors_content(frame).name == "unknown"
