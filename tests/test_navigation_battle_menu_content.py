"""Original game pixels can identify battle-menu anchors without a full frame rebuild."""
from pathlib import Path
from time import perf_counter

import numpy as np
import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.content_target import observe_content_pair
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
CASES = (
    ("expedition_battle_menu.png", "battle_menu"),
    ("battle_menu_season_tab_glow_live_20261210.png", "battle_menu"),
    ("expedition_season_menu.png", "season_menu"),
    ("battle_menu_third_tab_20261012.png", "battle_other_menu"),
    ("lobby_bright_illustration_live_20261215.png", "unknown"),
    ("quick_menu_over_lobby.png", "unknown"),
)


def _read(name):
    path = ROOT / "tests" / "fixtures" / "epic7_navigation" / name
    return read_rgb_fixture(path, crop_to_reference=False)


def _forbidden(*_args, **_kwargs):
    pytest.fail("read-only anchor check must not capture, click or rebuild a compatibility frame")


@pytest.fixture(params=["pc", "emulator"])
def navigator(request, monkeypatch):
    profile = request.param
    templates = resolve_template_dir(ROOT / "games" / "epic7" / "templates", profile)
    runtime = Runtime(_forbidden, _forbidden, swipe=_forbidden, wake=_forbidden, back=_forbidden)
    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", _forbidden)
    with matching_backend(profile):
        yield Epic7Navigator(build_navigation_templates(templates), runtime, template_root=templates)


@pytest.mark.parametrize(("name", "expected"), CASES)
def test_battle_menu_original_pixel_anchors(navigator, name, expected):
    legacy = _read(name)
    verdict = navigator.observe_battle_menu_anchors_content(frame_geometry.render_view(legacy))
    assert verdict.name == expected
    if expected != "unknown":
        assert verdict == navigator.observe(legacy)


@pytest.mark.parametrize(("path", "expected"), CASES[1:3] + (CASES[5],))
def test_two_independent_game_frames_report_each_anchors_result(navigator, path, expected):
    frames = tuple(frame_geometry.render_view(_read(name)) for name in (CASES[0][0], path))
    calls = iter(frames)
    pair = observe_content_pair(lambda: (next(calls), "same-test-target", perf_counter()))
    first = navigator.observe_battle_menu_anchors_content(pair.first.rgb)
    second = navigator.observe_battle_menu_anchors_content(pair.second.rgb)
    assert first.name == "battle_menu"
    assert second.name == expected


def test_invalid_raw_pixels_never_confirm_battle_menu(navigator):
    assert navigator.observe_battle_menu_anchors_content(np.zeros((1080, 1920, 3), np.uint8)).name == "invalid"
