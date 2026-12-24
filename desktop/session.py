"""会话存档：保存用户选择、次数、后端、输入通道、参数、窗口与上次结果。

不可用的文件返回 None；路线名和轮次按 MODE_SPECS 清洗，参数按路线声明处理。
不保存路线状态机进度，接力由当前游戏画面识别决定。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from auto_game_unified.core.adb_connection import AdbConnection
from auto_game_unified.core.pc_window import (
    PC_INPUT_BACKGROUND,
    PC_INPUT_MODES,
)

from auto_game_unified.games.epic7.route_options import CUSTOM_COUNT_MAX

SESSION_FILENAME = "session.json"
SESSION_VERSION = 2


@dataclass(frozen=True)
class LastRun:
    """上一次运行的结果摘要。``at`` 是给人看的时间串，不是时间戳。"""

    at: str
    summary: str
    exit_code: int | None = None
    # 结果卡的逐条明细（多行文本）。旧存档没有这个字段，读成空串即可。
    details: str = ""
    report_name: str | None = None


@dataclass(frozen=True)
class SessionState:
    """界面需要记住的全部东西。字段全是**界面视角**，与路线实现无关。"""

    # 勾选是**有序**的（勾选先后 = 执行顺序），所以是 tuple 而不是 set。
    selection: tuple[str, ...] = ()
    cycles: Mapping[str, int] = field(default_factory=dict)
    backend: str = "emulator"
    # PC 输入通道随会话保存，非法值回落为 background。
    pc_input_mode: str = PC_INPUT_BACKGROUND
    last_run: LastRun | None = None
    # 路线参数映射：{路线名: {参数名: 值}}，由路线声明解释。
    params: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    # 窗口位置与大小：``{"x", "y", "w", "h"}``。None = 还没记过，用默认摆放。
    window: Mapping[str, int] | None = None
    # 游戏便签为一条；读取多条存档时合并，空串表示未填写。
    todos: tuple[str] = ("",)
    # 悬浮球最后停放的位置：``{"x", "y"}``（允许负坐标，多显示器）。None = 默认右上角。
    ball_pos: Mapping[str, int] | None = None
    # 跑完是否读取支线倒计时 / 月光剧场免费状态（「游戏提醒」开关）。
    # 缺少此字段时默认开启。
    countdown_reminder: bool = True
    adb_connection: AdbConnection = field(default_factory=AdbConnection)


def run_report_name(raw: object) -> str | None:
    """Accept only the filename of a generated run archive, never a path."""
    if isinstance(raw, str) and re.fullmatch(
        r"E7-(?:latest-)?[0-9]{8}-[0-9]{4}-[0-9A-F]{4}\.zip", raw
    ):
        return raw
    return None


def session_path(root: Path) -> Path:
    """会话文件的位置：与 consent.json / 日志同一个运行产物根。"""
    return Path(root) / SESSION_FILENAME


def _clean_selection(raw: object, specs: Mapping[str, Any]) -> tuple[str, ...]:
    """勾选名：只留已知路线，重复的只算第一次（顺序就是执行顺序）。"""
    selection: list[str] = []
    if isinstance(raw, list):
        for name in raw:
            if isinstance(name, str) and name in specs and name not in selection:
                selection.append(name)
    return tuple(selection)


def _clean_cycles(raw: object, specs: Mapping[str, Any]) -> dict[str, int]:
    """次数：只读路线、越界值一律退回该路线的默认值 —— 不让坏文件带出非法状态。"""
    from auto_game_unified.games.epic7.modes import OFFLINE_ROUTES

    cycles: dict[str, int] = {}
    if isinstance(raw, dict):
        for name, value in raw.items():
            spec = specs.get(name) if isinstance(name, str) else None
            if spec is None or isinstance(value, bool) or not isinstance(value, int):
                continue
            if (not spec.cycles_editable or value < spec.min_cycles
                or (name not in OFFLINE_ROUTES and value > CUSTOM_COUNT_MAX)):
                cycles[name] = spec.default_cycles
            else:
                cycles[name] = value
    return cycles


def _clean_params(raw: object, specs: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """路线参数：**只搬不解释** —— 哪些参数有意义由路线自己说了算。"""
    params: dict[str, dict[str, Any]] = {}
    if isinstance(raw, dict):
        for name, value in raw.items():
            if isinstance(name, str) and name in specs and isinstance(value, dict):
                params[name] = dict(value)
    return params


TODO_SLOTS = 1
TODO_MAX_CHARS = 60


def clean_todos(raw: object) -> tuple[str]:
    """将字符串或序列中的有效字符串按「、」合并为一条便签。

    截断至 TODO_MAX_CHARS；无有效字符串时返回空便签，避免损坏的存档影响界面。
    """
    parts: list[str] = []
    if isinstance(raw, str):
        parts = [raw]
    elif isinstance(raw, (list, tuple)):
        parts = [item for item in raw if isinstance(item, str)]
    merged = "、".join(part for part in parts if part)[:TODO_MAX_CHARS]
    return (merged,)


def load(path: Path) -> SessionState | None:
    """读出上次的状态；任何不可用的情形一律返回 ``None``（约定 1）。"""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None

    # 延迟 import：与 worker.py 同一个理由（desktop ⇄ games 不要在这个层面互相拉）。
    from auto_game_unified.games.epic7.modes import MODE_SPECS

    selection = _clean_selection(payload.get("selection"), MODE_SPECS)
    cycles = _clean_cycles(payload.get("cycles"), MODE_SPECS)
    params = _clean_params(payload.get("params"), MODE_SPECS)

    backend = payload.get("backend")
    if not isinstance(backend, str) or not backend:
        backend = "emulator"

    # 仅接受已登记输入通道；缺失或非法值回落为 background。
    # 仅当前会话格式中的显式前台选择允许占用鼠标。
    raw_input_mode = payload.get("pc_input_mode") if payload.get("version") == SESSION_VERSION else None
    pc_input_mode = (
        raw_input_mode
        if isinstance(raw_input_mode, str) and raw_input_mode in PC_INPUT_MODES
        else PC_INPUT_BACKGROUND
    )

    last_run: LastRun | None = None
    raw_last = payload.get("last_run")
    if isinstance(raw_last, dict):
        at = raw_last.get("at")
        summary = raw_last.get("summary")
        if isinstance(at, str) and isinstance(summary, str):
            code = raw_last.get("exit_code")
            details = raw_last.get("details")
            last_run = LastRun(
                at=at,
                summary=summary,
                exit_code=code if isinstance(code, int) else None,
                details=details if isinstance(details, str) else "",
                report_name=run_report_name(raw_last.get("report_name")),
            )

    window: dict[str, int] | None = None
    raw_window = payload.get("window")
    if isinstance(raw_window, dict):
        try:
            candidate = {key: int(raw_window[key]) for key in ("x", "y", "w", "h")}
        except (KeyError, TypeError, ValueError):
            candidate = None
        # 太小的尺寸当成坏数据（可能是没写完整就退出）。
        if candidate is not None and candidate["w"] > 200 and candidate["h"] > 150:
            window = candidate

    # 开关只认真正的布尔值；手改坏的其它值退回默认「开启」。
    raw_reminder = payload.get("countdown_reminder")
    countdown_reminder = raw_reminder if isinstance(raw_reminder, bool) else True

    ball_pos: dict[str, int] | None = None
    raw_ball = payload.get("ball_pos")
    if isinstance(raw_ball, dict):
        try:
            ball_pos = {"x": int(raw_ball["x"]), "y": int(raw_ball["y"])}
        except (KeyError, TypeError, ValueError):
            ball_pos = None

    raw_connection = payload.get("adb_connection")
    connection = AdbConnection()
    if isinstance(raw_connection, dict):
        try:
            if raw_connection.get("discovery_brand") or raw_connection.get("install_directory"):
                connection = AdbConnection.guided(
                    raw_connection.get("discovery_brand", ""), raw_connection.get("install_directory", ""),
                )
            else:
                connection = AdbConnection.manual(
                    raw_connection.get("adb_path", ""), raw_connection.get("serial", ""),
                    raw_connection.get("server_port"),
                )
        except (AttributeError, TypeError, ValueError):
            pass

    return SessionState(
        selection=selection,
        cycles=cycles,
        backend=backend,
        pc_input_mode=pc_input_mode,
        last_run=last_run,
        params=params,
        window=window,
        todos=clean_todos(payload.get("todos")),
        ball_pos=ball_pos,
        countdown_reminder=countdown_reminder,
        adb_connection=connection,
    )


def save(path: Path, state: SessionState) -> None:
    """原子写：先写 ``.tmp`` 再替换，避免中途断电留下半个文件。"""
    payload = {
        "version": SESSION_VERSION,
        "selection": list(state.selection),
        "cycles": dict(state.cycles),
        "backend": state.backend,
        "pc_input_mode": state.pc_input_mode,
        "params": {name: dict(value) for name, value in state.params.items()},
        "window": dict(state.window) if state.window is not None else None,
        "todos": list(state.todos),
        "ball_pos": dict(state.ball_pos) if state.ball_pos is not None else None,
        "countdown_reminder": bool(state.countdown_reminder),
        "adb_connection": {
            "adb_path": state.adb_connection.adb_path,
            "serial": state.adb_connection.serial,
            "server_port": state.adb_connection.server_port,
            "discovery_brand": state.adb_connection.discovery_brand,
            "install_directory": state.adb_connection.install_directory,
        },
        "last_run": (
            None
            if state.last_run is None
            else {
                "at": state.last_run.at,
                "summary": state.last_run.summary,
                "exit_code": state.last_run.exit_code,
                "details": state.last_run.details,
                "report_name": run_report_name(state.last_run.report_name),
            }
        ),
    }
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        temporary.replace(target)
    except OSError:
        # 写不进去（只读目录、磁盘满）不该让用户连任务都开不了 —— 约定 1 的同一条理由。
        return
