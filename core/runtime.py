from dataclasses import dataclass
from pathlib import Path
from hashlib import sha256
import os
from datetime import datetime
import shutil
from time import monotonic as default_monotonic
from typing import Callable, Protocol

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.capture_timing import capture_part
from auto_game_unified.core.failure_history import (
    DISABLED_SESSION, FAILURE_WINDOW_ENV, FailureHistory, exception_stack, save_crash_checkpoint,
    save_unknown_popup_evidence,
)
from auto_game_unified.core.recognition_trace import CONTENT_PIXELS, recognition_snapshot, note_frame
from auto_game_unified.core.image_io import imwrite as write_image
from auto_game_unified.core.logging_service import (
    DEFAULT_LOG_BACKUPS, DEFAULT_LOG_BYTES, LogLevel, LogWriter, format_log_line,
)
from auto_game_unified.core.vision_session import VisionTracker


class CaptureGuard(Protocol):
    def __call__(
        self, runtime: "Runtime", screen: np.ndarray
    ) -> tuple[np.ndarray, bool]: ...


class ResourceExhausted(RuntimeError):
    """资源/次数不够导致的**正常业务退出**（退出码 2）。

    这条通道的语义是「还能干，但没本钱了」：不是故障、不留失败诊断，
    但也不能装作跑满了 —— 所以单独给一个退出码，通知里一眼能看出来。

    ``stop_label`` 是写进运行日志``停止=``后面的文案，各路线按自己缺的那样东西命名。
    **故意不给一个笼统的默认值**：日志的价值就在于能一眼看出到底缺了什么，
    写「资源耗尽」等于没写。子类只覆盖这一个类属性。

    ``natural_end`` 是给每日汇总的**可信业务事实**：这次退出是「内容/次数已到底」
    的自然终点，还是「本钱不够、目标还差一部分」。默认 False（资源限制），只有
    确实代表自然终点的子类才改成 True —— 汇总只把自然终点显示为「完成」。
    """

    stop_label = "资源耗尽"
    natural_end = False


class StaminaExhausted(ResourceExhausted):
    """Raised when stamina refills are used up; the run stops cleanly."""

    stop_label = "生命之叶耗尽"


class EquipmentBagFull(ResourceExhausted):
    """装备背包已满：游戏弹窗明确说「请整理或扩充装备背包后再重试」。

    它不是故障 —— 背包满了本来就不能继续做，所以走资源耗尽通道（退出码 2），
    与「没门票」「红叶不足」同一档。由全局弹窗守卫识别、点掉弹窗后在
    ``Runtime.blocking_popup`` 留一条标记，主循环读到就按这条异常收工。
    """

    stop_label = "装备背包已满"


class ManualStop(RuntimeError):
    """Raised before the next action when the user presses the stop hotkey."""


class PurchaseReceiptUnclear(RuntimeError):
    """购买或其他资源操作已发出，业务结果仍未确认。

    本路线结束并保留证据；编排登记待确认，后续任务须通过段间大厅检查。
    退出码按运行失败处理，不将未知写为成功。
    """


class SceneEvidenceUnconfirmed(RuntimeError):
    """当前页面证据不足，停止后续输入并保留现场。"""


class ShopScanUnconfirmed(SceneEvidenceUnconfirmed):
    """商店扫描缺少完成证据，结束路线并保留商店现场。"""


def _safe_label(label: str) -> str:
    """将路径分隔符替换为下划线，使多目标标签只作为文件名使用。

    防止标签被解释为子目录而导致诊断落盘失败，掩盖原始故障。
    """
    return label.replace("/", "_").replace("\\", "_")


PORTRAIT_PIXELS = "community_portrait_px"


@dataclass(frozen=True, slots=True)
class PortraitCapture:
    """Explicit channel marker returned by the bound portrait capture callback."""

    pixels: np.ndarray


@dataclass(frozen=True, slots=True)
class PortraitInput:
    is_portrait: Callable[[], bool]
    click: Callable[[tuple[int, int]], None]
    swipe: Callable[[tuple[int, int], tuple[int, int], int], None]


class Runtime:
    """One coordinate system for capture, clicks, dry-run logging and diagnostics."""

    confirmed_units_sink: Callable[[int], None] | None = None
    elapsed_units_sink: Callable[[int], None] | None = None

    def __init__(
        self,
        capture: Callable[[], np.ndarray],
        click: Callable[[tuple[int, int]], None],
        *,
        swipe: Callable[
            [tuple[int, int], tuple[int, int], int], None
        ]
        | None = None,
        wake: Callable[[tuple[int, int]], None] | None = None,
        back: Callable[[], None] | None = None,
        dry_run: bool = False,
        diagnostic_dir: Path | None = None,
        log_path: Path | None = None,
        emit: Callable[[str], None] | None = None,
        stop_requested: Callable[[], bool] | None = None,
        input_channel_probe: Callable[[], None] | None = None,
        diagnostic_limit: int = 30,
        max_log_bytes: int = DEFAULT_LOG_BYTES,
        log_backups: int = DEFAULT_LOG_BACKUPS,
        monotonic: Callable[[], float] = default_monotonic,
        raw_landscape_capture: bool = False,
        landscape_input_is_content: bool = False,
    ) -> None:
        self._capture: Callable[[], np.ndarray | PortraitCapture] = capture
        self.raw_landscape_capture = raw_landscape_capture
        # Callback coordinates are independent of the capture format.
        self._landscape_input_is_content = landscape_input_is_content
        self._click = click
        self._swipe = swipe
        self._wake = wake
        self._back = back
        self.dry_run = dry_run
        self.diagnostic_dir = diagnostic_dir
        self.failure_history = FailureHistory() if diagnostic_dir is not None else None
        self.log_path = log_path
        self._log_writer = LogWriter()
        self._emit = emit or (lambda message: print(message, flush=True))
        self._stop_requested = stop_requested
        self._input_channel_probe = input_channel_probe
        self._operation_basis: Callable[[np.ndarray | None], None] | None = None
        self._basis_frame: np.ndarray | None = None
        self._last_screen: np.ndarray | None = None
        self._capture_returned_at: float | None = None
        self._capture_elapsed: float | None = None
        self._last_screen_space: str | None = None
        self._input_capture_space: str | None = None
        self._portrait_input: PortraitInput | None = None
        self.vision_tracker: VisionTracker | None = None
        # 全局弹窗守卫认出「这条弹窗意味着不能再继续」时写下的一句话。
        # 主循环读到它就把这一轮按 ``ResourceExhausted`` 正常收工。
        # 空串 = 没有阻断。
        self.blocking_popup: str = ""
        # 本次运行网络异常提示的重试操作次数，不参与验收或重试决策。
        self.network_popup_clicks: int = 0
        # 「本轮已经发出开战动作、正在等这一局的确认」窗口。
        # 只有窗口内全局守卫才允许点「战斗开始」确认的「不再显示」——那颗按钮
        # **点下去就是提交开战**，不属于任何路线的业务上下文。窗口由 Runner 在
        # 移交战斗监督的那一小段里置位，见 ``note_battle_entry_committed``。
        self.battle_entry_committed: bool = False
        # 「战斗开始」确认的提交记录按**本次开战操作**保存。由
        # ``note_battle_entry_committed(True)`` 的开窗沿重置 —— 不依赖守卫恰好采到
        # 「授权关闭」那一帧（上一局关、下一局开之间可能一帧都没有）。
        self.battle_confirm_submitted: bool = False
        self.battle_confirm_submitted_at: float = 0.0
        self.diagnostic_limit = diagnostic_limit
        self.max_log_bytes = max_log_bytes
        self.log_backups = log_backups
        self._monotonic = monotonic
        self._paused_seconds = 0.0
        self._capture_guard: CaptureGuard | None = None
        self._unknown_popup_finder: Callable[[np.ndarray], tuple[int, int] | None] | None = None
        # 停止请求可能来自 **边沿**（P 键按一次）也可能是 **电平**（桌面界面的
        # stop.signal 文件一旦写出就一直在）。日志和诊断图只在第一次报一次，
        # 否则一次停止会按轮询频率刷屏、每秒写一张 1.4MB 的截图。
        self._stop_reported = False
        self._snapshot_kind: str | None = None
        self._checkpoint_at: float | None = None
        self._current_frame_identity: tuple[tuple[int, ...], str, bytes, int] | None = None

    def capture(self) -> np.ndarray:
        screen = self.capture_unguarded()
        if self._capture_guard is None or self._input_capture_space == PORTRAIT_PIXELS:
            return screen
        original = screen
        started = self._monotonic()
        try:
            with capture_part("runtime_guard"):
                screen, paused = self._capture_guard(self, screen)
            if self.raw_landscape_capture:
                self._require_original_landscape(screen)
                if self._input_capture_space != CONTENT_PIXELS:
                    raise SceneEvidenceUnconfirmed("横屏弹窗复查期间取图通道发生变化，未允许后续输入")
        except BaseException:
            self._input_capture_space = None
            self._capture_returned_at = None
            self._capture_elapsed = None
            raise
        # Do not credit elapsed time from another image or during popup handling.
        if paused or screen is not original or screen is not self._last_screen:
            self._capture_returned_at = None
            self._capture_elapsed = None
        if self.vision_tracker is not None:
            self.vision_tracker.note_capture(screen, self.network_popup_clicks)
        self._last_screen = screen
        if paused:
            self._paused_seconds += self._monotonic() - started
        return screen

    def capture_unguarded(self) -> np.ndarray:
        self._capture_returned_at = None
        self._capture_elapsed = None
        self._stop_if_requested()
        self._input_capture_space = None
        started_at = self.now()
        with capture_part("callback"):
            captured = self._capture()
        returned_at = self.now()
        image_space = None
        if isinstance(captured, PortraitCapture):
            if not self.raw_landscape_capture or self._portrait_input is None:
                raise SceneEvidenceUnconfirmed("未装配原图竖屏通道，未接受截图")
            screen = captured.pixels
            try:
                frame_geometry.require_portrait_frame(screen)
            except ValueError as error:
                raise SceneEvidenceUnconfirmed("原图竖屏通道收到不兼容画面，未允许后续输入") from error
            image_space = PORTRAIT_PIXELS
        else:
            screen = captured
            if self.raw_landscape_capture:
                self._require_original_landscape(screen)
                image_space = CONTENT_PIXELS
        note_frame(screen)
        if self.vision_tracker is not None:
            self.vision_tracker.note_capture(screen, self.network_popup_clicks)
        if self.failure_history is not None:
            self.failure_history.observe(
                screen, image_coordinate_space=image_space,
            )
        self._last_screen = screen
        self._last_screen_space = self._input_capture_space = image_space
        self._capture_returned_at = returned_at
        self._capture_elapsed = returned_at - started_at
        return screen

    def capture_returned_at(self, screen: np.ndarray) -> float | None:
        """计时专用：当前已确认画面的取图结束时点，供商店抵扣轮询间隔。"""
        return self._capture_returned_at if screen is self._last_screen else None

    def capture_elapsed(self, screen: np.ndarray) -> float | None:
        """Timing only: elapsed time of the capture callback that produced this image.

        Popup handling or a replaced image clears it, so callers never credit time
        spent outside the one capture that produced the current frame.
        """
        return self._capture_elapsed if screen is self._last_screen else None

    @staticmethod
    def _require_original_landscape(screen: np.ndarray) -> None:
        try:
            frame_geometry.require_render_frame(screen)
        except ValueError as error:
            raise SceneEvidenceUnconfirmed("原图取图通道收到不兼容画面，停止后续输入") from error

    def bind_portrait_input(self, channel: PortraitInput) -> None:
        if not self.raw_landscape_capture or self._portrait_input is not None:
            raise ValueError("original portrait input requires an unbound original-frame runtime")
        self._portrait_input = channel
        self._input_capture_space = None

    def is_registered_portrait_frame(self, screen: np.ndarray) -> bool:
        return screen is self._last_screen and self._last_screen_space == PORTRAIT_PIXELS

    def _select_portrait_input(self, *points: tuple[int, int]) -> PortraitInput | None:
        channel = self._portrait_input
        if channel is None:
            return None
        captured = self._input_capture_space
        if captured is None:
            raise SceneEvidenceUnconfirmed("尚未取得本次通道有效画面，未发送坐标输入")
        try:
            portrait_now = channel.is_portrait()
        except ManualStop:
            self._input_capture_space = None
            raise
        except Exception as error:
            self._input_capture_space = None
            raise SceneEvidenceUnconfirmed("无法确认设备方向，未发送坐标输入") from error
        if portrait_now is not (captured == PORTRAIT_PIXELS):
            self._input_capture_space = None
            raise SceneEvidenceUnconfirmed("设备方向已变化，旧画面不能用于坐标输入")
        if not portrait_now:
            return None
        width, height = frame_geometry.PORTRAIT_SIZE
        if any(not (0 <= x < width and 0 <= y < height) for x, y in points):
            raise SceneEvidenceUnconfirmed("坐标超出竖屏原图，未发送输入")
        return channel

    def last_frame(self) -> np.ndarray | None:
        """最近一次**成功**取到的画面；还没取过就是 ``None``。

        ⚠️ 只读访问器，**不触发取图**。给「取图本身失败、但要留下最后可用证据」的
        路径用 —— 那种时候再调 ``capture()``（或 ``save_diagnostic(..., screen=None)``，
        它内部就是 ``self.capture()``）只会再失败一次，把真正的错因盖掉。
        """
        return self._last_screen

    def set_capture_guard(self, guard: CaptureGuard) -> None:
        self._capture_guard = guard

    def note_blocking_popup(self, label: str) -> None:
        """记下「这条弹窗出现后不能继续」的事实，由主循环转成正常收工。"""
        self.blocking_popup = label

    def set_unknown_popup_finder(self, finder: Callable[[np.ndarray], tuple[int, int] | None]) -> None:
        """Install a separate read-only capability; capture never invokes it."""
        self._unknown_popup_finder = finder

    def find_unknown_popup(self, screen: np.ndarray) -> tuple[int, int] | None:
        # The route must identify UNKNOWN first; accept only the actual current frame.
        if (self.dry_run or self._unknown_popup_finder is None or screen is not self._last_screen
                or self._input_capture_space == PORTRAIT_PIXELS):
            return None
        return self._unknown_popup_finder(screen)

    def note_battle_entry_committed(self, committed: bool) -> None:
        """进出「已承诺开战」窗口：本轮已经发出开战动作、正在等这一局的开战确认。

        ⚠️ 这个窗口是全局守卫点「战斗开始」确认的**唯一**许可。那颗「不再显示」
        点下去就等于提交开战，所以成就领取、倒计时巡检这类不开打的路线即使画面上
        残留着这层确认，也不许碰它（否则会替用户白打一场）。

        提交记录在**开窗沿**重置：上一局关、下一局开之间可能一帧都没抓到，
        不能靠守卫看见「授权关闭」那一帧来判断是新的一局。
        """
        committed = bool(committed)
        if committed and not self.battle_entry_committed:
            self.battle_confirm_submitted = False
            self.battle_confirm_submitted_at = 0.0
        self.battle_entry_committed = committed

    def note_network_popup(self) -> None:
        """记录网络异常提示的重试操作次数。"""
        self.network_popup_clicks += 1

    def network_popup_note(self) -> str:
        """补充本次网络提示处理记录，不替代失败原因。"""
        if self.network_popup_clicks <= 0:
            return ""
        return f"；本次处理网络异常提示 {self.network_popup_clicks} 次"

    def consume_blocking_popup(self) -> str:
        """取一次就清空：一条路线的阻断不该传染给下一条。"""
        label = self.blocking_popup
        self.blocking_popup = ""
        return label

    def elapsed_clock(self) -> float:
        """不扣除弹窗与网络恢复等待的单调时钟，用于用户指定的运行时长。"""
        return self._monotonic()

    def now(self) -> float:
        return self._monotonic() - self._paused_seconds

    def _input_point(
        self, point: tuple[int, int], content_pixels: bool, operation: str,
    ) -> tuple[int, int]:
        """Project only unmigrated landscape actions. Portrait owns its own coordinates."""
        if type(content_pixels) is not bool:
            raise ValueError("坐标来源必须明确")
        if content_pixels:
            if not self._landscape_input_is_content or self._input_capture_space != CONTENT_PIXELS:
                raise SceneEvidenceUnconfirmed("当前通道不接受横屏原图坐标")
            if not frame_geometry.is_content_point(point):
                raise SceneEvidenceUnconfirmed(f"拒绝在游戏内容外{operation}：{point}")
            return point
        if self.dry_run or self._input_capture_space == PORTRAIT_PIXELS or not self._landscape_input_is_content:
            return point
        physical = frame_geometry.to_render_point(point)
        if physical is None:
            raise SceneEvidenceUnconfirmed(f"拒绝在游戏内容外{operation}：{point}")
        return physical

    def _record_operation(
        self, kind: str, action: str, parameters: dict[str, object], *, content_pixels: bool = False,
    ) -> None:
        self._capture_returned_at = None
        self._capture_elapsed = None
        if self.failure_history is not None:
            try:
                space = None
                if self.raw_landscape_capture and kind in {"click", "swipe"}:
                    space = self._input_capture_space if content_pixels else "legacy_canvas_px"
                    if self._input_capture_space == PORTRAIT_PIXELS:
                        space = PORTRAIT_PIXELS
                self.failure_history.record_operation(kind, action, parameters, point_coordinate_space=space)
            except Exception as error:
                self._emit(f"操作证据留存失败：{error}")

    def click(self, point: tuple[int, int], action: str, *, content_pixels: bool = False) -> None:
        self._stop_if_requested()
        channel = None if self.dry_run else self._select_portrait_input(point)
        target = self._input_point(point, content_pixels, "点击")
        prefix = "空跑 " if self.dry_run else ""
        self.log(f"{prefix}发起点击 动作={action} 坐标={point}")
        if not self.dry_run:
            self._record_operation("click", action, {"point": point}, content_pixels=content_pixels)
            self._stop_if_requested()
            if channel is not None:
                channel.click(point)
            elif action == "wake-campfire-ui" and self._wake is not None:
                self._wake(target)
            else:
                self._click(target)

    def ensure_input_channel(self) -> None:
        """检查模拟器输入通道；未配置探针时直接返回。

        导航连续点击无效时复查通道，区分输入断开和游戏未响应。
        干跑不配置探针，不操作 adb 服务。
        """
        if self._input_channel_probe is None:
            return
        self._input_channel_probe()

    def swipe(
        self,
        start: tuple[int, int],
        end: tuple[int, int],
        duration_ms: int,
        action: str,
        *,
        content_pixels: bool = False,
    ) -> None:
        self._stop_if_requested()
        channel = None if self.dry_run else self._select_portrait_input(start, end)
        first = self._input_point(start, content_pixels, "滑动")
        last = self._input_point(end, content_pixels, "滑动")
        prefix = "空跑 " if self.dry_run else ""
        self.log(
            f"{prefix}发起滑动 动作={action} 起点={start} 终点={end} "
            f"时长={duration_ms}ms"
        )
        if self.dry_run:
            return
        dispatch = channel.swipe if channel is not None else self._swipe
        if dispatch is None:
            raise RuntimeError("未配置滑动动作")
        self._record_operation(
            "swipe", action, {"start": start, "end": end, "duration_ms": duration_ms},
            content_pixels=content_pixels,
        )
        self._stop_if_requested()
        dispatch(first, last, duration_ms)

    def back(self, action: str = "back") -> None:
        self._stop_if_requested()
        prefix = "空跑 " if self.dry_run else ""
        self.log(f"{prefix}发起返回操作 动作={action} 按键=ESC")
        if not self.dry_run:
            if self._back is None:
                raise RuntimeError("未配置返回键动作")
            self._record_operation("back", action, {"key": "ESC"})
            self._stop_if_requested()
            self._back()

    def set_operation_basis(self, callback: Callable[[np.ndarray | None], None] | None) -> None:
        self._operation_basis = callback

    def bind_operation_basis(self, screen: np.ndarray | None) -> np.ndarray | None:
        previous = self._basis_frame
        if self._operation_basis is not None:
            self._operation_basis(screen)
            self._basis_frame = screen
        return previous

    def check_landscape_input(self) -> None:
        """The platform may have captured pixels that a later page check rejected."""
        self._stop_if_requested()
        if self._input_capture_space != CONTENT_PIXELS:
            raise SceneEvidenceUnconfirmed("横屏截图未通过检查，须重新判页")

    def check_stop(self) -> None:
        """Expose the same stop/report mechanism to interruptible platform waits."""
        self._stop_if_requested()

    def _stop_if_requested(self) -> None:
        """有停止请求就抛 ``ManualStop``；**报告只做一次**。

        每次调用仍然照抛（停止请求是电平信号时必须一直生效，不能被漏掉一次就
        永远丢掉），但日志与 ``manual_stop`` 诊断图只在第一次落地 —— 报告重复的
        代价是刷屏加每秒一张全屏截图，而收益是零。
        """
        if not self._stop_reported and (self._stop_requested is None or not self._stop_requested()):
            return
        message = "收到停止请求，正在中断自动化"
        if not self._stop_reported:
            self._stop_reported = True
            try:
                self.log(message)
                if os.environ.get(FAILURE_WINDOW_ENV):
                    self.record_snapshot("stopped")
                elif self.diagnostic_dir is not None and self._last_screen is not None:
                    self.save_diagnostic("manual_stop", self._last_screen)
            except Exception as error:
                raise ManualStop(message) from error
        raise ManualStop(message)

    def log(self, message: str, *, level: LogLevel = LogLevel.INFO) -> None:
        line = format_log_line(message, level=level)
        self._emit(line)
        if self.log_path is not None:
            timestamp = line[:19]
            self._log_writer.write(
                self.log_path, line + "\n",
                max_bytes=self.max_log_bytes, backups=self.log_backups,
                on_failure=lambda error: self._emit(f"{timestamp} [WARNING] 运行日志写入失败 原因={error}"),
                on_recovery=lambda: self._emit(f"{timestamp} 运行日志写入恢复"),
            )

    def save_diagnostic(self, label: str, screen: np.ndarray | None = None) -> Path:
        if self.diagnostic_dir is None:
            raise RuntimeError("未配置诊断截图目录")
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        path = self.diagnostic_dir / f"{timestamp}_{_safe_label(label)}.png"
        screen = self.capture() if screen is None else screen
        if os.environ.get(FAILURE_WINDOW_ENV) and self.failure_history is not None:
            try:
                retained = self.failure_history.retain_image(f"samples/{path.name}", screen)
                if retained:
                    if screen is self._last_screen:
                        self.failure_history.evidence_frame = path
                    self.log(f"已缓存诊断证据 {path.name}")
                else:
                    self.log(f"诊断证据未缓存：超过缓存容量上限 {path.name}")
            except Exception as error:
                self._emit(f"诊断证据缓存失败：{error}")
            return path
        self.diagnostic_dir.mkdir(parents=True, exist_ok=True)
        self._write_image(path, screen)
        if self.failure_history is not None and screen is self._last_screen:
            self.failure_history.evidence_frame = path
        self._prune_diagnostics()
        self.log(f"已保存诊断 {path}")
        return path

    def retain_unknown_popup(self, context: str, screen: np.ndarray) -> bool:
        """Only admit a close after the exact current frame is in session ZIP."""
        session_file = os.environ.get(FAILURE_WINDOW_ENV)
        if (self.dry_run or not session_file or session_file == DISABLED_SESSION
                or screen is not self._last_screen):
            return False
        try:
            name = save_unknown_popup_evidence(Path(session_file), context, screen)
        except Exception as error:
            self.log(f"未知弹窗截图保存失败，未关闭 详情={error}")
            return False
        self.log(f"未知弹窗已保存截图 页面={context} 现场={name}")
        return True

    def record_failure(self, error: BaseException) -> None:
        if self.failure_history is None or self.diagnostic_dir is None:
            return
        try:
            self.failure_history.save(
                self.diagnostic_dir, f"{type(error).__name__}: {error}", self.log_path,
                stack=exception_stack(error), recognition=recognition_snapshot(),
            )
        except Exception as diagnostic_error:
            # Even when the disk is full the original route exception must survive.
            self._emit(f"故障截图留存失败：{diagnostic_error}")

    def record_snapshot(self, kind: str) -> None:
        """Keep the latest route completion/stop evidence without labeling it a fault."""
        if (not os.environ.get(FAILURE_WINDOW_ENV) or self.failure_history is None
                or self.diagnostic_dir is None or self._snapshot_kind == kind):
            return
        try:
            self.failure_history.save(
                self.diagnostic_dir, "", self.log_path,
                recognition=recognition_snapshot(), snapshot_kind=kind,
            )
            self._snapshot_kind = kind
        except Exception as error:
            self._emit(f"运行现场留存失败：{error}")

    def save_current_frame(self, screen: np.ndarray | None = None) -> Path:
        if self.diagnostic_dir is None:
            raise RuntimeError("未配置诊断截图目录")
        path = self.diagnostic_dir / "current.png"
        frame = self.capture() if screen is None else screen
        session_file = os.environ.get(FAILURE_WINDOW_ENV)
        if session_file == DISABLED_SESSION:
            return self.diagnostic_dir / "current_checkpoint.zip"
        if session_file:
            now = default_monotonic()
            if self._checkpoint_at is None or now - self._checkpoint_at >= 30:
                try:
                    save_crash_checkpoint(Path(session_file),
                                          self.diagnostic_dir.name.removeprefix("epic7_"), frame)
                except Exception as error:
                    self._emit(f"崩溃兜底现场留存失败：{error}")
                self._checkpoint_at = now
            return Path(session_file).with_name("current_checkpoint.zip")
        identity = (frame.shape, frame.dtype.str, sha256(frame.tobytes()).digest())
        previous = self._current_frame_identity
        try:
            self.diagnostic_dir.mkdir(parents=True, exist_ok=True)
            if previous is not None and previous[:3] == identity and path.is_file():
                if path.stat().st_mtime_ns == previous[3]:
                    path.touch()
                    self._current_frame_identity = (*identity, path.stat().st_mtime_ns)
                    return path
            self._write_image(path, frame)
            self._current_frame_identity = (*identity, path.stat().st_mtime_ns)
        except (OSError, RuntimeError, cv2.error) as error:
            self._current_frame_identity = None
            self._emit(f"崩溃兜底现场留存失败：{error}")
        return path

    def _write_image(self, path: Path, screen: np.ndarray) -> None:
        image = cv2.cvtColor(screen, cv2.COLOR_RGB2BGR)
        # ⚠️ 不走 ``cv2.imwrite``：Windows 版 OpenCV 用 ANSI 窄字符路径打开文件，
        # 路径含中文（``C:\Users\张三\AppData\Local\ArkyAssistant\…``、中文安装目录）
        # 时它**只返回 False、不抛错**，用户看到的就是「诊断截图保存失败」。
        # ``core/image_io.py`` 编成 PNG 字节后用 Python 的文件接口落盘，
        # 像素与原实现逐字节一致，失败仍返回 False ⇒ 下面的错误分支不用改。
        if not write_image(path, image):
            raise RuntimeError(f"诊断截图保存失败：{path}")

    def _prune_diagnostics(self) -> None:
        if self.diagnostic_dir is None or self.diagnostic_limit < 1:
            return
        paths = sorted(
            (path for path in self.diagnostic_dir.glob("*.png") if path.name != "current.png"),
            key=lambda path: (path.stat().st_mtime_ns, path.name),
        )
        for path in paths[: -self.diagnostic_limit]:
            path.unlink()
            evidence_directory = path.with_suffix("")
            if evidence_directory.is_symlink():
                evidence_directory.unlink()
            elif evidence_directory.is_dir():
                shutil.rmtree(evidence_directory)
