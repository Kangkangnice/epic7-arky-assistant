"""Real original-image archives for the lobby anchor reader."""
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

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
    frame = read_rgb_fixture(ROOT / "tests/fixtures/epic7_navigation" / (name + ".png"))
    frame_geometry.require_render_frame(frame)
    return frame


@pytest.fixture(params=("pc", "emulator"))
def navigator(request):
    templates = resolve_template_dir(ROOT / "games/epic7/templates", request.param)

    def forbidden(*_args):
        pytest.fail("lobby anchor inspection must not touch game input")

    runtime = Runtime(forbidden, forbidden, swipe=forbidden, wake=forbidden, back=forbidden)
    with matching_backend(request.param):
        yield Epic7Navigator(build_navigation_templates(templates), runtime, template_root=templates)


@pytest.mark.parametrize("name", ["lobby", "lobby_bright_illustration_live_20261215", "lobby_activity_updated_live_20261105_1909"])
def test_original_lobby_anchors_agree_with_full_page(navigator, name):
    original = _archive(name)
    page = navigator.observe(original)
    assert page.name == "lobby"
    assert navigator.observe_lobby_anchors_content(original) == pytest.approx(page.confidence)


def test_original_lobby_anchors_require_original_pixels_and_both_anchor_groups(navigator):
    original = _archive("lobby_bright_illustration_live_20261215").copy()
    assert navigator.observe_lobby_anchors_content(original) is not None
    for name in ("lobby_story", "lobby_story_tight_white"):
        x, y, width, height = navigator._REGIONS[name]
        original[y:y + height, x:x + width] = 0
    assert navigator.observe_lobby_anchors_content(original) is None
    assert navigator.observe_lobby_anchors_content(np.zeros_like(original)) is None
    with pytest.raises(ValueError):
        navigator.observe_lobby_anchors_content(np.zeros((1080, 1919, 3), dtype=np.uint8))


def test_lobby_probe_withholds_the_point_if_independent_anchor_reader_disagrees(monkeypatch):
    original = _archive("lobby_bright_illustration_live_20261215")
    good = inspect_native_lobby_battle(original, backend="pc")
    assert good["status"] == "same_fallback_and_point"
    assert good["lobby_anchor_score"] is not None
    monkeypatch.setattr(Epic7Navigator, "observe_lobby_anchors_content", lambda *_: None)
    blocked = inspect_native_lobby_battle(original, backend="pc")
    assert blocked["status"] == "native_lobby_anchors_disagree"
    assert blocked["verified_point_in_content"] is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("fault", ["miss", "different_center", "low_score", "different_scale", "nonfinite"])
def test_bright_lobby_native_battle_probe_withholds_divergent_candidate(backend, fault, monkeypatch):
    from auto_game_unified.games.epic7 import lobby_text_evidence

    original = _archive("lobby_bright_illustration_live_20261215")
    baseline = inspect_native_lobby_battle(original, backend=backend)
    assert baseline["status"] == "same_fallback_and_point"
    assert baseline["verified_point_in_content"] is not None
    locate = lobby_text_evidence.locate_lobby_battle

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
        return replace(candidate, center=(x + 7, y - 9))

    monkeypatch.setattr(lobby_text_evidence, "locate_lobby_battle", divergent_trial)
    report = inspect_native_lobby_battle(original, backend=backend)
    assert report["mode"] == "read_only"
    assert report["observed_page"] == "lobby"
    assert report["production_evidence"] == baseline["production_evidence"]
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
    lobby = _archive(name).copy()
    # Different scenes are archived independently; the mock dispatch moves
    # from the real lobby image to a real accepted Battle menu image.
    menu = _archive("battle_menu_season_tab_glow_live_20261210").copy()
    points = []
    runtime = Runtime(
        lambda: menu.copy() if points else lobby.copy(), points.append,
    )
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    declared = MODE_SPECS["labyrinth_stone"].navigation_plan
    assert declared is not None and declared.steps[0].anchor == "lobby_battle"
    plan = replace(declared, steps=declared.steps[:1], resume_entries=frozenset())

    from contextlib import contextmanager
    from auto_game_unified.games.epic7 import navigation
    trace = navigation.trace_content_search

    @contextmanager
    def original_window(source, region):
        frame_geometry.require_render_frame(source)
        x, y, w, h = region.rect
        assert 0 <= x < x + w <= 1920 and 0 <= y < y + h <= 1080
        with trace(source, region) as pixels:
            assert np.shares_memory(source, pixels)
            yield pixels

    monkeypatch.setattr(navigation, "trace_content_search", original_window)
    with matching_backend(backend):
        nav = Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)
        assert nav.observe(lobby).name == "lobby"
        event_reads = []
        fallback_reads = []
        event_reader = navigation.find_exact_text
        fallback_reader = navigation.locate_lobby_battle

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
        monkeypatch.setattr(navigation, "locate_lobby_battle", read_fallback)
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
    original = _archive("quick_menu_over_lobby").copy()
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    runtime = Runtime(
        lambda: original, lambda _point: pytest.fail("read-only probe attempted input"),
    )
    with matching_backend(backend):
        nav = Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)
        assert nav.observe(original).name != "lobby"
        assert nav._locate(original, "lobby_battle", lobby_text_fallback=True) is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_original_battle_rejects_ocr_center_from_different_control(backend, monkeypatch):
    from auto_game_unified.core.matcher import Match
    from auto_game_unified.games.epic7 import shared_text
    from auto_game_unified.games.epic7.lobby_text_evidence import locate_lobby_battle

    original = _archive("lobby_bright_illustration_live_20261215")
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    template = build_navigation_templates(root).lobby_battle
    seen = []

    def misleading_text(_screen, _region, expected, _size, **_kwargs):
        seen.append(expected)
        return Match((1782 - 1650, 393 - 378), 0.95)  # unrelated label in the local ROI

    monkeypatch.setattr(shared_text, "find_exact_text", misleading_text)
    with matching_backend(backend):
        assert locate_lobby_battle(original, template) is None
    assert seen and set(seen) == {"战斗"}


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("fault", ["miss", "shift"])
def test_lobby_comparison_rejects_default_raw_reader_regression(backend, fault, monkeypatch):
    original = _archive("lobby_bright_illustration_live_20261215")
    baseline = inspect_native_lobby_battle(original, backend=backend)
    assert baseline["status"] == "same_fallback_and_point"
    assert baseline["production_point_in_content"] == baseline["verified_point_in_content"]
    locate = Epic7Navigator._locate
    observe = Epic7Navigator.observe
    anchor_reader = Epic7Navigator.observe_lobby_anchors_content

    with matching_backend(backend):
        from auto_game_unified.tools.frame_geometry_check import _read_only_navigator
        navigator = _read_only_navigator(backend)
        page = observe(navigator, original)
        score = anchor_reader(navigator, original)

    def default_reader_fault(self, screen, name, *args, **kwargs):
        candidate = locate(self, screen, name, *args, **kwargs)
        if name == "lobby_battle" and kwargs.get("lobby_text_fallback"):
            if fault == "miss":
                return None
            if candidate is not None:
                x, y = candidate.center
                return replace(candidate, center=(x + 7, y - 9))
        return candidate

    monkeypatch.setattr(Epic7Navigator, "observe", lambda *_: page)
    monkeypatch.setattr(Epic7Navigator, "observe_lobby_anchors_content", lambda *_: score)
    monkeypatch.setattr(Epic7Navigator, "_locate", default_reader_fault)
    result = inspect_native_lobby_battle(original, backend=backend)
    assert result["status"] == "native_disagrees"
    assert result["native_evidence"] == baseline["native_evidence"]
    assert result["verified_point_in_content"] is None
    assert result["standard_comparison_point"] is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_raw_home_return_reaches_bright_lobby_without_extra_input(backend):
    from auto_game_unified.games.epic7 import home_return

    archived_menu = _archive("quick_menu_over_arena_live_20261030")
    menu = archived_menu.copy()
    lobby = _archive("lobby_bright_illustration_live_20261215").copy()
    clicks, backs = [], []
    clock = [0.]

    def advance(seconds):
        clock[0] += seconds

    runtime = Runtime(
        lambda: (lobby if clicks else menu).copy(), clicks.append,
        back=lambda: backs.append(1), monotonic=lambda: clock[0],
    )
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    with matching_backend(backend):
        templates = build_navigation_templates(root)
        navigator = Epic7Navigator(templates, runtime, sleep=advance, template_root=root)
        assert navigator.observe(menu).name == "quick_menu"
        assert navigator.observe(lobby).name == "lobby"
        declared = home_return.build_home_return_templates(root, templates)
        actual_match = home_return._locate(menu, declared.quick_menu_tavern, "quick_menu_tavern")
        assert actual_match is not None
        expected = actual_match.center
        assert expected == (1689, 893)
        assert frame_geometry.is_content_point(expected)
        assert np.array_equal(navigator.return_home(), lobby)
    assert clicks == [expected]
    assert not backs


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_raw_home_relay_uses_current_stable_shop_frame_not_old_lobby(backend):
    # Independent actual archives; simulated read order only. No shop operation.
    lobby = _archive("lobby_bright_illustration_live_20261215").copy()
    shop = read_rgb_fixture(ROOT / "tests/fixtures/epic7_shop_refresh/shop_top_live.png").copy()
    frame_geometry.require_render_frame(shop)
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
        monotonic=lambda: clock[0],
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
    menu = _archive("quick_menu_over_arena_live_20261030")
    baseline = inspect_native_lobby_battle(menu, backend=backend)
    assert baseline["status"] == "not_on_lobby"
    observe = Epic7Navigator.observe

    def default_raw_false_positive(self, screen):
        page = observe(self, screen)
        return replace(page, name="lobby")

    monkeypatch.setattr(Epic7Navigator, "observe", default_raw_false_positive)
    result = inspect_native_lobby_battle(menu, backend=backend)
    assert result["status"] == "native_lobby_anchors_disagree"
    assert result["verified_point_in_content"] is None
    assert result["standard_comparison_point"] is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(
    ("mode", "source_name", "target_folder", "target_name", "expected_point"),
    [
        ("arena", "lobby_bright_illustration_live_20261215", "epic7_navigation", "arena_mode", (1793, 584)),
        ("arena", "lobby_bright_illustration_live_20261215", "epic7_navigation", "arena_mode_regular_rank_20261005", (1793, 584)),
        ("side_story", "lobby_bright_illustration_live_20261215", "epic7_navigation",
         "side_story_hub_current_pc_live_20261203", (1805, 389)),
        ("sanctuary", "lobby_bright_20261212", "epic7_sanctuary", "home", (84, 288)),
        ("shop_refresh", "lobby_bright_20261212", "epic7_shop_refresh", "shop_top_live", (82, 469)),
        ("community", "lobby_bright_20261212", "epic7_navigation", "activity_menu_live_20261006", (85, 744)),
        # The dark-lobby incident is about the source anchor and first click.
        # Use the independently recorded current battle-ready destination; the
        # older stage identity witness remains separately required by navigation.
        ("story", "lobby_dark_portrait_live_20261121", "epic7_story", "stage_battle_ready_updated", (1789, 275)),
        ("hero_synthesis", "lobby_bright_20261212", "epic7_navigation", "quick_menu_over_lobby", (1862, 54)),
    ],
)
def test_original_first_hop_matches_independent_expected_points(
    backend, mode, source_name, target_folder, target_name, expected_point,
):
    """Use declared first hops with actual original scenes and fake dispatch only."""
    lobby = _archive(source_name)
    destination = read_rgb_fixture(ROOT / "tests/fixtures" / target_folder / (target_name + ".png"))
    frame_geometry.require_render_frame(destination)
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    declared = MODE_SPECS[mode].navigation_plan
    assert declared is not None
    plan = replace(declared, steps=declared.steps[:1], resume_entries=frozenset())
    step = plan.steps[0]
    clicks = []
    runtime = Runtime(lambda: (destination if clicks else lobby).copy(), clicks.append)
    with matching_backend(backend):
        nav = Epic7Navigator(build_navigation_templates(root), runtime, template_root=root,
                             sleep=lambda _: None, transition_frames=6)
        assert nav.observe(lobby).name == step.source
        assert nav.observe(destination).name in step.targets
        nav.navigate(mode, plan=plan)
    assert clicks == [expected_point]


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_original_battle_trace_is_tagged_with_actual_content_coordinates(backend):
    from auto_game_unified.core.recognition_trace import recognition_scope, recognition_snapshot
    from auto_game_unified.games.epic7.lobby_text_evidence import (
        BATTLE_CONTENT_REGION, locate_lobby_battle,
    )
    frame = _archive("lobby_bright_illustration_live_20261215").copy()
    rt = Runtime(lambda: frame, lambda _: pytest.fail("review must not click"))
    root = resolve_template_dir(ROOT / "games/epic7/templates", backend)
    with matching_backend(backend):
        template = build_navigation_templates(root).lobby_battle
        with recognition_scope():
            actual = rt.capture()
            match = locate_lobby_battle(actual, template)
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
    lobby = _archive(name).copy()
    menu = _archive("battle_menu_season_tab_glow_live_20261210").copy()
    points = []
    runtime = Runtime(lambda: (menu if points else lobby).copy(), points.append)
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
