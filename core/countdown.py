"""按账号保存支线刷新倒计时和月光剧场免费观览状态。

读数独立于运行进度和手写待办。包含 days、hours 或 minutes、raw、read_at；
ended=True 表示本期到期，moonlight_free=True/False 表示免费观览更新/已用，
None 表示未取得观测。读坏或缺失时返回 None。
账号由 core.account 管理，未识别时使用数据根下的默认文件。
同一账号的有效读数在 24 小时内复用；关闭巡检时由调用方跳过巡检。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from auto_game_unified.core.account import (
    ACCOUNTS_DIRNAME,
    account_file,
    current_account,
    current_rank,
    load_last,
    save_last,
)
from auto_game_unified.core.data_paths import data_root

FILENAME = "side_story_countdown.json"

# 免费观览的便签文案。
# 只在**真读到**时才出现：没走到那一页就不写，绝不拿"没看见"冒充"没有"。
MOONLIGHT_FREE_ON = "月光剧场免费已更新"
MOONLIGHT_FREE_OFF = "月光剧场免费已用"

# 本期到期、可开启新一期。便签汇总行和每日任务汇总行共用，
# 文案只写这一处；读数是 ``{"ended": True, "raw": "开启其他支线故事"}``，没有数字。
ENDED_NOTE = "本期已到期、可开启新支线"
# 便签、每日汇总与「本次跳过」三处共用的前缀，改口径只改这里。
COUNTDOWN_PREFIX = "支线刷新倒计时："

# 同一账号有效读数的最小巡检间隔。
INSPECT_INTERVAL_HOURS = 24


def countdown_path(account: str = "") -> Path:
    """倒计时文件的落点。

    有账号 ⇒ ``accounts/<昵称>/side_story_countdown.json``；
    账号为空 ⇒ 与加账号之前完全相同的路径（单号用户零感知）。
    """

    return account_file(account, FILENAME, fallback=data_root() / FILENAME)


def save_countdown(
    days: int,
    hours: int | None = None,
    raw: str = "",
    moonlight_free: bool | None = None,
    account: str | None = None,
    rank: str | None = None,
    minutes: int | None = None,
) -> Path:
    """写一次读数。``read_at`` 用本机时间，界面直接展示，便于判断是不是今天的。

    ``hours`` / ``minutes`` 二选一，分钟原值落盘，不折算成小时。

    ``account`` / ``rank`` 只用于「这份读数属于谁」，不参与任何业务判断；
    等级随时会变，所以**不**进目录名、也不进文件名。

    ``None``（默认）表示「取这一趟运行的账号」（``core.account.current_account``）：
    调用方不必为「我这条路线怎么拿到账号」发愁 —— 那是进程级上下文，不是路线参数。
    """

    if hours is None and minutes is None:
        raise ValueError("倒计时读数必须带小时或分钟之一，不写假读数")
    account = current_account() if account is None else account
    rank = current_rank() if rank is None else rank
    path = countdown_path(account)
    payload = {
        "account": account,
        "rank": rank,
        "days": int(days),
    }
    if hours is not None:
        payload["hours"] = int(hours)
    if minutes is not None:
        payload["minutes"] = int(minutes)
    if raw:
        payload["raw"] = raw
    else:
        parts = []
        if days:
            parts.append(f"{days}天")
        if hours is not None:
            parts.append(f"{hours}小时")
        if minutes is not None:
            parts.append(f"{minutes}分")
        payload["raw"] = "剩余 " + " ".join(parts)
    payload["moonlight_free"] = moonlight_free
    payload["read_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    if account:
        # 老文件里没有 accounts 目录，第一次写账号才建；建不出来就让异常照旧冒出去，
        # 由调用方兜住（``main._read_period_countdown`` 的契约是「失败不影响整轮」）。
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    save_last(account, rank)
    return path


def load_countdown(account: str = "") -> dict[str, Any] | None:
    """读回上次的读数；没有/读坏返回 None。"""

    path = countdown_path(account)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def save_ended(
    *,
    account: str | None = None,
    rank: str | None = None,
    raw: str = "",
    moonlight_free: bool | None = None,
) -> Path:
    """本期已到期：存一个**没有天数**的标记（``ended``），供便签与底部提醒显示。

    和「读不到」不同：这是读到的正常结论（左下角是「开启其他支线故事」）。
    也不能写成 0 天 0 小时 —— 那是假读数，会盖掉上一份真实倒计时。
    """

    account = current_account() if account is None else account
    rank = current_rank() if rank is None else rank
    path = countdown_path(account)
    payload = {
        "account": account,
        "rank": rank,
        "ended": True,
        "raw": raw or "开启其他支线故事",
        "moonlight_free": moonlight_free,
        "read_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    if account:
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    save_last(account, rank)
    return path


def compact_reminder() -> tuple[str, bool]:
    """底部操作栏那一行：``支线 13天12时 · 月光有免费次数``；返回 ``(文案, 是否高亮)``。

    表述尽量短，「月光剧场」只回答还有没有免费次数；
    **只有**支线倒计时结束（本期到期）才加粗高亮 —— 还有免费次数、新一期已开
    这些正常状态用户自己一眼就看得见，不需要额外强调。
    """

    last = load_last() or {}
    account = str(last.get("account", "") or "")
    payload = load_countdown(account)
    if payload is None:
        return "支线未读取", False
    ended = payload.get("ended") is True
    if ended:
        side = "支线已到期"
    else:
        parts = _reading_parts(payload)
        if parts is None:
            return "支线读数异常", False
        days, hours, minutes = parts
        units = []
        if days:
            units.append(f"{days}天")
        if hours is not None:
            units.append(f"{hours}时")
        if minutes is not None:
            units.append(f"{minutes}分")
        side = "支线 " + "".join(units)
    if payload.get("moonlight_free") is True:
        side = f"{side} · 月光有免费次数"
    elif payload.get("moonlight_free") is False:
        side = f"{side} · 月光无免费次数"
    return side, ended


def recent_reading_note(account: str = "", now: datetime | None = None) -> str | None:
    """同一账号距上次读取不足 24 小时 ⇒ 返回一句「本次跳过」，否则 ``None``。

    同一账号 24 小时内复用有效读数，避免重复进入支线。

    ⚠️ ``read_at`` 缺失或认不出格式一律当作过期：坏时间不能冒充「刚读过」，
    否则读数会永远停在不知道多旧的值上。
    """

    payload = load_countdown(account)
    if not payload:
        return None
    stamp_source = str(payload.get("read_at", ""))
    read_at = _parse_read_at(stamp_source)
    # 到期记录没有 days，也必须参加滚动 24 小时检查，正文使用到期提示。
    body = ENDED_NOTE if payload.get("ended") is True else remaining_text(payload)
    if read_at is None or body is None:
        return None
    age = (now or datetime.now()) - read_at
    if not timedelta(0) <= age < timedelta(hours=INSPECT_INTERVAL_HOURS):
        return None
    stamp = _short_stamp(stamp_source)
    return f"{body}（{stamp} 已读取，本次跳过）{moonlight_suffix(payload)}"


def _parse_read_at(raw: object) -> datetime | None:
    """``YYYY-MM-DD HH:MM`` → ``datetime``；认不出就 ``None``（不猜）。"""

    if not isinstance(raw, str):
        return None
    try:
        return datetime.strptime(raw, "%Y-%m-%d %H:%M")
    except ValueError:
        return None


def countdown_text() -> str:
    """生成便签文案；时间戳省略年份以适应窄布局。

    账号名放在首位，未知时明确显示未识别账号，不能冒充其他账号的读数。
    """

    last = load_last() or {}
    account = str(last.get("account", "") or "")
    rank = str(last.get("rank", "") or "")
    payload = load_countdown(account)
    if not payload:
        return f"{COUNTDOWN_PREFIX}尚未读取"
    read_at = str(payload.get("read_at", ""))
    if payload.get("ended") is True:
        stamp = f"（读取时间 {_short_stamp(read_at)}）" if read_at else ""
        return (
            f"{_owner_prefix(account, rank)}{COUNTDOWN_PREFIX}{ENDED_NOTE}"
            f"{stamp}{moonlight_suffix(payload)}"
        )
    body_text = remaining_text(payload)
    if body_text is not None:
        stamp = f"（读取时间 {_short_stamp(read_at)}）" if read_at else ""
        body = (
            f"{COUNTDOWN_PREFIX}{body_text}{stamp}"
            f"{moonlight_suffix(payload)}"
        )
        return f"{_owner_prefix(account, rank)}{body}"
    return f"{COUNTDOWN_PREFIX}读数异常"


def remaining_text(payload: dict[str, Any] | None) -> str | None:
    """「剩余 N 天 N 小时」/「剩余 N 天 N 分」那半句；读不出数字返回 ``None``。

    分钟与小时各保留原值。
    停止文案（``SideStoryCountdownRead``）、便签（``countdown_text``）与每日汇总
    （``daily_tasks._run_inspect``）共用这一处，避免某一层把分钟丢掉。
    只有 hours 的缓存仍按小时显示。
    """

    parts = _reading_parts(payload)
    if parts is None:
        return None
    days, hours, minutes = parts
    units = []
    if days:
        units.append(f"{days} 天")
    if hours is not None:
        units.append(f"{hours} 小时")
    if minutes is not None:
        units.append(f"{minutes} 分")
    return "剩余 " + " ".join(units)


def _reading_parts(
    payload: dict[str, Any] | None,
) -> tuple[int, int | None, int | None] | None:
    """取出 (days, hours, minutes)；缺天数或小时/分钟都缺 ⇒ None（读数异常）。"""

    if not isinstance(payload, dict):
        return None
    days = payload.get("days")
    hours = payload.get("hours")
    minutes = payload.get("minutes")
    if not isinstance(days, int):
        return None
    if hours is not None and not isinstance(hours, int):
        return None
    if minutes is not None and not isinstance(minutes, int):
        return None
    if hours is None and minutes is None:
        return None
    return days, hours, minutes


def _owner_prefix(account: str, rank: str) -> str:
    """``康康626（S.Rank.20）｜`` / ``未识别账号｜``。

    ⚠️ **从没有过任何账号的用户，一个字都不加**（``accounts`` 目录不存在就是这个
    意思）。单号用户升级后打开界面，看到的仍是原来那一行 —— 不能因为他没用过这个
    功能，就平白多出一句「未识别账号」。
    """

    if not account:
        return "未识别账号｜" if _any_account_seen() else ""
    return f"{account}（{rank}）｜" if rank else f"{account}｜"


def _any_account_seen() -> bool:
    """有没有任何一个账号跑过（目录由 ``save_countdown`` 在首次有账号时创建）。"""

    return (data_root() / ACCOUNTS_DIRNAME).is_dir()


def moonlight_suffix(payload: dict[str, Any] | None) -> str:
    """挨着倒计时那半句「月光剧场免费…」；没读到/旧文件没有这个键 ⇒ 空串。

    两个消费者共用这一处文案：便签那一行（``countdown_text``）与每日任务汇总那一行
    （``daily_tasks._run_inspect``）。文案只写在常量里，改口径只改一个地方。
    """

    if not payload:
        return ""
    flag = payload.get("moonlight_free")
    if flag is True:
        return f"｜{MOONLIGHT_FREE_ON}"
    if flag is False:
        return f"｜{MOONLIGHT_FREE_OFF}"
    return ""


def _short_stamp(read_at: str) -> str:
    """`YYYY-MM-DD HH:MM` → `MM-DD HH:MM`；认不出格式就原样返回（不猜）。"""

    head, sep, tail = read_at.partition("-")
    if sep and len(head) == 4 and tail:
        return tail
    return read_at
