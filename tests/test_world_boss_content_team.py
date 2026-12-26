"""Archived captures exercise the actual World Boss decision and raw observation side by side."""

from dataclasses import replace
from pathlib import Path

import cv2
import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.image_io import imread
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.tests.fixture_images import ARCHIVED_WORLD_BOSS_CLICK_POINTS as CLICK_POINTS
from auto_game_unified.games.epic7.world_boss import (
    WorldBossState,
    WorldBossStateMachine,
    team_configured,
    team_detail,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_world_boss"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "world_boss"


@pytest.mark.parametrize("backend", ("emulator", "pc"))
@pytest.mark.parametrize(
    ("file", "state", "configured", "action_name"), [
        ("team_select", WorldBossState.TEAM_SELECT, None, "build-team"),
        ("team_select_pc_live_20261103", WorldBossState.TEAM_SELECT, None, "build-team"),
        ("team_config", WorldBossState.TEAM_CONFIG, False, "auto-configure"),
        ("team_config_pc_live_20261103", WorldBossState.TEAM_CONFIG, False, "auto-configure"),
        ("team_config_configured", WorldBossState.TEAM_CONFIG, True, "battle-start"),
        ("stamina_popup", None, None, None),
        ("battle_live_skip", None, None, None),
        ("battle_pc_live_20261103", None, None, None),
        ("worldboss_home", None, None, None),
        ("worldboss_support_reward_live_20261019", None, None, None),
        ("level_reward", None, None, None),
        ("battle_result_pc_live_20261103", None, None, None),
    ],
)
def test_raw_team_evidence_matches_archived_route_frames(
    file, state, configured, action_name, monkeypatch, backend,
):
    with matching_backend(backend):
        _assert_raw_team_parity(file, state, configured, action_name, monkeypatch)


def _assert_raw_team_parity(file, state, configured, action_name, monkeypatch):
    legacy = imread(FIXTURES / f"{file}.png")
    assert legacy is not None
    legacy = cv2.cvtColor(legacy, cv2.COLOR_BGR2RGB)
    render = frame_geometry.canonical_render_view(legacy)
    assert render is not None
    machine = WorldBossStateMachine(TEMPLATES)
    original_page = machine.observe_page(legacy)
    if state is not None:
        assert original_page is state
        action = machine.next_action(legacy)
        assert action is not None
        assert (action.name, action.point) == (action_name, CLICK_POINTS[action_name])
    all_anchors = ("team_select_title", "team_config_auto", "stamina_popup")
    old = {
        name: machine._locate_in_window(legacy, name, machine._REGIONS[name], machine._REFERENCE_SIZE)
        for name in all_anchors
    }
    assert {name: machine._locate(legacy, name) for name in all_anchors} == old
    old_detail = team_detail(legacy)
    native = WorldBossStateMachine(machine.templates, content_pixels=True)

    def no_full_legacy(*args, **kwargs):
        pytest.fail("read-only raw World Boss team evidence rebuilt the legacy canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", no_full_legacy)
    assert native.observe_page(render) == original_page
    assert {name: native._locate(render, name) for name in all_anchors} == {
        name: None if hit is None else replace(hit, center=frame_geometry.to_render_point(hit.center))
        for name, hit in old.items()
    }
    assert team_detail(render, content_pixels=True) == old_detail
    if state is WorldBossState.TEAM_CONFIG:
        assert team_configured(render, content_pixels=True) is configured
    if state is not None:
        assert native.next_action(render) == replace(
            action, point=frame_geometry.to_render_point(action.point), content_pixels=True,
        )
    with pytest.raises(ValueError, match="raw game RGB frame"):
        native.observe_page(legacy)


def _operation_result(machine, screen):
    from auto_game_unified.core.runtime import ResourceExhausted
    from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen
    try:
        action, state = machine.preview(screen)
        if action is not None and not machine.content_pixels:
            action = replace(action, point=frame_geometry.to_render_point(action.point), content_pixels=True)
        return action, state
    except (ResourceExhausted, UnrecognizedScreen) as error:
        return type(error), str(error)


@pytest.mark.parametrize("backend", ("emulator", "pc"))
def test_raw_world_boss_archive_keeps_business_and_battle_decisions(backend, monkeypatch):
    """Includes no-attempts/claimable chest, overlay, active battle and both reward variants."""

    def reject(*_args):
        pytest.fail("a World Boss reader rebuilt the compatibility frame")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", reject)
    checked = 0
    with matching_backend(backend):
        for fixture in sorted(FIXTURES.glob("*.png")):
            bgr = imread(fixture)
            assert bgr is not None
            old = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            raw = frame_geometry.canonical_render_view(old)
            if raw is None:
                # Historical real pixels in old margins cannot be treated as nominal zero padding.
                continue
            checked += 1
            former = WorldBossStateMachine(TEMPLATES)
            current = WorldBossStateMachine(former.templates, content_pixels=True)
            assert current.observe_page(raw) == former.observe_page(old), fixture.name
            assert current.at_knights_home(raw) == former.at_knights_home(old), fixture.name
            expected = former.observe_battle(old, None)
            allowed = expected.allowed_action
            if allowed is not None:
                name, point = allowed
                allowed = (name, frame_geometry.to_render_point(point))
            assert current.observe_battle(raw, None) == replace(
                expected, allowed_action=allowed, content_pixels=True,
            ), fixture.name
            assert _operation_result(current, raw) == _operation_result(former, old), fixture.name
    assert checked >= 30
