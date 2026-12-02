"""Independent historical lobby truth; no input or newly captured images."""
from pathlib import Path

import pytest

from auto_game_unified.core.matcher import load_template
from auto_game_unified.games.epic7.vision_calibration import LobbyCalibration

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


@pytest.fixture(scope="module")
def detector():
    return LobbyCalibration.load(ROOT / "games" / "epic7" / "templates")


@pytest.mark.parametrize("relative", (
    "epic7_navigation/lobby.png",
    "epic7_achievement_pc/lobby_pc_live_20261108.png",
    "epic7_navigation/lobby_animated_updated.png",
    "epic7_navigation/lobby_dark_portrait_live_20261121.png",
    "epic7_navigation/lobby_menu_items_missing_20261121.png",
))
def test_real_lobby_independent_anchors_support_one_geometry(detector, relative):
    screen = load_template(str(FIXTURES / relative))[:1132, :1982]
    profile = detector.measure(screen, foreground_is_lobby=True)
    assert profile is not None, relative
    assert profile.anchor_count == 3
    assert profile.scale in profile.common_scales
    assert profile.scale == 1.0
    assert detector.measure(screen, foreground_is_lobby=False) is None


@pytest.mark.parametrize("relative", (
    "epic7_navigation/lobby_spectator_live_20261122.png",
    "epic7_navigation/story_stage.png",
    "epic7_navigation/arena_mode.png",
    "epic7_navigation/quick_menu_over_lobby.png",
    "epic7_achievement_pc/quick_menu_pc_live_20261108.png",
    "epic7_arena/list.png",
    "epic7_hero/reward_popup.png",
))
def test_historical_non_lobby_cannot_calibrate_even_if_caller_claims_lobby(detector, relative):
    screen = load_template(str(FIXTURES / relative))[:1132, :1982]
    assert detector.measure(screen, foreground_is_lobby=True) is None, relative
