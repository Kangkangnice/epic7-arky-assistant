"""Archived Tower battle detection on the explicit original-frame shadow path."""
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.tests.fixture_images import ARCHIVED_BATTLE_CONTROLS
from auto_game_unified.tests import legacy_frame_archive
from auto_game_unified.core import frame_geometry as geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import battle_controls, tower
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = tower.TowerContentBattleEvidence


def read_archive(group, name):
    with Image.open(ROOT / "tests/fixtures" / group / (name + ".png")) as image:
        old = np.array(image.convert("RGB"))
    if old.shape[:2] == (geometry.RENDER_SIZE[1], geometry.RENDER_SIZE[0]):
        return legacy_frame_archive.embed_render_frame(old)
    assert not old[:geometry.LEGACY_TOP].any()
    assert not old[:, geometry.RENDER_SIZE[0]:].any()
    return old


def read_tower(name):
    return read_archive("epic7_tower", name)


@pytest.fixture(params=("emulator", "pc"))
def machine(request):
    with matching_backend(request.param):
        yield tower.TowerStateMachine(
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
    for x, y, w, h in (ARCHIVED_BATTLE_CONTROLS, machine._REGIONS["auto_off"]):
        frame[y : y + h, x : x + w] = donor[y : y + h, x : x + w]
    assert machine._locate(frame, "auto_off") is not None
    assert battle_controls.observe_battle_controls(frame) is battle_controls.BattleControls.MANUAL_CONTROLS
    assert machine.observe_battle(frame, None).result_visible
    assert machine.observe_battle_content(geometry.render_view(frame)) is EVIDENCE.FAILED


def test_raw_validity_reads_the_same_physical_rows_as_legacy(machine, monkeypatch):
    render = np.zeros((1080, 1920, 3), dtype=np.uint8)
    render[10:32] = 255
    assert not tower.valid_game_frame(render)
    assert tower.valid_game_frame(legacy_frame_archive.embed_render_frame(render))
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


@pytest.mark.parametrize(
    "group,name",
    (
        ("epic7_tower", "battle_manual_auto_icon_dead_zone"),
        ("epic7_tower", "battle_failed"),
        ("epic7_tower", "result"),
        ("epic7_tower", "card"),
        ("epic7_tower", "team"),
        ("epic7_expedition", "battle_auto_already_on_live"),
    ),
)
def test_default_tower_supervisor_reads_exact_bounded_anchor_evidence(machine, group, name, monkeypatch):
    from auto_game_unified.core.recognition_trace import note_frame, recognition_scope

    frame = read_archive(group, name)
    actual_view = geometry.canonical_render_view
    with monkeypatch.context() as scoped:
        scoped.setattr(geometry, "canonical_render_view", lambda _: None)
        with recognition_scope() as previous_trace:
            note_frame(frame)
            previous = machine.observe_battle(frame, frame)

    def forbid(*_args, **_kwargs):
        pytest.fail("default supervisor must not reconstruct a full frame or use the old anchor reader")

    original_native_match = machine._content_battle_match
    names = []

    def bounded(render, name, *, legacy_source=None):
        names.append(name)
        assert legacy_source is frame
        assert np.shares_memory(render, actual_view(frame))
        return original_native_match(render, name, legacy_source=legacy_source)

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid)
    monkeypatch.setattr(machine, "_locate", forbid)
    monkeypatch.setattr(machine, "_content_battle_match", bounded)
    with recognition_scope() as migrated_trace:
        note_frame(frame)
        migrated = machine.observe_battle(frame, frame)
    assert names and names[0] == "auto_off"
    assert migrated == previous
    assert list(migrated_trace.events) == list(previous_trace.events)


def test_default_supervisor_never_toggles_when_failure_overlaps_dark_manual_hud(machine):
    from auto_game_unified.core.battle_supervisor import BattleConfig, BattleOutcome, BattleSupervisor
    from auto_game_unified.core.recovery import RecoveryGate
    from auto_game_unified.core.runtime import Runtime

    manual = read_tower("battle_manual_auto_icon_dead_zone")
    conflict = read_tower("battle_failed")
    for x, y, w, h in (ARCHIVED_BATTLE_CONTROLS, machine._REGIONS["auto_off"]):
        conflict[y:y + h, x:x + w] = manual[y:y + h, x:x + w]
    frames = iter((manual, conflict, conflict.copy()))
    clicks = []
    runtime = Runtime(lambda: next(frames), clicks.append, emit=lambda _: None)
    gate = RecoveryGate()
    supervisor = BattleSupervisor(
        runtime, gate, BattleConfig(mode="tower"), now=lambda: 1., sleep=lambda _: None,
    )
    assert supervisor.run(machine.observe_battle, cycle=1) is BattleOutcome.RESULT_REACHED
    assert not gate.locked
    assert not clicks



@pytest.mark.parametrize(("name", "expected"), (
    ("battle_guide", "confirm-battle-guide"),
    ("hero_restore", "restore-heroes"),
    ("team", "battle-start"),
))
def test_original_tower_team_actions_preserve_overlay_priority(machine, name, expected):
    tower_type = type(machine)
    legacy = tower_type(machine.templates, initial_state=tower.TowerState.TEAM)
    native = tower_type(
        machine.templates, initial_state=tower.TowerState.TEAM, content_pixels=True,
    )
    frame = read_tower(name)
    original = geometry.render_view(frame)
    action = native.next_action(original)
    expected_legacy = legacy.next_action(frame)
    assert action == (
        None if expected_legacy is None else replace(
            expected_legacy,
            point=geometry.to_render_point(expected_legacy.point),
            content_pixels=True,
        )
    )
    assert action is not None and action.name == expected
    if name != "team":
        start = legacy.next_action(read_tower("team"))
        assert start is not None
        assert not native.action_source_visible(original, start)


def test_original_tower_stamina_requires_three_atoms_and_preserves_no_purchase_budget(machine):
    from auto_game_unified.games.epic7.stamina import StaminaBudget

    # This archive predates blank shell margins; the three modal ROIs are all interior.
    path = ROOT / "tests/fixtures/epic7_story/stamina_popup_live_20260809.png"
    with Image.open(path) as image:
        old = np.array(image.convert("RGB"))
    original = geometry.render_view(old)
    legacy = type(machine)(machine.templates, initial_state=tower.TowerState.TEAM)
    native = type(machine)(
        machine.templates, initial_state=tower.TowerState.TEAM, content_pixels=True,
    )
    assert native._stamina_shortage(original) == legacy._stamina_shortage(old) is True
    expected_legacy = legacy.next_action(old)
    assert native.next_action(original) == (
        None if expected_legacy is None else replace(
            expected_legacy,
            point=geometry.to_render_point(expected_legacy.point),
            content_pixels=True,
        )
    )
    native.stamina_budget = StaminaBudget(enabled=False)
    with pytest.raises(tower.StaminaShortage):
        native.next_action(original)
    assert native.stamina_budget.used == 0
    assert not native._stamina_purchase_pending


def test_original_tower_candidate_authorizes_only_corroborated_dark_manual_frame(machine):
    import cv2

    native = type(machine)(
        machine.templates, initial_state=tower.TowerState.BATTLE, content_pixels=True,
    )
    archived = read_tower("battle_manual_auto_icon_dead_zone")
    raw = geometry.render_view(archived)
    assert not battle_controls.battle_scene_visible_content(raw)
    assert native._battle_visible(raw)
    observation = native._observe_original_battle(raw, None)
    assert observation.content_pixels and observation.auto_point == (1689, 46)
    assert native.next_action(raw) is None  # Supervisor owns auto toggle.

    x, y, w, h = native._REGIONS["auto_off"]
    region = archived[y:y + h, x:x + w]
    region[:] = cv2.GaussianBlur(region, (31, 31), 0)
    raw = geometry.render_view(archived)
    assert native._observe_original_battle(raw, None).auto_point is None
