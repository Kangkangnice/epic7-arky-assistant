"""Real archives for the lobby anchor reader, without a full legacy canvas."""
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.modes import MODE_SPECS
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


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("name", "evidence"), [
    ("lobby_bright_illustration_live_20261215", "aligned_text"),
    ("lobby_dark_portrait_live_20261121", "ordinary_template"),
    ("lobby_battle_event_badge_pc_live_20261203", "event_badge"),
])
def test_raw_battle_first_hop_runs_on_archived_lobby(backend, name, evidence, monkeypatch):
    lobby = frame_geometry.render_view(_archive(name)).copy()
    # Different scenes are archived independently; the mock dispatch moves
    # from the real lobby image to a real accepted Battle menu image.
    menu = frame_geometry.render_view(read_rgb_fixture(
        ROOT / "tests/fixtures/epic7_navigation/battle_menu_season_tab_glow_live_20261210.png",
    )).copy()
    points = []
    runtime = Runtime(
        lambda: menu.copy() if points else lobby.copy(), points.append,
        raw_landscape_capture=True, landscape_input_is_content=True,
    )
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    declared = MODE_SPECS["labyrinth_stone"].navigation_plan
    assert declared is not None and declared.steps[0].anchor == "lobby_battle"
    plan = replace(declared, steps=declared.steps[:1], resume_entries=frozenset())

    def no_legacy_rebuild(*_args, **_kwargs):
        pytest.fail("native Battle entry must not rebuild the full compatibility canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", no_legacy_rebuild)
    from auto_game_unified.games.epic7 import navigation
    trace = navigation.trace_reference_window

    def require_unpadded_battle(source, render, region):
        if region == (1650, 430, 332, 220):
            pytest.fail("native Battle entry requested the padded local search window")
        return trace(source, render, region)

    monkeypatch.setattr(navigation, "trace_reference_window", require_unpadded_battle)
    with matching_backend(backend):
        nav = Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)
        assert nav.observe(lobby).name == "lobby"
        event_reads = []
        fallback_reads = []
        event_reader = navigation.find_exact_text
        fallback_reader = navigation.locate_battle_in_unpadded_render

        def read_event(screen, region, expected, reference_size, **kwargs):
            match = event_reader(screen, region, expected, reference_size, **kwargs)
            if expected == "EVENT":
                event_reads.append(match)
            return match

        def read_fallback(screen, template):
            match = fallback_reader(screen, template)
            fallback_reads.append(match)
            return match

        monkeypatch.setattr(navigation, "find_exact_text", read_event)
        monkeypatch.setattr(navigation, "locate_battle_in_unpadded_render", read_fallback)
        nav.navigate(declared.mode, plan=plan)
    assert points == [(1818, 486)]
    if evidence == "ordinary_template":
        assert event_reads == fallback_reads == []
    elif evidence == "event_badge":
        # The EVENT ROI begins at x=1750; check the actual badge alignment.
        assert any(match is not None and abs(1750 + match.center[0] - 1818) <= 20
                   for match in event_reads)
        assert fallback_reads == []
    else:
        assert any(match is not None and match.center == (1818, 486)
                   for match in fallback_reads)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_raw_battle_foreground_menu_is_not_a_lobby_source(backend):
    original = frame_geometry.render_view(_archive("quick_menu_over_lobby")).copy()
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    runtime = Runtime(
        lambda: original, lambda _point: pytest.fail("read-only probe attempted input"),
        raw_landscape_capture=True, landscape_input_is_content=True,
    )
    with matching_backend(backend):
        nav = Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)
        assert nav.observe(original).name != "lobby"
        assert nav._locate(original, "lobby_battle", lobby_text_fallback=True) is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_unpadded_battle_rejects_ocr_center_from_different_control(backend, monkeypatch):
    from auto_game_unified.core.matcher import Match
    from auto_game_unified.games.epic7 import shared_text
    from auto_game_unified.games.epic7.lobby_text_evidence import locate_battle_in_unpadded_render

    original = frame_geometry.render_view(_archive("lobby_bright_illustration_live_20261215"))
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    template = build_navigation_templates(root).lobby_battle
    seen = []

    def misleading_text(_screen, _region, expected, _size, **_kwargs):
        seen.append(expected)
        return Match((1782, 393), 0.95)  # OCR's center is the unrelated upper label.

    monkeypatch.setattr(shared_text, "find_exact_text", misleading_text)
    with matching_backend(backend):
        assert locate_battle_in_unpadded_render(original, template) is None
    assert seen and set(seen) == {"战斗"}
