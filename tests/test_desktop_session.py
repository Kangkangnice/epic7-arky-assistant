"""会话存档：读坏了不许崩、非法值要被挡回去。

这些用例守的是 ``desktop/session.py`` 开头那三条约定 —— 尤其是第 1 条：
**存档出问题不能影响助手启动**，否则用户为了「记住上次勾选」付出打不开程序的代价。
"""

import json
from pathlib import Path

from auto_game_unified.desktop import session
from auto_game_unified.games.epic7.modes import MODE_SPECS, OFFLINE_ROUTES


def _write(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_missing_file_returns_none(tmp_path: Path) -> None:
    assert session.load(tmp_path / "session.json") is None


def test_broken_json_returns_none(tmp_path: Path) -> None:
    path = tmp_path / "session.json"
    path.write_text("{ 这不是 json", encoding="utf-8")
    assert session.load(path) is None


def test_non_dict_payload_returns_none(tmp_path: Path) -> None:
    path = _write(tmp_path / "session.json", ["arena"])
    assert session.load(path) is None


def test_round_trip_keeps_every_field(tmp_path: Path) -> None:
    path = tmp_path / "session.json"
    state = session.SessionState(
        selection=("arena", "sanctuary"),
        cycles={"arena": 3},
        backend="pc",
        last_run=session.LastRun(
            at="2026-10-22 19:40", summary="竞技场 ✓ / 圣域 ✓", exit_code=0,
            report_name="E7-20261022-1940-ABCD.zip",
        ),
        params={"arena": {"only_npc": True}},
    )

    session.save(path, state)
    loaded = session.load(path)

    assert loaded == state


def test_last_run_details_round_trip(tmp_path: Path) -> None:
    """结果卡的逐条明细要能跟着存档回来，下次打开软件还看得到。"""
    path = tmp_path / "session.json"
    state = session.SessionState(
        last_run=session.LastRun(
            at="2026-11-12 09:40",
            summary="竞技场 ✓ / 刷书签 ✓",
            exit_code=0,
            details="共 2 条 · 做完 2 条\n竞技场 · 完成 · 10/10 轮",
        )
    )

    session.save(path, state)
    loaded = session.load(path)

    assert loaded == state
    assert loaded is not None
    assert loaded.last_run is not None
    assert "竞技场 · 完成" in loaded.last_run.details


def test_old_last_run_without_details_still_loads(tmp_path: Path) -> None:
    """旧存档没有 details 字段：回落成空，界面显示那一行老摘要。"""
    path = _write(
        tmp_path / "session.json",
        {"last_run": {"at": "2026-11-11 19:40", "summary": "竞技场 ✓", "exit_code": 0}},
    )

    loaded = session.load(path)

    assert loaded is not None
    assert loaded.last_run is not None
    assert loaded.last_run.details == ""


def test_run_report_filename_cannot_point_to_another_directory() -> None:
    assert session.run_report_name("E7-latest-20261022-1940-ABCD.zip")
    assert session.run_report_name("../E7-20261022-1940-ABCD.zip") is None
    assert session.run_report_name(r"C:\logs\E7-20261022-1940-ABCD.zip") is None
    assert session.run_report_name("epic7-arena-diagnostics.zip") is None


def test_retired_story_star_is_removed_from_saved_selection_cycles_and_params(tmp_path: Path):
    path = _write(tmp_path / "session.json", {
        "selection": ["story_star", "story", "arena"],
        "cycles": {"story_star": 1, "arena": 3},
        "params": {"story_star": {"stamina_enabled": True}, "story": {"stamina_enabled": False}},
    })
    loaded = session.load(path)
    assert loaded is not None
    assert loaded.selection == ("story", "arena")
    assert loaded.cycles == {"arena": 3}
    assert loaded.params == {"story": {"stamina_enabled": False}}


def test_unknown_route_dropped_and_duplicates_collapsed(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "session.json",
        {"selection": ["arena", "不存在的路线", "arena", "sanctuary"]},
    )
    loaded = session.load(path)
    assert loaded is not None
    assert loaded.selection == ("arena", "sanctuary")


def test_retired_route_is_cleaned_from_old_session(tmp_path: Path) -> None:
    path = _write(tmp_path / "session.json", {
        "selection": ["survivor", "arena"],
        "cycles": {"survivor": 3, "arena": 2},
        "params": {"survivor": {"old": True}, "arena": {"opponent_source": "npc"}},
    })
    loaded = session.load(path)
    assert loaded is not None
    assert loaded.selection == ("arena",)
    assert loaded.cycles == {"arena": 2}
    assert loaded.params == {"arena": {"opponent_source": "npc"}}


def test_both_retired_routes_removed_without_disturbing_current_tasks(tmp_path: Path):
    path = _write(tmp_path / "session.json", {
        "selection": ["survivor", "arena", "story_star", "story", "arena"],
        "cycles": {"survivor": 3, "story_star": 1, "arena": 2},
        "params": {
            "survivor": {"old": True},
            "story_star": {"stamina_enabled": True},
            "arena": {"opponent_source": "npc"},
            "story": {"stamina_enabled": False},
        },
        "last_run": {"at": "2026-12-01", "summary": "历史任务已完成", "exit_code": 0},
    })
    loaded = session.load(path)
    assert loaded is not None
    assert loaded.selection == ("arena", "story")
    assert loaded.cycles == {"arena": 2}
    assert loaded.params == {
        "arena": {"opponent_source": "npc"},
        "story": {"stamina_enabled": False},
    }
    assert loaded.last_run is not None and loaded.last_run.summary == "历史任务已完成"


def test_cycles_out_of_range_fall_back_to_default(tmp_path: Path) -> None:
    editable = next(spec for spec in MODE_SPECS.values() if spec.cycles_editable)
    fixed = next(spec for spec in MODE_SPECS.values() if not spec.cycles_editable)
    path = _write(
        tmp_path / "session.json",
        {"cycles": {editable.name: editable.min_cycles - 5, fixed.name: 99}},
    )

    loaded = session.load(path)

    assert loaded is not None
    # 越界 → 回默认；「次数不可编辑」的路线被改成 99 → 也回默认。
    assert loaded.cycles[editable.name] == editable.default_cycles
    assert loaded.cycles[fixed.name] == fixed.default_cycles


def test_custom_cycle_limit_round_trip_and_fixed_defaults(tmp_path: Path) -> None:
    path = tmp_path / "session.json"
    for count in (999, 9999, 10000):
        state = session.SessionState(cycles={name: count for name in MODE_SPECS})
        session.save(path, state)
        loaded = session.load(path)
        assert loaded is not None
        for name, spec in MODE_SPECS.items():
            expected = count if spec.cycles_editable and (name in OFFLINE_ROUTES or count <= 9999) else spec.default_cycles
            assert loaded.cycles[name] == expected


def test_non_int_cycles_ignored(tmp_path: Path) -> None:
    editable = next(spec for spec in MODE_SPECS.values() if spec.cycles_editable)
    path = _write(tmp_path / "session.json", {"cycles": {editable.name: "3"}})
    loaded = session.load(path)
    assert loaded is not None
    assert editable.name not in loaded.cycles


def test_missing_fields_use_defaults(tmp_path: Path) -> None:
    """旧文件 / 手工精简过的文件：缺字段就用默认，不许报错。"""
    path = _write(tmp_path / "session.json", {"version": 1})
    loaded = session.load(path)
    assert loaded is not None
    assert loaded.selection == ()
    assert loaded.cycles == {}
    assert loaded.backend == "emulator"
    assert loaded.last_run is None


def test_unknown_fields_ignored(tmp_path: Path) -> None:
    """未知字段不影响已知会话字段的读取。"""
    path = _write(
        tmp_path / "session.json",
        {"selection": ["arena"], "future_field": {"nested": 1}},
    )
    loaded = session.load(path)
    assert loaded is not None
    assert loaded.selection == ("arena",)


def test_params_for_unknown_route_dropped(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "session.json",
        {"params": {"arena": {"only_npc": True}, "不存在的路线": {"x": 1}}},
    )
    loaded = session.load(path)
    assert loaded is not None
    assert loaded.params == {"arena": {"only_npc": True}}


def test_window_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "session.json"
    session.save(path, session.SessionState(window={"x": 120, "y": 80, "w": 1400, "h": 900}))
    loaded = session.load(path)
    assert loaded is not None
    assert loaded.window == {"x": 120, "y": 80, "w": 1400, "h": 900}


def test_tiny_or_broken_window_discarded(tmp_path: Path) -> None:
    """窗口尺寸太小 / 字段缺失 ⇒ 当作没记过（否则下次开窗会是一条缝）。"""
    for payload in (
        {"x": 0, "y": 0, "w": 50, "h": 40},
        # 能转成数字的字符串是**合理宽容**（手改文件写成 "1400" 就照收）；
        # 真正无法转换的才丢掉。
        {"x": 0, "y": 0, "w": "很宽", "h": 900},
        {"x": 1},
    ):
        path = _write(tmp_path / "session.json", {"window": payload})
        loaded = session.load(path)
        assert loaded is not None
        assert loaded.window is None


def test_input_mode_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "session.json"
    state = session.SessionState(backend="pc", pc_input_mode="background")
    session.save(path, state)
    loaded = session.load(path)
    assert loaded == state
    assert loaded is not None
    assert loaded.pc_input_mode == "background"


def test_bad_input_mode_falls_back_to_background(tmp_path: Path) -> None:
    """手改坏的存档一律退回默认通道（后台），不能把默认反过来。"""
    for raw in ("backgroundd", 1, None, "", ["background"]):
        path = _write(tmp_path / "session.json", {"version": session.SESSION_VERSION, "pc_input_mode": raw})
        loaded = session.load(path)
        assert loaded is not None
        assert loaded.pc_input_mode == "background"


def test_legacy_session_without_input_mode_defaults_to_background(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "session.json", {"selection": ["arena"], "backend": "pc"}
    )
    loaded = session.load(path)
    assert loaded is not None
    assert loaded.pc_input_mode == "background"


def test_only_new_sessions_restore_explicit_foreground(tmp_path: Path) -> None:
    path = _write(tmp_path / "session.json", {"version": 1, "backend": "pc", "pc_input_mode": "foreground"})
    legacy = session.load(path)
    assert legacy is not None
    assert legacy.pc_input_mode == "background"
    state = session.SessionState(backend="pc", pc_input_mode="foreground")
    session.save(path, state)
    assert session.load(path) == state


def test_todos_round_trip(tmp_path: Path) -> None:
    """改了那一条便签，关掉助手再打开还在。"""
    path = tmp_path / "session.json"
    state = session.SessionState(todos=("给暗法刷速度套",))
    session.save(path, state)
    loaded = session.load(path)
    assert loaded == state


def test_legacy_session_without_todos_has_one_empty_slot(tmp_path: Path) -> None:
    path = _write(tmp_path / "session.json", {"selection": ["arena"]})
    loaded = session.load(path)
    assert loaded is not None
    assert loaded.todos == ("",)


def test_legacy_three_todos_are_merged_not_dropped(tmp_path: Path) -> None:
    """读取三条便签时合并内容，保留已填写文本。"""
    path = _write(
        tmp_path / "session.json",
        {"todos": ["新增商店购买", "查攻略", "速度套打铁"]},
    )
    loaded = session.load(path)
    assert loaded is not None
    assert loaded.todos == ("新增商店购买、查攻略、速度套打铁",)


def test_broken_todos_fall_back_to_empty(tmp_path: Path) -> None:
    """手改坏的存档不能让窄条面板打不开，也不能塞进非字符串。"""
    for raw in (42, {"1": "a"}, ["第一", None, 3], None):
        path = _write(tmp_path / "session.json", {"todos": raw})
        loaded = session.load(path)
        assert loaded is not None
        assert all(isinstance(item, str) for item in loaded.todos)
        assert len(loaded.todos) == 1


def test_todos_are_truncated(tmp_path: Path) -> None:
    """只留一条；超长文本截断，免得把窄条撑爆。"""
    path = _write(
        tmp_path / "session.json",
        {"todos": ["甲" * 200, "乙"]},
    )
    loaded = session.load(path)
    assert loaded is not None
    assert loaded.todos == ("甲" * session.TODO_MAX_CHARS,)


def test_ball_pos_round_trip(tmp_path: Path) -> None:
    """球拖到哪儿，下次打开还在哪儿（副屏可以是负坐标）。"""
    path = tmp_path / "session.json"
    state = session.SessionState(ball_pos={"x": -120, "y": 640})
    session.save(path, state)
    loaded = session.load(path)
    assert loaded == state
    assert loaded is not None
    assert loaded.ball_pos == {"x": -120, "y": 640}


def test_broken_ball_pos_discarded(tmp_path: Path) -> None:
    for payload in ({"x": "很左", "y": 1}, {"x": 1}, "右上角", [1, 2]):
        path = _write(tmp_path / "session.json", {"ball_pos": payload})
        loaded = session.load(path)
        assert loaded is not None
        assert loaded.ball_pos is None


def test_countdown_reminder_defaults_on_and_round_trips(tmp_path: Path) -> None:
    """「游戏提醒」默认开；关掉以后下次打开还得是关的（别每开一次就偷偷恢复）。"""
    path = tmp_path / "session.json"

    assert session.SessionState().countdown_reminder is True

    session.save(path, session.SessionState(countdown_reminder=False))
    loaded = session.load(path)

    assert loaded is not None
    assert loaded.countdown_reminder is False


def test_broken_countdown_reminder_falls_back_to_on(tmp_path: Path) -> None:
    """手改坏的存档不能让开关状态说不清：非布尔一律回到默认「开」。"""
    for index, raw in enumerate(("关", 0, 1, None, [])):
        loaded = session.load(_write(tmp_path / f"{index}.json", {"countdown_reminder": raw}))
        assert loaded is not None
        assert loaded.countdown_reminder is True


def test_legacy_connection_configuration_is_ignored_and_removed_on_save(tmp_path):
    from auto_game_unified.core.adb_connection import AdbConnection
    from auto_game_unified.desktop.controller import DesktopController
    from auto_game_unified.desktop.worker import WorkerController

    path = tmp_path / "session.json"
    for old in (
        {"adb_path": str(tmp_path / "adb.exe"), "serial": "127.0.0.1:6520", "server_port": 5038},
        {"discovery_brand": "bluestacks", "install_directory": str(tmp_path / "安装目录")},
        {"adb_path": ["invalid"]},
    ):
        state = session.load(_write(path, {"backend": "emulator", "selection": ["arena"],
                                          "cycles": {"arena": 3}, "adb_connection": old}))
        assert state is not None and state.selection == ("arena",) and state.cycles["arena"] == 3
        controller = DesktopController(worker=WorkerController(repo_parent=tmp_path))
        controller.apply_session(state)
        assert controller.adb_connection == AdbConnection()
        session.save(path, state)
        assert "adb_connection" not in json.loads(path.read_text(encoding="utf-8"))
