"""Small observation helpers shared by live game runners."""

from dataclasses import dataclass, field
from time import monotonic
from typing import Callable, Optional

import numpy as np

from auto_game_unified.core import frame_geometry


DEFAULT_ACTION_RETRY_SECONDS = 5.0


@dataclass
class StableObservation:
    """Accept a page/action only after it is seen in consecutive frames."""

    required: int = 2
    _value: Optional[str] = field(default=None, init=False)
    _count: int = field(default=0, init=False)

    def update(self, value: str) -> bool:
        if value != self._value:
            self._value = value
            self._count = 1
            return self.required <= 1
        self._count += 1
        return self._count >= self.required

    def reset(self) -> None:
        self._value = None
        self._count = 0


@dataclass
class SourceRetryGate:
    """Bound retries of one input while its authorized source stays available.

    True means the original action is still supported by the current frame;
    False means its source is no longer available; None means unknown.
    After a known exit, only a new action may establish a new retry budget.
    """

    retry_seconds: float = 0.0
    max_attempts: int = 4
    now: Callable[[], float] = monotonic
    attempts: int = field(default=1, init=False)
    source_left: bool = field(default=False, init=False)
    _stable: StableObservation = field(default_factory=StableObservation, init=False)
    _ready: bool = field(default=False, init=False)
    _last_attempt_at: float = field(init=False)

    def __post_init__(self) -> None:
        self._last_attempt_at = self.now() if self.retry_seconds > 0 else 0.0

    def observe(self, source_available: Optional[bool]) -> bool:
        if source_available is not True:
            self._stable.reset()
            self._ready = False
            if source_available is False:
                self.source_left = True
        else:
            self._ready = self._stable.update("source") and not self.source_left
        return self._ready

    @property
    def can_retry(self) -> bool:
        return (
            self._ready
            and self.attempts < self.max_attempts
            and (
                self.retry_seconds <= 0
                or self.now() - self._last_attempt_at >= self.retry_seconds
            )
        )

    def record_retry(self) -> None:
        if not self.can_retry:
            raise RuntimeError("Retry requires stable source and available budget")
        self.attempts += 1
        if self.retry_seconds > 0:
            self._last_attempt_at = self.now()
        self._stable.reset()
        self._ready = False


@dataclass
class ConclusionGate:
    """终止性结论必须连续两帧确认，防止单帧误判导致过早收工或唤醒。

    主循环捕获异常后调用 admit(error)；False 表示继续观察，True 才允许处理结论。
    ManualStop 不属于视觉结论，必须立即响应。异常按类型名识别，避免 core 依赖游戏层。
    """

    _stable: StableObservation = field(
        default_factory=lambda: StableObservation(required=2)
    )
    # 按类型名判断而不是 import 具体类：core 不该认识 games 层的异常，
    # 也不用担心和 core.runtime 形成循环导入。
    _immediate_names: frozenset[str] = frozenset({"ManualStop"})

    def admit(self, error: BaseException) -> bool:
        if type(error).__name__ in self._immediate_names:
            return True
        return self._stable.update(self.signature(error))

    @staticmethod
    def signature(error: BaseException) -> str:
        """结论签名：类型 + ``stop_label``（缺什么），不同结论不互相背书。"""

        label = getattr(error, "stop_label", "")
        return f"conclusion:{type(error).__name__}:{label}"

    def reset(self) -> None:
        self._stable.reset()


@dataclass
class Watchdog:
    """Track both a no-progress timeout and an absolute operation deadline."""

    no_progress_seconds: float
    absolute_seconds: float
    now: Callable[[], float] = monotonic
    _started: float = field(init=False)
    _progressed: float = field(init=False)

    def __post_init__(self) -> None:
        self._started = self._progressed = self.now()

    def progress(self) -> None:
        self._progressed = self.now()

    def expired_reason(self) -> Optional[str]:
        current = self.now()
        if current - self._started >= self.absolute_seconds:
            return "absolute"
        if current - self._progressed >= self.no_progress_seconds:
            return "no_progress"
        return None


def meaningful_change(before: Optional[np.ndarray], after: np.ndarray) -> bool:
    """Detect useful animation/loading progress while ignoring the static HUD."""

    if before is None or before.shape != after.shape:
        return False
    if (before.dtype == after.dtype == np.uint8
            and after.shape == (*frame_geometry.REFERENCE_SIZE[::-1], 3)):
        # This sample is wholly inside the game area; external padding pixels do
        # not contribute, even in historical captures.
        return meaningful_change_content(frame_geometry.render_view(before), frame_geometry.render_view(after))
    height, width = after.shape[:2]
    y1, y2 = round(height * 0.16), round(height * 0.78)
    x1, x2 = round(width * 0.06), round(width * 0.94)
    previous = before[y1:y2, x1:x2]
    current = after[y1:y2, x1:x2]
    difference = np.abs(current.astype(np.int16) - previous.astype(np.int16))
    return float(np.mean(difference)) >= 2.0


def meaningful_change_content(before: np.ndarray | None, after: np.ndarray) -> bool:
    """Compare raw samples with the same physical HUD exclusions as the old domain."""
    frame_geometry.require_render_frame(after)
    if before is None:
        return False
    frame_geometry.require_render_frame(before)
    ref_w, ref_h = frame_geometry.REFERENCE_SIZE
    x1, x2 = round(ref_w * 0.06), round(ref_w * 0.94)
    y1, y2 = round(ref_h * 0.16), round(ref_h * 0.78)
    region = (x1, y1, x2 - x1, y2 - y1)
    clipped = frame_geometry.clip_legacy_region_to_render(region)
    if clipped is None or clipped[2:] != region[2:]:
        raise RuntimeError("motion sample must lie inside game content")
    x, y, width, height = clipped
    current = after[y:y + height, x:x + width]
    previous = before[y:y + height, x:x + width]
    difference = np.abs(current.astype(np.int16) - previous.astype(np.int16))
    return float(np.mean(difference)) >= 2.0


def screens_are_identical(
    before: Optional[np.ndarray], after: np.ndarray
) -> bool:
    """判断相邻帧是否逐像素完全相同，供冻结判据使用。

    不使用 meaningful_change 的均值门槛：月塔待机帧区域均差 0.095~0.862，
    147 对待机帧均不相同；加载中 50 对相同。低均差仍可能存在微小动画。
    相同帧不是绝对证明游戏卡死，低帧率或采样巧合也可能重复；
    保守地延后补点，由外层有界超时兜底，不能据此授权点击。
    """

    if before is None or before.shape != after.shape:
        return False
    if before.dtype == after.dtype == np.uint8 and after.shape == (*frame_geometry.REFERENCE_SIZE[::-1], 3):
        top, right = frame_geometry.LEGACY_TOP, frame_geometry.RENDER_SIZE[0]
        # Preserve unusual archive margins while sharing the physical comparison
        # with callers that no longer instantiate the compatibility canvas.
        return (
            screens_are_identical_content(frame_geometry.render_view(before), frame_geometry.render_view(after))
            and np.array_equal(before[:top], after[:top])
            and np.array_equal(before[top:, right:], after[top:, right:])
        )
    return bool(np.array_equal(before, after))


def screens_are_identical_content(before: np.ndarray | None, after: np.ndarray) -> bool:
    """Compare two original game buffers without adding viewport margins."""
    frame_geometry.require_render_frame(after)
    if before is None:
        return False
    frame_geometry.require_render_frame(before)
    return bool(np.array_equal(before, after))


def left_page(previous_page: str, current_page: str) -> bool:
    """「点一次、验收一次」的严格判据：只有页面身份变了才算这一下生效。

    ⚠️ **不要用 ``meaningful_change`` 兜底**。实测（``runtime_logs/_probe_click_verify.py``）：
    同一页面的不同帧平均差 11.10 / 12.95 / 45.03，而真实转场的相邻帧可以低到 **0.00**
    —— 两个区间完全重叠，画面差区分不了「原地在动」和「换页」。大厅这类自带待机动画
    的页面上，画面兜底会把每一次点击都判成「生效」，机制等于没加。
    """
    return previous_page != current_page


def page_or_picture_changed(
    previous_page: str,
    previous_screen: Optional[np.ndarray],
    current_page: str,
    current_screen: np.ndarray,
) -> bool:
    """「按一次、验收一次」的宽松判据：换页，或同页但画面明显变化，都算生效。

    用于 ``return_home`` 的返回验收：那里误判「生效」的代价只是多等一轮，而误判
    「无效」会把动作换成页内返回箭头（行为更激进），所以宁松勿紧。
    """
    if previous_page != current_page:
        return True
    return meaningful_change(previous_screen, current_screen)


def wait_until_target(
    *,
    capture: Callable[[], np.ndarray],
    save_frame: Callable[[np.ndarray], None],
    is_target: Callable[[np.ndarray], bool],
    absolute_seconds: float,
    no_progress_seconds: float,
    poll_seconds: float,
    sleep: Callable[[float], None],
    now: Callable[[], float],
    settle_seconds: float = 0.0,
    two_frame: bool = False,
) -> bool:
    """轮询直到画面进入目标状态。

    返回 True 表示确认进入目标状态；绝对超时或无进展超时返回 False。
    two_frame=True 时要求目标状态连续两帧出现（避免转场动画误判）。
    """
    if settle_seconds:
        sleep(settle_seconds)
    started = progressed = now()
    previous: Optional[np.ndarray] = None
    stable = StableObservation(required=2) if two_frame else None
    while now() - started < absolute_seconds:
        screen = capture()
        save_frame(screen)
        reached = is_target(screen)
        if stable is not None:
            if stable.update("target" if reached else "other") and reached:
                return True
        elif reached:
            return True
        if meaningful_change(previous, screen):
            progressed = now()
        previous = screen
        if now() - progressed >= no_progress_seconds:
            return False
        sleep(poll_seconds)
    return False
