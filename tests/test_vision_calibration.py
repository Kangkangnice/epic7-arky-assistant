"""Independent historical lobby truth; no input or newly captured images."""
from pathlib import Path
from types import SimpleNamespace

import numpy as np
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


def test_hud_transfer_measures_the_third_control_only_after_calibration():
    from auto_game_unified.tools import vision_calibration_probe as probe

    results = probe.hud_transfer()
    assert {row["case"] for row in results} == {
        "battle_after_skip", "battle_scaled_ui", "battle_dark_effect", "non_battle",
    }
    rows = {row["case"]: row for row in results}
    assert rows["non_battle"]["profile"] is None
    assert rows["non_battle"]["candidate"] is None
    # The pause icon is not one of the two scale references. This tolerance
    # checks its visible location on the original recorded client frames.
    for case, center in (("battle_after_skip", (1862, 101)),
                         ("battle_scaled_ui", (1840, 113)), ("battle_dark_effect", (1840, 113))):
        row = rows[case]
        assert row["profile"] is not None
        candidate = row["candidate"]
        assert candidate is not None, case
        assert max(abs(a - b) for a, b in zip(candidate["center"], center, strict=True)) <= 5

        if case == "battle_after_skip":
            assert candidate["scale"] == 1.0
        else:
            assert row["attempts"][0]["match"]["score"] < row["attempts"][0]["threshold"]
            assert 1.0 not in row["profile"]["common_scales"]
            assert candidate["scale"] in row["profile"]["common_scales"]



def test_lobby_anchor_constructors_keep_exact_geometry_and_template_order(monkeypatch):
    from auto_game_unified.core import matcher
    from auto_game_unified.games.epic7.navigation import Epic7Navigator, REFERENCE_SIZE
    from auto_game_unified.games.epic7.navigation_geometry import LOBBY_ANCHOR_REGIONS

    expected = (
        ("story", "lobby_story", (1450, 220, 480, 200), 0.80, matcher.MATCH_MODE_RAW),
        ("story_white", "lobby_story_tight_white", (1450, 220, 480, 200), 0.90, matcher.MATCH_MODE_WHITE_MASK),
        ("arena", "lobby_arena", (1600, 520, 330, 220), 0.82, matcher.MATCH_MODE_RAW),
        ("battle", "lobby_battle", (1650, 430, 332, 220), 0.82, matcher.MATCH_MODE_RAW),
        ("menu", "lobby_quick_menu_button", (1795, 55, 190, 110), 0.82, matcher.MATCH_MODE_RAW),
    )
    arrays = {
        name: np.full((2, 3, 3), index, dtype=np.uint8)
        for index, (_, name, _, _, _) in enumerate(expected)
    }
    loads = []

    def load(path):
        loads.append(Path(path))
        return arrays[Path(path).stem]

    monkeypatch.setattr(matcher, "load_template", load)
    root = Path("templates")
    from_files = LobbyCalibration.load(root)
    from_loaded = LobbyCalibration.from_navigation(SimpleNamespace(**arrays))
    assert loads == [root / "navigation" / f"{name}.png" for _, name, _, _, _ in expected]
    assert REFERENCE_SIZE == (1982, 1132)
    for attr, name, region, threshold, mode in expected:
        assert LOBBY_ANCHOR_REGIONS[name] == Epic7Navigator._REGIONS[name] == region
        for detector in (from_files, from_loaded):
            anchor = getattr(detector, attr)
            assert anchor.template is arrays[name]
            assert (anchor.region, anchor.threshold, anchor.reference_size, anchor.mode) == (
                region, threshold, (1982, 1132), mode,
            )


def test_lobby_calibration_has_no_navigation_executor_import():
    import ast

    tree = ast.parse(
        (ROOT / "games" / "epic7" / "vision_calibration.py").read_text(encoding="utf-8")
    )
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert (node.module or "").rsplit(".", 1)[-1] != "navigation"
        elif isinstance(node, ast.Import):
            assert all(alias.name.rsplit(".", 1)[-1] != "navigation" for alias in node.names)
