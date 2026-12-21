"""Real archives for the lobby anchor reader, without a full legacy canvas."""
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture
from auto_game_unified.tools.frame_geometry_check import inspect_native_lobby_battle


ROOT = Path(__file__).resolve().parents[1]


def _archive(name):
    return read_rgb_fixture(ROOT / "tests/fixtures/epic7_navigation" / (name + ".png"),
                            crop_to_reference=False)


@pytest.fixture(params=("pc", "emulator"))
def navigator(request):
    templates = resolve_template_dir(ROOT / "games/epic7/templates", request.param)

    def forbidden(*_args):
        pytest.fail("lobby anchor inspection must not touch game input")

    runtime = Runtime(forbidden, forbidden, swipe=forbidden, wake=forbidden, back=forbidden)
    with matching_backend(request.param):
        yield Epic7Navigator(build_navigation_templates(templates), runtime, template_root=templates)


@pytest.mark.parametrize("name", ["lobby", "lobby_bright_illustration_live_20261215"])
def test_original_lobby_anchors_do_not_require_a_full_reference_frame(navigator, name, monkeypatch):
    legacy = _archive(name)
    original = frame_geometry.render_view(legacy).copy()
    legacy_page = navigator.observe(legacy)
    assert legacy_page.name == "lobby"

    def forbidden(*_args, **_kwargs):
        pytest.fail("lobby evidence must not rebuild the full legacy canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbidden)
    assert navigator.observe_lobby_anchors_content(original) == pytest.approx(legacy_page.confidence)


def test_original_lobby_anchors_require_original_pixels_and_both_anchor_groups(navigator):
    legacy = _archive("lobby_bright_illustration_live_20261215")
    original = frame_geometry.render_view(legacy).copy()
    assert navigator.observe_lobby_anchors_content(original) is not None
    regions = ("lobby_story", "lobby_story_tight_white")
    for name in regions:
        x, y, width, height = frame_geometry.clip_legacy_region_to_render(navigator._REGIONS[name])
        original[y:y + height, x:x + width] = 0
    assert navigator.observe_lobby_anchors_content(original) is None
    assert navigator.observe_lobby_anchors_content(np.zeros_like(original)) is None
    with pytest.raises(ValueError):
        navigator.observe_lobby_anchors_content(legacy)


def test_lobby_probe_withholds_the_point_if_independent_anchor_reader_disagrees(monkeypatch):
    original = frame_geometry.render_view(_archive("lobby_bright_illustration_live_20261215"))
    good = inspect_native_lobby_battle(original, backend="pc")
    assert good["status"] == "same_fallback_and_point"
    assert good["raw_lobby_anchor_score"] is not None
    monkeypatch.setattr(Epic7Navigator, "observe_lobby_anchors_content", lambda *_: None)
    blocked = inspect_native_lobby_battle(original, backend="pc")
    assert blocked["status"] == "native_lobby_anchors_disagree"
    assert blocked["verified_point_in_content"] is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("fault", ["miss", "different_center"])
def test_bright_lobby_native_battle_probe_withholds_divergent_candidate(backend, fault, monkeypatch):
    from auto_game_unified.games.epic7 import lobby_text_evidence

    original = frame_geometry.render_view(_archive("lobby_bright_illustration_live_20261215"))
    baseline = inspect_native_lobby_battle(original, backend=backend)
    assert baseline["status"] == "same_fallback_and_point"
    assert baseline["verified_point_in_content"] is not None
    locate = lobby_text_evidence.locate_battle_in_render

    def divergent_trial(render, template):
        if fault == "miss":
            return None
        candidate = locate(render, template)
        assert candidate is not None
        x, y = candidate.center
        return replace(candidate, center=(x, y - 52))

    monkeypatch.setattr(lobby_text_evidence, "locate_battle_in_render", divergent_trial)
    report = inspect_native_lobby_battle(original, backend=backend)
    assert report["mode"] == "read_only"
    assert report["legacy_page"] == report["shadow_page"] == "lobby"
    assert report["legacy_candidate"] == baseline["legacy_candidate"]
    assert report["status"] == "native_disagrees"
    assert report["verified_point_in_content"] is None
    assert report["standard_comparison_point"] is None
