from pathlib import Path

import numpy as np
import pytest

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
def test_original_pixels_preserve_popup_identity_and_close_match(profile, expected, name, positive_profiles):
    screen = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    frame_geometry.require_render_frame(screen)
    with matching_backend(profile):
        for kind, locate, load, folder, _, close_region in CASES:
            pair = load(TEMPLATES / folder)
            candidate = locate(screen, pair.title, pair.close)
            if kind != expected:
                assert candidate is None
            elif profile in positive_profiles:
                assert candidate is not None
            if candidate is not None:
                x, y, width, height = close_region
                assert x <= candidate.center[0] < x + width
                assert y <= candidate.center[1] < y + height
                if name.endswith("friendship_points_pc_20260830.png"):
                    assert candidate.center == (961, 894)
                    assert candidate.score == pytest.approx(.604658365, abs=1e-5)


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
    raw = frame.copy()
    frame_geometry.require_render_frame(raw)
    rectangle = title_region if removed == "title" else close_region
    left, top, width, height = rectangle
    missing = raw.copy()
    missing[top:top + height, left:left + width] = 0
    pair = load(TEMPLATES / folder)
    with matching_backend(profile):
        assert locate(raw, pair.title, pair.close) is not None
        assert locate(missing, pair.title, pair.close) is None


@pytest.mark.parametrize("shape", [(1080, 1919, 3), (1081, 1920, 3), (540, 960, 3)])
def test_popup_rejects_non_original_rgb_buffers(shape):
    pair = popups.load_gift_support_templates(TEMPLATES / "navigation")
    screen = np.zeros(shape, dtype=np.uint8)
    with pytest.raises(ValueError, match="expected raw game RGB frame"):
        popups.find_gift_support_close(screen, pair.title, pair.close)


@pytest.mark.parametrize(("region", "expected"), [
    (popups._WEB_ERROR_CLOSE_REGION, (1790, 0, 130, 108)),
    (popups._ACCOUNT_RANK_UP_CLOSE_REGION, (760, 948, 460, 132)),
    (popups._TUTORIAL_SKIP_REGION, (1580, 0, 340, 128)),
])
def test_cross_edge_popup_controls_use_visible_content_regions(region, expected):
    assert region == expected
    content_region = frame_geometry.ContentSearchRegion(region)
    cx, cy, cw, ch = content_region.rect
    assert frame_geometry.is_content_point((cx, cy))
    assert frame_geometry.is_content_point((cx + cw - 1, cy + ch - 1))


def test_tutorial_skip_region_uses_visible_content_on_original_frames():
    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    roi = frame_geometry.read_content_roi(raw, frame_geometry.ContentSearchRegion(popups._TUTORIAL_SKIP_REGION))
    assert roi.origin == (1580, 0) and roi.pixels.shape == (128, 340, 3)
    assert np.shares_memory(roi.pixels, raw)


def test_popup_reader_rejects_crossing_game_region_without_synthesizing_padding():
    raw = read_rgb_fixture(FIXTURES / "epic7_global" / "web_network_error_live_20261007.png", crop_to_reference=False)
    reader = popups._PopupRegionReader(raw)
    web = popups.load_web_network_error_templates(TEMPLATES / "navigation")
    with pytest.raises(ValueError, match="inside game content"):
        reader.template(web.close, popups._WEB_ERROR_CLOSE_THRESHOLD, (1790, 0, 131, 108))
    with pytest.raises(ValueError, match="expected raw game RGB frame"):
        popups._PopupRegionReader(raw[:-1])


@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize("name", ["knights_signin_popup.png", "knights_signin_popup_pc_live_20261108.png"])
def test_raw_knights_signin_preserves_literal_ocr_fallback(profile, name, monkeypatch):
    screen = read_rgb_fixture(FIXTURES / "epic7_world_boss" / name, crop_to_reference=False)
    frame_geometry.require_render_frame(screen)
    templates = popups.load_knights_signin_templates(TEMPLATES / "navigation")
    # Disable only the primary template path; real OCR must still read both
    # title and close from the original pixels. This remains a formal replay.
    monkeypatch.setattr(popups, "_locate_text", lambda *_args, **_kwargs: None)
    with matching_backend(profile):
        candidate = popups.find_knights_signin_close(screen, templates.title, templates.close)
        assert candidate is not None
        assert 860 <= candidate.center[0] < 1140 and 758 <= candidate.center[1] < 828
