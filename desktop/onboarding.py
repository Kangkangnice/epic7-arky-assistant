"""首次启动：风险确认 + 环境清单。

## 为什么需要这一层

装上就能双击打开，不等于新用户知道「先开模拟器、游戏停在大厅、跑的时候不能最小化」。
2026-10-19 的产品化差距评估里，陌生人拿到安装包卡住的第一处**不是功能，是环境** ——
他双击之后看到的是一屏勾选框，不知道自己在同意什么、也不知道该先做什么。

所以第一屏讲清工具边界、运行条件及操作注意事项，确认后可在任务中心检测环境。

## 四条规矩（改之前先读）

1. **不同意就不许跑**：`desktop_qt/app.py` 的「开始任务」在确认状态为假时保持禁用。
   这不是「弹个窗提示一下」—— 是启动按钮根本点不下去。

2. **认不出就当没同意过**（fail-closed）：文件不存在、JSON 坏了、字段缺失、
   版本号对不上，一律重新确认。宁可多问一遍，也不替用户默认他已经同意。

3. **落盘失败不许把人关在门外**：目录只读、权限不足导致写不进去时，**本次照常放行**
   （用户刚刚确实点了同意），提示本次未能保存确认记录，下次再问。

4. **点「开始使用」就是同意，不做二次确认**（2026-10-20 用户明确要求）：
   这一屏**没有**「我已阅读并理解…」勾选框，按钮也不会因为你没勾而置灰 ——
   别再把这个勾选框加回来，也别在按钮后面再接一个「确定吗」。
   「不同意」的出口是「暂不使用」和直接关窗，两者都让 `accepted` 保持 `False`。

## 文案来源

`RISK_POINTS` 与 `SETUP_POINTS` 每一句都必须能在文档里找到出处：
风险 → `NOTICE.md` / `SECURITY.md`；环境 → `README.md` §环境要求 与 §已知限制。
**不要在这里写文档里没有的承诺**（比如「不会封号」），也不要写已经不成立的限制
（比如「不提供 PVP」—— 竞技场路线是存在的）。

## 界面在哪

本文件**只剩条款与落盘**（纯逻辑，任何界面都能用）。真正画出来的对话框在
``desktop_qt/onboarding.py`` —— 2026-11-09 删掉 Tk 界面时把绘制搬了过去，
文案一个字没改。要改措辞只改这里，别在界面文件里另抄一份。
"""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime
import json
import os
from pathlib import Path
from typing import Callable

#: 确认记录的格式版本。条款新增义务时才升级，老用户会被重新问一次。
#: 这是唯一能让「已经同意过旧条款」的人重新看到新条款的机制，别省。
#:
#: 变更记录（加号时在下面写一行「为什么」，否则过半年没人知道这个号为什么不是 1）：
#:   v1 —— 首版。
#:   v2 —— 2026-10-20：风险那四条合成一条重写，并**新增「非商业用途」**这个约束
#:         （此前只在 README / NOTICE 里写，弹窗里没有）。新增约束就该重新征得同意。
#:
#: ⚠️ 2026-10-21 又改了一次（**删掉「非商业用途」**：用户拍板「别人随便怎么用都行，
#:    许可也不用换，把措辞删掉就行」），但**没有加号**：删约束是**放宽**，
#:    已经同意过 v2 的人本来就受更紧的约束，不需要再问一遍。
#:    **下次新增义务（要用户多做/少做什么）时才加号。**
CONSENT_VERSION = 2

CONSENT_FILENAME = "consent.json"

#: 对话框宽度（逻辑像素）。**单栏、别铺满屏** —— 这条规矩从 Tk 时代留到现在。
#:
#: ⚠️ 2026-10-20 用户反馈「使用须知太宽了」，随后又要求「一列写完」：两栏时代
#: 每栏 560、整窗约 1200 逻辑像素，1600 的屏要占 3/4。
#: **加大之前先按 1366 的屏量一遍**；Qt 版拿它当窗口最小宽度。
DIALOG_WIDTH = 560

RISK_POINTS = (
    "亚卡助手是一款免费开源的非官方第三方工具，与游戏开发商及发行商无关，未获官方授权或认可。",
    "助手通过游戏画面识别与模拟操作实现自动化，不读取或修改游戏内存、网络数据及客户端文件，"
    "不包含反检测或绕过安全机制的功能。",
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
