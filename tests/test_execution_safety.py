import json
from unittest.mock import Mock

import pytest
import numpy as np

from auto_game_unified import main
from auto_game_unified.core.runtime import ManualStop, Runtime
from auto_game_unified.desktop_qt.app import QtDesktopWindow
from auto_game_unified.games.epic7.route_options import defaults_for


@pytest.mark.parametrize("raw", [
    None, "{", "[]", "{}", '{"story":[]}', '{"story":{"stamina_enabled":"yes"}}',
    '{"story":{"stamina_enabled":1}}',
    '{"story":{"stamina_enabled":"yes","stamina_limit":-1}}',
    '{"story":{"stamina_enabled":"yes","stamina_limit":false}}',
])
def test_invalid_explicit_settings_block_daily_start(tmp_path, raw, monkeypatch):
    path = tmp_path / "params.json"
    if raw is not None:
        path.write_text(raw, encoding="utf-8")
    args = Mock(daily_tasks="story", params_file=str(path), stop_file=None)
    run = Mock(side_effect=AssertionError("任务不应启动"))
    monkeypatch.setattr(main, "run_daily_tasks", run)
    assert main._run_daily_scoped(args) == 1
    run.assert_not_called()


@pytest.mark.parametrize("enabled,limit", [("no", 0), ("yes", 5), ("yes", 0)])
def test_leaf_permission_honors_ui_values(tmp_path, enabled, limit):
    path = tmp_path / "params.json"
    story = {"stamina_enabled": enabled, "stamina_limit": limit}
    path.write_text(json.dumps({"story": story, "community": None}), encoding="utf-8")
    values = main._load_params(str(path), ["story"])["story"]
    actual = main.MODE_SPECS["story"].runner_options(tmp_path, False, values)
    assert actual["stamina_enabled"] == (enabled == "yes")
    assert actual["stamina_limit"] == (limit or None)


def test_stop_survives_logging_failure():
    rt = Runtime(Mock(), Mock(), emit=Mock(side_effect=OSError()), stop_requested=lambda: True)
    with pytest.raises(ManualStop):
        rt.check_stop()


@pytest.mark.parametrize("mode", ["story", "community", "arena", "shop_refresh"])
def test_valid_settings_survive_json(tmp_path, mode):
    path = tmp_path / "params.json"
    path.write_text(json.dumps({mode: defaults_for(mode)}), encoding="utf-8")
    assert main._load_params(str(path), [mode])[mode] == defaults_for(mode)
    assert main._load_params(None, [mode]) == {}


def test_stop_write_error_keeps_watchdog_and_retry():
    ui = Mock(_stop_requested_by_user=False)
    ui.controller.stop.side_effect = [PermissionError(), None]
    QtDesktopWindow._on_stop_clicked(ui)
    assert ui._stop_requested_by_user
    ui._start_stop_watchdog.assert_called_once()
    ui.floating.stop_requested.assert_not_called()
    QtDesktopWindow._on_stop_clicked(ui)
    ui.floating.stop_requested.assert_called_once()
    ui._start_stop_watchdog.assert_called_once()


@pytest.mark.parametrize("method,args", [
    ("click", ((1, 2), "test")), ("click", ((1, 2), "wake-campfire-ui")),
    ("swipe", ((1, 2), (3, 4), 100, "test")),
    ("back", ()),
])
def test_stop_during_logging_blocks_input(method, args):
    send = Mock()
    lines = []
    rt = Runtime(lambda: np.zeros((1080, 1920, 3), np.uint8), send,
                 emit=lines.append, stop_requested=lambda: bool(lines),
                 swipe=send, wake=send, back=send)
    rt.capture()
    lines.clear()
    with pytest.raises(ManualStop):
        getattr(rt, method)(*args)
    lines.clear()
    with pytest.raises(ManualStop):
        rt.check_stop()
    send.assert_not_called()
