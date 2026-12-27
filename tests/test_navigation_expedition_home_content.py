"""Archived strict original-pixel evidence of the expedition home arrival."""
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
    pytest.fail("read-only expedition landing must not capture, click or issue input")


@pytest.fixture(params=["pc", "emulator"])
def navigator(request):
    profile = request.param
    root = resolve_template_dir(TEMPLATES, profile)
    runtime = Runtime(_forbidden, _forbidden, swipe=_forbidden, wake=_forbidden, back=_forbidden)
    with matching_backend(profile):
        yield Epic7Navigator(build_navigation_templates(root), runtime, template_root=root), profile


@pytest.mark.parametrize(("name", "label"), CASES)
def test_expedition_home_strict_original_archive(navigator, name, label):
    n, profile = navigator
    raw = read_rgb_fixture(FIXTURES / name)
    frame_geometry.require_render_frame(raw)
    actual = n.observe(raw)
    pc_capture = name.endswith("home_pc_live_20261204.png")
    if profile == "emulator" and pc_capture:
        label = "unknown"
    assert actual.name == label
    candidate = n._locate(raw, "expedition_home")
    if label == "expedition_home":
        assert candidate is not None
        assert frame_geometry.is_content_point(candidate.center)
        assert actual.confidence == pytest.approx(candidate.score, abs=1e-6)
        if pc_capture:
            assert candidate.scale == 1.01
        else:
            assert candidate.scale == 1.0
    else:
        assert candidate is None


def test_expedition_home_reads_bounded_original_search_window(navigator, monkeypatch):
    from contextlib import contextmanager
    import numpy as np
    from auto_game_unified.games.epic7 import navigation

    n, _ = navigator
    raw = read_rgb_fixture(FIXTURES / CASES[0][0])
    frame_geometry.require_render_frame(raw)
    region = (1400, 828, 520, 252)
    assert n._REGIONS["expedition_home"] == region
    read = navigation.trace_content_search
    observed = []

    @contextmanager
    def bounded(frame, box):
        with read(frame, box) as pixels:
            assert frame is raw and box.rect == region
            assert np.shares_memory(pixels, raw)
            np.testing.assert_array_equal(pixels, raw[828:1080, 1400:1920])
            observed.append(pixels.shape)
            yield pixels

    monkeypatch.setattr(navigation, "trace_content_search", bounded)
    assert n._locate(raw, "expedition_home") is not None
    assert observed and set(observed) == {(252, 520, 3)}
    raw[828:1080, 1400:1920] = 0
    assert n._locate(raw, "expedition_home") is None
