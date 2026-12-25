"""双端秘密商店专用事务执行器；不改变其他路线的公共转场与识别契约。"""

from dataclasses import dataclass, field
from enum import Enum
from os import environ
from time import perf_counter_ns
from time import sleep as default_sleep
from typing import Callable, Optional

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.run_events import report_confirmed_units
from auto_game_unified.core.capture_timing import CapturePart, CaptureTiming
from auto_game_unified.core.recognition_trace import record_observation
from auto_game_unified.core.runtime import ManualStop, Runtime
from auto_game_unified.core.failure_history import freeze_before_retry, operation_basis, retry_recovered
from auto_game_unified.core.supervisor import (
    DEFAULT_ACTION_RETRY_SECONDS,
    SourceRetryGate,
    StableObservation,
)

from auto_game_unified.games.epic7.resume_probe import ResumePoint
from auto_game_unified.games.epic7.evidence.shop_refresh import (
    LIST_FINGERPRINT_CHANGE_BITS,
    PURCHASE_PRICES,
    ROW_FINGERPRINT_CHANGED_ROWS,
    ROW_FINGERPRINT_TOTAL_BITS,
    SHELF_BOTTOM_PHASE,
    SHELF_ROW_PITCH,
    SHELF_TOP_PHASE,
    SHOP_LIST_CONTENT_REGION,
    SHOP_SHELF_SLOTS,
    admits_stroke,
    covered_slots,
    measure_shelf_displacement,
    read_geometry,
    ShopItemKind,
    ShopObservation,
    ShopPage,
    ShopRefreshObserver,
    ShopRowObservation,
    changed_shop_rows,
    raw_list_fingerprint,
    raw_shop_scroll_difference,
    shop_fingerprint_distance,
)


# 与观察器共用 ``PURCHASE_PRICES``：记账的单价和「弹窗价格条」证明的单价必须一致。
COVENANT_PRICE = PURCHASE_PRICES[ShopItemKind.COVENANT]
MYSTIC_PRICE = PURCHASE_PRICES[ShopItemKind.MYSTIC]
FRIENDSHIP_PRICE = PURCHASE_PRICES[ShopItemKind.FRIENDSHIP]
REFRESH_PRICE = 3

# 友情点数购买上限按整轮计算（包含初始批次及所有刷新批次）。
# 计数口径见 `ShopRunStats.friendship_bought`。
FRIENDSHIP_PURCHASE_LIMIT = 10


class ShopPhase(Enum):
    SCAN_TOP = "scan_top"
    WAIT_SCROLL_RESULT = "wait_scroll_result"
    SCAN_BOTTOM = "scan_bottom"
    WAIT_PURCHASE_CONFIRM = "wait_purchase_confirm"
    WAIT_PURCHASE_RESULT = "wait_purchase_result"
    READY_REFRESH = "ready_refresh"
    WAIT_REFRESH_CONFIRM = "wait_refresh_confirm"
    WAIT_REFRESH_RESULT = "wait_refresh_result"
    COMPLETE = "complete"
    STOPPED = "stopped"


@dataclass
class ShopRunStats:
    target_refreshes: int
    completed_refreshes: int = 0
    initial_covenant: int = 0
    initial_mystic: int = 0
    initial_friendship: int = 0
    paid_covenant: int = 0
    paid_mystic: int = 0
    paid_friendship: int = 0
    covenant_gold: int = 0
    mystic_gold: int = 0
    friendship_gold: int = 0
    stop_reason: str = ""

    @property
    def skystone_spent(self) -> int:
        return self.completed_refreshes * REFRESH_PRICE

    @property
    def total_gold(self) -> int:
        return self.covenant_gold + self.mystic_gold + self.friendship_gold

    @property
    def covenant_hit_rate(self) -> float:
        if self.completed_refreshes == 0:
            return 0.0
        return self.paid_covenant / self.completed_refreshes

    @property
    def mystic_hit_rate(self) -> float:
        if self.completed_refreshes == 0:
            return 0.0
        return self.paid_mystic / self.completed_refreshes

    @property
    def friendship_bought(self) -> int:
        """本轮已买的友情点数总数：初始那一批 + 刷出来的都算。

        ⚠️ 不能只看 ``paid_friendship``：开局第一次扫描（还没刷新过）买的那几个
        记在 ``initial_friendship`` 上，漏了它上限就会多出开局那几个。
        """
        return self.initial_friendship + self.paid_friendship

    def commit_purchase(self, kind: ShopItemKind) -> None:
        if kind is ShopItemKind.COVENANT:
            if self.completed_refreshes == 0:
                self.initial_covenant += 1
            else:
                self.paid_covenant += 1
            self.covenant_gold += COVENANT_PRICE
            return
        if kind is ShopItemKind.MYSTIC:
            if self.completed_refreshes == 0:
                self.initial_mystic += 1
            else:
                self.paid_mystic += 1
            self.mystic_gold += MYSTIC_PRICE
            return
        if kind is ShopItemKind.FRIENDSHIP:
            if self.completed_refreshes == 0:
                self.initial_friendship += 1
            else:
                self.paid_friendship += 1
            self.friendship_gold += FRIENDSHIP_PRICE
            return
        raise ValueError(f"不能提交非目标商品：{kind.value}")

    def commit_refresh(self) -> None:
        if self.completed_refreshes >= self.target_refreshes:
            raise RuntimeError("付费刷新次数已达到目标")
        self.completed_refreshes += 1

    def summary(self) -> str:
        reason = self.stop_reason or "正常完成"
        return (
            f"刷新={self.completed_refreshes}/{self.target_refreshes} "
            f"钻石={self.skystone_spent} "
            f"初始誓约={self.initial_covenant} 初始神秘={self.initial_mystic} "
            f"初始友情={self.initial_friendship} "
            f"付费誓约={self.paid_covenant} "
            f"誓约命中={self.covenant_hit_rate * 100:.2f}% "
            f"付费神秘={self.paid_mystic} "
            f"神秘命中={self.mystic_hit_rate * 100:.2f}% "
            f"付费友情={self.paid_friendship} "
            f"誓约金币={self.covenant_gold} 神秘金币={self.mystic_gold} "
            f"友情金币={self.friendship_gold} "
            f"总金币={self.total_gold} 停止原因={reason}"
        )

    def bookmark_note(self) -> str:
        """汇总已记账的购入、消耗和付费刷新命中率。"""

        covenant = self.initial_covenant + self.paid_covenant
        mystic = self.initial_mystic + self.paid_mystic
        friendship = self.friendship_bought
        total = covenant + mystic + friendship
        head = (
            f"购入 {total} 件（誓约 {covenant} / 神秘 {mystic} / 友情 {friendship}）"
            if total
            else "本轮未购入"
        )
        rate = (
            f"｜誓约命中率 {self.covenant_hit_rate:.2%} / 神秘命中率 {self.mystic_hit_rate:.2%}"
            if self.completed_refreshes else ""
        )
        return (
            f"{head}｜刷新 {self.completed_refreshes} 次｜钻石 {self.skystone_spent}"
            f"{rate}｜金币 {self.total_gold:,}"
        )


@dataclass
class PendingPurchase:
    row: ShopRowObservation
    resume_phase: ShopPhase
    confirm_clicked: bool = False

    @property
    def price(self) -> int:
        if self.row.kind is ShopItemKind.COVENANT:
            return COVENANT_PRICE
        if self.row.kind is ShopItemKind.MYSTIC:
            return MYSTIC_PRICE
        if self.row.kind is ShopItemKind.FRIENDSHIP:
            return FRIENDSHIP_PRICE
        raise ValueError(f"非目标商品不能购买：{self.row.kind.value}")


@dataclass
class PendingRefresh:
    source_price: int | None
    source_fingerprint: str
    confirm_clicked: bool = False


class ShopRefreshStateMachine:
    def __init__(
        self,
        target_refreshes: int,
        *,
        observer: ShopRefreshObserver | None = None,
        content_pixels: bool = False,
    ) -> None:
        # 0 是**合法**目标：照常进商店、从上到下扫一遍、把想要的买掉，但一次都不
        # 付费刷新（秘密商店自己会随时间自动刷新，0 次不花天空石 —— 见
        # ``ModeSpec.min_cycles`` 与 ``modes.py::_build_shop_refresh``）。
        # ``complete_bottom_scan()`` 用 ``completed_refreshes >= target_refreshes``
        # 收尾，目标为 0 时扫完底部直接进 COMPLETE，``_refresh_transaction`` 不会触发；
        # 此时买到的商品全部计入 ``initial_*``（``commit_purchase`` 按
        # ``completed_refreshes == 0`` 分流）。
        if target_refreshes < 0:
            raise ValueError("付费刷新次数不能为负数（0 = 只扫一遍、不刷新）")
        self.stats = ShopRunStats(target_refreshes=target_refreshes)
        self.phase = ShopPhase.SCAN_TOP
        self.pending_purchase: PendingPurchase | None = None
        self.pending_refresh: PendingRefresh | None = None
        self.observer = observer
        self.content_pixels = content_pixels
        self.resume_pending: ShopPhase | None = None

    @property
    def state(self) -> ShopPhase:
        """公开接力落点状态，与现有扫描阶段一致。"""
        return self.phase

    def resume_from(self, state: ShopPhase) -> None:
        """仅选择本次启动的扫描阶段，不补记扫描、购买或刷新。"""
        self._require(ShopPhase.SCAN_TOP)
        if state not in {ShopPhase.SCAN_TOP, ShopPhase.SCAN_BOTTOM}:
            raise ValueError("刷书签接力阶段无效")
        if (
            self.resume_pending is not None
            or self.stats.completed_refreshes
            or self.stats.total_gold
            or self.pending_purchase is not None
            or self.pending_refresh is not None
        ):
            raise RuntimeError("刷书签接力仅允许在本次任务开始时")
        self.phase = state
        self.resume_pending = state

    @property
    def completed_cycles(self) -> int:
        return self.stats.completed_refreshes

    def _require(self, *phases: ShopPhase) -> None:
        if self.phase not in phases:
            expected = "/".join(phase.value for phase in phases)
            raise RuntimeError(
                f"阶段不允许：当前={self.phase.value} 期望={expected}"
            )

    def complete_top_scan(self) -> None:
        self._require(ShopPhase.SCAN_TOP)
        self.phase = ShopPhase.WAIT_SCROLL_RESULT

    def complete_scroll(self) -> None:
        self._require(ShopPhase.WAIT_SCROLL_RESULT)
        self.phase = ShopPhase.SCAN_BOTTOM

    def complete_bottom_scan(self) -> None:
        self._require(ShopPhase.SCAN_BOTTOM)
        self.phase = (
            ShopPhase.COMPLETE
            if self.stats.completed_refreshes >= self.stats.target_refreshes
            else ShopPhase.READY_REFRESH
        )

    def begin_purchase(self, row: ShopRowObservation) -> None:
        self._require(ShopPhase.SCAN_TOP, ShopPhase.SCAN_BOTTOM)
        if row.kind not in {
            ShopItemKind.COVENANT,
            ShopItemKind.MYSTIC,
            ShopItemKind.FRIENDSHIP,
        }:
            raise ValueError("只允许购买誓约书签、神秘书签或友情点数")
        if row.buy_point is None:
            raise ValueError("目标商品缺少同行购买按钮")
        self.pending_purchase = PendingPurchase(row=row, resume_phase=self.phase)
        self.phase = ShopPhase.WAIT_PURCHASE_CONFIRM

    def can_retry_open_purchase(self, visible_row: ShopRowObservation) -> bool:
        # 跨帧认行用 kind + 位置容差，与 _pending_row_visible / _remember_sold 同口径。
        # row_key 是逐像素 SHA1，只适合判「变了没有」，点击没生效而光效在动时它必然变，
        # 拿它当「还是不是同一行」会把补点预算永久锁死。
        pending = self.pending_purchase
        return bool(
            self.phase is ShopPhase.WAIT_PURCHASE_CONFIRM
            and pending is not None
            and visible_row.kind is pending.row.kind
            and abs(visible_row.item_center[1] - pending.row.item_center[1]) <= 90
        )

    def validate_purchase_popup(
        self, kind: ShopItemKind, price: int | None
    ) -> bool:
        pending = self.pending_purchase
        return bool(
            self.phase in {ShopPhase.WAIT_PURCHASE_CONFIRM, ShopPhase.WAIT_PURCHASE_RESULT}
            and pending is not None
            and kind is pending.row.kind
            and price == pending.price
        )

    def mark_purchase_confirm_clicked(self) -> bool:
        """Record the first input; the runner owns the retry budget."""
        pending = self.pending_purchase
        if pending is None or self.phase not in {
            ShopPhase.WAIT_PURCHASE_CONFIRM,
            ShopPhase.WAIT_PURCHASE_RESULT,
        }:
            return False
        if pending.confirm_clicked:
            return False
        pending.confirm_clicked = True
        self.phase = ShopPhase.WAIT_PURCHASE_RESULT
        return True

    def complete_purchase(self, *, target_row_still_visible: bool) -> bool:
        self._require(ShopPhase.WAIT_PURCHASE_RESULT)
        pending = self.pending_purchase
        if pending is None or not pending.confirm_clicked:
            return False
        if target_row_still_visible:
            return False
        self.stats.commit_purchase(pending.row.kind)
        self.phase = pending.resume_phase
        self.pending_purchase = None
        return True

    def begin_refresh(
        self, *, source_price: int | None, source_fingerprint: str
    ) -> None:
        self._require(ShopPhase.READY_REFRESH)
        self.pending_refresh = PendingRefresh(
            source_price=source_price,
            source_fingerprint=source_fingerprint,
        )
        self.phase = ShopPhase.WAIT_REFRESH_CONFIRM

    @property
    def can_confirm_refresh(self) -> bool:
        return bool(
            self.phase in {ShopPhase.WAIT_REFRESH_CONFIRM, ShopPhase.WAIT_REFRESH_RESULT}
            and self.pending_refresh is not None
            and self.pending_refresh.source_price == REFRESH_PRICE
        )

    def mark_refresh_confirm_clicked(self) -> bool:
        """Record the first input; the runner owns the retry budget."""
        pending = self.pending_refresh
        if pending is None or self.phase not in {
            ShopPhase.WAIT_REFRESH_CONFIRM,
            ShopPhase.WAIT_REFRESH_RESULT,
        }:
            return False
        if not self.can_confirm_refresh or pending.confirm_clicked:
            return False
        pending.confirm_clicked = True
        self.phase = ShopPhase.WAIT_REFRESH_RESULT
        return True

    def complete_refresh(self) -> None:
        self._require(ShopPhase.WAIT_REFRESH_RESULT)
        pending = self.pending_refresh
        if pending is None or not pending.confirm_clicked:
            raise RuntimeError("刷新确认尚未执行")
        self.stats.commit_refresh()
        self.pending_refresh = None
        self.phase = ShopPhase.SCAN_TOP

    def stop(self, reason: str) -> None:
        self.stats.stop_reason = reason
        self.phase = ShopPhase.STOPPED



def detect_resume_point(
    machine: ShopRefreshStateMachine,
    screen: np.ndarray,
    *,
    observed_page: Optional[str] = None,
) -> Optional[ResumePoint]:
    """识别稳定货架的顶部或底部，选择已有扫描阶段。

    接力只选择落点，不执行额外滑动或交易。版面未知及确认弹窗均交回公共导航；
    真正扫描前由 Runner 重新取帧核对该落点。
    """
    del observed_page
    observer = machine.observer
    if observer is None:
        return None
    observation = (
        observer.observe(screen, content_pixels=True) if machine.content_pixels
        else observer.observe(screen)
    )
    if observation.page is not ShopPage.SHOP:
        return None
    if observation.layout == "top":
        return ResumePoint("秘密商店", ShopPhase.SCAN_TOP)
    if observation.layout == "bottom" and (
        type(observer) is not ShopRefreshObserver
        or _complete_bottom_row(observation, content_pixels=machine.content_pixels)
    ):
        return ResumePoint("秘密商店", ShopPhase.SCAN_BOTTOM)
    return None


def _complete_bottom_row(observation: ShopObservation, *, content_pixels: bool) -> bool:
    """底版面之外还要至少一行完整落在画面内。

    仅凭版面相位会复现中段画面（顶/底相位只差半行，向上对齐即可重现）；
    中段被截断的行购买按钮贴近底边，不能当作已停稳在真实底部。
    """
    if observation.page is not ShopPage.SHOP or observation.layout != "bottom":
        return False
    height = (
        frame_geometry.RENDER_SIZE[1] if content_pixels else frame_geometry.REFERENCE_SIZE[1]
    )
    margin = SHELF_ROW_PITCH // 2
    return any(
        row.buy_point is not None
        and row.buy_point[1] + margin <= height
        for row in observation.rows
    )


@dataclass
class _ShopTiming:
    started: int
    capture_ns: int = 0
    observation_ns: int = 0
    frames: int = 0
    observations: int = 0
    dispatch_ns: int = 0
    dispatch_attempts: int = 0
    poll_sleep_ns: int = 0
    initial_wait_ns: int = 0
    first_candidate_ns: int | None = None
    capture_breakdown: CaptureTiming = field(default_factory=CaptureTiming)
    frame_costs: list[str] = field(default_factory=list)
    receipt_frames: list[str] = field(default_factory=list)

    def note_receipt_frame(self, label: str) -> None:
        if len(self.receipt_frames) < 20:
            self.receipt_frames.append(label)
        elif len(self.receipt_frames) == 20:
            self.receipt_frames.append("更多帧省略")

    def _part(self, part: CapturePart) -> str:
        n = self.capture_breakdown.calls[part]
        return f"{self.capture_breakdown.elapsed_ns[part] / 1e6:.1f}/{n}" if n else "未记录"

    def click(self, runtime: Runtime, point: tuple[int, int], action: str) -> None:
        started = perf_counter_ns()
        self.dispatch_attempts += 1
        try:
            runtime.click(point, action)
        finally:
            self.dispatch_ns += perf_counter_ns() - started

    def swipe(
        self, runtime: Runtime, start: tuple[int, int], end: tuple[int, int],
        duration_ms: int, action: str, *, content_pixels: bool = False,
    ) -> None:
        started = perf_counter_ns()
        self.dispatch_attempts += 1
        try:
            if content_pixels:
                runtime.swipe(start, end, duration_ms, action, content_pixels=True)
            else:
                runtime.swipe(start, end, duration_ms, action)
        finally:
            self.dispatch_ns += perf_counter_ns() - started

    def wait(self, sleep: Callable[[float], None], duration: float) -> None:
        started = perf_counter_ns()
        try:
            sleep(duration)
        finally:
            self.poll_sleep_ns += perf_counter_ns() - started

    def note_candidate(self) -> None:
        if self.first_candidate_ns is None:
            self.first_candidate_ns = perf_counter_ns() - self.started

    def capture(self, runtime: Runtime) -> np.ndarray:
        started = perf_counter_ns()
        parts = self.capture_breakdown.elapsed_ns
        callback, guard = parts["callback"], parts["runtime_guard"]
        with self.capture_breakdown.collect():
            screen = runtime.capture()
        self.capture_ns += perf_counter_ns() - started
        self.frame_costs.append(
            f"{(parts['callback'] - callback) / 1e6:.1f}/{(parts['runtime_guard'] - guard) / 1e6:.1f}"
        )
        self.frames += 1
        return screen

    def observe(
        self, observe: Callable[[np.ndarray], ShopObservation], screen: np.ndarray,
    ) -> ShopObservation:
        started = perf_counter_ns()
        observation = observe(screen)
        elapsed = perf_counter_ns() - started
        self.observation_ns += elapsed
        self.frame_costs[-1] += f"/{elapsed / 1e6:.1f}/{observation.page.value}"
        self.observations += 1
        return observation

    def report(self, runtime: Runtime, stage: str, result: str) -> None:
        total_ns = perf_counter_ns() - self.started
        other_ns = total_ns - self.capture_ns - self.observation_ns - self.dispatch_ns - self.poll_sleep_ns
        candidate_ms = (
            "未记录" if self.first_candidate_ns is None else f"{self.first_candidate_ns / 1e6:.1f}"
        )
        runtime.log(
            f"模式=刷书签 性能阶段={stage} 结果={result} 取图帧数={self.frames} "
            f"识别帧数={self.observations} 取图与守卫毫秒={self.capture_ns / 1e6:.1f} "
            f"商店识别毫秒={self.observation_ns / 1e6:.1f} "
            f"输入尝试数={self.dispatch_attempts} 输入调用毫秒={self.dispatch_ns / 1e6:.1f} "
            f"轮询休眠毫秒={self.poll_sleep_ns / 1e6:.1f} 其他毫秒={other_ns / 1e6:.1f} "
            f"首帧满足转场候选毫秒={candidate_ms} 总毫秒={total_ns / 1e6:.1f}"
        )
        transports = ",".join(f"{name}:{n}" for name, n in self.capture_breakdown.transports.items())
        runtime.log(
            f"模式=刷书签 取图明细阶段={stage} "
            f"回调毫秒/次数={self._part('callback')} "
            f"运行守卫含补图毫秒/次数={self._part('runtime_guard')} "
            f"ADB普通PNG毫秒/次数={self._part('adb_png')} "
            f"ADB同会话校验与取图毫秒/次数={self._part('adb_guarded')} "
            f"解码毫秒/次数={self._part('decode')} "
            f"首次取图前休眠毫秒={self.initial_wait_ns / 1e6:.1f} "
            f"周排名毫秒/次数={self._part('weekly_rank')} 日期毫秒/次数={self._part('date_change')} "
            f"登录毫秒/次数={self._part('login_reward')} "
            f"WGC建立毫秒/次数={self._part('wgc_start')} WGC等帧毫秒/次数={self._part('wgc_wait')} "
            f"WGC校验毫秒/次数={self._part('wgc_validate')} WGC转换毫秒/次数={self._part('wgc_convert')} "
            f"WGC重试等待毫秒/次数={self._part('wgc_retry')} "
            f"逐帧回调/守卫/识别毫秒/页面={','.join(self.frame_costs)} "
            f"底层取图尝试={transports or '未记录'}"
            + (" 刷新回执帧序=" + "→".join(self.receipt_frames) if self.receipt_frames else "")
        )


class ShopRefreshRunner:
    # 原图内容坐标（1920×1080）声明；原图通道通过 Runtime.swipe(..., content_pixels=True)
    # 显式发送，业务层不再依赖旧参考画布的 52px 偏移。
    # x=1380 是双端归档验证过的货架安全列（x=1300 会被真实 PC 长商品名截断），
    # 起终点落在货架行范围内，发送前仍按当前帧几何与整段走廊逐次校验。
    _SCROLL_START = (1380, 798)
    _SCROLL_END = (1380, 168)
    _SCROLL_DURATION_MS = 500

    def __init__(
        self,
        machine: ShopRefreshStateMachine,
        runtime: Runtime,
        *,
        observer: ShopRefreshObserver | None = None,
        sleep: Callable[[float], None] = default_sleep,
        poll_seconds: float = 0.5,
        transaction_timeout: float = 20.0,
        open_retry_seconds: float = DEFAULT_ACTION_RETRY_SECONDS,
        recovery_gate=None,
        friendship_enabled: bool = True,
        friendship_limit: int = FRIENDSHIP_PURCHASE_LIMIT,
    ) -> None:
        # 本路线没有战斗 ⇒ 用不上战斗锁；main 统一注入的选项在这里显式丢弃。
        del recovery_gate
        self.machine = machine
        self.runtime = runtime
        self.observer = observer or machine.observer
        if self.observer is None:
            raise ValueError("ShopRefreshRunner 需要视觉观察器")
        self.sleep = sleep
        self.poll_seconds = poll_seconds
        self.transaction_timeout = transaction_timeout
        self.open_retry_seconds = open_retry_seconds
        # 友情点数可设置是否购买和购买上限；默认购买，最多 10 个。
        self.friendship_enabled = friendship_enabled
        self.friendship_limit = friendship_limit
        self.now = runtime.now
        self._shop_timing = environ.get("EPIC7_SHOP_TIMING") == "1"
        # Scheduling hints only. Never carry a frame or a transaction decision forward.
        self._delay_open_sample = False
        self._delay_refresh_sample = False
        self.resource_exhausted = False
        self._sold_slots: set[tuple[int, ShopPhase, ShopItemKind, int]] = set()
        self._sold_rows: set[tuple[int, ShopItemKind, str]] = set()
        # 「收尾回首页」钩子：由 main.run_mode 在 runner.run() 正常返回后注入。
        # ⚠️ 本路线**自带独立主循环**（裸定义、`super()` 0 次），走不到基类
        # `ModeRunnerBase._close_out`，所以这里必须自己声明、自己调用。
        # 契约同基类：**绝不抛异常**，失败返回原因字符串（退出码不变）。
        self.finish_home: Callable[[], Optional[str]] | None = None

    def _start_timing(self) -> _ShopTiming | None:
        return _ShopTiming(perf_counter_ns()) if self._shop_timing else None

    def _timed_click(self, timing: _ShopTiming | None, point: tuple[int, int], action: str) -> None:
        if timing is None:
            self.runtime.click(point, action)
        else:
            timing.click(self.runtime, point, action)

    def _poll_wait(
        self, timing: _ShopTiming | None, *, after_frame_work_seconds: float = 0.0,
    ) -> None:
        interval_remaining = self.poll_seconds - max(0.0, after_frame_work_seconds)
        if interval_remaining <= 0.0:
            return
        if timing is None:
            self.sleep(interval_remaining)
        else:
            timing.wait(self.sleep, interval_remaining)

    def _wait_before_sample(self, timing: _ShopTiming | None) -> None:
        # The first immediate sample previously caught a transition. Allow at
        # most one normal poll before sampling, inside the existing deadline.
        if 0 < self.poll_seconds <= 0.5 and self.poll_seconds < self.transaction_timeout:
            self.runtime.check_stop()
            self._poll_wait(timing)
            if timing is not None:
                timing.initial_wait_ns = timing.poll_sleep_ns
            self.runtime.check_stop()

    def _wait_after_frame(self, timing: _ShopTiming | None, screen: np.ndarray) -> None:
        # 秘密商店专用轮询：取图、守卫和当前观察耗时抵扣本路线轮询间隔；
        # 取图本身占满间隔时不再补等。PC 后台取图虽快，
        # 守卫与识别合计仍是真实处理时间，只补足剩余部分到整拍间隔。守卫处理
        # 过弹窗、替换图像或刚发过输入（时间戳已清空）时保留完整等待。
        returned = self.runtime.capture_returned_at(screen)
        capture_elapsed = self.runtime.capture_elapsed(screen)
        if returned is None or capture_elapsed is None:
            self._poll_wait(timing)
            return
        work = capture_elapsed + max(0.0, self.now() - returned)
        self._poll_wait(timing, after_frame_work_seconds=work)

    def _wait_for_candidate_poll(
        self, timing: _ShopTiming | None, screen: np.ndarray,
    ) -> None:
        self._wait_after_frame(timing, screen)

    def _uses_original_capture(self) -> bool:
        return getattr(self.runtime, "raw_landscape_capture", False) is True

    def _observe(self, screen: np.ndarray) -> ShopObservation:
        if self._uses_original_capture():
            return self.observer.observe(screen, content_pixels=True)
        return self.observer.observe(screen)

    def _frame_readable(self, screen: np.ndarray) -> bool:
        if self._uses_original_capture():
            return self.observer.frame_readable(screen, content_pixels=True)
        return self.observer.frame_readable(screen)

    def _shelf_readable(self, screen: np.ndarray, observation: ShopObservation) -> bool:
        return observation.page is ShopPage.SHOP and (
            observation.shelf_readability_verified or self._frame_readable(screen)
        )

    @staticmethod
    def _shelf_brightness(screen: np.ndarray) -> float:
        """货架区域平均亮度，用于识别弹窗关闭/换货过渡时的整体压暗画面。"""
        if screen.ndim == 3 and screen.shape[0] >= 1080 and screen.shape[1] >= 1920:
            return float(screen[140:1080, 650:1920].mean())
        return float(screen.mean())

    def _frame_difference(self, before: np.ndarray, after: np.ndarray) -> float:
        if self._uses_original_capture():
            return raw_shop_scroll_difference(before, after)
        return self._visual_difference(before, after)

    @staticmethod
    def _observation_signature(observation: ShopObservation) -> str:
        if observation.page is ShopPage.SHOP:
            rows = ",".join(
                f"{row.kind.value}:{round(row.item_center[1] / 20)}:"
                f"{bool(row.buy_point)}:{row.sold_out}"
                for row in observation.rows
            )
            # 版面未停稳时签名单独标出，调用方还须拒绝它参与稳定确认。
            return f"shop:{observation.layout or 'unsettled'}:{rows}"
        if observation.page is ShopPage.PURCHASE_CONFIRM:
            return (
                f"purchase:{observation.purchase_kind.value}:"
                f"{observation.purchase_price}"
            )
        return observation.page.value

    @staticmethod
    def _visual_difference(before: np.ndarray, after: np.ndarray) -> float:
        if before.shape != after.shape:
            return float("inf")
        if before.shape[0] >= 900 and before.shape[1] >= 1500:
            before = before[140:1080, 650:1920]
            after = after[140:1080, 650:1920]
        difference = cv2.absdiff(before, after)
        return float(difference.mean())

    def _failure(
        self,
        message: str,
        screen: np.ndarray | None = None,
        *,
        evidence: dict[str, np.ndarray] | None = None,
    ) -> RuntimeError:
        self.machine.stop(message)
        if self.runtime.diagnostic_dir is not None:
            for label, evidence_screen in (evidence or {}).items():
                self.runtime.save_diagnostic(label, evidence_screen)
            diagnostic = self.runtime.save_diagnostic(
                "shop_refresh_unknown", screen
            )
            message = f"{message}；已保存诊断 {diagnostic}"
        self.runtime.log(f"模式=刷书签 结论=UNKNOWN 原因={message}")
        return RuntimeError(message)

    def _wait_stable(
        self,
        page: ShopPage,
        *,
        timeout: float | None = None,
    ) -> tuple[np.ndarray, ShopObservation]:
        deadline = self.now() + (timeout or self.transaction_timeout)
        stable = StableObservation(required=2)
        last_screen: np.ndarray | None = None
        last_observation: ShopObservation | None = None
        relay = page is ShopPage.SHOP and self.machine.resume_pending is not None
        previous_relay_screen: np.ndarray | None = None
        while self.now() < deadline:
            screen = self.runtime.capture()
            last_screen = screen
            observation = self._observe(screen)
            last_observation = observation
            signature = self._observation_signature(observation)
            # 页面签名稳定之外，还须确认画面可读；黑帧不能用于推断商品或购买按钮缺失。
            # 不可读帧继续等待，超时保留诊断帧。
            ready = (
                stable.update(signature)
                and observation.page is page
                and (page is not ShopPage.SHOP or observation.layout is not None)
            )
            if relay:
                # 接力首次扫描必须看到连续两张可读且静止的货架帧；
                # 版面相同不等于货架停止移动。常规循环仍沿用原判据。
                readable = (
                    observation.page is ShopPage.SHOP
                    and observation.layout is not None
                    and self._shelf_readable(screen, observation)
                )
                if not readable:
                    stable.reset()
                    previous_relay_screen = None
                    ready = False
                else:
                    visually_static = (
                        previous_relay_screen is not None
                        and self._frame_difference(previous_relay_screen, screen) < 2.0
                    )
                    previous_relay_screen = screen
                    ready = ready and visually_static
            elif ready:
                ready = self._shelf_readable(screen, observation)
            if ready:
                return screen, observation
            self.sleep(self.poll_seconds)
        scores = dict(last_observation.scores or {}) if last_observation else {}
        raise self._failure(
            f"等待页面[{page.value}]超时 最终页="
            f"{last_observation.page.value if last_observation else 'none'} "
            f"分数={scores}",
            last_screen,
        )

    def _pending_row_visible(self, observation: ShopObservation) -> bool:
        pending = self.machine.pending_purchase
        if pending is None:
            return False
        return any(
            row.kind is pending.row.kind
            and row.buy_point is not None
            and abs(row.item_center[1] - pending.row.item_center[1]) <= 90
            for row in observation.rows
        )

    def _sold_slot_key(
        self, row: ShopRowObservation
    ) -> tuple[int, ShopPhase, ShopItemKind, int]:
        return (
            self.machine.completed_cycles,
            self.machine.phase,
            row.kind,
            round(row.item_center[1] / 60),
        )

    def _is_known_sold(self, row: ShopRowObservation) -> bool:
        row_identity = (
            self.machine.completed_cycles,
            row.kind,
            row.row_key,
        )
        return bool(
            row.sold_out
            or row_identity in self._sold_rows
            or self._sold_slot_key(row) in self._sold_slots
        )

    def _remember_sold(
        self,
        original: ShopRowObservation,
        observation: ShopObservation,
    ) -> None:
        candidates = [
            row
            for row in observation.rows
            if row.kind is original.kind
            and row.buy_point is None
            and abs(row.item_center[1] - original.item_center[1]) <= 90
        ]
        for row in (original, *candidates):
            self._sold_slots.add(self._sold_slot_key(row))
            self._sold_rows.add(
                (
                    self.machine.completed_cycles,
                    row.kind,
                    row.row_key,
                )
            )

    def _open_and_wait(
        self,
        *,
        point: tuple[int, int],
        action: str,
        target_page: ShopPage,
        source_page: ShopPage,
        source_point: Callable[[ShopObservation], tuple[int, int] | None],
        source_screen: np.ndarray | None = None,
    ) -> tuple[np.ndarray, ShopObservation]:
        timing = self._start_timing() if target_page is ShopPage.REFRESH_CONFIRM else None
        retry = SourceRetryGate(retry_seconds=self.open_retry_seconds, now=self.now)
        self.runtime.log(
            f"模式=刷书签 执行动作={action} 尝试=1/{retry.max_attempts}"
        )
        with operation_basis(self.runtime, source_screen):
            self._timed_click(timing, point, action)
        deadline = self.now() + self.transaction_timeout
        stable = StableObservation(required=2)
        last_screen: np.ndarray | None = None
        # 记录等待期间连续去重的页面序列，供转场超时诊断。
        seen_pages: list[str] = []
        opening_refresh = target_page is ShopPage.REFRESH_CONFIRM
        if opening_refresh and self._delay_open_sample:
            self._wait_before_sample(timing)
        while self.now() < deadline:
            screen = timing.capture(self.runtime) if timing else self.runtime.capture()
            last_screen = screen
            observation = timing.observe(self._observe, screen) if timing else self._observe(screen)
            if opening_refresh and not seen_pages and observation.page in (source_page, ShopPage.UNKNOWN):
                self._delay_open_sample = not self._delay_open_sample
            if not seen_pages or seen_pages[-1] != observation.page.value:
                seen_pages.append(observation.page.value)
            signature = self._observation_signature(observation)
            if timing is not None and observation.page is target_page:
                timing.note_candidate()
            if stable.update(signature) and observation.page is target_page:
                retry_recovered(self.runtime, f"商店重试 {action}")
                if timing:
                    timing.report(self.runtime, action, "已确认")
                return screen, observation
            retried = self._retry_input(
                retry, observation, action=action, screen=screen, source_page=source_page, timing=timing,
                point=source_point(observation) if observation.page is source_page else None,
            )
            if retried:
                stable.reset()
            if not retried and observation.page is target_page is ShopPage.REFRESH_CONFIRM:
                self._wait_for_candidate_poll(timing, screen)
            else:
                self._wait_after_frame(timing, screen)
        if timing:
            timing.report(self.runtime, action, "超时")
        raise self._failure(
            f"等待页面[{target_page.value}]超时，来源重试已耗尽 "
            f"点击={retry.attempts}次 期间页面={'→'.join(seen_pages) or '无'}",
            last_screen,
        )

    def _retry_input(
        self,
        retry: SourceRetryGate,
        observation: ShopObservation,
        *,
        action: str,
        source_page: ShopPage,
        point: tuple[int, int] | None,
        screen: np.ndarray | None = None,
        timing: _ShopTiming | None = None,
    ) -> bool:
        """来源页仍在、当前控件可操作且预算尚在时补点。

        来源是否还在只按页面身份判定，不按控件是否可定位判定。
        """
        if observation.page is ShopPage.UNKNOWN:
            retry.observe(None)
        else:
            retry.observe(observation.page is source_page)
        if point is None or not retry.can_retry:
            return False
        freeze_before_retry(self.runtime, f"商店重试 {action}")
        retry.record_retry()
        self.runtime.log(
            f"模式=刷书签 执行动作={action} "
            f"尝试={retry.attempts}/{retry.max_attempts}"
        )
        with operation_basis(self.runtime, screen):
            self._timed_click(timing, point, action)
        return True

    def _purchase_transaction(
        self,
        row: ShopRowObservation,
        source: ShopObservation,
        source_screen: np.ndarray | None = None,
    ) -> tuple[np.ndarray, ShopObservation] | None:
        del source
        self.machine.begin_purchase(row)
        self.runtime.log(
            f"模式=刷书签 动作候选=purchase 目标={row.kind.value} "
            f"行={row.row_key} 分数={row.item_score:.3f} "
            f"备选分数={row.alternate_score:.3f}"
        )
        _popup_screen, popup = self._open_and_wait(
            point=row.buy_point,
            action="open_purchase_confirm",
            target_page=ShopPage.PURCHASE_CONFIRM,
            source_page=ShopPage.SHOP,
            source_screen=source_screen,
            source_point=lambda observation: next(
                (
                    visible_row.buy_point
                    for visible_row in observation.rows
                    if observation.page is ShopPage.SHOP
                    and self.machine.can_retry_open_purchase(visible_row)
                    and visible_row.buy_point is not None
                    and not visible_row.sold_out
                ),
                None,
            ),
        )
        if not self.machine.validate_purchase_popup(
            popup.purchase_kind, popup.purchase_price
        ):
            raise self._failure(
                "购买弹窗商品或价格与待购买目标不一致 "
                f"待购买={row.kind.value} "
                f"弹窗={popup.purchase_kind.value} "
                f"价格={popup.purchase_price}",
                _popup_screen,
                evidence=(
                    {"purchase_source": source_screen}
                    if source_screen is not None
                    else None
                ),
            )
        if popup.confirm_point is None:
            raise self._failure("购买弹窗缺少确认按钮", _popup_screen)
        if not self.machine.mark_purchase_confirm_clicked():
            raise self._failure("购买确认闩锁未能建立", _popup_screen)
        retry = SourceRetryGate(retry_seconds=self.open_retry_seconds, now=self.now)
        self.runtime.log(
            f"模式=刷书签 执行动作=confirm_purchase "
            f"目标={row.kind.value} 尝试=1/{retry.max_attempts} 价格={popup.purchase_price}"
        )
        with operation_basis(self.runtime, _popup_screen):
            self.runtime.click(popup.confirm_point, "confirm_purchase")

        deadline = self.now() + self.transaction_timeout
        stable = StableObservation(required=2)
        last_screen: np.ndarray | None = None
        while self.now() < deadline:
            screen = self.runtime.capture()
            last_screen = screen
            observation = self._observe(screen)
            if observation.page is ShopPage.GOLD_SHORTAGE:
                self.resource_exhausted = True
                self.resource_reason = "金币不足"
                self.machine.stop("金币不足")
                self.runtime.log("模式=刷书签 停止=金币不足")
                return
            self._retry_input(
                retry, observation, action="confirm_purchase", screen=screen,
                source_page=ShopPage.PURCHASE_CONFIRM,
                point=(
                    observation.confirm_point
                    if observation.page is ShopPage.PURCHASE_CONFIRM
                    and self.machine.validate_purchase_popup(
                        observation.purchase_kind, observation.purchase_price
                    )
                    else None
                ),
            )
            if observation.page is ShopPage.SHOP:
                signature = self._observation_signature(observation)
                if (
                    observation.layout is not None
                    and stable.update(signature)
                    and not self._pending_row_visible(observation)
                ):
                    self.machine.complete_purchase(
                        target_row_still_visible=False
                    )
                    self._remember_sold(row, observation)
                    retry_recovered(self.runtime, "商店重试 confirm_purchase")
                    self.runtime.log(
                        f"模式=刷书签 流程统计=记为购买 目标={row.kind.value} "
                        "判定依据=货架稳定且未识别到原可买货位 "
                        f"本轮统计={self.machine.stats.summary()}"
                    )
                    return screen, observation
            else:
                stable.reset()
            self.sleep(self.poll_seconds)
        purchase_evidence = {"purchase_popup": _popup_screen}
        if source_screen is not None:
            purchase_evidence["purchase_source"] = source_screen
        raise self._failure(
            "购买结果待确认：未取得购买回执",
            last_screen,
            evidence=purchase_evidence,
        )

    def _scroll_frame_cannot_confirm(self, screen: np.ndarray, source: ShopObservation) -> bool:
        # A failed cheap check never proves where the list is. The timeout
        # path still observes the final guarded frame before allowing a retry.
        if (
            not self._uses_original_capture() or type(self.observer) is not ShopRefreshObserver
            or not source.list_fingerprint
        ):
            return False
        fingerprint = raw_list_fingerprint(screen, SHOP_LIST_CONTENT_REGION)
        distance = shop_fingerprint_distance(fingerprint, source.list_fingerprint)
        if distance >= LIST_FINGERPRINT_CHANGE_BITS:
            return False
        record_observation(
            "shop_scroll_reject", "fingerprint", "insufficient_change",
            frame=screen, details={"distance": distance, "required": LIST_FINGERPRINT_CHANGE_BITS},
        )
        return True

    def _strict_scroll_evidence(self) -> bool:
        """原图 + 精确观察器：使用同帧几何/位移证据，旧桩路径保持原判定。"""
        return (
            self._uses_original_capture()
            and type(self.observer) is ShopRefreshObserver
        )

    def _scroll_to_bottom(
        self,
        source_screen: np.ndarray,
        source: ShopObservation,
    ) -> tuple[np.ndarray, ShopObservation]:
        timing = self._start_timing()
        observe = (lambda screen: timing.observe(self._observe, screen)) if timing else self._observe
        strict = self._strict_scroll_evidence()
        divider = getattr(self.observer, "shelf_divider", None) if strict else None
        initial_geometry = None
        if strict:
            content_start = self._SCROLL_START
            content_end = self._SCROLL_END
            initial_geometry = (
                read_geometry(source_screen, divider) if divider is not None else None
            )
            admitted = (
                source.list_fingerprint is not None
                and self._shelf_readable(source_screen, source)
                and content_start is not None
                and content_end is not None
                and admits_stroke(initial_geometry, content_start, content_end, frame=source_screen)
            )
            if not admitted:
                raise self._failure(
                    "滚动通道未通过当前帧安全校验",
                    source_screen,
                    evidence={"scroll_source": source_screen},
                )
        self.runtime.log("模式=刷书签 动作候选=scroll_bottom 尝试=1/1")
        content_swipe = self._uses_original_capture()
        swipe_kwargs = {"content_pixels": True} if content_swipe else {}
        with operation_basis(self.runtime, source_screen):
            if timing is None:
                self.runtime.swipe(
                    self._SCROLL_START, self._SCROLL_END, self._SCROLL_DURATION_MS,
                    "shop-scroll-bottom", **swipe_kwargs,
                )
            else:
                timing.swipe(
                    self.runtime, self._SCROLL_START, self._SCROLL_END,
                    self._SCROLL_DURATION_MS, "shop-scroll-bottom", **swipe_kwargs,
                )
        deadline = self.now() + self.transaction_timeout
        motion_seen = False
        peak_screen = source_screen
        peak_difference = 0.0
        last_shift = 0
        unknown_frames = 0
        stable = StableObservation(required=2)
        last_screen = source_screen
        final: ShopObservation | None = None
        while self.now() < deadline:
            screen = timing.capture(self.runtime) if timing else self.runtime.capture()
            last_screen = screen
            difference_from_source = self._frame_difference(source_screen, screen)
            if difference_from_source > peak_difference:
                peak_difference = difference_from_source
                peak_screen = screen
            if strict:
                observation = observe(screen)
                if observation.page is not ShopPage.SHOP:
                    unknown_frames += 1
                    if observation.page is not ShopPage.UNKNOWN or unknown_frames >= 2:
                        raise self._failure(
                            f"滚动期间出现异常页面 页面={observation.page.value}",
                            screen,
                            evidence={"scroll_source": source_screen, "scroll_last": screen},
                        )
                    stable.reset()
                    self._wait_after_frame(timing, screen)
                    continue
                unknown_frames = 0
                if not self._shelf_readable(screen, observation):
                    raise self._failure(
                        "滚动期间货架不可读",
                        screen,
                        evidence={"scroll_source": source_screen, "scroll_last": screen},
                    )
                displacement = measure_shelf_displacement(source_screen, screen)
                if displacement is None or not displacement.verified:
                    # 不能证明与来源是同批连续状态：不候选、不判定到底。
                    stable.reset()
                    final = None
                    self._wait_after_frame(timing, screen)
                    continue
                shift = displacement.shift_y
                if shift <= -8:
                    motion_seen = True
                if motion_seen:
                    if shift > last_shift + 8:
                        raise self._failure(
                            "滚动期间出现回弹或反向位移",
                            screen,
                            evidence={"scroll_source": source_screen, "scroll_last": screen},
                        )
                    last_shift = min(last_shift, shift)
                bottom = (
                    observation.layout == "bottom"
                    and _complete_bottom_row(
                        observation, content_pixels=self._uses_original_capture(),
                    )
                    and -shift
                    >= SHELF_ROW_PITCH + (SHELF_BOTTOM_PHASE - SHELF_TOP_PHASE) - 8
                )
                slots = None
                if bottom and initial_geometry is not None:
                    final_geometry = read_geometry(screen, divider) if divider is not None else None
                    if final_geometry is not None:
                        slots = covered_slots(
                            source_screen, screen, initial_geometry, final_geometry, shift,
                        )
                if bottom and slots == tuple(range(SHOP_SHELF_SLOTS)):
                    if timing is not None:
                        timing.note_candidate()
                    if stable.update(self._observation_signature(observation)):
                        self.machine.complete_scroll()
                        self.runtime.log(
                            "模式=刷书签 转场确认 动作=scroll_bottom "
                            f"目标=商店底部 画面差={difference_from_source:.3f} "
                            f"位移={shift} 覆盖货位={slots}"
                        )
                        if timing:
                            timing.report(self.runtime, "scroll_bottom", "已确认")
                        return screen, observation
                    self._wait_for_candidate_poll(timing, screen)
                else:
                    stable.reset()
                    self._wait_after_frame(timing, screen)
                continue
            if difference_from_source >= 2.0:
                motion_seen = True
            if not motion_seen or self._scroll_frame_cannot_confirm(screen, source):
                if timing:
                    timing.frame_costs[-1] += "/0/" + ("变化不足" if motion_seen else "未动")
                final = None
                stable.reset()
                self._wait_after_frame(timing, screen)
                continue
            observation = observe(screen)
            final = observation
            different_list = bool(
                observation.page is ShopPage.SHOP
                and observation.layout == "bottom"
                and observation.list_fingerprint
                and shop_fingerprint_distance(
                    observation.list_fingerprint,
                    source.list_fingerprint,
                )
                >= LIST_FINGERPRINT_CHANGE_BITS
            )
            if different_list:
                if timing is not None:
                    timing.note_candidate()
                if stable.update(self._observation_signature(observation)):
                    self.machine.complete_scroll()
                    self.runtime.log(
                        "模式=刷书签 转场确认 动作=scroll_bottom "
                        f"目标=商店底部 画面差={difference_from_source:.3f}"
                    )
                    if timing:
                        timing.report(self.runtime, "scroll_bottom", "已确认")
                    return screen, observation
                self._wait_for_candidate_poll(timing, screen)
            else:
                stable.reset()
                self._wait_after_frame(timing, screen)
        if final is None:
            final = observe(last_screen)
        final_fingerprint = (
            final.list_fingerprint
            if final.page is ShopPage.SHOP
            else final.page.value
        )
        if timing:
            timing.report(self.runtime, "scroll_bottom", "超时")
        raise self._failure(
            "滚动到底部结果不明确 "
            f"来源指纹={source.list_fingerprint} "
            f"最终={final_fingerprint} "
            f"峰值画面差={peak_difference:.3f}",
            last_screen,
            evidence={
                "scroll_source": source_screen,
                "scroll_peak": peak_screen,
            },
        )

    def _refresh_transaction(
        self,
        source_screen: np.ndarray,
        source: ShopObservation,
    ) -> tuple[np.ndarray, ShopObservation] | None:
        if source.refresh_point is None:
            raise self._failure("商店页缺少立即更新按钮", source_screen)
        self.machine.begin_refresh(
            source_price=source.refresh_price,
            source_fingerprint=source.list_fingerprint,
        )
        if not self.machine.can_confirm_refresh:
            raise self._failure("未确认立即更新价格为3天空石", source_screen)
        popup_screen, popup = self._open_and_wait(
            point=source.refresh_point,
            action="open_refresh_confirm",
            target_page=ShopPage.REFRESH_CONFIRM,
            source_page=ShopPage.SHOP,
            source_screen=source_screen,
            source_point=lambda observation: (
                observation.refresh_point
                if observation.page is ShopPage.SHOP
                and shop_fingerprint_distance(
                    observation.list_fingerprint,
                    source.list_fingerprint,
                )
                < LIST_FINGERPRINT_CHANGE_BITS
                and observation.refresh_price == REFRESH_PRICE
                else None
            ),
        )
        if popup.confirm_point is None:
            raise self._failure("刷新弹窗缺少确认按钮", popup_screen)
        if not self.machine.mark_refresh_confirm_clicked():
            raise self._failure("刷新确认闩锁未能建立", popup_screen)
        timing = self._start_timing()
        retry = SourceRetryGate(retry_seconds=self.open_retry_seconds, now=self.now)
        self.runtime.log(
            f"模式=刷书签 执行动作=confirm_refresh 尝试=1/{retry.max_attempts} 价格=3"
        )
        with operation_basis(self.runtime, popup_screen):
            self._timed_click(timing, popup.confirm_point, "confirm_refresh")

        deadline = self.now() + self.transaction_timeout
        motion_seen = False
        popup_exited = False
        peak_screen = source_screen
        peak_difference = 0.0
        stable = StableObservation(required=2)
        last_screen: np.ndarray | None = None
        final_observation: ShopObservation | None = None
        last_receipt_screen: np.ndarray | None = None
        source_brightness = self._shelf_brightness(source_screen)
        if self._delay_refresh_sample:
            self._wait_before_sample(timing)
        while self.now() < deadline:
            screen = timing.capture(self.runtime) if timing else self.runtime.capture()
            last_screen = screen
            observation = timing.observe(self._observe, screen) if timing else self._observe(screen)
            if final_observation is None and observation.page in (ShopPage.REFRESH_CONFIRM, ShopPage.UNKNOWN):
                self._delay_refresh_sample = not self._delay_refresh_sample
            final_observation = observation
            self._retry_input(
                retry, observation, action="confirm_refresh", screen=screen,
                source_page=ShopPage.REFRESH_CONFIRM, timing=timing,
                point=(
                    observation.confirm_point
                    if observation.page is ShopPage.REFRESH_CONFIRM
                    and self.machine.can_confirm_refresh
                    else None
                ),
            )
            if observation.page is ShopPage.REFRESH_CONFIRM:
                if timing:
                    timing.note_receipt_frame("仍在确认框")
                stable.reset()
                self._wait_after_frame(timing, screen)
                continue
            popup_exited = True
            if observation.page is ShopPage.SKYSTONE_SHORTAGE:
                self.resource_exhausted = True
                self.resource_reason = "钻石不足"
                self.machine.stop("钻石不足")
                self.runtime.log("模式=刷书签 停止=钻石不足")
                if timing:
                    timing.note_receipt_frame("钻石不足")
                    timing.report(self.runtime, "confirm_refresh", "钻石不足")
                return
            difference = self._frame_difference(source_screen, screen)
            if difference > peak_difference:
                peak_difference = difference
                peak_screen = screen
            # 刷新回执可由整体指纹变化或逐行指纹变化确认。
            # 相似商品布局可能使整体指纹距离不足（标定例：60 位，阈值 64）。
            # 逐行判据要求变化行数和距离总和同时达标，防止将购买导致的局部变化误认作刷新。
            changed_rows, row_distance = changed_shop_rows(
                source.row_fingerprints, observation.row_fingerprints
            )
            rows_replaced = (
                observation.page is ShopPage.SHOP
                and changed_rows >= ROW_FINGERPRINT_CHANGED_ROWS
                and row_distance >= ROW_FINGERPRINT_TOTAL_BITS
            )
            fingerprint_changed = rows_replaced or bool(
                observation.page is ShopPage.SHOP
                and observation.list_fingerprint
                and shop_fingerprint_distance(
                    observation.list_fingerprint,
                    source.list_fingerprint,
                )
                >= LIST_FINGERPRINT_CHANGE_BITS
            )
            if popup_exited and (difference >= 2.0 or fingerprint_changed):
                motion_seen = True
            ready = (
                observation.page is ShopPage.SHOP
                # 刷新前停在底部版面，新货架必然停在顶部版面；旧货架底部帧不得确认。
                and observation.layout == "top"
                and motion_seen
                and fingerprint_changed
                # 指纹对渲染噪声敏感；必须同时看到实际画面变化且亮度没有明显变暗，
                # 避免把弹窗关闭/换货过渡的压暗画面当成新货架。
                and difference >= 2.0
                and (
                    source_brightness <= 20.0
                    or self._shelf_brightness(screen) >= source_brightness * 0.8
                )
            )
            if ready:
                if timing is not None:
                    timing.note_candidate()
                # 新货架必须连续两帧画面也静止：逐行动画/滑动中只有目标行签名
                # 不含未出现的目标行时容易相同，不能只靠观察签名判稳。
                visually_static = (
                    last_receipt_screen is not None
                    and self._frame_difference(last_receipt_screen, screen) < 2.0
                )
                last_receipt_screen = screen
                receipt_confirmed = (
                    stable.update(self._observation_signature(observation))
                    and visually_static
                )
                if timing:
                    timing.note_receipt_frame("回执已确认" if receipt_confirmed else "货架变化达标待稳定")
                if receipt_confirmed:
                    self.machine.complete_refresh()
                    report_confirmed_units(self.runtime, self.machine.completed_cycles)
                    retry_recovered(self.runtime, "商店重试 confirm_refresh")
                    self.runtime.log(
                        "模式=刷书签 业务成功=刷新 "
                        f"已完成={self.machine.stats.completed_refreshes}/"
                        f"{self.machine.stats.target_refreshes} "
                        f"钻石花费={self.machine.stats.skystone_spent} "
                        f"逐行变化={changed_rows}/{len(observation.row_fingerprints)} "
                        f"总和={row_distance}"
                    )
                    if timing:
                        timing.report(self.runtime, "confirm_refresh", "已确认")
                    return screen, observation
                self._wait_for_candidate_poll(timing, screen)
            else:
                last_receipt_screen = None
                if timing:
                    if observation.page is not ShopPage.SHOP:
                        timing.note_receipt_frame(f"非货架:{observation.page.value}")
                    elif not fingerprint_changed:
                        timing.note_receipt_frame("货架变化未达标")
                    else:
                        timing.note_receipt_frame("未确认位移")
                stable.reset()
                self._wait_after_frame(timing, screen)
        final_fingerprint = (
            final_observation.list_fingerprint
            if final_observation is not None
            and final_observation.page is ShopPage.SHOP
            else final_observation.page.value
            if final_observation is not None
            else "none"
        )
        if timing:
            timing.report(self.runtime, "confirm_refresh", "超时")
        raise self._failure(
            "刷新结果不明确，未取得刷新回执 "
            f"来源指纹={source.list_fingerprint} "
            f"最终={final_fingerprint} "
            f"峰值画面差={peak_difference:.3f}",
            last_screen,
            evidence={
                "refresh_source": source_screen,
                "refresh_popup": popup_screen,
                "refresh_peak": peak_screen,
            },
        )

    def _stable_shop(self) -> tuple[np.ndarray, ShopObservation]:
        return self._wait_stable(ShopPage.SHOP)

    def _close_out(self) -> None:
        """收尾回首页（刷书签自己的那一份，语义同 ``ModeRunnerBase._close_out``）。

        ⚠️ 这里是 ``run()`` 里**唯一的正常退出口**，它同时覆盖两种结局：
        ``COMPLETE``（刷满轮次，正常完成）与 ``STOPPED``（金币/钻石不足等资源类
        主动收工）。两者都该回家。

        ⚠️ 走不到这里的三类：``ManualStop``（用户喊停）、``_failure()`` 抛出的异常、
        以及实跑未验收那条 ``RuntimeError`` —— 它们都在 ``run()`` 的 ``except``
        分支里直接 ``raise``。

        干跑只读取一帧并返回，不执行交易或回大厅输入。
        """
        if self.finish_home is None:
            return
        failure = self.finish_home()
        if failure is not None:
            self.runtime.log(
                f"模式=刷书签 收尾=回首页失败 原因={failure} "
                "处理=已忽略（不影响本次运行结论）"
            )

    def route_note(self) -> str:
        """整条路线的一句话结果，供每日任务结算显示（与竞技场的「战绩」并列）。

        干跑不碰游戏、本来就买不到东西，这时候报「没买到书签」是假消息 ⇒ 留空，
        结算里就不显示这一句。
        """
        if self.runtime.dry_run:
            return ""
        return self.machine.stats.bookmark_note()

    def run(self, max_cycles: int | None = None) -> int:
        if max_cycles is None or max_cycles < 0:
            raise ValueError("刷书签的付费刷新次数不能为负数（0 = 只扫一遍、不刷新）")
        if self.machine.completed_cycles == 0:
            self.machine.stats.target_refreshes = max_cycles
        try:
            if self.runtime.dry_run:
                screen = self.runtime.capture()
                observation = self._observe(screen)
                self.runtime.log(
                    f"模式=刷书签 空跑页面={observation.page.value} "
                    f"目标行数={len(observation.rows)}"
                )
                for row in observation.rows:
                    self.runtime.log(
                        f"模式=刷书签 空跑商品={row.kind.value} "
                        f"行={row.row_key} 分数={row.item_score:.3f} "
                        f"备选={row.alternate_score:.3f} "
                        f"同行购买按钮={'有' if row.buy_point else '无'}"
                    )
                return 0
            if not getattr(
                self.observer,
                "live_transactions_verified",
                False,
            ):
                reason = "目标商品和购买价格尚未通过当前客户端实证"
                self.machine.stop(reason)
                raise RuntimeError(
                    f"{reason}，已禁止实跑消费；请先完成誓约和神秘的当前客户端截图验收"
                )
            friendship_cap_logged = False
            handoff: tuple[np.ndarray, ShopObservation] | None = None
            # 商店专用作用域：首帧完整守卫，此后检查商店登记的四类通知。
            # 模拟器 Raw 及其绑定输入共用这个作用域；离店前/异常 finally 均关闭。
            self.runtime.popup_guard_light = True
            self.runtime.popup_full_check_pending = True
            while self.machine.phase not in {
                ShopPhase.COMPLETE,
                ShopPhase.STOPPED,
            }:
                if self.machine.phase not in {
                    ShopPhase.SCAN_TOP,
                    ShopPhase.SCAN_BOTTOM,
                }:
                    raise self._failure(
                        f"主循环遇到未处理阶段={self.machine.phase.value}"
                    )
                # Only the next scan may reuse the second stable frame from
                # the immediately preceding transaction. No input occurred
                # between that guarded capture and this scan.
                accepted, handoff = handoff, None
                if accepted is not None:
                    self.runtime.check_stop()
                if (
                    accepted is not None
                    and self.runtime.capture_returned_at(accepted[0]) is not None
                    and self._shelf_readable(*accepted)
                ):
                    screen, observation = accepted
                else:
                    screen, observation = self._stable_shop()
                if self.machine.resume_pending is not None:
                    expected = (
                        "top" if self.machine.resume_pending is ShopPhase.SCAN_TOP
                        else "bottom"
                    )
                    strict_resume = (
                        self._uses_original_capture()
                        and type(self.observer) is ShopRefreshObserver
                    )
                    if expected == "top":
                        resumed = observation.layout == "top"
                    elif strict_resume:
                        resumed = _complete_bottom_row(
                            observation, content_pixels=self._uses_original_capture(),
                        )
                    else:
                        resumed = observation.layout == "bottom"
                    if not resumed:
                        raise self._failure(
                            f"接力货架版面变化 预期={expected} "
                            f"实际={observation.layout or 'unknown'}",
                            screen,
                        )
                    self.machine.resume_pending = None
                uncertain = [
                    row for row in observation.rows
                    if row.kind is ShopItemKind.UNKNOWN
                ]
                if uncertain:
                    row = uncertain[0]
                    raise self._failure(
                        f"商品行证据冲突 行={row.row_key} "
                        f"分数={row.item_score:.3f} "
                        f"备选={row.alternate_score:.3f}",
                        screen,
                    )
                # 友情点数买到上限之后，不再收进购买目标。
                friendship_stopped = (
                    not self.friendship_enabled
                    or self.machine.stats.friendship_bought
                    >= self.friendship_limit
                )
                if friendship_stopped and not friendship_cap_logged:
                    reason = (
                        "已关闭购买"
                        if not self.friendship_enabled
                        else f"达到上限（{self.friendship_limit} 个）"
                    )
                    self.runtime.log(
                        f"模式=刷书签 友情点数={reason}，本轮不再购买"
                    )
                    friendship_cap_logged = True
                targets = [
                    row for row in observation.rows
                    if row.kind
                    in {
                        ShopItemKind.COVENANT,
                        ShopItemKind.MYSTIC,
                        ShopItemKind.FRIENDSHIP,
                    }
                    and row.buy_point is not None
                    and not (
                        friendship_stopped and row.kind is ShopItemKind.FRIENDSHIP
                    )
                ]
                # 结构性判据：货架上的目标商品行必须同时具备同行购买按钮（可买）
                # 或 0/1 售罄/本轮已购标记（不可买）。只有目标图标、两项都没有的
                # 候选不属于货架商品行（例如购买完成提示层中的商品图标），仅忽略，
                # 不进入购买目标，也不终止本轮。
                for row in observation.rows:
                    if (
                        row.kind in {
                            ShopItemKind.COVENANT,
                            ShopItemKind.MYSTIC,
                            ShopItemKind.FRIENDSHIP,
                        }
                        and row.buy_point is None
                        and not self._is_known_sold(row)
                        and not (
                            friendship_stopped and row.kind is ShopItemKind.FRIENDSHIP
                        )
                    ):
                        self.runtime.log(
                            f"模式=刷书签 忽略非货架行 行={row.row_key} "
                            f"目标={row.kind.value}"
                        )
                if targets:
                    handoff = self._purchase_transaction(
                        targets[0],
                        observation,
                        source_screen=screen,
                    )
                    continue
                if self.machine.phase is ShopPhase.SCAN_TOP:
                    self.runtime.log("模式=刷书签 批次顶部=扫描完成")
                    self.machine.complete_top_scan()
                    handoff = self._scroll_to_bottom(screen, observation)
                    continue
                self.runtime.log("模式=刷书签 批次底部=扫描完成")
                self.machine.complete_bottom_scan()
                if self.machine.phase is ShopPhase.COMPLETE:
                    break
                handoff = self._refresh_transaction(screen, observation)
            # 离店前恢复公共完整守卫和原取图/输入路径，不将专项逻辑带入大厅。
            self.runtime.popup_guard_light = False
            self.runtime.popup_full_check_pending = False
            self._close_out()
            return self.machine.completed_cycles
        except ManualStop:
            if self.machine.phase not in {
                ShopPhase.COMPLETE,
                ShopPhase.STOPPED,
            }:
                self.machine.stop("用户手动停止")
            raise
        except Exception as error:
            if self.machine.phase not in {
                ShopPhase.COMPLETE,
                ShopPhase.STOPPED,
            }:
                self.machine.stop(str(error))
            raise
        finally:
            self.runtime.popup_guard_light = False
            self.runtime.popup_full_check_pending = False
            self.runtime.log(
                f"模式=刷书签 本轮汇总 {self.machine.stats.summary()}"
            )
