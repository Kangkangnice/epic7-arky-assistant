"""Independent native navigation coordinate and recovery evidence."""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.navigation import (
    Epic7Navigator, _ArenaTabRecoveryAttempts, build_navigation_templates,
)
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def frame(group, name):
    image = np.asarray(Image.open(FIXTURES / group / f"{name}.png").convert("RGB"))
    frame_geometry.require_render_frame(image)
    return image


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("opponent", "expected"), [("player", (1661, 176)), ("npc", (1661, 326))])
def test_native_arena_tab_recovery_uses_confirmed_foreground_title(backend, opponent, expected):
    with matching_backend(backend):
        pixels = frame("epic7_arena", "arena_other_tab_live_20261124")
        inputs = []
        runtime = Runtime(lambda: pixels, inputs.append, emit=lambda _: None)
        navigator = Epic7Navigator(build_navigation_templates(resolve_template_dir(TEMPLATES, backend)), runtime)
        navigator.arena_opponent_source = opponent
        runtime.capture()
        observation = navigator.observe(pixels)
        assert observation.name == "unknown"
        title = navigator._locate(pixels, "arena_hub_title", .90)
        assert title is not None and title.center == (68, 649)
        assert title.score == pytest.approx(1.0, abs=1e-6)
        assert navigator._recover_arena_wrong_tab(pixels, observation, ("arena_ready",), _ArenaTabRecoveryAttempts())
        assert inputs == [expected]


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_native_arena_tab_recovery_rejects_already_arrived_and_foreground_modal(backend):
    with matching_backend(backend):
        inputs = []
        for name in ("weekly_reward_claimed_live_20261117", "npc_list", "free_refresh_confirm_pc_live_20261107",
                     "rank_promotion_master", "normal_battle_ready_live_20260826"):
            pixels = frame("epic7_arena", name)
            runtime = Runtime(lambda pixels=pixels: pixels, inputs.append, emit=lambda _: None)
            navigator = Epic7Navigator(build_navigation_templates(resolve_template_dir(TEMPLATES, backend)), runtime)
            runtime.capture()
            assert not navigator._recover_arena_wrong_tab(
                pixels, navigator.observe(pixels), ("arena_ready",), _ArenaTabRecoveryAttempts(),
            ), name
        assert inputs == []


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_native_pet_house_arrival_remains_two_foreground_anchors(backend):
    with matching_backend(backend):
        for name, expected in (
            ("house", "pet_house"), ("house_pc_live_20261203", "pet_house"),
            ("house_loading_pc_live_20261203", "unknown"), ("adopt_popup_free", "unknown"),
        ):
            pixels = frame("epic7_pet_adoption", name)
            runtime = Runtime(lambda pixels=pixels: pixels, lambda _: pytest.fail("observation cannot click"))
            navigator = Epic7Navigator(build_navigation_templates(resolve_template_dir(TEMPLATES, backend)), runtime)
            assert navigator.observe(pixels).name == expected
            if name == "house":
                assert navigator._locate(pixels, "pet_house_page_title").center == (175, 45)
                assert navigator._locate(pixels, "pet_house_adopt_button").center == (1341, 1004)


def test_original_navigation_region_table_covers_all_anchors_and_is_inside_game():
    assert len(Epic7Navigator._REGIONS) == 57
    for rect in Epic7Navigator._REGIONS.values():
        assert frame_geometry.ContentSearchRegion(rect).rect == rect
    # Preserve the real full left-menu scan rather than a single fixed icon slot.
    assert all(Epic7Navigator._REGIONS[key] == (0, 198, 240, 700)
               for key in ("lobby_sanctuary", "lobby_activity", "lobby_shop_entry"))


def test_navigation_anchor_input_requires_original_pixels():
    pixels = frame("epic7_arena", "weekly_reward_claimed_live_20261117")
    # Observation tools can be independent of an input transport; the image
    # domain itself must still be exact and cannot be reconstructed or resized.
    runtime = Runtime(lambda: pixels, lambda _: pytest.fail("observation cannot click"))
    navigator = Epic7Navigator(build_navigation_templates(TEMPLATES), runtime)
    title = navigator._locate(pixels, "arena_hub_title", .90)
    assert title is not None and title.center == (68, 649)
    with pytest.raises(ValueError):
        navigator._locate(pixels[:-1], "arena_hub_title")


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_navigation_original_real_anchor_and_page_contract(backend):
    """One traversal covers the actual 52 original frames and 57 anchors per side."""
    import json

    manifest = json.loads((FIXTURES / "epic7_navigation" / "original_expectations.json").read_text(encoding="utf-8"))
    cases = {key.split("/", 1)[1]: value for key, value in manifest.items() if key.startswith(backend+"/")}
    assert len(cases) == 52
    with matching_backend(backend):
        templates = build_navigation_templates(resolve_template_dir(TEMPLATES, backend))
        for relative, expected in cases.items():
            path = Path(relative)
            pixels = frame(path.parent.as_posix(), path.stem)
            runtime = Runtime(lambda pixels=pixels: pixels, lambda _: pytest.fail("observation cannot click"))
            navigator = Epic7Navigator(templates, runtime)
            assert navigator.observe(pixels).name == expected["page"]["name"], relative
            assert set(navigator._REGIONS) == set(expected["anchors"])
            for anchor, want in expected["anchors"].items():
                actual = navigator._locate(pixels, anchor)
                if want is None:
                    assert actual is None, (relative, anchor)
                else:
                    assert actual is not None, (relative, anchor)
                    assert list(actual.center) == want["center"], (relative, anchor)
                    assert actual.scale == pytest.approx(want["scale"], abs=1e-6), (relative, anchor)
                    assert actual.score == pytest.approx(want["score"], abs=1e-5), (relative, anchor)
            for anchor, want in expected.get("lobby_text", {}).items():
                actual = navigator._locate(pixels, anchor, lobby_text_fallback=True)
                if want is None:
                    assert actual is None, (relative, anchor)
                else:
                    assert actual is not None and list(actual.center) == want["center"]
                    assert actual.scale == pytest.approx(want["scale"], abs=1e-6)
                    assert actual.score == pytest.approx(want["score"], abs=1e-5)


@pytest.mark.parametrize("name", ("arena_list", "arena_mode", "arena_mode_regular_20261005",
                                  "exit_dialog", "lobby", "story_stage"))
def test_non_original_navigation_history_is_retained_as_invalid_geometry(name):
    pixels = np.asarray(Image.open(FIXTURES / "epic7_navigation" / f"{name}.png").convert("RGB"))
    assert pixels.shape != (1080, 1920, 3)
    navigator = Epic7Navigator(build_navigation_templates(TEMPLATES),
                               Runtime(lambda: pixels, lambda _: pytest.fail("invalid geometry")))
    with pytest.raises(ValueError):
        navigator.observe(pixels)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_original_quick_menu_badge_and_story_standard_anchor(backend, monkeypatch):
    """Two independent original frames prove the quick-menu badge and raw Story anchor.

    The 10-06 capture contains a visible orange unread dot at the upper left of
    the four-square icon; the world-boss lobby does not. Neither is an altered
    image. This supplements, rather than replaces, the complete older lobby
    identity witness awaiting a certified original.
    """
    from auto_game_unified.core.matcher import find_best_template
    from auto_game_unified.games.epic7 import navigation

    clean = frame("epic7_world_boss", "lobby_with_knights")
    badged = frame("epic7_navigation", "lobby_activity_entry_live_20261006")

    def orange_dot_pixels(pixels):
        # Color count corroborates sample identity only, never authorizes input.
        crop = pixels[6:42, 1815:1855]
        red, green, blue = crop.transpose(2, 0, 1)
        return np.count_nonzero((red > 180) & (green > 40) & (green < 140) & (blue < 80))

    assert orange_dot_pixels(clean) == 0
    assert orange_dot_pixels(badged) >= 150

    def forbid(*_args, **_kwargs):
        pytest.fail("high-confidence original template branch must not capture, input or invoke OCR")

    for name in ("find_exact_text", "corroborate_text_candidate", "confirm_text_template"):
        monkeypatch.setattr(navigation, name, forbid)
    with matching_backend(backend):
        templates = build_navigation_templates(resolve_template_dir(TEMPLATES, backend))
        navigator = Epic7Navigator(templates, Runtime(forbid, forbid, back=forbid))
        for pixels in (clean, badged):
            button = navigator._locate(pixels, "lobby_quick_menu_button")
            assert button is not None and button.center == (1862, 54) and button.score >= 0.95
        raw_story = find_best_template(
            badged, templates.lobby_story, navigator._REGIONS["lobby_story"], frame_geometry.RENDER_SIZE,
        )
        production = navigator._locate(badged, "lobby_story")
        assert raw_story is not None and raw_story.center == (1744, 289) and raw_story.score >= 0.99
        assert production is not None and production.center == raw_story.center
        assert production.score == pytest.approx(raw_story.score, abs=1e-6)
