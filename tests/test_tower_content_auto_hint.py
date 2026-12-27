"""Validate Tower's readonly native auto-off hint, never dispatching it."""
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core import frame_geometry as geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import battle_controls, global_popups, tower
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games/epic7/templates"


def load(group, name):
    with Image.open(ROOT / "tests/fixtures" / group / (name + ".png")) as image:
        frame = np.array(image.convert("RGB"))
    geometry.require_render_frame(frame)
    return frame


@pytest.fixture(params=("pc", "emulator"))
def configured(request):
    root = resolve_template_dir(TEMPLATES, request.param)
    machine = tower.TowerStateMachine(root / "tower", initial_state=tower.TowerState.BATTLE)
    guard = global_popups.Epic7GlobalPopupGuard(
        global_popups.load_network_reconnect_templates(root / "global"),
    )
    with matching_backend(request.param):
        yield machine, guard


def dark():
    return load("epic7_tower", "battle_manual_auto_icon_dead_zone")


def paste(destination, source, region):
    x, y, width, height = region
    destination[y : y + height, x : x + width] = source[y : y + height, x : x + width]


def test_real_dark_manual_native_anchor_matches_production(configured):
    machine, guard = configured
    archive = dark()
    original = archive
    old = machine._locate(archive, "auto_off")
    assert old is not None
    hint = machine.inspect_content_auto_hint(original, foreground_guard=guard)
    assert hint == tower.TowerContentAutoHint((1689, 46), pytest.approx(old.score, abs=0.001))
    assert hint.score >= machine._THRESHOLDS["auto_off"]
    assert hint.content_point == old.center
    assert hint.foreground == "unverified"


def test_dark_hud_without_the_button_cannot_nominate_point(configured):
    machine, guard = configured
    archive = dark()
    x, y, width, height = machine._REGIONS["auto_off"]
    archive[y : y + height, x : x + width] = 0  # synthetic occluded button, not real run
    assert battle_controls.observe_battle_controls(archive) is battle_controls.BattleControls.TRANSITION
    assert machine._locate(archive, "auto_off") is None
    assert machine.inspect_content_auto_hint(archive, foreground_guard=guard) is None


def test_real_manual_layout_without_auto_off_and_real_auto_layout_cannot_nominate(configured):
    machine, guard = configured
    cases = (
        ("epic7_arena", "battle_manual_stuck_live_20260814", tower.TowerContentBattleEvidence.MANUAL_HUD),
        ("epic7_expedition", "battle_auto_already_on_live", tower.TowerContentBattleEvidence.AUTO_HUD),
    )
    for group, name, kind in cases:
        archive = load(group, name)
        render = archive
        # These captures exercise shared HUD evidence; they are not Tower frames.
        assert machine.observe_battle_content(render) is kind
        assert machine._locate(archive, "auto_off") is None
        assert machine.inspect_content_auto_hint(render, foreground_guard=guard) is None


def test_unimplemented_foreground_guard_policy_suppresses_candidate(configured):
    machine, guard = configured
    guard = global_popups.Epic7GlobalPopupGuard(
        replace(guard.templates, retry_button=machine.templates.auto_off),
    )
    original = dark()
    assert guard.inspect_original(original).reason == "whole-frame-retry-template"
    assert machine.inspect_content_auto_hint(original, foreground_guard=guard) is None


@pytest.mark.parametrize("name", ["battle_failed", "result", "card", "battle_guide"])
def test_foreground_wins_over_synthetic_hud(configured, name):
    machine, guard = configured
    archive = load("epic7_tower", name)
    for region in ((1400, 888, 520, 192), machine._REGIONS["auto_off"]):
        paste(archive, dark(), region)
    assert machine._locate(archive, "auto_off") is not None
    if name == "card":
        assert machine._locate(archive, "card_hint") is not None
        assert machine._locate(archive, "card_decide") is not None
    assert machine.inspect_content_auto_hint(archive, foreground_guard=guard) is None


def test_existing_network_overlay_vetoes_hint_on_same_frame(configured):
    machine, guard = configured
    archive = load("epic7_global", "network_reconnect")
    paste(archive, dark(), machine._REGIONS["auto_off"])
    original = archive
    assert machine._locate(archive, "auto_off") is not None
    assert guard.inspect_original(original).status == "confirmed"
    assert machine.inspect_content_auto_hint(original, foreground_guard=guard) is None


def test_wrong_phase_shape_and_ratio_never_nominate(configured):
    machine, guard = configured
    archive = dark()
    original = archive
    assert machine.inspect_content_auto_hint(original[:, :-20], foreground_guard=guard) is None
    assert machine.inspect_content_auto_hint(original[::2, ::2], foreground_guard=guard) is None
    machine.state = tower.TowerState.TEAM
    assert machine.inspect_content_auto_hint(original, foreground_guard=guard) is None


def test_original_tower_runner_handoff_prefers_settlement_and_never_toggles(configured):
    machine, _ = configured
    archive = dark()
    terminal = load("epic7_tower", "battle_failed")
    for region in ((1400, 888, 520, 192), machine._REGIONS["auto_off"]):
        paste(terminal, archive, region)
    frames = iter((archive, terminal, terminal))
    clicks = []
    runtime = tower.Runtime(lambda: next(frames), clicks.append)
    runner = tower.TowerRunner(machine, runtime, sleep=lambda _: None)
    runner._run_committed_battle(cycle=1)
    assert machine.state is tower.TowerState.CARD
    assert clicks == []
    assert next(frames, None) is None


def test_original_tower_runner_rejects_unconfirmed_input_channel(configured):
    machine, _ = configured
    archive = dark()
    terminal = load("epic7_tower", "battle_failed")
    # The current Runtime authorizes only after a valid current frame. This
    # explicit synthetic malformed capture is a channel-error case, not a
    # replacement for either genuine battle or result fixture.
    frames = iter((archive, archive[:, :-1], terminal, terminal))
    clicks = []
    runtime = tower.Runtime(lambda: next(frames), clicks.append)
    runner = tower.TowerRunner(machine, runtime, sleep=lambda _: None)
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
    with pytest.raises(SceneEvidenceUnconfirmed, match="原图取图通道收到不兼容画面"):
        runner._run_committed_battle(cycle=1)
    # A rejected capture also revokes authorization based on the prior frame.
    with pytest.raises(SceneEvidenceUnconfirmed, match="尚未取得本次通道有效画面"):
        runtime.click((1689, 46), "enable-auto-battle")
    assert clicks == []
