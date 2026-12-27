"""Archived resource-stop and date change guards using original content."""
from pathlib import Path

import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_global"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "global"
SAMPLES = (
    ("equipment_bag_full_emulator_live_20261118.png", "bag"),
    ("equipment_bag_full_dismissed_emulator_live_20261118.png", None),
    ("date_change_pc_live_20261103.png", "date"),
    ("login_reward_pc_live_20261103.png", None),
    ("network_reconnect_pc_live_20261101.png", None),
    ("arena_rank_reward_pc_live_20261106.png", None),
)
DATE = popups.DateChangeTemplates(title=None, close=None, shared_only=True)


@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize(("name", "kind"), SAMPLES)
def test_final_global_stop_detector_matches_archive(profile, name, kind):
    screen = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    frame_geometry.require_render_frame(screen)
    bag = popups.load_equipment_bag_full_templates(TEMPLATES)
    assert bag is not None
    with matching_backend(profile):
        for key, find, templates in (
            ("date", popups.find_date_change_close, DATE),
            ("bag", popups.find_equipment_bag_full_close, bag),
        ):
            candidate = find(screen, templates)
            if key == kind:
                assert candidate is not None
                assert frame_geometry.is_content_point(candidate.center)
                if key == "bag":
                    assert candidate.center == (636, 744)  # Respect cancel, never bag entry.
                    assert candidate.score == pytest.approx(.99999994, abs=1e-5)
                else:
                    assert candidate.center == (962, 719)
            else:
                assert candidate is None


@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize("anchor", ["title", "cancel"])
def test_bag_stop_cannot_accept_a_single_anchor(profile, anchor):
    screen = read_rgb_fixture(
        FIXTURES / "equipment_bag_full_emulator_live_20261118.png", crop_to_reference=False,
    )
    bag = popups.load_equipment_bag_full_templates(TEMPLATES)
    assert bag is not None
    with matching_backend(profile):
        assert popups.find_equipment_bag_full_close(screen, bag) is not None
        x, y, w, h = (popups._EQUIPMENT_BAG_FULL_MESSAGE_REGION if anchor == "title"
                      else popups._EQUIPMENT_BAG_FULL_CLOSE_REGION)
        screen[y:y + h, x:x + w] = 0
        assert popups.find_equipment_bag_full_close(screen, bag) is None


def test_date_title_without_close_remains_a_hard_stop():
    screen = read_rgb_fixture(FIXTURES / "date_change_pc_live_20261103.png", crop_to_reference=False)
    x, y, w, h = popups._DATE_CHANGE_CLOSE_REGION
    screen[y:y + h, x:x + w] = 0
    with matching_backend("pc"), pytest.raises(popups.SharedNoticeCloseUnconfirmed):
        popups.find_date_change_close(screen, DATE)
