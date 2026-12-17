"""Archived Tower battle detection on the explicit original-frame shadow path."""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core import frame_geometry as geometry
from auto_game_unified.games.epic7 import battle_controls, tower
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = tower.TowerContentBattleEvidence


def read_archive(group, name):
    with Image.open(ROOT / "tests/fixtures" / group / (name + ".png")) as image:
        old = np.array(image.convert("RGB"))
    assert not old[:geometry.LEGACY_TOP].any()
    assert not old[:, geometry.RENDER_SIZE[0]:].any()
    return old


def read_tower(name):
    return read_archive("epic7_tower", name)


@pytest.fixture(params=("emulator", "pc"))
def machine(request):
    return tower.TowerStateMachine(
        resolve_template_dir(ROOT / "games/epic7/templates/tower", request.param),
        initial_state=tower.TowerState.BATTLE,
    )


@pytest.mark.parametrize(
    ("name", "expected"),
    (
        ("battle_manual_auto_icon_dead_zone", EVIDENCE.MANUAL_HUD),
        ("battle_failed", EVIDENCE.FAILED),
        ("result", EVIDENCE.CLEAR),
        ("card", EVIDENCE.CARD),
        ("floor_list", EVIDENCE.INCONCLUSIVE),
        ("team", EVIDENCE.INCONCLUSIVE),
    ),
)
def test_tower_archives_on_raw_shadow(machine, name, expected):
    old = read_tower(name)
    assert machine.observe_battle_content(geometry.render_view(old)) is expected
    assert machine.state is tower.TowerState.BATTLE
    assert machine.completed_cycles == 0
    assert not machine.auto_click_attempted


def test_real_auto_layout_from_cross_route_capture_is_just_hud_evidence(machine):
    frame = read_archive("epic7_expedition", "battle_auto_already_on_live")
    assert machine.observe_battle_content(geometry.render_view(frame)) is EVIDENCE.AUTO_HUD
    assert machine.completed_cycles == 0


def test_result_has_priority_over_both_manual_cues(machine):
    # Synthetic conflict, not a claim about the ordering of real captures.
    frame = read_tower("battle_failed")
    donor = read_tower("battle_manual_auto_icon_dead_zone")
    for x, y, w, h in (battle_controls._CONTROL_ROI, machine._REGIONS["auto_off"]):
        frame[y : y + h, x : x + w] = donor[y : y + h, x : x + w]
    assert machine._locate(frame, "auto_off") is not None
    assert battle_controls.observe_battle_controls(frame) is battle_controls.BattleControls.MANUAL_CONTROLS
    assert machine.observe_battle(frame, None).result_visible
    assert machine.observe_battle_content(geometry.render_view(frame)) is EVIDENCE.FAILED


def test_raw_validity_reads_the_same_physical_rows_as_legacy(machine, monkeypatch):
    render = np.zeros((1080, 1920, 3), dtype=np.uint8)
    render[10:32] = 255
    assert not tower.valid_game_frame(render)
    assert tower.valid_game_frame(geometry.embed_render_frame(render))
    monkeypatch.setattr(machine, "_content_battle_anchor", lambda frame, name: name == "battle_failed")
    assert machine.observe_battle_content(render) is EVIDENCE.FAILED


def test_raw_shadow_does_not_identify_entry_or_treat_invalid_input_as_exit(machine):
    frame = read_tower("battle_manual_auto_icon_dead_zone")
    machine.state = tower.TowerState.TEAM
    assert machine.observe_battle_content(geometry.render_view(frame)) is EVIDENCE.INCONCLUSIVE

    machine.state = tower.TowerState.BATTLE
    assert machine.observe_battle_content(frame) is EVIDENCE.INCONCLUSIVE
    assert machine.observe_battle_content(
        np.zeros_like(geometry.render_view(frame))
    ) is EVIDENCE.INCONCLUSIVE
