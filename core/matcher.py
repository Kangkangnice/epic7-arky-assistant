import hashlib
import math
import os
import sys
from collections import Counter, OrderedDict
from contextlib import AbstractContextManager, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from typing import Callable, Iterator, Optional, ParamSpec, TypeVar

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.recognition_trace import (
    recognition_active, record_match, record_observation, register_template_source,
    template_source,
)


# Default for standalone replay tools; production scopes the backend per run.
# It selects a matching strategy, not game rules.
ACTIVE_BACKEND = "pc"
_BACKEND_SCOPE: ContextVar[str | None] = ContextVar("matching_backend", default=None)
# None means no verified runtime scope. Never infer a visual profile from the backend.
_OVERSEAS_TEXT_SCOPE: ContextVar[bool | None] = ContextVar("overseas_text_scope", default=None)
_P = ParamSpec("_P")
_R = TypeVar("_R")


def set_active_backend(backend: str) -> None:
    """Compatibility setter for standalone replay and experiment callers."""
    global ACTIVE_BACKEND
    ACTIVE_BACKEND = backend


def active_backend() -> str:
    return _BACKEND_SCOPE.get() or ACTIVE_BACKEND


@contextmanager
def matching_backend(backend: str) -> Iterator[None]:
    """Isolate matching backend for one complete execution context."""
    if backend not in ("emulator", "pc"):
        raise ValueError(f"Invalid matching backend: {backend}")
    token = _BACKEND_SCOPE.set(backend)
    try:
        yield
    finally:
        _BACKEND_SCOPE.reset(token)


@contextmanager
def overseas_text_scope() -> Iterator[None]:
    """Start an independent visual profile for a route or daily probe."""
    token = _OVERSEAS_TEXT_SCOPE.set(False)
    try:
        yield
    finally:
        _OVERSEAS_TEXT_SCOPE.reset(token)


def configure_overseas_text(enabled: bool) -> None:
    """Set the verified runtime profile, without changing the input backend."""
    if _OVERSEAS_TEXT_SCOPE.get() is not None:
        _OVERSEAS_TEXT_SCOPE.set(enabled and active_backend() == "emulator")


def overseas_text_enabled() -> bool:
    return active_backend() == "emulator" and _OVERSEAS_TEXT_SCOPE.get() is True


def render_compensation_enabled(profile_enabled: bool) -> bool:
    """选择已登记的图像渲染补偿；不能用作业务许可或输入后端判定。"""
    return profile_enabled or overseas_text_enabled()


def text_fallback_scales() -> tuple[float, ...]:
    if render_compensation_enabled(active_backend() == "pc"):
        return TEXT_FALLBACK_SCALES
    return ()


def route_matching_backend(function: Callable[_P, _R]) -> Callable[_P, _R]:
    """Scope a keyword-only route entry accepting window_backend."""
    @wraps(function)
    def scoped(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        backend = kwargs.get("window_backend", "emulator")
        if not isinstance(backend, str):
            raise ValueError("window_backend must be a string")
        with matching_backend(backend):
            return function(*args, **kwargs)
    return scoped


@dataclass(frozen=True)
class Match:
    center: tuple[int, int]
    score: float
    # 命中所用的模板缩放比例（1.0 = 原尺寸）。诊断要能说清「是在哪一档尺子上
    # 认出来的」—— 只报分数的话，「分数=0.94」到底是画面变了还是尺子换了，
    # 事后完全看不出来。
    scale: float = 1.0


# ── 匹配模式：把「控件」从「背景」里抠出来 ──────────────────────────────────────
#
# ``TM_CCOEFF_NORMED`` 把模板的**背景**也一起算进相似度。同一个控件画在不同的
# 场景底图上，分数会掉到阈值以下 —— 判据「看着好好的」，其实已经失效，而且
# 失效方式很隐蔽：分数只是「低了一点」，不是报错。
#
# 标定样本：`story/auto_off.png` 在月塔深色底图上的原样分数为 0.7492~0.7704，
# 白掩膜为 0.9214；竞技场自动关闭帧为 0.7953 → 0.9280。
#
# 为什么「白色像素」是对的：右上那排图标（倍速 / 自动 / 聊天）是**纯白矢量图**，
# 背景是照片或渐变。把两侧都压成「哪些像素是白的」之后，留下的只有**控件形状**，
# 底图被抹平 ⇒ 判据与背景无关，同一条路线换场景、或新路线复用同一张模板都不必重裁。
#
# ⚠️ 白色下界取 200，**不要退回 180**。180 会把「亮灰底图」整片算成白色：
# 实测 `epic7_expedition/battle.png`（浅灰天空）同一帧 180 只剩 0.4085、
# 200 有 0.8347 —— 掩膜糊成一整块白，图标反而认不出来。亮场景下 180 等于瞎。
#
# 原样和白掩膜须单独标定阈值；两种口径的分数不在同一量纲。
# 标定样本中，原样正例可低至 0.44，白掩膜正例最低为 0.92。
MATCH_MODE_RAW = "raw"
MATCH_MODE_WHITE_MASK = "white_mask"
# ── 「同一块 UI 被另一个客户端换个画法」的兜底口径 ─────────────────────────────
#
# PC 客户端与模拟器里的画面**位置一致、尺寸一致**（实测落点差 1~2 像素），
# 但同一颗按钮的**像素级刻画方式**不同（抗锯齿 / 栅格化取整），差异全部挤在
# 文字笔画那一圈薄边上 —— 那圈边只占 1%~13% 的像素，其中约一半差得很大。
# 标定样本中，同一张模板在 PC 上的原样分数为 0.58~0.84。
#
# 两端同时轻微低通（高斯）能把这些高频差别抹平，分数显著回升，
# 这也是自动化圈里成熟的做法（「给模板做 0.5~1 像素模糊以模拟抗锯齿」）。
#
# ⚠️ **不要把它当成默认口径**：模糊会同时抬高「冒牌货」的分数
# （实测「退出确认弹窗」被抬到 0.843，比 PC 真机的 0.839 还高）。
# 所以它只能**逐锚点、且以「原样不过阈才补一次」的方式**启用，
# 启用前必须跑全库夹具扫描确认「漏掉真页 / 放进冒牌」都是 0。
MATCH_MODE_SMOOTH = "smooth"
MATCH_MODES = (MATCH_MODE_RAW, MATCH_MODE_WHITE_MASK, MATCH_MODE_SMOOTH)
WHITE_PIXEL_THRESHOLD = 200
# σ=2.0 的标定依据（308 张夹具，以原样口径结论为基准）：
#   * 1.3 时「开始战斗」只有 0.879（阈 0.90）—— 救不动；
#   * 2.0 时它到 **0.939**，且**翻转数 0**；
#   * **2.5 起就有翻转**（「选择队伍」那两张会被误放进来），3.0 更是放到 14 张。
# ⇒ 2.0 是唯一「既够用又零翻转」的档位，**别再往上调**。
SMOOTH_SIGMA = 2.0


def white_mask(
    image: np.ndarray, threshold: int = WHITE_PIXEL_THRESHOLD
) -> np.ndarray:
    """把「近乎纯白的像素」抠成 0/255 单通道掩膜。

    三通道**都**要 >= ``threshold`` 才算白，而不是「灰度 > threshold」：亮但
    带色的像素（图标旁边的高光、浅色插画）不该混进形状里，否则掩膜会把底图
    的一部分也算成控件。

    返回单通道（``uint8``）—— 与输入的三通道 RGB 形状不同，所以两种口径的
    缓存指纹天然不会撞。
    """
    if (
        type(image) is np.ndarray
        and image.ndim == 3
        and image.shape[2] == 3
        and image.dtype == np.uint8
        and image.size
        and isinstance(threshold, int)
        and 0 <= threshold <= 255
    ):
        # inRange 同时检查三通道并直接输出 0/255，省掉逐通道布尔数组。
        return cv2.inRange(image, (threshold,) * 3, (255,) * 3)  # type: ignore[call-overload]
    if image.ndim == 2:
        bright = image >= threshold
    else:
        bright = np.all(image[:, :, :3] >= threshold, axis=2)
    return bright.astype(np.uint8) * 255


# 传统低通兜底登记：原样未过阈才尝试，阈值不放宽。
# 登记使用锚点名，导航 arena_ready 与路线 list_ready 共用图形但须分别声明。
# 标定（sigma=2.0）：lobby_arena 0.794→0.872，arena_ready/list_ready 0.841→0.977，
# challenge 0.877→0.939，battle_start 0.711→0.939；confirm 0.864/0.871→0.970/0.976。
# lobby_battle 是反例，不得加入。confirm 同类结算页可共用，不应扩大至异类页面。
# 增补登记须验证正反例与独立留出；现行共享文字策略另见 vision_session。
SMOOTH_FALLBACK_ANCHORS: frozenset[str] = frozenset(
    {
        "lobby_arena",   # 判大厅
        "arena_ready",   # 导航层对「对手列表」的叫法
        "list_ready",    # 竞技场路线对同一张图的叫法
        "challenge",     # 已选中对手（阈 0.90，PC 原样 0.877）
        "battle_start",  # 队伍选择页的「开始战斗」（阈 0.90，PC 原样 0.711）
        "confirm",       # 结算页「确认」（阈 0.90，PC 原样 0.864/0.871，σ=2.0 → 0.97+）
        # 月塔「入场」共用字形：导航与路线各有名称，两端原样约0.811，低通约0.942。
        "tower_home",
        "home_enter",
    }
)


# 尺度扫描处理物理尺寸变化，与同尺寸低通不同。原样不达阈才扫描候选尺度。
# 归一化相关匹配不归一化尺度；card_hint 标定 1.00 时 0.9998/0.6448，
# 0.98 时 0.6661/0.9404，两档真值不能由单一缩放覆盖。
# 多候选可能抬高反例分数，须逐锚点登记，并通过正反例及护栏回归。
SCALE_FALLBACK_ANCHORS: frozenset[str] = frozenset(
    {
        # ── 月塔 ────────────────────────────────────────────────────────────
        # 「准备战斗」页的开始按钮与标题。
        "team_battle_start",
        "prepare_title",
        # 「三选一装置」页提示与确认按钮，覆盖上方两档尺寸。
        "card_hint",
        "card_decide",
        # 战斗失败页用 FAILED 白字掩膜，打满 25 层的终点屏和赛季入口标题用文字模板，
        # 平台半宽只有 ±0.00~0.01（`tools/report_scale_margin.py`）。
        "battle_failed",
        "conquer_title",
        "season_tower_title",
        # ── 主线 ────────────────────────────────────────────────────────────
        "stamina_material",  # ±0.01
        "next_stage",        # ±0.02
        # ── 迷宫 ────────────────────────────────────────────────────────────
        "battle_turn_bar",     # ±0.01
        "lobby_episode_menu",  # ±0.02
        # ── 月光剧场 ────────────────────────────────────────────────────────
        "battle_clear",        # ±0.01
        "entry_card",          # ±0.02
        "reward_popup_close",  # ±0.02
        # 分集页「进行观览」：PC 白字包围盒 123×30，模板 120×29。
        # 白掩膜原样 0.7658、×1.02 为 0.8504（阈 0.80）；反例 episode_fresh
        # 在 ×1.02 为 0.5859。raw 口径会在指南、购票、奖励覆盖帧上给出
        # 0.974~1.000，不用于此锚点。
        "watch_button",        # ±0.03
        # ── 世界首领战 ──────────────────────────────────────────────────────
        "result_title",       # ±0.02
        "team_select_title",  # ±0.02
        "worldboss_title",    # ±0.02
        # ── 跨路线共用 ──────────────────────────────────────────────────────
        # 右上角「自动战斗已关闭」：月塔 / 竞技场 / 主线三处共用同一张图、同一套
        # 判据。它只有 0.9214 对阈 0.85（余量 0.07），平台半宽 ±0.02 —— 三处里
        # 任何一处漂移都会让「自动战斗没开」判不出来，进而**整场战斗不点自动**。
        "auto_off",
        # 导航层大厅横幅（Episode / 支线故事）：PC 正例原样 0.7937、×0.97
        # 为 0.8718（阈 0.80）。另以 335 张夹具核对，补扫未新增过阈样本。
        "lobby_story",
    }
)
# 扫描档位（**不含 1.00** —— 原尺寸由常规路径先比掉了）。
# 步长取 0.01 而不是 0.02：上面那张表已经证明 0.02 的偏差足以把分数打到阈下，
# 粗一档就等于扫了个寂寞。范围取 **±3%**：实测漂移最大的一处是 476x69 → 461x67，
# 即 ×0.9685（−3.15%）—— 只扫 ±2% 会在最坏那一档上刚好扫不到。
SCALE_FALLBACK_STEPS: tuple[float, ...] = (0.97, 0.98, 0.99, 1.01, 1.02, 1.03)


# ── 文本控件的 PC 渲染差异：低通 + 近原生尺度 ─────────────────────────────────
#
# 文字控件的 PC 栅格化差异适用类别级回退；其他名单按锚点登记。
# 八条路线实测：raw 0.44~0.82，同帧 σ=2.0 + ×1.01~1.03 为 0.85~0.99。
#
# ⚠️ 仍然不是全局模糊：调用方必须显式声明「这颗是文字」（route 的 TEXT 声明 /
# AtomEvidence.text_fallback）；原样优先、只试近原生尺度、仍用锚点自己的阈值；
# 白掩膜控件不切换口径。全库夹具审计要求「漏真页 = 0、放冒牌 = 0」。
TEXT_FALLBACK_SCALES: tuple[float, ...] = (1.0, 1.01, 1.02, 1.03, 0.99, 0.98)
# 仅把 PC 名称级已登记的文字/含中文控件接入外服视觉范围；不迁移图标、
# 英文战斗状态、资源素材、回合条或 Episode 图文入口的尺寸策略。
OVERSEAS_NAMED_TEXT_ANCHORS = (
    SMOOTH_FALLBACK_ANCHORS | SCALE_FALLBACK_ANCHORS
) - frozenset({
    "stamina_material", "battle_turn_bar", "lobby_episode_menu", "battle_clear",
    "entry_card", "auto_off", "battle_failed", "lobby_story",
})
# 列表与已选中的挑战按钮必须以相同字形候选口径比较。
_OVERSEAS_ARENA_STATE_TEXT = frozenset({"arena_ready", "list_ready", "challenge"})


def overseas_named_text(name: str | None) -> bool:
    return overseas_text_enabled() and name in OVERSEAS_NAMED_TEXT_ANCHORS


def overseas_arena_state_text(name: str | None) -> bool:
    return overseas_text_enabled() and name in _OVERSEAS_ARENA_STATE_TEXT

# 原样失败后只有「近失」才值得换口径。实测：真文本 0.44~0.82（阈 0.80~0.90）
# 应重试；正确缺席的锚点 0.22/0.33 不重试。取 0.40 是两类样本之间的空档，
# 不是按某个阈值凑出来的。
#
# `locate_with_fallback(text=True)` 以调用方显式声明 TEXT 为许可；该声明本身
# 就是许可，且原样结果仍要过锚点自己的阈值。本常量用于「空结果也必须报告峰值」
# 的入口（`scan_repeated_with_fallback`、严格证据读取），那里没有单点候选可复核。
TEXT_FALLBACK_NEAR_MISS = 0.40



# The observer is scoped to the current execution context, not a process-wide
# monkeypatch. It is deliberately inactive on the normal production path.
MatchObserver = Callable[
    [str, np.ndarray, np.ndarray, float, tuple[int, int, int, int] | None,
     tuple[int, int] | None, str, Match | None], None
]
_MATCH_OBSERVER: ContextVar[MatchObserver | None] = ContextVar("match_observer", default=None)
_DIRECT_MATCH_OBSERVER: ContextVar[MatchObserver | None] = ContextVar(
    "direct_match_observer", default=None,
)


class MatchEntryCoverage:
    """Bounded, opt-in public entry ledger; no images or machine-local paths."""

    def __init__(self, max_sites: int = 2048) -> None:
        self.max_sites = max_sites
        self.counts: Counter[str] = Counter()
        self.sites: Counter[tuple[str, str, str, int, str]] = Counter()
        self.unrecorded_calls = 0

    def record(self, api: str, module: str, function: str, line: int) -> None:
        self.counts[api] += 1
        key = (api, module, function, line, active_backend())
        if key in self.sites or len(self.sites) < self.max_sites:
            self.sites[key] += 1
        else:
            self.unrecorded_calls += 1

    def report(self) -> dict:
        return {
            "api_counts": dict(self.counts),
            "unrecorded_calls": self.unrecorded_calls,
            "sites": [
                {"api": api, "module": module, "function": function,
                 "line": line, "backend": backend, "count": count}
                for (api, module, function, line, backend), count in sorted(self.sites.items())
            ],
        }


_MATCH_ENTRIES: ContextVar[MatchEntryCoverage | None] = ContextVar(
    "match_entries", default=None,
)


@contextmanager
def observe_match_entries(*, max_sites: int = 2048) -> Iterator[MatchEntryCoverage]:
    """Count external API calls, excluding internal matcher and shadow calls."""
    if max_sites < 1:
        raise ValueError("Invalid match entry budget")
    ledger = MatchEntryCoverage(max_sites)
    token = _MATCH_ENTRIES.set(ledger)
    try:
        yield ledger
    finally:
        _MATCH_ENTRIES.reset(token)


def _note_match_entry(api: str) -> None:
    ledger = _MATCH_ENTRIES.get()
    if ledger is None:
        return
    caller = sys._getframe(2)
    if caller.f_globals is globals():
        return
    ledger.record(api, caller.f_globals.get("__name__", ""),
                  caller.f_code.co_name, caller.f_lineno)


def _notify_match_observer(observer: MatchObserver, name: str,
                           screen: np.ndarray, template: np.ndarray, threshold: float,
                           region: tuple[int, int, int, int] | None,
                           reference_size: tuple[int, int] | None, mode: str,
                           result: Match | None) -> None:
    # Experimental work is not production coverage, even if the observer calls
    # the same public matcher. Prevent recursive notification and double-counting.
    entries_token = _MATCH_ENTRIES.set(None)
    observer_token = _MATCH_OBSERVER.set(None)
    direct_token = _DIRECT_MATCH_OBSERVER.set(None)
    try:
        observer(name, screen, template, threshold, region, reference_size, mode, result)
    finally:
        _DIRECT_MATCH_OBSERVER.reset(direct_token)
        _MATCH_OBSERVER.reset(observer_token)
        _MATCH_ENTRIES.reset(entries_token)

# An explicit execution-scoped candidate dispatcher allows the offline replay
# suite to test actual decisions. Normal production never sets this override.
MatchPolicy = Callable[
    [str, np.ndarray, np.ndarray, float, tuple[int, int, int, int] | None,
     tuple[int, int] | None, str], Match | None
]
_MATCH_POLICY: ContextVar[MatchPolicy | None] = ContextVar("match_policy", default=None)


@contextmanager
def experimental_match_policy(policy: MatchPolicy) -> Iterator[None]:
    """Inject a candidate policy for offline business replay only."""
    token = _MATCH_POLICY.set(policy)
    try:
        yield
    finally:
        _MATCH_POLICY.reset(token)



@contextmanager
def observe_match_results(
    observer: MatchObserver, *, direct_observer: MatchObserver | None = None,
) -> Iterator[None]:
    """Observe fallback and optionally direct single-target results separately."""
    token = _MATCH_OBSERVER.set(observer)
    direct_token = _DIRECT_MATCH_OBSERVER.set(direct_observer)
    try:
        yield
    finally:
        _DIRECT_MATCH_OBSERVER.reset(direct_token)
        _MATCH_OBSERVER.reset(token)


def best_match_with_fallback(
    name: str,
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float,
    region: tuple[int, int, int, int] | None = None,
    reference_size: tuple[int, int] | None = None,
    *,
    mode: str = MATCH_MODE_RAW,
) -> Optional[Match]:
    _note_match_entry("best_match_with_fallback")
    policy = _MATCH_POLICY.get()
    if policy is None:
        result = _legacy_best_match_with_fallback(
            name, screen, template, threshold, region, reference_size, mode=mode,
        )
    else:
        result = policy(name, screen, template, threshold, region, reference_size, mode)
    observer = _MATCH_OBSERVER.get()
    if observer is not None:
        _notify_match_observer(observer, name, screen, template, threshold, region,
                               reference_size, mode, result)
    return result


def _legacy_best_match_with_fallback(
    name: str,
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float,
    region: tuple[int, int, int, int] | None = None,
    reference_size: tuple[int, int] | None = None,
    *,
    mode: str = MATCH_MODE_RAW,
) -> Optional[Match]:
    """按上面的口径取**最高分**（不按阈值过滤）—— 诊断要看真实分数时用这个。

    保留低于阈值的实际分数；``score=None`` 仅表示未取得有效分数。

    ``mode`` 是**首选**口径（默认原样）。兜底只在这条首选口径不过阈时才追加：
    先按 `SMOOTH_FALLBACK_ANCHORS` 换口径，再按 `SCALE_FALLBACK_ANCHORS` 扫尺寸。
    不满足回退条件的锚点只执行首选匹配。
    """
    best = find_best_template(
        screen,
        template,
        region=region,
        reference_size=reference_size,
        mode=mode,
    )
    # 过了阈就收工：热路径（绝大多数帧）仍然只有一次匹配，兜底不付钱。
    record_match(name, mode, threshold, region, best, frame=screen, template=template)
    if best is not None and best.score >= threshold:
        return best

    pc = active_backend() == "pc"
    named_compat = pc or overseas_named_text(name)
    smooth = named_compat and name in SMOOTH_FALLBACK_ANCHORS
    # 月光剧场入口是单张图标，只共用原图尺度，不接入文字低通或重复扫描。
    scale_compat = named_compat or (name == "entry_card" and overseas_text_enabled())
    scales = SCALE_FALLBACK_STEPS if scale_compat and name in SCALE_FALLBACK_ANCHORS else ()
    retries: list[tuple[str, float]] = []
    if smooth:
        retries.append((MATCH_MODE_SMOOTH, 1.0))
    if scales:
        # 尺寸与口径是**两个正交维度**：同一个口径下换个尺子，和换个口径量同一把尺子，
        # 都要试。两维同时登记时把组合补齐，别只试一半。
        for scale in scales:
            retries.append((mode, scale))
            if smooth:
                retries.append((MATCH_MODE_SMOOTH, scale))
    # 外服竞技场保留既有 1.01 近失补救，同时复用 PC 原尺寸低通；
    # 未选与已选模板使用同一组候选，不单独为 challenge 放宽门槛。
    if (
        overseas_arena_state_text(name) and mode == MATCH_MODE_RAW and best is not None
        and math.isfinite(best.score) and best.score >= threshold - TEXT_FALLBACK_NEAR_MISS
    ):
        retries.append((MATCH_MODE_SMOOTH, 1.01))
    if not retries:
        return best
    with ladder_preparation() if len(retries) > 1 else nullcontext():
        for retry_mode, scale in retries:
            candidate = find_best_template(
                screen,
                template,
                region=region,
                reference_size=reference_size,
                mode=retry_mode,
                template_scale=scale,
            )
            record_match(name, retry_mode, threshold, region, candidate, frame=screen, template=template)
            if candidate is not None and math.isfinite(candidate.score) and (
                best is None or not math.isfinite(best.score) or candidate.score > best.score
            ):
                best = candidate
    return best


def locate_with_fallback(
    name: str,
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float,
    region: tuple[int, int, int, int] | None = None,
    reference_size: tuple[int, int] | None = None,
    *,
    mode: str = MATCH_MODE_RAW,
    text: bool = False,
) -> Optional[Match]:
    """定位一个锚点：**先按原样比，没过阈才用低通 / 扫尺寸补，取较高者**。

    为什么必须是「原样优先」而不是直接换口径：原样能认出来的那些画面，
    判定结果要与从前一字不差 —— 这是「国服模拟器零改动」的结构性保证。
    低通只是给「另一台客户端把同一块 UI 换了个画法」留的活口，
    扫尺寸是给「另一台客户端把同一块 UI 画小了一点点」留的活口。

    ``text=True`` 给**显式声明为文字**的锚点启用类别级兜底（见
    ``TEXT_FALLBACK_SCALES``）：国服及未知模拟器不启用，已确认外服复用 PC 的尺度集合；
    白掩膜不切换口径；原样优先，
    只在原样不过阈时追加低通 + 近原生尺度，仍按调用方自己的阈值验收。

    ⚠️ 三个打分入口（导航 / 路线 / 诊断）**必须都走这里**：只改一处就会出现
    「诊断报未命中、实跑却过了」或反之，日志自己跟自己打架。
    """
    _note_match_entry("locate_with_fallback")
    match = best_match_with_fallback(
        name,
        screen,
        template,
        threshold,
        region=region,
        reference_size=reference_size,
        mode=mode,
    )
    # ⚠️ 与 ``find_template`` 同语义：**不过阈就是没有**，不许返回一个低分匹配回去
    # （否则 `_visible()` 这类只看「是不是 None」的调用会全部变成 True）。
    if match is not None and math.isfinite(match.score) and match.score >= threshold:
        return match
    scales = text_fallback_scales()
    if (
        not text
        or mode != MATCH_MODE_RAW
        or not scales
        or _MATCH_POLICY.get() is not None
    ):
        return None
    if overseas_text_enabled() and (
        match is None or not math.isfinite(match.score)
        or match.score < threshold - TEXT_FALLBACK_NEAR_MISS
    ):
        return None
    best = match
    with ladder_preparation():
        for scale in scales:
            if scale == 1.0:
                continue
            candidate = find_best_template(
                screen,
                template,
                region=region,
                reference_size=reference_size,
                mode=MATCH_MODE_SMOOTH,
                template_scale=scale,
            )
            record_match(name, MATCH_MODE_SMOOTH, threshold, region, candidate, frame=screen, template=template)
            if candidate is not None and math.isfinite(candidate.score) and (
                best is None or not math.isfinite(best.score) or candidate.score > best.score
            ):
                best = candidate
    if best is None or not math.isfinite(best.score) or best.score < threshold:
        return None
    observer = _MATCH_OBSERVER.get()
    if observer is not None:
        _notify_match_observer(
            observer, name, screen, template, threshold, region, reference_size,
            MATCH_MODE_SMOOTH, best,
        )
    return best


# Opt-in per-ladder computation sharing; no default production resolver.
_LadderFactory = Callable[[], AbstractContextManager[None]]
_LADDER_FACTORY: ContextVar[_LadderFactory | None] = ContextVar(
    "ladder_factory", default=None,
)
_LADDER_PREPARE_SEARCH: ContextVar[Callable[[np.ndarray, str], np.ndarray] | None] = ContextVar(
    "ladder_prepare_search", default=None,
)
_LADDER_RESIZE: ContextVar[
    Callable[[np.ndarray, tuple[int, int], int], np.ndarray] | None
] = ContextVar("ladder_resize", default=None)


def ladder_preparation() -> AbstractContextManager[None]:
    """Limit optional transform sharing to a single synchronous scale ladder."""
    factory = _LADDER_FACTORY.get()
    return nullcontext() if factory is None else factory()


def _prepare_search(image: np.ndarray, mode: str) -> np.ndarray:
    resolver = _LADDER_PREPARE_SEARCH.get()
    return _prepare(image, mode) if resolver is None else resolver(image, mode)


def _resize_template(image: np.ndarray, size: tuple[int, int], interpolation: int) -> np.ndarray:
    resolver = _LADDER_RESIZE.get()
    if resolver is None:
        return cv2.resize(image, size, interpolation=interpolation)
    return resolver(image, size, interpolation)


def _prepare(image: np.ndarray, mode: str) -> np.ndarray:
    """按 ``mode`` 把图像变成可比对的形态。

    ⚠️ 未登记的模式**直接抛错**，不许静默退回原样：那等于判据悄悄换了口径而
    阈值没跟着改，是本项目最忌讳的那类「静默降级」。
    """
    if mode == MATCH_MODE_RAW:
        return image
    if mode == MATCH_MODE_WHITE_MASK:
        return white_mask(image)
    if mode == MATCH_MODE_SMOOTH:
        return cv2.GaussianBlur(image, (0, 0), SMOOTH_SIGMA)
    raise ValueError(
        f"未知的匹配模式: {mode!r}；可用: {', '.join(MATCH_MODES)}"
    )


# 模板在进程内不会变，但同一个文件会被反复解码：全量测试里最热的
# 一张小图被加载上千次，每次都要重新读盘 + BGR->RGB。
# 用 (mtime_ns, size) 当版本号，文件被替换时会自动重新解码，
# 不会读到旧内容；模板总量很小（几十张、几 MB），缓存代价可忽略。
_TEMPLATE_CACHE: dict[str, tuple[tuple[int, int], np.ndarray]] = {}


# 匹配结果缓存按搜索区与模板内容指纹区分，只存分数和位置，不存 float32 响应图。
# 默认关闭，离线测试启用；实跑帧持续变化，重复率低且需付指纹开销。
# 离线标定重复率 88%~94%，指纹开销约匹配的 8%~12%；整屏响应图约 8.5 MB，
# 不缓存响应图以控制内存占用。
MATCH_CACHE_ENABLED = False
MATCH_CACHE_SIZE = 20000

_FrameMatchKey = tuple[str, str, tuple[int, ...], str, tuple[int, ...], bytes, bytes]
_FrameMatchValue = tuple[float, tuple[int, int]]


class FrameTemplateMeasurements:
    """Reuse exact template measurements within a single captured frame."""

    def __init__(self) -> None:
        self._results: dict[_FrameMatchKey, _FrameMatchValue] = {}
        self._bytes = 0

    @contextmanager
    def use(self) -> Iterator[None]:
        token = _FRAME_TEMPLATE_MEASUREMENTS.set(self)
        try:
            yield
        finally:
            _FRAME_TEMPLATE_MEASUREMENTS.reset(token)

    def lookup(self, key: _FrameMatchKey) -> _FrameMatchValue | None:
        return self._results.get(key)

    def store(self, key: _FrameMatchKey, result: _FrameMatchValue) -> None:
        size = len(key[-2]) + len(key[-1])
        if len(self._results) < 512 and self._bytes + size <= 48 * 1024 * 1024:
            self._results[key] = result
            self._bytes += size


_FRAME_TEMPLATE_MEASUREMENTS: ContextVar[FrameTemplateMeasurements | None] = ContextVar(
    "frame_template_measurements", default=None,
)
# Optional test-only source-input resolver. Production and the ordinary
# matcher continue to use the original prepared-input cache.
_SourceMatchResolver = Callable[
    [np.ndarray, np.ndarray, tuple[int, int, int, int] | None,
     tuple[int, int] | None, str, float],
    tuple[bool, Match | None],
]
_SOURCE_MATCH_RESOLVER: ContextVar[_SourceMatchResolver | None] = ContextVar(
    "source_match_resolver", default=None,
)
_MATCH_CACHE: "OrderedDict[bytes, tuple[float, tuple[int, int]]]" = OrderedDict()


def _match_key(search: np.ndarray, template: np.ndarray) -> bytes:
    """``(搜索区, 模板)`` 的内容指纹。

    形状与 dtype 也参与指纹，字节相同的 2x3 与 3x2 画面仍是不同的键。
    搜索区域常是非连续视图，只有这种情况才需要整理成连续缓冲区。
    """
    digest = hashlib.sha256()
    digest.update(
        f"{search.shape}|{search.dtype.str}|{template.shape}|{template.dtype.str}".encode()
    )
    digest.update(np.ascontiguousarray(search).data)
    digest.update(np.ascontiguousarray(template).data)
    return digest.digest()[:16]


def best_match(
    search: np.ndarray,
    template: np.ndarray,
    *,
    mode: str = MATCH_MODE_RAW,
    _source_key: bytes | None = None,
) -> tuple[float, tuple[int, int]]:
    """在 ``search`` 里找 ``template`` 的最佳匹配 -> ``(score, (x, y))``，结果按内容缓存。

    ``search`` 必须是**已经裁好、已经按基准尺寸缩放好**的那一块；返回的坐标相对于
    ``search`` 的左上角，偏移由调用方自己加。

    ``mode`` 见模块顶部的常量注释；默认 ``raw`` ⇒ 既有调用方一个字节的行为都不变。
    二值化**发生在缩放与裁剪之后**：反过来先二值化、再让 ``INTER_AREA`` 缩放会把
    0/255 插值回灰阶，掩膜就糊了。
    """
    _note_match_entry("best_match")
    frame_cache = _FRAME_TEMPLATE_MEASUREMENTS.get()
    frame_key: _FrameMatchKey | None = None
    if frame_cache is not None and search.nbytes + template.nbytes <= 4 * 1024 * 1024:
        # The dictionary verifies full byte equality, not only a digest.
        frame_key = (
            mode, search.dtype.str, search.shape, template.dtype.str, template.shape,
            search.tobytes(), template.tobytes(),
        )
        measured = frame_cache.lookup(frame_key)
        if measured is not None:
            return measured
    if mode != MATCH_MODE_RAW:
        search = _prepare_search(search, mode)
        template = _prepare(template, mode)
    key: bytes | None = None
    if MATCH_CACHE_ENABLED and frame_cache is None:
        key = _source_key if _source_key is not None else _match_key(search, template)
        cached = _MATCH_CACHE.get(key)
        if cached is not None:
            _MATCH_CACHE.move_to_end(key)
            return cached
    value = _compute_best_match(search, template, mode)
    if frame_cache is not None and frame_key is not None:
        frame_cache.store(frame_key, value)
    if key is not None:
        _MATCH_CACHE[key] = value
        if len(_MATCH_CACHE) > MATCH_CACHE_SIZE:
            _MATCH_CACHE.popitem(last=False)
    return value


def _compute_best_match(
    search: np.ndarray, template: np.ndarray, mode: str,
) -> tuple[float, tuple[int, int]]:
    """Measure the already prepared input without consulting a cache."""
    result = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
    if mode != MATCH_MODE_RAW:
        # 掩膜里「整块全黑」的窗口会让归一化分母为 0（0/0）⇒ OpenCV 给出 nan，
        # 而 nan 会把 minMaxLoc 整个带偏。二值口径下这种窗口的语义很明确：
        # 「一块白都没有」= 负样本，压到 -1.0。
        # 非原样口径统一将非有限分数设为 -1.0；原样口径直接使用 OpenCV 响应。
        np.nan_to_num(result, copy=False, nan=-1.0, posinf=-1.0, neginf=-1.0)
    _, score, _, location = cv2.minMaxLoc(result)
    return float(score), (int(location[0]), int(location[1]))


def _imdecode_bytes(path: str) -> Optional[np.ndarray]:
    """Windows 的 ``cv2.imread`` 走 ANSI 路径，中文安装目录会静默返回 None。"""
    try:
        data = np.fromfile(path, dtype=np.uint8)
    except OSError:
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def load_template(path: str) -> np.ndarray:
    """Load an image in RGB, matching PyAutoGUI screenshot arrays."""
    stamp: Optional[tuple[int, int]]
    try:
        info = os.stat(path)
        stamp = (info.st_mtime_ns, info.st_size)
    except OSError:
        stamp = None
    if stamp is not None:
        cached = _TEMPLATE_CACHE.get(path)
        if cached is not None and cached[0] == stamp:
            return cached[1]
    # 只有 ASCII 路径才走 imread：非 ASCII 路径在 Windows 下必然失败，而且每次
    # 失败都会往 stderr 打一行 OpenCV WARN，中文安装目录会刷屏。
    if stamp is None or not os.fspath(path).isascii():
        image = _imdecode_bytes(path)
    else:
        image = cv2.imread(path, cv2.IMREAD_COLOR)
        if image is None:
            image = _imdecode_bytes(path)
    if image is None:
        raise FileNotFoundError(path)
    image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    register_template_source(image, os.fspath(path))
    if stamp is not None:
        _TEMPLATE_CACHE[path] = (stamp, image)
    return image


def _declared_original_rejection(
    screen: np.ndarray, reference_size: tuple[int, int] | None,
) -> str | None:
    """Full game observations must be the declared RGB original.

    A local crop can intentionally be grayscale or float32; this is not a
    second full-frame input format.
    """
    if reference_size is None or reference_size not in (frame_geometry.RENDER_SIZE, frame_geometry.PORTRAIT_SIZE):
        return None
    if not isinstance(screen, np.ndarray):
        return "invalid_image"
    if screen.shape[:2] != reference_size[::-1]:
        return "viewport_mismatch"
    if screen.shape != (*reference_size[::-1], 3) or screen.dtype != np.uint8:
        return "invalid_image"
    return None


def _template_search(
    screen: np.ndarray,
    template: np.ndarray,
    region: tuple[int, int, int, int] | None,
    reference_size: tuple[int, int] | None,
    template_scale: float,
) -> tuple[np.ndarray, np.ndarray, int, int] | None:
    """Prepare the same scaled ROI and template for both observation APIs."""
    scale_x = scale_y = float(template_scale)
    if reference_size is not None:
        if _declared_original_rejection(screen, reference_size) is not None:
            return None
        canvas_x = screen.shape[1] / reference_size[0]
        canvas_y = screen.shape[0] / reference_size[1]
        if abs(canvas_x - canvas_y) > 0.02:
            raise RuntimeError("画面宽高比与模板基准不一致")
        scale_x *= canvas_x
        scale_y *= canvas_y
        if region is not None:
            region = (
                round(region[0] * canvas_x),
                round(region[1] * canvas_y),
                round(region[2] * canvas_x),
                round(region[3] * canvas_y),
            )
    # 一次重采样完成「基准换算 × 尺寸扫描」两个因子。
    # 分两步 resize 会把同一层插值糊两遍 —— 这几颗锚点全是细笔画文字，
    # 糊两遍正是它们最脆的地方。
    if scale_x != 1.0 or scale_y != 1.0 or (reference_size is not None and type(template) is not np.ndarray):
        target_width = max(1, round(template.shape[1] * scale_x))
        target_height = max(1, round(template.shape[0] * scale_y))
        interpolation = cv2.INTER_AREA if scale_x < 1 else cv2.INTER_CUBIC
        template = _resize_template(
            template, (target_width, target_height), interpolation
        )
    offset_x = offset_y = 0
    search = screen
    if region is not None:
        offset_x, offset_y, width, height = region
        search = screen[offset_y : offset_y + height, offset_x : offset_x + width]

    height, width = template.shape[:2]
    if search.shape[0] < height or search.shape[1] < width:
        return None

    return search, template, offset_x, offset_y


def find_best_template(
    screen: np.ndarray,
    template: np.ndarray,
    region: tuple[int, int, int, int] | None = None,
    reference_size: tuple[int, int] | None = None,
    *,
    mode: str = MATCH_MODE_RAW,
    template_scale: float = 1.0,
) -> Optional[Match]:
    """Return the highest-scoring template position without applying a threshold.

    ``reference_size`` declares the image extent used by a search. Full game
    inputs must match their declared horizontal or portrait original size.
    Explicit local image algorithms may use a uniform relative scale.

    ``template_scale`` is an **extra** resampling of the
    template on top of that — it exists because the PC client draws the same
    widget at a slightly different physical size between sessions (see
    ``SCALE_FALLBACK_ANCHORS``).  Only the template is rescaled; ``region``
    is in declared image coordinates and must **not** follow it.

    ``mode`` selects the comparison domain (see ``MATCH_MODE_*``); it is applied
    to the already-cropped, already-resized pair.
    """
    _note_match_entry("find_best_template")
    resolver = _SOURCE_MATCH_RESOLVER.get()
    if resolver is not None and MATCH_CACHE_ENABLED:
        if _declared_original_rejection(screen, reference_size) is not None:
            return None
        handled, match = resolver(screen, template, region, reference_size, mode, template_scale)
        if handled:
            return match
    prepared = _template_search(screen, template, region, reference_size, template_scale)
    if prepared is None:
        return None
    search, template, offset_x, offset_y = prepared
    height, width = template.shape[:2]
    score, location = best_match(search, template, mode=mode)
    return Match(
        center=(offset_x + location[0] + width // 2, offset_y + location[1] + height // 2),
        score=score,
        scale=float(template_scale),
    )


@dataclass(frozen=True)
class CandidateScan:
    best: Match | None
    alternative: Match | None = None
    rejection: str | None = None


# Optional exact strict-result computation resolver for offline measurement.
_StrictScanResolver = Callable[
    [np.ndarray, np.ndarray, float, tuple[int, int, int, int] | None,
     tuple[int, int] | None, str, float],
    CandidateScan | None,
]
_STRICT_SCAN_RESOLVER: ContextVar[_StrictScanResolver | None] = ContextVar(
    "strict_scan_resolver", default=None,
)


def matching_extensions_active() -> bool:
    """Do not share experimental observers, policies or caches between workers."""
    return any(scope.get() is not None for scope in (
        _MATCH_ENTRIES, _MATCH_OBSERVER, _DIRECT_MATCH_OBSERVER, _MATCH_POLICY,
        _SOURCE_MATCH_RESOLVER, _STRICT_SCAN_RESOLVER, _LADDER_FACTORY,
        _LADDER_PREPARE_SEARCH, _LADDER_RESIZE, _FRAME_TEMPLATE_MEASUREMENTS,
    ))


def _strict_image_pair_valid(screen: np.ndarray, template: np.ndarray) -> bool:
    """Reject malformed observations before OpenCV or array geometry access."""
    if (
        screen.ndim not in (2, 3) or screen.ndim != template.ndim
        or screen.size == 0 or template.size == 0 or screen.dtype != template.dtype
        or screen.dtype not in (np.uint8, np.float32)
        or (screen.ndim == 3 and (screen.shape[2] != template.shape[2]
                                 or screen.shape[2] not in (1, 3, 4)))
    ):
        return False
    return screen.dtype == np.uint8 or (
        bool(np.isfinite(screen).all()) and bool(np.isfinite(template).all())
    )


def _strict_scan_response(
    screen: np.ndarray, template: np.ndarray,
    region: tuple[int, int, int, int] | None,
    reference_size: tuple[int, int] | None,
    template_scale: float, mode: str,
) -> tuple[tuple[np.ndarray, int, int, int, int] | None, str | None]:
    """Shared strict scoring preparation; preserve intentional reference ROI clipping.

    Explicit local callers can declare a right/bottom overhang; that remains clipped
    exactly as before. Invalid origin, aspect ratio, input or response is not
    a measured negative. Only the response map of this call is retained.
    """
    if mode not in MATCH_MODES or not math.isfinite(template_scale) or template_scale <= 0:
        raise ValueError("Invalid strict scan configuration")
    if reference_size is not None and min(reference_size) <= 0:
        raise ValueError("Invalid reference size")
    if region is not None and (min(region[:2]) < 0 or min(region[2:]) <= 0):
        raise ValueError("Invalid search region")
    if not _strict_image_pair_valid(screen, template):
        return None, "invalid_image"
    original_rejection = _declared_original_rejection(screen, reference_size)
    if original_rejection is not None:
        return None, original_rejection
    if reference_size is not None:
        sx, sy = screen.shape[1] / reference_size[0], screen.shape[0] / reference_size[1]
        if abs(sx - sy) > 0.02:
            return None, "viewport_mismatch"
    try:
        prepared = _template_search(screen, template, region, reference_size, template_scale)
        if prepared is None:
            return None, "no_search_area"
        search, template, offset_x, offset_y = prepared
        height, width = template.shape[:2]
        if mode != MATCH_MODE_RAW:
            search = _prepare_search(search, mode)
            template = _prepare(template, mode)
        pixels = template.reshape(-1, 1 if template.ndim == 2 else template.shape[2])
        if not np.any(np.ptp(pixels, axis=0)):
            return None, "uninformative_template"
        response = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
    except cv2.error:
        return None, "invalid_image"
    if response.size == 0 or not np.isfinite(response).all():
        return None, "invalid_response"
    return (response, offset_x, offset_y, width, height), None


def scan_unique_template(
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float,
    region: tuple[int, int, int, int] | None = None,
    reference_size: tuple[int, int] | None = None,
    *,
    mode: str = MATCH_MODE_RAW,
    template_scale: float = 1.0,
) -> CandidateScan:
    """Read-only single-target scan using the existing scoring representation.

    A constant template has no identifying information. Two non-overlapping
    above-threshold peaks are ambiguous even if one is slightly better.
    The legacy matcher and repeated-target APIs retain their existing semantics.
    """
    _note_match_entry("scan_unique_template")
    if not math.isfinite(threshold) or not -1 <= threshold <= 1:
        raise ValueError("Invalid unique-template threshold")
    resolver = _STRICT_SCAN_RESOLVER.get()
    if resolver is not None:
        original_rejection = _declared_original_rejection(screen, reference_size)
        if original_rejection is not None:
            # Keep malformed input classification ahead of any optional resolver.
            return CandidateScan(best=None, rejection=original_rejection)
        resolved = resolver(screen, template, threshold, region, reference_size, mode, template_scale)
        if resolved is not None:
            return resolved
    return _scan_unique_uncached(
        screen, template, threshold, region, reference_size, mode, template_scale,
    )


def scan_unique_content_template(
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float,
    region: frame_geometry.ContentSearchRegion,
    *,
    mode: str = MATCH_MODE_RAW,
    template_scale: float = 1.0,
) -> CandidateScan:
    """Search a canonical capture and return a center in its actual pixels."""
    frame_geometry.require_content_search(screen, region)
    return scan_unique_template(screen, template, threshold, region.rect,
                                frame_geometry.RENDER_SIZE, mode=mode, template_scale=template_scale)


def _scan_unique_uncached(
    screen: np.ndarray, template: np.ndarray, threshold: float,
    region: tuple[int, int, int, int] | None, reference_size: tuple[int, int] | None,
    mode: str, template_scale: float,
) -> CandidateScan:
    """Execute the complete strict measurement, without a resolver."""
    prepared, rejection = _strict_scan_response(
        screen, template, region, reference_size, template_scale, mode,
    )
    if prepared is None:
        return CandidateScan(None, rejection=rejection)
    response, offset_x, offset_y, width, height = prepared

    def result(score: float, location: tuple[int, int]) -> Match:
        return Match(
            (offset_x + location[0] + width // 2, offset_y + location[1] + height // 2),
            float(score), float(template_scale),
        )

    _, score, _, location = cv2.minMaxLoc(response)
    best = result(score, (int(location[0]), int(location[1])))
    if best.score < threshold:
        return CandidateScan(best)
    # Exclude candidates overlapping the winning rectangle. This treats
    # adjacent independent copies as distinct, rather than discarding a fixed
    # radius that could hide another actual control.
    x, y = location
    response[max(0, y - height + 1):y + height,
             max(0, x - width + 1):x + width] = -np.inf
    _, second_score, _, second_location = cv2.minMaxLoc(response)
    if np.isfinite(second_score) and second_score >= threshold:
        return CandidateScan(
            best, result(second_score, (int(second_location[0]), int(second_location[1]))),
            "multiple_peaks",
        )
    return CandidateScan(best)


@dataclass(frozen=True)
class RepeatedScan:
    """Measured ordered candidates or a rejection, never an assumed empty list."""
    matches: tuple[Match, ...] = ()
    rejection: str | None = None
    # Only meaningful for an empty result: the raw peak that failed the threshold.
    best_score: float | None = None


def scan_repeated_templates(
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float,
    *,
    region: tuple[int, int, int, int] | None = None,
    reference_size: tuple[int, int] | None = None,
    min_gap: int = 40,
    max_matches: int = 128,
    mode: str = MATCH_MODE_RAW,
    template_scale: float = 1.0,
) -> RepeatedScan:
    """Strict multi-target equivalent of the existing square suppression scan.

    The caller still owns row ordering, identity and enabled-state predicates.
    Invalid data or exhausted candidate budget cannot mean "nothing left".
    An opted-in interior search may read game content; coordinates and trace
    always describe the original frame.
    """
    _note_match_entry("scan_repeated_templates")

    def finish(
        scan: RepeatedScan, *, overflow: tuple[int, float] | None = None,
    ) -> RepeatedScan:
        if recognition_active():
            record_observation(
                "repeated_scan", mode,
                "rejected" if scan.rejection is not None else
                "hit" if scan.matches else "below_threshold" if scan.best_score is not None
                and math.isfinite(scan.best_score) else "unavailable",
                frame=screen, region=region, threshold=threshold, scale=template_scale,
                score=scan.matches[0].score if scan.matches else scan.best_score,
                details={"template": template_source(template),
                         "rejection": scan.rejection,
                         "reference_size": reference_size,
                         "count": len(scan.matches) if overflow is None else None,
                         "candidate_limit": max_matches,
                         "observed_count_at_least": overflow[0] if overflow else None,
                         "overflow_score": overflow[1] if overflow else None,
                         "retained_count": min(len(scan.matches), 32),
                         "matches": [{"center": match.center, "score": match.score}
                                     for match in scan.matches[:32]]},
            )
        return scan

    if not math.isfinite(threshold) or not 0 <= threshold <= 1 or min_gap < 1 or max_matches < 1:
        raise ValueError("Invalid repeated-template scan contract")
    prepared, rejection = _strict_scan_response(
        screen, template, region, reference_size, template_scale, mode,
    )
    if prepared is None:
        return finish(RepeatedScan(rejection=rejection))
    work, offset_x, offset_y, width, height = prepared
    scale_x = 1.0 if reference_size is None else screen.shape[1] / reference_size[0]
    gap = max(1, round(min_gap * scale_x))
    found: list[Match] = []
    while True:
        _, score, _, (column, row) = cv2.minMaxLoc(work)
        if not math.isfinite(score) or score < threshold:
            return finish(RepeatedScan(
                tuple(found), best_score=None if found else float(score),
            ))
        if len(found) >= max_matches:
            return finish(
                RepeatedScan(rejection="candidate_budget"),
                overflow=(len(found) + 1, float(score)),
            )
        found.append(Match(
            (offset_x + column + width // 2, offset_y + row + height // 2),
            float(score), float(template_scale),
        ))
        work[max(0, row - gap):row + gap, max(0, column - gap):column + gap] = -1.0


def scan_repeated_with_fallback(
    name: str | None,
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float,
    *,
    region: tuple[int, int, int, int] | None = None,
    reference_size: tuple[int, int] | None = None,
    min_gap: int = 40,
    max_matches: int = 128,
    mode: str = MATCH_MODE_RAW,
    text: bool = False,
) -> RepeatedScan:
    """逐行（一屏多实例）读取的唯一公共入口，与单点 ``locate_with_fallback`` 同一套闸。

    重复控件按锚点声明执行有界回退。宠物商店标定：原样 0.699/0.714，
    回退 0.902/0.895，阈值 0.80。

    口径（三档，各自仍用调用方自己的阈值验收）：

    * 原样优先。原样有命中、或原样是**干净缺席**，直接返回。
    * PC 或已确认外服模拟器上原样空手而归、且峰值属于近失（``TEXT_FALLBACK_NEAR_MISS``）时才补测：
      ``text`` 或锚点名在 ``SCALE_FALLBACK_ANCHORS`` ⇒ 扫近原生尺度（低通口径）；
      锚点名在 ``SMOOTH_FALLBACK_ANCHORS`` ⇒ 按原尺寸换低通口径。
    * 国服及未知模拟器、白掩膜、候选预算耗尽：单遍返回，不换口径。外服仅已声明文字或适用的名称级文字锚点补测。

    ``text`` 只对**显式声明为文字**的锚点传 True（``AtomEvidence.text_fallback``）；
    它不是全局模糊的开关，加白名单也走不到这里。除此之外本入口**不接受**为单颗锚点
    就地开口子：跨端渲染差异归公共引擎（见 0009 §6），确有差异的锚点走证据表声明、
    按锚点名名单或文案佐证三条既有通道，不另设开关。
    """

    first = scan_repeated_templates(
        screen, template, threshold, region=region, reference_size=reference_size,
        min_gap=min_gap, max_matches=max_matches, mode=mode,
    )
    scales = text_fallback_scales()
    if (
        not scales
        or mode != MATCH_MODE_RAW
        or first.rejection is not None
        or first.matches
        or first.best_score is None
        or first.best_score < threshold - TEXT_FALLBACK_NEAR_MISS
    ):
        return first
    attempts: list[tuple[str, float]] = []
    named_compat = active_backend() == "pc" or overseas_named_text(name)
    if named_compat and name is not None and name in SMOOTH_FALLBACK_ANCHORS:
        # 按锚点名登记过的「同一尺寸、像素画法不同」：原尺寸换低通口径。
        attempts.append((MATCH_MODE_SMOOTH, 1.0))
    if text or (named_compat and name is not None and name in SCALE_FALLBACK_ANCHORS):
        for scale in scales:
            if scale != 1.0:
                attempts.append((MATCH_MODE_SMOOTH, scale))
    best = first
    with ladder_preparation() if len(attempts) > 1 else nullcontext():
        for attempt_mode, scale in attempts:
            attempt = scan_repeated_templates(
                screen, template, threshold, region=region, reference_size=reference_size,
                min_gap=min_gap, max_matches=max_matches, mode=attempt_mode,
                template_scale=scale,
            )
            if attempt.rejection == "candidate_budget":
                return attempt
            if attempt.rejection is not None:
                continue
            if (
                len(attempt.matches) > len(best.matches)
                or (
                    len(attempt.matches) == len(best.matches) and attempt.matches
                    and attempt.matches[0].score > best.matches[0].score
                )
            ):
                best = attempt
    return best


def measure_template_score(
    screen: np.ndarray,
    template: np.ndarray,
    region: tuple[int, int, int, int] | None = None,
    reference_size: tuple[int, int] | None = None,
    *,
    mode: str = MATCH_MODE_RAW,
) -> float | None:
    """Measure similarity for downstream classification, never return a click point.

    A low finite score is meaningful; missing or nonfinite measurement is not.
    Repeated peaks are valid for max-score classification, not unique location.
    The caller owns its existing representation-specific classification thresholds.
    """
    _note_match_entry("measure_template_score")
    match = find_best_template(
        screen, template, region=region, reference_size=reference_size, mode=mode,
    )
    score = float(match.score) if match is not None and math.isfinite(match.score) else None
    if recognition_active():
        record_observation(
            "template_score", mode, "measured" if score is not None else "unavailable",
            frame=screen, region=region, score=score,
            scale=match.scale if match is not None else None,
            center=match.center if match is not None else None,
            details={"template": template_source(template), "reference_size": reference_size},
        )
    return score


def find_template(
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float,
    region: tuple[int, int, int, int] | None = None,
    reference_size: tuple[int, int] | None = None,
    *,
    mode: str = MATCH_MODE_RAW,
) -> Optional[Match]:
    """Find a template when its highest score reaches ``threshold``."""
    _note_match_entry("find_template")
    best = find_best_template(
        screen,
        template,
        region=region,
        reference_size=reference_size,
        mode=mode,
    )
    caller = sys._getframe(1)
    name = (f"direct:{caller.f_globals.get('__name__', '')}:"
            f"{caller.f_code.co_name}:{caller.f_lineno}")
    record_match(name, mode, threshold, region, best, frame=screen, template=template)
    observer = _DIRECT_MATCH_OBSERVER.get()
    if observer is not None:
        _notify_match_observer(observer, name, screen, template, threshold, region,
                               reference_size, mode, best)
    if best is None or not math.isfinite(best.score) or best.score < threshold:
        return None
    return best


class InvalidVisualMeasurement(RuntimeError):
    """A measurement is unavailable, not evidence that a target is absent."""


def scan_competing_templates(
    search: np.ndarray,
    templates: tuple[np.ndarray, ...],
    threshold: float,
    *,
    suppression_radius: tuple[int, int],
) -> list[tuple[tuple[int, int], tuple[float, ...]]]:
    """Compare classes at the same top-left origin, then enumerate distinct peaks.

    Coordinates are relative to the supplied search patch, not click points.
    Only origins valid for every template participate. Unlike separate maxima,
    each returned score vector refers to one candidate location. Response maps
    are temporary and never cached. Callers retain their own class margin,
    geometry, foreground and action authorization contracts.
    """
    _note_match_entry("scan_competing_templates")
    rx, ry = suppression_radius
    if len(templates) < 2 or not math.isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError("Invalid competing-template policy")
    if min(rx, ry) < 1:
        raise ValueError("Invalid suppression radius")
    def reject(reason: str, index: int) -> None:
        if recognition_active():
            record_observation(
                "competing_scan", "raw", "rejected", frame=search, threshold=threshold,
                details={"templates": [template_source(template) for template in templates],
                         "rejection": reason, "template_index": index},
            )

    responses: list[np.ndarray] = []
    for index, template in enumerate(templates):
        if (search.ndim != template.ndim or template.size == 0 or
                search.shape[0] < template.shape[0] or search.shape[1] < template.shape[1]):
            reject("invalid_search_area", index)
            raise InvalidVisualMeasurement("No common template search area")
        try:
            response = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
        except cv2.error as error:
            reject("opencv_error", index)
            raise InvalidVisualMeasurement("Competing-template measurement failed") from error
        if not np.isfinite(response).all():
            # A missing competing score cannot be treated as a losing class,
            # and an invalid response is not an empty shelf.
            reject("nonfinite_response", index)
            raise InvalidVisualMeasurement("Nonfinite competing-template measurement")
        responses.append(response)
    height = min(response.shape[0] for response in responses)
    width = min(response.shape[1] for response in responses)
    responses = [response[:height, :width] for response in responses]
    combined = responses[0].copy()
    for response in responses[1:]:
        np.maximum(combined, response, out=combined)
    peaks: list[tuple[tuple[int, int], tuple[float, ...]]] = []
    first_score: float | None = None
    while True:
        _, score, _, location = cv2.minMaxLoc(combined)
        if first_score is None:
            first_score = float(score)
        if score < threshold:
            break
        left, top = int(location[0]), int(location[1])
        peaks.append(((left, top), tuple(float(r[top, left]) for r in responses)))
        combined[max(0, top - ry):min(height, top + ry),
                 max(0, left - rx):min(width, left + rx)] = -1.0
    if recognition_active():
        record_observation(
            "competing_scan", "raw", "candidates" if peaks else "below_threshold",
            frame=search, threshold=threshold, score=first_score,
            details={"templates": [template_source(template) for template in templates],
                     "coordinate_space": "search_patch_top_left",
                     "count": len(peaks), "retained_count": min(len(peaks), 32),
                     "candidates": [{"origin": origin, "scores": scores}
                                    for origin, scores in peaks[:32]]},
        )
    return peaks


def find_all_templates(
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float,
    *,
    region: tuple[int, int, int, int] | None = None,
    reference_size: tuple[int, int] | None = None,
    min_gap: int = 40,
) -> list[Match]:
    """找出区域内**所有**过阈的匹配，按分数从高到低返回。

    用途是「同一个模板在一屏里出现多次」的场合（例：骑士团捐赠的支援列表 ——
    每一行右侧都有一个一模一样的绿色「支援1个」按钮，而业务需要**逐个**点过去）。
    只拿 ``find_best_template`` 的话永远只能看到分数最高的那一个。

    ``min_gap`` 是非极大值抑制半径（当前图像像素）：与已选中的点距离小于它的
    候选会被丢掉，避免同一个按钮被沿边缘重复报出来。取值应当**小于两个真实
    实例的间距、大于模板自身尺寸**，否则会把相邻的两个真实实例误当同一个。
    """
    _note_match_entry("find_all_templates")
    if _declared_original_rejection(screen, reference_size) is not None:
        return []
    if reference_size is not None:
        scale_x = screen.shape[1] / reference_size[0]
        scale_y = screen.shape[0] / reference_size[1]
        if abs(scale_x - scale_y) > 0.02:
            raise RuntimeError("画面宽高比与模板基准不一致")
        if scale_x != 1.0 or scale_y != 1.0 or type(template) is not np.ndarray:
            template = cv2.resize(
                template,
                (
                    max(1, round(template.shape[1] * scale_x)),
                    max(1, round(template.shape[0] * scale_y)),
                ),
                interpolation=cv2.INTER_AREA if scale_x < 1 else cv2.INTER_CUBIC,
            )
        if region is not None:
            region = (
                round(region[0] * scale_x),
                round(region[1] * scale_y),
                round(region[2] * scale_x),
                round(region[3] * scale_y),
            )
        gap = max(1, round(min_gap * scale_x))
    else:
        gap = min_gap

    offset_x = offset_y = 0
    search = screen
    if region is not None:
        offset_x, offset_y, width, height = region
        search = screen[offset_y : offset_y + height, offset_x : offset_x + width]

    height, width = template.shape[:2]
    if search.shape[0] < height or search.shape[1] < width:
        return []

    work = cv2.matchTemplate(search, template, cv2.TM_CCOEFF_NORMED)
    found: list[Match] = []
    while True:
        _, score, _, location = cv2.minMaxLoc(work)
        if not math.isfinite(score) or score < threshold:
            break
        column, row = location
        found.append(
            Match(
                center=(offset_x + column + width // 2, offset_y + row + height // 2),
                score=float(score),
            )
        )
        work[
            max(0, row - gap) : row + gap,
            max(0, column - gap) : column + gap,
        ] = -1.0
    return found
