"""The production network guard's text and retry point on archived frames."""
from dataclasses import replace
from pathlib import Path

import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_global"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "global"


@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize(("name", "expected"), [
    ("network_reconnect.png", "center"),
    ("network_reconnect_navigation.png", "center"),
    ("network_disconnected_live_20261004.png", "center"),
    ("network_disconnected_pc_hero_20261103.png", None),  # Existing shared-path recognition gap.
    ("network_reconnect_pc_live_20261101.png", "button"),
    ("network_reconnect_pc_story_20261105.png", "button"),
    ("web_network_error_live_20261007.png", None),
    ("date_change_pc_live_20261103.png", None),
    ("equipment_bag_full_emulator_live_20261118.png", None),
])
def test_network_archives_keep_the_same_retry_point(profile, name, expected, monkeypatch):
    screen = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    raw = frame_geometry.render_view(screen).copy()
    templates = popups.load_network_reconnect_templates(resolve_template_dir(TEMPLATES, profile))
    assert templates.retry_button is None  # The production repository uses shared resources only.

    def forbid_canvas(*_args):
        pytest.fail("original frame branch must not allocate the reference canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    with matching_backend(profile):
        reference = popups.find_network_retry(screen, templates)
        candidate = popups.find_network_retry(raw, templates, content_render=raw)
        assert candidate == reference
        if expected == "center":
            assert candidate is not None and candidate.center == (991, 566)
        elif expected == "button":
            assert candidate is not None and 650 <= candidate.center[1] <= 790
        else:
            assert candidate is None


@pytest.mark.parametrize("profile", ["pc", "emulator"])
def test_network_ocr_path_will_not_turn_missing_retry_text_into_center_fallback(profile):
    screen = read_rgb_fixture(
        FIXTURES / "network_reconnect_pc_live_20261101.png", crop_to_reference=False,
    )
    templates = popups.load_network_reconnect_templates(resolve_template_dir(TEMPLATES, profile))
    with matching_backend(profile):
        assert popups.find_network_retry(screen, templates) is not None
        screen[650:790, 700:1220] = 0
        raw = frame_geometry.render_view(screen).copy()
        assert popups.find_network_retry(screen, templates) is None
        assert popups.find_network_retry(raw, templates, content_render=raw) is None


def test_native_path_does_not_silently_skip_an_optional_whole_frame_template():
    screen = read_rgb_fixture(FIXTURES / "network_reconnect.png", crop_to_reference=False)
    raw = frame_geometry.render_view(screen).copy()
    shared = popups.load_network_reconnect_templates(TEMPLATES)
    custom = replace(shared, retry_button=shared.message)
    assert popups.find_network_retry(screen, custom) is not None
    with pytest.raises(ValueError, match="whole reference frame"):
        popups.find_network_retry(raw, custom, content_render=raw)
