"""Archived checks for the Moon Tower arrival anchors in original pixels."""
from pathlib import Path

import pytest

from auto_game_unified.tests import legacy_frame_archive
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
    return read_rgb_fixture(ROOT / "tests" / "fixtures" / name, crop_to_reference=False)


def _forbidden(*_args, **_kwargs):
    pytest.fail("content arrival evidence must not capture, send input or reconstruct padding")


def _guard_local_button_window(navigator, monkeypatch):
    read = frame_geometry.render_roi_for_legacy_region

    def bounded(frame, region, **kwargs):
        assert frame.shape == (1080, 1920, 3)
        assert region == navigator._REGIONS["tower_home"]
        return read(frame, region, **kwargs)

    monkeypatch.setattr(frame_geometry, "render_roi_for_legacy_region", bounded)


@pytest.fixture(params=["pc", "emulator"])
def navigator(request):
    root = resolve_template_dir(ROOT / "games" / "epic7" / "templates", request.param)
    runtime = Runtime(_forbidden, _forbidden, swipe=_forbidden, wake=_forbidden, back=_forbidden)
    with matching_backend(request.param):
        yield Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)


@pytest.mark.parametrize(("name", "landed"), CASES)
def test_tower_home_content_archives(navigator, name, landed, monkeypatch):
    full = _read(name)
    if full.shape[:2] == (frame_geometry.RENDER_SIZE[1], frame_geometry.RENDER_SIZE[0]):
        raw = full.copy()
        full = legacy_frame_archive.embed_render_frame(raw)
    else:
        raw = frame_geometry.render_view(full).copy()
    before = navigator.observe(full)
    assert (before.name == "tower_home") is landed
    hybrid = navigator._observe_page(full, content_render=raw)
    assert hybrid.name == before.name
    assert hybrid.confidence == pytest.approx(before.confidence, abs=1e-6, rel=0)

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", _forbidden)
    _guard_local_button_window(navigator, monkeypatch)
    after = navigator.observe_tower_home_anchors_content(raw)
    assert after.name == ("tower_home" if landed else "unknown")
    if landed:
        assert after.confidence == pytest.approx(before.confidence, abs=1e-6, rel=0)


def test_tower_home_content_requires_both_anchors(navigator, monkeypatch):
    tower = frame_geometry.render_view(_read(CASES[0][0])).copy()
    button_only = frame_geometry.render_view(_read("epic7_moonlight_theater/episode_fresh.png")).copy()
    title_only = tower.copy()
    button_band = (slice(898, 1080), slice(1400, 1920))
    button_only[button_band] = tower[button_band]
    title_only[button_band] = 0

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", _forbidden)
    _guard_local_button_window(navigator, monkeypatch)
    title_roi = frame_geometry.ContentSearchRegion.from_legacy((0, 230, 500, 125))
    for frame, button, title in ((button_only, True, False), (title_only, False, True)):
        assert (navigator._locate(frame, "tower_home", content_render=frame) is not None) is button
        assert (find_exact_content_text(frame, title_roi, "欧多马顿塔") is not None) is title
        assert navigator.observe_tower_home_anchors_content(frame).name == "unknown"
