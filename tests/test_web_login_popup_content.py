"""Archived web network and login reward notices must keep separate identities."""
from pathlib import Path

import pytest

from auto_game_unified.tools import legacy_frame_archive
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
def test_web_and_login_identify_only_their_archived_foreground(profile, name, expected, monkeypatch):
    screen = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    raw = frame_geometry.render_view(screen).copy()

    def forbid_canvas(*_args):
        pytest.fail("original frame branch must not allocate the reference canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    with matching_backend(profile):
        for kind, find, templates in (
            ("web", popups.find_web_network_error_close, WEB),
            ("login", popups.find_login_reward_close, LOGIN),
        ):
            reference = find(screen, templates)
            candidate = find(raw, templates, content_render=raw)
            if reference is None:
                assert candidate is None
            else:
                # The web-error close now uses its visible content intersection,
                # so the score shifts slightly while the action point is equal.
                assert candidate is not None
                assert candidate.center == reference.center
                assert abs(candidate.score - reference.score) < 1e-5
            if kind == expected:
                assert candidate is not None
                assert frame_geometry.to_render_point(candidate.center) is not None
                if kind == "web":
                    assert 1860 <= candidate.center[0] <= 1900 and 75 <= candidate.center[1] <= 110
            else:
                assert candidate is None


@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize("erase", [(624, 550, 672, 84), (1852, 66, 54, 54)])
def test_web_error_requires_message_and_close_from_actual_frame(profile, erase):
    screen = read_rgb_fixture(FIXTURES / WEB_POSITIVE, crop_to_reference=False)
    with matching_backend(profile):
        assert popups.find_web_network_error_close(screen, WEB) is not None
        x, y, w, h = erase
        screen[y:y + h, x:x + w] = 0
        raw = frame_geometry.render_view(screen).copy()
        assert popups.find_web_network_error_close(screen, WEB) is None
        assert popups.find_web_network_error_close(raw, WEB, content_render=raw) is None


def test_shared_login_reward_never_falls_through_without_close():
    screen = read_rgb_fixture(FIXTURES / LOGIN_POSITIVE, crop_to_reference=False)
    x, y, w, h = popups._LOGIN_REWARD_CLOSE_REGION
    screen[y:y + h, x:x + w] = 0
    raw = frame_geometry.render_view(screen).copy()
    with matching_backend("pc"):
        for frame, kwargs in ((screen, {}), (raw, {"content_render": raw})):
            with pytest.raises(popups.SharedNoticeCloseUnconfirmed):
                popups.find_login_reward_close(frame, LOGIN, **kwargs)
