"""Shared modal title recovery on actual native PC and national-client frames."""
from pathlib import Path

import pytest

from auto_game_unified.core.matcher import (
    configure_overseas_text,
    find_best_template,
    load_template,
    matching_backend,
    overseas_text_scope,
)
from auto_game_unified.core.runtime import StaminaExhausted
from auto_game_unified.games.epic7.evidence.diagnostics import inspect_profile
from auto_game_unified.games.epic7.stamina import STAMINA_REGIONS, StaminaBudget
from auto_game_unified.games.epic7.tower import TowerState, TowerStateMachine
from auto_game_unified.games.epic7.world_boss import WorldBossStateMachine

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games/epic7/templates"


def screen(relative):
    return load_template(str(ROOT / "tests/fixtures" / relative))


@pytest.mark.parametrize("backend,foreign", [("pc", False), ("emulator", True)])
@pytest.mark.parametrize("fixture", [
    "epic7_tower_pc/stamina_shortage_pc_20261104.png",
    "epic7_story/stamina_popup_pc_live_20261101.png",
])
def test_shared_stamina_modal_gates_the_existing_transaction(backend, foreign, fixture):
    # The second shared consumer is exercised on the same actual in-game modal,
    # not represented as a separate World Boss PC capture.
    frame = screen(fixture)
    with matching_backend(backend), overseas_text_scope():
        configure_overseas_text(foreign)
        tower = TowerStateMachine(TEMPLATES / "tower", initial_state=TowerState.TEAM)
        boss = WorldBossStateMachine(TEMPLATES / "world_boss")
        for machine, locate in ((tower, tower._find_stamina), (boss, boss._locate)):
            raw = find_best_template(frame, machine.templates.stamina_popup,
                                     STAMINA_REGIONS["stamina_popup"], (1920, 1080))
            assert raw.score < .80
            hit = locate(frame, "stamina_popup")
            assert hit is not None and hit.score >= .80
            assert hit.center == (979, 242)
            for key in ("stamina_material", "stamina_confirm"):
                old = find_best_template(frame, getattr(machine.templates, key),
                                         STAMINA_REGIONS[key], (1920, 1080))
                assert old.score >= .80
                assert locate(frame, key) == old
            machine.stamina_budget = StaminaBudget(enabled=False)
            with pytest.raises(StaminaExhausted):
                machine._handle_stamina(frame)
            if machine is tower:
                with pytest.raises(StaminaExhausted):
                    tower.next_action(frame)
                prepare = screen("epic7_tower_pc/prepare_pc_live_20261103.png")
                start = tower.next_action(prepare)
                assert start.name == "battle-start"
                assert not tower.action_source_visible(frame, start)
            assert machine.stamina_budget.used == machine.stamina_replenished == 0
            machine.stamina_budget = StaminaBudget(enabled=True, limit=1)
            action = machine._handle_stamina(frame)
            assert action.name in ("stamina-material", "stamina_material")
            assert action.point == locate(frame, "stamina_material").center
            assert machine.stamina_budget.used == 0
            machine._stamina_material_clicked = True
            action = machine._handle_stamina(frame)
            assert action.name in ("stamina-confirm", "stamina_confirm")
            assert action.point == locate(frame, "stamina_confirm").center
            assert machine.stamina_budget.used == 0


@pytest.mark.parametrize("backend,foreign", [("pc", False), ("emulator", True)])
def test_shared_battle_guide_vetoes_tower_underlying_page(backend, foreign):
    frame = screen("epic7_story/battle_guide_warning_pc_live_20261107.png")
    with matching_backend(backend), overseas_text_scope():
        configure_overseas_text(foreign)
        tower = TowerStateMachine(TEMPLATES / "tower", initial_state=TowerState.TEAM)
        raw = find_best_template(frame, tower.templates.battle_guide_title,
                                 tower._REGIONS["battle_guide_title"], (1920, 1080))
        assert raw.score < .88
        hit = tower._locate(frame, "battle_guide_title")
        assert hit is not None and hit.score >= .88
        assert hit.center == (966, 293)
        assert tower._content_battle_match(frame, "battle_guide_title") == hit
        assert tower._overlay_kind(frame) == "battle-guide"
        prepare = screen("epic7_tower_pc/prepare_pc_live_20261103.png")
        action = tower.next_action(prepare)
        assert action.name == "battle-start"
        assert not tower.action_source_visible(frame, action)
        assert tower._locate(prepare, "battle_guide_title") is None
        assert tower._find_stamina(frame, "stamina_popup") is None


def test_national_defaults_and_real_negative_frames_remain_raw():
    with matching_backend("emulator"), overseas_text_scope():
        configure_overseas_text(False)
        tower = TowerStateMachine(TEMPLATES / "tower")
        boss = WorldBossStateMachine(TEMPLATES / "world_boss")
        for relative in (
            "epic7_story/stamina_popup_live_20260809.png",
            "epic7_world_boss/stamina_popup.png",
            "epic7_tower_pc/stamina_shortage_pc_20261104.png",
            "epic7_story/battle_guide_warning_pc_live_20261107.png",
            "epic7_tower_pc/prepare_pc_live_20261103.png",
        ):
            frame = screen(relative)
            for machine, locate in ((tower, tower._find_stamina), (boss, boss._locate)):
                raw = find_best_template(frame, machine.templates.stamina_popup,
                                         STAMINA_REGIONS["stamina_popup"], (1920, 1080))
                assert locate(frame, "stamina_popup") == (raw if raw.score >= .80 else None)
        for relative in ("epic7_tower/battle_guide.png",
                         "epic7_story/battle_guide_warning_pc_live_20261107.png"):
            frame = screen(relative)
            raw = find_best_template(frame, tower.templates.battle_guide_title,
                                     tower._REGIONS["battle_guide_title"], (1920, 1080))
            assert tower._locate(frame, "battle_guide_title") == (raw if raw.score >= .88 else None)


def test_diagnostics_report_the_same_native_position_as_the_runtime():
    with matching_backend("pc"), overseas_text_scope():
        tower = TowerStateMachine(TEMPLATES / "tower")
        boss = WorldBossStateMachine(TEMPLATES / "world_boss")
        for machine, name, relative, directory in (
            (tower, "battle_guide_title", "epic7_story/battle_guide_warning_pc_live_20261107.png", "tower"),
            (boss, "stamina_popup", "epic7_story/stamina_popup_pc_live_20261101.png", "world_boss"),
        ):
            frame = screen(relative)
            hit = machine._locate(frame, name)
            result = inspect_profile(frame, machine.templates.evidence, TEMPLATES / directory)
            atom = result.atoms[name]
            assert atom.observed and atom.center == hit.center
            assert atom.score == pytest.approx(hit.score, abs=1e-6)
            details = result.candidate_details[name]
            assert details[0]["match"]["score"] < atom.threshold
            assert details[1]["mode"] == "smooth+exact_text"


@pytest.mark.parametrize("backend,foreign", [("pc", False), ("emulator", True)])
def test_floor_text_recovery_requires_the_independent_tower_title(monkeypatch, backend, foreign):
    # Only the fallback result is injected: OCR inspects the original public
    # full frames, including a real matching control on a different route.
    from auto_game_unified.core.matcher import Match
    from auto_game_unified.games.epic7 import tower as tower_module

    with matching_backend(backend), overseas_text_scope():
        configure_overseas_text(foreign)
        tower = TowerStateMachine(TEMPLATES / "tower", initial_state=TowerState.FLOOR_LIST)
        real_locate = tower_module.locate_with_fallback

        def injected(name, *args, **kwargs):
            if name == "floor_select_team":
                return Match((1761, 998), .953, 1.01)
            return real_locate(name, *args, **kwargs)

        monkeypatch.setattr(tower_module, "locate_with_fallback", injected)
        for relative in ("epic7_tower/floor_list.png", "epic7_tower/floor_list_2.png",
                         "epic7_tower/floor_list_alt.png"):
            frame = screen(relative)
            assert tower.is_in_state(frame, TowerState.FLOOR_LIST)
            assert tower.next_action(frame).name == "select-team"
        for relative in ("epic7_labyrinth_stone/labyrinth_list.png",
                         "epic7_labyrinth_stone/labyrinth_detail.png",
                         "epic7_tower/home.png",
                         "epic7_arena/npc_ranked_list_pc_live_20261203.png"):
            frame = screen(relative)
            assert tower._locate(frame, "floor_select_team") is None


def test_raw_floor_positive_never_requires_ocr(monkeypatch):
    from auto_game_unified.games.epic7 import tower as tower_module

    def unexpected(*args, **kwargs):
        raise AssertionError("raw floor match must not need OCR")

    with matching_backend("emulator"), overseas_text_scope():
        configure_overseas_text(False)
        tower = TowerStateMachine(TEMPLATES / "tower", initial_state=TowerState.FLOOR_LIST)
        # Before and after, the national-client raw path matches the same point.
        frame = screen("epic7_tower/floor_list.png")
        hit = find_best_template(frame, tower.templates.floor_select_team,
                                 tower._REGIONS["floor_select_team"], (1920, 1080))
        assert hit.score >= .88
        monkeypatch.setattr(tower_module, "floor_list_title_visible", unexpected)
        assert tower._locate(frame, "floor_select_team") == hit


def test_floor_diagnostic_records_title_rejection_without_changing_raw_score(monkeypatch):
    from auto_game_unified.core.matcher import Match
    from auto_game_unified.games.epic7.evidence import diagnostics

    tower = TowerStateMachine(TEMPLATES / "tower")
    original = diagnostics.locate_with_fallback

    def injected(name, *args, **kwargs):
        if name == "floor_select_team":
            return Match((1761, 998), .953, 1.01)
        return original(name, *args, **kwargs)

    monkeypatch.setattr(diagnostics, "locate_with_fallback", injected)
    frame = screen("epic7_labyrinth_stone/labyrinth_list.png")
    with matching_backend("pc"):
        report = inspect_profile(frame, tower.templates.evidence, TEMPLATES / "tower")
    atom = report.atoms["floor_select_team"]
    raw = find_best_template(frame, tower.templates.floor_select_team,
                             tower._REGIONS["floor_select_team"], (1920, 1080))
    assert raw.score < .88 and not atom.observed
    assert atom.score == raw.score
    candidate = report.candidate_details["floor_select_team"][-1]
    assert candidate["status"] == "rejected"
    assert candidate["reason"] == "tower_floor_title_absent"


def test_real_pc_labyrinth_button_is_not_a_tower_floor():
    from auto_game_unified.core.matcher import locate_with_fallback
    from auto_game_unified.games.epic7.tower import detect_resume_point
    from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen

    frame = screen("epic7_labyrinth_stone_pc/region1_completed_pc_20261104.png")
    with matching_backend("pc"), overseas_text_scope():
        tower = TowerStateMachine(TEMPLATES / "tower", initial_state=TowerState.FLOOR_LIST)
        roi = tower._REGIONS["floor_select_team"]
        raw = find_best_template(frame, tower.templates.floor_select_team, roi, (1920, 1080))
        assert raw.score < .88
        broad = locate_with_fallback("floor_select_team", frame, tower.templates.floor_select_team,
                                     .88, roi, (1920, 1080), text=True)
        assert broad.score >= .88 and broad.scale != 1.0
        assert tower._locate(frame, "floor_select_team") is None
        assert detect_resume_point(tower, frame) is None
        with pytest.raises(UnrecognizedScreen):
            tower.next_action(frame)
