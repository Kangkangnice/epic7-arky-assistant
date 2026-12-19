"""Offline exact-region evidence for the real arena-list arrival."""
from pathlib import Path

import pytest

from auto_game_unified.tools import legacy_frame_archive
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
    ("epic7_arena/list.png", "arena_ready"),
    ("epic7_navigation/arena_list.png", "arena_ready"),
    ("epic7_arena/npc_list.png", "arena_ready"),
    ("epic7_arena/npc_ranked_list_pc_live_20261203.png", "arena_ready"),
    ("epic7_navigation/arena_mode_regular_20261005.png", "arena_mode"),
    ("epic7_navigation/arena_mode_regular_rank_20261005.png", "arena_mode"),
    ("epic7_navigation/battle_menu_third_tab_20261012.png", "battle_other_menu"),
    ("epic7_arena/battle.png", "unknown"),
)


def _forbidden(*_args, **_kwargs):
    pytest.fail("read-only arena landing must not capture, click or pad the frame")


@pytest.fixture(params=["pc", "emulator"])
def navigator(request):
    profile = request.param
    root = resolve_template_dir(TEMPLATES, profile)
    runtime = Runtime(_forbidden, _forbidden, swipe=_forbidden, wake=_forbidden, back=_forbidden)
    with matching_backend(profile):
        yield Epic7Navigator(build_navigation_templates(root), runtime, template_root=root), profile


@pytest.mark.parametrize(("name", "label"), CASES)
def test_arena_arrival_from_archived_frame(navigator, name, label, monkeypatch):
    n, profile = navigator
    legacy = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    raw = frame_geometry.render_view(legacy).copy()
    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", _forbidden)
    before = n.observe(legacy)
    after = n._observe_page(legacy, content_render=raw)
    assert after == before
    if profile == "emulator" and name.endswith("npc_ranked_list_pc_live_20261203.png"):
        label = "unknown"  # Existing emulator profile does not confirm this PC list.
    assert after.name == label

    threshold = n._arena_thresholds["list_ready"]
    reference = n._locate(legacy, "arena_ready", threshold)
    candidate = n._locate(raw, "arena_ready", threshold, content_render=raw)
    assert candidate == reference
    if label == "arena_ready":
        assert candidate is not None and frame_geometry.to_render_point(candidate.center) is not None
    else:
        assert candidate is None


def test_arena_arrival_does_not_read_padded_pixels_even_at_bottom_edge(navigator, monkeypatch):
    n, _ = navigator
    legacy = read_rgb_fixture(FIXTURES / CASES[0][0], crop_to_reference=False)
    render = frame_geometry.render_view(legacy).copy()
    monkeypatch.setattr(frame_geometry, "render_roi_for_legacy_region", _forbidden)
    threshold = n._arena_thresholds["list_ready"]
    assert n._locate(legacy * 0, "arena_ready", threshold, content_render=render) is not None
    region = frame_geometry.ContentSearchRegion.from_legacy(n._REGIONS["arena_ready"])
    x, y, w, h = region.rect
    assert (x, y, w, h) == (700, 848, 520, 232)
    render[y:y + h, x:x + w] = 0
    assert n._locate(legacy, "arena_ready", threshold, content_render=render) is None
