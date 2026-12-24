"""Fixed-point click scheduling: one explicit input channel, no route recognition.

The foreground screen tool and a bound game-content tool share the same scheduler.
A background binding never falls back to screen input. Counts are dispatched
clicks, not proof of a game transaction. Stop prevents further dispatches;
an already submitted click may finish its release or ADB command.
"""

from __future__ import annotations

import ctypes
import threading
import time
from dataclasses import dataclass
from typing import Callable, TYPE_CHECKING

if TYPE_CHECKING:
    from numpy import ndarray

from auto_game_unified.core.hotkey import WindowsPStopHotkey

# 间隔的可用范围。下限 50 毫秒（每秒 20 次）是刻意留的：
# 再快就轮到游戏掉帧、点击被消息队列合并，用户看到的是「点了但没生效」。
MIN_INTERVAL_MS = 50
# 上限一小时。这不是「精度上限」，只是别让手滑输入一个天文数字后等一年。
MAX_INTERVAL_MS = 3_600_000

# winuser.h
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004

# 等待切片长度：决定「按下 P 之后最多多久停」。
_SLICE_SECONDS = 0.05

_user32_cache: object | None = None


def _user32():
    """懒加载 user32 并一次性设好签名。

    **不在模块顶层加载**：这个模块的测试可以在任何平台上 import（点击函数是
    注入的），顶层加载会让非 Windows 环境连 import 都失败。
    签名必须显式写：64 位下 ``GetCursorPos`` 的指针参数用默认的 ``c_int`` 会被
    截断成 32 位，表现是偶发的「取点取到一个奇怪的坐标」。
    """
    global _user32_cache
    if _user32_cache is not None:
        return _user32_cache

    from ctypes import wintypes

    lib = ctypes.WinDLL("user32", use_last_error=True)
    lib.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    lib.GetCursorPos.restype = wintypes.BOOL
    lib.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    lib.SetCursorPos.restype = wintypes.BOOL
    lib.mouse_event.argtypes = [
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_size_t,
    ]
    lib.mouse_event.restype = None
    lib.GetAsyncKeyState.argtypes = [ctypes.c_int]
    lib.GetAsyncKeyState.restype = ctypes.c_short
    _user32_cache = lib
    return lib


def cursor_position() -> tuple[int, int]:
    """当前光标的坐标 —— **物理像素**，虚拟桌面坐标系（副屏可以是负数）。"""
    from ctypes import wintypes

    point = wintypes.POINT()
    if not _user32().GetCursorPos(ctypes.byref(point)):
        raise OSError("读不到鼠标位置（GetCursorPos 失败）")
    return int(point.x), int(point.y)


def click_at(x: int, y: int) -> None:
    """把光标挪到 (x, y) 并左键单击一次。

    先 ``SetCursorPos`` 再发按键：这样无论用户刚才把鼠标挪到哪，点击都落在
    同一个点上。副作用是运行期间鼠标会被「拽住」—— 这正是固定点连点的定义。
    """
    user32 = _user32()
    user32.SetCursorPos(int(x), int(y))
    user32.mouse_event(_MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    user32.mouse_event(_MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


@dataclass(frozen=True)
class FixedPointBinding:
    """A read-only preview plus the explicitly bound content input channel."""

    description: str
    pixels: ndarray
    dispatch: Callable[[tuple[int, int], Callable[[], None]], None]


class _ClickStopped(Exception):
    """Internal cooperative cancellation before input dispatch."""


@dataclass(frozen=True)
class ClickPlan:
    """一次连点任务的全部参数。校验放在这里：界面、脚本、测试都走同一个入口。"""

    x: int
    y: int
    interval_ms: int

    def __post_init__(self) -> None:
        if not MIN_INTERVAL_MS <= int(self.interval_ms) <= MAX_INTERVAL_MS:
            raise ValueError(
                f"间隔要在 {MIN_INTERVAL_MS}~{MAX_INTERVAL_MS} 毫秒之间，"
                f"收到 {self.interval_ms}"
            )


class AutoClicker:
    """一个可以反复启停的连点线程。**同一时刻只允许一个**。"""

    def __init__(
        self,
        *,
        click: Callable[[int, int], None] = click_at,
        hotkey: Callable[[], bool] | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._click = click
        self._hotkey = hotkey if hotkey is not None else WindowsPStopHotkey().pressed
        self._clock = clock
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._count = 0
        self._error: str | None = None

    @property
    def running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    @property
    def count(self) -> int:
        """已经点出去的次数。只有一个写者（连点线程），读到旧值不影响使用。"""
        return self._count

    @property
    def last_error(self) -> str | None:
        """上一次运行异常退出的原因；正常停止或没跑过是 ``None``。"""
        return self._error

    def start(
        self, plan: ClickPlan, *, binding: FixedPointBinding | None = None,
    ) -> None:
        if self.running:
            raise RuntimeError("连点器已经在运行了")
        if binding is not None:
            from auto_game_unified.core.frame_geometry import is_content_point

            if not is_content_point((plan.x, plan.y)):
                raise ValueError("坐标不在 1920×1080 游戏内容区内")
        self._stop.clear()
        self._count = 0
        self._error = None
        self._thread = threading.Thread(
            target=self._loop,
            args=(plan, binding),
            name="epic7-autoclicker",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        """请求停止。真正的退出在下一个 50 毫秒切片内发生。"""
        self._stop.set()

    def _check_stop(self) -> None:
        if self._stop.is_set() or self._hotkey():
            raise _ClickStopped()

    def _loop(self, plan: ClickPlan, binding: FixedPointBinding | None = None) -> None:
        interval = plan.interval_ms / 1000.0
        deadline = self._clock()
        try:
            while not self._stop.is_set():
                self._check_stop()
                if binding is None:
                    self._click(plan.x, plan.y)
                else:
                    binding.dispatch((plan.x, plan.y), self._check_stop)
                self._count += 1
                deadline += interval
                now = self._clock()
                if deadline < now:
                    # 落后超过一个间隔（机器卡了一下）：从现在重新起算，
                    # 不要为了"补进度"连点一串 —— 那会让间隔突然变得很密。
                    deadline = now
                while not self._stop.is_set():
                    now = self._clock()
                    if now >= deadline:
                        break
                    if self._stop.wait(min(_SLICE_SECONDS, deadline - now)):
                        break
                    if self._hotkey():
                        self._stop.set()
                        break
        except _ClickStopped:
            pass
        except Exception as error:  # noqa: BLE001 —— 记下来给界面，别让线程无声死掉
            self._error = str(error) or error.__class__.__name__
