"""Windows 宿主令牌查询的公共 ctypes 声明与当前进程提升状态。

PC 真实窗口的权限门槛由 core/pc_window.py 按宿主窗口所属进程执行；
模拟器 ADB 输入不受 Windows 窗口消息的 UIPI 限制。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

TOKEN_QUERY = 0x0008
#: TOKEN_INFORMATION_CLASS 里的 TokenElevation。用数字是因为 ctypes 没有现成常量。
TOKEN_ELEVATION = 20


def configure_host_token_queries() -> None:
    """把返回值类型写对。

    ⚠️ 不设 `restype` 时 ctypes 按 C `int`（32 位）返回句柄，64 位进程上会被截断 ——
    截断后的句柄不是 0，`if not handle` 看不出来，后面所有调用一起错。
    """
    if not hasattr(ctypes, "windll"):
        return
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [
        wintypes.DWORD,
        wintypes.BOOL,
        wintypes.DWORD,
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi32 = ctypes.windll.advapi32
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]


def _token_is_elevated(token: ctypes.c_void_p) -> bool | None:
    """读一个令牌的提权状态。读不到返回 `None`。"""
    elevation = wintypes.DWORD()
    returned = wintypes.DWORD()
    ok = ctypes.windll.advapi32.GetTokenInformation(
        token,
        TOKEN_ELEVATION,
        ctypes.byref(elevation),
        ctypes.sizeof(elevation),
        ctypes.byref(returned),
    )
    if not ok:
        return None
    return bool(elevation.value)


def current_process_elevated() -> bool:
    """本进程是不是以管理员身份运行的。查不到一律当「不是」—— 这是保守的一侧。"""
    if not hasattr(ctypes, "windll"):
        return False
    configure_host_token_queries()
    token = wintypes.HANDLE()
    if not ctypes.windll.advapi32.OpenProcessToken(
        ctypes.windll.kernel32.GetCurrentProcess(),
        TOKEN_QUERY,
        ctypes.byref(token),
    ):
        return False
    try:
        return _token_is_elevated(token) is True
    finally:
        ctypes.windll.kernel32.CloseHandle(token)


__all__ = ["configure_host_token_queries", "current_process_elevated"]
