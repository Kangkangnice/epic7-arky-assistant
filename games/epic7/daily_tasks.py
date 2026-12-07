"""「每日任务」：把勾上的几条路线串起来一次跑完。

用户诉求（2026-09-25）：每天点一下，把该做的日常任务依次跑完。
用户诉求（2026-09-29）改判：**次序不再写死，由界面上的勾选先后决定**；
可勾的也不再限于下面这五条 —— 除了「活动」，其余九条都能串。
``DAILY_TASKS`` 因此退化成**默认清单**：只有「调用方没说要跑哪几条」时
（命令行 ``--daily`` 不带 ``--daily-tasks``）才按它的次序全跑。

**为什么不塞进 ``MODE_SPECS``**：路线是「一个状态机 + 一个 Runner」的固定形状，
而这里是**编排**（循环调用 ``main.run_mode``）。硬塞进去会污染 ``--mode`` 的
枚举、``ROUTES``、接力 ``ResumePoint`` 这些本该只管真路线的机制。

⚠️ 刷书签的 ``cycles`` 是「付费刷新次数」，**花天空石、点了不可撤销**，所以
默认 **0 次**（只进店扫一遍、把自动刷出来的买掉，一次都不刷新）且界面上可改，
别在这里写大数。0 是各路线里唯一合法的「零次」（见 ``ModeSpec.min_cycles``）。

**每段之间「确保在首页」**（用户拍板：先看再拉）：
上一条不管正常结束还是异常结束，本条开跑前先看一眼当前帧 —— 已在大厅就跳过
（大厅上 ``return_home`` 约 1.3 秒、零点击，几乎无感，但省下这一趟）；不在大厅
才调 ``return_home()`` 拉回来。拉不回来就**放弃剩余任务**并在汇总里写明停在哪儿
—— 而不是让下一条去撞同一堵墙（那会连锁失败）。

⚠️ 这里的「段间回大厅」与路线自己的「收尾回首页」是**两件事**：
后者只在正常完成 / 资源耗尽时触发（异常与手动停刻意不回家，怕丢局），
所以不能指望它把异常后的残局收拾干净 —— 那正是本模块存在的理由。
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
from auto_game_unified.core.failure_history import freeze_before_retry, retry_recovered
from auto_game_unified.core.runtime import ManualStop, PurchaseReceiptUnclear, Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.core.safety_reporting import RecoveryStopped, interrupted_cycles
from auto_game_unified.games.epic7.global_popups import SharedNoticeCloseUnconfirmed
from auto_game_unified.games.epic7.modes import (
    MODE_SPECS,
    PC_ONLY_ROUTES,
    get_mode,
)


@dataclass(frozen=True)
class DailyTask:
    """每日任务里的一项：跑哪条路线。

    ⚠️ **只存模式名**。中文名与默认次数都从 ``modes.MODE_SPECS`` 取 —— 以前它们是
    本类的字段，等于又抄了一份，实测漂移过（这里写「商店刷新」、别处写「刷书签」）。
    """

    mode: str

    @property
    def label(self) -> str:
        return get_mode(self.mode).label

    @property
    def cycles(self) -> int:
        return get_mode(self.mode).default_cycles


# **默认清单**：调用方没说跑哪几条时按这个次序全跑（命令行 ``--daily`` 的兜底）。
# 界面不读它 —— 界面把用户勾的那几条按勾选先后传下来（见 ``normalize_selection``）。
# 次序本身仍有讲究：世界首领战与骑士团捐赠都从骑士团进、路径相近放一起；
# 刷书签（秘密商店）与迷宫强化石各自独立；竞技场入口不同、最灵活，放最后。
# 圣域收菜与骑士团那两条无关，但它和刷书签一样是「进菜单点几下就出来」的短流程，
# 且入口都在大厅左侧那排菜单上 ⇒ 放在骑士团之后、刷书签之前。
# 次数不写在这儿 —— 它跟着 ``MODE_SPECS`` 的 default_cycles 走（界面上可以改，
# 改的值走 ``run_daily_tasks(cycles_override=...)``）。各路线为什么是那个次数，
# 写在各自的 ModeSpec 上。
#
# ⚠️ **「社区签到」刻意不在这张默认清单里**（它已经在 ``MODE_SPECS`` 与 ``ROUTES``
# 里登记了，界面能勾、命令行能点名，只是不该被默认带上）。理由：它的竖屏段还缺真机
# 数据，实跑被 ``modes._preflight_community`` 拦住 —— 放进来会让**每一次**裸跑
# ``--daily`` 都多出一个必然失败的 ✗，人会很快学会无视那个 ✗。
# 等数据采齐、``community.LIVE_RUN_READY`` 打开之后，再按它该在的位置加进来。
DAILY_TASKS: tuple[DailyTask, ...] = (
    DailyTask(mode="world_boss"),
    DailyTask(mode="knights_donation"),
    DailyTask(mode="sanctuary"),
    DailyTask(mode="shop_refresh"),
    DailyTask(mode="labyrinth_stone"),
    DailyTask(mode="arena"),
    # 月光剧场：**周的**内容、但放在日常里跑（用户 2026-10-17 拍板）。
    # 每天顺手看一眼是有意义的：免费额度是「存量」——别人先领完就没了，
    # 所以越早跑越好。没有额度时它**也会**进剧场逐个探一遍（2026-11-06 改的口径：
    # 有 F 没 F 都进去，手上已有的剧场门票也能接着看），撞到「购买剧场门票」就
    # 退回换下一个；已完成的集不再重看（2026-11-29 补的判据 —— 已完成的集可以
    # 免费重看，不拦就会把看过的剧情白看一遍）。出口仍是 ``ResourceExhausted``
    # （汇总里记成 ``resource``，不是 ✗ 失败）。有额度时才变成「看几幕剧情」的
    # 长流程，所以放整张表的最后。
    DailyTask(mode="moonlight_theater"),
    # 成就领取（2026-11-08）。它是「有就领、没有就走」的类型，
    # 没新成就时几秒收工，不会拖长整轮。
    # ⚠️ 2026-11-09 模拟器图补齐后，两个后端都会真的跑它（原先只有 PC 素材，
    # 模拟器下整条被跳过并记 ``not_supported``）。
    DailyTask(mode="achievement"),
    # 宠物领养（2026-11-15）。放最后：同样是「有就领、没有就走」，且免费态
    # 判据尚未采到（采集当天免费额度已用完）。
    # ⚠️ 用户 2026-11-15 明确要求**明知可能失败也要放进默认清单**：目的是
    # 明天跑一次就能测到这条路线，报错时按诊断帧采图补判据。
    # 这是刻意保留的测试入口，不是遗漏 —— 别照上面「社区签到」那条理由把它删掉。
    # 单条失败不会带崩整轮（编排里 ``except Exception`` 记 failed 后继续下一条），
    # 且失败出口会同时保存整屏帧与 ``evidence.json``，够采图用。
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


@dataclass
class DailyOutcome:
    """一条任务的结局。

    后面几个字段是 2026-11-12 补的**展示用事实**：这条到底跑了几轮、本来说好
    几轮、卡了多久、竞技场那种现成战绩、路线自己那句结果（如刷书签买到了什么）。
    都只由编排层从 ``run_mode`` 的返回值抄过来，路线内部不用为结算改判据。
    """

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

    def progress_line(self) -> str:
        status = "completed" if self.is_natural_end() else self.status
        if status == "awaiting_confirmation":
            status = "purchase_pending"
        elif self.closeout_warning and status in {"completed", "resource"}:
            status = "awaiting_confirmation"
        return f"每日任务进度：{self.mode} {status}"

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


# 运行期由 Runtime.network_popup_note() 拼进失败原因的断网事实句式。
# 只在文案层读取它、把网络问题提升为结论，不参与任何验收或重试判据。
_NETWORK_NOTE_RE = re.compile(r"本次已断网、自动重试\s*(\d+)\s*次")


def _network_headline(detail: str) -> str:
    """从失败原因里取出断网次数，写成给用户看的首要结论。

    返回空串表示这次没有断网事实，沿用原有文案。有则返回一句完整结论，
    直接作为结果卡/通知的失败说明，不会被字数截断切掉。
    """
    match = _NETWORK_NOTE_RE.search(detail)
    if match is None:
        return ""
    return (
        f"网络连接中断，已自动重试 {match.group(1)} 次，需恢复网络后重新运行"
    )


def _short_failure(detail: str, limit: int = 90) -> str:
    """把失败原因压成一句：去掉「已保存诊断 …」那串长路径，再截断。

    ⚠️ 诊断路径动辄 120+ 字符，原样塞进汇总行会把日志和手机通知都撑爆，
    而**路径本身对「为什么失败」没有信息量**（要找诊断，日志里那条
    ``已保存诊断 …`` 已经写全了）。
    ⚠️ 断网事实优先：本次点过断网重试时，它才是用户能看懂的根因。
    转场/导航失败只是表象，不能占住结论主句（2026-11-24 用户指出）。
    """
    headline = _network_headline(detail)
    if headline:
        return headline
    text = detail.split("；已保存诊断")[0].split("; 已保存诊断")[0].strip()
    if not text:
        return "原因未记录"
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _human_reason(detail: str) -> str:
    """给人看的失败原因：``RuntimeError: xxx`` 里的异常类型不写给玩家看。"""
    headline = _network_headline(detail)
    if headline:
        return headline
    text = _short_failure(detail, 48)
    prefix, sep, rest = text.partition(": ")
    return rest if sep and prefix.isidentifier() and rest else text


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
    # 这一轮登录的是谁（2026-11-23 用户要求：汇总最前面两行分别是昵称与账号等级）。
    # ``account_seen`` 区分「这轮做过识别但没读出来」和「根本没做识别」：
    # 前者要如实写「未识别账号」，后者一个字都不加（还没升级的用户看到的仍是原样）。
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
        # 回执待确认仍会中止整轮，失败统计保留给已知失败。
        return any(
            not outcome.ok and outcome.status != "awaiting_confirmation"
            for outcome in self.outcomes
        )

    @property
    def any_incomplete(self) -> bool:
        """有路线已证明「资源/业务限制、目标还差一部分」。不算失败，但不能说完成。"""

        return any(
            outcome.status == "resource" and not outcome.is_natural_end()
            for outcome in self.outcomes
        )

    def summary_line(self) -> str:
        """一行给日志/通知用的汇总，例：``世界首领战 ✓ / 骑士团捐赠 ✗ / 竞技场 ✓``。

        ⚠️ **失败的条目必须带一句原因**（2026-10-24 补）。原先只打一个 ✗ ——
        2026-10-24 月光剧场连续失败三次，日志里全是 ``月光剧场 ✗``，真因
        （静默异常 / 收尾失败）一个字都看不到，只能靠翻子进程日志猜。
        ``detail`` 早就记下来了，只是没打出来。

        资源退出不再统一打 ``✓(无剩余内容)``：自然终点写 ``✓``（桌面按成功记），
        已证明的资源限制写 ``—(未完成)``（桌面按未完成记）。旧日志里的
        ``(无剩余内容)`` 仍由 ``desktop.run_progress`` 兼容读取。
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
            if outcome.status == "resource":
                mark = "✓" if outcome.is_natural_end() else "—(未完成)"
                text = f"{outcome.label} {mark}"
            else:
                text = f"{outcome.label} {marks.get(outcome.status, '?')}"
            if outcome.status == "failed" and outcome.detail:
                text += f"[{_short_failure(outcome.detail)}]"
            if outcome.status == "resource" and not outcome.is_natural_end() and outcome.resource_reason:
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

        按**显示词**计数（完成 / 未完成 / 失败 / 已停止 / 未执行），不再单列
        「无剩余内容」：自然终点已并入完成，资源限制进未完成，总数与逐条明细一致。
        """
        words = ("完成", "未完成", "失败", "已停止", "未执行", "待确认")
        counts = {word: 0 for word in words}
        for outcome in self.outcomes:
            word = outcome.display_word()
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
        """一条明细：做了什么、做了多少、用了多久、为什么没做成。"""
        parts = [outcome.label, outcome.display_word()]
        if outcome.cycles is not None:
            if outcome.target_cycles is not None:
                parts.append(f"{outcome.cycles}/{outcome.target_cycles} 轮")
            else:
                parts.append(f"{outcome.cycles} 轮")
        if outcome.outcome_summary:
            parts.append(outcome.outcome_summary)
        if outcome.note:
            parts.append(outcome.note)
        if outcome.closeout_warning:
            parts.append(f"收尾待确认（{_human_reason(outcome.closeout_warning)}）")
        if outcome.elapsed_seconds is not None:
            parts.append(_format_duration(outcome.elapsed_seconds))
        if outcome.resource_reason and outcome.resource_reason not in (
            outcome.note or ""
        ) and outcome.resource_reason not in (outcome.outcome_summary or ""):
            parts.append(_human_reason(outcome.resource_reason))
        if outcome.status in {"failed", "skipped", "stopped", "awaiting_confirmation"} and outcome.detail:
            parts.append(_human_reason(outcome.detail))
        if outcome.status == "not_supported":
            parts.append("当前运行环境不提供此路线")
        return " · ".join(parts)

    def result_lines(self) -> list[str]:
        """界面结果卡 / 日志用的逐条明细。

        最前面是「这轮是谁」的两行（用户 2026-11-23 定：账号名一行、等级一行，
        后面接原来的输出），其余内容与加账号之前完全一致。
        """

        lines = self._account_lines()
        lines.append(self._headline())
        lines.extend(self._outcome_line(outcome) for outcome in self.outcomes)
        if self.aborted_reason:
            lines.append(f"已中止：{self.aborted_reason}")
        if self.countdown_note:
            lines.append(self.countdown_note)
        return lines

    def brief_lines(self) -> list[str]:
        """QQ 通知用的精简版：不带分项耗时，但失败原因和中止原因必须留着。"""

        lines = self._account_lines()
        lines.append(self._headline())
        for outcome in self.outcomes:
            parts = [outcome.label, outcome.display_word()]
            if outcome.cycles is not None:
                if outcome.target_cycles is not None:
                    parts.append(f"{outcome.cycles}/{outcome.target_cycles}轮")
                else:
                    parts.append(f"{outcome.cycles}轮")
            if outcome.outcome_summary:
                parts.append(outcome.outcome_summary)
            if outcome.note:
                parts.append(outcome.note)
            if outcome.resource_reason and outcome.resource_reason not in (
                outcome.note or ""
            ) and outcome.resource_reason not in (outcome.outcome_summary or ""):
                parts.append(_human_reason(outcome.resource_reason))
            if outcome.closeout_warning:
                parts.append(f"收尾待确认（{_human_reason(outcome.closeout_warning)}）")
            if outcome.status in {"failed", "skipped", "stopped", "awaiting_confirmation"} and outcome.detail:
                parts.append(_human_reason(outcome.detail))
            lines.append(" ".join(parts))
        if self.aborted_reason:
            lines.append(f"中止原因：{self.aborted_reason}")
        return lines


def normalize_selection(selected: object) -> tuple[str, ...]:
    """把界面传来的勾选规整成「有次序、去重、且都是已知路线」的模式名元组。

    - ``None`` ⇒ 默认清单（``DAILY_TASKS``）。这是命令行 ``--daily`` 不带
      ``--daily-tasks`` 时的兜底；界面永远显式传自己勾的那几条。
    - 显式传入 ⇒ **严格按传入顺序保留**：勾选先后就是执行顺序（用户 2026-09-29
      拍板：次序由他定，不再由本模块写死）。同一个模式名出现两次只算第一次。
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
    # 整轮跑完之后的**收尾巡检**（用户 2026-11-12 要求）：现在只有一项 ——
    # 走一趟支线故事、把刷新倒计时读下来。**不跑游戏、不占次数的纯读**，
    # 失败绝不影响本轮结论（读不到就是"这次没读到"，不是"今天没做完"）。
    inspect: Optional[Callable[[], object]] = None,
    on_outcome: Callable[[DailyOutcome], None] | None = None,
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

    for mode in modes:
        segment_started = time.monotonic()
        spec = get_mode(mode)
        label = spec.label
        cycles = overrides.get(mode, spec.default_cycles)

        # 只放 PC 素材的路线在模拟器上必然缺图（构造期 FileNotFoundError）⇒
        # 直接跳过并记一笔，不让一条「素材还没做」的路线把整轮连打打断。
        # ⚠️ 记成 ``skipped`` 而不是失败：这不是故障，是素材边界（见 ``PC_ONLY_ROUTES``）。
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
                        detail="上一段之后回不到首页，为避免连锁失败未执行",
                        elapsed_seconds=_elapsed_since(segment_started),
                    )
                )
                break

        try:
            result = run_mode(
                spec=spec,
                dry_run=dry_run,
                max_cycles=cycles,
                start_state=spec.default_state,
                window_backend=window_backend,
                stop_file=stop_file,
                params=(params or {}).get(mode),
            )
        except ManualStop as error:
            # 用户按了 P：停下来的语义是「别跑了」，整轮到此为止，
            # 但**不改已经跑完那几条的结论**。
            report.stopped_by_user = True
            record(
                DailyOutcome(
                    mode=mode,
                    label=label,
                    status="failed" if isinstance(error, RecoveryStopped) else "stopped",
                    detail=str(error) if isinstance(error, RecoveryStopped) else "用户手动停止",
                    cycles=interrupted_cycles(error),
                    target_cycles=cycles,
                    elapsed_seconds=_elapsed_since(segment_started),
                )
            )
            break
        except (PurchaseReceiptUnclear, SharedNoticeCloseUnconfirmed, SceneEvidenceUnconfirmed) as error:
            # 保留购买对账现场或无法确认关闭点的前景弹窗。
            purchase_pending = isinstance(error, PurchaseReceiptUnclear)
            detail = f"{type(error).__name__}: {error}"
            record(
                DailyOutcome(
                    mode=mode,
                    label=label,
                    status="awaiting_confirmation" if purchase_pending else "failed",
                    detail=detail,
                    cycles=interrupted_cycles(error),
                    target_cycles=cycles,
                    elapsed_seconds=_elapsed_since(segment_started),
                )
            )
            reason = (
                "购买回执未明，保留对账现场，整轮到此为止"
                if purchase_pending
                else str(error)
            )
            report.aborted_reason = f"{label} {reason}"
            break
        except Exception as error:  # noqa: BLE001 —— 单条失败不该带崩整轮
            record(
                DailyOutcome(
                    mode=mode,
                    label=label,
                    status="failed",
                    detail=f"{type(error).__name__}: {error}",
                    cycles=interrupted_cycles(error),
                    target_cycles=cycles,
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
        if getattr(result, "closeout_aborted", False) is True:
            report.aborted_reason = f"{label} {closeout_warning}"
            break

    if inspect is not None and _should_inspect(report, dry_run=dry_run):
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
