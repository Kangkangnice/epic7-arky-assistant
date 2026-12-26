"""Recorded Side Story and Activity Story behavior on the original-frame Runtime."""

import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry, matcher
from auto_game_unified.games.epic7.activity_story import ActivityStoryStateMachine
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.tests.test_epic7_side_story import PERIOD, fixture, templates
from auto_game_unified.tests.test_shared_pc_business_replay import (
    BACKENDS,
    STORY_BUTTON,
    TEMPLATES,
    Stage,
    _click,
    _closeout,
    _frame,
    _run_replay,
)


def _forbid_canvas(monkeypatch):
    def forbid(_screen):
        pytest.fail("original story replay allocated the legacy capture")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid)


@pytest.mark.parametrize("backend", BACKENDS)
def test_activity_original_manual_entry_transitions_skip_and_returns_to_selector(monkeypatch, tmp_path, backend):
    replay_activity_manual_selector(monkeypatch, tmp_path, backend, raw=True)


def replay_activity_manual_selector(monkeypatch, tmp_path, backend, *, raw):
    if raw is True:
        _forbid_canvas(monkeypatch)
    select = Stage(
        "activity_select_pending",
        _frame("epic7_activity_story", "select_pending"),
        (_click("start_activity_story", STORY_BUTTON),),
    )
    story = Stage(
        "activity_story_skip",
        _frame("epic7_side_story", "story_skip"),
        (_click("skip", (1820, 35, 1975, 150)),),
    )
    confirm = Stage(
        "activity_skip_confirm",
        _frame("epic7_side_story", "skip_confirm"),
        (_click("skip_confirm", (700, 650, 1300, 950)),),
    )
    stages = (select, story, confirm, select, story, confirm, Stage("finished", select.frame))
    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "activity_story", stages, backend=backend,
        max_cycles=None, runtime_content_capture=True, raw_landscape_capture=raw,
    )
    assert result.completed_cycles == 1
    assert result.resource_exhausted is True and result.closeout_warning is None
    assert [action for _, action in observed] == ["start_activity_story", "skip", "skip_confirm"] * 2
    assert any("未确认活动剧情推进" in line for line in logs)
    assert not any("本期活动剧情已看完" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
def test_side_story_original_exhausted_resumes_and_returns_to_lobby(monkeypatch, tmp_path, backend):
    replay_side_story_exhausted(monkeypatch, tmp_path, backend, raw=True)


def replay_side_story_exhausted(monkeypatch, tmp_path, backend, *, raw):
    if raw is True:
        _forbid_canvas(monkeypatch)
    stages = _closeout(Stage("exhausted_prep", _frame("epic7_side_story", "exhausted_prep")))
    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "side_story", stages,
        backend=backend, max_cycles=None, runtime_content_capture=True, raw_landscape_capture=raw,
    )
    assert result.completed_cycles == 0 and result.resource_exhausted is True
    assert [action for _, action in observed] == ["open-quick-menu", "go-tavern"]
    assert any("次数已用尽" in line or "可入场次数已全部耗尽" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
def test_side_story_original_period_actions_keep_physical_targets(backend):
    from dataclasses import replace
    from auto_game_unified.games.epic7.side_story import SideStoryStateMachine

    with matcher.matching_backend(backend):
        legacy = SideStoryStateMachine(templates())
        native = SideStoryStateMachine(templates(), content_pixels=True)
        for name in PERIOD:
            frame = fixture(name)
            expected = legacy.next_action(frame)
            actual = native.next_action(frame_geometry.render_view(frame))
            if expected is not None and expected.name in ("skip", "skip_confirm"):
                expected = replace(expected, point=frame_geometry.to_render_point(expected.point), content_pixels=True)
            assert actual == expected, name
        assert legacy.completed_cycles == native.completed_cycles == 4
        assert legacy.state is native.state


@pytest.mark.parametrize("backend", BACKENDS)
def test_activity_original_keeps_battle_clear_distinct_from_cutscene_clear(backend):
    spec = get_mode("activity_story")
    assert spec.build_content_machine is not None
    with matcher.matching_backend(backend):
        machine = spec.build_content_machine(TEMPLATES, spec.default_state)
        assert isinstance(machine, ActivityStoryStateMachine)
        battle = frame_geometry.render_view(_frame("epic7_activity_story", "battle_clear_live_20261031"))
        assert machine._locate(battle, "battle_clear") is not None
        scene = frame_geometry.render_view(_frame("epic7_side_story", "story_clear"))
        assert machine._locate(scene, "battle_clear") is None
