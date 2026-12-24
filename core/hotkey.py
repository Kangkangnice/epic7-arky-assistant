"""Windows global stop hotkey used by live automation."""

import ctypes
import time
from typing import Callable

#: 全局停止键：**长按 P**。
#
# 自动化和连点器共用同一停止键，界面互斥运行；长按避免普通打字误触。
STOP_KEY_VK = 0x50
STOP_HOLD_SECONDS = 0.8


class WindowsPStopHotkey:
    """Report once when the global P key is held for at least ``hold_seconds``."""

    _VK_P = STOP_KEY_VK

    def __init__(
        self,
        get_key_state: Callable[[int], int] | None = None,
        *,
        hold_seconds: float = STOP_HOLD_SECONDS,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._get_key_state = get_key_state or ctypes.windll.user32.GetAsyncKeyState
        self._hold_seconds = max(0.0, float(hold_seconds))
        self._monotonic = monotonic
        self._pressed_since: float | None = None
        self._fired = False

    def pressed(self) -> bool:
        is_down = bool(self._get_key_state(self._VK_P) & 0x8000)
        if not is_down:
            self._pressed_since = None
            self._fired = False
            return False
        now = self._monotonic()
        if self._pressed_since is None:
            self._pressed_since = now
            if self._hold_seconds > 0.0:
                return False
        if self._fired:
            return False
        if now - self._pressed_since >= self._hold_seconds:
            self._fired = True
            return True
        return False


START_HOTKEY_LABEL = "Ctrl+Alt+F8"
START_HOTKEY_ID = 0x4152
START_HOTKEY_MODIFIERS = 0x0001 | 0x0002 | 0x4000  # Alt | Ctrl | MOD_NOREPEAT
START_HOTKEY_VK = 0x77  # F8, deliberately separate from the P emergency stop.


class WindowsClickerStartHotkey:
    """Register one non-repeating, conflict-checked key only for the open tool."""

    def __init__(self, user32=None) -> None:
        self._api = user32
        self.hwnd: int | None = None

    def register(self, hwnd: int) -> bool:
        self.unregister()
        if self._api is None:
            if not hasattr(ctypes, "WinDLL"):
                return False
            self._api = ctypes.WinDLL("user32", use_last_error=True)
            from ctypes import wintypes
            self._api.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
            self._api.RegisterHotKey.restype = wintypes.BOOL
            self._api.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            self._api.UnregisterHotKey.restype = wintypes.BOOL
        if not self._api.RegisterHotKey(hwnd, START_HOTKEY_ID, START_HOTKEY_MODIFIERS, START_HOTKEY_VK):
            return False
        self.hwnd = hwnd
        return True

    def matches(self, hwnd: int, message: int, identifier: int) -> bool:
        return self.hwnd is not None and hwnd == self.hwnd and message == 0x0312 and identifier == START_HOTKEY_ID

    def unregister(self) -> None:
        if self.hwnd is not None:
            self._api.UnregisterHotKey(self.hwnd, START_HOTKEY_ID)
            self.hwnd = None
