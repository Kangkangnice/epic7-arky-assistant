"""每日任务编排：按选中顺序执行已登记路线并汇总运行结论。

DAILY_TASKS 仅用于未显式选择时的默认清单；轮次由 ModeSpec 或显式覆盖决定。
刷书签轮次表示付费刷新次数，默认零次仍检查当前商店。
路线之间在实跑时确认大厅，必要时受控返回；无法确认则中止余下任务。
单条路线的证据不足（购买回执未明、商店扫描未确认、关闭点未确认）只结束这一条，
其余任务照常跑；手动停止与段间回不到大厅才中止余下任务。
编排不属于单条路线，不注册为 ModeSpec。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from auto_game_unified.core.countdown import (
    COUNTDOWN_PREFIX,
    ENDED_NOTE,
    moonlight_suffix,
    remaining_text,
)
from auto_game_unified.core.failure_history import (
    StackFrame, exception_stack, freeze_before_retry, retry_recovered,
)
from auto_game_unified.core.run_events import progress_line
from auto_game_unified.core.runtime import ManualStop, PurchaseReceiptUnclear, Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7.global_popups import SharedNoticeCloseUnconfirmed
from auto_game_unified.games.epic7.modes import (
    MODE_SPECS,
    PC_ONLY_ROUTES,
    get_mode,
)


@dataclass(frozen=True)
class DailyTask:
    """每日任务里的一项：跑哪条路线。

    仅存模式名；中文名与默认次数统一从 ``modes.MODE_SPECS`` 读取。
    """

    mode: str

    @property
    def label(self) -> str:
        return get_mode(self.mode).label

    @property
    def cycles(self) -> int:
        return get_mode(self.mode).default_cycles


# 默认清单用于未显式选择的调用；界面顺序以 normalize_selection 为准。
# 骑士团两条路线相邻，圣域与秘密商店同属短菜单流程。
# 次数统一取 ModeSpec.default_cycles；调用方可显式覆盖。
# 社区签到不在默认清单；支持范围以 STATUS、modes 与 catalog 为准，显式选择后按准入检查执行。
DAILY_TASKS: tuple[DailyTask, ...] = (
    DailyTask(mode="world_boss"),
    DailyTask(mode="knights_donation"),
    DailyTask(mode="sanctuary"),
    DailyTask(mode="shop_refresh"),
    DailyTask(mode="labyrinth_stone"),
    DailyTask(mode="arena"),
    # 月光剧场每日探查免费额度及已有门票；遇到购买门票则换下一个。
    # 已完成集不重看；资源耗尽按正常业务收尾（resource）计入汇总。
    DailyTask(mode="moonlight_theater"),
    # 成就领取：有奖励则领取，无新奖励则正常结束。
    DailyTask(mode="achievement"),
    # 宠物领养及用品巡检：免费与购买授权由路线证据确认。
    DailyTask(mode="pet_adoption"),
)


# 结果卡与通知使用的状态词。采用说明式短词，不使用口语或内部术语。
# **不复用 summary_line 里的 ✓ / ✗**：那一行是给进度条与会话存档的紧凑记号，
# 结果卡需要区分正常完成、未完成、失败、手动中断与跳过。
# ⚠️ ``resource`` 的显示词由 ``DailyOutcome.display_word()`` 定：自然终点写「完成」，
# 资源限制写「未完成」。这里留「未完成」是资源退出的默认口径，不是最终文案。
STATUS_WORDS: dict[str, str] = {
    "completed": "完成",
    "resource": "未完成",
    "failed": "失败",
    "awaiting_confirmation": "待确认",
    "stopped": "已停止",
    "skipped": "未执行",
    "not_supported": "未执行",
}


def capture_interrupted_player_cycles(error: BaseException, mode: str, runner: object) -> None:
    """只接收路线主动提供的已确认进度，不把巡检或尝试计入结果。"""
    try:
        reader = getattr(runner, "confirmed_interruption_cycles", None)
        if not callable(reader):
            return
        cycles = reader()
        if type(cycles) is int and cycles > 0:
            error.confirmed_player_cycles = (mode, cycles)
    except Exception:  # noqa: BLE001 — 展示证据缺失不覆盖原异常
        return


def interrupted_player_cycles(error: BaseException | None, mode: str) -> int | None:
    facts = getattr(error, "confirmed_player_cycles", None)
    if isinstance(facts, tuple) and len(facts) == 2 and facts[0] == mode:
        count = facts[1]
        if type(count) is int and count > 0:
            return count
    return None


@dataclass
class DailyOutcome:
    """单条任务的结局及展示事实，由 run_mode 返回值生成。"""

    mode: str
    label: str
    status: str  # See STATUS_WORDS.
    detail: str = ""
    cycles: int | None = None
    target_cycles: int | None = None
    elapsed_seconds: int | None = None
    outcome_summary: str | None = None
    note: str | None = None
    closeout_warning: str | None = None
    # 资源退出的可信业务事实（来自 Runner/RunResult）：自然终点还是资源限制、
    # 缺的是什么。显示词只看这两个字段与轮次，不解析日志中文。
    natural_end: bool = False
    resource_reason: str | None = None
    failure_stack: list[StackFrame] = field(default_factory=list, repr=False, compare=False)

    def progress_line(self) -> str:
        word = _player_result_word(self)
        status = {"完成": "completed", "正常结束": "completed", "未完成": "resource"}.get(word, self.status)
        if status == "awaiting_confirmation":
            status = "purchase_pending"
        elif self.closeout_warning and status in {"completed", "resource"}:
            status = "awaiting_confirmation"
        return progress_line(self.mode, status)

    def reached_target(self) -> bool:
        """计划轮次已兑现（世界首领这种状态机计数恒 0 的路线另报实际场次）。"""

        return (
            self.cycles is not None
            and self.target_cycles is not None
            and self.cycles >= self.target_cycles
        )

    def is_natural_end(self) -> bool:
        """结局是否是「已兑现目标或证实自然终点」。

        ``resource`` 只有两种可信来源：runner 明确标记的自然终点（次数/内容已到底），
        或轮次已经达到计划。**缺证据的资源退出不升级为完成**（显示「未完成」，
        限制原因留在明细）。
        """

        return self.status == "completed" or (
            self.status == "resource" and (self.natural_end or self.reached_target())
        )

    def display_word(self) -> str:
        """结果卡/通知里这一条的状态词。"""

        if self.status == "resource":
            return "完成" if self.is_natural_end() else "未完成"
        return STATUS_WORDS.get(self.status, "状态不明")

    @property
    def ok(self) -> bool:
        # ``not_supported`` = 「这条路线当前后端没有素材，本轮按设计跳过」。
        # 它不是失败：既没跑、也没出错，只是素材边界（见 ``PC_ONLY_ROUTES``）。
        # ⚠️ 与 ``skipped`` 刻意分开：后者专指「上一段回不到首页，为避免连锁失败
        # 而放弃剩余任务」，那**是**一次失败（``ok`` 必须为 False）。
        return self.status in {"completed", "resource", "stopped", "not_supported"}


def _short_failure(detail: str, limit: int | None = 90) -> str:
    """压缩失败原因，保留原始失败表述；诊断路径留在详细日志。"""
    text = detail
    for marker in ("；已保存诊断", "; 已保存诊断", "；诊断=", "; 诊断="):
        text = text.split(marker, 1)[0]
    text = text.strip()
    if not text:
        return "原因未记录"
    return text if limit is None or len(text) <= limit else text[: limit - 1] + "…"


def _player_safe_text(text: str) -> str:
    """从玩家文字移除诊断碎片；原运行日志和结果结构不变。"""
    text = re.sub(r"等待画面\[([^\]]+)\]超时无进展", r"\1：未确认流程推进", text)
    text = re.sub(r"[；;]\s*(?:已安全停止并保存诊断|已保存诊断|诊断\s*=).*$",
                  lambda m: "；已安全停止" if "已安全停止" in m[0] else "", text)
    text = re.sub(r"(?:[A-Za-z]:[\\/]|/(?:home|tmp|workspace|Users|var)/)[^\s，。；\]\)）]+", "", text)
    text = re.sub(r"(?:\s*[@＠])?\(\d+,\s*\d+\)(?:\s*分\s*\d+(?:\.\d+)?)?", "", text)
    text = re.sub(r"（y=\d+(?:、y=\d+)*）", "", text)
    text = re.sub(r"[（(](?:近白占比|匹配分数|亮度|峰值画面差)[^）)]*[）)]", "", text)
    text = re.sub(r"(?:来源指纹|最终指纹|峰值画面差|匹配分数|阈值|坐标)\s*[=:：]\s*[^，。；\s]+", "", text)
    return text.strip(" ，。；")


def _player_arena_score(text: str) -> str:
    return re.sub(
        r"胜 (\d+) / 负 (\d+)(?:（未知 (\d+)）)?",
        lambda m: f"{m[1]} 胜 {m[2]} 负" + (f"（{m[3]} 场胜负未确认）" if m[3] else ""),
        text,
    )


def _arena_flag_stop(outcome: DailyOutcome) -> str:
    if outcome.mode != "arena" or outcome.status != "resource":
        return ""
    reason = outcome.resource_reason or ""
    if reason.startswith("旗帜已用尽："):
        if "未确认友情点报价，未识别到购买按钮" in reason:
            return "旗帜已用完，未确认友情点报价和购买入口"
        if "已确认友情点报价，未识别到购买按钮" in reason:
            return "旗帜已用完，已确认友情点报价，未识别到购买按钮"
        if "未识别到可购买的友情点报价" in reason:
            return "旗帜已用完，未识别到可用的友情点补充选项"
        return "旗帜已用完，未能补充"
    if reason == "天空石购旗次数已达上限":
        return "旗帜用完，天空石补充次数已达上限"
    return ""


def _boss_entry_stop(outcome: DailyOutcome) -> str:
    reason = (outcome.resource_reason or "").split("；", 1)[0]
    if (
        reason in {"今日次数已用完", "主页按钮读到 0/2（今天次数已用完）"}
        or outcome.note == "今日次数已用完，本轮未出战"
    ):
        return "今日次数已用完"
    if reason in {
        "主页按钮为「管理辅助队伍」（今日次数已用完或未开放）",
        "主页按钮为「管理辅助队伍」，未提供出战入口",
    }:
        return "当前没有开战入口"
    if reason in {
        "主页「选择队伍」已变灰（按钮上的次数没读出来，按颜色判断）",
        "主页「选择队伍」显示为灰色，剩余次数未确认",
        "未确认「选择队伍」按钮可用，剩余次数未确认",
    }:
        return "未确认选择队伍按钮可用，剩余次数未确认"
    return ""


def _player_result_word(outcome: DailyOutcome) -> str:
    if outcome.mode == "world_boss" and outcome.is_natural_end():
        if outcome.cycles == 0:
            entry = _boss_entry_stop(outcome)
            return "正常结束" if entry and "未确认" not in entry else "未完成"
        if (
            outcome.cycles is not None and outcome.target_cycles is not None
            and outcome.cycles < outcome.target_cycles
        ):
            return "未完成"
    if _arena_flag_stop(outcome) and not outcome.reached_target():
        return "正常结束"
    return outcome.display_word()


_PLAYER_STOP_REASONS = {
    "动作[enter-tower]未稳定进入[楼层列表]": "未能进入楼层列表",
    "月塔这一层打不过（战斗 FAILED 结算页）": "本层挑战未通过",
    "本层挑战失败（识别到战败结算）": "本层挑战未通过",
    "本关挑战失败（识别到战败结算）": "本关挑战未通过",
    "次数已用尽（可入场次数已全部耗尽），支线故事本路线完成": "本期支线可入场次数已用尽",
    "合成结果覆盖层未完整识别，禁止点击底层返回": "未确认合成结果，已停止",
    "骑士团请求支援亮度未知，不能判可点或已请求": "未确认请求支援状态，已停止",
    "宠物用品区判据未知，停止并留证": "未确认宠物用品状态，已停止",
    "主线未确认战斗结算：unknown": "未确认主线战斗结算",
    "月光剧场战斗出现意外结果：unknown": "未确认月光剧场战斗结果",
    "奖励弹窗认到了但关闭键定位失败": "未识别到奖励弹窗的关闭按钮",
    "已识别到奖励弹窗，未识别到关闭按钮": "未识别到奖励弹窗的关闭按钮",
    "装备制作画面未通过页面识别": "未识别到装备制作页面",
    "购买企鹅画面未通过页面识别": "未识别到企鹅购买页面",
}


def _human_reason(detail: str, limit: int | None = None, *, player_route: bool = False) -> str:
    """只翻译已知诊断句式；不凭失败文本补猜原因。"""
    if limit is None and not player_route:
        limit = 48
    text = _short_failure(detail, None if player_route else 300)
    prefix, sep, rest = text.partition(": ")
    if sep and prefix.isidentifier() and rest:
        text = rest
    if player_route:
        text = _PLAYER_STOP_REASONS.get(text, text)
        text = re.sub(
            r"^(?:生命之叶已补充(\d+)次，按设置停止运行|月塔补充体力(\d+)次后弹出「行动力不足」，按设置不再补充，本轮收工)$",
            lambda match: f"生命之叶消耗 {match[1] or match[2]} 片",
            text,
        )
        text = re.sub(
            r"^(?:本期活动剧情已看完：连续\s*(\d+)\s*次点完后画面没有往前走"
            r"|连续\s*(\d+)\s*次返回后，未确认剧情推进)"
            r"（变化像素=\d+，阈值=\d+）$",
            lambda match: f"连续 {match[1] or match[2]} 次操作后，未确认剧情推进",
            text,
        )
        text = re.sub(
            r"^等待页面超时：survivor\.weapon_card(?=（\d+s）$)",
            "等待选卡画面超时",
            text,
        )
        text = re.sub(
            r"等待动作\[[A-Za-z0-9_.:-]+\]目标画面超时",
            "操作后未确认进入预期页面",
            text,
        )
        # 模板标识属于诊断信息；保留已观察的页面或路线及业务停止原因。
        text = re.sub(
            r"未识别到所需控件：[A-Za-z0-9_.:/-]+(?=；|$)",
            "未识别到当前步骤所需的控件",
            text,
        )
        text = re.sub(
            r"^铁匠之路无法确认按钮位置：[A-Za-z0-9_.:-]+$",
            "铁匠之路未识别到当前步骤所需的按钮",
            text,
        )
        text = _player_safe_text(text) or "详细情况见诊断日志"
    return text if limit is None or len(text) <= limit else text[: limit - 1] + "…"


def _player_note(outcome: DailyOutcome) -> str:
    """只改有明确含义的展示措辞；原结论和诊断数据不变。"""
    mode, note = outcome.mode, outcome.note or ""
    if mode == "knights_donation":
        position = r"\(\d+, \d+\) 分 \d+\.\d+"
        note = re.sub(rf"（{position}(?:、{position})*）", "", note)
        return note.replace("请求支援环节已结束（含开局灰态）", "已检查请求支援")
    if mode == "labyrinth_stone":
        note = re.sub(
            r"另有 (\d+) 行(?:可买按钮)?没认出商品类别(?:（[^）]*）)?，未购买",
            r"另有 \1 行商品未能识别，未购买",
            note,
        )
        return re.sub(r"（y=\d+(?:、y=\d+)*）", "", note).replace(
            "行按钮白字与配额都没读出", "行商品的购买状态未确认"
        )
    if mode == "pet_adoption":
        note = re.sub(
            r"^三件宠物用品中 (\d+)/3 行在冷却或本周已购入，",
            r"已检查 3 项用品，其中 \1 项显示冷却或本周已购；",
            note,
        )
        return note.replace(
            "用品未开启购买（饲料与玩具购入均未开启，本轮只确认状态）",
            "未开启用品购买",
        ).replace("（同一行一轮只买一次）", "")
    if mode == "achievement":
        note = note.replace("本轮未记录成就领取或持续效果升级决策", "未记录要领取的成就或要升级的持续效果")
        return re.sub(r"(成就领取|持续效果升级)决策 (\d+) 次", r"识别到\1选项 \2 次", note)
    if mode == "moonlight_theater":
        return note.replace("本轮观览处理记账", "本轮记录观览进度").replace(
            "本轮未记入观览处理进度", "本轮未记录观览进度"
        )
    if mode == "sanctuary":
        return note.replace("照料未见可用态", "未识别到可照料提示").replace(
            "；奖励种类和数量未读取", ""
        )
    if mode == "world_boss":
        if outcome.cycles == 0 and (outcome.is_natural_end() or _boss_entry_stop(outcome)):
            return ""
        if re.fullmatch(r"完成首领战 \d+ 场", note) and outcome.cycles:
            return ""
        return note.replace("主页按钮为「管理辅助队伍」", "停在「管理辅助队伍」入口")
    if mode == "craft_equipment":
        return note.replace("整理方式=", "选择的整理方式：")
    return note


def _player_resource_reason(outcome: DailyOutcome) -> str:
    """显示已有停止事实，避免把相同观察重复写成推测。"""
    flag_stop = _arena_flag_stop(outcome)
    if flag_stop:
        return flag_stop
    reason = outcome.resource_reason or ""
    if outcome.mode == "world_boss":
        reason = re.sub(r"(?:^|[；;])\s*宝箱扫描=[^；;]*", "", reason).strip("；; ")
        entry_stop = _boss_entry_stop(outcome)
        zero_battles = outcome.is_natural_end() and outcome.cycles == 0
        if entry_stop:
            # 入口条件只说一次；与扫描无关的已确认事实仍留在结果里。
            _, _, other_facts = reason.partition("；")
            if zero_battles:
                if outcome.note == "今日次数已用完，本轮未出战":
                    entry_stop += "，本次未出战"
                else:
                    entry_stop += "，未记录首领战结算"
            elif outcome.cycles and _player_result_word(outcome) == "完成":
                entry_stop = ""
            return "；".join(filter(None, (entry_stop, _player_safe_text(other_facts))))
        if zero_battles:
            return "首领战结算未确认"
    if not reason or reason in (outcome.note or "") or reason in (outcome.outcome_summary or ""):
        return ""
    if outcome.mode == "moonlight_theater":
        reason = reason.replace(
            "向右切换后中间海报未见变化，达到列表停止条件；本轮巡检结束",
            "向右切换后中间海报未见变化",
        )
    return _human_reason(reason, player_route=True)


def _format_duration(seconds: int) -> str:
    total = max(0, int(seconds))
    minutes, rest = divmod(total, 60)
    return f"{minutes}分{rest:02d}秒" if minutes else f"{rest}秒"


def _elapsed_since(started_at: float) -> int:
    return max(0, round(time.monotonic() - started_at))


@dataclass
class DailyReport:
    """整轮每日任务的结果汇总。"""

    outcomes: list[DailyOutcome] = field(default_factory=list)
    aborted_reason: Optional[str] = None
    stopped_by_user: bool = False
    # 整轮用时。由 ``main._run_daily`` 在拿到报告后填一次（通知、明细、结果卡共用）。
    elapsed_seconds: int = 0
    # 收尾巡检读回来的那句「支线刷新还剩多久」（见 ``run_daily_tasks`` 的 ``inspect``）。
    # **不是一条路线**，所以不进 ``outcomes``：它既没有成功/失败之分，也不该让
    # 「今天的每日任务」因为「没读到一行字」变成有失败的一轮。
    countdown_note: Optional[str] = None
    # 汇总先展示账号昵称和等级。account_seen 区分未识别成功与未执行识别；
    # 前者显示「未识别账号」，后者不占汇总位置。
    account: str = ""
    account_rank: str = ""
    account_seen: bool = False

    def _account_lines(self) -> list[str]:
        """汇总最前面的账号两行；没做过识别就不占位置。"""

        if not self.account_seen:
            return []
        if not self.account:
            return ["未识别账号"]
        return [self.account, self.account_rank] if self.account_rank else [self.account]

    @property
    def any_failed(self) -> bool:
        # 回执待确认单列为「待确认」，不算失败；失败统计只计已知失败。
        return any(
            not outcome.ok and outcome.status != "awaiting_confirmation"
            for outcome in self.outcomes
        )

    @property
    def any_incomplete(self) -> bool:
        """有路线已证明「资源/业务限制、目标还差一部分」。不算失败，但不能说完成。"""

        return any(_player_result_word(outcome) == "未完成" for outcome in self.outcomes)

    @property
    def any_normal_end(self) -> bool:
        return any(_player_result_word(outcome) == "正常结束" for outcome in self.outcomes)

    def summary_line(self) -> str:
        """紧凑汇总供日志、通知及桌面进度解析。

        自然终点用 ✓，资源限制用 —(未完成)，失败附原因。
        收尾待确认保留独立标记；旧汇总由 desktop.run_progress 兼容解析。
        """
        marks = {
            "completed": "✓",
            "failed": "✗",
            "awaiting_confirmation": "—(待确认)",
            "stopped": "—(已停止)",
            "skipped": "—",
            "not_supported": "—(当前环境不支持)",
        }
        parts = []
        for outcome in self.outcomes:
            word = _player_result_word(outcome)
            if word == "正常结束":
                mark = "✓(正常结束)"
            elif word == "未完成":
                mark = "—(未完成)"
            else:
                mark = "✓" if word == "完成" else marks.get(outcome.status, "?")
            text = f"{outcome.label} {mark}"
            if outcome.status == "failed" and outcome.detail:
                text += f"[{_short_failure(outcome.detail)}]"
            if word == "未完成" and outcome.resource_reason:
                text += f"[{_short_failure(outcome.resource_reason)}]"
            if outcome.closeout_warning:
                text += "[收尾待确认]"
            parts.append(text)
        line = " / ".join(parts)
        if self.aborted_reason:
            line += f" ｜ 已中止：{self.aborted_reason}"
        return line

    def _headline(self) -> str:
        """总账：本轮任务数、各类结论的条数与整轮耗时。

        按玩家看到的状态计数，结算证据留在逐条结果中。
        总数与逐条明细一致，收尾待确认独立统计。
        """
        words = ("完成", "正常结束", "未完成", "失败", "已停止", "未执行", "待确认")
        counts = {word: 0 for word in words}
        for outcome in self.outcomes:
            word = _player_result_word(outcome)
            if word in counts:
                counts[word] += 1
        parts = [f"任务 {len(self.outcomes)} 项"]
        for word in words:
            if counts[word]:
                parts.append(f"{word} {counts[word]} 项")
        pending_closeouts = sum(bool(outcome.closeout_warning) for outcome in self.outcomes)
        if pending_closeouts:
            parts.append(f"收尾待确认 {pending_closeouts} 项")
        parts.append(f"总用时 {_format_duration(self.elapsed_seconds)}")
        return " · ".join(parts)

    def _outcome_line(self, outcome: DailyOutcome) -> str:
        """同一条路线结果用于结果卡、明细与通知，不改变原始状态或计数。"""
        status_word = _player_result_word(outcome)
        parts = [outcome.label, status_word]
        spec = MODE_SPECS.get(outcome.mode)
        unit = spec.player_result_unit if spec is not None else None
        if outcome.cycles is not None and unit and not (
            outcome.mode == "world_boss" and outcome.cycles == 0
            and (outcome.is_natural_end() or _boss_entry_stop(outcome))
        ) and not (
            outcome.mode == "side_story"
            and outcome.target_cycles == 99
            and outcome.cycles == 0
            and outcome.is_natural_end()
            and outcome.resource_reason == "次数已用尽（可入场次数已全部耗尽），支线故事本路线完成"
        ) and not (
            outcome.mode == "shop_refresh"
            and outcome.cycles == outcome.target_cycles == 0
            and re.search(r"刷新\s*0\s*次", outcome.note or "")
        ) and not (
            outcome.mode in {"penguin_purchase", "craft_equipment"}
            and outcome.cycles == outcome.target_cycles
            and outcome.cycles > 0
            and re.search(rf"共\s*{outcome.cycles}\s*轮", outcome.note or "")
        ):
            rounds = str(outcome.cycles)
            if outcome.target_cycles is not None and status_word != "完成":
                rounds += f"/{outcome.target_cycles}"
            parts.append(f"{rounds} {unit}")
        if outcome.outcome_summary:
            summary = outcome.outcome_summary
            if outcome.mode == "arena":
                summary = _player_arena_score(summary)
            safe_summary = _player_safe_text(summary)
            if safe_summary:
                parts.append(safe_summary)
        if outcome.note:
            safe_note = _player_safe_text(_player_note(outcome))
            if safe_note:
                parts.append(safe_note)
        if outcome.closeout_warning:
            parts.append(f"收尾待确认（{_human_reason(outcome.closeout_warning, player_route=True)}）")
        if outcome.elapsed_seconds is not None:
            parts.append(_format_duration(outcome.elapsed_seconds))
        if outcome.status == "not_supported":
            parts.append("当前运行环境不提供此路线")
        elif outcome.status in {"failed", "skipped", "stopped", "awaiting_confirmation"}:
            parts.append(_human_reason(outcome.detail, player_route=True) if outcome.detail else {
                "failed": "未记录失败环节",
                "skipped": "未记录跳过原因",
                "stopped": "未记录停止原因",
                "awaiting_confirmation": "结果待确认",
            }[outcome.status])
        else:
            resource_reason = _player_resource_reason(outcome)
            if resource_reason:
                parts.append(resource_reason)
            elif status_word == "未完成":
                # 明细最后一段作为原因显示，不能把前面的进度或结果说明错拆成原因。
                parts.append("未达到本次目标")
        return " · ".join(parts)

    def _result_sections(self) -> tuple[list[str], list[str], list[str]]:
        header = [*self._account_lines(), self._headline()]
        routes = [self._outcome_line(outcome) for outcome in self.outcomes]
        footer = []
        if self.aborted_reason:
            footer.append(f"已中止：{_human_reason(self.aborted_reason, 90, player_route=True)}")
        if self.countdown_note:
            footer.append(self.countdown_note)
        return header, routes, footer

    def result_lines(self) -> list[str]:
        """界面及日志明细：账号、总账、逐条结论、中止和巡检说明。"""
        header, routes, footer = self._result_sections()
        return [*header, *routes, *footer]

    def notification_text(self) -> str:
        """QQ 纯文本只加路线标题、换行和分段，不改变任何结果字段。"""
        header, routes, footer = self._result_sections()
        blocks = ["\n".join(header)]
        for line in routes:
            label, _, detail = line.partition(" · ")
            blocks.append(f"• {label}\n{detail}")
        if footer:
            blocks.append("\n".join(footer))
        return "\n\n".join(blocks)


def normalize_selection(selected: object) -> tuple[str, ...]:
    """把界面传来的勾选规整成「有次序、去重、且都是已知路线」的模式名元组。

    - ``None`` ⇒ 默认清单（``DAILY_TASKS``）。这是命令行 ``--daily`` 不带
      ``--daily-tasks`` 时的兜底；界面永远显式传自己勾的那几条。
    - 显式选择保留传入顺序并去重；重复模式只保留首次。
    - 空 ⇒ 报错（fail-closed）：一条都不勾不该静默变成「全跑」。
    - 认不出的模式名直接报错（fail-closed）：界面/命令行传错名字属于接线问题，
      静默忽略会让「勾了却没跑」变成一个没人发现的坑。
    """
    if selected is None:
        return tuple(task.mode for task in DAILY_TASKS)
    requested: list[str] = []
    for name in selected:
        mode = str(name)
        if mode not in requested:
            requested.append(mode)
    if not requested:
        raise ValueError("至少要勾选一条路线")
    unknown = sorted(set(requested) - set(MODE_SPECS))
    if unknown:
        raise ValueError(f"未知路线：{'、'.join(unknown)}")
    if "blacksmith" in requested and len(requested) > 1:
        raise ValueError("铁匠之路只能单独运行")
    return tuple(requested)


def _observe_lobby(navigator: object, runtime: object) -> str:
    """看一眼当前帧，返回它在导航里的页面名（认不出就是 ``"unknown"``）。"""
    screen = runtime.capture()
    return navigator.observe(screen).name


def ensure_at_lobby(
    *,
    navigator: object,
    runtime: object,
    mode_label: str,
    home_return: Optional[Callable[..., object]] = None,
) -> Optional[str]:
    """确认「人在大厅」；不在就拉回来。返回失败原因，成功（含本来就到了）返回 None。

    ⚠️ 契约（与 ``ModeRunnerBase._close_out`` 一致）：**绝不抛异常** —— 由调用方
    决定怎么处理失败（这里是「放弃剩余任务并汇总」）。失败原因是要给人看的一句话。

    ``home_return`` 是「回大厅」这一步的具体做法（走新流程还是老流程，由
    ``main.HomeReturn`` 按路线白名单决定）。**传 None 就用导航器自带的那套** ——
    这条兜底是给不关心分流的调用方留的，正常串任务时都应该传。
    """
    try:
        if _observe_lobby(navigator, runtime) == "lobby":
            runtime.log(f"模式={mode_label} 段间检查=已在首页 动作=跳过返回")
            return None
        runtime.log(f"模式={mode_label} 段间检查=不在首页 动作=受控返回大厅")
        freeze_before_retry(runtime, "段间检查尝试返回大厅")
        if home_return is None:
            navigator.return_home()
        else:
            home_return()
        retry_recovered(runtime, "段间检查尝试返回大厅")
        return None
    except ManualStop:
        raise
    except Exception as error:  # noqa: BLE001 —— 导航故障作为原因返回
        if isinstance(runtime, Runtime):
            runtime.record_failure(error)
        return f"{type(error).__name__}: {error}"


def run_daily_tasks(
    *,
    selected: object = None,
    cycles_override: Optional[Mapping[str, int]] = None,
    dry_run: bool,
    window_backend: str = "emulator",
    stop_file: Path | None = None,
    # 每条路线的专属参数：``{路线名: {参数名: 值}}``。**按路线名分发**，到这里
    # 只负责把属于这一条的那份递给 ``run_mode`` —— 本模块不解释任何参数内容。
    params: Optional[Mapping[str, Mapping[str, Any]]] = None,
    run_mode: Callable[..., object],
    build_probe: Optional[Callable[[], tuple[object, object]]] = None,
    build_home_return: Optional[
        Callable[[object, object, str], Callable[..., object]]
    ] = None,
    # 收尾巡检只读取支线刷新倒计时，不执行游戏任务、不消耗次数；失败不改变本轮结论。
    inspect: Optional[Callable[[], object]] = None,
    on_outcome: Callable[[DailyOutcome], None] | None = None,
    on_start: Callable[[str], None] | None = None,
) -> DailyReport:
    """把 ``selected`` 里的路线**按它给的次序**逐条跑完，返回汇总。

    ``cycles_override`` 是「这几条不要用默认次数」—— 例如竞技场想连跑 3 场。
    **没写进来的路线一律用 ``MODE_SPECS`` 里的默认次数**，所以它是一张
    稀疏覆盖表，不是必须齐全的对照表。

    参数里的可注入点都是为了可测：

    - ``run_mode``：跑单条路线的函数（就是 ``main.run_mode``）。测试传替身。
    - ``build_probe``：建「段间检查」用的 ``(runtime, navigator)`` 的函数，
      只有实跑（非 dry_run）才会被调用。测试传替身，避免真去连窗口。
    - ``build_home_return``：按「(navigator, runtime, mode)」造出「回大厅」这一步
      怎么做（就是 ``main.HomeReturn``）。**不传就走导航器自带的那套**，
      留给不关心路线分流的调用方。

    ⚠️ 干跑（``dry_run``）下**不做段间回大厅**：干跑本来就不碰游戏，
    没有 navigator 可建，硬做会假报「回不了家」。这与路线收尾的处理一致。
    """
    modes = normalize_selection(selected)
    report = DailyReport()

    def record(outcome: DailyOutcome) -> None:
        report.outcomes.append(outcome)
        if on_outcome is not None:
            on_outcome(outcome)

    # 段间检查只在实跑时才有意义（干跑不碰游戏、也没有 navigator）。
    probe_builder = build_probe if not dry_run else None
    probe: tuple[object, object] | None = None

    def home_return_builder(mode: str) -> Optional[Callable[..., object]]:
        if build_home_return is None or probe is None:
            return None
        navigator, runtime = probe[1], probe[0]
        return build_home_return(navigator, runtime, mode)

    def ensure_probe() -> tuple[object, object] | None:
        nonlocal probe
        if probe_builder is None:
            return None
        if probe is None:
            probe = probe_builder()
        return probe

    overrides = dict(cycles_override or {})
    allow_resume = True

    for mode in modes:
        segment_started = time.monotonic()
        spec = get_mode(mode)
        label = spec.label
        cycles = overrides.get(mode, spec.default_cycles)

        # 平台限制按 PC_ONLY_ROUTES 声明处理，记录为当前环境不支持，不作为运行故障。
        if window_backend != "pc" and mode in PC_ONLY_ROUTES:
            record(
                DailyOutcome(
                    mode=mode,
                    label=label,
                    status="not_supported",
                    detail="当前运行环境未提供此路线所需资源，已跳过",
                )
            )
            continue

        # 段间检查：这一段之前先确保人在大厅（第一条不用 —— 开局本来就该在大厅，
        # 且第一条的 _enter_mode 自己会处理）。
        if report.outcomes:
            failure = None
            try:
                built = ensure_probe()
                if built is not None:
                    probe_runtime, probe_navigator = built
                    failure = ensure_at_lobby(
                        navigator=probe_navigator,
                        runtime=probe_runtime,
                        mode_label=label,
                        home_return=home_return_builder(mode),
                    )
            except ManualStop:
                report.stopped_by_user = True
                break
            if failure is not None:
                report.aborted_reason = f"{label} 之前无法回到首页（{failure}）"
                record(
                    DailyOutcome(
                        mode=mode,
                        label=label,
                        status="skipped",
                        detail="上一条路线结束后未确认返回大厅，本路线未执行",
                        elapsed_seconds=_elapsed_since(segment_started),
                    )
                )
                break

        if on_start is not None:
            on_start(mode)
        current_allow_resume = allow_resume
        allow_resume = False
        try:
            result = run_mode(
                spec=spec,
                dry_run=dry_run,
                max_cycles=cycles,
                start_state=spec.default_state,
                window_backend=window_backend,
                stop_file=stop_file,
                params=(params or {}).get(mode),
                allow_resume=current_allow_resume,
            )
        except ManualStop as error:
            # 用户按了 P：停下来的语义是「别跑了」，整轮到此为止，
            # 但**不改已经跑完那几条的结论**。
            report.stopped_by_user = True
            confirmed = interrupted_player_cycles(error, mode)
            record(
                DailyOutcome(
                    mode=mode,
                    label=label,
                    status="stopped",
                    detail="用户手动停止",
                    cycles=confirmed,
                    target_cycles=cycles if confirmed is not None else None,
                    elapsed_seconds=_elapsed_since(segment_started),
                )
            )
            break
        except (PurchaseReceiptUnclear, SharedNoticeCloseUnconfirmed, SceneEvidenceUnconfirmed) as error:
            # 这一条的证据不足只停它自己：购买对账现场已由 Runner 留证，其余任务照常跑。
            # ⚠️ 整轮中止只留给两类：用户手动停止，以及段间回不到大厅（人不在大厅，
            # 后面的路线无法开始）。
            purchase_pending = isinstance(error, PurchaseReceiptUnclear)
            confirmed = interrupted_player_cycles(error, mode)
            record(
                DailyOutcome(
                    mode=mode,
                    label=label,
                    status="awaiting_confirmation" if purchase_pending else "failed",
                    detail=f"{type(error).__name__}: {error}",
                    failure_stack=exception_stack(error),
                    cycles=confirmed,
                    target_cycles=cycles if confirmed is not None else None,
                    elapsed_seconds=_elapsed_since(segment_started),
                )
            )
            continue
        except Exception as error:  # noqa: BLE001 —— 单条失败不该带崩整轮
            confirmed = interrupted_player_cycles(error, mode)
            record(
                DailyOutcome(
                    mode=mode,
                    label=label,
                    status="failed",
                    detail=f"{type(error).__name__}: {error}",
                    failure_stack=exception_stack(error),
                    cycles=confirmed,
                    target_cycles=cycles if confirmed is not None else None,
                    elapsed_seconds=_elapsed_since(segment_started),
                )
            )
            continue

        exhausted = bool(getattr(result, "resource_exhausted", False))
        completed = getattr(result, "completed_cycles", None)
        summary = getattr(result, "outcome_summary", None)
        note = getattr(result, "note", None)
        closeout_warning = getattr(result, "closeout_warning", None)
        resource_reason = getattr(result, "resource_reason", None)
        record(
            DailyOutcome(
                mode=mode,
                label=label,
                status="resource" if exhausted else "completed",
                detail=(
                    f"轮次={getattr(result, 'completed_cycles', '?')}"
                    + (f" 战绩={summary}" if summary else "")
                ),
                cycles=completed if isinstance(completed, int) else None,
                target_cycles=cycles,
                elapsed_seconds=_elapsed_since(segment_started),
                outcome_summary=summary if isinstance(summary, str) and summary else None,
                note=note if isinstance(note, str) and note else None,
                closeout_warning=closeout_warning if isinstance(closeout_warning, str) else None,
                natural_end=bool(getattr(result, "natural_end", False)),
                resource_reason=(
                    resource_reason if isinstance(resource_reason, str) and resource_reason else None
                ),
            )
        )
        if getattr(result, "stopped_during_closeout", False) is True:
            report.stopped_by_user = True
            break
        # 收尾被前景弹窗阻断同样是这一条自己的事：结论已记成「收尾待确认」，
        # 下一条照常跑；真回不到大厅由段间检查拦下。

    if report.aborted_reason:
        finished_modes = {outcome.mode for outcome in report.outcomes}
        for mode in modes:
            if mode not in finished_modes:
                record(DailyOutcome(
                    mode=mode, label=get_mode(mode).label, status="skipped",
                    detail="整轮运行已中止，本路线未执行",
                ))

    if "blacksmith" not in modes and inspect is not None and _should_inspect(report, dry_run=dry_run):
        report.countdown_note = _run_inspect(inspect, report)

    return report


def _should_inspect(report: DailyReport, *, dry_run: bool) -> bool:
    """这一轮跑完还值不值得做收尾巡检。

    三种情况跳过（**不是失败，是"这趟不做了"**）：

    - 干跑：本来就没碰游戏，巡检要真点真读，做不了；
    - 用户按了 P：他的意思是「别动了」，这时候再点进游戏是添乱；
    - 中途中止（回不了首页）：连大厅都爬不回去，巡检只会再撞同一堵墙。
    """

    if dry_run or report.stopped_by_user or report.aborted_reason:
        return False
    return True


def _run_inspect(
    inspect: Callable[[], object], report: DailyReport
) -> str:
    """跑收尾巡检，把结果压成一行给人看的文案（**绝不抛异常**）。

    ⚠️ 这里是 ``ManualStop`` 的唯一例外处理点：巡检途中用户按了 P 也算「整轮手动停止」
    （``stopped_by_user``），因为那时游戏已经被他撂在那儿了 —— 但**不改已跑完那几条的
    结论**，与主循环里那条一样。
    """

    try:
        payload = inspect()
    except ManualStop:
        report.stopped_by_user = True
        return "支线刷新倒计时：未读取（用户手动停止）"
    except Exception as error:  # noqa: BLE001 —— 巡检失败不许影响整轮结论
        return f"支线刷新倒计时：未读取（{_human_reason(f'{type(error).__name__}: {error}')}）"
    if isinstance(payload, dict) and "account" in payload:
        # 账号在巡检开头就读了（那一帧必然在大厅），所以哪怕倒计时没读出来，
        # 「这轮是谁」也应当留在汇总里。
        # ⚠️ 要求 payload **显式带这个键**才算「做过识别」：测试替身与将来的其它
        # 巡检项不会回答这件事，那时不该平白多出一行「未识别账号」。
        report.account_seen = True
        report.account = str(payload.get("account", "") or "")
        report.account_rank = str(payload.get("rank", "") or "")
    if isinstance(payload, dict) and payload.get("ended") is True:
        # 本期已到期（左下角「开启其他支线故事」）：这是正常结果，不是没读到。
        return f"{COUNTDOWN_PREFIX}{ENDED_NOTE}"
    if isinstance(payload, dict) and isinstance(payload.get("skipped"), str):
        # 同一账号 24 小时内已读过 ⇒ 这轮按用户要求不进游戏，直接报上次读数。
        return f"{COUNTDOWN_PREFIX}{payload['skipped']}"
    body_text = remaining_text(payload) if isinstance(payload, dict) else None
    if body_text is not None:
        # 「N分」读数走同一处文案（core.countdown.remaining_text），别在这层丢分钟。
        return f"{COUNTDOWN_PREFIX}{body_text}{moonlight_suffix(payload)}"
    return f"{COUNTDOWN_PREFIX}未读取（页面未显示倒计时信息）"
