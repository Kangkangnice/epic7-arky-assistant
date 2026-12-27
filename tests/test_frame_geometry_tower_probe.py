"""Archived-frame reports for the read-only #171 Tower probe."""
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.games.epic7 import tower
from auto_game_unified.tools.frame_geometry_check import inspect_native_tower_battle, main

FIXTURES = Path(__file__).resolve().parent / "fixtures/epic7_tower"
DARK = "battle_manual_auto_icon_dead_zone"


def load(name):
    with Image.open(FIXTURES / f"{name}.png") as image:
        return np.array(image.convert("RGB"))


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(
    ("name", "native_evidence"),
    [
        (DARK, "manual_hud"),
        ("battle_failed", "failed"),
        ("result", "clear"),
        ("card", "card"),
        ("floor_list", "inconclusive"),
        ("team", "inconclusive"),
    ],
)
def test_original_tower_frame_runs_production_observer(backend, name, native_evidence):
    report = inspect_native_tower_battle(load(name), backend=backend)
    assert report["status"] == "original_observation"
    assert report["native"]["evidence"] == native_evidence
    assert report["native"]["terminal"] is (native_evidence in ("failed", "clear", "card"))
    assert report["observations"] == 1
    assert not report["has_adjacent_capture"] and not report["retirement_ready"]
    assert report["native"]["auto_point_content"] == ((1689, 46) if name == DARK else None)
    assert report["native"]["allowed_action"] is None
    assert report["recovery"] == {
        "unknown_while_battle_locked": "skipped",
        "spectator_while_battle_locked": "skipped",
        "dispatch": "forbidden",
    }


def test_terminal_precedence_in_report_when_fixture_has_conflicting_hud():
    # Synthetic counterexample: FAILED and both dark-manual HUD regions coexist.
    frame = load("battle_failed")
    donor = load(DARK)
    for x, y, w, h in ((1400, 888, 520, 192), tower.TowerStateMachine._REGIONS["auto_off"]):
        frame[y : y + h, x : x + w] = donor[y : y + h, x : x + w]
    report = inspect_native_tower_battle(frame, backend="emulator")
    assert report["native"]["terminal"]
    assert report["native"]["auto_state"] == "unknown"
    assert report["native"]["auto_point_content"] is None
    assert report["native"]["evidence"] == "failed"
    assert report["recovery"]["spectator_while_battle_locked"] == "skipped"


def test_wrong_original_size_is_rejected():
    frame = load(DARK)
    frame = frame[:, :-1]
    report = inspect_native_tower_battle(frame, backend="pc")
    assert report["status"] == "invalid_original_frame"
    assert not report["retirement_ready"]
    assert "dispatch" not in report or report["dispatch"] == "forbidden"


def test_cli_archived_raw_png_reports_native_only_and_refuses_live(tmp_path, capsys):
    path = tmp_path / "tower_content.png"
    Image.fromarray(load(DARK)).save(path)
    assert main(["--fixture", str(path), "--native-tower-battle", "--fixture-backend", "emulator"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert "dispatch" not in report or report["dispatch"] == "forbidden"
    assert report["input_domain"] == "content_fixture"
    assert report["native"]["evidence"] == "manual_hud"
    with pytest.raises(SystemExit, match="2"):
        main(["--native-tower-battle", "--backend", "pc"])
