"""Pure fake-callback tests; these do not claim WGC native compatibility."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from auto_game_unified.core.pc_capture_wgc import WgcCaptureError, WgcSession


class _FakeCapture:
    def __init__(self):
        self.control = MagicMock()
        self.control.is_finished.return_value = False
        self.handlers = {}

    def event(self, handler):
        self.handlers[handler.__name__] = handler
        return handler

    def start_free_threaded(self):
        return self.control

    def emit(self, timespan, array):
        self.handlers["on_frame_arrived"](
            SimpleNamespace(timespan=timespan, frame_buffer=array,
                            height=array.shape[0], width=array.shape[1]),
            None,
        )


def _session():
    native = _FakeCapture()
    factory = MagicMock(return_value=native)
    return WgcSession(123, factory), native, factory


def _wait_pending(session):
    with session._condition:
        assert session._condition.wait_for(lambda: session._pending, timeout=2)


def test_wgc_never_returns_pre_request_frame_on_timeout():
    session, native, factory = _session()
    with session:
        factory.assert_called_once_with(window_hwnd=123, cursor_capture=False)
        native.emit(10, np.zeros((2, 2, 4), dtype=np.uint8))
        with pytest.raises(WgcCaptureError, match="NO_NEW_FRAME"):
            session.read_after(-1, 0.01)
    native.control.stop.assert_called_once()


def test_wgc_discards_old_native_timestamps_and_owns_frame():
    session, native, _factory = _session()
    data = np.full((2, 2, 4), 7, dtype=np.uint8)
    with session, ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(session.read_after, 20, 2)
        _wait_pending(session)
        native.emit(19, data)
        assert not future.done()
        native.emit(20, data)
        assert not future.done()
        native.emit(21, data)
        frame = future.result(timeout=2)
        data[:] = 255
        assert frame.native_timespan == 21
        assert np.all(frame.bgra == 7)


def test_wgc_close_invalidates_pending_request():
    session, native, _factory = _session()
    with session, ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(session.read_after, -1, 2)
        _wait_pending(session)
        native.handlers["on_closed"]()
        with pytest.raises(WgcCaptureError, match="SESSION_LOST"):
            future.result(timeout=2)


def test_wgc_rejects_invalid_format():
    session, native, _factory = _session()
    with session, ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(session.read_after, -1, 2)
        _wait_pending(session)
        native.emit(1, np.zeros((2, 2, 3), dtype=np.uint8))
        with pytest.raises(WgcCaptureError, match="INVALID_FRAME_FORMAT"):
            future.result(timeout=2)


def test_wgc_client_crop_uses_visible_frame_origin_and_preserves_rgb():
    from auto_game_unified.core.pc_capture_wgc import client_rgb

    frame = np.zeros((1119, 1922, 4), np.uint8)
    frame[38, 1] = (11, 33, 66, 255)
    bounds = (433, 164, 2355, 1283)
    rgb = client_rgb(frame, bounds, (434, 202), (1920, 1080))
    assert rgb.shape == (1080, 1920, 3)
    assert tuple(rgb[0, 0]) == (66, 33, 11)
    with pytest.raises(WgcCaptureError):
        client_rgb(frame, (425, 164, 2363, 1291), (434, 202), (1920, 1080))
    with pytest.raises(WgcCaptureError):
        client_rgb(frame, bounds, (435, 205), (1920, 1080))


def test_wgc_rejects_queued_callback_but_accepts_identical_pixels_from_new_frame(monkeypatch):
    from auto_game_unified.core import pc_capture_wgc

    # Timestamps in the callback's queue and the native frame are separate:
    # an event which entered before the second request may still have a new
    # native timestamp, but cannot attest to that second capture.
    ticks = iter((100, 110, 200, 190, 210))
    monkeypatch.setattr(pc_capture_wgc, "perf_counter_ns", lambda: next(ticks))
    session, native, _factory = _session()
    pixels = np.full((2, 2, 4), 7, dtype=np.uint8)
    with session, ThreadPoolExecutor(max_workers=1) as executor:
        assert session.active
        first = executor.submit(session.read_after, -1, 2)
        _wait_pending(session)
        native.emit(10, pixels)
        first_frame = first.result(timeout=2)
        second = executor.submit(session.read_after, -1, 2)
        _wait_pending(session)
        native.emit(11, pixels)
        assert not second.done()
        native.emit(12, pixels)
        second_frame = second.result(timeout=2)
        assert second_frame.native_timespan == 12
        assert second_frame.sequence > first_frame.sequence
        assert np.array_equal(first_frame.bgra, second_frame.bgra)
    assert not session.active
