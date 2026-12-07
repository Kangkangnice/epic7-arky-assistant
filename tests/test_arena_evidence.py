from pathlib import Path

import cv2
import pytest

from auto_game_unified.games.epic7.evidence.diagnostics import inspect_profile
from auto_game_unified.core.matcher import load_template
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.arena import (
    Action,
    ArenaRunner,
    ArenaState,
    ArenaStateMachine,
    build_templates,
)
from auto_game_unified.games.epic7.evidence.arena import (
    REFERENCE_SIZE,
    build_arena_evidence,
    classify_arena_selected_scores,
)
from auto_game_unified.games.epic7.evidence.common import EvidenceState, validate_profile
from auto_game_unified.games.epic7.template_paths import (
    resolve_template_dir,
)


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"


def _screen(name: str):
    bgr = cv2.imread(str(FIXTURES / name), cv2.IMREAD_COLOR)
    assert bgr is not None
    screen = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    width, height = REFERENCE_SIZE
    if screen.shape[1] >= width and screen.shape[0] >= height:
        screen = screen[:height, :width]
    return screen


def test_arena_profile_declares_existing_templates_and_current_thresholds():
    profile = build_arena_evidence(TEMPLATES)

    assert validate_profile(profile, TEMPLATES) == []
    assert profile.atom("list_ready").threshold == 0.88
    assert profile.atom("battle_start").threshold == 0.90
    assert profile.atom("battle_start").region == (900, 930, 550, 202)
    assert profile.atom("list_ready").reference_size == REFERENCE_SIZE


def test_arena_team_page_rejects_ticket_popup_as_unsafe():
    profile = build_arena_evidence(TEMPLATES)
    page = profile.page("arena.team")

    assert page.evaluate({"battle_start": True}) is EvidenceState.SAFE
    assert (
        page.evaluate({"battle_start": True, "no_ticket": True})
        is EvidenceState.UNSAFE
    )


def test_arena_selected_page_compares_active_and_list_button_scores():
    assert classify_arena_selected_scores(1.0, 0.95) is EvidenceState.SAFE
    assert classify_arena_selected_scores(0.90, 0.95) is EvidenceState.UNKNOWN


def test_selected_fixture_matches_runtime_and_profile_page_state():
    screen = _screen("selected.png")
    profile = build_arena_evidence(TEMPLATES)
    machine = ArenaStateMachine(build_templates(TEMPLATES))

    report = inspect_profile(screen, profile, TEMPLATES)

    assert machine.is_in_state(screen, ArenaState.SELECTED)
    assert report.pages["arena.selected"] is EvidenceState.SAFE


def test_quick_battle_fixture_matches_runtime_and_profile_team_state():
    screen = _screen("quick_battle_selected_live_20260826.png")
    profile = build_arena_evidence(TEMPLATES)
    machine = ArenaStateMachine(build_templates(TEMPLATES))

    report = inspect_profile(screen, profile, TEMPLATES)

    assert machine.is_in_state(screen, ArenaState.TEAM)
    assert report.pages["arena.team"] is EvidenceState.SAFE












def _shared_pc_machine(monkeypatch, state: ArenaState) -> ArenaStateMachine:
    root = resolve_template_dir(TEMPLATES, "pc")
    return ArenaStateMachine(build_templates(root), initial_state=state)


def test_shared_pc_vs_confirmation_requires_foreground_arrow_and_enabled_button(monkeypatch):
    machine = _shared_pc_machine(monkeypatch, ArenaState.BATTLE)
    screen = _screen("arena_vs_confirm_pc_live_20261102.png")
    assert machine.templates.vs_confirm is None

    observation = machine.observe_battle(screen, None)
    assert observation.allowed_action is not None
    name, (x, y) = observation.allowed_action
    assert name == "confirm-vs"
    assert abs(x - 988) <= 15 and abs(y - 1041) <= 15
    assert not observation.battle_visible

    without_arrow = screen.copy()
    without_arrow[825:880, 973:1004] = 0
    gray_button = screen.copy()
    area = gray_button[990:1095, 795:1180]
    area[:] = cv2.cvtColor(cv2.cvtColor(area, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
    for rejected in (without_arrow, gray_button, _screen("selected.png")):
        action = machine.observe_battle(rejected, None).allowed_action
        assert action is None or action[0] != "confirm-vs"


def test_shared_pc_rank_confirmation_is_used_in_transition_and_rejects_reward_overlay(monkeypatch):
    machine = _shared_pc_machine(monkeypatch, ArenaState.CONFIRMING)
    screen = _screen("rank_promotion_pc_live_20261103.png")
    confirm_result = Action(
        name="confirm-result", point=(1749, 1048),
        source_state=ArenaState.RESULT,
        target_states=(ArenaState.CONFIRMING, ArenaState.LIST),
    )
    assert machine.action_target_state(screen, confirm_result) is ArenaState.CONFIRMING
    action = machine.next_action(screen)
    assert action.name == "confirm-rank"
    assert abs(action.point[0] - 960) <= 15 and abs(action.point[1] - 1041) <= 15
    assert machine.action_source_visible(screen, action)

    reward = load_template(str(FIXTURES.parent / "epic7_global" / "arena_rank_reward_pc_live_20261106.png"))
    assert not machine.action_source_visible(reward, action)
    assert machine.observe_battle(reward, None).allowed_action is None


def test_shared_pc_navigation_distinguishes_rank_confirmation_and_rank_reward(monkeypatch):
    from unittest.mock import MagicMock

    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates

    root = resolve_template_dir(TEMPLATES, "pc")
    runtime = MagicMock()
    navigator = Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)
    promotion = _screen("rank_promotion_pc_live_20261103.png")
    reward = load_template(str(FIXTURES.parent / "epic7_global" / "arena_rank_reward_pc_live_20261106.png"))

    observation = navigator.observe(promotion)
    assert observation.name == "arena_rank_promotion"
    assert navigator._dismiss_global_popup(promotion, observation)
    clicked = runtime.click.call_args.args[0]
    assert abs(clicked[0] - 960) <= 15 and abs(clicked[1] - 1041) <= 15
    assert navigator.observe(reward).name == "arena_rank_reward_popup"


@pytest.mark.parametrize("entry", ("run", "_dismiss_purchase_popup"))
def test_shared_pc_arena_runner_preserves_notice_with_missing_close(monkeypatch, entry):
    from auto_game_unified.games.epic7.global_popups import (
        Epic7GlobalPopupGuard,
        SharedNoticeCloseUnconfirmed,
        load_arena_rank_reward_templates,
        load_network_reconnect_templates,
    )

    machine = _shared_pc_machine(monkeypatch, ArenaState.LIST)
    root = resolve_template_dir(TEMPLATES, "pc")
    reward = load_template(str(FIXTURES.parent / "epic7_global" / "arena_rank_reward_pc_live_20261106.png")).copy()
    reward[795:905, 860:1140] = 0
    inputs = []
    runtime = Runtime(lambda: reward, inputs.append, emit=lambda message: None)
    runtime.set_capture_guard(Epic7GlobalPopupGuard(
        load_network_reconnect_templates(root / "global"),
        arena_rank_reward_templates=load_arena_rank_reward_templates(root / "navigation"),
    ))
    runner = ArenaRunner(machine, runtime, sleep=lambda seconds: pytest.fail("关闭点缺失时立即停"))

    with pytest.raises(SharedNoticeCloseUnconfirmed, match="升级奖励"):
        getattr(runner, entry)()
    assert inputs == []


def test_shared_pc_free_refresh_requires_exact_offer_and_enabled_foreground_button(monkeypatch):
    machine = _shared_pc_machine(monkeypatch, ArenaState.LIST)
    screen = _screen("free_refresh_confirm_pc_live_20261107.png")
    confirm = machine.free_refresh_confirm(screen)
    assert confirm is not None
    assert abs(confirm.center[0] - 1219) <= 15 and abs(confirm.center[1] - 798) <= 15
    assert not machine.is_in_state(screen, ArenaState.LIST)

    without_offer = screen.copy()
    without_offer[766:830, 970:1105] = 0
    gray_button = screen.copy()
    area = gray_button[762:840, 1110:1350]
    area[:] = cv2.cvtColor(cv2.cvtColor(area, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
    paid_lookalike = load_template(str(FIXTURES.parent / "epic7_shop_refresh" / "refresh_confirm_live.png"))
    for rejected in (without_offer, gray_button, paid_lookalike):
        assert machine.free_refresh_confirm(rejected) is None
    assert not machine.is_in_state(without_offer, ArenaState.LIST)


def test_shared_pc_free_refresh_waits_for_foreground_confirmation_and_new_list(monkeypatch):
    machine = _shared_pc_machine(monkeypatch, ArenaState.LIST)
    confirmation = _screen("free_refresh_confirm_pc_live_20261107.png")
    ready_list = _screen("list.png")
    # 每种画面连放三帧：等待器只认落定的帧（首帧当参照，之后要连续两帧没有变化）。
    screens = iter((confirmation,) * 3 + (ready_list,) * 3)
    clicks = []
    runner = ArenaRunner(
        machine,
        Runtime(lambda: next(screens), clicks.append, emit=lambda line: None),
        sleep=lambda seconds: None,
    )

    assert runner._wait_until_safe_list()
    assert len(clicks) == 1
    assert abs(clicks[0][0] - 1219) <= 15 and abs(clicks[0][1] - 798) <= 15


def test_shared_pc_refresh_overlay_blocks_list_actions_when_ocr_unavailable(monkeypatch):
    from auto_game_unified.games.epic7 import shared_text

    machine = _shared_pc_machine(monkeypatch, ArenaState.LIST)
    machine.opponent_source = "npc"
    screen = _screen("free_refresh_confirm_pc_live_20261107.png")
    monkeypatch.setattr(shared_text, "find_exact_text", lambda *args: None)
    assert machine.free_refresh_confirm(screen) is None

    with pytest.raises(RuntimeError, match="更新交战对手"):
        machine.next_action(screen)

@pytest.mark.parametrize("backend", ("emulator", "pc"))
def test_refresh_title_blocks_background_without_authorized_confirmation(backend, monkeypatch):
    root = resolve_template_dir(TEMPLATES, backend)
    machine = ArenaStateMachine(build_templates(root), initial_state=ArenaState.LIST)
    machine.opponent_source = "npc"
    overlay = _screen("free_refresh_confirm_pc_live_20261107.png")
    ready = _screen("list.png")
    # Deliberately remove authorization, not the historical overlay pixels.
    monkeypatch.setattr(machine, "free_refresh_confirm", lambda _screen: None)
    assert not machine.is_in_state(overlay, ArenaState.LIST)
    assert not machine.action_source_visible(
        overlay, Action("refresh-opponents", (1344, 225))
    )
    with pytest.raises(RuntimeError, match="更新交战对手"):
        machine.next_action(overlay)
    assert machine.is_in_state(ready, ArenaState.LIST)

    # 同上：三帧一种画面，遮罩页与正常列表页都要落定之后才下结论。
    screens = iter((overlay,) * 3 + (ready,) * 3)
    clicks = []
    runner = ArenaRunner(
        machine,
        Runtime(lambda: next(screens), clicks.append, emit=lambda line: None),
        sleep=lambda seconds: None,
    )
    assert runner._wait_until_safe_list()
    assert clicks == []
