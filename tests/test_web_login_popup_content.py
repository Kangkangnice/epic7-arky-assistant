"""Archived web network and login reward notices must keep separate identities."""
from pathlib import Path

import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_global"
TEMPLATES = ROOT / "games" / "epic7" / "templates"
WEB = popups.load_web_network_error_templates(TEMPLATES / "navigation")
LOGIN = popups.LoginRewardTemplates(title=None, close=None, shared_only=True)
WEB_POSITIVE = "web_network_error_live_20261007.png"
LOGIN_POSITIVE = "login_reward_pc_live_20261103.png"


@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize(("name", "expected"), [
    (WEB_POSITIVE, "web"),
    (LOGIN_POSITIVE, "login"),
    ("network_reconnect.png", None),
    ("network_disconnected_live_20261004.png", None),
    ("network_reconnect_pc_story_20261105.png", None),
    ("date_change_pc_live_20261103.png", None),
    ("reward_notice_pc_live_20261101.png", None),
])
def test_web_and_login_identify_only_their_archived_foreground(profile, name, expected):
    screen = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    frame_geometry.require_render_frame(screen)
    with matching_backend(profile):
        for kind, find, templates in (
            ("web", popups.find_web_network_error_close, WEB),
            ("login", popups.find_login_reward_close, LOGIN),
        ):
            candidate = find(screen, templates)
            if kind == expected:
                assert candidate is not None
                assert frame_geometry.is_content_point(candidate.center)
                if kind == "web":
                    assert candidate.center == (1879, 41)
                    assert candidate.score == pytest.approx(1, abs=1e-5)
                else:
                    assert candidate.center == (959, 1040)
            else:
                assert candidate is None


@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize("erase", [(624, 498, 672, 84), (1852, 14, 54, 54)])
def test_web_error_requires_message_and_close_from_actual_frame(profile, erase):
    screen = read_rgb_fixture(FIXTURES / WEB_POSITIVE, crop_to_reference=False)
    with matching_backend(profile):
        assert popups.find_web_network_error_close(screen, WEB) is not None
        x, y, w, h = erase
        screen[y:y + h, x:x + w] = 0
        assert popups.find_web_network_error_close(screen, WEB) is None


def test_shared_login_reward_never_falls_through_without_close():
    screen = read_rgb_fixture(FIXTURES / LOGIN_POSITIVE, crop_to_reference=False)
    x, y, w, h = popups._LOGIN_REWARD_CLOSE_REGION
    screen[y:y + h, x:x + w] = 0
    with matching_backend("pc"), pytest.raises(popups.SharedNoticeCloseUnconfirmed):
        popups.find_login_reward_close(screen, LOGIN)
