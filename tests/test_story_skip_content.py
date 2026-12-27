"""The real story-skip guards on archived playing, modal and shop captures."""
from pathlib import Path

import pytest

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
def test_story_skip_matches_existing_guard_priority(profile, name, page):
    screen = read_rgb_fixture(FIXTURES / name)
    frame_geometry.require_render_frame(screen)
    with matching_backend(profile):
        for kind, find, image in (
            ("confirm", story.find_story_skip_confirm, "skip_confirm.png"),
            ("playing", story.find_story_skip_button, "skip.png"),
        ):
            template = load_template(str(TEMPLATES / image))
            candidate = find(screen, template)
            if kind == page:
                assert candidate is not None
                # Exact raw visual anchor measured from independent original captures.
                if name.endswith("story_playing_live_20260813.png"):
                    assert candidate.center == (1821, 43)
                    assert candidate.score == pytest.approx(.907390058, abs=1e-5)
                elif name.endswith("skip_confirm_persisted_live_20260813.png"):
                    assert candidate.center == (1131, 701)
                    assert candidate.score == pytest.approx(.999890924, abs=1e-5)
                else:
                    assert frame_geometry.is_content_point(candidate.center)
                assert candidate.scale == 1.0
                break
            assert candidate is None


@pytest.mark.parametrize("profile", ["pc", "emulator"])
def test_story_confirmation_still_requires_prompt_text(profile):
    screen = read_rgb_fixture(FIXTURES / "epic7_story/skip_confirm.png")
    template = load_template(str(TEMPLATES / "skip_confirm.png"))
    with matching_backend(profile):
        assert story.find_story_skip_confirm(screen, template) is not None
        x, y, w, h = story._STORY_SKIP_PROMPT_REGION
        screen[y:y + h, x:x + w] = 0
        assert story.find_story_skip_confirm(screen, template) is None
