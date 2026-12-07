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

from .pc_capture_gdi import GdiCapture, GdiCaptureError, is_invalid_rgb


RENDER_SIZE = (1920, 1080)
REFERENCE_SIZE = (1982, 1132)
LEGACY_TOP = 52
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
# 后台抓帧的重试次数与间隔（见 ``capture``：偶发失败，重试一次基本就好）。
#
# 原为 3 次 × 0.2 秒（最坏 0.4 秒）。2026-11-01 移植主线时实测不够：
# 「大厅 → 主线入口」这种**带加载的转场**里，客户端有约 0.6~0.8 秒拿不到可 BitBlt
# 的画面，两轮实跑一共失手 3 次，其中一次连试 3 次全败 ⇒ 整轮以
# 「PC 后台截图失败」中止（不是认不出页面，纯粹是抓不到帧）。
# 改成 6 次 × 0.3 秒 = 1.8 秒上限：仍是有界的，且只在**真的抓不到**时才等这么久。
#
# 2026-11-02 又加到 10 次（= 3.0 秒）：点「进入骑士团」后，骑士团主页加载期间
# 连续 6 次抓到的都是黑帧（``capture`` 对 std<1.0 返回 None）⇒ 世界首领战直接
# 以「PC 后台截图失败」中止。加载类转场比页面切换更久，预算必须留够。
#
# ⚠️ 2026-11-08 第三次撞上，这次是**线路重连**：竞技场跑到第 6 轮时网络断开，
# 游戏整块黑屏重连，10 次 × 0.3 秒 = 3.0 秒在**两秒多**里就打光了
# （``epic7_arena.log`` 00:38:55~00:38:58 十连败），随后的「回首页」也跟着失败。
# 光加**次数**治不了这一类：黑屏的时长是「重连要多久」，不是「抖一下」。
# 所以从这一版起改为**指数退避**：
#   首次仍只等 0.3 秒（偶发一次重绘失败的代价不变）
#   之后每跳 ×1.5，封顶 2.5 秒 ⇒ 总预算约 **13.7 秒**，够覆盖一次线路重连
# 仍然是有界的，试满照旧抛错（fail-closed 性质不变）。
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
# ---- 输入通道 ---------------------------------------------------------------
#
# ``foreground``：SetForegroundWindow + SendInput —— 一直以来的做法，**必须抢前台**。
# ``background``：SetCursorPos + WM_ACTIVATE + PostMessage —— 不抢前台。
#
# ⚠️ 只发消息一定不生效：本客户端是 GLFW（导入表里有 GetCursorPos / SetCursorPos /
# RegisterRawInputDevices / GetRawInputData），它的 UI 每帧读的是**真实光标位置**，
# 不是消息参数。所以必须先把系统光标挪过去（SetCursorPos 不需要前台），
# 再投递消息 —— 两者缺一都表现为「点了没反应」。
#
# ⚠️ 键盘没有后台方案（游戏走 GetAsyncKeyState / Raw Input），``back()`` 在后台通道下
# 会自动改走前台并记一行日志，不做静默降级。
#
# ⚠️ **滑动也没有后台方案**（2026-11-08 实跑定案）：鼠标走 Raw Input，而 Raw Input
# 只喂前台窗口 ⇒ 后台拖拽 / 后台滚轮全过不去。``swipe()`` 在任何通道下都抢前台，
# 理由与实测对照写在那个方法的 docstring 里。点击不受影响，仍可留在后台。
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
_MOUSEEVENTF_WHEEL = 0x0800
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
        # 默认后台（2026-11-09 用户拍板）：后台点击已多次实跑正常 —— 2026-11-08 起
        # 每日任务全程走 background，进商店 / 骑士团 / 成就页的点击全部生效。
        # 用户要求默认打开、不必每次手动切。拖拽与 ESC 仍按各自规则改走前台
        # （见 ``swipe`` / ``back``），这条默认值不影响它们。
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
        for hwnd, title, name in self._all_windows():
            if name != self._PROCESS_NAME:
                continue
            if title != self._TITLE:
                continue
            if any(marker in title for marker in self._SUBWINDOW_MARKERS):
                continue
            matches.append(hwnd)
        if len(matches) != 1:
            raise RuntimeError(
                f"应恰好找到一个 Epic Seven PC 窗口，实际找到 {len(matches)} 个"
            )
        return matches[0]

    # ---- geometry ---------------------------------------------------------

    def _rect(self, hwnd=None) -> WindowRect:
        """Return the window's *client* area (game canvas only, no title bar).

        The emulator backend captures the Android render area without any OS chrome;
        we must match that convention so templates line up pixel-for-pixel.
        """
        if hwnd is None:
            hwnd = self._find_window()
        client = wintypes.RECT()
        if not self._user32.GetClientRect(hwnd, ctypes.byref(client)):
            raise RuntimeError("无法读取 Epic Seven PC 窗口客户区")
        point = wintypes.POINT(client.left, client.top)
        self._user32.ClientToScreen(hwnd, ctypes.byref(point))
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
        # ⚠️ ``SetForegroundWindow`` 也会**偶发**失败（2026-11-01 助手实跑时遇到过一次
        # 「游戏窗口=未知 前置=失败」）：Windows 不让一个不是前台的进程随便抢前台。
        # 与截图同理 —— 有界重试几轮，试满才报。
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
        """发一次「空 ALT」骗过 Windows 的前台限制。

        ``SetForegroundWindow`` 只在「调用进程是前台 / 刚收到用户输入」时才允许抢前台。
        自动化进程两条都不满足，所以只要用户把窗口切走（比如去看助手界面），
        置前就会连续失败 —— 2026-11-03 早上一小时内撞了 3 次，整套实跑直接退出。

        发一个**只有按下与抬起、不带任何其它键**的 ALT，会让系统把本进程当成
        「刚收到用户输入」，随后的 ``SetForegroundWindow`` 就能成功。
        这是 Win32 自动化的常规做法，不改变任何业务语义，也不留按键副作用
        （ALT 单独按下抬起不会触发菜单或快捷键）。
        """
        try:
            self._user32.keybd_event(0x12, 0, 0, 0)  # ALT down
            self._user32.keybd_event(0x12, 0, 2, 0)  # ALT up
        except Exception:
            # 骗不到就算了，后面 SetForegroundWindow 照旧尝试；失败仍然按老路报错。
            pass

    def _restore_if_minimized(self, hwnd) -> None:
        """最小化就还原。**这是唯一真正取不到画面的情况**。

        遮挡不影响抓帧（2026-11-08 实测：拿一块纯色窗口把游戏整个盖住，
        BitBlt 仍返回完整的大厅画面，std 62.2 与未遮挡时的 63.7 几乎一致）——
        因为 BitBlt 要的是窗口自己那份绘制内容，不是拍屏幕。
        但最小化时客户区直接变成 0×0，那份画布被系统收走了，除了还原没有别的解法。

        与 ``core/window.py::WindowManager._restore_if_minimized`` 同口径：
        先 ``SW_SHOWNOACTIVATE``（还原但不抢焦点，用户正在干别的就别打断他），
        不生效才 ``SW_RESTORE``。有界，试满照旧抛错。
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
            raise RuntimeError(
                "PC 客户端以管理员权限运行，而当前自动化未提升权限；"
                "Windows 会拦截键鼠输入。需以相同权限级别重新启动两者。"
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
        canvas = np.zeros(
            (REFERENCE_SIZE[1], REFERENCE_SIZE[0], 3), dtype=np.uint8
        )
        canvas[LEGACY_TOP:, : RENDER_SIZE[0]] = render
        return canvas

    def capture(self) -> np.ndarray:
        # ⚠️ 后台抓帧会**偶发**失败（2026-11-01 实测：40 拍里失败 2 次，
        # 而且当时游戏既没最小化、甚至就在前台）。原因不是前台，是客户端正在重绘时
        # 那一帧拿不到内容。它不是「游戏关了」，一次重试基本就能拿到。
        #
        # 所以这里**有界重试**，而不是把第一次失败直接抛给上层 —— 上层会当成致命错误，
        # 整条路线就此中断（实测竞技场就是死在这一下）。试满仍然失败才照旧抛错，
        # 该 fail-closed 的性质一点没变。
        self._check_capture_stop()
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
            frame = self._capture_client_bitblt(hwnd)
            self._check_capture_stop()
            if frame is not None:
                canvas = self._legacy_canvas(frame)
                if attempt > 1:
                    self._emit(
                        f"模式=PC截图 事件=抓帧恢复 第={attempt}/{CAPTURE_ATTEMPTS}次 "
                        f"总耗时={perf_counter() - started:.3f}秒"
                    )
                return canvas
            if attempt < CAPTURE_ATTEMPTS:
                reason = self._last_capture_reason
                if (
                    reason == "BLACK_OR_INVALID_FRAME"
                    and since_input is not None
                    and since_input <= TRANSITION_WINDOW_SECONDS
                ):
                    self._emit(
                        f"模式=PC截图 事件=等待画面就绪 第={attempt}/{CAPTURE_ATTEMPTS}次 "
                        f"原因={reason} 距上次动作={since_input:.1f}秒 "
                        f"动作=稍后重试 等待={delay:.2f}秒"
                    )
                else:
                    self._emit(
                        f"模式=PC截图 事件=后台抓帧失败 第={attempt}/{CAPTURE_ATTEMPTS}次 "
                        f"原因={reason} 动作=稍后重试 等待={delay:.2f}秒"
                    )
                self._wait_capture_retry(delay)
                # 指数退避：第一次仍然只等 0.3 秒（偶发重绘失败照旧一等到位），
                # 后面每跳拉长，用于扛住「重连黑屏十几秒」这一类（见上方常量注释）。
                delay = min(delay * CAPTURE_BACKOFF_FACTOR, CAPTURE_MAX_DELAY)
        raise RuntimeError(
            "PC 后台截图失败：连续取不到画面，为避免抢占前台已安全停止。"
            f"已重试 {CAPTURE_ATTEMPTS} 次；最后原因={self._last_capture_reason}；"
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
        """用 SendInput 拖拽一次（画布坐标 → 客户区 → 桌面绝对坐标）。

        ⚠️ **滑动没有后台方案**，``background`` 通道下也必须抢前台
        （2026-11-08 实跑定案，别再试后台拖拽 / 后台滚轮）：

        本客户端导入表里有 ``RegisterRawInputDevices`` / ``GetRawInputData`` ——
        鼠标是走 **Raw Input** 读的，而 Raw Input 只喂**前台**窗口。
        所以「按住 + 连续移动」这套轨迹，发窗口消息（``PostMessage``）过不去、
        发滚轮（``WM_MOUSEWHEEL``）同样过不去：它们都要经过系统那条
        只对前台开放的输入通道。

        实测对照（同一天、同一客户端、同一条路线）：
        - 21:08 后台拖拽：消息全部发出去了，列表**一个像素没动**。
          诊断图 ``scroll_source.png`` 与 ``scroll_peak.png`` 的商品行完全相同，
          那 25.8 的「画面差」全是商人对话气泡弹出又消失；
        - 13:31 前台真鼠标拖拽：连续 5 次全部滚动成功，画面差 30~33，
          刷书签一路跑到 96/100。

        **参考项目的做法也抄过了、同样无效**（2026-11-08 23:05 实测）：
        `similar_auto_project/_reference/zzz-od/.../pc_controller_base.py` 的
        ``_background_drag`` 与我们的实现只有两处差异 —— ``WM_LBUTTONDOWN/UP`` 的
        lParam 传 0、拖动过程**不发** ``WM_MOUSEMOVE``（只靠 ``SetCursorPos``）。
        照抄这两点后重测：商品栏差 **0.319**，仍然没动。
        差别在客户端：绝区零的 UI 读真实光标，epic7 走 Raw Input。
        参考项目的滚轮 ``win_scroll`` 本身也是 ``pyautogui.scroll``（前台），
        它的后台能力只有「点击 + 拖拽」，没有可借的后台滚动方案。

        点击能留在后台，是因为点击只要「一个真实位置 + 一对按下/抬起消息」；
        拖拽还多一个「按住不放」的**系统全局状态**，消息伪造不了。
        所以这里不再按通道分支 —— 一律走前台，**滑完立刻把前台还回去**。
        """
        previous_foreground = self._user32.GetForegroundWindow()
        hwnd = None
        succeeded = False
        try:
            hwnd = self.activate()
            self._ensure_input_allowed(hwnd)
            rect = self._validated_rect(hwnd)
            points = []
            for point in (start, end):
                render_point = point[0], point[1] - LEGACY_TOP
                if not (
                    0 <= render_point[0] < RENDER_SIZE[0]
                    and 0 <= render_point[1] < RENDER_SIZE[1]
                ):
                    raise RuntimeError(f"拒绝在 PC 游戏渲染区外滑动：{point}")
                points.append(
                    (rect.left + render_point[0], rect.top + render_point[1])
                )
            self._last_input_at = perf_counter()
            self._send_swipe(points[0], points[1], duration_ms)
            succeeded = True
        finally:
            # 滑动会把游戏窗口顶到最前。**滑完立刻把用户原来的窗口还回去**。
            # 点击不还原（2026-11-01 用户拍板，避免窗口来回闪）；滑动不一样：
            # 刷书签一轮滑 2 次、300 轮就是 600 次，不还原等于整轮都把屏幕占住。
            # 还原之后每次占用前台的时长 ≈ 滑动本身（0.5 秒 + 一次切换）。
            restored = self._restore_foreground(previous_foreground, hwnd)
            self._emit(
                f"模式=PC输入 类型=滑动 原前台={previous_foreground} "
                f"游戏窗口={hwnd if hwnd is not None else '未知'} "
                f"前置={'成功' if hwnd is not None else '失败'} "
                f"结果={'成功' if succeeded else '失败'} "
                f"起点={start} 终点={end} 时长={duration_ms}ms "
                f"前台已还原={'是' if restored else '否'}"
            )

    def wheel(self, point: tuple[int, int], notches: int) -> None:
        """在画布坐标 ``point`` 处滚动鼠标滚轮（``notches`` > 0 向上、< 0 向下）。

        ## 为什么需要它

        2026-11-09 实测：Episode 的篇章时间轴**拖拽完全无效**（在卡片上、两排之间的
        空隙、时间轴线上各试过一次，画面差只有 2.4~3.9），只有滚轮能横向滚动
        （每格约 15 px）。滚轮走系统输入通道，因此和 ``swipe`` 同一条限制：**必须前台**。

        ⚠️ 别拿 ``swipe`` 去凑 —— 那条路子对这个列表无效，理由与实测见 ``swipe`` 的 docstring。
        """
        previous_foreground = self._user32.GetForegroundWindow()
        hwnd = self.activate()
        self._ensure_input_allowed(hwnd)
        rect = self._validated_rect(hwnd)
        render_x, render_y = point[0], point[1] - LEGACY_TOP
        if not (
            0 <= render_x < RENDER_SIZE[0] and 0 <= render_y < RENDER_SIZE[1]
        ):
            raise RuntimeError(f"拒绝在 PC 游戏渲染区外滚动：{point}")
        self._last_input_at = perf_counter()
        succeeded = False
        try:
            self._user32.SetCursorPos(rect.left + render_x, rect.top + render_y)
            self._sleep(0.1)
            direction = 120 if notches > 0 else -120
            for _ in range(abs(int(notches))):
                self._user32.mouse_event(_MOUSEEVENTF_WHEEL, 0, 0, direction, 0)
                self._sleep(0.12)
            succeeded = True
        finally:
            restored = self._restore_foreground(previous_foreground, hwnd)
            self._emit(
                f"模式=PC输入 类型=滚轮 点={point} 格数={notches} "
                f"结果={'成功' if succeeded else '失败'} "
                f"前台已还原={'是' if restored else '否'}"
            )

    def _send_swipe(
        self,
        start: tuple[int, int],
        end: tuple[int, int],
        duration_ms: int,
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

        self._send_mouse_input(absolute(start))
        self._send_mouse_input(_MouseInput(0, 0, 0, _MOUSEEVENTF_LEFTDOWN, 0, 0))
        try:
            for step in range(1, steps + 1):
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
        if self._input_mode == PC_INPUT_BACKGROUND:
            self._background_click(point)
            return
        # ⚠️ **点完不把焦点还回去**（2026-11-01 用户拍板）：原来每次点击都要
        # 「前置 → 注入 → 还原原来的窗口」，窗口来回切换会**一闪一闪**，很烦。
        # 助手被游戏盖住不影响任何事（日志照常落盘），所以就让游戏一直待在最前。
        #
        # 注意：这与「截图不前置」是两件事 —— 抓帧走 BitBlt，不需要窗口在最前；
        # 只有 SendInput 需要，所以只有点击/按键这两个入口才置前。
        previous_foreground = self._user32.GetForegroundWindow()
        hwnd = None
        succeeded = False
        try:
            hwnd = self.activate()
            self._ensure_input_allowed(hwnd)
            rect = self._validated_rect(hwnd)
            render_point = point[0], point[1] - LEGACY_TOP
            if not (
                0 <= render_point[0] < RENDER_SIZE[0]
                and 0 <= render_point[1] < RENDER_SIZE[1]
            ):
                raise RuntimeError(f"拒绝在 PC 游戏渲染区外点击：{point}")
            self._last_input_at = perf_counter()
            self._send_click((rect.left + render_point[0], rect.top + render_point[1]))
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
        """决定本次后台动作结束后要不要把光标还回去。

        本客户端是 GLFW，UI 每帧读**真实系统光标**（GetCursorPos），后台点击
        必须 SetCursorPos 到目标点 —— 参考项目 ``_background_click`` 也是这么做的。
        但参考项目**不还原**光标：绝区零锁鼠标、系统光标本来不可见；第七史诗
        PC 客户端能看见光标，原先「移过去 + 移回来」两次瞬移在密集点击时就
        成了用户反馈的「鼠标一直在抖」。

        折中：只有**用户动过鼠标**时才还原到他的新位置；若光标还停在我们
        上次放的地方，就只从上一个目标点移到下一个目标点（一次瞬移），
        不来回跳。用户任何时候动一下鼠标，下一次动作后会立刻把光标还给他。
        """
        current = wintypes.POINT()
        self._user32.GetCursorPos(ctypes.byref(current))
        now = (current.x, current.y)
        if self._cursor_anchor is None or now != self._cursor_anchor:
            return now
        return None

    def _background_cursor_end(
        self, restore_to: tuple[int, int] | None, last_point: tuple[int, int]
    ) -> None:
        if restore_to is not None:
            self._user32.SetCursorPos(restore_to[0], restore_to[1])
            self._cursor_anchor = restore_to
        else:
            self._cursor_anchor = last_point

    def _background_click(self, point: tuple[int, int]) -> None:
        """后台点击：SetCursorPos + WM_ACTIVATE + PostMessage。

        三段各管一件事：SetCursorPos 让 GLFW 读到目标位置、
        WM_ACTIVATE 骗出激活态、PostMessage 送移动/按下/抬起。
        坐标走客户区口径（0..1920 × 0..1080），不抢系统前台。
        """
        hwnd = self._find_window()
        self._ensure_input_allowed(hwnd)
        rect = self._validated_rect(hwnd)
        render_x, render_y = point[0], point[1] - LEGACY_TOP
        if not (0 <= render_x < RENDER_SIZE[0] and 0 <= render_y < RENDER_SIZE[1]):
            raise RuntimeError(f"拒绝在 PC 游戏渲染区外点击：{point}")

        screen_point = (rect.left + render_x, rect.top + render_y)
        lparam = (render_y << 16) | (render_x & 0xFFFF)
        self._last_input_at = perf_counter()
        previous_foreground = self._user32.GetForegroundWindow()
        restore_to = self._background_cursor_begin()
        succeeded = False
        try:
            self._user32.SetCursorPos(screen_point[0], screen_point[1])
            self._sleep(0.02)
            self._user32.SendMessageW(hwnd, _WM_ACTIVATE, _WA_ACTIVE, 0)
            self._sleep(0.01)
            self._user32.PostMessageW(hwnd, _WM_MOUSEMOVE, 0, lparam)
            self._sleep(0.01)
            self._user32.PostMessageW(hwnd, _WM_LBUTTONDOWN, _MK_LBUTTON, lparam)
            self._sleep(0.08)
            self._user32.PostMessageW(hwnd, _WM_LBUTTONUP, 0, lparam)
            succeeded = True
        finally:
            # 抬起是 PostMessage 异步投递的：游戏可能还没处理，光标就被搬回去了。
            # 只在消息确实发出、且这次需要还原光标时等一小段（见常量注释）。
            if succeeded and restore_to is not None:
                self._sleep(_CURSOR_RESTORE_DELAY)
            restored = restore_to is not None
            self._background_cursor_end(restore_to, screen_point)
            self._emit(
                f"模式=PC输入 类型=后台点击 画布={point} "
                f"客户区=({render_x},{render_y}) 屏幕={screen_point} "
                f"游戏窗口={hwnd} 原前台={previous_foreground} "
                f"结果={'成功' if succeeded else '失败'} "
                f"光标已还原={'是' if restored else '否(用户未动鼠标)'}"
            )

    def _send_click(self, point: tuple[int, int]) -> None:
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
        self._send_mouse_input(move)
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

    def back(self) -> None:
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
