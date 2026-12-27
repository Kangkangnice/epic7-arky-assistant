"""Real archives for the lobby anchor reader, without a full legacy canvas."""
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from auto_game_unified.tests import legacy_frame_archive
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
@pytest.mark.parametrize("fault", ["miss", "different_center", "low_score", "different_scale", "nonfinite"])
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
        if fault == "low_score":
            return replace(candidate, score=0.8199999)
        if fault == "different_scale":
            return replace(candidate, scale=1.01)
        if fault == "nonfinite":
            return replace(candidate, score=float("nan"))
        return replace(candidate, center=(x, y - 52))

    monkeypatch.setattr(lobby_text_evidence, "locate_battle_in_render", divergent_trial)
    report = inspect_native_lobby_battle(original, backend=backend)
    assert report["mode"] == "read_only"
    assert report["reference_page"] == report["shadow_page"] == "lobby"
    assert report["reference_candidate"] == baseline["reference_candidate"]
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
        return Match((1782 - 1650, 393 - 378), 0.95)  # unrelated label in the local ROI

    monkeypatch.setattr(shared_text, "find_exact_text", misleading_text)
    with matching_backend(backend):
        assert locate_battle_in_unpadded_render(original, template) is None
    assert seen and set(seen) == {"战斗"}


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("fault", ["miss", "shift"])
def test_lobby_comparison_rejects_default_raw_reader_regression(backend, fault, monkeypatch):
    original = frame_geometry.render_view(_archive("lobby_bright_illustration_live_20261215"))
    baseline = inspect_native_lobby_battle(original, backend=backend)
    assert baseline["status"] == "same_fallback_and_point"
    assert baseline["default_raw_point_in_content"] == baseline["verified_point_in_content"]
    locate = Epic7Navigator._locate

    def default_raw_fault(self, screen, name, *args, **kwargs):
        candidate = locate(self, screen, name, *args, **kwargs)
        if self.runtime.raw_landscape_capture and name == "lobby_battle":
            if fault == "miss":
                return None
            if candidate is not None:
                x, y = candidate.center
                return replace(candidate, center=(x, y-52))
        return candidate

    monkeypatch.setattr(Epic7Navigator, "_locate", default_raw_fault)
    result = inspect_native_lobby_battle(original, backend=backend)
    assert result["status"] == "default_raw_disagrees"
    assert result["reference_candidate"] == baseline["reference_candidate"]
    assert result["verified_point_in_content"] is None
    assert result["standard_comparison_point"] is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_raw_home_return_reaches_bright_lobby_without_extra_input(backend):
    from auto_game_unified.games.epic7 import home_return

    archived_menu = _archive("quick_menu_over_arena_live_20261030")
    menu = frame_geometry.render_view(archived_menu).copy()
    lobby = frame_geometry.render_view(_archive("lobby_bright_illustration_live_20261215")).copy()
    clicks, backs = [], []
    clock = [0.]

    def advance(seconds):
        clock[0] += seconds

    runtime = Runtime(
        lambda: (lobby if clicks else menu).copy(), clicks.append,
        back=lambda: backs.append(1), monotonic=lambda: clock[0],
        raw_landscape_capture=True, landscape_input_is_content=True,
    )
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    with matching_backend(backend):
        templates = build_navigation_templates(root)
        navigator = Epic7Navigator(templates, runtime, sleep=advance, template_root=root)
        assert navigator.observe(menu).name == "quick_menu"
        assert navigator.observe(lobby).name == "lobby"
        declared = home_return.build_home_return_templates(root, templates)
        legacy_match = home_return._locate(archived_menu, declared.quick_menu_tavern,
                                           "quick_menu_tavern")
        assert legacy_match is not None
        expected = frame_geometry.to_render_point(legacy_match.center)
        assert expected is not None
        assert np.array_equal(navigator.return_home(), lobby)
    assert clicks == [expected]
    assert not backs


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_raw_home_relay_uses_current_stable_shop_frame_not_old_lobby(backend):
    # Independent actual archives; simulated read order only. No shop operation.
    lobby = frame_geometry.render_view(_archive("lobby_bright_illustration_live_20261215")).copy()
    shop = frame_geometry.render_view(read_rgb_fixture(
        ROOT / "tests/fixtures/epic7_shop_refresh/shop_top_live.png",
        crop_to_reference=False,
    )).copy()
    frames = iter((lobby, shop, shop))
    reads, probes, clicks, backs = [], [], [], []
    clock = [0.]

    def capture():
        captured = next(frames, shop).copy()
        reads.append(captured)
        return captured

    def advance(seconds):
        clock[0] += seconds

    runtime = Runtime(
        capture, clicks.append, back=lambda: backs.append(1),
        monotonic=lambda: clock[0], raw_landscape_capture=True,
        landscape_input_is_content=True,
    )
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    with matching_backend(backend):
        navigator = Epic7Navigator(
            build_navigation_templates(root), runtime, template_root=root, sleep=advance,
        )
        assert navigator.observe(lobby).name == "lobby"
        assert navigator.observe(shop).name == "shop_refresh"

        def probe(frame):
            probes.append(frame)
            return navigator.observe(frame).name == "shop_refresh"

        result = navigator.return_home(stop_probe=probe)
    assert len(reads) == 3 and len(probes) == 1
    assert result is probes[0] and result is reads[-1]
    assert np.array_equal(result, shop)
    assert not clicks and not backs


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_lobby_comparison_rejects_default_raw_false_positive_page(backend, monkeypatch):
    menu = frame_geometry.render_view(_archive("quick_menu_over_arena_live_20261030"))
    baseline = inspect_native_lobby_battle(menu, backend=backend)
    assert baseline["status"] == "not_on_lobby"
    observe = Epic7Navigator.observe

    def default_raw_false_positive(self, screen):
        page = observe(self, screen)
        if self.runtime.raw_landscape_capture:
            return replace(page, name="lobby")
        return page

    monkeypatch.setattr(Epic7Navigator, "observe", default_raw_false_positive)
    result = inspect_native_lobby_battle(menu, backend=backend)
    assert result["status"] == "default_raw_disagrees"
    assert result["verified_point_in_content"] is None
    assert result["standard_comparison_point"] is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(
    ("mode", "source_name", "target_folder", "target_name", "expected_legacy"),
    [
        ("arena", "lobby_bright_illustration_live_20261215", "epic7_navigation", "arena_mode", (1793, 636)),
        ("side_story", "lobby_bright_illustration_live_20261215", "epic7_navigation",
         "side_story_hub_current_pc_live_20261203", (1805, 441)),
        ("sanctuary", "lobby_bright_20261212", "epic7_sanctuary", "home", (84, 340)),
        ("shop_refresh", "lobby_bright_20261212", "epic7_shop_refresh", "shop_top_live", (82, 521)),
        ("community", "lobby_bright_20261212", "epic7_navigation", "activity_menu_live_20261006", (85, 796)),
        ("story", "lobby_dark_portrait_live_20261121", "epic7_navigation", "story_stage", None),
        ("hero_synthesis", "lobby_bright_20261212", "epic7_navigation", "quick_menu_over_lobby", None),
    ],
)
def test_first_hop_raw_and_legacy_agree_across_lobby_entries(
    backend, mode, source_name, target_folder, target_name, expected_legacy,
):
    """Use actual declared first hops, real archived scenes, fake dispatch only."""
    lobby = _archive(source_name)
    destination = read_rgb_fixture(
        ROOT / "tests/fixtures" / target_folder / (target_name + ".png"),
        crop_to_reference=False,
    )
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    declared = MODE_SPECS[mode].navigation_plan
    assert declared is not None
    plan = replace(declared, steps=declared.steps[:1], resume_entries=frozenset())
    step = plan.steps[0]

    def run(raw):
        clicks = []
        a, b = (
            frame.copy() if frame.shape[:2] == (1080, 1920) else frame_geometry.render_view(frame).copy()
            for frame in (lobby, destination)
        ) if raw else (lobby, destination)
        runtime = Runtime(lambda: (b if clicks else a).copy(), clicks.append,
                          raw_landscape_capture=raw, landscape_input_is_content=raw)
        with matching_backend(backend):
            nav = Epic7Navigator(build_navigation_templates(root), runtime, template_root=root,
                                 sleep=lambda _seconds: None, transition_frames=6)
            assert nav.observe(a).name == step.source
            assert nav.observe(b).name in step.targets
            nav.navigate(mode, plan=plan)
        assert len(clicks) == 1
        return clicks[0]

    legacy_point = run(False)
    if expected_legacy is not None:
        assert legacy_point == expected_legacy
    raw_point = run(True)
    assert raw_point == frame_geometry.to_render_point(legacy_point)

@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_unpadded_battle_trace_is_tagged_with_actual_content_coordinates(backend):
    from auto_game_unified.core.recognition_trace import recognition_scope, recognition_snapshot
    from auto_game_unified.games.epic7.lobby_text_evidence import (
        BATTLE_CONTENT_REGION, locate_battle_in_unpadded_render,
    )
    frame = frame_geometry.render_view(_archive("lobby_bright_illustration_live_20261215")).copy()
    rt = Runtime(lambda: frame, lambda _: pytest.fail("review must not click"),
                 raw_landscape_capture=True, landscape_input_is_content=True)
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    with matching_backend(backend):
        template = build_navigation_templates(root).lobby_battle
        with recognition_scope():
            actual = rt.capture()
            match = locate_battle_in_unpadded_render(actual, template)
            observations = recognition_snapshot()
    assert match is not None and match.center == (1818, 486)
    assert observations and all(e["frame"] == 1 for e in observations)
    assert all(e["coordinate_space"] == "game_content_px" for e in observations)
    assert all(e["frame_size"] == frame_geometry.RENDER_SIZE for e in observations)
    assert all(e["region"] == BATTLE_CONTENT_REGION.rect for e in observations)
    accepted = [e for e in observations if e["name"] == "literal_text" and e["result"] == "unique"]
    assert accepted and all(abs(e["center"][1] - 486) <= 8 for e in accepted)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(
    ("name", "ordinary"),
    [
        ("lobby_dark_portrait_live_20261121", True),
        ("lobby_bright_illustration_live_20261215", False),
        ("lobby_battle_event_badge_pc_live_20261203", False),
    ],
)
def test_raw_first_hop_refuses_only_missing_required_battle_text(backend, name, ordinary, monkeypatch):
    from auto_game_unified.games.epic7 import navigation, shared_text

    # Retain all other reading, including proof of lobby; suppress only the
    # two explicitly required literals for the respective fallback paths.
    def without_battle_literal(reader):
        def checked(screen, region, expected, reference_size, **kwargs):
            if expected in {"战斗", "EVENT"}:
                return None
            return reader(screen, region, expected, reference_size, **kwargs)
        return checked

    monkeypatch.setattr(navigation, "find_exact_text", without_battle_literal(navigation.find_exact_text))
    monkeypatch.setattr(shared_text, "find_exact_text", without_battle_literal(shared_text.find_exact_text))
    lobby = frame_geometry.render_view(_archive(name)).copy()
    menu = frame_geometry.render_view(_archive("battle_menu_season_tab_glow_live_20261210")).copy()
    points = []
    runtime = Runtime(lambda: (menu if points else lobby).copy(), points.append,
                      raw_landscape_capture=True, landscape_input_is_content=True)
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    declared = MODE_SPECS["labyrinth_stone"].navigation_plan
    assert declared is not None
    plan = replace(declared, steps=declared.steps[:1], resume_entries=frozenset())
    with matching_backend(backend):
        nav = Epic7Navigator(build_navigation_templates(root), runtime, template_root=root,
                             sleep=lambda _seconds: None, transition_frames=3)
        assert nav.observe(lobby).name == "lobby"
        if ordinary:
            nav.navigate(declared.mode, plan=plan)
            assert points == [(1818, 486)]
        else:
            with pytest.raises(RuntimeError, match="缺少导航锚点"):
                nav.navigate(declared.mode, plan=plan)
            assert not points
