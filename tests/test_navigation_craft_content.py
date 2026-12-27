"""Archived workshop navigation: strict interior evidence, no inputs."""
from pathlib import Path

import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATE_ROOT = ROOT / "games" / "epic7" / "templates"
CASES = (
    ("epic7_craft_equipment/home.png", True),
    ("epic7_craft_equipment/craft_menu_pc_live_20261204.png", True),
    ("epic7_craft_equipment/craft_menu_timeout_pc_live_20261204.png", True),
    # A visible selected tab remains even when the result is open: current page identity.
    ("epic7_craft_equipment/result_pc_live_20261205.png", True),
    ("epic7_blacksmith/emu_01_home_01.png", False),
    ("epic7_blacksmith/pc_home_full_20261213.png", False),
)


@pytest.fixture(params=["pc", "emulator"])
def navigator(request):
    profile = request.param
    templates = resolve_template_dir(TEMPLATE_ROOT, profile)

    def forbidden(*_args):
        pytest.fail("navigation observation must not capture or issue input")

    runtime = Runtime(forbidden, forbidden, swipe=forbidden, wake=forbidden, back=forbidden)
    with matching_backend(profile):
        yield Epic7Navigator(build_navigation_templates(templates), runtime, template_root=templates)


@pytest.mark.parametrize(("name", "craft"), CASES)
def test_workshop_exact_interior_roi_and_navigation(navigator, name, craft):
    screen = read_rgb_fixture(FIXTURES / name)
    frame_geometry.require_render_frame(screen)
    located = navigator._locate(screen, "craft_home_tab")
    assert (located is not None) is craft
    assert (navigator.observe(screen).name == "craft_home") is craft


def test_workshop_anchor_is_confined_to_original_roi(navigator):
    screen = read_rgb_fixture(FIXTURES / CASES[0][0])
    frame_geometry.require_render_frame(screen)
    assert navigator._locate(screen, "craft_home_tab") is not None
    x, y, w, h = navigator._REGIONS["craft_home_tab"]
    assert (x, y, w, h) == (10, 108, 120, 120)
    screen[y:y + h, x:x + w] = 0
    assert navigator._locate(screen, "craft_home_tab") is None
