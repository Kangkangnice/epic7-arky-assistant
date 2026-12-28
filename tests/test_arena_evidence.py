from pathlib import Path

import cv2
import pytest

from auto_game_unified.games.epic7.evidence.diagnostics import inspect_profile
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import Match, load_template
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
    assert screen.shape == (height, width, 3)
    return screen

def _shared_original(path):
    screen = load_template(str(path))
    frame_geometry.require_render_frame(screen)
    return screen



def test_arena_profile_declares_existing_templates_and_current_thresholds():
    profile = build_arena_evidence(TEMPLATES)

    assert validate_profile(profile, TEMPLATES) == []
    assert profile.atom("list_ready").threshold == 0.88
    assert profile.atom("battle_start").threshold == 0.90
    assert profile.atom("battle_start").region == (900, 878, 550, 202)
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


def test_selected_fixture_matches_runtime_and_profile_page_state(monkeypatch):
    # 真实列表须为反例；选中页正例暂无可信原图，显式替换匹配分数验证规则。
    from auto_game_unified.games.epic7.evidence import diagnostics

    screen = _screen("weekly_reward_claimed_live_20261117.png")
    profile = build_arena_evidence(TEMPLATES)
    machine = ArenaStateMachine(build_templates(TEMPLATES))

    assert not machine.is_in_state(screen, ArenaState.SELECTED)
    assert inspect_profile(screen, profile, TEMPLATES).pages["arena.selected"] is not EvidenceState.SAFE
    locate = machine._locate
    match = diagnostics.best_match_with_fallback
    anchors = {"challenge": Match((959, 994), 1.0), "list_ready": Match((961, 996), .95)}
    def runtime_match(frame, name):
        return anchors[name] if name in anchors else locate(frame, name)
    def profile_match(name, *args, **kwargs):
        return anchors[name] if name in anchors else match(name, *args, **kwargs)
    monkeypatch.setattr(machine, "_locate", runtime_match)
    monkeypatch.setattr(diagnostics, "best_match_with_fallback", profile_match)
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
    # 同一生产双锚点检测器的真实晋级页。PC VS 原页缺可信原图，不能裁旧桌面伪造。
    screen = _screen("rank_promotion_pc_live_20261103.png")
    assert machine.templates.vs_confirm is None

    observation = machine.observe_battle(screen, None)
    assert observation.allowed_action is not None
    name, (x, y) = observation.allowed_action
    assert name == "confirm-vs"
    assert abs(x - 960) <= 15 and abs(y - 989) <= 15
    assert not observation.battle_visible

    without_arrow = screen.copy()
    without_arrow[708:878, 850:1130] = 0
    gray_button = screen.copy()
    area = gray_button[938:1043, 795:1180]
    area[:] = cv2.cvtColor(cv2.cvtColor(area, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
    for rejected in (without_arrow, gray_button, _screen("weekly_reward_claimed_live_20261117.png")):
        action = machine.observe_battle(rejected, None).allowed_action
        assert action is None or action[0] != "confirm-vs"


def test_authentic_pc_battle_vs_confirmation_requires_native_source(monkeypatch):
    """A real pre-battle VS page is independent of the rank-promotion proxy above."""
    from auto_game_unified.core.matcher import matching_backend

    with matching_backend("pc"):
        source = FIXTURES / "arena_vs_confirm_pc_live_20261102.png"
        bgr = cv2.imread(str(source), cv2.IMREAD_COLOR)
        assert bgr is not None and bgr.shape == (1080, 1920, 3), (
            "需要真实1920×1080 PC战前VS确认原图；历史窗口截图不可作为有效画面"
        )
        screen = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        frame_geometry.require_render_frame(screen)
        machine = _shared_pc_machine(monkeypatch, ArenaState.BATTLE)
        observation = machine.observe_battle(screen, None)
        assert observation.allowed_action is not None
        name, point = observation.allowed_action
        assert name == "confirm-vs"
        assert frame_geometry.is_content_point(point)
        assert 700 <= point[0] < 1220 and 878 <= point[1] < 1080
        assert not observation.battle_visible

        without_arrow = screen.copy()
        without_arrow[708:878, 850:1130] = 0
        gray_button = screen.copy()
        area = gray_button[938:1043, 795:1180]
        area[:] = cv2.cvtColor(cv2.cvtColor(area, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
        for rejected in (without_arrow, gray_button):
            action = machine.observe_battle(rejected, None).allowed_action
            assert action is None or action[0] != "confirm-vs"


def test_shared_pc_rank_confirmation_is_used_in_transition_and_rejects_reward_overlay(monkeypatch):
    machine = _shared_pc_machine(monkeypatch, ArenaState.CONFIRMING)
    screen = _screen("rank_promotion_pc_live_20261103.png")
    confirm_result = Action(
        name="confirm-result", point=(1749, 996), frame_size=(1920, 1080),
        source_state=ArenaState.RESULT,
        target_states=(ArenaState.CONFIRMING, ArenaState.LIST),
    )
    assert machine.action_target_state(screen, confirm_result) is ArenaState.CONFIRMING
    action = machine.next_action(screen)
    assert action.name == "confirm-rank"
    assert abs(action.point[0] - 960) <= 15 and abs(action.point[1] - 989) <= 15
    assert machine.action_source_visible(screen, action)

    reward = _shared_original(FIXTURES.parent / "epic7_global" / "arena_rank_reward_pc_live_20261106.png")
    assert not machine.action_source_visible(reward, action)
    assert machine.observe_battle(reward, None).allowed_action is None


def test_shared_pc_navigation_distinguishes_rank_confirmation_and_rank_reward(monkeypatch):
    from unittest.mock import MagicMock

    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates

    root = resolve_template_dir(TEMPLATES, "pc")
    runtime = MagicMock()
    navigator = Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)
    promotion = _screen("rank_promotion_pc_live_20261103.png")
    reward = _shared_original(FIXTURES.parent / "epic7_global" / "arena_rank_reward_pc_live_20261106.png")

    observation = navigator.observe(promotion)
    assert observation.name == "arena_rank_promotion"
    assert navigator._dismiss_global_popup(promotion, observation)
    clicked = runtime.click.call_args.args[0]
    assert abs(clicked[0] - 960) <= 15 and abs(clicked[1] - 989) <= 15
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
    reward = _shared_original(FIXTURES.parent / "epic7_global" / "arena_rank_reward_pc_live_20261106.png").copy()
    reward[743:853, 860:1140] = 0
    inputs = []
    runtime = Runtime(lambda: reward, inputs.append, emit=lambda message: None,
                      )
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
    assert abs(confirm.center[0] - 1219) <= 15 and abs(confirm.center[1] - 746) <= 15
    assert not machine.is_in_state(screen, ArenaState.LIST)

    without_offer = screen.copy()
    without_offer[714:778, 970:1105] = 0
    gray_button = screen.copy()
    area = gray_button[710:788, 1110:1350]
    area[:] = cv2.cvtColor(cv2.cvtColor(area, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
    paid_lookalike = _shared_original(FIXTURES.parent / "epic7_shop_refresh" / "refresh_confirm_live.png")
    for rejected in (without_offer, gray_button, paid_lookalike):
        assert machine.free_refresh_confirm(rejected) is None
    assert not machine.is_in_state(without_offer, ArenaState.LIST)


def test_shared_pc_free_refresh_waits_for_foreground_confirmation_and_new_list(monkeypatch):
    machine = _shared_pc_machine(monkeypatch, ArenaState.LIST)
    confirmation = _screen("free_refresh_confirm_pc_live_20261107.png")
    source_list = _screen("weekly_reward_claimed_live_20261117.png")
    ready_list = _screen("failed_first_opponent.png")
    # 每种画面连放三帧：等待器只认落定的帧（首帧当参照，之后要连续两帧没有变化）。
    screens = iter((confirmation,) * 4 + (ready_list,) * 6)
    clicks = []
    runner = ArenaRunner(
        machine,
        Runtime(lambda: next(screens), clicks.append, emit=lambda line: None,
                ),
        sleep=lambda seconds: None,
    )

    action = Action("refresh-opponents", machine._refresh_point(source_list), frame_size=(1920, 1080),
                    source_state=ArenaState.LIST, target_states=(ArenaState.LIST,))
    assert runner._wait_until_safe_list(action, source_list=source_list)
    assert len(clicks) == 1
    assert abs(clicks[0][0] - 1219) <= 15 and abs(clicks[0][1] - 746) <= 15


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
    ready = _screen("weekly_reward_claimed_live_20261117.png")
    # Deliberately remove authorization, not the historical overlay pixels.
    monkeypatch.setattr(machine, "free_refresh_confirm", lambda _screen: None)
    assert not machine.is_in_state(overlay, ArenaState.LIST)
    assert not machine.action_source_visible(
        overlay, Action("refresh-opponents", (1344, 173), frame_size=(1920, 1080))
    )
    with pytest.raises(RuntimeError, match="更新交战对手"):
        machine.next_action(overlay)
    assert machine.is_in_state(ready, ArenaState.LIST)

    # 未获授权确认，不把原列表回落视为刷新回执。
    import itertools
    screens = iter(itertools.chain((overlay,) * 3, itertools.repeat(ready)))
    now = [0.0]
    clicks = []
    runner = ArenaRunner(
        machine,
        Runtime(lambda: next(screens), clicks.append, emit=lambda line: None,
                ),
        sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
    )
    runner.now = lambda: now[0]
    action = Action("refresh-opponents", machine._refresh_point(ready), frame_size=(1920, 1080))
    assert not runner._wait_until_safe_list(action, source_list=ready)
    assert clicks == []
