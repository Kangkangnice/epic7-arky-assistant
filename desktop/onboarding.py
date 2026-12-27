"""首次启动的风险确认、运行条件与确认记录。

启动时未同意则退出助手，不进入主界面。缺失、损坏或版本不匹配的记录视为未同意。
同意后写入失败仅影响后续启动的确认，本次继续放行并提示保存失败。
「开始使用」即同意，不设二次确认；「暂不使用」或关窗视为未同意。
RISK_POINTS 与 SETUP_POINTS 的事实以 NOTICE.md、SECURITY.md 和 README.md 为准。
Qt 对话框从本模块读取唯一条款来源。
"""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime
import json
import os
from pathlib import Path
from typing import Callable

#: 确认版本。新增义务时递增并重新征得同意；仅放宽义务不要求重新确认。
CONSENT_VERSION = 3

CONSENT_FILENAME = "consent.json"

#: 单栏对话框最小宽度（逻辑像素）；扩大前验证 1366 宽屏幕的可用布局。
DIALOG_WIDTH = 560

RISK_POINTS = (
    "亚卡助手是一款免费开源的游戏自动化工具。",
    "助手通过游戏画面识别与模拟操作实现自动化，不读取或修改游戏内存、网络数据及客户端文件。",
    "为持续优化亚卡助手，我们会以匿名方式统计任务使用情况及运行结果，不收集游戏账号或个人身份信息。",
)
RISK_NOTICE = "使用本工具可能存在账号及游戏资源风险，相关风险由使用者自行承担。"

SETUP_POINTS = (
    "支持 64 位 Windows 10 / 11，适配 PC 客户端与安卓模拟器。",
    "游戏语言需设置为简体中文，仅支持单开游戏。",
    "模拟器分辨率需设置为 1920 × 1080（横屏）。",
    "游戏窗口无需始终保持在前台，但 PC 客户端部分操作可能短暂占用鼠标或切换前台。",
)

PRECAUTIONS = (
    "不要最小化游戏窗口。",
    "任务运行期间不要手动操作游戏。",
    "运行前需确认任务设置及资源消耗上限。",
)


def consent_path(data_root: Path) -> Path:
    """确认记录的落盘位置。跟着 `core/data_paths.py` 走，不在别处再写一份。"""
    return data_root / CONSENT_FILENAME


def has_consent(data_root: Path) -> bool:
    """这份确认记录算不算「已经同意过」。

    只要有任何一处对不上就返回 ``False`` —— 见模块 docstring 第 2 条规矩。
    注意 ``json.JSONDecodeError`` 是 ``ValueError`` 的子类，这里一并接住；
    文件不存在则是 ``OSError``。两种都当作「没同意过」。
    """
    try:
        payload = json.loads(consent_path(data_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(payload, dict):
        return False
    if payload.get("version") != CONSENT_VERSION:
        return False
    return payload.get("accepted") is True


def record_consent(
    data_root: Path,
    *,
    now: Callable[[], datetime] = datetime.now,
) -> bool:
    """把「已同意」写下来。**写失败不算错**，返回 ``False`` 交给调用方记日志。

    先写同目录临时文件再 ``os.replace``：中途断电不会留下一个半截 JSON，
    而半截 JSON 正好会被 `has_consent` 判成「没同意过」——那会把用户绕回对话框。
    """
    path = consent_path(data_root)
    payload = {
        "version": CONSENT_VERSION,
        "accepted": True,
        "accepted_at": now().isoformat(timespec="seconds"),
    }
    temp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temp, path)
    except OSError:
        # 清理失败也只返回 False，读取确认记录时只认最终文件。
        with suppress(OSError):
            temp.unlink(missing_ok=True)
        return False
    return True


def clear_consent(data_root: Path) -> bool:
    """删掉确认记录。文件本来就不在也算成功。"""
    try:
        consent_path(data_root).unlink(missing_ok=True)
    except OSError:
        return False
    return True


__all__ = [
    "CONSENT_VERSION",
    "PRECAUTIONS",
    "RISK_NOTICE",
    "RISK_POINTS",
    "SETUP_POINTS",
    "clear_consent",
    "consent_path",
    "has_consent",
    "record_consent",
]
