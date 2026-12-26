"""Regression tests for opt-in landscape capture in the real common navigator."""

from unittest.mock import Mock

import numpy as np
import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.recognition_trace import note_frame, recognition_scope
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7 import navigation
from auto_game_unified.tests.fixture_images import read_rgb_fixture
from auto_game_unified.tests.test_navigation import ROOT, TEMPLATES, fixture


@pytest.fixture(scope="module")
def templates():
    return navigation.build_navigation_templates(TEMPLATES)


def _sanctuary(name):
    path = ROOT / "tests" / "fixtures" / "epic7_sanctuary" / f"{name}.png"
    return read_rgb_fixture(path)


def _navigator(templates, capture, *, raw):
    click = Mock()
    runtime = Runtime(capture, click, raw_landscape_capture=raw, landscape_input_is_content=raw)
    return navigation.Epic7Navigator(templates, runtime, sleep=lambda _: None), click


def test_archived_sanctuary_navigation_keeps_click_and_trace(templates, monkeypatch):
    lobby = _sanctuary("lobby_entry")
    target = _sanctuary("home")
    legacy, _ = _navigator(templates, lambda: lobby, raw=False)
    expected = legacy._locate(lobby, "lobby_sanctuary", lobby_text_fallback=True)
    assert expected is not None
    raw_lobby = frame_geometry.render_view(lobby).copy()
    raw_target = frame_geometry.render_view(target).copy()
    navigator, click = _navigator(templates, lambda: raw_lobby if not click.called else raw_target.copy(), raw=True)

    def reject(_):
        pytest.fail("Raw navigation cannot reconstruct the whole compatibility canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", reject)
    with recognition_scope() as trace:
        note_frame(raw_lobby)
        assert navigator.observe(raw_lobby).name == "lobby"
        navigator.navigate("sanctuary", lobby_screen=navigator.runtime.capture())
        entries = [event for event in trace.events if event["name"] == "lobby_sanctuary"]
    offset = navigator._click_offset("lobby_sanctuary")
    click.assert_called_once_with(frame_geometry.to_render_point((expected.center[0] + offset[0], expected.center[1] + offset[1])))
    assert entries and any(event.get("coordinate_space") == "game_content_px" for event in entries)


def test_raw_capability_requires_supported_landscape_not_dimension_guess(templates):
    legacy_frame = fixture("lobby")
    raw_frame = frame_geometry.render_view(legacy_frame).copy()
    nav, _ = _navigator(templates, lambda: raw_frame, raw=False)
    assert not nav._raw_navigation_capture(raw_frame)
    nav.runtime.raw_landscape_capture = 1
    assert not nav._raw_navigation_capture(raw_frame)
    nav.runtime.raw_landscape_capture = True
    assert nav._raw_navigation_capture(raw_frame)
    for bad_frame in (legacy_frame, np.zeros((1920, 1080, 3), dtype=np.uint8)):
        with pytest.raises(ValueError, match="expected raw game RGB frame"):
            nav.observe(bad_frame)
    with pytest.raises(ValueError, match="same source frame"):
        nav._locate(raw_frame, "lobby_sanctuary", content_render=raw_frame.copy())


@pytest.mark.parametrize("raw", [False, True], ids=["legacy", "raw"])
def test_general_tab_literal_fallback_keeps_archive_crop_and_reference_point(templates, monkeypatch, raw):
    legacy = fixture("expedition_season_menu")
    screen = frame_geometry.render_view(legacy).copy() if raw else legacy
    nav, _ = _navigator(templates, lambda: screen, raw=raw)
    original_match = navigation.locate_with_fallback

    def without_general_template(name, *args, **kwargs):
        if name == "battle_general_tab":
            return None
        return original_match(name, *args, **kwargs)

    seen = []

    def read_literal(image, box, text, _reference):
        x, y, width, height = box
        if text != "一般":
            return None
        seen.append(image[y:y + height, x:x + width].copy())
        return navigation.Match((x + 29, y + 19), 0.86, 1.0)

    monkeypatch.setattr(navigation, "locate_with_fallback", without_general_template)
    monkeypatch.setattr(navigation, "find_exact_text", read_literal)
    match = nav._locate(screen, "battle_general_tab")
    assert match is not None and match.center == ((174, 177) if raw else (174, 229))
    assert len(seen) == 1
    np.testing.assert_array_equal(seen[0], legacy[210:255, 145:260])


@pytest.mark.parametrize(
    ("group", "name", "page"),
    [
        ("epic7_global", "friendship_points_pc_20260830", "friendship_points_popup"),
        ("epic7_arena", "rank_promotion_master", "arena_rank_promotion"),
        ("epic7_navigation", "story_playing_live_20260813", "story_playing"),
        ("epic7_story", "skip_confirm", "story_skip_confirm"),
        ("epic7_navigation", "exit_dialog", "exit_dialog"),
    ],
)
def test_raw_roadblock_uses_same_page_and_action_target_as_archive(templates, group, name, page):
    original = read_rgb_fixture(ROOT / "tests" / "fixtures" / group / f"{name}.png")
    raw_frame = frame_geometry.render_view(original).copy()
    nav, old_click = _navigator(templates, lambda: original, raw=False)
    raw_nav, new_click = _navigator(templates, lambda: raw_frame, raw=True)
    assert nav.observe(original).name == raw_nav.observe(raw_frame).name == page
    assert nav._dismiss_roadblock(original, navigation._StoryRecoveryAttempts())
    assert raw_nav._dismiss_roadblock(raw_nav.runtime.capture(), navigation._StoryRecoveryAttempts())
    assert old_click.call_count == new_click.call_count == 1
    assert new_click.call_args.args == (frame_geometry.to_render_point(old_click.call_args.args[0]),)


@pytest.mark.parametrize(
    ("name", "page"),
    [
        ("side_story_hub_current_pc_live_20261203", "fodder_side_story"),
        ("story_watch_ep4", "story_ready"),
    ],
)
def test_original_archive_page_literals_and_story_button_match_legacy(templates, name, page):
    legacy_frame = fixture(name)
    raw_frame = frame_geometry.render_view(legacy_frame).copy()
    legacy, _ = _navigator(templates, lambda: legacy_frame, raw=False)
    raw, _ = _navigator(templates, lambda: raw_frame, raw=True)
    expected = legacy.observe(legacy_frame)
    actual = raw.observe(raw_frame)
    assert actual.name == expected.name == page
    assert actual.confidence == pytest.approx(expected.confidence, abs=1e-6)


@pytest.mark.parametrize(
    ("name", "pet_house"),
    [
        ("house", True),
        ("house_pc_live_20261203", True),
        ("house_loading_pc_live_20261203", False),
        ("adopt_popup_free", False),
    ],
)
def test_original_pet_house_requires_title_and_button_on_real_archive(templates, name, pet_house):
    old = read_rgb_fixture(ROOT / "tests" / "fixtures" / "epic7_pet_adoption" / f"{name}.png")
    new = frame_geometry.render_view(old).copy()
    legacy, _ = _navigator(templates, lambda: old, raw=False)
    raw, _ = _navigator(templates, lambda: new, raw=True)
    expected, actual = legacy.observe(old), raw.observe(new)
    assert (expected.name == "pet_house") is pet_house
    assert actual.name == expected.name
    assert actual.confidence == pytest.approx(expected.confidence, abs=1e-6)


@pytest.mark.parametrize(
    ("folder", "name"),
    [
        ("epic7_hero", "live_equipment_subpage_20260825"),
        ("epic7_hero_pc", "list_same_name_non_sss_pc_live_20261201"),
    ],
)
def test_original_hero_reads_exact_tab_colors_and_imprint_saturation(templates, folder, name):
    from auto_game_unified.games.epic7.hero_vision import (
        hero_tab_blue_pixel_counts,
        imprint_button_saturation,
    )

    old = read_rgb_fixture(ROOT / "tests" / "fixtures" / folder / f"{name}.png")
    new = frame_geometry.render_view(old).copy()
    assert hero_tab_blue_pixel_counts(new, content_pixels=True) == hero_tab_blue_pixel_counts(old)
    assert imprint_button_saturation(new, content_pixels=True) == imprint_button_saturation(old)
    legacy, _ = _navigator(templates, lambda: old, raw=False)
    raw, _ = _navigator(templates, lambda: new, raw=True)
    assert raw.observe(new) == legacy.observe(old)

@pytest.mark.parametrize(("fixture", "is_shelf"), [
    ("shop_top_live", True),
    ("covenant_purchase_confirm_live_20260831", False),
    ("refresh_confirm_pc_live_20261203", False),
    ("shop_frame_blackout_pc_live_20261126", False),
])
def test_raw_shop_navigation_requires_full_foreground_observer(templates, fixture, is_shelf):
    archived = read_rgb_fixture(ROOT / "tests" / "fixtures" / "epic7_shop_refresh" / f"{fixture}.png")
    original = frame_geometry.render_view(archived).copy()
    raw, _ = _navigator(templates, lambda: original, raw=True)
    reference, _ = _navigator(templates, lambda: archived, raw=False)
    assert (reference.observe(archived).name == "shop_refresh") is is_shelf
    assert raw.observe(original) == reference.observe(archived)


@pytest.mark.parametrize(("mode", "expected"), [("tower", (1000, 368)), ("community", (1722, 933))])
def test_raw_navigation_uses_calibrated_content_targets(templates, monkeypatch, mode, expected):
    from unittest.mock import patch
    from auto_game_unified.games.epic7.modes import MODE_SPECS

    step, = [step for step in MODE_SPECS[mode].navigation_plan.steps if step.fixed_point]
    assert step.fixed_point == expected
    source = "expedition_season_menu" if mode == "tower" else "activity_web_promo_glow_moved_live_20261007"
    image = frame_geometry.render_view(fixture(source))
    navigator, click = _navigator(templates, lambda: image.copy(), raw=True)
    monkeypatch.setattr(navigator, "observe", lambda _: navigation.PageObservation(step.targets[0], 1.0))
    with patch.object(navigator.runtime, "click", wraps=navigator.runtime.click) as send:
        navigator._transition(
            step.source, step.targets, step.anchor, step.label,
            source_screen=navigator.runtime.capture(), fixed_point=step.fixed_point,
        )
        send.assert_called_once_with(expected, step.label, content_pixels=True)
    click.assert_called_once_with(expected)
