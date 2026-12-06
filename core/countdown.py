"""支线故事刷新倒计时：单独存一个文件，界面上挂在「今日游戏便签」的待办下面。

为什么要单独存：这是**每天跑完支线巡检**顺手读回来的一句话，跟「本次运行」的进度、
跟用户手写的待办都不是同一类东西；塞进 session.json 会让两边的读写互相打扰。

数据形如::

    {"days": 13, "hours": 12, "raw": "剩余 13天 12小时",
     "moonlight_free": true, "read_at": "2026-11-12 23:40"}

``moonlight_free`` 是**同一趟巡检顺手读的**第二件事（2026-11-15 用户要求）：
月光剧场入口卡左上角有没有绿色 F —— 有 = 今天的免费观览已更新，没有 = 已经用掉。
``None`` 表示这趟没走到能看见那张卡的那一页（**不等于"没有"**，所以不显示）。

读坏/缺失一律返回 None（界面显示「还没读过」），**不抛错**：这是便签，不是业务。

## 按账号分开存（2026-11-23 用户要求）

两个号交替跑时，谁先跑谁把读数盖掉，看到的就是另一个号的倒计时。现在每份读数
落在 ``accounts/<昵称>/`` 下，账号由大厅左上角的昵称自动识别（见
``games/epic7/account_profile.py``）。

* 账号为空（那趟没读到昵称）⇒ 仍旧写数据根下的老文件，界面显示「未识别账号」。
  **这是单号用户的完整退路**：不点头、不选号，行为与加账号之前逐字相同。
* 界面要看「最近一次是谁」，所以另有一个 ``last_account.json`` 指针（由
  ``core.account`` 管）。它和读数分开，因为读数可能读不到，而「这次是谁」依然成立。

## 多久读一次（2026-11-30 用户要求）

界面「游戏提醒」开关可整个关掉；关掉后整轮**不做收尾巡检**，省掉重新组装窗口与
走进支线的时间。开着时同一账号 **24 小时内只读一次**（``recent_reading_note``）：
上次读数不满 24 小时，这一轮直接用上次结果，不再进游戏。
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

# 便签上挨着倒计时显示的那半句（用户 2026-11-15 说法：「表示今天月光剧场免费已更新」）。
# 只在**真读到**时才出现：没走到那一页就不写，绝不拿"没看见"冒充"没有"。
MOONLIGHT_FREE_ON = "月光剧场免费已更新"
MOONLIGHT_FREE_OFF = "月光剧场免费已用"

# 本期到期、可开启新一期（2026-11-26 结束态）。便签汇总行和每日任务汇总行共用，
# 文案只写这一处；读数是 ``{"ended": True, "raw": "开启其他支线故事"}``，没有数字。
ENDED_NOTE = "本期已到期、可开启新支线"
# 便签、每日汇总与「本次跳过」三处共用的前缀，改口径只改这里。
COUNTDOWN_PREFIX = "支线刷新倒计时："

# 同一账号两次巡检的最小间隔（用户 2026-11-30 要求）：上次读数不满 24 小时，
# 这一轮就不再为看一眼倒计时重新组装窗口、走进支线。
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

    ``hours`` / ``minutes`` 二选一：剩余不足一天时游戏写「N分」（2026-11-29 实拍），
    分钟原值落盘，**不折算成小时**。旧调用方只传 ``hours``，行为不变。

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
    payload["raw"] = raw or (
        f"剩余 {days}天 {hours}小时"
        if hours is not None
        else f"剩余 {days}天 {minutes}分"
    )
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

    用户 2026-11-30 要求：表述尽量短，「月光剧场」只回答还有没有免费次数；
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
        days = payload.get("days")
        hours = payload.get("hours")
        minutes = payload.get("minutes")
        if isinstance(days, int) and isinstance(hours, int):
            side = f"支线 {days}天{hours}时"
        elif isinstance(days, int) and isinstance(minutes, int):
            side = f"支线 {days}天{minutes}分"
        else:
            return "支线读数异常", False
    if payload.get("moonlight_free") is True:
        side = f"{side} · 月光有免费次数"
    elif payload.get("moonlight_free") is False:
        side = f"{side} · 月光无免费次数"
    return side, ended


def recent_reading_note(account: str = "", now: datetime | None = None) -> str | None:
    """同一账号距上次读取不足 24 小时 ⇒ 返回一句「本次跳过」，否则 ``None``。

    收尾巡检要重新组装窗口、从大厅走进支线，代价不小；用户 2026-11-30 要求
    同一账号 24 小时内只读一次 —— 例如上次是 12 小时前读的，这轮跑完就不再进游戏。

    ⚠️ ``read_at`` 缺失或认不出格式一律当作过期：坏时间不能冒充「刚读过」，
    否则读数会永远停在不知道多旧的值上。
    """

    payload = load_countdown(account)
    if not payload:
        return None
    stamp_source = str(payload.get("read_at", ""))
    read_at = _parse_read_at(stamp_source)
    # ⚠️ 到期记录（``ended=True``）没有 ``days``，``remaining_text`` 对它必然返回
    # ``None``。2026-12-05 现场两次整轮都因此绕过 24 小时闸门、又进了一次支线。
    # 到期和小时、分钟读数**共用同一套滚动 24 小时检查**，只是正文换成到期提示。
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
    """界面那一行的文案。

    ⚠️ 时间戳在显示时**去掉年份**（`2026-11-12 23:40` → `11-12 23:40`）：这一行
    挂在待办下面的窄条里，宽度只有 280~340 px，带上年份正好折成两行（真机抓图
    验过）。年份对「是不是今天读的」没有信息量，加上去只是把一行挤成两行。

    ⚠️ 账号名放在最前面（2026-11-23 用户要求）：两个号交替跑时，用户必须一眼
    看出**这段读数属于谁**，否则会拿另一个号的天数做决定。没有账号（老存档或那趟
    没读到昵称）时如实写「未识别账号」，不省略这一段 —— 省略就等于假装它是自己的。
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

    分钟与小时**各保留原值**（2026-11-29：剩余不足一天时游戏写「N分」）。
    停止文案（``SideStoryCountdownRead``）、便签（``countdown_text``）与每日汇总
    （``daily_tasks._run_inspect``）共用这一处，避免某一层把分钟丢掉。
    旧缓存只有 ``hours``，走原来那半句，一个字不变。
    """

    if not isinstance(payload, dict):
        return None
    days = payload.get("days")
    if not isinstance(days, int):
        return None
    hours = payload.get("hours")
    if isinstance(hours, int):
        return f"剩余 {days} 天 {hours} 小时"
    minutes = payload.get("minutes")
    if isinstance(minutes, int):
        return f"剩余 {days} 天 {minutes} 分"
    return None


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
