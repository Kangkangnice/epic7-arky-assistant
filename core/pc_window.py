"""Window capture and input for the Epic Seven PC client (GLFW/OpenGL).

The business layer uses the emulator's legacy 1982x1132 coordinate space.  The
real game content is 1920x1080 at x=0, y=52 inside that canvas; this backend
preserves those pixels without interpolation and translates clicks back to the
real client area.
"""

import ctypes
import ctypes.wintypes as wintypes
import os
from dataclasses import dataclass
from time import perf_counter, sleep
from typing import Callable

import numpy as np
import psutil
import pyautogui

from . import frame_geometry
from .content_target import (
    BoundContentFrame, ContentFrameSlot, ContentObservationPair, observe_content_pair,
)
from .environment_trace import ProbeError, note, tracing_environment
from .runtime import PurchaseReceiptUnclear, SceneEvidenceUnconfirmed
from .pc_client_rules import admitted_window, client_rule
from .pc_capture_gdi import GdiCapture, GdiCaptureError, is_invalid_rgb


RENDER_SIZE = frame_geometry.RENDER_SIZE
REFERENCE_SIZE = frame_geometry.REFERENCE_SIZE
LEGACY_TOP = frame_geometry.LEGACY_TOP
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_ELEVATION = 20
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_ABSOLUTE = 0x8000
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_GWL_STYLE = -16
_WS_CAPTION = 0x00C00000
_MONITOR_DEFAULTTONEAREST = 2
_RESIZE_CHECKS = 10
_RESIZE_CHECK_DELAY = 0.1
# 最小化还原用的两个 ShowWindow 档位（照 core/window.py 的口径）。
_SW_SHOWNOACTIVATE = 0x0004
_SW_RESTORE = 0x0009
# 后台抓帧采用有界指数退避：10 次尝试，间隔从 0.3 秒起，每次乘 1.5、封顶 2.5 秒。
# 九次等待合计约 13.7 秒（不含抓帧耗时）；覆盖短时重绘、加载及重连黑帧。
# 无有效帧不得继续识别或输入，尝试耗尽时抛错；不因抓帧失败抢占前台。
CAPTURE_ATTEMPTS = 10
CAPTURE_RETRY_DELAY = 0.3
# 退避倍率与单跳上限：只在这两个数上做文章，不要再去加 ``CAPTURE_ATTEMPTS``。
CAPTURE_BACKOFF_FACTOR = 1.5
CAPTURE_MAX_DELAY = 2.5
# 黑帧出现在「动作后正在换页」的窗口内时，按等待上报而不是按失败上报。
# 取值依据：打包版日志中失败集中在动作后 2～10 秒（41 次黑帧里 25 次落在此区间），
# 取 12 秒留余量；窗口外、无输入记录、以及非黑帧原因仍一律记「后台抓帧失败」。
TRANSITION_WINDOW_SECONDS = 12.0
# 置前同样有界重试（见 ``activate``）。
ACTIVATE_ATTEMPTS = 3
# 输入通道：foreground 使用 SetForegroundWindow + SendInput；background 使用
# SetCursorPos + WM_ACTIVATE + PostMessage。GLFW 读取真实系统光标，因此后台点击
# 同时需要定位系统光标和投递消息。键盘和拖拽使用前台系统输入，见各自方法；
# 后台通道不等于所有动作均不占用前台。
PC_INPUT_FOREGROUND = "foreground"
PC_INPUT_BACKGROUND = "background"
PC_INPUT_MODES = (PC_INPUT_FOREGROUND, PC_INPUT_BACKGROUND)
# 输入通道是**进程级能力**（这台机器能不能后台点），不是路线参数。走环境变量是为了
# 不把它塞进 ``_build_runtime`` → ``_run_mode`` → ``_build_daily_probe`` 这条链的
# 每个签名里；与 ``EPIC7_DATA_DIR`` 同一套做法（见 core/data_paths.py）。
PC_INPUT_ENV = "EPIC7_PC_INPUT_MODE"
_WM_ACTIVATE = 0x0006
_WA_ACTIVE = 0x0001
_WM_MOUSEMOVE = 0x0200
_WM_LBUTTONDOWN = 0x0201
_WM_LBUTTONUP = 0x0202
_MK_LBUTTON = 0x0001
# 后台点击抬起鼠标后、归还光标前留的稳定期。星穹铁道同样用 PostMessage 投递
# 点击，在 _up_mouse() 里设 _settle_until = now + .12 才还光标；抬起是异步投递，
# 立刻把光标搬走可能让这一次点击丢失。只用于需要还原光标的点击。
_CURSOR_RESTORE_DELAY = 0.12


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("monitor", wintypes.RECT),
        ("work_area", wintypes.RECT),
        ("flags", wintypes.DWORD),
    ]


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouse_data", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("extra", ctypes.c_size_t),
    ]


class _InputUnion(ctypes.Union):
    _fields_ = [("mouse", _MouseInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("data", _InputUnion)]


def _is_process_elevated(pid: int) -> bool:
    kernel32 = ctypes.windll.kernel32
    advapi32 = ctypes.windll.advapi32
    process = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not process:
        raise RuntimeError(f"无法检查进程 {pid} 的权限级别")
    token = wintypes.HANDLE()
    try:
        if not advapi32.OpenProcessToken(process, _TOKEN_QUERY, ctypes.byref(token)):
            raise RuntimeError(f"无法读取进程 {pid} 的权限令牌")
        try:
            elevated = wintypes.DWORD()
            returned = wintypes.DWORD()
            if not advapi32.GetTokenInformation(
                token,
                _TOKEN_ELEVATION,
                ctypes.byref(elevated),
                ctypes.sizeof(elevated),
                ctypes.byref(returned),
            ):
                raise RuntimeError(f"无法读取进程 {pid} 的提升状态")
            return bool(elevated.value)
        finally:
            kernel32.CloseHandle(token)
    finally:
        kernel32.CloseHandle(process)


@dataclass(frozen=True)
class WindowRect:
    left: int
    top: int
    width: int
    height: int


@dataclass(frozen=True)
class WindowCalibration:
    before: WindowRect
    after: WindowRect
    adjusted: bool


@dataclass(frozen=True, slots=True)
class _PcContentTarget:
    hwnd: int
    pid: int
    thread_id: int
    process_started_at: float
    rect: WindowRect


class Epic7PcWindow:
    """Capture and click the uniquely titled Epic Seven PC client window."""

    _TITLE = "第七史诗"
    _PROCESS_NAME = "epicseven.exe"
    # Sub-windows owned by the engine that must NOT be treated as the game canvas.
    _SUBWINDOW_MARKERS = ("_thread_", "GLFW message window", "GDI+ Window")

    def __init__(
        self,
        reference_size: tuple[int, int] = REFERENCE_SIZE,
        sleep_fn: Callable[[float], None] = sleep,
        event_sink: Callable[[str], None] | None = None,
    ) -> None:
        self._bound_content = ContentFrameSlot[_PcContentTarget]()
        self.reference_size = reference_size
        self._sleep = sleep_fn
        self._event_sink = event_sink
        self._gdi_capture: GdiCapture | None = None
        self._last_capture_reason = "UNKNOWN"
        # 最近一次输入的时刻（perf_counter 时域），只记时刻不记坐标/动作名。
        self._last_input_at: float | None = None
        self._capture_stop_check: Callable[[], None] | None = None
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        self._user32.MonitorFromWindow.restype = wintypes.HANDLE
        self._user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MonitorInfo)]
        self._user32.GetMonitorInfoW.restype = wintypes.BOOL
        # 默认后台点击；拖拽与 ESC 仍按各自的前台输入约束执行。
        self._input_mode: str = PC_INPUT_BACKGROUND
        # 后台动作结束后光标停在哪个屏幕坐标；None = 还没发过后台动作。
        # 用来判断「用户是不是动过鼠标」，见 _background_cursor_begin()。
        self._cursor_anchor: tuple[int, int] | None = None

    def set_event_sink(self, sink: Callable[[str], None] | None) -> None:
        self._event_sink = sink

    def _emit(self, message: str) -> None:
        if self._event_sink is not None:
            self._event_sink(message)

    def set_capture_stop_check(self, check: Callable[[], None]) -> None:
        """Use the Runtime's existing stop/report path while waiting for a frame."""
        self._capture_stop_check = check

    def _check_capture_stop(self) -> None:
        if self._capture_stop_check is not None:
            self._capture_stop_check()

    def _wait_capture_retry(self, delay: float) -> None:
        if self._capture_stop_check is None:
            self._sleep(delay)
            return
        # Sleep in short cancellable slices; do not consume the stop hotkey
        # without propagating Runtime's ManualStop exception.
        remaining = delay
        while remaining > 1e-9:
            self._check_capture_stop()
            step = min(remaining, 0.05)
            self._sleep(step)
            remaining -= step
        self._check_capture_stop()

    # ---- 输入通道 ---------------------------------------------------------

    @property
    def input_mode(self) -> str:
        return self._input_mode

    def set_input_mode(self, mode: str) -> None:
        """切换输入通道。未知取值直接报错，不静默退回前台。"""
        if mode not in PC_INPUT_MODES:
            raise ValueError(
                f"未知的 PC 输入通道: {mode!r}（可用: {', '.join(PC_INPUT_MODES)}）"
            )
        self._input_mode = mode
        self._emit(f"模式=PC输入 通道={mode}")

    # ---- window discovery -------------------------------------------------

    def _all_windows(self):
        owner = self._user32
        results = []

        @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        def enum_cb(hwnd, _lparam):
            if not owner.IsWindowVisible(hwnd):
                return True
            length = owner.GetWindowTextLengthW(hwnd)
            title = ""
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                owner.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value
            pid = ctypes.c_ulong()
            owner.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            try:
                name = psutil.Process(pid.value).name().lower()
            except Exception:
                name = ""
            results.append((hwnd, title, name))
            return True

        owner.EnumWindows(enum_cb, 0)
        return results

    def _find_window(self):
        matches = []
        candidate_count = 0
        for hwnd, title, name in self._all_windows():
            rule = client_rule(name)
            allowed = admitted_window(name, title)
            if rule is not None or title == self._TITLE:
                candidate_count += 1
                note("pc_window_candidate", candidate=candidate_count, process=name, title=title[:120] if rule else self._TITLE,
                     client=rule.key if rule else "unknown",
                     process_matches=rule is not None, title_matches=allowed,
                     identity_admitted=allowed)
                if tracing_environment():
                    self._observe_candidate_geometry(hwnd, candidate_count)
            if not allowed or any(marker in title for marker in self._SUBWINDOW_MARKERS):
                continue
            matches.append(hwnd)
        note("pc_window_match_count", count=len(matches), candidate_count=candidate_count)
        if len(matches) != 1:
            code = "ENV-GAME-003" if matches else "ENV-PC-002" if candidate_count else "ENV-PC-001"
            raise ProbeError(
                f"应恰好找到一个 Epic Seven PC 窗口，实际找到 {len(matches)} 个", code,
            )
        return matches[0]

    def _observe_candidate_geometry(self, hwnd, candidate: int) -> None:
        """Record only window properties, without changing or capturing the candidate."""
        try:
            rect = wintypes.RECT()
            has_rect = bool(self._user32.GetClientRect(hwnd, ctypes.byref(rect)))
            buf = ctypes.create_unicode_buffer(256)
            has_class = bool(self._user32.GetClassNameW(hwnd, buf, len(buf)))
            note("pc_window_properties", candidate=candidate, window_class=buf.value if has_class else None,
                 width=rect.right - rect.left if has_rect else None,
                 height=rect.bottom - rect.top if has_rect else None,
                 minimized=bool(self._user32.IsIconic(hwnd)),
                 maximized=bool(self._user32.IsZoomed(hwnd)))
        except Exception as error:
            note("pc_window_properties_unavailable", candidate=candidate, exception_type=type(error).__name__)

    # ---- geometry ---------------------------------------------------------

    def _rect(self, hwnd=None, *, require_projection: bool = False) -> WindowRect:
        """Return the window's *client* area (game canvas only, no title bar).

        The emulator backend captures the Android render area without any OS chrome;
        we must match that convention so templates line up pixel-for-pixel.
        """
        if hwnd is None:
            hwnd = self._find_window()
        client = wintypes.RECT()
        if not self._user32.GetClientRect(hwnd, ctypes.byref(client)):
            if require_projection:
                raise SceneEvidenceUnconfirmed("无法读取原 PC 窗口客户区")
            raise RuntimeError("无法读取 Epic Seven PC 窗口客户区")
        point = wintypes.POINT(client.left, client.top)
        projected = self._user32.ClientToScreen(hwnd, ctypes.byref(point))
        if require_projection and not projected:
            raise SceneEvidenceUnconfirmed("无法换算原 PC 窗口客户区的屏幕原点")
        return WindowRect(
            point.x,
            point.y,
            client.right - client.left,
            client.bottom - client.top,
        )

    def _outer_rect(self, hwnd) -> WindowRect:
        rect = wintypes.RECT()
        if not self._user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise RuntimeError("无法读取 Epic Seven PC 窗口外框")
        return WindowRect(
            rect.left,
            rect.top,
            rect.right - rect.left,
            rect.bottom - rect.top,
        )

    def activate(self):
        # Windows 前台授权可能失败；有界重试耗尽才报错。
        hwnd = self._find_window()
        self._ensure_windowed(hwnd)
        if self._user32.GetForegroundWindow() == hwnd:
            return hwnd
        for attempt in range(1, ACTIVATE_ATTEMPTS + 1):
            self._user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            self._nudge_foreground_permission()
            self._user32.SetForegroundWindow(hwnd)
            for _ in range(10):
                if self._user32.GetForegroundWindow() == hwnd:
                    return hwnd
                sleep(0.05)
            if attempt < ACTIVATE_ATTEMPTS:
                self._emit(
                    f"模式=PC输入 事件=窗口未置前 第={attempt}/{ACTIVATE_ATTEMPTS}次 "
                    "动作=稍后重试"
                )
                self._sleep(0.3)
        raise RuntimeError("PC 游戏窗口未能置前，已拒绝截图或输入")

    def _nudge_foreground_permission(self) -> None:
        """发送一次单独 ALT 按下和抬起，尝试取得 Windows 前台授权。

        后续仍须验证 SetForegroundWindow 的结果；不把授权尝试当成成功。
        """
        try:
            self._user32.keybd_event(0x12, 0, 0, 0)  # ALT down
            self._user32.keybd_event(0x12, 0, 2, 0)  # ALT up
        except Exception:
            # 授权辅助失败时仍由后续置前及校验决定结果。
            pass

    def _restore_if_minimized(self, hwnd) -> None:
        """发现最小化时有界还原；先不抢焦点，必要时再 SW_RESTORE。

        遮挡不等于无画面：BitBlt 遮挡/未遮挡实测 std 62.2/63.7。
        最小化可能失去有效客户区；其他抓帧失败仍由 capture 处理。
        """
        if not self._user32.IsIconic(hwnd):
            return
        self._emit("模式=PC窗口 事件=已最小化 动作=自动还原")
        for flags in (_SW_SHOWNOACTIVATE, _SW_RESTORE):
            self._user32.ShowWindow(hwnd, flags)
            for _ in range(20):
                if not self._user32.IsIconic(hwnd):
                    return
                self._sleep(0.05)
        raise RuntimeError("PC 游戏窗口处于最小化状态，且自动还原未生效")

    def _ensure_windowed(self, hwnd) -> None:
        style = self._user32.GetWindowLongW(wintypes.HWND(hwnd), _GWL_STYLE)
        if style & _WS_CAPTION == _WS_CAPTION:
            return
        outer = self._outer_rect(hwnd)
        monitor = self._user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
        info = _MonitorInfo(size=ctypes.sizeof(_MonitorInfo))
        if not monitor or not self._user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            raise RuntimeError(
                f"无法确认 PC 游戏窗口所在的显示器：Win32错误码={ctypes.get_last_error()}"
            )
        bounds = info.monitor
        if (
            outer.left <= bounds.left
            and outer.top <= bounds.top
            and outer.left + outer.width >= bounds.right
            and outer.top + outer.height >= bounds.bottom
        ):
            raise RuntimeError(
                f"PC 游戏处于全屏模式：窗口={outer.width}x{outer.height}、"
                f"显示器={bounds.right - bounds.left}x{bounds.bottom - bounds.top}。"
                "关闭游戏内全屏后可使用窗口模式运行"
            )

    def _validated_rect(self, hwnd) -> WindowRect:
        # 所有抓帧与输入都会经过这里 ⇒ 还原只写一处就够。
        self._restore_if_minimized(hwnd)
        self._ensure_windowed(hwnd)
        rect = self._rect(hwnd)
        if rect.width <= 0 or rect.height <= 0:
            raise RuntimeError(f"PC 游戏窗口客户区无效：{rect.width}x{rect.height}")
        if (rect.width, rect.height) != RENDER_SIZE:
            raise RuntimeError(
                f"PC 游戏窗口客户区尺寸为 {rect.width}x{rect.height}；"
                f"预期 {RENDER_SIZE[0]}x{RENDER_SIZE[1]}，已拒绝截图或输入"
            )
        return rect

    def _ensure_input_allowed(self, hwnd) -> None:
        pid = ctypes.c_ulong()
        if not self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
            raise RuntimeError("无法读取 PC 游戏窗口的进程标识")
        if _is_process_elevated(pid.value) and not _is_process_elevated(os.getpid()):
            raise ProbeError(
                "PC 客户端以管理员权限运行，而当前自动化未提升权限；"
                "Windows 会拦截键鼠输入。需以相同权限级别重新启动两者。", "ENV-PC-003"
            )

    def ensure_render_size(self) -> WindowCalibration:
        hwnd = self._find_window()
        self._ensure_input_allowed(hwnd)
        self._restore_if_minimized(hwnd)
        self._ensure_windowed(hwnd)
        if self._user32.IsZoomed(hwnd):
            self._user32.ShowWindow(hwnd, _SW_SHOWNOACTIVATE)
            for _ in range(_RESIZE_CHECKS):
                if not self._user32.IsZoomed(hwnd):
                    break
                self._sleep(_RESIZE_CHECK_DELAY)
            else:
                raise RuntimeError("PC 游戏窗口调整失败：无法从最大化还原到普通窗口")
            self._ensure_windowed(hwnd)
        before = self._rect(hwnd)
        if (before.width, before.height) == RENDER_SIZE:
            return WindowCalibration(before, before, False)

        after = before
        original_outer = outer = self._outer_rect(hwnd)
        flags = _SWP_NOZORDER | _SWP_NOACTIVATE
        previous_target = None
        failure = None
        # 切回窗口时边框可能在第一次调整后才稳定。刷新测量后最多修正一次。
        for _ in range(2):
            target = (
                RENDER_SIZE[0] + outer.width - after.width,
                RENDER_SIZE[1] + outer.height - after.height,
            )
            if target == previous_target:
                break
            previous_target = target
            if not self._user32.SetWindowPos(hwnd, 0, outer.left, outer.top, *target, flags):
                failure = (
                    f"PC 游戏窗口调整失败：当前={after.width}x{after.height} "
                    f"目标={RENDER_SIZE[0]}x{RENDER_SIZE[1]} "
                    f"外框请求={target[0]}x{target[1]} Win32错误码={ctypes.get_last_error()}"
                )
                break

            for _ in range(_RESIZE_CHECKS):
                self._sleep(_RESIZE_CHECK_DELAY)
                after = self._rect(hwnd)
                if (after.width, after.height) == RENDER_SIZE:
                    self._ensure_windowed(hwnd)
                    return WindowCalibration(before, after, True)
            self._ensure_windowed(hwnd)
            outer = self._outer_rect(hwnd)
        if failure is None:
            failure = (
                f"PC 游戏窗口调整未生效：调整前={before.width}x{before.height} "
                f"目标={RENDER_SIZE[0]}x{RENDER_SIZE[1]} "
                f"调整后实际仍为 {after.width}x{after.height} "
                f"最终外框={outer.width}x{outer.height}"
            )
        if outer != original_outer:
            self._ensure_windowed(hwnd)
            if self._user32.SetWindowPos(
                hwnd, 0, original_outer.left, original_outer.top,
                original_outer.width, original_outer.height, flags,
            ):
                failure += "。已请求恢复调整前的窗口大小和位置"
            else:
                failure += f"。恢复原窗口失败：Win32错误码={ctypes.get_last_error()}"
        raise RuntimeError(failure)

    # ---- capture / input --------------------------------------------------

    @staticmethod
    def _legacy_canvas(render: np.ndarray) -> np.ndarray:
        if render.shape[:2] != (RENDER_SIZE[1], RENDER_SIZE[0]):
            raise RuntimeError(
                f"PC 游戏截图尺寸异常：{render.shape[1]}x{render.shape[0]}；"
                f"预期 {RENDER_SIZE[0]}x{RENDER_SIZE[1]}"
            )
        return frame_geometry.embed_render_frame(render)

    def capture(self) -> np.ndarray:
        """Capture the compatibility canvas used by normal route execution."""
        self._bound_content.clear()
        return self._capture_frame(legacy=True)

    def capture_content(self) -> np.ndarray:
        """Capture raw game RGB without changing the legacy input coordinate contract."""
        self._bound_content.clear()
        return self._capture_frame(legacy=False)

    def _content_owner(self, hwnd: int) -> tuple[int, int, float]:
        if not self._user32.IsWindow(hwnd):
            raise SceneEvidenceUnconfirmed("原 PC 客户区窗口不可用")
        pid = ctypes.c_ulong()
        thread_id = self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not thread_id or not pid.value:
            raise SceneEvidenceUnconfirmed("无法确认原 PC 客户区所属进程")
        try:
            # A recycled PID must not authorize a newly launched game.
            process_started_at = psutil.Process(pid.value).create_time()
        except (psutil.Error, OSError) as error:
            raise SceneEvidenceUnconfirmed("无法确认原 PC 游戏进程身份") from error
        return pid.value, int(thread_id), process_started_at

    def _content_target(self, hwnd: int) -> _PcContentTarget:
        if self._user32.IsIconic(hwnd):
            raise SceneEvidenceUnconfirmed("原 PC 客户区窗口已最小化")
        owner = self._content_owner(hwnd)
        rect = self._rect(hwnd, require_projection=True)
        if (rect.width, rect.height) != RENDER_SIZE:
            raise SceneEvidenceUnconfirmed("原 PC 客户区尺寸已变化")
        return _PcContentTarget(hwnd, *owner, rect)

    def _assert_content_target(self, target: _PcContentTarget) -> None:
        self._check_capture_stop()
        if self._content_target(target.hwnd) != target:
            raise SceneEvidenceUnconfirmed("原 PC 客户区位置或进程已变化")

    def capture_bound_content(self) -> BoundContentFrame:
        """Read raw pixels and bind them to the one HWND used for capture."""
        self._bound_content.clear()
        frame, target, started = self._read_bound_content()
        return self._bound_content.capture(frame, target, started)

    def capture_matching_content_pair(self) -> ContentObservationPair:
        """Observe two samples of the same HWND without arming an input."""
        self._bound_content.clear()
        return observe_content_pair(self._read_bound_content)

    def click_content_after_review(
        self, review: Callable[[np.ndarray, np.ndarray], tuple[int, int] | None],
    ) -> Callable[[], ContentObservationPair]:
        """Send once, then offer one read-only arrival pair on the dispatch target."""
        return self._bound_content.click_after_review(
            self._read_bound_content, review, self.click_bound_content,
        )

    def _read_bound_content(self) -> tuple[np.ndarray, _PcContentTarget, float]:
        self._check_capture_stop()
        target = self._content_target(self._find_window())
        started = perf_counter()
        frame = self._capture_frame(legacy=False, target=target)
        return frame, target, started

    def click_bound_content(self, frame: BoundContentFrame, point: tuple[int, int]) -> None:
        """Use HWND-directed click messages only, and never select another window."""
        target, started = self._bound_content.claim(frame)
        self._require_content(point, "点击")
        if self._input_mode != PC_INPUT_BACKGROUND:
            raise SceneEvidenceUnconfirmed("未配置支持窗口身份的内容点击通道")

        def ensure_same_target() -> None:
            self._bound_content.check_age(started)
            self._assert_content_target(target)

        ensure_same_target()
        self._background_click(
            point, content_coordinates=True, target=target, check_target=ensure_same_target,
        )

    def _capture_frame(
        self, *, legacy: bool, target: _PcContentTarget | None = None,
    ) -> np.ndarray:
        # 重绘、加载或接口异常可使本帧无效；有界重试，耗尽后安全停止。
        self._check_capture_stop()
        hwnd = self._find_window() if target is None else target.hwnd
        delay = CAPTURE_RETRY_DELAY
        started = perf_counter()
        # 整轮只按这一次采样判定：同一次黑屏里退避等待会把时间推过窗口，
        # 若每条重试现算距离，前半段会报「等待」、后半段又翻回「失败」，
        # 一次转场出现两种文案。接口故障不看这个距离，仍逐条报失败。
        since_input = (
            started - self._last_input_at
            if self._last_input_at is not None
            else None
        )
        for attempt in range(1, CAPTURE_ATTEMPTS + 1):
            self._check_capture_stop()
            if target is None:
                self._validated_rect(hwnd)
            else:
                self._assert_content_target(target)
            self._last_capture_reason = "UNKNOWN"
            frame = self._capture_client_bitblt(hwnd)
            note("pc_capture_attempt", attempt=attempt, channel="GDI",
                 result="frame" if frame is not None else self._last_capture_reason)
            self._check_capture_stop()
            if frame is not None:
                if target is not None:
                    self._assert_content_target(target)
                if legacy:
                    result = self._legacy_canvas(frame)
                else:
                    frame_geometry.require_render_frame(frame)
                    result = frame
                if attempt > 1:
                    self._emit(
                        f"模式=PC截图 事件=抓帧恢复 第={attempt}/{CAPTURE_ATTEMPTS}次 "
                        f"总耗时={perf_counter() - started:.3f}秒"
                    )
                return result
            if attempt < CAPTURE_ATTEMPTS:
                reason = self._last_capture_reason
                if (
                    reason == "BLACK_OR_INVALID_FRAME"
                    and since_input is not None
                    and since_input <= TRANSITION_WINDOW_SECONDS
                ):
                    self._emit(
                        f"模式=PC截图 事件=未取得有效画面，等待重试 第={attempt}/{CAPTURE_ATTEMPTS}次 "
                        f"原因={reason} 距上次动作={since_input:.1f}秒 "
                        f"动作=稍后重试 等待={delay:.2f}秒"
                    )
                else:
                    self._emit(
                        f"模式=PC截图 事件=后台抓帧失败 第={attempt}/{CAPTURE_ATTEMPTS}次 "
                        f"原因={reason} 动作=稍后重试 等待={delay:.2f}秒"
                    )
                self._wait_capture_retry(delay)
                # 指数退避降低长时间无有效帧时的重复取图频率。
                delay = min(delay * CAPTURE_BACKOFF_FACTOR, CAPTURE_MAX_DELAY)
        raise RuntimeError(
            "PC 后台截图失败：连续取不到画面，为避免抢占前台已安全停止。"
            f"共尝试 {CAPTURE_ATTEMPTS} 次；最后原因={self._last_capture_reason}；"
            "可核查项：窗口是否被最小化、游戏是否正在加载或重新连接"
        )

    def _capture_client_bitblt(self, hwnd) -> np.ndarray | None:
        """Capture the client surface through a synchronized, owned DIB section."""
        if self._gdi_capture is None:
            self._gdi_capture = GdiCapture(self._user32)
        try:
            frame = self._gdi_capture.capture(hwnd, *RENDER_SIZE)
        except GdiCaptureError as error:
            self._last_capture_reason = error.reason
            if error.cleanup_failed:
                # Retrying failed resource cleanup can accumulate leaked handles.
                raise RuntimeError(f"PC 后台截图失败：资源清理异常；{error.reason}") from error
            return None
        # 保留全 RGB 标准差阈值和临界值复核，避免分配全图 float64。
        if is_invalid_rgb(frame):
            self._last_capture_reason = "BLACK_OR_INVALID_FRAME"
            return None
        return frame

    def swipe(
        self,
        start: tuple[int, int],
        end: tuple[int, int],
        duration_ms: int,
    ) -> None:
        """使用 SendInput 执行前台拖拽；画布坐标转换为客户区及桌面坐标。

        客户端的 Raw Input 不接受仅投递窗口消息的拖拽。
        对照标定：后台拖拽商品行未移位，替代消息方案的区域差 0.319；
        前台连续五次有效滚动，区域差 30~33。
        任何输入通道均须前台执行拖拽，结束后尝试还原原前台。
        """
        self._bound_content.clear()
        self._swipe(start, end, duration_ms)

    def _require_content(self, point: tuple[int, int], action: str) -> None:
        if not frame_geometry.is_content_point(point):
            raise RuntimeError(f"拒绝在 PC 游戏渲染区外{action}：{point}")

    def swipe_content(
        self, start: tuple[int, int], end: tuple[int, int], duration_ms: int,
    ) -> None:
        """Swipe between raw client pixels using the existing foreground channel."""
        self._bound_content.clear()
        self._require_content(start, "滑动")
        self._require_content(end, "滑动")
        if type(duration_ms) is not int or duration_ms <= 0:
            raise ValueError("滑动时长必须为正整数")
        self._check_capture_stop()
        self._swipe(start, end, duration_ms, content_coordinates=True)

    def _swipe(
        self, start: tuple[int, int], end: tuple[int, int], duration_ms: int, *,
        content_coordinates: bool = False,
    ) -> None:
        previous_foreground = self._user32.GetForegroundWindow()
        hwnd = None
        succeeded = False
        try:
            hwnd = self.activate()
            self._ensure_input_allowed(hwnd)
            rect = self._validated_rect(hwnd)
            points = []
            for point in (start, end):
                render_point = point if content_coordinates else frame_geometry.to_render_point(point)
                if render_point is None:
                    raise RuntimeError(f"拒绝在 PC 游戏渲染区外滑动：{point}")
                points.append(
                    (rect.left + render_point[0], rect.top + render_point[1])
                )
            if content_coordinates:
                self._check_capture_stop()
            self._last_input_at = perf_counter()
            if content_coordinates:
                self._send_swipe(points[0], points[1], duration_ms, check_stop=self._check_capture_stop)
            else:
                self._send_swipe(points[0], points[1], duration_ms)
            succeeded = True
        finally:
            # 滑动结束后尝试还原原前台，减少连续手势占用用户窗口。
            restored = self._restore_foreground(previous_foreground, hwnd)
            self._emit(
                f"模式=PC输入 类型=滑动 原前台={previous_foreground} "
                f"游戏窗口={hwnd if hwnd is not None else '未知'} "
                f"前置={'成功' if hwnd is not None else '失败'} "
                f"结果={'成功' if succeeded else '失败'} "
                f"{'客户区' if content_coordinates else ''}起点={start} 终点={end} 时长={duration_ms}ms "
                f"前台已还原={'是' if restored else '否'}"
            )

    def _send_swipe(
        self,
        start: tuple[int, int],
        end: tuple[int, int],
        duration_ms: int,
        *,
        check_stop: Callable[[], None] | None = None,
    ) -> None:
        """按下 → 分步移动 → 抬起。步数与间隔照 ``duration_ms`` 均分（约 16ms 一步）。"""
        desktop_width = self._user32.GetSystemMetrics(0)
        desktop_height = self._user32.GetSystemMetrics(1)
        total = max(int(duration_ms), 16)
        steps = max(int(total / 16), 2)
        delay = total / steps / 1000.0

        def absolute(point: tuple[int, int]) -> _MouseInput:
            x, y = point
            return _MouseInput(
                round(x * 65535 / (desktop_width - 1)),
                round(y * 65535 / (desktop_height - 1)),
                0,
                _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE,
                0,
                0,
            )

        if check_stop is not None:
            check_stop()
        self._send_mouse_input(absolute(start))
        if check_stop is not None:
            check_stop()
        self._send_mouse_input(_MouseInput(0, 0, 0, _MOUSEEVENTF_LEFTDOWN, 0, 0))
        try:
            for step in range(1, steps + 1):
                if check_stop is not None:
                    check_stop()
                ratio = step / steps
                point = (
                    round(start[0] + (end[0] - start[0]) * ratio),
                    round(start[1] + (end[1] - start[1]) * ratio),
                )
                self._send_mouse_input(absolute(point))
                self._sleep(delay)
        finally:
            self._send_mouse_input(_MouseInput(0, 0, 0, _MOUSEEVENTF_LEFTUP, 0, 0))

    def click(self, point: tuple[int, int]) -> None:
        self._bound_content.clear()
        if self._input_mode == PC_INPUT_BACKGROUND:
            self._background_click(point)
            return
        self._foreground_click(point)

    def click_content(self, point: tuple[int, int]) -> None:
        """Click a raw client pixel through the configured input channel."""
        self._bound_content.clear()
        self._require_content(point, "点击")
        self._check_capture_stop()
        if self._input_mode == PC_INPUT_BACKGROUND:
            self._background_click(point, content_coordinates=True)
        else:
            self._foreground_click(point, content_coordinates=True)

    def _foreground_click(
        self, point: tuple[int, int], *, content_coordinates: bool = False,
    ) -> None:
        # 前台点击不主动还原原窗口；抓帧本身不要求置前。
        previous_foreground = self._user32.GetForegroundWindow()
        hwnd = None
        succeeded = False
        try:
            hwnd = self.activate()
            self._ensure_input_allowed(hwnd)
            rect = self._validated_rect(hwnd)
            render_point = point if content_coordinates else frame_geometry.to_render_point(point)
            if render_point is None:
                raise RuntimeError(f"拒绝在 PC 游戏渲染区外点击：{point}")
            screen_point = (rect.left + render_point[0], rect.top + render_point[1])
            if content_coordinates:
                self._check_capture_stop()
            self._last_input_at = perf_counter()
            if content_coordinates:
                self._send_click(screen_point, check_stop=self._check_capture_stop)
            else:
                self._send_click(screen_point)
            succeeded = True
        finally:
            self._emit(
                f"模式=PC输入 类型=点击 原前台={previous_foreground} "
                f"游戏窗口={hwnd if hwnd is not None else '未知'} "
                f"前置={'成功' if hwnd is not None else '失败'} "
                f"结果={'成功' if succeeded else '失败'} "
                "保持在前台=是"
            )

    def _restore_foreground(self, previous_hwnd, game_hwnd) -> bool:
        if not previous_hwnd or previous_hwnd == game_hwnd:
            return True
        try:
            if not self._user32.IsWindow(previous_hwnd):
                return False
            if not self._user32.SetForegroundWindow(previous_hwnd):
                return False
            for _ in range(10):
                if self._user32.GetForegroundWindow() == previous_hwnd:
                    return True
                self._sleep(0.05)
        except Exception:
            return False
        return False

    def _background_cursor_begin(self) -> tuple[int, int] | None:
        """后台点击前保存需要还原的用户光标位置。

        仅在当前光标与上次助手锚点不同时保存，避免密集点击来回跳动。
        """
        current = wintypes.POINT()
        if not self._user32.GetCursorPos(ctypes.byref(current)):
            raise RuntimeError("PC 后台点击无法读取光标位置")
        now = (current.x, current.y)
        if self._cursor_anchor is None or now != self._cursor_anchor:
            return now
        return None

    def _background_cursor_end(
        self, restore_to: tuple[int, int] | None, last_point: tuple[int, int]
    ) -> bool:
        if restore_to is not None:
            if not self._user32.SetCursorPos(restore_to[0], restore_to[1]):
                self._cursor_anchor = None
                return False
            self._cursor_anchor = restore_to
        else:
            self._cursor_anchor = last_point
        return True

    def _background_click(
        self, point: tuple[int, int], *, content_coordinates: bool = False,
        target: _PcContentTarget | None = None, check_target: Callable[[], None] | None = None,
    ) -> None:
        """后台点击：SetCursorPos + WM_ACTIVATE + PostMessage。

        三段各管一件事：SetCursorPos 让 GLFW 读到目标位置、
        WM_ACTIVATE 骗出激活态、PostMessage 送移动/按下/抬起。
        坐标走客户区口径（0..1920 × 0..1080），不抢系统前台。
        """
        hwnd = self._find_window() if target is None else target.hwnd
        self._ensure_input_allowed(hwnd)
        rect = self._validated_rect(hwnd) if target is None else target.rect
        render_point = point if content_coordinates else frame_geometry.to_render_point(point)
        if render_point is None:
            raise RuntimeError(f"拒绝在 PC 游戏渲染区外点击：{point}")
        render_x, render_y = render_point

        screen_point = (rect.left + render_x, rect.top + render_y)
        lparam = (render_y << 16) | (render_x & 0xFFFF)
        if content_coordinates:
            self._check_capture_stop()
        self._last_input_at = perf_counter()
        previous_foreground = self._user32.GetForegroundWindow()
        restore_to = self._background_cursor_begin()
        succeeded = False
        if check_target is not None:
            check_target()
        try:
            if not self._user32.SetCursorPos(screen_point[0], screen_point[1]):
                raise RuntimeError("PC 后台点击定位失败")
            self._sleep(0.02)
            if check_target is not None:
                check_target()
            self._user32.SendMessageW(hwnd, _WM_ACTIVATE, _WA_ACTIVE, 0)
            self._sleep(0.01)
            if check_target is not None:
                check_target()
            if not self._user32.PostMessageW(hwnd, _WM_MOUSEMOVE, 0, lparam):
                raise RuntimeError("PC 后台点击移动消息发送失败")
            self._sleep(0.01)
            self._check_capture_stop()
            if check_target is not None:
                check_target()
            if not self._user32.PostMessageW(hwnd, _WM_LBUTTONDOWN, _MK_LBUTTON, lparam):
                raise RuntimeError("PC 后台点击按下消息发送失败")
            try:
                self._sleep(0.08)
            finally:
                if target is not None:
                    # Stop/age/position changes don't prevent release to its
                    # original owner. A destroyed/recycled HWND must not get it.
                    try:
                        same_owner = self._content_owner(hwnd) == (
                            target.pid, target.thread_id, target.process_started_at,
                        )
                    except SceneEvidenceUnconfirmed:
                        same_owner = False
                    if not same_owner:
                        raise PurchaseReceiptUnclear("原 PC 窗口已失效，点击结果待确认")
                released = self._user32.PostMessageW(hwnd, _WM_LBUTTONUP, 0, lparam)
            if not released:
                raise PurchaseReceiptUnclear("PC 后台点击已按下，抬起消息发送失败，需核对游戏状态")
            succeeded = True
        finally:
            # 抬起是 PostMessage 异步投递的：游戏可能还没处理，光标就被搬回去了。
            # 只在消息确实发出、且这次需要还原光标时等一小段（见常量注释）。
            if succeeded and restore_to is not None:
                self._sleep(_CURSOR_RESTORE_DELAY)
            restored = self._background_cursor_end(restore_to, screen_point)
            restore_status = ("是" if restored else "失败") if restore_to is not None else "否(用户未动鼠标)"
            self._emit(
                f"模式=PC输入 类型=后台点击 {'内容' if content_coordinates else '画布'}={point} "
                f"客户区=({render_x},{render_y}) 屏幕={screen_point} "
                f"游戏窗口={hwnd} 原前台={previous_foreground} "
                f"结果={'成功' if succeeded else '失败'} "
                f"光标已还原={restore_status}"
            )

    def _send_click(
        self, point: tuple[int, int], *, check_stop: Callable[[], None] | None = None,
    ) -> None:
        """用 SendInput 注入 PC 点击，避免 mouse_event 在高 DPI 客户端错位。"""
        desktop_width = self._user32.GetSystemMetrics(0)
        desktop_height = self._user32.GetSystemMetrics(1)
        x, y = point
        move = _MouseInput(
            round(x * 65535 / (desktop_width - 1)),
            round(y * 65535 / (desktop_height - 1)),
            0,
            _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE,
            0,
            0,
        )
        down = _MouseInput(0, 0, 0, _MOUSEEVENTF_LEFTDOWN, 0, 0)
        up = _MouseInput(0, 0, 0, _MOUSEEVENTF_LEFTUP, 0, 0)
        if check_stop is not None:
            check_stop()
        self._send_mouse_input(move)
        if check_stop is not None:
            check_stop()
        self._send_mouse_input(down)
        try:
            self._sleep(0.08)
        finally:
            self._send_mouse_input(up)

    def _send_mouse_input(self, mouse: _MouseInput) -> None:
        inputs = (_Input * 1)(_Input(0, _InputUnion(mouse=mouse)))
        if self._user32.SendInput(1, inputs, ctypes.sizeof(_Input)) != 1:
            raise ctypes.WinError(ctypes.get_last_error())

    def wake(self, point: tuple[int, int]) -> None:
        # PC client has no separate idle layer; a normal click dispatches through
        # the desktop mouse stack the same way.
        self._last_input_at = perf_counter()
        self.click(point)

    def wake_content(self, point: tuple[int, int]) -> None:
        self.click_content(point)

    def back(self) -> None:
        self._bound_content.clear()
        # 与 ``click`` 同口径：返回键点完**不把焦点还回去**，避免窗口来回闪。
        if self._input_mode == PC_INPUT_BACKGROUND:
            # Esc 走键盘，而键盘没有后台方案（游戏读 Raw Input）。这里**不静默降级**：
            # 明说「本次改走前台」，日志里能看见，用户才知道这一下会抢焦点。
            self._emit(
                "模式=PC输入 类型=返回 说明=后台通道不支持 Esc，本次自动改走前台"
            )
        previous_foreground = self._user32.GetForegroundWindow()
        hwnd = None
        succeeded = False
        try:
            hwnd = self.activate()
            self._ensure_input_allowed(hwnd)
            self._last_input_at = perf_counter()
            pyautogui.press("esc")
            succeeded = True
        finally:
            self._emit(
                f"模式=PC输入 类型=返回 原前台={previous_foreground} "
                f"游戏窗口={hwnd if hwnd is not None else '未知'} "
                f"前置={'成功' if hwnd is not None else '失败'} "
                f"结果={'成功' if succeeded else '失败'} "
                "保持在前台=是"
            )
