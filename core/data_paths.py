"""运行产物（日志、诊断、导出）写到哪个目录。

为什么不能写安装目录：程序可能被装进 ``Program Files``，那里对普通用户是只读的，
日志一开就抛 ``PermissionError``，用户看到的现象是「双击没反应」。所以打包版必须把
运行产物放到用户目录。

规则（优先级从高到低）：

1. ``EPIC7_DATA_DIR`` —— 显式指定。测试与排障用它，行为完全可预期；
2. 打包运行（PyInstaller 会把 ``sys.frozen`` 置真）—— ``%LOCALAPPDATA%\\ArkyAssistant``；
3. 源码运行 —— 包目录本身。

改名前的运行产物在 ``%LOCALAPPDATA%\\Epic7AutoAssistant``。新目录尚未建立而旧目录
已存在时继续沿用旧目录：只换名字不该让用户的会话存档、日志与诊断突然"消失"。
用户手动把旧目录改名为 ``ArkyAssistant`` 之后即自动切换，不需要改代码。

runtime_logs 存放过程日志；正式诊断会话使用 diagnostic_sessions 临时 ZIP 与 reports
归档，runtime_diagnostics 保留直接嵌入 Runtime 的旧式诊断及兼容读取。目录职责见
INCIDENT_TRIAGE。打包版数据根与模板/安装目录独立；源码默认使用包目录。
"""

from __future__ import annotations

import os
from pathlib import Path
import sys

APP_DIR_NAME = "ArkyAssistant"
LEGACY_APP_DIR_NAME = "Epic7AutoAssistant"
DATA_DIR_ENV = "EPIC7_DATA_DIR"


def data_root() -> Path:
    """运行产物的根目录。不创建目录，只回答「在哪」。"""
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        return Path(override).expanduser()
    if getattr(sys, "frozen", False):
        local = _local_app_data()
        preferred = local / APP_DIR_NAME
        legacy = local / LEGACY_APP_DIR_NAME
        if not preferred.exists() and legacy.is_dir():
            return legacy
        return preferred
    return package_root()


def package_root() -> Path:
    """``auto_game_unified`` 包目录：模板与代码所在位置。"""
    return Path(__file__).resolve().parents[1]


def _local_app_data() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local)
    return Path.home() / "AppData" / "Local"
