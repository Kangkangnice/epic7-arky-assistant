"""Tower battle detection on original game pixels."""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core import frame_geometry as geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import battle_controls, tower
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = tower.TowerContentBattleEvidence
CONTROL_REGION = (1400, 888, 520, 192)


def read_archive(group, name):
    with Image.open(ROOT / "tests/fixtures" / group / (name + ".png")) as image:
        old = np.array(image.convert("RGB"))
    geometry.require_render_frame(old)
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
    assert machine.observe_battle_content(old) is expected
    assert machine.state is tower.TowerState.BATTLE
    assert machine.completed_cycles == 0


def test_real_auto_layout_from_cross_route_capture_is_just_hud_evidence(machine):
    frame = read_archive("epic7_expedition", "battle_auto_already_on_live")
    assert machine.observe_battle_content(frame) is EVIDENCE.AUTO_HUD
    assert machine.completed_cycles == 0


def test_result_has_priority_over_both_manual_cues(machine):
    # Synthetic conflict, not a claim about the ordering of real captures.
    frame = read_tower("battle_failed")
    donor = read_tower("battle_manual_auto_icon_dead_zone")
    for x, y, w, h in (CONTROL_REGION, machine._REGIONS["auto_off"]):
        frame[y : y + h, x : x + w] = donor[y : y + h, x : x + w]
    assert machine._locate(frame, "auto_off") is not None
    assert machine._locate(frame, "auto_off") is not None
    assert machine.observe_battle(frame, None).auto_point is None
    assert machine.observe_battle(frame, None).result_visible
    assert machine.observe_battle_content(frame) is EVIDENCE.FAILED


def test_raw_validity_checks_physical_top_rows(machine, monkeypatch):
    render = np.zeros((1080, 1920, 3), dtype=np.uint8)
    render[10:32] = 255
    assert tower.valid_game_frame_content(render)
    monkeypatch.setattr(machine, "_content_battle_anchor", lambda frame, name: name == "battle_failed")
    assert machine.observe_battle_content(render) is EVIDENCE.FAILED


def test_raw_shadow_does_not_identify_entry_or_treat_invalid_input_as_exit(machine):
    frame = read_tower("battle_manual_auto_icon_dead_zone")
    machine.state = tower.TowerState.TEAM
    assert machine.observe_battle_content(frame) is EVIDENCE.INCONCLUSIVE

    machine.state = tower.TowerState.BATTLE
    assert machine.observe_battle_content(frame[:, :-1]) is EVIDENCE.INCONCLUSIVE
    assert machine.observe_battle_content(
        np.zeros_like(frame)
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
    with recognition_scope() as baseline_trace:
        note_frame(frame)
        baseline = machine.observe_battle(frame, frame)

    def forbid(*_args, **_kwargs):
        pytest.fail("production supervisor must not reconstruct or crop a compatibility canvas")

    original_match = machine._content_battle_match
    names = []

    def bounded(render, name):
        names.append(name)
        assert render is frame
        return original_match(render, name)

    monkeypatch.setattr(geometry, "canonical_render_view", forbid)
    monkeypatch.setattr(geometry, "render_view", forbid)
    monkeypatch.setattr(machine, "_content_battle_match", bounded)
    with recognition_scope() as trace:
        note_frame(frame)
        observed = machine.observe_battle(frame, frame)
    assert names and names[0] == "battle_failed"
    assert observed == baseline
    assert list(trace.events) == list(baseline_trace.events)


def test_default_supervisor_never_toggles_when_failure_overlaps_dark_manual_hud(machine):
    from auto_game_unified.core.battle_supervisor import BattleConfig, BattleOutcome, BattleSupervisor
    from auto_game_unified.core.recovery import RecoveryGate
    from auto_game_unified.core.runtime import Runtime

    manual = read_tower("battle_manual_auto_icon_dead_zone")
    conflict = read_tower("battle_failed")
    for x, y, w, h in (CONTROL_REGION, machine._REGIONS["auto_off"]):
        conflict[y:y + h, x:x + w] = manual[y:y + h, x:x + w]
    frames = iter((manual, conflict, conflict.copy()))
    clicks = []
    runtime = Runtime(lambda: next(frames), clicks.append, emit=lambda _: None, raw_landscape_capture=True, landscape_input_is_content=True)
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
    native = type(machine)(machine.templates, initial_state=tower.TowerState.TEAM)
    original = read_tower(name)
    action = native.next_action(original)
    assert action is not None and action.name == expected and action.content_pixels
    assert action.point == {
        "battle_guide": (1122, 742),
        "hero_restore": (1130, 836),
        "team": (1726, 988),
    }[name]
    if name != "team":
        start = native.next_action(read_tower("team"))
        assert start is not None
        assert not native.action_source_visible(original, start)


def test_original_tower_stamina_requires_three_atoms_and_preserves_no_purchase_budget(machine):
    from auto_game_unified.games.epic7.stamina import StaminaBudget

    # This archive predates blank shell margins; the three modal ROIs are all interior.
    path = ROOT / "tests/fixtures/epic7_story/stamina_popup_live_20260809.png"
    with Image.open(path) as image:
        old = np.array(image.convert("RGB"))
    original = geometry.render_view(old)
    native = type(machine)(machine.templates, initial_state=tower.TowerState.TEAM)
    assert native._stamina_shortage(original)
    action = native.next_action(original)
    assert action is not None and action.name == "stamina-material" and action.content_pixels
    assert action.point == native._find_stamina(original, "stamina_material").center
    native.stamina_budget = StaminaBudget(enabled=False)
    with pytest.raises(tower.StaminaShortage):
        native.next_action(original)
    assert native.stamina_budget.used == 0
    assert not native._stamina_purchase_pending


def test_original_tower_candidate_authorizes_only_corroborated_dark_manual_frame(machine):
    import cv2

    native = type(machine)(
        machine.templates, initial_state=tower.TowerState.BATTLE,
    )
    archived = read_tower("battle_manual_auto_icon_dead_zone")
    raw = archived
    assert not battle_controls.battle_scene_visible_content(raw)
    assert native._battle_visible(raw)
    observation = native.observe_battle(raw, None)
    assert observation.content_pixels and observation.auto_point == (1689, 46)
    assert native.next_action(raw) is None  # Supervisor owns auto toggle.

    x, y, w, h = native._REGIONS["auto_off"]
    region = archived[y:y + h, x:x + w]
    region[:] = cv2.GaussianBlur(region, (31, 31), 0)
    raw = archived
    assert native.observe_battle(raw, None).auto_point is None
