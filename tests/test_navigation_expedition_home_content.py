"""Archived strict original-pixel evidence of the expedition home arrival."""
from pathlib import Path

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
    ("epic7_expedition/home.png", "expedition_home"),
    ("epic7_expedition/home_changed_badge.png", "expedition_home"),
    ("epic7_expedition/home_pc_live_20261204.png", "expedition_home"),
    ("epic7_navigation/expedition_home.png", "expedition_home"),
    ("epic7_navigation/expedition_season_menu.png", "season_menu"),
    ("epic7_navigation/expedition_season_menu_live_20260917.png", "season_menu"),
    ("epic7_expedition/difficulty_pc_live_20261205_phase1.png", "unknown"),
    ("epic7_expedition/empty_posters_live.png", "unknown"),
    ("epic7_tower/home.png", "tower_home"),
    ("epic7_tower/home_alt.png", "tower_home"),
)


def _forbidden(*_args, **_kwargs):
    pytest.fail("read-only expedition landing must not capture, click or pad the frame")


def _render(frame):
    return (
        frame.copy() if frame.shape == (1080, 1920, 3)
        else frame_geometry.render_view(frame).copy()
    )


@pytest.fixture(params=["pc", "emulator"])
def navigator(request):
    profile = request.param
    root = resolve_template_dir(TEMPLATES, profile)
    runtime = Runtime(_forbidden, _forbidden, swipe=_forbidden, wake=_forbidden, back=_forbidden)
    with matching_backend(profile):
        yield Epic7Navigator(build_navigation_templates(root), runtime, template_root=root), profile


@pytest.mark.parametrize(("name", "label"), CASES)
def test_expedition_home_strict_original_archive(navigator, name, label, monkeypatch):
    n, profile = navigator
    legacy = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    raw = _render(legacy)
    is_raw = legacy.shape == raw.shape
    if is_raw:
        monkeypatch.setattr(n.runtime, "raw_landscape_capture", True)
    content_render = legacy if is_raw else raw
    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", _forbidden)
    before = n.observe(legacy)
    after = n._observe_page(legacy, content_render=content_render)
    assert after.name == before.name
    # The narrower search ROI may change the last bits of OpenCV normalization.
    assert after.confidence == pytest.approx(before.confidence, rel=0, abs=1e-6)
    pc_capture = name.endswith("home_pc_live_20261204.png")
    if profile == "emulator" and pc_capture:
        label = "unknown"
    assert after.name == label
    reference = n._locate(legacy, "expedition_home")
    candidate = n._locate(content_render, "expedition_home", content_render=content_render)
    if label == "expedition_home":
        assert candidate is not None and reference is not None
        assert candidate.center == reference.center
        assert candidate.scale == reference.scale
        assert candidate.score == pytest.approx(reference.score, rel=0, abs=1e-6)
        assert frame_geometry.to_render_point(candidate.center) is not None
        if pc_capture:
            assert candidate.scale == 1.01
    else:
        assert candidate is reference is None


def test_expedition_home_only_reconstructs_bounded_search_window(navigator, monkeypatch):
    n, _ = navigator
    legacy = read_rgb_fixture(FIXTURES / CASES[0][0], crop_to_reference=False)
    render = _render(legacy)
    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", _forbidden)
    expected = n._REGIONS["expedition_home"]
    read = frame_geometry.render_roi_for_legacy_region

    def bounded(frame, region, **kwargs):
        assert frame is render and region == expected
        return read(frame, region, **kwargs)

    monkeypatch.setattr(frame_geometry, "render_roi_for_legacy_region", bounded)
    assert n._locate(legacy * 0, "expedition_home", content_render=render) is not None
    render[828:1080, 1400:1920] = 0
    assert n._locate(legacy, "expedition_home", content_render=render) is None
