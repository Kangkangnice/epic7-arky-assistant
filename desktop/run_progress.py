"""从可执行计划和 Worker 日志读取运行进度，供桌面界面展示。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import re

from auto_game_unified.core.run_events import (
    PROGRESS_PREFIX, RESULT_PREFIX, STARTED, SUMMARY_PREFIX,
)

PENDING = "pending"
RUNNING = "running"
DONE = "done"
IDLE = "idle"
SUCCESS = "success"
FAILURE = "failure"
STOPPING = "stopping"
STOPPED = "stopped"
RESOURCE_EXHAUSTED = "resource_exhausted"
SKIPPED = "skipped"
AWAITING_CONFIRMATION = "awaiting_confirmation"

OUTCOME_LABELS = {
    IDLE: "准备执行",
    RUNNING: "进行中",
    SUCCESS: "本轮完成",
    FAILURE: "任务失败",
    STOPPING: "正在安全停止",
    STOPPED: "已停止",
    RESOURCE_EXHAUSTED: "未完成",
    SKIPPED: "有任务跳过",
    AWAITING_CONFIRMATION: "结果待确认",
}

STATUS_LABELS = {PENDING: "待执行", RUNNING: "进行中", DONE: "已结束"}
RESULT_STATUS_LABELS = {
    **OUTCOME_LABELS,
    **STATUS_LABELS,
    SUCCESS: "已完成",
    FAILURE: "失败",
    SKIPPED: "跳过",
}

_SUMMARY_ITEM = re.compile(r"(.+?) ([✓✗—])(?=$|\(|\[)")
_CLOSEOUT_WARNING = "[收尾待确认]"
_LIVE_OUTCOMES = {
    "completed": SUCCESS,
    "failed": FAILURE,
    "resource": RESOURCE_EXHAUSTED,
    "stopped": STOPPED,
    "awaiting_confirmation": AWAITING_CONFIRMATION,
    "purchase_pending": AWAITING_CONFIRMATION,
    "skipped": SKIPPED,
    "not_supported": SKIPPED,
}


@dataclass(frozen=True)
class RouteProgress:
    """一条路线在窄条里的样子。"""

    mode: str
    label: str
    status: str


class RunProgress:
    """记录执行顺序与正式汇总确认的路线结果。"""

    def __init__(self, routes: Iterable[tuple[str, str]], *, legacy_mode_lines: bool = True) -> None:
        self._routes = tuple(RouteProgress(mode, label, PENDING) for mode, label in routes)
        self._statuses = [PENDING] * len(self._routes)
        self._current = -1
        self._current_observed = False
        self._current_fraction: float | None = None
        self._current_is_elapsed = False
        self._current_goal: int | None = None
        self._current_units = 0
        self._legacy_mode_lines = legacy_mode_lines
        self._finished = False
        self._aborted = False
        self._receipt_pending = False
        self._reported: dict[str, str] = {}
        self._started_modes: set[str] = set()
        self._explicit_skips: set[str] = set()
        if self._routes:
            self._statuses[0] = RUNNING
            self._current = 0
        self._index_by_token: dict[str, int] = {}
        for index, route in enumerate(self._routes):
            self._index_by_token[route.mode] = index
            self._index_by_token[route.label] = index

    @property
    def items(self) -> tuple[RouteProgress, ...]:
        """兼容原有进度清单，DONE 表示已离开该路线。"""
        return tuple(
            RouteProgress(route.mode, route.label, self._statuses[index])
            for index, route in enumerate(self._routes)
        )

    @property
    def result_items(self) -> tuple[RouteProgress, ...]:
        """逐路线结果，已离开的路线在收到正式汇总前显示待确认。"""
        return tuple(
            RouteProgress(
                item.mode,
                item.label,
                self._reported.get(
                    item.mode, AWAITING_CONFIRMATION if item.status == DONE else item.status
                ),
            )
            for item in self.items
        )

    @property
    def current_fraction(self) -> float | None:
        """Real confirmed route units divided by its known goal, or indeterminate."""
        return self._current_fraction

    @property
    def current_completed(self) -> bool:
        """Whether the current route has a confirmed successful terminal result."""
        return self._current >= 0 and self._reported.get(self._routes[self._current].mode) == SUCCESS

    @property
    def current_is_elapsed(self) -> bool:
        return self._current_is_elapsed

    @property
    def completed_count(self) -> int:
        return sum(status == SUCCESS for status in self._reported.values())

    @property
    def processed_count(self) -> int:
        """有结论的执行路线数，失败和资源耗尽也占一条。"""
        return sum(status != SKIPPED or mode in self._explicit_skips
                   for mode, status in self._reported.items())

    @property
    def total_count(self) -> int:
        return len(self._routes)

    @property
    def finished(self) -> bool:
        return self._finished

    @property
    def active_label(self) -> str:
        return self._routes[self._current].label if self.active_mode else ""

    @property
    def active_mode(self) -> str:
        if self._finished or self._current < 0 or self._statuses[self._current] != RUNNING:
            return ""
        return self._routes[self._current].mode

    def note_line(self, line: str) -> None:
        """识别路线切换、实时结算和整轮汇总。"""
        if not self._routes or self._finished:
            return
        if line.startswith(PROGRESS_PREFIX):
            mode, _, outcome = line.removeprefix(PROGRESS_PREFIX).partition(" ")
            index = self._index_by_token.get(mode)
            if outcome == STARTED:
                if index is not None:
                    self._note_started(index)
                return
            if outcome.startswith(("units ", "elapsed ")) and index == self._current and mode not in self._reported:
                fields = outcome.split()
                if len(fields) == 3 and all(
                    field.isascii() and field.isdecimal() and len(field) <= 12 for field in fields[1:]
                ):
                    completed, goal = map(int, fields[1:])
                    elapsed = fields[0] == "elapsed"
                    new_goal = self._current_goal is None
                    if (
                        0 <= completed <= goal and goal > 0
                        and (new_goal or (goal == self._current_goal and elapsed == self._current_is_elapsed))
                        and completed >= self._current_units
                    ):
                        self._current_goal, self._current_units = goal, completed
                        self._current_fraction = completed / goal
                        self._current_is_elapsed = elapsed
                return
            status = _LIVE_OUTCOMES.get(outcome)
            if index is not None and status is not None:
                if outcome == "purchase_pending":
                    self._receipt_pending = True
                if outcome == "not_supported" or (outcome == "skipped" and mode in self._started_modes):
                    self._explicit_skips.add(mode)
                self._record_result(index, status)
            return
        if line.startswith(SUMMARY_PREFIX):
            self._note_summary(line.removeprefix(SUMMARY_PREFIX))
            return
        if not self._legacy_mode_lines:
            return
        tail = line.partition("模式=")[2]
        if not tail:
            return
        parts = tail.split(maxsplit=1)
        if not parts:
            return
        index = self._index_by_token.get(parts[0])
        if index is not None:
            self._note_started(index)

    def _note_started(self, index: int) -> None:
        if index < self._current or self._routes[index].mode in self._reported:
            return
        if index > self._current:
            self._close_current()
            self._current = index
            self._current_fraction = None
            self._current_is_elapsed = False
            self._current_goal, self._current_units = None, 0
            self._statuses[index] = RUNNING
        self._current_observed = True
        self._started_modes.add(self._routes[index].mode)

    def _note_summary(self, summary: str) -> None:
        body, aborted, _reason = summary.partition(" ｜ 已中止：")
        self._aborted = bool(aborted)
        self._statuses = [PENDING] * self.total_count
        labels = {route.label: index for index, route in enumerate(self._routes)}
        for entry in body.split(" / "):
            entry = entry.strip()
            match = _SUMMARY_ITEM.match(entry)
            if match is None or match[1] not in labels:
                continue
            index = labels[match[1]]
            mark = match[2]
            detail = entry[match.end():]
            if mark == "—" and detail == "(待确认)":
                self._receipt_pending = True
                status = AWAITING_CONFIRMATION
            elif mark != "✗" and detail.endswith(_CLOSEOUT_WARNING):
                # 已发出不可逆输入但没拿到回执 / 收尾未稳定：待确认优先于完成与早停。
                status = AWAITING_CONFIRMATION
            elif mark == "✓":
                # 纯 ✓ 为成功；兼容既有汇总的 ✓(无剩余内容)，映射为资源耗尽。
                status = {
                    "": SUCCESS,
                    "(正常结束)": SUCCESS,
                    "(无剩余内容)": RESOURCE_EXHAUSTED,
                }.get(detail, AWAITING_CONFIRMATION)
            elif mark == "✗":
                status = FAILURE
            elif detail.startswith(("(未完成)", "(无剩余内容)", "(资源耗尽)")):
                # 资源限制状态允许附加方括号原因。
                status = RESOURCE_EXHAUSTED
            else:
                status = STOPPED if detail == "(已停止)" else SKIPPED
                if status == SKIPPED and (detail == "(当前环境不支持)" or self._routes[index].mode in self._started_modes):
                    self._explicit_skips.add(self._routes[index].mode)
            self._record_result(index, status)
        self._finished = True

    def _record_result(self, index: int, status: str) -> None:
        self._reported[self._routes[index].mode] = status
        self._statuses[index] = PENDING if status == SKIPPED else DONE

    def outcome(self, exit_code: int | None) -> str:
        """结合进程终态与业务汇总给出本轮结论。"""
        if exit_code == 130:
            return STOPPED
        reported = self._reported.values()
        if self._receipt_pending:
            return AWAITING_CONFIRMATION
        if self._aborted or FAILURE in reported or exit_code not in {0, 2}:
            return FAILURE
        if exit_code == 2 and self.total_count == self.completed_count == 1:
            return SUCCESS
        if exit_code == 2 or RESOURCE_EXHAUSTED in reported:
            return RESOURCE_EXHAUSTED
        if AWAITING_CONFIRMATION in reported:
            return AWAITING_CONFIRMATION
        if SKIPPED in reported:
            return SKIPPED
        if self.total_count and self.completed_count == self.total_count:
            return SUCCESS
        return AWAITING_CONFIRMATION

    def _close_current(self) -> None:
        if self.active_mode:
            self._statuses[self._current] = DONE if self._current_observed else PENDING

    def finish(self, *, complete_current: bool = True) -> None:
        """缺少汇总时，只结束已观察到日志的当前路线。

        ``complete_current=False``（手动停止或运行失败）时当前路线退回待执行，
        已结束的路线不受影响。
        """
        if self._finished:
            return
        self._finished = True
        if self._current < 0 or self._routes[self._current].mode in self._reported:
            return
        done = self._current_observed and complete_current
        self._statuses[self._current] = DONE if done else PENDING


# ── 逐条明细的拆分（只给结果卡排版用，不参与任何判据）──────────────────────
# ``daily_tasks.result_lines()`` 打出来的是「名称 · 状态 · 轮次 · 用时 · 原因」这种
# 给人看的短句。结果卡要把一条路线排成一行，就得把这几段拆开。
#
# 独立维护解析词表，避免桌面进程导入任务执行链路。
# 未知状态返回 None，由界面保留原始文本。
RESULT_STATUS_WORDS = frozenset(
    {"完成", "正常结束", "未完成", "未记录结算", "未出战", "失败", "已停止", "未执行", "待确认", "无剩余内容", "当前环境不支持"}
)
# 兼容仍可能从既有运行产物读到的结果状态词。
_LEGACY_STATUS_WORDS = {"无剩余内容": "未完成", "当前环境不支持": "未执行"}
_REASON_WORDS = frozenset({"失败", "已停止", "未执行", "未完成", "待确认"})
_NOT_SUPPORTED_NOTE = "当前运行环境不提供此路线"
_DURATION = re.compile(r"^(?:\d+分\d{2}秒|\d+秒)$")
_CYCLES = re.compile(r"^\d+(?:/\d+)? [轮关场层段局]$")
_ELAPSED = re.compile(r"总用时\s*(\d+分\d{2}秒|\d+秒)")
_HEADLINE_PREFIX = "任务 "


@dataclass(frozen=True)
class ResultLine:
    """一条路线在结果卡里的样子。

    ``meta`` 只放能对齐的短字段（轮次、用时）；成句的东西（战绩、做了什么）
    放 ``text``，跟提醒与原因一起走第二行 —— 混进 meta 会把那一行撑长，
    状态列就被挤得跟别的行对不齐。
    """

    label: str
    status: str
    meta: str
    note: str
    reason: str
    text: str = ""


def parse_result_line(line: str) -> ResultLine | None:
    """拆一行明细。拆不出来返回 ``None``（调用方回落成整段文本）。"""
    tokens = [token.strip() for token in line.split(" · ") if token.strip()]
    if len(tokens) < 2 or tokens[1] not in RESULT_STATUS_WORDS:
        return None
    raw_status = tokens[1]
    status = _LEGACY_STATUS_WORDS.get(raw_status, raw_status)
    label, rest = tokens[0], tokens[2:]
    notes = [token for token in rest if token.startswith("收尾待确认")]
    rest = [token for token in rest if not token.startswith("收尾待确认")]
    if raw_status == "当前环境不支持":
        rest = [token for token in rest if token != _NOT_SUPPORTED_NOTE]
    # 失败、停止与未执行的原因排在最后（见 ``DailyReport._outcome_line`` 的拼接顺序），
    # 而「用时」也是这个位置 —— 靠形状区分：用时永远是「N秒 / N分NN秒」。
    reason = ""
    if status in _REASON_WORDS and rest and not _DURATION.match(rest[-1]):
        reason = rest.pop()
    meta = [token for token in rest if _DURATION.match(token) or _CYCLES.match(token)]
    text = [token for token in rest if token not in meta]
    return ResultLine(
        label,
        status,
        " · ".join(meta),
        notes[0] if notes else "",
        reason,
        "；".join(text),
    )


def parse_result_details(
    lines: Iterable[str],
) -> tuple[tuple[ResultLine, ...], str, tuple[str, ...]]:
    """把多行明细拆成（逐条结果, 总账行, 其余说明）。

    其余说明保留账号、中止原因、巡检等非明细文本。
    """
    rows: list[ResultLine] = []
    extra: list[str] = []
    headline = ""
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        parsed = parse_result_line(line)
        if parsed is not None:
            rows.append(parsed)
        elif line.startswith(_HEADLINE_PREFIX) and _ELAPSED.search(line):
            headline = line
        else:
            extra.append(line)
    return tuple(rows), headline, tuple(extra)


def elapsed_of(headline: str) -> str:
    match = _ELAPSED.search(headline)
    return match.group(1) if match else ""


def extract_run_result(
    lines: Iterable[str],
) -> tuple[str | None, tuple[str, ...]]:
    """从最近日志提取最后一次整轮结算：汇总与逐条明细。

    只识别 ``main._print_run_report`` 输出的两组前缀。以最后一行「每日任务汇总」为界，
    往后的明细才算数 —— 免得把上一次运行残留的行混进结果卡。
    认不出来返回 ``(None, ())``，界面回落成不显示，不会误操作。
    """
    items = list(lines)
    start = next(
        (
            index
            for index in range(len(items) - 1, -1, -1)
            if items[index].startswith(SUMMARY_PREFIX)
        ),
        None,
    )
    if start is None:
        return None, ()
    summary = items[start].split("：", 1)[1].strip()
    details = tuple(
        line.split("：", 1)[1].strip()
        for line in items[start + 1 :]
        if line.startswith(RESULT_PREFIX)
    )
    return summary, details
