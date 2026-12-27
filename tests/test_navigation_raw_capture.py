"""Regression tests for original landscape capture in the common navigator."""

from unittest.mock import Mock

import numpy as np
import pytest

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


def _navigator(templates, capture):
    click = Mock()
    runtime = Runtime(capture, click)
    return navigation.Epic7Navigator(templates, runtime, sleep=lambda _: None), click


def test_archived_sanctuary_navigation_keeps_click_and_trace(templates):
    raw_lobby = _sanctuary("lobby_entry")
    raw_target = _sanctuary("home")
    frame_geometry.require_render_frame(raw_lobby)
    frame_geometry.require_render_frame(raw_target)
    navigator, click = _navigator(templates, lambda: raw_lobby if not click.called else raw_target.copy())
    expected = navigator._locate(raw_lobby, "lobby_sanctuary", lobby_text_fallback=True)
    assert expected is not None and frame_geometry.is_content_point(expected.center)
    with recognition_scope() as trace:
        note_frame(raw_lobby)
        assert navigator.observe(raw_lobby).name == "lobby"
        navigator.navigate("sanctuary", lobby_screen=navigator.runtime.capture())
        entries = [event for event in trace.events if event["name"] == "lobby_sanctuary"]
    offset = navigator._click_offset("lobby_sanctuary")
    click.assert_called_once_with((expected.center[0] + offset[0], expected.center[1] + offset[1]))
    assert entries and any(event.get("coordinate_space") == "game_content_px" for event in entries)


def test_original_navigation_rejects_unsupported_dimensions_and_has_one_frame_argument(templates):
    from inspect import signature

    raw_frame = fixture("lobby_activity_updated_live_20261105_1909")
    frame_geometry.require_render_frame(raw_frame)
    nav, click = _navigator(templates, lambda: raw_frame)
    assert nav.observe(raw_frame).name == "lobby"
    for bad_frame in (np.zeros((1132, 1982, 3), dtype=np.uint8),
                      np.zeros((1920, 1080, 3), dtype=np.uint8)):
        with pytest.raises(ValueError, match="expected raw game RGB frame"):
            nav.observe(bad_frame)
    assert tuple(signature(nav._locate).parameters) == ("screen", "name", "threshold", "lobby_text_fallback")
    click.assert_not_called()


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_general_tab_literal_fallback_keeps_exact_original_crop_and_point(templates, monkeypatch, backend):
    from auto_game_unified.core.matcher import matching_backend

    screen = fixture("expedition_season_menu")
    frame_geometry.require_render_frame(screen)
    nav, _ = _navigator(templates, lambda: screen)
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
    with matching_backend(backend):
        match = nav._locate(screen, "battle_general_tab")
    assert match is not None and match.center == (174, 177)
    assert len(seen) == 1
    np.testing.assert_array_equal(seen[0], screen[158:203, 145:260])


@pytest.mark.parametrize(
    ("group", "name", "page"),
    [
        ("epic7_global", "friendship_points_pc_20260830", "friendship_points_popup"),
        ("epic7_arena", "rank_promotion_master", "arena_rank_promotion"),
        ("epic7_navigation", "story_playing_live_20260813", "story_playing"),
        ("epic7_story", "skip_confirm", "story_skip_confirm"),
        ("epic7_story", "skip_confirm_persisted_live_20260813", "story_skip_confirm"),
        ("epic7_navigation", "exit_dialog", "exit_dialog"),
        ("epic7_navigation", "exit_dialog_updated", "exit_dialog"),
    ],
)
def test_original_roadblock_uses_existing_page_and_measured_action(templates, group, name, page):
    frame = read_rgb_fixture(ROOT / "tests" / "fixtures" / group / f"{name}.png")
    frame_geometry.require_render_frame(frame)
    nav, click = _navigator(templates, lambda: frame)
    assert nav.observe(frame).name == page
    if page == "friendship_points_popup":
        expected = navigation.find_friendship_points_popup_close(
            frame, templates.friendship_points_title, templates.friendship_points_close,
        )
    elif page == "arena_rank_promotion":
        expected = navigation.find_rank_promotion_confirm(
            frame, templates.arena_rank_promotion_arrow, templates.arena_rank_confirm,
            navigation.ARENA_RANK_CONFIRM_THRESHOLD, shared_only=templates.shared_only,
        )
    elif page == "story_playing":
        expected = navigation.find_story_skip_button(frame, templates.story_skip, nav._story_thresholds["skip"])
    elif page == "story_skip_confirm":
        expected = navigation.find_story_skip_confirm(frame, templates.story_skip_confirm,
                                                       nav._story_thresholds["skip_confirm"])
    else:
        expected = nav._locate(frame, "exit_cancel") or nav._locate(frame, "exit_cancel_updated")
    assert expected is not None and frame_geometry.is_content_point(expected.center)
    assert nav._dismiss_roadblock(nav.runtime.capture(), navigation._StoryRecoveryAttempts())
    click.assert_called_once_with(expected.center)


@pytest.mark.parametrize(
    ("name", "page"),
    [
        ("side_story_hub_current_pc_live_20261203", "fodder_side_story"),
        ("story_watch_ep4", "story_ready"),
    ],
)
def test_original_archive_page_literals_and_story_button(templates, name, page):
    frame = fixture(name)
    frame_geometry.require_render_frame(frame)
    nav, click = _navigator(templates, lambda: frame)
    actual = nav.observe(frame)
    assert actual.name == page and actual.confidence > 0.0
    click.assert_not_called()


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
    frame = read_rgb_fixture(ROOT / "tests" / "fixtures" / "epic7_pet_adoption" / f"{name}.png")
    raw, click = _navigator(templates, lambda: frame)
    actual = raw.observe(frame)
    assert (actual.name == "pet_house") is pet_house
    click.assert_not_called()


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

    frame = read_rgb_fixture(ROOT / "tests" / "fixtures" / folder / f"{name}.png")
    frame_geometry.require_render_frame(frame)
    # Frozen double-backend values independently measured on the actual archive.
    expected = {
        "live_equipment_subpage_20260825": ((9, 7451), 67.0, "hero_equipment"),
        "list_same_name_non_sss_pc_live_20261201": ((7059, 4), 110.0, "hero_list"),
    }[name]
    assert hero_tab_blue_pixel_counts(frame) == expected[0]
    assert imprint_button_saturation(frame) == expected[1]
    nav, click = _navigator(templates, lambda: frame)
    assert nav.observe(frame).name == expected[2]
    click.assert_not_called()


@pytest.mark.parametrize(("fixture", "is_shelf"), [
    ("shop_top_live", True),
    ("covenant_purchase_confirm_live_20260831", False),
    ("refresh_confirm_pc_live_20261203", False),
    ("shop_frame_blackout_pc_live_20261126", False),
])
def test_original_shop_navigation_requires_full_foreground_observer(templates, fixture, is_shelf):
    frame = read_rgb_fixture(ROOT / "tests" / "fixtures" / "epic7_shop_refresh" / f"{fixture}.png")
    frame_geometry.require_render_frame(frame)
    nav, click = _navigator(templates, lambda: frame)
    assert (nav.observe(frame).name == "shop_refresh") is is_shelf
    click.assert_not_called()


@pytest.mark.parametrize(("mode", "expected"), [("tower", (1000, 368)), ("community", (1722, 933))])
def test_raw_navigation_uses_calibrated_content_targets(templates, monkeypatch, mode, expected):
    from unittest.mock import patch
    from auto_game_unified.games.epic7.modes import MODE_SPECS

    step, = [step for step in MODE_SPECS[mode].navigation_plan.steps if step.fixed_point]
    assert step.fixed_point == expected
    source = "expedition_season_menu" if mode == "tower" else "activity_web_promo_glow_moved_live_20261007"
    image = fixture(source)
    frame_geometry.require_render_frame(image)
    navigator, click = _navigator(templates, lambda: image.copy())
    monkeypatch.setattr(navigator, "observe", lambda _: navigation.PageObservation(step.targets[0], 1.0))
    with patch.object(navigator.runtime, "click", wraps=navigator.runtime.click) as send:
        navigator._transition(
            step.source, step.targets, step.anchor, step.label,
            source_screen=navigator.runtime.capture(), fixed_point=step.fixed_point,
        )
        send.assert_called_once_with(expected, step.label)
    click.assert_called_once_with(expected)
