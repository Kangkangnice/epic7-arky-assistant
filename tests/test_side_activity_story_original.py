"""Recorded Side Story and Activity Story behavior on the original-frame Runtime."""

import json
from dataclasses import asdict
from enum import Enum
from pathlib import Path
from unittest.mock import Mock

import pytest

from auto_game_unified import main
from auto_game_unified.core import matcher, telemetry_poc
from auto_game_unified.core.runtime import ManualStop, Runtime
from auto_game_unified.desktop.run_progress import extract_run_result, parse_result_details
from auto_game_unified.games.epic7.activity_story import (
    ActivityStoryRunner, ActivityStoryStateMachine,
)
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


def replay_activity_manual_selector(monkeypatch, tmp_path, backend):
    select = Stage(
        "activity_select_pending",
        _frame("epic7_activity_story", "select_pending"),
        (_click("start_activity_story", STORY_BUTTON),),
    )
    story = Stage(
        "activity_story_skip",
        _frame("epic7_side_story", "story_skip"),
        (_click("skip", (1820, 0, 1919, 98)),),
    )
    confirm = Stage(
        "activity_skip_confirm",
        _frame("epic7_side_story", "skip_confirm"),
        (_click("skip_confirm", (700, 598, 1300, 898)),),
    )
    stages = (select, story, confirm, select, story, confirm, Stage("finished", select.frame))
    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "activity_story", stages, backend=backend,
        max_cycles=None,
    )
    assert result.completed_cycles == 1
    assert result.resource_exhausted is True and result.closeout_warning is None
    assert result.natural_end is False
    assert [action for _, action in observed] == ["start_activity_story", "skip", "skip_confirm"] * 2
    assert any("未确认活动剧情推进" in line for line in logs)
    assert not any("本期活动剧情已看完" in line for line in logs)
    return result


def _assert_activity_cli_result(
    monkeypatch, capsys, backend, result, expected_status, expected_event, expected_exit,
):
    """Report an actual replay result through the real single-route CLI and consumers."""
    def run_mode(**kwargs):
        assert kwargs["spec"] is get_mode("activity_story")
        assert kwargs["max_cycles"] == 99
        assert kwargs["dry_run"] is False
        if isinstance(result, ManualStop):
            raise result
        return result

    # Only external consumers are substituted; no device or production telemetry/QQ sends.
    session = Mock()
    session.offer.return_value = True
    telemetry = telemetry_poc.RouteTelemetry(session, backend)
    qq = Mock()
    monkeypatch.setattr(main, "run_mode", run_mode)
    monkeypatch.setattr(main, "_pc_live_precondition", lambda _backend: None)
    monkeypatch.setattr(main, "send_qqbot_c2c", qq)
    monkeypatch.setattr(telemetry_poc, "route_session", lambda *_: telemetry)
    monkeypatch.setattr(telemetry_poc, "close", lambda: None)

    assert main.main([
        "--mode", "activity_story", "--live", "--confirm", "RUN", "--window-backend", backend,
    ]) == expected_exit
    summary, details = extract_run_result(capsys.readouterr().out.splitlines())
    assert summary is not None
    rows, _headline, _extra = parse_result_details(details)
    assert len(rows) == 1
    assert rows[0].label == "活动剧情" and rows[0].status == expected_status
    if expected_status == "已停止":
        assert "已停止" in summary
        qq.assert_not_called()
    else:
        expected_mark = "✓" if expected_status == "完成" else "未完成"
        assert expected_mark in summary
        qq.assert_called_once()
        assert f"• 活动剧情\n{expected_status}" in qq.call_args.args[1]
        assert rows[0].meta.startswith(
            f"{result.completed_cycles}{'/99' if expected_status == '未完成' else ''} 段"
        )
    start, end = session.offer.call_args_list
    assert start.args[0] == "route_start" and end.args[0] == "route_end"
    assert start.kwargs["route_id"] == end.kwargs["route_id"] == "activity_story"
    assert start.kwargs["execution_id"] == end.kwargs["execution_id"]
    assert end.kwargs["result"] == expected_event
    assert end.kwargs["error_category"] == "none"


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("finish_after_segments", [False, True])
def test_activity_story_confirmed_natural_end_report(
    monkeypatch, tmp_path, capsys, backend, finish_after_segments,
):
    """Free-ticket evidence is required; no further clicks and no 99-segment requirement."""
    free = Stage(
        "already_watched", _frame("epic7_side_story", "pc_watch_story_list_live_20261129"),
    )
    stages = (free,)
    if finish_after_segments:
        select = Stage(
            "activity_select_pending", _frame("epic7_activity_story", "select_pending"),
            (_click("start_activity_story", STORY_BUTTON),),
        )
        story = Stage(
            "activity_story_skip", _frame("epic7_side_story", "story_skip"),
            (_click("skip", (1820, 0, 1919, 98)),),
        )
        confirm = Stage(
            "activity_skip_confirm", _frame("epic7_side_story", "skip_confirm"),
            (_click("skip_confirm", (700, 598, 1300, 898)),),
        )
        stages = (select, story, confirm, select, story, confirm, free)
    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "activity_story", stages, backend=backend, max_cycles=99,
    )
    assert result.completed_cycles == int(finish_after_segments)
    assert result.resource_exhausted is True
    assert [action for _, action in observed] == (
        ["start_activity_story", "skip", "skip_confirm"] * 2 if finish_after_segments else []
    )
    assert any("停止=本期活动剧情已看完" in line for line in logs)
    assert result.resource_reason == "本期活动剧情已看完：右下角按钮已不再消耗票"
    assert result.natural_end is True
    _assert_activity_cli_result(monkeypatch, capsys, backend, result, "完成", "normal_end", 2)


@pytest.mark.parametrize("backend", BACKENDS)
def test_activity_story_unconfirmed_report_is_incomplete(monkeypatch, tmp_path, capsys, backend):
    result = replay_activity_manual_selector(monkeypatch, tmp_path, backend)
    _assert_activity_cli_result(
        monkeypatch, capsys, backend, result, "未完成", "resource_limited", 2,
    )


@pytest.mark.parametrize("backend", BACKENDS)
def test_activity_story_resource_budget_stop_is_incomplete(monkeypatch, tmp_path, capsys, backend):
    """Use a real stamina-popup frame and exhaust the shared budget in test setup."""
    initialize = ActivityStoryRunner.__init__

    def with_exhausted_budget(self, *args, **kwargs):
        initialize(self, *args, **kwargs)
        self.machine.stamina_budget.limit = 0

    monkeypatch.setattr(ActivityStoryRunner, "__init__", with_exhausted_budget)
    stages = (Stage(
        "stamina_popup", _frame("epic7_activity_story", "stamina_popup_live_20261031"),
    ),)
    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "activity_story", stages, backend=backend, max_cycles=99,
    )
    assert result.completed_cycles == 0
    assert result.resource_exhausted is True and result.natural_end is False
    assert observed == []
    assert any("停止=生命之叶耗尽" in line for line in logs)
    assert result.resource_reason == "生命之叶消耗 0 片"
    _assert_activity_cli_result(
        monkeypatch, capsys, backend, result, "未完成", "resource_limited", 2,
    )


@pytest.mark.parametrize("backend", BACKENDS)
def test_activity_story_manual_stop_is_not_completion(monkeypatch, tmp_path, capsys, backend):
    """Use the real Runtime stop gate: observed game state has not been accepted."""
    spec = get_mode("activity_story")
    runtime = Runtime(
        lambda: pytest.fail("capture after manual stop"),
        lambda _point: pytest.fail("input after manual stop"),
        stop_requested=lambda: True,
    )
    monkeypatch.setattr(main, "_build_runtime", lambda *_args, **_kwargs: runtime)
    monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
    with pytest.raises(ManualStop) as caught:
        main.run_mode(
            spec=spec, dry_run=False, max_cycles=99, start_state=spec.default_state,
            window_backend=backend, sleep=lambda _seconds: None,
        )
    _assert_activity_cli_result(
        monkeypatch, capsys, backend, caught.value, "已停止", "user_stop", 130,
    )


def replay_side_story_exhausted(monkeypatch, tmp_path, backend):
    stages = _closeout(Stage("exhausted_prep", _frame("epic7_side_story", "exhausted_prep")))
    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "side_story", stages,
        backend=backend, max_cycles=None,
    )
    assert result.completed_cycles == 0 and result.resource_exhausted is True
    assert [action for _, action in observed] == ["open-quick-menu", "go-tavern"]
    assert any("次数已用尽" in line or "可入场次数已全部耗尽" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
def test_side_story_original_period_actions_keep_physical_targets(backend):
    from auto_game_unified.games.epic7.side_story import SideStoryStateMachine

    def normalize(value):
        if isinstance(value, Enum):
            return value.value
        if isinstance(value, dict):
            return {k: normalize(v) for k, v in value.items()}
        if isinstance(value, (tuple, list)):
            return [normalize(v) for v in value]
        return value

    expectations = Path(__file__).parent / "fixtures/epic7_side_story/original_period_expectations.json"
    expected = json.loads(expectations.read_text(encoding="utf-8"))[backend]
    with matcher.matching_backend(backend):
        native = SideStoryStateMachine(templates())
        observed = []
        for name in PERIOD:
            action = native.next_action(fixture(name))
            observed.append({
                "frame": name, "action": normalize(asdict(action)) if action else None,
                "state": native.state.value, "completed": native.completed_cycles,
            })
        assert observed == expected
        assert native.completed_cycles == 4


@pytest.mark.parametrize("backend", BACKENDS)
def test_activity_original_keeps_battle_clear_distinct_from_cutscene_clear(backend):
    spec = get_mode("activity_story")
    with matcher.matching_backend(backend):
        machine = spec.build_machine(TEMPLATES, spec.default_state)
        assert isinstance(machine, ActivityStoryStateMachine)
        battle = _frame("epic7_activity_story", "battle_clear_live_20261031")
        assert machine._locate(battle, "battle_clear") is not None
        scene = _frame("epic7_side_story", "story_clear")
        assert machine._locate(scene, "battle_clear") is None
