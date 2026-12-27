from pathlib import Path

import numpy as np
import pytest

from auto_game_unified.tests import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates"
CASES = (
    ("friendship", popups.find_friendship_points_popup_close, popups.load_friendship_points_templates,
     "global", popups._FRIENDSHIP_TITLE_REGION, popups._FRIENDSHIP_CLOSE_REGION),
    ("signin", popups.find_knights_signin_close, popups.load_knights_signin_templates,
     "navigation", popups._KNIGHTS_SIGNIN_TITLE_REGION, popups._KNIGHTS_SIGNIN_CLOSE_REGION),
    ("gift", popups.find_gift_support_close, popups.load_gift_support_templates,
     "navigation", popups._GIFT_SUPPORT_TITLE_REGION, popups._GIFT_SUPPORT_CLOSE_REGION),
    ("weekly", popups.find_knights_weekly_reward_close, popups.load_knights_weekly_reward_templates,
     "navigation", popups._KNIGHTS_WEEKLY_REWARD_TITLE_REGION, popups._KNIGHTS_WEEKLY_REWARD_CLOSE_REGION),
    ("support", popups.find_worldboss_support_reward_close, popups.load_worldboss_support_reward_templates,
     "navigation", popups._WORLDBOSS_SUPPORT_TITLE_REGION, popups._WORLDBOSS_SUPPORT_CLOSE_REGION),
)
CAPTURES = (
    ("friendship", "epic7_story/friendship_points_popup.png", ("pc", "emulator")),
    ("friendship", "epic7_global/friendship_points_pc_20260830.png", ("pc", "emulator")),
    ("signin", "epic7_world_boss/knights_signin_popup.png", ("pc", "emulator")),
    ("signin", "epic7_world_boss/knights_signin_popup_pc_live_20261108.png", ("pc",)),
    ("gift", "epic7_world_boss/gift_support_popup.png", ("pc", "emulator")),
    ("weekly", "epic7_world_boss/knights_weekly_reward_popup.png", ("pc", "emulator")),
    ("weekly", "epic7_knights_donation_pc/weekly_reward_popup_pc_live_20261204.png", ("pc",)),
    ("support", "epic7_world_boss/worldboss_support_reward_live_20261019.png", ("pc", "emulator")),
    (None, "epic7_world_boss/knights_home_after_popup.png", ()),
    (None, "epic7_world_boss/worldboss_home.png", ()),
    (None, "epic7_navigation/quick_menu_over_lobby.png", ()),
    (None, "epic7_navigation/lobby_bright_illustration_live_20261215.png", ()),
)


@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize(("expected", "name", "positive_profiles"), CAPTURES)
def test_original_pixels_preserve_popup_identity_and_close_match(profile, expected, name, positive_profiles, monkeypatch):
    screen = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    raw = screen.copy() if screen.shape == (1080, 1920, 3) else frame_geometry.render_view(screen).copy()
    if screen.shape == (1080, 1920, 3):
        screen = legacy_frame_archive.embed_render_frame(screen)

    def forbid_canvas(*_args):
        pytest.fail("native popup matching must not construct a full reference canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    with matching_backend(profile):
        for kind, locate, load, folder, _, _ in CASES:
            pair = load(TEMPLATES / folder)
            reference = locate(screen, pair.title, pair.close)
            # Passing raw as screen too proves that no legacy image is needed
            # by the alternate branch, including OCR fallbacks.
            candidate = locate(raw, pair.title, pair.close, content_render=raw)
            assert candidate == reference
            if kind != expected:
                assert candidate is None
            elif profile in positive_profiles:
                assert candidate is not None
                assert frame_geometry.to_render_point(candidate.center) is not None


@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize(
    ("case", "sample"),
    tuple(zip(CASES, (CAPTURES[0], CAPTURES[2], CAPTURES[4], CAPTURES[5], CAPTURES[7]), strict=True)),
)
@pytest.mark.parametrize("removed", ["title", "close"])
def test_original_pixels_cannot_accept_a_single_popup_anchor(profile, case, sample, removed):
    _, locate, load, folder, title_region, close_region = case
    _, name, _ = sample
    frame = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    raw = frame.copy() if frame.shape == (1080, 1920, 3) else frame_geometry.render_view(frame).copy()
    rectangle = title_region if removed == "title" else close_region
    clipped = frame_geometry.clip_legacy_region_to_render(rectangle)
    assert clipped is not None
    left, top, width, height = clipped
    missing = raw.copy()
    missing[top:top + height, left:left + width] = 0
    pair = load(TEMPLATES / folder)
    with matching_backend(profile):
        assert locate(raw, pair.title, pair.close, content_render=raw) is not None
        assert locate(missing, pair.title, pair.close, content_render=missing) is None


def test_raw_popup_rejects_legacy_buffer_in_content_slot():
    pair = popups.load_gift_support_templates(TEMPLATES / "navigation")
    screen = np.zeros((1132, 1982, 3), dtype=np.uint8)
    with pytest.raises(ValueError, match="expected raw game RGB frame"):
        popups.find_gift_support_close(screen, pair.title, pair.close, content_render=screen)


@pytest.mark.parametrize(
    ("legacy_region", "content_region"),
    [
        (popups._WEB_ERROR_CLOSE_REGION, popups._WEB_ERROR_CLOSE_CONTENT_REGION),
        (popups._ACCOUNT_RANK_UP_CLOSE_REGION, popups._ACCOUNT_RANK_UP_CLOSE_CONTENT_REGION),
        (popups._TUTORIAL_SKIP_REGION, popups._TUTORIAL_SKIP_CONTENT_REGION),
    ],
)
def test_cross_edge_popup_controls_use_visible_content_regions(legacy_region, content_region):
    assert isinstance(content_region, frame_geometry.ContentSearchRegion)
    x, y, width, height = legacy_region
    reference_width, reference_height = frame_geometry.REFERENCE_SIZE
    bounded_legacy = (
        x, y, min(width, reference_width - x), min(height, reference_height - y),
    )
    assert content_region.rect == frame_geometry.clip_legacy_region_to_render(bounded_legacy)
    cx, cy, cw, ch = content_region.rect
    assert frame_geometry.is_content_point((cx, cy))
    assert frame_geometry.is_content_point((cx + cw - 1, cy + ch - 1))


def test_tutorial_skip_region_uses_visible_content_on_original_frames():
    assert popups._tutorial_skip_region(None) == popups._TUTORIAL_SKIP_REGION
    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    assert popups._tutorial_skip_region(raw) is popups._TUTORIAL_SKIP_CONTENT_REGION


def test_popup_reader_rejects_crossing_legacy_region_without_synthesizing_padding():
    raw = frame_geometry.render_view(
        read_rgb_fixture(FIXTURES / "epic7_global" / "web_network_error_live_20261007.png",
                         crop_to_reference=False),
    ).copy()
    web = popups.load_web_network_error_templates(TEMPLATES / "navigation")
    with matching_backend("pc"):
        reader = popups._PopupRegionReader(raw, raw)
        with pytest.raises(ValueError, match="must lie entirely within original game content"):
            reader.template(web.close, popups._WEB_ERROR_CLOSE_THRESHOLD, popups._WEB_ERROR_CLOSE_REGION)
        legacy_reader = popups._PopupRegionReader(raw, None)
        with pytest.raises(ValueError, match="requires an original frame"):
            legacy_reader.template(
                web.close, popups._WEB_ERROR_CLOSE_THRESHOLD, popups._WEB_ERROR_CLOSE_CONTENT_REGION,
            )



@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize("name", ["knights_signin_popup.png", "knights_signin_popup_pc_live_20261108.png"])
def test_raw_knights_signin_preserves_literal_ocr_fallback(profile, name, monkeypatch):
    screen = read_rgb_fixture(FIXTURES / "epic7_world_boss" / name, crop_to_reference=False)
    raw = screen.copy() if screen.shape == (1080, 1920, 3) else frame_geometry.render_view(screen).copy()
    if screen.shape == (1080, 1920, 3):
        screen = legacy_frame_archive.embed_render_frame(screen)
    templates = popups.load_knights_signin_templates(TEMPLATES / "navigation")
    # Disable only the primary template path; real OCR still has to read the
    # title and verify the position of the close candidate from actual pixels.
    monkeypatch.setattr(popups, "_locate_text", lambda *_args, **_kwargs: None)
    with matching_backend(profile):
        reference = popups.find_knights_signin_close(screen, templates.title, templates.close)
        candidate = popups.find_knights_signin_close(
            raw, templates.title, templates.close, content_render=raw,
        )
        assert reference is not None
        assert frame_geometry.to_render_point(reference.center) is not None
        assert candidate == reference
