"""Archived-frame reports for the read-only #171 Tower probe."""
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.tests.fixture_images import ARCHIVED_BATTLE_CONTROLS
from auto_game_unified.core import frame_geometry as geometry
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
def test_existing_tower_archive_uses_both_production_match_profiles(backend, name, native_evidence):
    report = inspect_native_tower_battle(load(name), backend=backend)
    assert report["status"] == "same_tower_frame_evidence"
    assert report["native"]["evidence"] == native_evidence
    assert report["legacy"]["result_visible"] == report["native"]["terminal"]
    assert report["legacy_reference"] == "recorded"
    assert report["observations"] == 1
    assert not report["has_adjacent_capture"] and not report["retirement_ready"]
    assert report["native"]["auto_point_and_next_action"] == "not_observed"
    assert report["recovery"] == {
        "legacy_unknown_while_battle_locked": "skipped",
        "legacy_spectator_while_battle_locked": "skipped",
        "native_unknown_while_battle_locked": "skipped",
        "native_spectator": "not_connected",
        "dispatch": "forbidden",
    }


def test_terminal_precedence_in_report_when_fixture_has_conflicting_hud():
    # Synthetic counterexample: FAILED and both dark-manual HUD regions coexist.
    frame = load("battle_failed")
    donor = load(DARK)
    for x, y, w, h in (ARCHIVED_BATTLE_CONTROLS, tower.TowerStateMachine._REGIONS["auto_off"]):
        frame[y : y + h, x : x + w] = donor[y : y + h, x : x + w]
    report = inspect_native_tower_battle(frame, backend="emulator")
    assert report["legacy"]["battle_visible"]
    assert report["legacy"]["auto_state"] == "manual"
    assert report["legacy"]["phase"] == report["native"]["phase"] == "result"
    assert report["native"]["evidence"] == "failed"
    assert report["recovery"]["legacy_spectator_while_battle_locked"] == "skipped"


def test_unsupported_historical_padding_is_not_rebuilt_as_evidence():
    frame = load(DARK)
    frame[0, 0] = (255, 255, 255)
    report = inspect_native_tower_battle(frame, backend="pc")
    assert report["status"] == "incompatible_historical_padding"
    assert not report["retirement_ready"]
    assert "legacy" not in report


def test_cli_archived_raw_png_reports_native_only_and_refuses_live(tmp_path, capsys):
    path = tmp_path / "tower_content.png"
    Image.fromarray(geometry.render_view(load(DARK))).save(path)
    assert main(["--fixture", str(path), "--native-tower-battle", "--fixture-backend", "emulator"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["legacy_reference"] is None
    assert "legacy" not in report
    assert report["input_domain"] == "content_fixture"
    assert report["native"]["evidence"] == "manual_hud"
    with pytest.raises(SystemExit, match="2"):
        main(["--native-tower-battle", "--backend", "pc"])
