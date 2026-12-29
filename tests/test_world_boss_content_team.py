"""World Boss original game evidence against independently captured production expectations."""

from dataclasses import asdict
import json
from pathlib import Path

import cv2
import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.image_io import imread
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.tests.fixture_images import WORLD_BOSS_EXPECTED_CLICK_POINTS as CLICK_POINTS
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
    bgr = imread(FIXTURES / f"{file}.png")
    assert bgr is not None
    render = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    frame_geometry.require_render_frame(render)
    machine = WorldBossStateMachine(TEMPLATES)

    # The production matcher must receive exact physical, bounded pixel views.
    from auto_game_unified.games.epic7 import world_boss as w
    from contextlib import contextmanager
    original = w.trace_content_search
    observed = []

    @contextmanager
    def verify_window(source, region):
        assert source is render
        x, y, width, height = region.rect
        with original(source, region) as patch:
            assert patch.shape == (height, width, 3)
            assert patch.ctypes.data == render[y:y+height, x:x+width].ctypes.data
            observed.append(region.rect)
            yield patch

    monkeypatch.setattr(w, "trace_content_search", verify_window)
    if state is not None:
        assert machine.observe_page(render) is state
        action = machine.next_action(render)
        assert action is not None and action.frame_size == (1920, 1080)
        assert (action.name, action.point) == (action_name, CLICK_POINTS[action_name])
    for name in ("team_select_title", "team_config_auto", "stamina_popup"):
        direct = machine._locate_in_window(render, name, machine._REGIONS[name], (1920, 1080))
        located = machine._locate(render, name)
        assert (direct is None) == (located is None)
        if direct is not None:
            assert direct.center == located.center
            assert direct.score == pytest.approx(located.score, abs=1e-6)
    patch = render[608:848, 30:1450]
    expected_detail = float(cv2.Laplacian(cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY), cv2.CV_64F).var())
    assert team_detail(render) == expected_detail
    if state is WorldBossState.TEAM_CONFIG:
        assert team_configured(render) is configured
    assert observed
    with pytest.raises(ValueError, match="raw game RGB frame"):
        machine.observe_page(render[:, :-1])


def _jsonable(value):
    return json.loads(json.dumps(value, default=lambda x: x.value if hasattr(x, "value") else asdict(x)))


@pytest.mark.parametrize("backend", ("emulator", "pc"))
def test_raw_world_boss_archive_keeps_business_and_battle_decisions(backend, monkeypatch):
    """All 34 known original frames retain their observed pages, actions and safety outcomes."""
    from auto_game_unified.games.epic7 import world_boss as w

    from contextlib import contextmanager
    original = w.trace_content_search

    @contextmanager
    def verify_window(source, region):
        frame_geometry.require_render_frame(source)
        x, y, width, height = region.rect
        with original(source, region) as patch:
            assert patch.shape == (height, width, 3)
            assert patch.ctypes.data == source[y:y+height, x:x+width].ctypes.data
            yield patch

    monkeypatch.setattr(w, "trace_content_search", verify_window)
    expected = json.loads((FIXTURES / "original_expectations.json").read_text(encoding="utf-8"))
    files = [(p, p.name) for p in sorted(FIXTURES.glob("*.png"))]
    arena_battle = FIXTURES.parent / "epic7_arena" / "battle_auto_dead_one_live_20260814.png"
    files.append((arena_battle, arena_battle.relative_to(FIXTURES.parent).as_posix()))
    assert len(files) == 34
    with matching_backend(backend):
        for fixture, key in files:
            bgr = imread(fixture)
            assert bgr is not None
            raw = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            frame_geometry.require_render_frame(raw)
            machine = WorldBossStateMachine(TEMPLATES)
            case = expected[f"{backend}/{key}"]
            assert _jsonable(machine.observe_page(raw)) == case["page"], fixture.name
            assert machine.at_knights_home(raw) == case["knights"], fixture.name
            assert _jsonable(machine.observe_battle(raw, None)) == case["battle"], fixture.name
            assert w.read_select_team_attempts(raw, machine.templates.digits) == case["attempts"], fixture.name
            claim = _jsonable(machine._find_claimable_chest(raw))
            assert claim[1] == case["claim"][1], fixture.name
            if claim[0] is not None:
                assert claim[0]["center"] == case["claim"][0]["center"]
                assert claim[0]["score"] == pytest.approx(case["claim"][0]["score"], abs=1e-5)
            else:
                assert case["claim"][0] is None
            for name, value in {
                "green": w.select_team_green_ratio(raw),
                "team_detail": w.team_detail(raw),
                "relative_v": w.select_team_bar_relative_v(raw),
                "chest1": w.weekly_chest_brightness_ratio(raw),
                "chest2": w.weekly_chest_brightness_ratio(raw, box=w.WEEKLY_CHEST2_BOX),
            }.items():
                assert value == pytest.approx(case[name], abs=1e-5), (fixture.name, name)
            try:
                action = machine.next_action(raw)
            except (w.ResourceExhausted, w.UnknownPage) as error:
                observed = {"error": type(error).__name__}
            else:
                if action is None:
                    observed = None
                else:
                    info = _jsonable(action)
                    observed = {key: info[key] for key in ("name", "point", "source_page", "target_pages", "frame_size", "advance_any", "in_page_evidence", "starts_battle")}
            assert observed == case["action"], fixture.name


@pytest.mark.parametrize("direction, accepted", [(-1, False), (0, True), (1, True)])
def test_original_luminance_boundaries_are_inclusive_without_shape_waiver(monkeypatch, direction, accepted):
    import math
    import numpy as np
    from auto_game_unified.games.epic7 import world_boss as w
    from auto_game_unified.core.matcher import Match

    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)

    def adjacent(value):
        return math.nextafter(value, (-math.inf if direction < 0 else math.inf)) if direction else value

    # The raw-only area-normalized thresholds are fixed independent expectations.
    assert w.SELECT_TEAM_BAR_RELATIVE_V == 1.1090628376234164
    assert w.WEEKLY_CHEST_BRIGHTNESS_RATIO == 1.3863285470292706
    monkeypatch.setattr(w, "select_team_green_ratio", lambda frame: 0.0)
    monkeypatch.setattr(w, "select_team_bar_relative_v", lambda frame: adjacent(1.1090628376234164))
    assert w.select_team_enabled(frame) is accepted

    monkeypatch.setattr(w, "weekly_chest_brightness_ratio", lambda frame, **kwargs: adjacent(1.3863285470292706))
    hit = Match((1657, 320), 1.0)
    monkeypatch.setattr(w, "_match_content_window", lambda *a, **k: hit)
    assert (w.find_weekly_chest(frame, frame[:128, :126]) is not None) is accepted
    monkeypatch.setattr(w, "_match_content_window", lambda *a, **k: None)
    assert w.find_weekly_chest(frame, frame[:128, :126]) is None
