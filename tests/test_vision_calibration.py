"""Independent historical lobby truth; no input or newly captured images."""
from pathlib import Path

import pytest

from auto_game_unified.core.frame_geometry import require_render_frame
from auto_game_unified.core.matcher import load_template
from auto_game_unified.games.epic7.vision_calibration import LobbyCalibration

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


@pytest.fixture(scope="module")
def detector():
    return LobbyCalibration.load(ROOT / "games" / "epic7" / "templates")


@pytest.mark.parametrize("relative", (
    "epic7_navigation/lobby.png",
    "epic7_navigation/lobby_activity_updated_live_20261105_1909.png",
    "epic7_achievement_pc/lobby_pc_live_20261108.png",
    "epic7_navigation/lobby_animated_updated.png",
    "epic7_navigation/lobby_dark_portrait_live_20261121.png",
    "epic7_navigation/lobby_menu_items_missing_20261121.png",
))
def test_real_lobby_independent_anchors_support_one_geometry(detector, relative):
    screen = load_template(str(FIXTURES / relative))
    require_render_frame(screen)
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
    screen = load_template(str(FIXTURES / relative))
    require_render_frame(screen)
    assert detector.measure(screen, foreground_is_lobby=True) is None, relative


def test_hud_transfer_measures_the_third_control_only_after_calibration():
    from auto_game_unified.tools import vision_calibration_probe as probe

    results = probe.hud_transfer()
    assert {row["case"] for row in results} == {
        "battle_after_skip", "battle_scaled_ui", "battle_dark_effect", "non_battle",
    }
    rows = {row["case"]: row for row in results}
    # Keep this exact independent historical source experiment as a hard
    # acceptance gate. The separate native-source experiment below is not
    # permission to substitute an unrelated source or claim this one passed.
    assert all(row["rejection"] != "invalid_original_source" for row in rows.values()), (
        "待补可信的原始战斗HUD标定源（battle_auto_off_live_20260809.png）；"
        "这组真实标定及第三控件验证尚未完成"
    )
    assert rows["non_battle"]["profile"] is None
    assert rows["non_battle"]["candidate"] is None
    # The pause icon is not one of the two scale references. This tolerance
    # checks its visible location on the original recorded client frames.
    for case, center in (("battle_after_skip", (1862, 49)),
                         ("battle_scaled_ui", (1840, 61)), ("battle_dark_effect", (1840, 61))):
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

def test_pc_battle_hud_original_provenance():
    import hashlib
    import json

    import numpy as np
    from PIL import Image

    root = FIXTURES / "epic7_battle_hud_pc"
    records = json.loads((root / "original_provenance.json").read_text(encoding="utf-8"))
    assert {row["path"] for row in records} == {
        "battle_after_skip.png", "battle_dark_effect.png", "battle_scaled_ui.png",
    }
    for row in records:
        path = root / row["path"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == row["sha_after"]
        with Image.open(path) as image:
            frame = np.asarray(image.convert("RGB"))
        require_render_frame(frame)
        assert hashlib.sha256(frame.tobytes()).hexdigest() == row["pixel_sha"]
        assert row["removed_nonzero"] == 0



def test_independent_original_hud_source_calibrates_two_controls_and_holds_out_pause():
    from auto_game_unified.tools import vision_calibration_probe as probe

    rows = {row["case"]: row for row in probe.hud_transfer(probe.INDEPENDENT_HUD_SOURCE)}
    # Independently measured using unchanged original ROI, threshold and scale search.
    # This is a separate actual source; it does not replace the required source
    # in the other experiment nor claim a fresh continuous device session.
    expected = {
        "battle_after_skip": (1.0, (1863, 49), .97404152),
        "battle_scaled_ui": (.99, (1841, 61), .94058681),
        "battle_dark_effect": (.99, (1841, 61), .94142711),
    }
    for name, (profile_scale, center, score) in expected.items():
        row = rows[name]
        assert row["profile"]["anchor_count"] == 2
        assert row["profile"]["scale"] == profile_scale
        assert tuple(row["candidate"]["center"]) == center
        assert row["candidate"]["score"] == pytest.approx(score, abs=1e-5)
        assert row["candidate"]["scale"] == 1.0
        assert row["rejection"] is None
    assert rows["non_battle"]["profile"] is None
    assert rows["non_battle"]["candidate"] is None
