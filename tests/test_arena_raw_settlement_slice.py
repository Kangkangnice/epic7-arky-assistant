from contextlib import nullcontext
from dataclasses import replace

import pytest

from auto_game_unified.tests.arena_selected_observation import selected_carrier, selected_observation
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import arena, modes
from auto_game_unified.tests.test_shared_pc_business_replay import (
    BACKENDS, Stage, _click, _closeout, _frame as _read_frame, _run_replay,
)



def _frame(group, name):
    frame = _read_frame(group, name)
    frame_geometry.require_render_frame(frame)
    return frame


def _arena_machine(
    templates,
    *,
    initial_state=arena.ArenaState.LIST,
    choose_opponent=None,
):
    """构造统一原图竞技场状态机。"""
    if choose_opponent is None:
        return arena.ArenaStateMachine(
            templates, initial_state=initial_state,
        )
    return arena.ArenaStateMachine(
        templates, initial_state=initial_state,
        choose_opponent=choose_opponent,
    )


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("quick", (False, True))
@pytest.mark.parametrize("entry", ("receipt", "team", "list"))
def test_original_arena_existing_battle_or_quick_settlement(monkeypatch, tmp_path, backend, quick, entry):
    replay_original_arena(monkeypatch, tmp_path, backend, quick, entry)


def replay_original_arena(monkeypatch, tmp_path, backend, quick, entry, *, candidate_default=False):
    opened = entry != "receipt"

    def content_machine(root, state):
        machine = _arena_machine(
            arena.build_templates(root), initial_state=arena.ArenaState(state), choose_opponent=max,
        )
        return machine
    spec = modes.get_mode("arena")
    original_factory = spec.build_machine

    def with_deterministic_choice(root, state):
        machine = original_factory(root, state) if candidate_default else content_machine(root, state)
        machine.choose_opponent = max
        return machine

    monkeypatch.setitem(modes.MODE_SPECS, "arena", replace(spec, build_machine=with_deterministic_choice))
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
                "result", _frame("epic7_arena", "result_victory_pc_live_20261101" if backend == "pc" else "result_defeat_live_20260925"),
                (_click("confirm-result", (1550, 900, 1820, 1080)),),
            ),
        )
    if quick and entry == "list":
        stages = (
            Stage("quick_wait_early", _frame("epic7_arena", "quick_wait_early_live_20261209"),
                  wait_captures=2),
            Stage("quick_wait", _frame("epic7_arena", "quick_wait_live_20261209"),
                  wait_captures=3),
        ) + stages
    start_name = "start-quick-battle" if quick else "battle-start"
    if opened:
        stages = (Stage(
            "team", _frame("epic7_arena", "quick_battle_selected_live_20260826" if quick else "normal_battle_ready_live_20260826"),
            (_click(start_name, (1100, 885, 1900, 1080)),),
        ),) + stages
    prefix = []
    if entry == "list":
        from auto_game_unified.games.epic7.template_paths import resolve_template_dir
        from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

        opponent_list = _frame("epic7_arena", "failed_first_opponent")
        with matching_backend(backend):
            machine = spec.build_machine(resolve_template_dir(TEMPLATES, backend), spec.default_state)
            assert machine.opponent_availability(opponent_list) == (False, True, True)
            machine.choose_opponent = max
            action = machine.next_action(opponent_list)
            assert (action.name, action.point) == ("select-opponent", machine._opponent_point(opponent_list, 2))
            machine.commit(action, arena.ArenaState.SELECTED)
            # Full selected original is not available. Exercise the business transition
            # separately using real local anchor readings, then replay the native team onward.
            carrier = selected_carrier()
            with selected_observation(carrier):
                challenge = machine.next_action(carrier)
                assert challenge.name == "challenge"
                assert challenge.target_states == (arena.ArenaState.TEAM,)
                machine.commit(challenge, arena.ArenaState.TEAM)
    stages += _closeout(Stage("list", _frame("epic7_arena", "weekly_reward_claimed_live_20261117")))
    result, _, observed, _ = _run_replay(
        monkeypatch, tmp_path, "arena", stages, backend=backend,
        params={"quick_battle": "yes"} if opened and quick else None,
    )
    assert result.completed_cycles == 1
    assert result.outcome_summary and ("胜 1" if quick or backend == "pc" else "负 1") in result.outcome_summary
    assert [action for _, action in observed] == prefix + ([start_name] if opened else []) + [
        "quick-confirm-result" if quick else "confirm-result", "open-quick-menu", "go-tavern",
    ]


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("name", ("ticket_purchase_popup_pc_live_20261101", "quick_count_purchase_popup_live_20261209", "free_refresh_confirm_live_20260814"))
def test_original_arena_settlement_never_accepts_purchase_modal(backend, name):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
    from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    raw = _frame("epic7_arena", name)
    with matching_backend(backend):
        machine = _arena_machine(
            arena.build_templates(resolve_template_dir(TEMPLATES, backend)),
            initial_state=arena.ArenaState.QUICK_RESULT,
        )
        assert arena.detect_resume_point(machine, raw) is None
        with pytest.raises((SceneEvidenceUnconfirmed, UnrecognizedScreen)):
            machine.next_action(raw)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize(("name", "uses_quick"), [
    ("quick_battle_selected_live_20260826", False),
    ("normal_battle_ready_live_20260826", True),
    ("quick_exhausted_team_live_20261209", True),
    ("ticket_purchase_popup_pc_live_20261101", False),
    ("quick_count_purchase_popup_live_20261209", True),
])
def test_arena_team_preserves_business_decisions(backend, name, uses_quick):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    raw = _frame("epic7_arena", name)
    root = resolve_template_dir(TEMPLATES, backend)
    with matching_backend(backend):
        machine = _arena_machine(arena.build_templates(root), initial_state=arena.ArenaState.TEAM)
        machine.quick_battle_enabled = uses_quick
        if name == "quick_count_purchase_popup_live_20261209":
            with pytest.raises(arena.QuickCountExhausted):
                machine.next_action(raw)
            return
        if name == "ticket_purchase_popup_pc_live_20261101" and backend == "emulator":
            with pytest.raises(arena.UnknownPage):
                machine.next_action(raw)
            return
        action = machine.next_action(raw)
        assert action.frame_size == (1920, 1080)
        assert frame_geometry.is_content_point(action.point)
        if name == "quick_battle_selected_live_20260826":
            assert (action.name, action.point, action.target_states) == (
                "switch-to-normal-battle", (1432, 993), (arena.ArenaState.TEAM, arena.ArenaState.BATTLE))
        elif name == "quick_exhausted_team_live_20261209":
            assert (action.name, action.point, action.target_states) == (
                "battle-start", (1258, 991), (arena.ArenaState.BATTLE,))
        elif name == "ticket_purchase_popup_pc_live_20261101":
            assert (action.name, action.point, action.target_states) == (
                "purchase-friendship-ticket", (1126, 831), (arena.ArenaState.TEAM,))
        else:
            # Authentic ordinary-team frame: optional quick-battle policy must remain safe.
            assert action.name in ("start-quick-battle", "switch-to-quick-battle", "battle-start")
            assert arena.ArenaState.BATTLE in action.target_states or arena.ArenaState.TEAM in action.target_states


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("name", (
    "npc_list", "npc_ranked_list_pc_live_20261203",
    "weekly_reward_claimable_live_20261117", "selected-local-observation",
    "ticket_purchase_popup_pc_live_20261101", "free_refresh_confirm_live_20260814",
))
def test_content_arena_list_never_spends_or_acts_on_unconfirmed_tab(backend, name):
    from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    controlled = name == "selected-local-observation"
    raw = selected_carrier() if controlled else _frame("epic7_arena", name)
    observation = selected_observation(raw) if controlled else nullcontext()
    with matching_backend(backend), observation:
        machine = _arena_machine(
            arena.build_templates(resolve_template_dir(TEMPLATES, backend)),
            initial_state=arena.ArenaState.LIST,
        )
        try:
            action = machine.next_action(raw)
        except (arena.SceneEvidenceUnconfirmed, UnrecognizedScreen, RuntimeError):
            assert machine._selected_opponent is None
        else:
            assert action.name in {
                "switch-to-challenge-tab", "switch-to-npc-tab",
                "claim-weekly-reward", "select-opponent", "refresh-opponents",
            }
            assert "purchase" not in action.name and "skystone" not in action.name


@pytest.mark.parametrize("setting,value", (
    ("opponent_source", "npc"), ("opponent_preference", "highest"), ("hero_filter_requested", True),
))
def test_arena_list_preferences_preserve_choice(setting, value):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    # Real OCR on failed_first_opponent gives (4,4,4615), first row unavailable.
    # This preserves both filtering and highest-preference behavior on native pixels.
    source = ("failed_first_opponent" if setting == "opponent_preference"
              else "weekly_reward_claimed_live_20261117")
    raw = _frame("epic7_arena", source)
    with matching_backend("emulator"):
        machine = _arena_machine(arena.build_templates(resolve_template_dir(TEMPLATES, "emulator")))
        setattr(machine, setting, value)
        machine.choose_opponent = lambda safe: safe[0]
        action = machine.next_action(raw)
        assert action.frame_size == (1920, 1080)
        if setting == "opponent_source":
            assert action.name == "switch-to-npc-tab"
            assert action.point == (1661, 326)
        else:
            assert action.name == "select-opponent"
            row = 2 if setting == "opponent_preference" else 0
            assert action.point == machine._opponent_point(raw, row)
            assert action.target_states == (arena.ArenaState.SELECTED,)


@pytest.mark.parametrize(("backend", "fixture", "content_point"), (
    ("emulator", "free_refresh_confirm_live_20260814", (1230, 748)),
    ("pc", "free_refresh_confirm_pc_live_20261107", (1231, 748)),
))
def test_original_arena_free_offer_matches_reference_without_action(backend, fixture, content_point):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    raw = _frame("epic7_arena", fixture)
    with matching_backend(backend):
        machine = _arena_machine(
            arena.build_templates(resolve_template_dir(TEMPLATES, backend)),
            initial_state=arena.ArenaState.LIST,
        )
        match = machine.free_refresh_confirm(raw)
        assert match is not None
        assert match.center == content_point
        assert machine.paid_refresh_confirm(raw) is None
        # Observing the offer does not make this list a dispatchable frame.
        assert not machine.is_in_state(raw, arena.ArenaState.LIST)
        assert arena.detect_resume_point(machine, raw) is None


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("fixture", ("gold_refresh_confirm_live_20261207", "gold_refresh_confirm_pc_live_20261206"))
def test_original_arena_paid_offer_is_never_a_free_offer(backend, fixture):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    image = _frame("epic7_arena", fixture)
    raw = image
    with matching_backend(backend):
        machine = _arena_machine(
            arena.build_templates(resolve_template_dir(TEMPLATES, backend)),
            initial_state=arena.ArenaState.LIST,
        )
        assert machine.paid_refresh_confirm(raw) is not None
        assert machine.free_refresh_confirm(raw) is None
        assert arena.detect_resume_point(machine, raw) is None
        with pytest.raises(RuntimeError):
            machine.next_action(raw)


@pytest.mark.parametrize("backend", BACKENDS)
def test_original_arena_quick_count_exhaustion_only_sends_native_cancel(backend):
    from itertools import chain, repeat

    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    group = "epic7_arena"
    queue = ("quick_wait_live_20261209", "quick_count_purchase_popup_live_20261209",
             "quick_count_purchase_popup_live_20261209", "quick_exhausted_team_live_20261209")
    raw_frames = tuple(_frame(group, name) for name in queue)
    clicks = []
    with matching_backend(backend):
        templates = arena.build_templates(resolve_template_dir(TEMPLATES, backend))
        # Frozen real original-frame cancellation anchor.
        expected = (721, 762)
        assert 573 <= expected[0] <= 869 and 718 <= expected[1] <= 806
        machine = _arena_machine(templates, initial_state=arena.ArenaState.QUICK_WAIT)
        screens = iter(chain(raw_frames, repeat(raw_frames[-1], 15)))
        def dispatch_content(point):
            assert frame_geometry.is_content_point(point)
            clicks.append(point)

        runner = arena.ArenaRunner(
            machine,
            Runtime(
                lambda: next(screens), dispatch_content,
            ),
            sleep=lambda _seconds: None,
        )
        assert runner._quick_count_cancel(raw_frames[0]) is None
        assert runner._quick_count_cancel(raw_frames[-1]) is None
        assert runner.run(max_cycles=1) == 0
    assert runner.resource_exhausted
    assert clicks == [expected]


@pytest.mark.parametrize(("backend", "fixture"), (
    ("emulator", "friendship_ticket_offer_live_20260826"),
    ("pc", "ticket_purchase_popup_pc_live_20261101"),
))
def test_original_arena_flag_offer_uses_confirmed_purchase_action(backend, fixture):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    raw = _frame("epic7_arena", fixture)
    clean_team = _frame("epic7_arena", "normal_battle_ready_live_20260826")
    with matching_backend(backend):
        current = _arena_machine(arena.build_templates(resolve_template_dir(TEMPLATES, backend)),
                                 initial_state=arena.ArenaState.TEAM)
        cancellation = current._raw_ticket_cancel(raw)
        assert cancellation is not None
        assert cancellation.center == ((799, 833) if backend == "emulator" else (798, 833))
        assert not current.is_in_state(raw, arena.ArenaState.TEAM)
        action = current.next_action(raw)
        assert action.name == "purchase-friendship-ticket"
        assert action.frame_size == (1920, 1080)
        assert action.point == (1126, 831)
        assert current.action_source_visible(raw, action)
        assert current.action_target_state(raw, action) is None
        assert current.action_target_state(clean_team, action) is arena.ArenaState.TEAM
        current.ticket_mode = "skystone"
        current.max_skystone_purchases = 0
        with pytest.raises(arena.TicketExhausted):
            current.next_action(raw)


@pytest.mark.parametrize(("backend", "fixture"), (
    ("emulator", "friendship_ticket_offer_live_20260826"),
    ("pc", "ticket_purchase_popup_pc_live_20261101"),
))
def test_production_arena_quick_entry_treats_flag_popup_as_team(backend, fixture):
    """点击快速开战后弹出购旗浮层：落点可提交回队伍页，并继续购旗或安全停止。"""
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    team = _frame("epic7_arena", "quick_battle_selected_live_20260826")
    popup = _frame("epic7_arena", fixture)
    with matching_backend(backend):
        machine = modes.get_mode("arena").build_machine(
            resolve_template_dir(TEMPLATES, backend), arena.ArenaState.TEAM.value,
        )
        machine.quick_battle_enabled = True
        action = machine.next_action(team)
        assert action.name == "start-quick-battle" and action.frame_size == (1920, 1080)
        # 普通队伍页本身不是快速开战生效，不能靠垫底的 TEAM 提前提交。
        assert machine.action_target_state(team, action) is None
        target = machine.action_target_state(popup, action)
        assert target is arena.ArenaState.TEAM
        assert target in action.target_states
        machine.commit(action, target)
        assert machine.state is arena.ArenaState.TEAM
        try:
            follow = machine.next_action(popup)
        except arena.TicketExhausted:
            follow = None
        if follow is not None:
            assert follow.name == "purchase-friendship-ticket" and follow.frame_size == (1920, 1080)
            assert arena.ArenaState.TEAM in follow.target_states


@pytest.mark.parametrize(("backend", "free_name", "paid_name"), (
    ("pc", "free_refresh_confirm_pc_live_20261107", "gold_refresh_confirm_pc_live_20261206"),
    ("emulator", "free_refresh_confirm_live_20260814", "gold_refresh_confirm_live_20261207"),
))
@pytest.mark.parametrize("scenario", ["free", "unchanged", "paid", "paid_limit", "paid_denied"])
def test_original_arena_refresh_requires_new_roster_before_counting(backend, free_name, paid_name, scenario):
    from itertools import chain, repeat

    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    def raw(name):
        image = _frame("epic7_arena", name)
        return image

    start, new = raw("weekly_reward_claimed_live_20261117"), raw("failed_first_opponent")
    gold = scenario in ("paid", "paid_limit")
    modal = raw(paid_name if gold or scenario == "paid_denied" else free_name)
    replay = iter(chain(repeat(modal, 8), repeat(start, 5), repeat(start if scenario == "unchanged" else new, 100)))
    clicks = []
    now = [0.]
    with matching_backend(backend):
        machine = modes.get_mode("arena").build_machine(resolve_template_dir(TEMPLATES, backend), "list")
        assert not machine._native_refresh_has_new_roster(start, start.copy())
        assert machine._native_refresh_has_new_roster(start, new)

        def send_content(point):
            assert frame_geometry.is_content_point(point)
            clicks.append(point)

        runner = arena.ArenaRunner(
            machine,
            Runtime(
                lambda: next(replay), send_content,
            ),
            sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
            refresh_mode="gold" if gold else "free",
            max_gold_refreshes=1 if scenario == "paid" else 0,
        )
        runner.now = lambda: now[0]
        action = arena.Action(name="refresh-opponents", point=machine._refresh_point(start),
                              source_state=arena.ArenaState.LIST, target_states=(arena.ArenaState.LIST,))
        if scenario in ("paid_denied", "paid_limit"):
            with pytest.raises((arena.FreeRefreshCooling, arena.NoEligibleOpponent)):
                runner._wait_until_safe_list(action, source_list=start)
        else:
            assert runner._wait_until_safe_list(action, source_list=start) is (scenario != "unchanged")
        assert machine.gold_refresh_count == (1 if scenario == "paid" else 0)
    if scenario in ("paid_limit", "paid_denied"):
        assert clicks == []
    else:
        expected = (1231, 748) if backend == "pc" and scenario in ("free", "unchanged") else (1230, 748)
        assert clicks == [expected]


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize(("fixture", "active", "wanted"), (
    ("weekly_reward_claimed_live_20261117", "player", "npc"), ("npc_list", "npc", "player"),
    ("weekly_reward_claimed_live_20261117", "player", "player"), ("npc_list", "npc", "npc"),
))
def test_candidate_tab_switch_uses_positive_active_tab_and_one_reference_point(backend, fixture, active, wanted):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    with matching_backend(backend):
        root = resolve_template_dir(TEMPLATES, backend)
        machine = modes.get_mode("arena").build_machine(root, "list")
        machine.opponent_source = wanted
        raw = _frame("epic7_arena", fixture)
        assert machine._confirmed_opponent_tab(raw) == active
        action = machine._tab_action(raw)
        if active == wanted:
            assert action is None
        else:
            assert action is not None
            expected_native = (1661, 326) if wanted == "npc" else (1661, 176)
            assert action.frame_size == (1920, 1080) and action.point == expected_native
            assert arena.arena_tab_point(wanted) == expected_native
            assert machine.action_source_visible(raw, action)
            assert machine._tab_action(raw) is None


@pytest.mark.parametrize("backend", BACKENDS)
def test_candidate_weekly_receipt_needs_a_readable_list_with_no_red_dot(backend):
    from itertools import chain, repeat

    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    def frame(name):
        return _frame("epic7_arena", name)

    armed = frame("weekly_reward_claimable_live_20261117")
    received = frame("weekly_reward_claimed_live_20261117")
    with matching_backend(backend):
        machine = modes.get_mode("arena").build_machine(resolve_template_dir(TEMPLATES, backend), "list")
        action = machine.next_action(armed)
        assert action.name == "claim-weekly-reward"
        assert frame_geometry.is_content_point(action.point)
        source = iter(chain([armed] * 3, repeat(received, 10)))
        invalid_clicks = []
        runner = arena.ArenaRunner(machine, Runtime(lambda: next(source), invalid_clicks.append),
                                   sleep=lambda _seconds: None)
        assert runner._wait_until_weekly_reward_claimed(action)
        assert invalid_clicks == []




@pytest.mark.parametrize("backend", BACKENDS)
def test_content_arena_manual_battle_reports_auto_toggle_point(backend):
    """普通战斗进入后必须报手动状态与自动开关坐标，否则监督无法点开自动战斗。"""
    from auto_game_unified.core.battle_supervisor import AutoBattleState
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    raw = _frame("epic7_arena", "battle_manual_stuck_live_20260814")
    root = resolve_template_dir(TEMPLATES, backend)
    with matching_backend(backend):
        content_machine = modes.get_mode("arena").build_machine(root, "battle")
        content = content_machine.observe_battle(raw, None)
        assert content.battle_visible is True
        assert content.auto_state is AutoBattleState.MANUAL
        enemy_turn = _frame("epic7_arena", "battle_auto_off_enemy_turn_live_20260826")
        anchor = content_machine._locate(enemy_turn, "auto_off")
        assert anchor is not None and anchor.center == (1693, 41)
        assert content.auto_point == anchor.center == (1693, 41)
        assert content_machine._locate(raw, "auto_off").score >= 0.99
        # 同一图标出现在敌方回合，但没有手动控件布局，不能提供点击落点。
        unknown = content_machine.observe_battle(enemy_turn, None)
        assert not unknown.battle_visible
        assert unknown.auto_state is AutoBattleState.UNKNOWN
        assert unknown.auto_point is None


@pytest.mark.parametrize("backend", BACKENDS)
def test_content_arena_quick_exhausted_team_falls_back_to_battle_start(backend):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.test_shared_pc_business_replay import TEMPLATES

    raw = _frame("epic7_arena", "quick_exhausted_team_live_20261209")
    root = resolve_template_dir(TEMPLATES, backend)
    with matching_backend(backend):
        machine = modes.get_mode("arena").build_machine(root, "team")
        machine.quick_battle_enabled = True
        action = machine.next_action(raw)
        assert action.name == "battle-start"
