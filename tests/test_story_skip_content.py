"""The real story-skip guards on archived playing, modal and shop captures."""
from pathlib import Path

import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import load_template, matching_backend
from auto_game_unified.games.epic7 import story
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "story"


@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize(("name", "page"), [
    ("epic7_navigation/story_playing_live_20260813.png", "playing"),
    ("epic7_story/skip_confirm.png", "confirm"),
    ("epic7_story/skip_confirm_persisted_live_20260813.png", "confirm"),
    ("epic7_shop_refresh/refresh_confirm_live.png", None),
    ("epic7_shop_refresh/refresh_confirm_pc_live_20261203.png", None),
    ("epic7_navigation/arena_list.png", None),
])
def test_story_skip_matches_existing_guard_priority(profile, name, page, monkeypatch):
    screen = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    raw = frame_geometry.render_view(screen).copy()

    def forbid_canvas(*_args):
        pytest.fail("original frame branch must not allocate the reference canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    with matching_backend(profile):
        for kind, find, image in (
            ("confirm", story.find_story_skip_confirm, "skip_confirm.png"),
            ("playing", story.find_story_skip_button, "skip.png"),
        ):
            template = load_template(str(TEMPLATES / image))
            reference = find(screen, template)
            candidate = find(raw, template, content_render=raw)
            if kind == page:
                assert candidate is not None and reference is not None
                assert candidate.center == frame_geometry.to_render_point(reference.center)
                if kind == "playing":
                    # Symmetric removal of blank template context changes normalization.
                    assert candidate.score >= 0.90
                else:
                    assert candidate.score == pytest.approx(reference.score, abs=1e-5)
                assert candidate.scale == reference.scale
                break
            assert candidate is None and reference is None


@pytest.mark.parametrize("profile", ["pc", "emulator"])
def test_story_confirmation_still_requires_prompt_text(profile):
    screen = read_rgb_fixture(FIXTURES / "epic7_story/skip_confirm.png", crop_to_reference=False)
    template = load_template(str(TEMPLATES / "skip_confirm.png"))
    with matching_backend(profile):
        assert story.find_story_skip_confirm(screen, template) is not None
        x, y, w, h = story._STORY_SKIP_PROMPT_REGION
        screen[y:y + h, x:x + w] = 0
        raw = frame_geometry.render_view(screen).copy()
        assert story.find_story_skip_confirm(screen, template) is None
        assert story.find_story_skip_confirm(raw, template, content_render=raw) is None
