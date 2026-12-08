"""以游戏昵称标识账号并按账号划分数据目录。

昵称由 games/epic7/account_profile.py 识别；本模块只负责账号上下文和文件路径。
未识别账号时使用调用方指定的默认文件。目录名过滤非法字符、路径片段及保留名；
界面展示与目录命名分开。改名产生独立数据目录，等级只用于展示。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from auto_game_unified.core.data_paths import data_root

ACCOUNTS_DIRNAME = "accounts"
LAST_FILENAME = "last_account.json"
MAX_NAME_LEN = 32
# 当前运行的账号及等级由进程环境提供，供各路线共享。
ACCOUNT_ENV = "EPIC7_ACCOUNT"
ACCOUNT_RANK_ENV = "EPIC7_ACCOUNT_RANK"

# Windows 不允许出现在文件名里的字符。昵称里出现就把它们换成下划线。
_ILLEGAL = '<>:"/\\|?*'
# 保留设备名：即使在目录里也建不出来（CON 会变成控制台设备）。
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def normalize(name: object) -> str:
    """把玩家昵称变成可以作为目录名的形式；净化后为空 ⇒ 返回空串（当未识别）。

    ⚠️ 只做「能不能安全建目录」这一件事：不转小写、不去重音、不做音译。
    多做一步转换就等于给同一个号造出第二个目录，那正是要避免的混乱。
    """

    if not isinstance(name, str):
        return ""
    text = name.strip()
    if not text:
        return ""
    cleaned = "".join("_" if ch in _ILLEGAL or ord(ch) < 32 else ch for ch in text)
    # ``..`` 会被当成「上一级目录」；换成下划线后仍保持可读。
    cleaned = cleaned.replace("..", "__")
    # Windows 会悄悄吃掉结尾的点和空格，导致「看起来一样、实际两个目录」。
    cleaned = cleaned.rstrip(". ")
    cleaned = cleaned.strip()
    if not cleaned:
        return ""
    # 净化之后只剩占位下划线（``..`` / ``///`` 这类）⇒ 没有区分度，按未识别处理：
    # 否则两个不同的符号昵称会落到同一个 ``__`` 目录里，正好是要避免的混乱。
    if not cleaned.strip("_"):
        return ""
    if cleaned.upper() in _RESERVED:
        cleaned = f"_{cleaned}"
    return cleaned[:MAX_NAME_LEN]


def current_account() -> str:
    """这一趟运行登录的是谁；未识别（或还没读）返回空串。

    ⚠️ 读的是进程级环境变量，**不是** ``last_account.json``：那个文件说的是
    「上一次跑的是谁」，而这里要的是「我正在跑的是谁」，两者在换号那一刻会不同。
    """

    return normalize(os.environ.get(ACCOUNT_ENV, ""))


def current_rank() -> str:
    """与 ``current_account`` 同源的账号等级；只用于显示，不参与任何判据。"""

    return str(os.environ.get(ACCOUNT_RANK_ENV, "") or "")


def set_current(account: object, rank: str = "") -> None:
    """把「这次是谁」写进进程环境；``account`` 为空表示未识别（会清掉等级）。"""

    cleaned = normalize(account)
    os.environ[ACCOUNT_ENV] = cleaned
    os.environ[ACCOUNT_RANK_ENV] = str(rank or "") if cleaned else ""


def account_dir(name: object) -> Path | None:
    """该账号的数据目录；未识别时返回 ``None``（调用方据此走老路径）。"""

    cleaned = normalize(name)
    if not cleaned:
        return None
    return data_root() / ACCOUNTS_DIRNAME / cleaned


def account_file(name: object, filename: str, *, fallback: Path) -> Path:
    """返回账号数据文件路径；未识别时返回调用方指定的 fallback。"""

    directory = account_dir(name)
    return fallback if directory is None else directory / filename


def save_last(name: object, rank: str = "") -> Path:
    """记下「最近一次运行是谁」，只给界面展示用（便签要写明这读数属于谁）。

    单独一个指针文件，而不是把账号写进倒计时文件：读数可能读不到（那趟没有
    倒计时），但「这次是谁」依然成立，两者生命周期不同。
    """

    path = data_root() / LAST_FILENAME
    payload = {"account": str(name or ""), "rank": str(rank or "")}
    try:
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass
    return path


def load_last() -> dict[str, Any] | None:
    """读回「最近一次运行是谁」；没有/读坏返回 ``None``（界面按未识别显示）。"""

    path = data_root() / LAST_FILENAME
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None
