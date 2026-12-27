"""The production popup dispatch reads bounded controls without a full canvas."""

from dataclasses import replace
import json
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.recognition_trace import recognition_scope
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7 import global_popups
from auto_game_unified.games.epic7.global_popups_pc import install_pc_only_popups
from auto_game_unified.games.epic7.template_paths import TemplateDir

ROOT = Path(__file__).resolve().parents[1]
GLOBAL = ROOT / "games" / "epic7" / "templates" / "global"
NAVIGATION = GLOBAL.parent / "navigation"
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_global"


def _screen(name: str) -> np.ndarray:
    return np.asarray(Image.open(FIXTURES / name).convert("RGB"))


def _guard(backend: str) -> global_popups.Epic7GlobalPopupGuard:
    assets = TemplateDir(GLOBAL, backend)
    guard = global_popups.Epic7GlobalPopupGuard(
        global_popups.load_network_reconnect_templates(assets),
        intimacy_templates=global_popups.load_intimacy_level_up_templates(assets),
        tutorial_skip_templates=global_popups.load_tutorial_skip_templates(assets),
        account_rank_up_templates=global_popups.load_account_rank_up_templates(assets),
        worldboss_support_reward_templates=global_popups.load_worldboss_support_reward_templates(
            TemplateDir(NAVIGATION, backend),
        ),
        equipment_bag_full_templates=global_popups.load_equipment_bag_full_templates(assets),
        battle_start_confirm_templates=global_popups.load_battle_start_confirm_templates(assets),
    )
    return install_pc_only_popups(guard, assets)


@pytest.mark.parametrize(
    ("backend", "fixture", "expected"),
    [
        ("pc", "tutorial_skip_pc_live_20261106.png", "tutorial_skip"),
        ("emulator", "tutorial_skip_emulator_live_20261122.png", "tutorial_skip"),
        ("pc", "relationship_unlock_pc_live_20261107.png", "relationship_unlock"),
        ("emulator", "relationship_unlock_emulator_live_20261122.png", "relationship_unlock"),
        ("pc", "account_rank_up_pc_live_20261102.png", "account_rank_up"),
        ("pc", "network_reconnect_pc_live_20261101.png", "network"),
        ("emulator", "equipment_bag_full_emulator_live_20261118.png", "equipment_bag_full"),
        ("emulator", "equipment_bag_full_dismissed_emulator_live_20261118.png", None),
    ],
)
def test_actual_dispatch_matches_frozen_native_result(
    backend: str, fixture: str, expected: str | None,
) -> None:
    raw = _screen(fixture)
    frame_geometry.require_render_frame(raw)
    frozen = json.loads((FIXTURES / "original_expectations.json").read_text(encoding="utf-8"))[
        f"{backend}/epic7_global/{fixture}"
    ]["scan"]["True/False"]
    guard = _guard(backend)
    with matching_backend(backend):
        match, *meta = guard._find_popup(raw)
    assert meta[0] == expected
    assert meta == frozen["meta"]
    assert (match is None) == (frozen["match"] is None)
    if match is not None:
        assert list(match.center) == frozen["match"]["center"]
        assert match.score == pytest.approx(frozen["match"]["score"], abs=1e-5)


def test_bound_dispatch_does_not_inherit_battle_start_permission() -> None:
    raw = _screen("battle_start_confirm_emulator_live_20261129.png")
    guard = _guard("emulator")
    assert guard._find_popup(raw, allow_battle_start=True)[1] == "battle_start_confirm"
    assert guard._find_popup(raw, allow_battle_start=False)[1] is None


def test_unsupported_custom_network_retry_fails_closed():
    raw = _screen("equipment_bag_full_dismissed_emulator_live_20261118.png")
    guard = _guard("emulator")
    assert guard._find_popup(raw)[0] is None
    assert guard.templates.message is not None
    guard.templates = replace(guard.templates, retry_button=guard.templates.message)
    with pytest.raises(ValueError, match="custom network retry not supported"):
        guard._find_popup(raw)


def test_runtime_guard_binds_each_retry_to_its_own_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    first = _screen("tutorial_skip_pc_live_20261106.png")
    second = first.copy()
    cleared = _screen("equipment_bag_full_dismissed_emulator_live_20261118.png")
    frame_geometry.require_render_frame(first)
    inputs = iter((first, second, cleared))
    clicks: list[tuple[int, int]] = []
    guard = _guard("pc")
    guard.sleep = lambda _: None
    runtime = Runtime(lambda: next(inputs), clicks.append, emit=lambda _: None,
                      raw_landscape_capture=True, landscape_input_is_content=True)
    runtime.set_capture_guard(guard)
    observed = []
    dispatch = guard._find_popup

    def check_source(screen, **kwargs):
        frame_geometry.require_render_frame(screen)
        observed.append(screen)
        return dispatch(screen, **kwargs)

    monkeypatch.setattr(guard, "_find_popup", check_source)
    with matching_backend("pc"), recognition_scope() as trace:
        assert runtime.capture() is cleared
    assert len(observed) == 3
    assert observed[0] is first and observed[1] is second
    assert clicks == [(1873, 52)]
    assert {event["frame"] for event in trace.events if event["center"] == (1873, 52)} == {1, 2}


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_original_guard_is_runtime_entrypoint_and_uses_its_own_recaptures(backend, monkeypatch):
    first = _screen("tutorial_skip_pc_live_20261106.png").copy()
    second = first.copy()
    cleared = _screen("equipment_bag_full_dismissed_emulator_live_20261118.png").copy()
    captures = iter((first, second, cleared))
    points = []
    runtime = Runtime(
        lambda: next(captures), points.append, emit=lambda _: None,
        raw_landscape_capture=True, landscape_input_is_content=True,
    )
    guard = _guard(backend)
    guard.sleep = lambda _: None
    runtime.set_capture_guard(guard)
    runtime.failure_history = Mock()

    with matching_backend(backend), recognition_scope() as trace:
        assert runtime.capture() is cleared
    # The original input interface receives the content point once; no legacy projection remains.
    assert points == [(1873, 52)]
    ops = runtime.failure_history.record_operation.call_args_list
    assert [(op.args[2]["point"], op.kwargs["point_coordinate_space"]) for op in ops] == [
        ((1873, 52), "game_content_px"),
    ]
    hits = [e for e in trace.events if e["center"] == (1873, 52)]
    assert {e["frame"] for e in hits} == {1, 2}
    assert all(e["coordinate_space"] == "game_content_px" for e in hits)


def test_original_guard_clicks_stacked_popups_from_each_own_frame():
    tutorial = _screen("tutorial_skip_pc_live_20261106.png").copy()
    rank_up = _screen("account_rank_up_pc_live_20261102.png").copy()
    cleared = _screen("equipment_bag_full_dismissed_emulator_live_20261118.png").copy()
    captures = iter((tutorial, tutorial.copy(), rank_up, rank_up.copy(), cleared))
    points = []
    runtime = Runtime(
        lambda: next(captures), points.append, emit=lambda _: None,
        raw_landscape_capture=True, landscape_input_is_content=True,
    )
    runtime.failure_history = Mock()
    guard = _guard("pc")
    guard.sleep = lambda _: None
    runtime.set_capture_guard(guard)
    with matching_backend("pc"):
        assert runtime.capture() is cleared
    first_center = guard._find_popup(tutorial)[0].center
    second_center = guard._find_popup(rank_up)[0].center
    assert first_center is not None and second_center is not None
    assert first_center != second_center
    assert points == [first_center, second_center]
    ops = runtime.failure_history.record_operation.call_args_list
    assert [(op.args[2]["point"], op.kwargs["point_coordinate_space"]) for op in ops] == [
        (first_center, "game_content_px"),
        (second_center, "game_content_px"),
    ]


def test_original_guard_bag_full_clicks_content_point_once():
    bag_screen = _screen("equipment_bag_full_emulator_live_20261118.png")
    bag = bag_screen.copy()
    guard = _guard("emulator")
    guard.sleep = lambda _: None
    expected = guard._find_popup(bag, allow_battle_start=False)[0].center
    assert expected is not None
    captures = iter((bag, bag.copy()))
    points = []
    runtime = Runtime(
        lambda: next(captures), points.append, emit=lambda _: None,
        raw_landscape_capture=True, landscape_input_is_content=True,
    )
    runtime.failure_history = Mock()
    runtime.set_capture_guard(guard)
    with matching_backend("emulator"):
        runtime.capture()
    assert points == [expected]
    assert runtime.blocking_popup == "装备背包已满"
    ops = runtime.failure_history.record_operation.call_args_list
    assert [(op.args[2]["point"], op.kwargs["point_coordinate_space"]) for op in ops] == [
        (expected, "game_content_px"),
    ]


@pytest.mark.parametrize("failure", ["wrong_size_recap", "custom"])
def test_original_guard_rejects_unsupported_capture_or_roi_without_input(failure):
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed

    original = _screen("tutorial_skip_pc_live_20261106.png")
    captured = iter((original, original[:-1]))
    points = []
    runtime = Runtime(lambda: next(captured), points.append, emit=lambda _: None,
                      raw_landscape_capture=True, landscape_input_is_content=True)
    guard = _guard("pc")
    guard.sleep = lambda _: None
    runtime.set_capture_guard(guard)
    if failure == "custom":
        guard.templates = replace(guard.templates, retry_button=guard.templates.message)
    with matching_backend("pc"), pytest.raises(SceneEvidenceUnconfirmed):
        runtime.capture()
    assert points == []


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_configured_guard_respects_route_reward_and_battle_ownership(backend):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    # The complete archive is replayed once by test_global_popup_original_contracts;
    # this test verifies that configured exclusions cannot be replaced by a full guard.
    templates = resolve_template_dir(GLOBAL.parent, backend)
    guard = global_popups.build_global_popup_guard(
        templates, reward_notice_guard=False, weekly_reward="diamond", allow_battle_start_confirm=False,
    )
    assert guard.reward_notice_templates is None and guard.battle_start_confirm_templates is None
    with matching_backend(backend):
        confirm = _screen("battle_start_confirm_emulator_live_20261129.png")
        reward = _screen("reward_notice_pc_live_20261101.png")
        assert guard._find_popup(confirm, allow_battle_start=True)[1] != "battle_start_confirm"
        assert guard._find_popup(reward, allow_battle_start=False)[1] != "reward_notice"
