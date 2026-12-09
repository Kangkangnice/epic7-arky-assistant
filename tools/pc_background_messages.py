"""Explicit Windows-only probe for one background input action.

Dry run by default. It neither activates the game nor moves the system cursor,
and it never retries. A delivered window message is not proof of game response.
Only run an opted-in trial on a known, non-spending page.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import sys
from time import perf_counter_ns, sleep
from typing import Literal

WM_KEYDOWN, WM_KEYUP = 0x0100, 0x0101
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_MOUSEWHEEL = 0x0200, 0x0201, 0x0202, 0x020A
VK_ESCAPE, MK_LBUTTON = 0x1B, 0x0001


@dataclass(frozen=True)
class Message:
    msg: int
    wparam: int
    lparam: int
    wait_after: float = 0.0


def _xy(x: int, y: int) -> int:
    if not (-32768 <= x <= 32767 and -32768 <= y <= 32767):
        raise ValueError("Win32 message coordinates exceed signed 16-bit range")
    return ((y & 0xFFFF) << 16) | (x & 0xFFFF)


def wheel(screen: tuple[int, int], notch: int) -> tuple[Message, ...]:
    if notch not in (-1, 1):
        raise ValueError("probe sends exactly one wheel notch")
    return (Message(WM_MOUSEWHEEL, ((notch * 120) & 0xFFFF) << 16, _xy(*screen)),)


def escape(scan_code: int) -> tuple[Message, ...]:
    if not 1 <= scan_code <= 255:
        raise ValueError("invalid Escape scan code")
    down = 1 | (scan_code << 16)
    return (
        Message(WM_KEYDOWN, VK_ESCAPE, down),
        Message(WM_KEYUP, VK_ESCAPE, down | (1 << 30) | (1 << 31)),
    )


def drag(start: tuple[int, int], end: tuple[int, int]) -> tuple[Message, ...]:
    if start == end:
        raise ValueError("drag must move")
    # Short, finite diagnostic gesture; no raw-input hook or foreground fallback.
    path = [tuple(round(a + (b - a) * i / 6) for a, b in zip(start, end, strict=True)) for i in range(1, 7)]
    return (
        Message(WM_LBUTTONDOWN, MK_LBUTTON, _xy(*start), 0.04),
        *(Message(WM_MOUSEMOVE, MK_LBUTTON, _xy(*p), 0.04) for p in path),
        Message(WM_LBUTTONUP, 0, _xy(*end)),
    )


def dispatch_one(
    messages: tuple[Message, ...],
    check: Callable[[], None],
    post: Callable[[Message], bool],
    cleanup_allowed: Callable[[], bool],
    delay: Callable[[float], None] = sleep,
) -> int:
    """Abort on desktop/target changes. A held synthetic key/button gets one release."""
    count = 0
    pending_up: Message | None = None
    try:
        for m in messages:
            check()
            if not post(m):
                raise RuntimeError(f"MESSAGE_NOT_ACCEPTED: {m.msg:#x}")
            count += 1
            if m.msg == WM_KEYDOWN:
                pending_up = Message(WM_KEYUP, m.wparam, m.lparam | (3 << 30))
            elif m.msg == WM_LBUTTONDOWN:
                pending_up = Message(WM_LBUTTONUP, 0, m.lparam)
            elif m.msg == WM_MOUSEMOVE and pending_up is not None:
                pending_up = Message(WM_LBUTTONUP, 0, m.lparam)
            elif m.msg in (WM_KEYUP, WM_LBUTTONUP):
                pending_up = None
            if m.wait_after:
                delay(m.wait_after)
        check()
    finally:
        if pending_up is not None and cleanup_allowed():
            # Exactly one cleanup release to the same verified window. No re-press.
            post(pending_up)
    return count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("wheel", "drag", "escape"))
    parser.add_argument("--point", type=int, nargs=2, metavar=("X", "Y"))
    parser.add_argument("--end", type=int, nargs=2, metavar=("X", "Y"))
    parser.add_argument("--notch", type=int, choices=(-1, 1), default=1)
    parser.add_argument("--send-on-safe-page", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.action != "escape" and args.point is None:
        parser.error("wheel and drag require --point in game client coordinates")
    if args.action == "drag" and args.end is None:
        parser.error("drag requires --end in game client coordinates")
    if sys.platform != "win32":
        parser.error("native background input trial requires Windows")

    import ctypes
    from ctypes import wintypes

    from auto_game_unified.core.pc_window import Epic7PcWindow

    game = Epic7PcWindow()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    user32.MapVirtualKeyW.restype = wintypes.UINT
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    hwnd = game._find_window()
    rect = game._rect(hwnd)
    if user32.GetForegroundWindow() == hwnd:
        parser.error("game must not have foreground focus")
    desktop_window = user32.GetForegroundWindow()
    if not desktop_window:
        parser.error("cannot establish the pre-trial foreground window")

    def cursor() -> tuple[int, int]:
        p = wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(p)):
            raise ctypes.WinError(ctypes.get_last_error())
        return p.x, p.y

    desktop_cursor = cursor()

    def same_target() -> bool:
        try:
            return game._find_window() == hwnd and not game._user32.IsIconic(hwnd)
        except (RuntimeError, OSError):
            return False

    def check() -> None:
        if not same_target() or game._rect(hwnd) != rect:
            raise RuntimeError("TARGET_WINDOW_CHANGED")
        game._ensure_windowed(hwnd)
        if desktop_window != user32.GetForegroundWindow():
            raise RuntimeError("FOREGROUND_CHANGED")
        if desktop_cursor != cursor():
            raise RuntimeError("CURSOR_CHANGED")

    def checked(point: list[int]) -> tuple[int, int]:
        x, y = point
        if not (0 <= x < rect.width and 0 <= y < rect.height):
            parser.error("point is outside the game client")
        return x, y

    check()
    action: Action = args.action
    if action == "escape":
        plan = escape(user32.MapVirtualKeyW(VK_ESCAPE, 0))
    elif action == "wheel":
        x, y = checked(args.point)
        plan = wheel((rect.left + x, rect.top + y), args.notch)
    else:
        plan = drag(checked(args.point), checked(args.end))
    result = {
        "action": action,
        "target_window": hwnd,
        "original_foreground_window": desktop_window,
        "input_completed_perf_ns": None,
        "foreground_cursor_check": "sampled_between_messages_only",
        "visual_effect_verified": False,
        "sent": False,
        "messages": [asdict(m) for m in plan],
        "error": None,
    }
    if args.send_on_safe_page:
        try:
            dispatch_one(
                plan, check,
                lambda m: bool(user32.PostMessageW(hwnd, m.msg, m.wparam, m.lparam)),
                same_target,
            )
            result["sent"] = True
            result["input_completed_perf_ns"] = perf_counter_ns()
        except (RuntimeError, OSError) as error:
            result["error"] = f"{type(error).__name__}: {error}"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result["error"] is None else 1


Action = Literal["wheel", "drag", "escape"]

if __name__ == "__main__":
    raise SystemExit(main())
