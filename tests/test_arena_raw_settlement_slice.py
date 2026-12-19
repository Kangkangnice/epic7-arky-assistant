from dataclasses import replace

import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import arena, modes
from auto_game_unified.tests.test_shared_pc_business_replay import (
    BACKENDS, Stage, _click, _closeout, _frame, _run_replay,
)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("quick", (False, True))
@pytest.mark.parametrize("entry", ("receipt", "team", "list"))
def test_original_arena_existing_battle_or_quick_settlement(monkeypatch, tmp_path, backend, quick, entry):
    opened = entry != "receipt"

    def content_machine(root, state):
        machine = arena.ArenaOriginalSettlementMachine(
            arena.build_templates(root), initial_state=arena.ArenaState(state), choose_opponent=max,
        )
        machine.allow_original_opponent_list = entry == "list"
        return machine
    spec = modes.get_mode("arena")
    monkeypatch.setitem(
        modes.MODE_SPECS, "arena", replace(
            spec, build_content_machine=content_machine,
        ),
    )
    monkeypatch.setattr(
        frame_geometry, "embed_render_frame",
        lambda _frame: pytest.fail("raw settlement must not build the legacy frame"),
    )
    if quick:
        stages = (Stage(
            "quick_result", _frame("epic7_arena", "quick_result_victory_live_20261209"),
            (_click("quick-confirm-result", (550, 850, 1280, 1060)),),
        ),)
    else:
        stages = (
            Stage(
                "battle", _frame("epic7_arena", "battle_auto_dead_three_live_20260814"),
                wait_captures=4,
            ),
            Stage(
                "result", _frame("epic7_arena", "result"),
                (_click("confirm-result", (1550, 900, 1820, 1080)),),
            ),
        )
    start_name = "start-quick-battle" if quick else "battle-start"
    if opened:
        stages = (Stage(
            "team", _frame("epic7_arena", "quick_battle_selected_live_20260826" if quick else "team"),
            (_click(start_name, (1100, 885, 1900, 1120)),),
        ),) + stages
    prefix = []
    if entry == "list":
        from auto_game_unified.games.epic7.template_paths import resolve_template_dir
        from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

        opponent_list = _frame("epic7_arena", "failed_first_opponent")
        selected = _frame("epic7_arena", "selected")
        with matching_backend(backend):
            legacy = spec.build_machine(resolve_template_dir(TEMPLATES, backend), spec.default_state)
            assert legacy.opponent_availability(opponent_list) == (False, True, True)
            x, y = legacy._opponent_point(opponent_list, 2)
            challenge = legacy._locate(selected, "challenge")
            assert challenge is not None
            cx, cy = challenge.center
        stages = (
            Stage("opponent-list", opponent_list, (_click("select-opponent", (x, y, x + 1, y + 1)),)),
            Stage("selected", selected, (_click("challenge", (cx, cy, cx + 1, cy + 1)),)),
        ) + stages
        prefix = ["select-opponent", "challenge"]
    stages += _closeout(Stage("list", _frame("epic7_arena", "list")))
    result, _, observed, _ = _run_replay(
        monkeypatch, tmp_path, "arena", stages, backend=backend,
        raw_landscape_capture=True, runtime_content_capture=True,
        params={"quick_battle": "yes"} if opened and quick else None,
    )
    assert result.completed_cycles == 1
    assert result.outcome_summary and "胜 1" in result.outcome_summary
    assert [action for _, action in observed] == prefix + ([start_name] if opened else []) + [
        "quick-confirm-result" if quick else "confirm-result", "open-quick-menu", "go-tavern",
    ]


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("name", ("ticket_purchase_popup_pc_live_20261101", "quick_count_purchase_popup_live_20261209", "free_refresh_confirm_live_20260814"))
def test_original_arena_settlement_never_accepts_purchase_modal(backend, name):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    raw = frame_geometry.render_view(_frame("epic7_arena", name))
    with matching_backend(backend):
        machine = arena.ArenaOriginalSettlementMachine(
            arena.build_templates(resolve_template_dir(TEMPLATES, backend)),
            initial_state=arena.ArenaState.QUICK_RESULT,
        )
        assert machine.original_resume_point(raw) is None
        with pytest.raises(SceneEvidenceUnconfirmed):
            machine.next_action(raw)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize(("name", "uses_quick"), [
    ("quick_battle_selected_live_20260826", False),
    ("team", True),
    ("quick_exhausted_team_live_20261209", True),
    ("ticket_purchase_popup_pc_live_20261101", False),
    ("quick_count_purchase_popup_live_20261209", True),
])
def test_original_arena_team_does_not_switch_modes_or_open_spending(backend, name, uses_quick):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    raw = frame_geometry.render_view(_frame("epic7_arena", name))
    with matching_backend(backend):
        machine = arena.ArenaOriginalSettlementMachine(
            arena.build_templates(resolve_template_dir(TEMPLATES, backend)),
            initial_state=arena.ArenaState.TEAM,
        )
        machine.quick_battle_enabled = uses_quick
        with pytest.raises(SceneEvidenceUnconfirmed):
            machine.next_action(raw)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("name", (
    "npc_list", "npc_ranked_list_pc_live_20261203",
    "weekly_reward_claimable_live_20261117", "selected",
    "ticket_purchase_popup_pc_live_20261101", "free_refresh_confirm_live_20260814",
))
def test_original_arena_list_rejects_wrong_tab_spending_and_preselected_opponent(backend, name):
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    raw = frame_geometry.render_view(_frame("epic7_arena", name))
    with matching_backend(backend):
        machine = arena.ArenaOriginalSettlementMachine(
            arena.build_templates(resolve_template_dir(TEMPLATES, backend)),
            initial_state=arena.ArenaState.LIST,
        )
        machine.allow_original_opponent_list = True
        if name != "weekly_reward_claimable_live_20261117":
            assert machine.original_resume_point(raw) is None
        with pytest.raises(SceneEvidenceUnconfirmed):
            machine.next_action(raw)
        assert machine._selected_opponent is None


@pytest.mark.parametrize("setting,value", (
    ("opponent_source", "npc"), ("opponent_preference", "highest"), ("hero_filter_requested", True),
))
def test_original_arena_list_never_ignores_explicit_preferences(setting, value):
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    raw = frame_geometry.render_view(_frame("epic7_arena", "list"))
    with matching_backend("emulator"):
        machine = arena.ArenaOriginalSettlementMachine(
            arena.build_templates(TEMPLATES), initial_state=arena.ArenaState.LIST,
        )
        machine.allow_original_opponent_list = True
        setattr(machine, setting, value)
        assert machine.original_resume_point(raw) is None
        with pytest.raises(SceneEvidenceUnconfirmed):
            machine.next_action(raw)
