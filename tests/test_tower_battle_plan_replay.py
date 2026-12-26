"""Controlled ordering of real archived frames; not a live Tower recording."""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.tests.fixture_images import ARCHIVED_BATTLE_CONTROLS
from auto_game_unified.games.epic7 import tower
from auto_game_unified.tools.tower_battle_plan_replay import compare_tower_battle_plans

FIXTURES = Path(__file__).resolve().parent / "fixtures/epic7_tower"
DARK = "battle_manual_auto_icon_dead_zone"


def load(name):
    with Image.open(FIXTURES / f"{name}.png") as image:
        return np.array(image.convert("RGB"))


def verify_recovery_held(report):
    assert report["dispatch"] == "forbidden"
    assert not report["continuous_capture"]
    assert not report["retirement_ready"]
    for branch in (report["legacy"], report["original_observer_shadow"]):
        assert branch["battle_lock_released"]
        assert branch["frames"]
        assert all(frame["battle_locked"] for frame in branch["frames"])
        assert all(frame["unknown_recovery"] == "skipped" for frame in branch["frames"])
        assert all(frame["spectator_recovery"] == "skipped" for frame in branch["frames"])
        assert all(plan["battle_locked"] for plan in branch["planned_clicks"])
        assert all(plan["action"] == "enable-auto-battle" for plan in branch["planned_clicks"])


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_manual_plan_is_missing_only_from_coordinate_free_shadow(backend):
    dark, result = load(DARK), load("result")
    report = compare_tower_battle_plans(((0, dark), (1, dark), (2, result), (3, result)), backend=backend)
    verify_recovery_held(report)
    old, new = report["legacy"], report["original_observer_shadow"]
    assert old["outcome"] == new["outcome"] == "result_reached"
    assert [(p["frame_index"], p["content_point"]) for p in old["planned_clicks"]] == [(1, (1689, 46))]
    assert not new["planned_clicks"]
    assert not report["same_action_plan"]


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_first_terminal_freezes_background_hud_before_stable_confirmation(backend):
    dark = load(DARK)
    terminal = load("battle_failed")
    # Deliberate conflict: independent FAILED anchor and both manual HUD cues on the same frame.
    for x, y, w, h in (ARCHIVED_BATTLE_CONTROLS, tower.TowerStateMachine._REGIONS["auto_off"]):
        terminal[y : y + h, x : x + w] = dark[y : y + h, x : x + w]
    report = compare_tower_battle_plans(((0, dark), (1, terminal), (2, terminal)), backend=backend)
    verify_recovery_held(report)
    old, new = report["legacy"], report["original_observer_shadow"]
    assert old["outcome"] == new["outcome"] == "result_reached"
    assert old["frames"][1]["result_visible"] and old["frames"][1]["has_auto_point"]
    # First terminal evidence must suppress background input even before the
    # stable second observation confirms the result.
    assert not old["planned_clicks"]
    assert new["frames"][1]["result_visible"] and new["frames"][1]["auto_state"] == "unknown"
    assert not new["planned_clicks"]


def test_repeated_unrecognized_frame_times_out_without_recovery():
    unknown = load("floor_list")
    report = compare_tower_battle_plans(((0, unknown), (1, unknown), (46, unknown)), backend="pc")
    verify_recovery_held(report)
    old, new = report["legacy"], report["original_observer_shadow"]
    assert old["outcome"] == new["outcome"] == "battle_unrecognized"
    assert report["same_action_plan"]
    assert not old["planned_clicks"] and not new["planned_clicks"]


def test_one_known_terminal_frame_is_not_a_confirmed_result():
    report = compare_tower_battle_plans(((0, load("card")),), backend="emulator")
    verify_recovery_held(report)
    old, new = report["legacy"], report["original_observer_shadow"]
    assert old["outcome"] == new["outcome"] == "fixture_sequence_exhausted"
    assert old["frames"][0]["result_visible"] and new["frames"][0]["result_visible"]
    assert not old["planned_clicks"] and not new["planned_clicks"]
