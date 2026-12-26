"""Window capture and input for the Epic Seven PC client (GLFW/OpenGL).

Task captures and inputs share native 1920x1080 client pixels. Only the
legacy click and swipe entry points translate historical coordinates.
"""

import ctypes
import ctypes.wintypes as wintypes
import os
import platform
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
import weakref
from dataclasses import dataclass, replace
from time import perf_counter, sleep
from typing import Callable
from uuid import uuid4

import numpy as np
import psutil
import pyautogui
from PIL import ImageGrab

from . import frame_geometry
from .content_target import (
    BoundContentFrame, ContentFrameSlot, ContentObservationPair, observe_content_pair,
)
from .capture_timing import capture_part
from .pc_capture_wgc import WgcCaptureError, WgcSession, WgcStartupError, client_rgb
from .environment_trace import ProbeError, note, tracing_environment
from .runtime import PurchaseReceiptUnclear, SceneEvidenceUnconfirmed
from .pc_client_rules import CHINESE_WINDOW_TITLES, admitted_window, client_rule
from .pc_capture_gdi import GdiCapture, GdiCaptureError, is_invalid_rgb


from .pc_window_fit import (
    Binding, Placement, Recovery, Rect as WindowRect, WindowState, can_convert_window,
    remove_decorations, stable_geometry,
)
from .pc_window_recovery import WindowApproval, WindowSession, current_session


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
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79
_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010
_SWP_NOCOPYBITS = 0x0100
_GWL_EXSTYLE = -20
_WS_EX_CLICK_THROUGH_LAYER = 0x00080000 | 0x00000020
_GW_HWNDPREV = 3
_GWL_STYLE = -16
_WS_CAPTION = 0x00C00000
_WS_MAXIMIZE = 0x01000000
_WS_MINIMIZE = 0x20000000
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_FRAMECHANGED = 0x0020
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
# 后台仅向目标窗口投递消息；前台使用系统输入。
PC_INPUT_FOREGROUND = "foreground"
PC_INPUT_BACKGROUND = "background"
PC_INPUT_MODES = (PC_INPUT_FOREGROUND, PC_INPUT_BACKGROUND)
# 输入通道是**进程级能力**（这台机器能不能后台点），不是路线参数。走环境变量是为了
# 不把它塞进 ``_build_runtime`` → ``_run_mode`` → ``_build_daily_probe`` 这条链的
# 每个签名里；与 ``EPIC7_DATA_DIR`` 同一套做法（见 core/data_paths.py）。
PC_INPUT_ENV = "EPIC7_PC_INPUT_MODE"
_WM_MOUSEMOVE = 0x0200
_WM_LBUTTONDOWN = 0x0201
_WM_LBUTTONUP = 0x0202
_MK_LBUTTON = 0x0001


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("monitor", wintypes.RECT),
        ("work_area", wintypes.RECT),
        ("flags", wintypes.DWORD),
    ]


class _MonitorInfoEx(ctypes.Structure):
    _fields_ = [("base", _MonitorInfo), ("device", wintypes.WCHAR * 32)]


class _WindowPlacement(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.UINT), ("flags", wintypes.UINT), ("show", wintypes.UINT),
        ("minimum", wintypes.POINT), ("maximum", wintypes.POINT), ("normal", wintypes.RECT),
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


def _shell_fullscreen_running() -> bool:
    if platform.system() != "Windows":
        return False
    state = ctypes.c_int(0)
    try:
        hr = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    except (AttributeError, OSError):
        return False
    return hr == 0 and state.value in (2, 3, 4)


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
    managed_borderless: bool
    session: WgcSession | None
    desktop: WindowRect | None


class Epic7PcWindow:
    """Capture and click the uniquely titled Epic Seven PC client window."""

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
        self._wgc: WgcSession | None = None
        self._wgc_cleanup: weakref.finalize | None = None
        self._last_capture_reason = "UNKNOWN"
        # 最近一次输入的时刻（perf_counter 时域），只记时刻不记坐标/动作名。
        self._last_input_at: float | None = None
        self._capture_stop_check: Callable[[], None] | None = None
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        self._user32.MonitorFromWindow.restype = wintypes.HANDLE
        self._user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MonitorInfo)]
        self._user32.GetMonitorInfoW.restype = wintypes.BOOL
        self._user32.SetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.HANDLE]
        self._user32.GetPropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
        self._user32.GetPropW.restype = wintypes.HANDLE
        self._user32.RemovePropW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
        self._user32.RemovePropW.restype = wintypes.HANDLE
        self._user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        self._user32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
        ]
        self._user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        self._user32.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(_WindowPlacement)]
        self._user32.SetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(_WindowPlacement)]
        self._new_fit = False
        self._pending_binding: Binding | None = None
        self._task_approval: WindowApproval | None = None
        self._managed_target_lost = False
        self._input_mode = PC_INPUT_BACKGROUND
        self._discovered_owner: tuple[int, int, int, float] | None = None

    def set_event_sink(self, sink: Callable[[str], None] | None) -> None:
        self._event_sink = sink

    def _emit(self, message: str) -> None:
        if self._event_sink is not None:
            self._event_sink(message)

    def bind_task_input(self, check_stop: Callable[[], None]) -> None:
        self._bound_content.bind_task(check_stop)

    def bind_operation_basis(self, frame: np.ndarray | None) -> None:
        bound = getattr(self, "_bound_content", None)
        if bound is not None:
            bound.expect_source(frame)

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
        if self._input_mode != mode:
            self._bound_content.clear()
            self.close()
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

    def discover_target(self) -> None:
        """Find and pin one eligible PC window without restoring, resizing or capturing it."""
        hwnd = self._find_window()
        self._discovered_owner = (hwnd, *self._content_owner(hwnd))

    def _find_window(self):
        matches = []
        candidate_count = 0
        for hwnd, title, name in self._all_windows():
            rule = client_rule(name)
            allowed = admitted_window(name, title)
            if rule is not None or title in CHINESE_WINDOW_TITLES:
                candidate_count += 1
                note("pc_window_candidate", candidate=candidate_count, process=name, title=title[:120],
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
            if getattr(self, "_task_approval", None) is not None:
                self._managed_target_lost = True
            code = "ENV-GAME-003" if matches else "ENV-PC-002" if candidate_count else "ENV-PC-001"
            raise ProbeError(
                f"应恰好找到一个 Epic Seven PC 窗口，实际找到 {len(matches)} 个", code,
            )
        approval = getattr(self, "_task_approval", None)
        if approval is not None and matches[0] != approval.binding.hwnd:
            self._managed_target_lost = True
            raise SceneEvidenceUnconfirmed("当前任务的 PC 游戏窗口已变化，须重新检测环境")
        discovered = getattr(self, "_discovered_owner", None)
        if discovered is not None and (matches[0], *self._content_owner(matches[0])) != discovered:
            raise ProbeError("已发现的 PC 游戏窗口已变化，请重新检测环境。", "ENV-GAME-002")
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
        if self._input_mode == PC_INPUT_BACKGROUND:
            raise SceneEvidenceUnconfirmed("后台模式禁止激活游戏窗口")
        hwnd = self._find_window()
        self._check_display_mode(hwnd)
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
        """发现最小化时有界还原：先不抢前台，必要时再 SW_RESTORE。"""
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

    @contextmanager
    def _physical_pixels(self) -> Iterator[None]:
        dpi = self._user32.SetThreadDpiAwarenessContext
        dpi.argtypes = [ctypes.c_void_p]
        dpi.restype = ctypes.c_void_p
        previous = dpi(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
        if not previous:
            raise RuntimeError("无法确认 PC 窗口的物理像素")
        try:
            yield
        finally:
            dpi(previous)

    def _style(self, hwnd: int, index: int) -> int:
        ctypes.set_last_error(0)
        value = self._user32.GetWindowLongW(wintypes.HWND(hwnd), index)
        if value == 0 and ctypes.get_last_error():
            raise RuntimeError(f"无法读取 PC 窗口样式：Win32错误码={ctypes.get_last_error()}")
        return int(value) & 0xFFFFFFFF

    def _binding(self, hwnd: int) -> Binding:
        pid, thread, started = self._content_owner(hwnd)
        try:
            rule = client_rule(psutil.Process(pid).name())
        except psutil.Error as error:
            raise RuntimeError("无法确认 PC 游戏客户端身份") from error
        if rule is None:
            raise RuntimeError("PC 游戏客户端已变化")
        monitor = self._user32.MonitorFromWindow(hwnd, _MONITOR_DEFAULTTONEAREST)
        info = _MonitorInfoEx()
        info.base.size = ctypes.sizeof(_MonitorInfoEx)
        if not monitor or not self._user32.GetMonitorInfoW(monitor, ctypes.byref(info.base)):
            raise RuntimeError("无法确认 PC 游戏窗口所在的显示器")
        r = info.base.monitor
        return Binding(hwnd, pid, thread, started, rule.key,
                       WindowRect(r.left, r.top, r.right - r.left, r.bottom - r.top), info.device)

    def _geometry(self, hwnd: int, monitor: WindowRect) -> WindowState:
        return WindowState(self._style(hwnd, _GWL_STYLE), self._style(hwnd, _GWL_EXSTYLE),
                           self._outer_rect(hwnd), self._rect(hwnd, require_projection=True), monitor)

    def _placement(self, hwnd: int) -> Placement:
        value = _WindowPlacement(length=ctypes.sizeof(_WindowPlacement))
        if not self._user32.GetWindowPlacement(hwnd, ctypes.byref(value)):
            raise RuntimeError(f"无法记录 PC 游戏窗口位置：Win32错误码={ctypes.get_last_error()}")
        lo, hi, r = value.minimum, value.maximum, value.normal
        return Placement(value.flags, value.show, (lo.x, lo.y), (hi.x, hi.y),
                         (r.left, r.top, r.right, r.bottom))

    def _change_style(self, hwnd: int, index: int, style: int) -> None:
        if self._style(hwnd, index) == style:
            return
        ctypes.set_last_error(0)
        old = self._user32.SetWindowLongW(hwnd, index, ctypes.c_long(style))
        if not old and ctypes.get_last_error():
            raise RuntimeError(f"PC 游戏窗口调整失败：修改边框被拒绝，Win32错误码={ctypes.get_last_error()}")
        if self._style(hwnd, index) != style:
            raise RuntimeError("PC 游戏窗口调整失败：未读回所请求的样式")

    def _owned(self, record: Recovery) -> bool:
        hwnd = record.binding.hwnd
        return bool(self._user32.IsWindow(hwnd) and self._user32.GetPropW(hwnd, record.marker))

    def _clear_record(self, session: WindowSession, record: Recovery) -> None:
        if self._owned(record):
            if not self._user32.RemovePropW(record.binding.hwnd, record.marker):
                raise RuntimeError("无法清除 PC 窗口接管标记")
        session.clear()

    def can_restore_fitted_window(self) -> bool:
        """Whether this desktop session holds a fitted borderless window to restore."""
        if _shell_fullscreen_running():
            return False
        session = current_session()
        if session is None or not session.owns_window:
            return False
        record = session.read()
        if record is None or record.fitted_style is None:
            return False
        hwnd = record.binding.hwnd
        return bool(
            self._user32.IsWindow(hwnd) and self._user32.GetPropW(hwnd, record.marker)
        )

    def restore_desktop_window(self) -> None:
        """Revoke access and restore only the original, still-marked game window."""
        if _shell_fullscreen_running():
            raise RuntimeError(
                "PC 游戏处于游戏内全屏模式，未恢复窗口边框：请在游戏设置 → 分辨率 → 将「全屏」设为关后重试"
            )
        session = current_session()
        if session is None or not session.owns_window:
            return
        record = session.read()
        if record is None:
            return
        if not self._owned(record):
            session.clear()
            return
        hwnd = record.binding.hwnd
        with self._physical_pixels():
            if self._binding(hwnd) != record.binding:
                raise RuntimeError("游戏窗口或显示器已变化，未覆盖当前窗口设置")
            self._ensure_input_allowed(hwnd)
            style, exstyle = self._style(hwnd, _GWL_STYLE), self._style(hwnd, _GWL_EXSTYLE)
            dynamic = _WS_MAXIMIZE | _WS_MINIMIZE
            styles = {s & ~dynamic for s in (record.style, record.fitted_style) if s is not None}
            if style & ~dynamic not in styles or exstyle not in {record.exstyle, record.fitted_exstyle}:
                raise RuntimeError("游戏窗口样式已被修改，未覆盖当前窗口设置")
            if record.phase == "ready":
                if style & _WS_CAPTION == _WS_CAPTION:
                    # The game has restored window decorations since takeover; keep the user's placement.
                    self._clear_record(session, record)
                    return
                if not self._user32.IsIconic(hwnd) and self._outer_rect(hwnd) != record.binding.monitor:
                    raise RuntimeError("游戏窗口位置或尺寸已被修改，未覆盖当前窗口设置")
            session.write(replace(record, phase="restore"))
            self._change_style(hwnd, _GWL_STYLE, (record.style & ~dynamic) | (style & dynamic))
            self._change_style(hwnd, _GWL_EXSTYLE, record.exstyle)
            if not self._user32.SetWindowPos(
                hwnd, 0, 0, 0, 0, 0,
                _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_NOSIZE | _SWP_NOMOVE | _SWP_FRAMECHANGED,
            ):
                raise RuntimeError(f"PC 窗口边框恢复失败：Win32错误码={ctypes.get_last_error()}")
            p = record.placement
            placement = _WindowPlacement(
                ctypes.sizeof(_WindowPlacement), p.flags, p.show,
                wintypes.POINT(*p.minimized), wintypes.POINT(*p.maximized), wintypes.RECT(*p.normal),
            )
            if not self._user32.SetWindowPlacement(hwnd, ctypes.byref(placement)):
                raise RuntimeError(f"PC 窗口位置恢复失败：Win32错误码={ctypes.get_last_error()}")
            for _ in range(_RESIZE_CHECKS):
                if (self._owned(record) and self._binding(hwnd) == record.binding
                        and self._style(hwnd, _GWL_STYLE) & _WS_CAPTION == _WS_CAPTION):
                    self._clear_record(session, record)
                    return
                self._sleep(_RESIZE_CHECK_DELAY)
            raise RuntimeError("PC 游戏窗口未能恢复带标题栏窗口化，已保留恢复记录")

    def prepare_desktop_probe(self, *, manual: bool) -> None:
        """Only an explicit desktop check may discard a retired window and take a new one."""
        session = current_session()
        if session is None or not session.owns_window:
            return
        if not manual:
            if session.approved is None:
                raise RuntimeError("PC 游戏窗口尚未授权，需要重新检测环境")
            self._task_approval = session.approved
            return
        self._task_approval = None
        self._pending_binding = None
        self._managed_target_lost = False
        session.approved = None
        record = session.read()
        if record is None:
            return
        hwnd = record.binding.hwnd
        if not self._owned(record):
            # The old HWND's property is gone; never restore a newly discovered HWND.
            session.clear()
            return
        with self._physical_pixels():
            pid, thread, started = self._content_owner(hwnd)
            if (pid, thread, started) != (
                record.binding.pid, record.binding.thread, record.binding.started,
            ):
                session.clear()
                return
            if self._style(hwnd, _GWL_STYLE) & _WS_CAPTION == _WS_CAPTION:
                # A fresh manual check starts from the visible windowed state, including after a partial restore.
                self._clear_record(session, record)
                return
        if record.owner != session.token or record.phase != "ready":
            self.restore_desktop_window()

    def _assert_task_binding(self, hwnd: int) -> Binding | None:
        approval = getattr(self, "_task_approval", None)
        binding = approval.binding if approval is not None else getattr(self, "_pending_binding", None)
        if binding is None:
            return None
        if getattr(self, "_managed_target_lost", False):
            raise SceneEvidenceUnconfirmed("当前任务的 PC 游戏窗口已变化，须重新检测环境")
        try:
            if hwnd != binding.hwnd:
                raise SceneEvidenceUnconfirmed("当前任务的 PC 游戏窗口已变化，须重新检测环境")
            with self._physical_pixels():
                current = self._binding(hwnd)
                if current != binding:
                    raise SceneEvidenceUnconfirmed("当前任务的 PC 游戏窗口已变化，须重新检测环境")
                return current
        except (RuntimeError, OSError):
            self._managed_target_lost = True
            raise

    def _check_display_mode(self, hwnd) -> WindowRect | None:
        """Return a verified managed client, never accept an external fullscreen window."""
        if _shell_fullscreen_running():
            raise RuntimeError(
                "PC 游戏处于游戏内全屏模式：请在游戏设置 → 分辨率 → 将「全屏」设为关"
                "（或按 Alt+Enter 切换）后重新检测环境"
            )
        session = current_session()
        record = session.read() if session is not None else None
        pinned = self._assert_task_binding(hwnd)
        approval = getattr(self, "_task_approval", None)
        if approval is not None and (record.marker if record is not None else None) != approval.marker:
            self._managed_target_lost = True
            raise SceneEvidenceUnconfirmed("当前任务的 PC 窗口授权已变化，须重新检测环境")
        if session is not None and not session.owns_window and (
            getattr(self, "_managed_target_lost", False) or not session.parent_alive()
        ):
            raise RuntimeError("PC 窗口会话已结束，已停止操作")
        if record is not None:
            if session is None or record.owner != session.token or record.phase == "restore":
                raise RuntimeError("PC 窗口恢复记录尚未处理，已停止操作")
            if record.phase == "ready" or (record.phase == "verify" and session.owns_window and self._new_fit):
                with self._physical_pixels():
                    binding = pinned or self._binding(hwnd)
                    geometry = self._geometry(hwnd, binding.monitor)
                    if (self._input_mode == PC_INPUT_BACKGROUND
                            and replace(record, phase="ready").accepts(
                                binding, geometry, marker_present=self._owned(record)
                            )):
                        return geometry.client
                if not session.owns_window or approval is not None:
                    self._managed_target_lost = True
                raise RuntimeError("PC 游戏显示模式或目标窗口已变化，已停止操作")
            if not session.owns_window or record.binding.hwnd != hwnd:
                raise RuntimeError("PC 游戏窗口调整尚未验证，已停止操作")
        style = self._user32.GetWindowLongW(wintypes.HWND(hwnd), _GWL_STYLE)
        if style & _WS_CAPTION == _WS_CAPTION:
            return None
        if approval is not None:
            self._managed_target_lost = True
        raise RuntimeError("PC 游戏处于全屏模式或窗口来源无法确认，切换为游戏窗口模式后可重新检测")

    def _convert_window(self, session: WindowSession, record: Recovery,
                        before: WindowRect, state: WindowState) -> WindowCalibration:
        hwnd = record.binding.hwnd
        name = ctypes.create_unicode_buffer(256)
        if (self._input_mode != PC_INPUT_BACKGROUND
                or not self._user32.GetClassNameW(hwnd, name, len(name)) or name.value != "GLFW30"):
            raise RuntimeError("当前 PC 客户端尚不支持自动去边框，未修改边框")
        if not self._owned(record) or self._binding(hwnd) != record.binding:
            raise RuntimeError("PC 游戏窗口身份或显示器已变化，未修改边框")
        style, exstyle = remove_decorations(state)
        record = replace(record, fitted_style=style, fitted_exstyle=exstyle)
        session.write(record)
        self._change_style(hwnd, _GWL_STYLE, style)
        self._change_style(hwnd, _GWL_EXSTYLE, exstyle)
        target = record.binding.monitor
        flags = _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_FRAMECHANGED | _SWP_NOCOPYBITS

        def observe() -> WindowState:
            self._check_capture_stop()
            if not self._owned(record) or self._binding(hwnd) != record.binding:
                raise RuntimeError("PC 游戏窗口身份或显示器已变化，已停止调整")
            return self._geometry(hwnd, target)

        def move(width: int, height: int) -> None:
            self._check_capture_stop()
            if not self._owned(record) or self._binding(hwnd) != record.binding:
                raise RuntimeError("PC 游戏窗口身份或显示器已变化，已停止调整")
            if not self._user32.SetWindowPos(hwnd, 0, target.left, target.top, width, height, flags):
                raise RuntimeError(f"PC 游戏窗口调整失败：Win32错误码={ctypes.get_last_error()}")

        def fit() -> WindowState | None:
            move(*target.size)
            return stable_geometry(
                observe, self._sleep,
                lambda g: g.outer == g.client == target and g.style == style and g.exstyle == exstyle,
                attempts=_RESIZE_CHECKS,
            )

        fitted = fit()
        if fitted is None:
            move(target.width * 5 // 6, target.height * 5 // 6)
            smaller = stable_geometry(
                observe, self._sleep,
                lambda g: target.covers(g.outer) and 0 < g.outer.width < target.width
                and 0 < g.outer.height < target.height and g.style == style and g.exstyle == exstyle,
                attempts=_RESIZE_CHECKS,
            )
            if smaller is not None:
                fitted = fit()
        if fitted is None:
            raise RuntimeError("PC 游戏窗口调整失败：无边框窗口未稳定达到 1920x1080")
        # Only the detecting desktop process may use this provisional geometry until its first screenshot passes.
        session.write(replace(record, phase="verify"))
        self._new_fit = True
        return WindowCalibration(before, fitted.client, True)

    def refresh_canvas(self) -> None:
        """Trigger one real size change on the fitted borderless window."""
        session = current_session()
        if session is None or not session.owns_window:
            return
        hwnd = self._find_window()
        self._assert_task_binding(hwnd)
        record = session.read()
        if record is None or record.phase != "verify" or not self._owned(record):
            raise RuntimeError("PC 窗口尚未进入校准验证，无法触发画布重绘")
        target = record.binding.monitor
        flags = _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_FRAMECHANGED | _SWP_NOCOPYBITS

        def move(width: int, height: int) -> None:
            self._check_capture_stop()
            if not self._owned(record) or self._binding(hwnd) != record.binding:
                raise RuntimeError("PC 游戏窗口身份或显示器已变化，已停止调整")
            if not self._user32.SetWindowPos(hwnd, 0, target.left, target.top, width, height, flags):
                raise RuntimeError(f"PC 游戏窗口重绘调整失败：Win32错误码={ctypes.get_last_error()}")

        with self._physical_pixels():
            move(target.width * 5 // 6, target.height * 5 // 6)
            self._sleep(0.2)
            move(*target.size)
            stable_geometry(
                lambda: self._geometry(hwnd, target), self._sleep,
                lambda g: g.outer == g.client == target and g.style == record.fitted_style
                and g.exstyle == record.fitted_exstyle,
                attempts=_RESIZE_CHECKS,
            )

    def _validated_rect(self, hwnd) -> WindowRect:
        # 抓帧与输入共用窗口状态及客户区校验。
        if self._user32.IsIconic(hwnd):
            session = current_session()
            record = session.read() if session is not None else None
            if record is None:
                self._check_display_mode(hwnd)
            elif (session is None or record.owner != session.token or record.phase != "ready"
                  or record.binding.hwnd != hwnd or not self._owned(record) or not session.parent_alive()):
                raise RuntimeError("PC 最小化窗口身份或会话无法确认，已停止操作")
            self._restore_if_minimized(hwnd)
        rect = self._check_display_mode(hwnd) or self._rect(hwnd)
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
        session = current_session()
        if session is not None and not session.owns_window:
            if session.approved is None or not session.parent_alive():
                raise RuntimeError("PC 任务进程无法确认桌面窗口授权，须重新检测环境")
            self._task_approval = session.approved
        hwnd = self._find_window()
        self._assert_task_binding(hwnd)
        self._ensure_input_allowed(hwnd)
        if session is None:
            self._check_display_mode(hwnd)
            self._restore_if_minimized(hwnd)
            return self._calibrate_windowed(hwnd)
        with self._physical_pixels():
            record = session.read()
            if record is not None and record.phase == "ready":
                if record.owner != session.token or record.binding.hwnd != hwnd or not self._owned(record):
                    raise RuntimeError("PC 游戏窗口会话已变化，已停止调整")
                self._restore_if_minimized(hwnd)
                ready = self._check_display_mode(hwnd)
                if ready is not None:
                    if session.owns_window:
                        self._pending_binding = record.binding
                    return WindowCalibration(ready, ready, False)
            if record is not None:
                raise RuntimeError("PC 窗口恢复记录尚未处理，已停止调整")
            self._check_display_mode(hwnd)
            binding = self._binding(hwnd)
            if (binding.monitor.width < RENDER_SIZE[0] or binding.monitor.height < RENDER_SIZE[1]):
                raise RuntimeError(
                    f"游戏所在显示器分辨率不足：{binding.monitor.width}x{binding.monitor.height}，"
                    "需要至少 1920x1080"
                )
            if not session.owns_window:
                if not session.parent_alive() or self._user32.IsIconic(hwnd):
                    raise RuntimeError("PC 任务进程无法确认桌面窗口会话")
                rect = self._validated_rect(hwnd)
                return WindowCalibration(rect, rect, False)
            self._pending_binding = binding
            if not self._user32.IsIconic(hwnd) and not self._user32.IsZoomed(hwnd):
                rect = self._rect(hwnd, require_projection=True)
                if rect.size == RENDER_SIZE:
                    return WindowCalibration(rect, rect, False)
            record = Recovery(
                session.token, f"ArkyAssistant.PcFit.{uuid4().hex}", binding, self._placement(hwnd),
                self._style(hwnd, _GWL_STYLE), self._style(hwnd, _GWL_EXSTYLE),
            )
            session.write(record)
            if not self._user32.SetPropW(hwnd, record.marker, 1):
                session.clear()
                raise RuntimeError(f"无法接管 PC 游戏窗口：Win32错误码={ctypes.get_last_error()}")
            try:
                self._restore_if_minimized(hwnd)
                result = self._calibrate_windowed(hwnd, session=session, record=record)
                if not self._new_fit:
                    self._clear_record(session, record)
                return result
            except BaseException as error:
                try:
                    self.restore_desktop_window()
                except Exception as recovery:
                    raise RuntimeError(f"{error}。恢复原窗口失败：{recovery}") from error
                raise

    def finish_window_probe(self, *, passed: bool) -> None:
        new_fit = getattr(self, "_new_fit", False)
        self._new_fit = False
        session = current_session()
        binding = getattr(self, "_pending_binding", None)
        if session is None or not session.owns_window or binding is None:
            return
        if not passed:
            session.approved = None
            if new_fit:
                self.restore_desktop_window()
            return
        try:
            record = session.read()
            with self._physical_pixels():
                self._assert_task_binding(self._find_window())
                if new_fit:
                    if record is None or record.phase != "verify":
                        raise RuntimeError("PC 窗口检测记录已变化")
                    ready = replace(record, phase="ready")
                    if not ready.accepts(binding, self._geometry(binding.hwnd, binding.monitor),
                                         marker_present=self._owned(ready)):
                        raise RuntimeError("PC 游戏窗口在截图检测期间发生变化")
                    session.write(ready)
                else:
                    self._check_display_mode(binding.hwnd)
                session.approved = WindowApproval(binding, record.marker if record is not None else None)
        except Exception:
            session.approved = None
            if new_fit:
                self.restore_desktop_window()
            raise

    def _calibrate_windowed(self, hwnd: int, *, session: WindowSession | None = None,
                            record: Recovery | None = None) -> WindowCalibration:
        if self._user32.IsZoomed(hwnd):
            if record is not None and (not self._owned(record) or self._binding(hwnd) != record.binding):
                raise RuntimeError("PC 游戏窗口身份已变化，未还原最大化状态")
            self._user32.ShowWindow(hwnd, _SW_SHOWNOACTIVATE)
            for _ in range(_RESIZE_CHECKS):
                if not self._user32.IsZoomed(hwnd):
                    break
                self._sleep(_RESIZE_CHECK_DELAY)
            else:
                raise RuntimeError("PC 游戏窗口调整失败：无法从最大化还原到普通窗口")
            self._check_display_mode(hwnd)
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
            x, y = outer.left, outer.top
            if record is not None:
                monitor = record.binding.monitor
                if not self._owned(record) or self._binding(hwnd) != record.binding:
                    raise RuntimeError("PC 游戏窗口身份或显示器已变化，已停止调整")
                target = (min(target[0], monitor.width), min(target[1], monitor.height))
                x = max(monitor.left, min(x, monitor.left + monitor.width - target[0]))
                y = max(monitor.top, min(y, monitor.top + monitor.height - target[1]))
            if target == previous_target:
                break
            previous_target = target
            if not self._user32.SetWindowPos(hwnd, 0, x, y, *target, flags):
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
                    self._check_display_mode(hwnd)
                    return WindowCalibration(before, after, True)
            self._check_display_mode(hwnd)
            outer = self._outer_rect(hwnd)
        resize_denied = failure is not None
        if failure is None:
            failure = (
                f"PC 游戏窗口调整未生效：调整前={before.width}x{before.height} "
                f"目标={RENDER_SIZE[0]}x{RENDER_SIZE[1]} "
                f"调整后实际仍为 {after.width}x{after.height} "
                f"最终外框={outer.width}x{outer.height}"
            )
        if session is not None and record is not None:
            monitor = record.binding.monitor
            if not resize_denied and previous_target == RENDER_SIZE:
                state = stable_geometry(
                    lambda: self._geometry(hwnd, monitor), self._sleep, can_convert_window,
                    attempts=_RESIZE_CHECKS,
                )
                if state is not None:
                    return self._convert_window(session, record, before, state)
            raise RuntimeError(failure or "PC 游戏窗口调整未达到目标尺寸")
        if outer != original_outer:
            self._check_display_mode(hwnd)
            if self._user32.SetWindowPos(
                hwnd, 0, original_outer.left, original_outer.top,
                original_outer.width, original_outer.height, flags,
            ):
                failure += "。已请求恢复调整前的窗口大小和位置"
            else:
                failure += f"。恢复原窗口失败：Win32错误码={ctypes.get_last_error()}"
        raise RuntimeError(failure)

    # ---- capture / input --------------------------------------------------

    def capture(self) -> np.ndarray:
        """Capture native game RGB; equivalent to capture_content()."""
        return self.capture_content()

    def capture_content(self) -> np.ndarray:
        self._bound_content.clear()
        return self._capture_frame()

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

    def _content_target(self, hwnd: int, session: WgcSession | None = None) -> _PcContentTarget:
        if self._user32.IsIconic(hwnd):
            raise SceneEvidenceUnconfirmed("原 PC 客户区窗口已最小化")
        owner = self._content_owner(hwnd)
        native = self._check_display_mode(hwnd)
        rect = native or self._rect(hwnd, require_projection=True)
        if (rect.width, rect.height) != RENDER_SIZE:
            raise SceneEvidenceUnconfirmed("原 PC 客户区尺寸已变化")
        desktop = self._virtual_desktop() if self._input_mode == PC_INPUT_FOREGROUND else None
        return _PcContentTarget(hwnd, *owner, rect, native is not None, session, desktop)

    def _assert_content_target(self, target: _PcContentTarget) -> None:
        self._check_capture_stop()
        if target.session is not None and (
            self._wgc is not target.session or not target.session.active
        ):
            raise SceneEvidenceUnconfirmed("原 PC 后台抓帧会话已变化")
        current = self._content_target(target.hwnd, target.session)
        if current.managed_borderless != target.managed_borderless:
            raise SceneEvidenceUnconfirmed("原 PC 游戏显示模式已变化")
        if current != target:
            raise SceneEvidenceUnconfirmed("原 PC 客户区位置或进程已变化")

    def bind_fixed_point(self):
        """Read a preview of the approved target, then send only to that HWND.

        Unlike a vision-driven action, the player selects a fixed content pixel.
        No frame age is assumed to establish a new business action. Recheck the
        target and client dimensions before every dispatch, including after a
        window move. Never restore a minimized window or rediscover another owner.
        """
        from auto_game_unified.core.autoclicker import FixedPointBinding

        session = current_session()
        approval = session.approved if session is not None else None
        if approval is None:
            raise SceneEvidenceUnconfirmed("PC 环境检测尚未完成")
        self._task_approval = approval
        self.set_input_mode(PC_INPUT_BACKGROUND)
        try:
            with self._physical_pixels():
                pixels, observed, _ = self._read_bound_content()
        finally:
            self.close()
        target = replace(observed, session=None)

        def dispatch(point: tuple[int, int], check_stop: Callable[[], None]) -> None:
            self._require_content(point, "点击")

            def verify() -> None:
                check_stop()
                current_session_state = current_session()
                if (current_session_state is not session or current_session_state is None
                        or current_session_state.approved != approval):
                    raise SceneEvidenceUnconfirmed("原 PC 环境授权已变化，需重新拾取位置")
                if self._find_window() != target.hwnd:
                    raise SceneEvidenceUnconfirmed("原 PC 游戏窗口已变化")
                with self._physical_pixels():
                    current = self._content_target(target.hwnd)
                # Win32 message coordinates are client-relative; translation does
                # not alter the point, but display-mode and owner changes do.
                if current.rect.size != target.rect.size or replace(current, rect=target.rect) != target:
                    raise SceneEvidenceUnconfirmed("原 PC 游戏窗口或显示模式已变化")
                check_stop()

            verify()
            self._background_click(
                point, content_coordinates=True, target=target, check_target=verify,
            )

        return FixedPointBinding("PC 客户端（后台）", pixels, dispatch)

    @contextmanager
    def _input_target(self) -> Iterator[tuple[_PcContentTarget | None, Callable[[], None]]]:
        mode = self._input_mode
        pixels = self._physical_pixels() if mode == PC_INPUT_FOREGROUND else nullcontext()
        with self._bound_content.task_action() as source, pixels:
            if source is not None:
                target, check = source
                if self._find_window() != target.hwnd:
                    raise SceneEvidenceUnconfirmed("截图后 PC 目标窗口已变化")
            elif getattr(self, "_task_approval", None) is not None:
                target = self._content_target(self._find_window())
                check = self._check_capture_stop
            else:
                yield None, self._check_capture_stop
                return

            def verify() -> None:
                if self._input_mode != mode:
                    raise SceneEvidenceUnconfirmed("PC 输入通道已变化")
                self._assert_content_target(target)
                if mode == PC_INPUT_FOREGROUND:
                    rect = target.rect
                    self._check_visible_client(target.hwnd, (
                        rect.left, rect.top, rect.left + rect.width, rect.top + rect.height,
                    ))
                check()

            verify()
            yield target, verify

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

    def back_content_after_review(
        self, review: Callable[[np.ndarray, np.ndarray], bool],
    ) -> Callable[[], ContentObservationPair]:
        return self._bound_content.back_after_review(
            self._read_bound_content, review, self.back_bound_content,
        )

    def back_bound_content(self, frame: BoundContentFrame) -> None:
        """Consume one capture and send Esc only to the same background window."""
        target, started = self._bound_content.claim(frame)
        if self._input_mode != PC_INPUT_BACKGROUND:
            raise SceneEvidenceUnconfirmed("未配置支持窗口身份的内容返回通道")
        self._assert_content_target(target)
        self._ensure_input_allowed(target.hwnd)
        self._assert_content_target(target)
        self._bound_content.check_age(started)
        self._check_capture_stop()

        self._escape_target(target)

    def _escape_target(self, target: _PcContentTarget) -> None:
        def ensure_release_owner() -> None:
            # Key-up completes an already posted key-down; do not send it to a new owner.
            if self._content_owner(target.hwnd) != (
                target.pid, target.thread_id, target.process_started_at,
            ):
                raise SceneEvidenceUnconfirmed("后台 Esc 按下后原 PC 窗口所属进程已变化")

        self._post_background_escape(target.hwnd, check_release=ensure_release_owner)

    def _read_bound_content(self) -> tuple[np.ndarray, _PcContentTarget, float]:
        self._check_capture_stop()
        if self._input_mode != PC_INPUT_BACKGROUND:
            raise SceneEvidenceUnconfirmed("内容取图需要后台抓帧通道")
        target = self._content_target(self._find_window())
        started = perf_counter()
        try:
            sample = self._read_client_wgc(target.hwnd)
        except WgcCaptureError as error:
            raise SceneEvidenceUnconfirmed("PC 未取得新的后台画面") from error
        self._assert_content_target(target)
        if sample is None:
            raise SceneEvidenceUnconfirmed("PC 未取得新的后台画面")
        frame, session = sample
        target = replace(target, session=session)
        self._assert_content_target(target)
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

    def swipe_bound_content(
        self, frame: BoundContentFrame, start: tuple[int, int], end: tuple[int, int],
        duration_ms: int, *, check_stop: Callable[[], None],
    ) -> None:
        """Send one background drag to the exact window observed by this capture."""
        target, started = self._bound_content.claim(frame)
        self._require_content(start, "滑动")
        self._require_content(end, "滑动")
        if type(duration_ms) is not int or duration_ms <= 0:
            raise ValueError("滑动时长必须为正整数")
        if self._input_mode != PC_INPUT_BACKGROUND:
            raise SceneEvidenceUnconfirmed("未配置支持窗口身份的内容拖拽通道")

        def ensure_current() -> None:
            check_stop()
            if self._input_mode != PC_INPUT_BACKGROUND:
                raise SceneEvidenceUnconfirmed("原 PC 后台拖拽通道已变化")
            self._bound_content.check_age(started)
            self._assert_content_target(target)

        ensure_current()
        self._drag_background(
            start, end, duration_ms, content_coordinates=True,
            target=target, before_post=ensure_current,
        )

    def _capture_frame(self) -> np.ndarray:
        self._check_capture_stop()
        if self._input_mode == PC_INPUT_FOREGROUND:
            return self._capture_foreground()
        hwnd = self._find_window()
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
            self._validated_rect(hwnd)
            self._last_capture_reason = "UNKNOWN"
            target = None
            if self._bound_content.task_bound:
                before = self._content_target(hwnd)
                captured_at = perf_counter()
                sample = self._read_client_wgc(hwnd)
                frame = None
                if sample is not None:
                    frame, session = sample
                    target = replace(before, session=session)
            else:
                frame = self._capture_client_wgc(hwnd)
            note("pc_capture_attempt", attempt=attempt, channel="WGC",
                 result="frame" if frame is not None else self._last_capture_reason)
            self._check_capture_stop()
            if frame is not None:
                frame_geometry.require_render_frame(frame)
                if target is not None:
                    self._assert_content_target(target)
                    self._bound_content.record_source(target, captured_at, frame)
                if attempt > 1:
                    self._emit(
                        f"模式=PC截图 事件=抓帧恢复 第={attempt}/{CAPTURE_ATTEMPTS}次 "
                        f"总耗时={perf_counter() - started:.3f}秒"
                    )
                return frame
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
                with capture_part("wgc_retry"):
                    self._wait_capture_retry(delay)
                # 指数退避降低长时间无有效帧时的重复取图频率。
                delay = min(delay * CAPTURE_BACKOFF_FACTOR, CAPTURE_MAX_DELAY)
        raise RuntimeError(
            "PC 后台截图失败：连续取不到画面，为避免抢占前台已安全停止。"
            f"共尝试 {CAPTURE_ATTEMPTS} 次；最后原因={self._last_capture_reason}；"
            "可核查项：窗口是否被最小化、游戏是否正在加载或重新连接"
        )

    def _capture_foreground(self) -> np.ndarray:
        """Capture physical screen pixels inside the visible client rectangle."""
        dpi_context = self._user32.SetThreadDpiAwarenessContext
        dpi_context.argtypes = [ctypes.c_void_p]
        dpi_context.restype = ctypes.c_void_p
        previous = dpi_context(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
        if not previous:
            raise RuntimeError("前台截图无法获取物理像素坐标")
        try:
            hwnd = self.activate()
            rect = self._validated_rect(hwnd)
            box = (rect.left, rect.top, rect.left + rect.width, rect.top + rect.height)
            self._check_visible_client(hwnd, box)
            target = self._content_target(hwnd) if self._bound_content.task_bound else None
            captured_at = perf_counter()
            frame = ImageGrab.grab(bbox=box, all_screens=True)
            self._check_visible_client(hwnd, box)
            if self._rect(hwnd) != rect:
                raise RuntimeError("前台截图期间游戏窗口发生移动或缩放")
            rgb = np.asarray(frame.convert("RGB"))
            frame_geometry.require_render_frame(rgb)
            if target is not None:
                self._assert_content_target(target)
                self._bound_content.record_source(target, captured_at, rgb)
            return rgb
        finally:
            dpi_context(previous)

    def _check_visible_client(self, hwnd: int, box: tuple[int, int, int, int]) -> None:
        if self._user32.GetForegroundWindow() != hwnd:
            raise RuntimeError("前台截图时游戏窗口失去焦点")
        left, top, right, bottom = box
        for x in (left + 1, right - 2):
            for y in (top + 1, bottom - 2):
                window = self._user32.WindowFromPoint(wintypes.POINT(x, y))
                if self._user32.GetAncestor(window, 2) != hwnd:  # GA_ROOT
                    raise RuntimeError("前台截图需要完整显示游戏客户区")
        # ImageGrab excludes layered windows by default. A click-through layered
        # overlay (e.g. a cursor visualizer) can span the entire virtual desktop.
        other = self._user32.GetWindow(hwnd, _GW_HWNDPREV)
        while other:
            style = self._user32.GetWindowLongW(wintypes.HWND(other), _GWL_EXSTYLE)
            click_through_layer = (style & _WS_EX_CLICK_THROUGH_LAYER) == _WS_EX_CLICK_THROUGH_LAYER
            if self._user32.IsWindowVisible(other) and not click_through_layer:
                bounds = self._outer_rect(other)
                if (bounds.width > 0 and bounds.height > 0
                        and bounds.left < right and bounds.left + bounds.width > left
                        and bounds.top < bottom and bounds.top + bounds.height > top):
                    cloaked = wintypes.DWORD()
                    ctypes.windll.dwmapi.DwmGetWindowAttribute(
                        other, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
                    )
                    if not cloaked.value:
                        raise RuntimeError("游戏客户区被其他窗口遮挡，移开遮挡窗口后可以重新检测")
            other = self._user32.GetWindow(other, _GW_HWNDPREV)

    def close(self) -> None:
        cleanup = getattr(self, "_wgc_cleanup", None)
        slot = getattr(self, "_bound_content", None)
        if slot is not None:
            slot.clear()
        if cleanup is not None:
            self._wgc_cleanup = None
            self._wgc = None
            cleanup()

    def _wgc_bounds(self, hwnd):
        rect = wintypes.RECT()
        result = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect)
        )
        if result != 0:
            raise RuntimeError(f"WGC 无法读取窗口可见边界：{result}")
        return rect.left, rect.top, rect.right, rect.bottom

    def _capture_client_wgc(self, hwnd) -> np.ndarray | None:
        sample = self._read_client_wgc(hwnd)
        return sample[0] if sample is not None else None

    def _start_wgc(self, hwnd: int) -> WgcSession:
        # Take a process-lifetime witness before the first start, not after a failure.
        owner = self._content_owner(hwnd)
        for attempt in (1, 2):
            self._check_capture_stop()
            if attempt > 1:
                if self._find_window() != hwnd or self._content_owner(hwnd) != owner:
                    raise SceneEvidenceUnconfirmed("WGC 重建前原游戏窗口身份已变化")
                self._validated_rect(hwnd)
            session = WgcSession(hwnd)
            try:
                session.start()
            except WgcStartupError as error:
                retry = attempt == 1 and error.may_recreate_device
                note("pc_wgc_start", attempt=attempt, channel="WGC", result="failed",
                     phase=error.phase, native_status=error.native_status, native_type=error.native_type,
                     retry_planned=retry, target="window_hwnd", cursor_capture=False,
                     native_source=error.native_source, required_backend="windows-capture==2.0.1",
                     draw_border="default", os_version=platform.version())
                if not retry:
                    raise
                self._wait_capture_retry(CAPTURE_RETRY_DELAY)
                continue
            try:
                self._check_capture_stop()
                if self._content_owner(hwnd) != owner or not session.active:
                    raise SceneEvidenceUnconfirmed("WGC 启动后原游戏窗口或会话已变化")
                self._wgc_cleanup = weakref.finalize(self, session.close)
                self._wgc = session
            except BaseException:
                session.close()
                raise
            note("pc_wgc_start", attempt=attempt, channel="WGC", result="started")
            self._emit("模式=PC截图 通道=WGC 目标=游戏客户区")
            return session
        raise AssertionError("unreachable")

    def _read_client_wgc(self, hwnd: int) -> tuple[np.ndarray, WgcSession] | None:
        # 所有 PC 路线共用 WGC。capture_part 仅在性能采集上下文内记录耗时，
        # 不改变窗口身份、帧有效性、等待或重试判据。
        dpi = self._user32.SetThreadDpiAwarenessContext
        dpi.argtypes = [ctypes.c_void_p]
        dpi.restype = ctypes.c_void_p
        previous = dpi(ctypes.c_void_p(-4))
        if not previous:
            raise RuntimeError("WGC 无法获取物理像素坐标")
        try:
            if self._wgc is None or self._wgc.hwnd != hwnd:
                with capture_part("wgc_start"):
                    if self._wgc is not None or self._wgc_cleanup is not None:
                        self.close()
                    session = self._start_wgc(hwnd)
            else:
                session = self._wgc
            with capture_part("wgc_validate"):
                bounds, rect = self._wgc_bounds(hwnd), self._validated_rect(hwnd)
            with capture_part("wgc_wait"):
                frame = session.read_after(-1, 0.45)
            with capture_part("wgc_validate"):
                if self._wgc is not session or not session.active:
                    self._last_capture_reason = "SESSION_LOST"
                    return None
                if self._wgc_bounds(hwnd) != bounds or self._rect(hwnd) != rect:
                    self._last_capture_reason = "WINDOW_MOVED"
                    return None
            with capture_part("wgc_convert"):
                rgb = client_rgb(frame.bgra, bounds, (rect.left, rect.top), RENDER_SIZE)
                if is_invalid_rgb(rgb):
                    self._last_capture_reason = "BLACK_OR_INVALID_FRAME"
                    return None
                return rgb, session
        except WgcCaptureError as error:
            if str(error) != "NO_NEW_FRAME":
                self.close()
                raise
            self._last_capture_reason = "NO_NEW_FRAME"
            return None
        finally:
            dpi(previous)

    def drag_background(
        self, start: tuple[int, int], end: tuple[int, int], duration_ms: int,
    ) -> None:
        self._bound_content.begin_legacy_input()
        self._drag_background(start, end, duration_ms)

    def _drag_background(
        self, start: tuple[int, int], end: tuple[int, int], duration_ms: int, *,
        content_coordinates: bool = False,
        target: _PcContentTarget | None = None, before_post: Callable[[], None] | None = None,
    ) -> None:
        """投递客户区内的二维拖拽。路线在后续画面上验收位移及边界。"""
        if self._input_mode != PC_INPUT_BACKGROUND or duration_ms <= 0:
            raise ValueError("后台拖动需要后台通道和正时长")
        raw_points = []
        for point in (start, end):
            raw = point if content_coordinates else frame_geometry.to_render_point(point)
            if raw is None:
                raise RuntimeError(f"拒绝在 PC 游戏渲染区外滑动：{point}")
            raw_points.append(raw)
        a, b = raw_points
        hwnd = self._find_window() if target is None else target.hwnd
        self._ensure_input_allowed(hwnd)
        if target is None:
            self._validated_rect(hwnd)

        def check() -> None:
            self._check_capture_stop()
            if before_post is not None:
                before_post()

        steps = max(2, duration_ms // 16)
        x0, y0 = a
        dx, dy = b[0] - x0, b[1] - y0
        position = (y0 << 16) | x0
        check()
        self._last_input_at = perf_counter()
        self._post(hwnd, _WM_MOUSEMOVE, 0, position)
        check()
        self._post(hwnd, _WM_LBUTTONDOWN, _MK_LBUTTON, position)
        try:
            for step in range(1, steps + 1):
                check()
                x = round(x0 + dx * step / steps)
                y = round(y0 + dy * step / steps)
                next_position = (y << 16) | x
                self._post(hwnd, _WM_MOUSEMOVE, _MK_LBUTTON, next_position)
                position = next_position
                self._sleep(duration_ms / steps / 1000)
        finally:
            # Complete a posted down, even after a stop, only for the same owner.
            if target is not None and self._content_owner(hwnd) != (
                target.pid, target.thread_id, target.process_started_at,
            ):
                raise SceneEvidenceUnconfirmed("后台拖拽按下后原 PC 窗口所属进程已变化")
            self._post(hwnd, _WM_LBUTTONUP, 0, position)
        self._emit(
            f"模式=PC输入 类型=后台拖拽 起点={start} 终点={end} 时长={duration_ms}ms 结果=已投递"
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

    def _require_content(self, point: tuple[int, int], action: str) -> None:
        if not frame_geometry.is_content_point(point):
            raise RuntimeError(f"拒绝在 PC 游戏渲染区外{action}：{point}")

    def swipe_content(
        self, start: tuple[int, int], end: tuple[int, int], duration_ms: int,
    ) -> None:
        """Swipe between raw client pixels using the configured PC channel."""
        self._bound_content.discard_review()
        self._require_content(start, "滑动")
        self._require_content(end, "滑动")
        if type(duration_ms) is not int or duration_ms <= 0:
            raise ValueError("滑动时长必须为正整数")
        self._check_capture_stop()
        with self._input_target() as (target, check):
            if self._input_mode == PC_INPUT_BACKGROUND:
                self._drag_background(start, end, duration_ms, content_coordinates=True,
                                      target=target, before_post=check)
            else:
                self._swipe_foreground(start, end, duration_ms, content_coordinates=True,
                                       target=target, check=check)

    def swipe(
        self,
        start: tuple[int, int],
        end: tuple[int, int],
        duration_ms: int,
    ) -> None:
        """按所选通道发送手势，后台只向游戏窗口投递消息。"""
        self._bound_content.begin_legacy_input()
        if self._input_mode == PC_INPUT_BACKGROUND:
            return self._drag_background(start, end, duration_ms)
        with self._physical_pixels():
            self._swipe_foreground(start, end, duration_ms)

    def _swipe_foreground(
        self, start: tuple[int, int], end: tuple[int, int], duration_ms: int, *,
        content_coordinates: bool = False,
        target: _PcContentTarget | None = None, check: Callable[[], None] | None = None,
    ) -> None:
        previous_foreground = self._user32.GetForegroundWindow()
        hwnd = None
        succeeded = False
        try:
            hwnd = self.activate() if target is None else target.hwnd
            self._ensure_input_allowed(hwnd)
            rect = self._validated_rect(hwnd) if target is None else target.rect
            points = []
            for point in (start, end):
                render_point = point if content_coordinates else frame_geometry.to_render_point(point)
                if render_point is None:
                    raise RuntimeError(f"拒绝在 PC 游戏渲染区外滑动：{point}")
                points.append(
                    (rect.left + render_point[0], rect.top + render_point[1])
                )
            self._last_input_at = perf_counter()
            if content_coordinates:
                self._send_swipe(points[0], points[1], duration_ms, check_stop=check)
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
                f"起点={start} 终点={end} 时长={duration_ms}ms "
                f"前台已还原={'是' if restored else '否'}"
            )

    def _virtual_desktop(self) -> WindowRect:
        metric = self._user32.GetSystemMetrics
        rect = WindowRect(metric(_SM_XVIRTUALSCREEN), metric(_SM_YVIRTUALSCREEN),
                          metric(_SM_CXVIRTUALSCREEN), metric(_SM_CYVIRTUALSCREEN))
        if rect.width <= 1 or rect.height <= 1:
            raise SceneEvidenceUnconfirmed("无法确认虚拟桌面范围")
        return rect

    @staticmethod
    def _desktop_move(point: tuple[int, int], desktop: WindowRect) -> _MouseInput:
        x, y = point[0] - desktop.left, point[1] - desktop.top
        if not (0 <= x < desktop.width and 0 <= y < desktop.height):
            raise SceneEvidenceUnconfirmed("拒绝在虚拟桌面外输入")
        return _MouseInput(
            round(x * 65535 / (desktop.width - 1)),
            round(y * 65535 / (desktop.height - 1)),
            0, _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK, 0, 0,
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
        desktop = self._virtual_desktop()
        first = self._desktop_move(start, desktop)
        self._desktop_move(end, desktop)  # Validate both endpoints before pressing.
        total = max(int(duration_ms), 16)
        steps = max(int(total / 16), 2)
        delay = total / steps / 1000.0

        if check_stop is not None:
            check_stop()
        self._send_mouse_input(first)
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
                self._send_mouse_input(self._desktop_move(point, desktop))
                self._sleep(delay)
        finally:
            self._send_mouse_input(_MouseInput(0, 0, 0, _MOUSEEVENTF_LEFTUP, 0, 0))

    def click(self, point: tuple[int, int]) -> None:
        self._bound_content.begin_legacy_input()
        if self._input_mode == PC_INPUT_BACKGROUND:
            self._background_click(point)
            return
        with self._physical_pixels():
            self._foreground_click(point)

    def click_content(self, point: tuple[int, int]) -> None:
        """Click a raw client pixel through the configured input channel."""
        self._bound_content.discard_review()
        self._require_content(point, "点击")
        self._check_capture_stop()
        with self._input_target() as (target, check):
            if self._input_mode == PC_INPUT_BACKGROUND:
                self._background_click(point, content_coordinates=True, target=target, check_target=check)
            else:
                self._foreground_click(point, content_coordinates=True, target=target, check=check)

    def _foreground_click(
        self, point: tuple[int, int], *, content_coordinates: bool = False,
        target: _PcContentTarget | None = None, check: Callable[[], None] | None = None,
    ) -> None:
        # 前台点击不主动还原原窗口；抓帧本身不要求置前。
        previous_foreground = self._user32.GetForegroundWindow()
        hwnd = None
        succeeded = False
        try:
            hwnd = self.activate() if target is None else target.hwnd
            self._ensure_input_allowed(hwnd)
            rect = self._validated_rect(hwnd) if target is None else target.rect
            render_point = point if content_coordinates else frame_geometry.to_render_point(point)
            if render_point is None:
                raise RuntimeError(f"拒绝在 PC 游戏渲染区外点击：{point}")
            screen_point = (rect.left + render_point[0], rect.top + render_point[1])
            if content_coordinates:
                self._check_capture_stop()
            self._last_input_at = perf_counter()
            if content_coordinates:
                self._send_click(screen_point, check_stop=check)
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

    def _background_click(
        self, point: tuple[int, int], *, content_coordinates: bool = False,
        target: _PcContentTarget | None = None, check_target: Callable[[], None] | None = None,
    ) -> None:
        hwnd = self._find_window() if target is None else target.hwnd
        self._ensure_input_allowed(hwnd)
        if target is None:
            self._validated_rect(hwnd)
        raw = point if content_coordinates else frame_geometry.to_render_point(point)
        if raw is None:
            raise RuntimeError(f"拒绝在 PC 游戏渲染区外点击：{point}")
        x, y = raw
        pos = (y << 16) | x

        def check() -> None:
            self._check_capture_stop()
            if check_target is not None:
                check_target()

        check()
        self._last_input_at = perf_counter()
        self._post(hwnd, _WM_MOUSEMOVE, 0, pos)
        check()
        self._post(hwnd, _WM_LBUTTONDOWN, _MK_LBUTTON, pos)
        try:
            self._sleep(0.08)
        finally:
            if target is not None:
                try:
                    same_owner = self._content_owner(hwnd) == (
                        target.pid, target.thread_id, target.process_started_at,
                    )
                except SceneEvidenceUnconfirmed:
                    same_owner = False
                if not same_owner:
                    raise PurchaseReceiptUnclear("原 PC 窗口已失效，点击结果待确认")
            if not self._user32.PostMessageW(hwnd, _WM_LBUTTONUP, 0, pos):
                raise PurchaseReceiptUnclear("PC 后台点击已按下，抬起消息发送失败，需核对游戏状态")
        self._emit(f"模式=PC输入 类型=后台点击 坐标={point} 结果=已投递")

    def _post(self, hwnd, message, key, position):
        if not self._user32.PostMessageW(hwnd, message, key, position):
            raise SceneEvidenceUnconfirmed(f"后台消息投递失败：消息={message:#06x} 错误码={ctypes.get_last_error()}")

    def _send_click(
        self, point: tuple[int, int], *, check_stop: Callable[[], None] | None = None,
    ) -> None:
        """用 SendInput 注入 PC 点击，避免 mouse_event 在高 DPI 客户端错位。"""
        move = self._desktop_move(point, self._virtual_desktop())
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

    def _post_background_escape(
        self, hwnd: int, *, check_release: Callable[[], None] | None = None,
    ) -> None:
        self._last_input_at = perf_counter()
        # Esc scan code 0x01; key-up marks previous state and transition.
        self._post(hwnd, 0x0100, 0x1B, 0x00010001)
        if check_release is not None:
            check_release()
        self._post(hwnd, 0x0101, 0x1B, 0xC0010001)
        self._emit("模式=PC输入 类型=后台返回 结果=已投递")

    def back(self) -> None:
        with self._input_target() as (target, check):
            self._back(target, check)

    def _back(self, target: _PcContentTarget | None, check: Callable[[], None]) -> None:
        # 后台发送目标窗口键盘消息；前台使用系统 Esc。
        if self._input_mode == PC_INPUT_BACKGROUND:
            if target is not None:
                self._ensure_input_allowed(target.hwnd)
                check()
                self._escape_target(target)
                return
            hwnd = self._find_window()
            self._ensure_input_allowed(hwnd)
            self._validated_rect(hwnd)
            self._check_capture_stop()
            self._post_background_escape(hwnd)
            return
        previous_foreground = self._user32.GetForegroundWindow()
        hwnd = None
        succeeded = False
        try:
            hwnd = self.activate() if target is None else target.hwnd
            self._ensure_input_allowed(hwnd)
            check()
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
