"""Mock-native tests: byte order, lifetime, API failures and cleanup."""
import ctypes
from ctypes import wintypes
from unittest.mock import MagicMock

import numpy as np
import pytest

from auto_game_unified.core.pc_capture_gdi import GdiCapture, GdiCaptureError, is_invalid_rgb


def _backend():
    u, g = MagicMock(), MagicMock()
    storage = (ctypes.c_ubyte * 16)(1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16)

    def client_rect(_hwnd, pointer):
        rect = ctypes.cast(pointer, ctypes.POINTER(wintypes.RECT)).contents
        rect.right = rect.bottom = 2
        return 1

    def dib(_dc, _info, _usage, pointer, _section, _offset):
        ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))[0] = ctypes.addressof(storage)
        return 30

    u.GetClientRect.side_effect = client_rect
    u.GetDC.return_value = 10
    u.ReleaseDC.return_value = 1
    g.CreateCompatibleDC.return_value = 20
    g.CreateDIBSection.side_effect = dib
    g.SelectObject.return_value = 40
    g.BitBlt.return_value = 1
    g.GdiFlush.return_value = 1
    g.DeleteDC.return_value = 1
    g.DeleteObject.return_value = 1
    return GdiCapture(u, g), u, g, storage


def test_dib_capture_returns_top_down_owned_rgb():
    backend, u, g, storage = _backend()
    frame = backend.capture(1, 2, 2)
    expected = np.array([[[3, 2, 1], [7, 6, 5]], [[11, 10, 9], [15, 14, 13]]], dtype=np.uint8)
    np.testing.assert_array_equal(frame, expected)
    assert frame.flags.c_contiguous
    storage[0] = 255
    np.testing.assert_array_equal(frame, expected)
    assert [call[0] for call in g.mock_calls] == [
        "CreateCompatibleDC", "CreateDIBSection", "SelectObject", "BitBlt",
        "GdiFlush", "SelectObject", "DeleteDC", "DeleteObject",
    ]
    u.ReleaseDC.assert_called_once_with(1, 10)
    assert g.CreateDIBSection.restype is wintypes.HBITMAP


@pytest.mark.parametrize("api", ["BitBlt", "GdiFlush", "SelectObject"])
def test_failure_is_classified_and_resources_released(api):
    backend, u, g, _storage = _backend()
    getattr(g, api).return_value = 0
    with pytest.raises(GdiCaptureError, match=f"API_FAILURE:{api}"):
        backend.capture(1, 2, 2)
    g.DeleteDC.assert_called_once_with(20)
    g.DeleteObject.assert_called_once_with(30)
    u.ReleaseDC.assert_called_once_with(1, 10)
    if api != "GdiFlush":
        g.GdiFlush.assert_not_called()


def test_size_mismatch_refuses_capture_before_getdc():
    backend, u, g, _storage = _backend()
    with pytest.raises(GdiCaptureError, match="SIZE_MISMATCH"):
        backend.capture(1, 3, 2)
    u.GetDC.assert_not_called()
    g.BitBlt.assert_not_called()


def test_create_dib_failure_releases_dc():
    backend, u, g, _storage = _backend()
    g.CreateDIBSection.side_effect = None
    g.CreateDIBSection.return_value = 0
    with pytest.raises(GdiCaptureError, match="API_FAILURE:CreateDIBSection"):
        backend.capture(1, 2, 2)
    g.DeleteDC.assert_called_once_with(20)
    g.DeleteObject.assert_not_called()
    u.ReleaseDC.assert_called_once_with(1, 10)


def test_cleanup_failure_is_not_reported_as_success():
    backend, u, g, _storage = _backend()
    g.DeleteDC.return_value = 0
    with pytest.raises(GdiCaptureError, match="API_FAILURE:cleanup:DeleteDC"):
        backend.capture(1, 2, 2)
    u.ReleaseDC.assert_called_once_with(1, 10)

@pytest.mark.parametrize("rgb", [(0, 0, 0), (255, 255, 255), (10, 11, 12), (10, 10, 13), (255, 0, 0)])
def test_global_std_predicate_preserves_between_channel_variance(rgb):
    frame = np.tile(np.array(rgb, dtype=np.uint8), (31, 47, 1))
    assert is_invalid_rgb(frame) == (float(frame.std()) < 1.0)


def test_global_std_threshold_and_nearby_values():
    # Exactly std 1, plus just below and above; old NumPy path is the oracle.
    frame = np.zeros((20, 30, 3), dtype=np.uint8)
    frame[:, :15] = 2
    for value in (0, 1, 2, 3):
        candidate = frame.copy()
        candidate[0, 0, 0] = value
        assert is_invalid_rgb(candidate) == (float(candidate.std()) < 1.0)


def test_global_std_predicate_at_production_resolution():
    rng = np.random.default_rng(44)
    for delta in (1, 2, 3, 4, 5):
        frame = rng.integers(100, 101 + delta, (1080, 1920, 3), dtype=np.uint8)
        assert is_invalid_rgb(frame) == (float(frame.std()) < 1.0)


def test_cleanup_failure_keeps_the_primary_capture_reason():
    """清理失败不能把「抓帧在哪一步坏掉」盖掉。

    原实现里 finally 直接抛 cleanup 错误，BitBlt 的失败原因只剩在 __context__，
    日志上只看得见 DeleteDC —— 故障定性会跑偏（看着像句柄问题，实际是抓帧失败）。
    """
    backend, _u, g, _storage = _backend()
    g.BitBlt.return_value = 0
    g.DeleteDC.return_value = 0
    with pytest.raises(GdiCaptureError) as caught:
        backend.capture(1, 2, 2)
    assert "API_FAILURE:BitBlt" in caught.value.reason
    assert "cleanup:DeleteDC" in caught.value.reason
    assert caught.value.cleanup_failed is True


def test_cleanup_success_leaves_the_failure_retryable():
    backend, _u, g, _storage = _backend()
    g.BitBlt.return_value = 0
    with pytest.raises(GdiCaptureError) as caught:
        backend.capture(1, 2, 2)
    assert caught.value.reason == "API_FAILURE:BitBlt"
    assert caught.value.cleanup_failed is False
