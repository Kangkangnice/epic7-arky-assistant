"""Controlled ordering of real archived frames; not a live Tower recording."""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core import frame_geometry
from auto_game_unified.games.epic7 import tower
from auto_game_unified.tools.tower_battle_plan_replay import replay_tower_battle_plan

FIXTURES = Path(__file__).resolve().parent / "fixtures/epic7_tower"
DARK = "battle_manual_auto_icon_dead_zone"


def load(name):
    with Image.open(FIXTURES / f"{name}.png") as image:
        frame = np.array(image.convert("RGB"))
    frame_geometry.require_render_frame(frame)
    return frame


def verify_recovery_held(report):
    assert report["dispatch"] == "forbidden"
    assert not report["continuous_capture"]
    assert not report["retirement_ready"]
    assert report["battle_lock_released"]
    assert report["frames"]
    assert all(frame["battle_locked"] for frame in report["frames"])
    assert all(frame["unknown_recovery"] == "skipped" for frame in report["frames"])
    assert all(frame["spectator_recovery"] == "skipped" for frame in report["frames"])
    assert all(plan["battle_locked"] for plan in report["planned_clicks"])
    assert all(plan["action"] == "enable-auto-battle" for plan in report["planned_clicks"])


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_corroborated_manual_plan_uses_original_point(backend):
    dark, result = load(DARK), load("result")
    report = replay_tower_battle_plan(((0, dark), (1, dark), (2, result), (3, result)), backend=backend)
    verify_recovery_held(report)
    assert report["outcome"] == "result_reached"
    assert [(p["frame_index"], p["content_point"]) for p in report["planned_clicks"]] == [(1, (1689, 46))]



@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_first_terminal_freezes_background_hud_before_stable_confirmation(backend):
    dark = load(DARK)
    terminal = load("battle_failed")
    # Deliberate conflict: independent FAILED anchor and both manual HUD cues on the same frame.
    for x, y, w, h in ((1400, 888, 520, 192), tower.TowerStateMachine._REGIONS["auto_off"]):
        terminal[y : y + h, x : x + w] = dark[y : y + h, x : x + w]
    report = replay_tower_battle_plan(((0, dark), (1, terminal), (2, terminal)), backend=backend)
    verify_recovery_held(report)
    assert report["outcome"] == "result_reached"
    assert report["frames"][1]["result_visible"]
    assert report["frames"][1]["auto_state"] == "unknown"
    assert not report["frames"][1]["has_auto_point"]
    assert not report["planned_clicks"]


def test_repeated_unrecognized_frame_times_out_without_recovery():
    unknown = load("floor_list")
    report = replay_tower_battle_plan(((0, unknown), (1, unknown), (46, unknown)), backend="pc")
    verify_recovery_held(report)
    assert report["outcome"] == "battle_unrecognized"
    assert not report["planned_clicks"]


def test_one_known_terminal_frame_is_not_a_confirmed_result():
    report = replay_tower_battle_plan(((0, load("card")),), backend="emulator")
    verify_recovery_held(report)
    assert report["outcome"] == "fixture_sequence_exhausted"
    assert report["frames"][0]["result_visible"]
    assert not report["planned_clicks"]
