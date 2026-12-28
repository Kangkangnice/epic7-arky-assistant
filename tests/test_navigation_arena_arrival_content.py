"""Offline exact-region evidence for the real arena-list arrival."""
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
    ("epic7_arena/weekly_reward_claimed_live_20261117.png", "arena_ready"),
    ("epic7_navigation/arena_list.png", "arena_ready"),
    ("epic7_arena/npc_list.png", "arena_ready"),
    ("epic7_arena/npc_ranked_list_pc_live_20261203.png", "arena_ready"),
    ("epic7_navigation/arena_mode_regular_20261005.png", "arena_mode"),
    ("epic7_navigation/arena_mode_regular_rank_20261005.png", "arena_mode"),
    ("epic7_navigation/battle_menu_third_tab_20261012.png", "battle_other_menu"),
    ("epic7_arena/battle_manual_stuck_live_20260814.png", "unknown"),
)


def _forbidden(*_args, **_kwargs):
    pytest.fail("read-only arena landing must not capture, click or issue other input")


@pytest.fixture(params=["pc", "emulator"])
def navigator(request):
    profile = request.param
    root = resolve_template_dir(TEMPLATES, profile)
    runtime = Runtime(_forbidden, _forbidden, swipe=_forbidden, wake=_forbidden, back=_forbidden)
    with matching_backend(profile):
        yield Epic7Navigator(build_navigation_templates(root), runtime, template_root=root), profile


@pytest.mark.parametrize(("name", "label"), CASES)
def test_arena_arrival_from_original_frame(navigator, name, label):
    n, profile = navigator
    raw = read_rgb_fixture(FIXTURES / name)
    frame_geometry.require_render_frame(raw)
    actual = n.observe(raw)
    if profile == "emulator" and name.endswith("npc_ranked_list_pc_live_20261203.png"):
        label = "unknown"
    assert actual.name == label
    threshold = n._arena_thresholds["list_ready"]
    candidate = n._locate(raw, "arena_ready", threshold)
    if label == "arena_ready":
        assert candidate is not None and frame_geometry.is_content_point(candidate.center)
    else:
        assert candidate is None


def test_arena_arrival_reads_only_original_bottom_edge(navigator):
    n, _ = navigator
    raw = read_rgb_fixture(FIXTURES / "epic7_arena/npc_list.png")
    frame_geometry.require_render_frame(raw)
    threshold = n._arena_thresholds["list_ready"]
    assert n._locate(raw, "arena_ready", threshold) is not None
    x, y, w, h = n._REGIONS["arena_ready"]
    assert (x, y, w, h) == (700, 848, 520, 232)
    raw[y:y + h, x:x + w] = 0
    assert n._locate(raw, "arena_ready", threshold) is None
