"""Archived resource-stop and date change guards using original content."""
from pathlib import Path

import pytest

from auto_game_unified.tools import legacy_frame_archive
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
def test_final_global_stop_detector_matches_archive(profile, name, kind, monkeypatch):
    screen = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    raw = frame_geometry.render_view(screen).copy()

    def forbid_canvas(*_args):
        pytest.fail("original frame branch must not allocate the reference canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    bag = popups.load_equipment_bag_full_templates(TEMPLATES)
    assert bag is not None
    with matching_backend(profile):
        for key, find, templates in (
            ("date", popups.find_date_change_close, DATE),
            ("bag", popups.find_equipment_bag_full_close, bag),
        ):
            reference = find(screen, templates)
            candidate = find(raw, templates, content_render=raw)
            assert candidate == reference
            if key == kind:
                assert candidate is not None
                assert frame_geometry.to_render_point(candidate.center) is not None
                if key == "bag":
                    assert 590 <= candidate.center[0] <= 690  # Respect cancel, never bag entry.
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
        raw = frame_geometry.render_view(screen).copy()
        assert popups.find_equipment_bag_full_close(screen, bag) is None
        assert popups.find_equipment_bag_full_close(raw, bag, content_render=raw) is None


def test_date_title_without_close_remains_a_hard_stop():
    screen = read_rgb_fixture(FIXTURES / "date_change_pc_live_20261103.png", crop_to_reference=False)
    x, y, w, h = popups._DATE_CHANGE_CLOSE_REGION
    screen[y:y + h, x:x + w] = 0
    raw = frame_geometry.render_view(screen).copy()
    for frame, kwargs in ((screen, {}), (raw, {"content_render": raw})):
        with matching_backend("pc"), pytest.raises(popups.SharedNoticeCloseUnconfirmed):
            popups.find_date_change_close(frame, DATE, **kwargs)
