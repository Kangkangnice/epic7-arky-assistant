"""PC-only GDI capture; no foreground activation or borrowed frame lifetime."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
from typing import Any

import cv2
import numpy as np

_SRCCOPY = 0x00CC0020
_CAPTUREBLT = 0x40000000
_HGDI_ERROR = ctypes.c_void_p(-1).value


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("width", wintypes.LONG),
        ("height", wintypes.LONG),
        ("planes", wintypes.WORD),
        ("bit_count", wintypes.WORD),
        ("compression", wintypes.DWORD),
        ("size_image", wintypes.DWORD),
        ("x_pixels_per_meter", wintypes.LONG),
        ("y_pixels_per_meter", wintypes.LONG),
        ("colors_used", wintypes.DWORD),
        ("colors_important", wintypes.DWORD),
    ]


class _BitmapInfo(ctypes.Structure):
    _fields_ = [("header", _BitmapInfoHeader), ("colors", wintypes.DWORD * 1)]


class GdiCaptureError(RuntimeError):
    """A capture failure identified by API stage, not inferred game state."""

    def __init__(self, reason: str, *, cleanup_failed: bool = False) -> None:
        self.reason = reason
        # 清理失败意味着可能已经泄漏句柄；调用方必须硬停，不能当成可重试的坏帧。
        self.cleanup_failed = cleanup_failed
        super().__init__(reason)


def _signature(api: Any, args: list[Any], result: Any) -> None:
    api.argtypes = args
    api.restype = result


def _selected(handle: Any) -> bool:
    return bool(handle) and handle != _HGDI_ERROR


def is_invalid_rgb(frame: np.ndarray) -> bool:
    """Retain the original global RGB std < 1.0 test without a float64 image.

    Per-channel within-group variance alone is insufficient (solid red, for
    example, has zero variance within each channel but nonzero global variance).
    Combine within- and between-channel variance. At the threshold use the
    original implementation so floating-point rounding cannot flip the decision.
    """
    means, deviations = cv2.meanStdDev(frame)
    center = float(means.mean())
    variance = float(np.mean(deviations * deviations + (means - center) ** 2))
    if abs(variance - 1.0) <= 1e-7:
        return float(frame.std()) < 1.0
    return variance < 1.0


class GdiCapture:
    """Bind Win32 signatures once. Each capture owns and releases its native resources.

    The synchronous copy prevents later captures from overwriting a returned frame.
    Persistent DC/bitmap reuse requires an explicit owner/close contract; do not
    introduce process-lifetime handles before that contract is wired.
    """

    def __init__(self, user32: Any, gdi32: Any = None) -> None:
        self._user32 = user32
        self._gdi32 = gdi32 if gdi32 is not None else ctypes.WinDLL("gdi32", use_last_error=True)
        u, g = self._user32, self._gdi32
        _signature(u.GetClientRect, [wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL)
        _signature(u.GetDC, [wintypes.HWND], wintypes.HDC)
        _signature(u.ReleaseDC, [wintypes.HWND, wintypes.HDC], ctypes.c_int)
        _signature(g.CreateCompatibleDC, [wintypes.HDC], wintypes.HDC)
        _signature(g.CreateDIBSection, [
            wintypes.HDC, ctypes.POINTER(_BitmapInfo), wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
        ], wintypes.HBITMAP)
        _signature(g.SelectObject, [wintypes.HDC, wintypes.HANDLE], wintypes.HANDLE)
        _signature(g.BitBlt, [
            wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
        ], wintypes.BOOL)
        _signature(g.GdiFlush, [], wintypes.BOOL)
        _signature(g.DeleteDC, [wintypes.HDC], wintypes.BOOL)
        _signature(g.DeleteObject, [wintypes.HANDLE], wintypes.BOOL)

    def capture(self, hwnd: int, width: int, height: int) -> np.ndarray:
        u, g = self._user32, self._gdi32
        client = wintypes.RECT()
        if not u.GetClientRect(hwnd, ctypes.byref(client)):
            raise GdiCaptureError("API_FAILURE:GetClientRect")
        if (client.right - client.left, client.bottom - client.top) != (width, height):
            raise GdiCaptureError("SIZE_MISMATCH")
        dc = u.GetDC(hwnd)
        if not dc:
            raise GdiCaptureError("API_FAILURE:GetDC")

        memory_dc = bitmap = previous = None
        cleanup: list[str] = []
        try:
            memory_dc = g.CreateCompatibleDC(dc)
            if not memory_dc:
                raise GdiCaptureError("API_FAILURE:CreateCompatibleDC")
            info = _BitmapInfo()
            info.header.size = ctypes.sizeof(_BitmapInfoHeader)
            info.header.width = width
            info.header.height = -height  # top-down BGRA, no vertical flip
            info.header.planes = 1
            info.header.bit_count = 32
            bits = ctypes.c_void_p()
            bitmap = g.CreateDIBSection(memory_dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
            if not bitmap or not bits.value:
                raise GdiCaptureError("API_FAILURE:CreateDIBSection")
            previous = g.SelectObject(memory_dc, bitmap)
            if not _selected(previous):
                raise GdiCaptureError("API_FAILURE:SelectObject")
            if not g.BitBlt(memory_dc, 0, 0, width, height, dc, 0, 0, _SRCCOPY | _CAPTUREBLT):
                raise GdiCaptureError("API_FAILURE:BitBlt")
            # Microsoft requires synchronization before CPU access to DIB bits.
            if not g.GdiFlush():
                raise GdiCaptureError("API_FAILURE:GdiFlush")
            address = bits.value
            assert address is not None
            storage = (ctypes.c_ubyte * (width * height * 4)).from_address(address)
            bgra = np.ctypeslib.as_array(storage).reshape(height, width, 4)
            # Negative stride forces a detached contiguous RGB copy before DeleteObject.
            return np.ascontiguousarray(bgra[:, :, :3][:, :, ::-1])
        finally:
            # Delete the DC before the bitmap even if deselection failed; never
            # delete a still-selected bitmap while its DC is alive.
            safe_to_delete_bitmap = not _selected(previous)
            if memory_dc:
                if _selected(previous):
                    safe_to_delete_bitmap = _selected(g.SelectObject(memory_dc, previous))
                    if not safe_to_delete_bitmap:
                        cleanup.append("SelectObjectRestore")
                if g.DeleteDC(memory_dc):
                    safe_to_delete_bitmap = True
                else:
                    cleanup.append("DeleteDC")
            if bitmap:
                if not safe_to_delete_bitmap:
                    cleanup.append("BitmapStillSelected")
                elif not g.DeleteObject(bitmap):
                    cleanup.append("DeleteObject")
            if not u.ReleaseDC(hwnd, dc):
                cleanup.append("ReleaseDC")
            if cleanup:
                detail = "API_FAILURE:cleanup:" + ",".join(cleanup)
                # finally 里直接抛 cleanup 错误会把原始失败原因盖掉，日志只剩
                # DeleteDC，故障定性会跑偏。保留主因，由 cleanup_failed 决定硬停。
                primary = sys.exc_info()[1]
                if primary is not None:
                    reason = getattr(primary, "reason", str(primary))
                    raise GdiCaptureError(
                        f"{reason};{detail}", cleanup_failed=True
                    ) from primary
                raise GdiCaptureError(detail, cleanup_failed=True)
