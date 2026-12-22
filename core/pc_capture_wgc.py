"""Window-scoped WGC session used by PC background capture.

Each request waits for a fresh callback. Native timestamps order captured
frames; callers verify action receipts separately from frame freshness.
"""
from __future__ import annotations

from dataclasses import dataclass
import importlib
import importlib.metadata
import re
from pathlib import Path
from threading import Condition
from time import monotonic, perf_counter_ns
from typing import Any, Callable

import numpy as np


class WgcCaptureError(RuntimeError):
    pass


class WgcStartupError(WgcCaptureError):
    """A startup phase and native status, not a diagnosis of the underlying device."""

    def __init__(self, phase: str, cause: Exception) -> None:
        self.phase = phase
        code = getattr(cause, "hresult", None)
        if not isinstance(code, int):
            code = getattr(cause, "winerror", None)
        # The pinned binding raises plain Exception with the Win32 status at the end.
        tail = re.search(r"\((0x[0-9a-fA-F]{8})\)\s*$", str(cause))
        self.native_status = (f"0x{code & 0xffffffff:08X}" if isinstance(code, int)
                              else f"0x{int(tail[1], 16):08X}" if tail else None)
        self.native_type = type(cause).__name__
        frame = cause.__traceback__
        while frame is not None and frame.tb_next is not None:
            frame = frame.tb_next
        self.native_source = None
        if frame is not None:
            origin = frame.tb_frame.f_code
            self.native_source = f"{Path(origin.co_filename).name}:{frame.tb_lineno} {origin.co_name}"
        super().__init__(f"无法启动 WGC 后台截图会话（{phase}）：{cause}")

    @property
    def may_recreate_device(self) -> bool:
        # DXGI_ERROR_DEVICE_REMOVED and DXGI_ERROR_DEVICE_RESET.
        return self.phase == "native_start" and self.native_status in {"0x887A0005", "0x887A0007"}


class _OwnedCapture:
    """Own the pinned wrapper, whose native callbacks hold bound methods of that wrapper."""

    def __init__(self, backend: Any) -> None:
        self.backend = backend

    def event(self, callback: Callable[..., Any]) -> Any:
        return self.backend.event(callback)

    def start_free_threaded(self) -> Any:
        return self.backend.start_free_threaded()

    def release(self) -> None:
        # Drop Python -> native ownership after stop, or a start that returned no control.
        # Leaving handlers callable lets a late callback observe the closed session.
        self.backend.capture = None


def client_rgb(
    bgra: np.ndarray, bounds: tuple[int, int, int, int],
    origin: tuple[int, int], size: tuple[int, int],
) -> np.ndarray:
    """Crop physical client pixels from the DWM visible frame, without scaling."""
    left, top, right, bottom = bounds
    x, y = origin[0] - left, origin[1] - top
    width, height = size
    if (bgra.shape != (bottom - top, right - left, 4) or x < 0 or y < 0
            or x + width > bgra.shape[1] or y + height > bgra.shape[0]):
        raise WgcCaptureError("WGC 窗口帧与客户区尺寸不符")
    return np.ascontiguousarray(bgra[y:y + height, x:x + width, 2::-1])


@dataclass(frozen=True)
class WgcFrame:
    bgra: np.ndarray
    native_timespan: int
    sequence: int
    arrival_ns: int


def _candidate_factory(**kwargs: Any) -> Any:
    try:
        version = importlib.metadata.version("windows-capture")
        if version != "2.0.1":
            raise WgcCaptureError(f"BACKEND_UNSUPPORTED: windows-capture {version}")
        module = importlib.import_module("windows_capture")
        return _OwnedCapture(module.WindowsCapture(**kwargs))
    except (ImportError, importlib.metadata.PackageNotFoundError) as error:
        raise WgcCaptureError("BACKEND_UNSUPPORTED: windows-capture 2.0.1") from error


class WgcSession:
    """One reader per window, retaining only the frame requested by that reader."""

    def __init__(self, hwnd: int, factory: Callable[..., Any] = _candidate_factory) -> None:
        if hwnd <= 0:
            raise ValueError("WGC requires an explicit nonzero target HWND")
        self.hwnd = hwnd
        self._factory = factory
        self._condition = Condition()
        self._control: Any = None
        self._capture: Any = None
        self._started = False
        self._closed = False
        self._reading = False
        self._pending = False
        self._latest: WgcFrame | None = None
        self._error: str | None = None
        self._minimum_timespan = -1
        self._requested_at_ns = 0
        self._last_timespan = -1
        self._sequence = 0

    @property
    def active(self) -> bool:
        with self._condition:
            return not self._closed and self._control is not None

    def start(self) -> None:
        with self._condition:
            if self._closed or self._started:
                raise WgcCaptureError("SESSION_STATE: cannot restart the same session")
            self._started = True
        capture = None
        control = None
        phase = "construct"
        try:
            capture = self._factory(window_hwnd=self.hwnd, cursor_capture=False)
            phase = "register"
            self._register_handlers(capture)
            phase = "native_start"
            control = capture.start_free_threaded()
            if control is None:
                raise RuntimeError("WGC 未返回会话控制器")
        except Exception as error:
            self.close()
            self._release(capture, control)
            raise WgcStartupError(phase, error) from error
        with self._condition:
            if not self._closed:
                self._capture, self._control = capture, control
                return
        # on_closed or close() may run before the native start returns a control.
        self._release(capture, control)
        raise WgcCaptureError("SESSION_LOST")

    def _register_handlers(self, capture: Any) -> None:

        @capture.event
        def on_frame_arrived(frame: Any, _control: Any) -> None:
            arrived = perf_counter_ns()
            with self._condition:
                if self._closed:
                    return
                timespan = int(frame.timespan)
                if timespan <= self._last_timespan:
                    return
                self._last_timespan = timespan
                self._sequence += 1
                if (not self._pending or arrived < self._requested_at_ns
                        or timespan <= self._minimum_timespan):
                    return
                source = frame.frame_buffer
                if (
                    not isinstance(source, np.ndarray)
                    or source.dtype != np.uint8
                    or source.shape != (frame.height, frame.width, 4)
                    or frame.width <= 0
                    or frame.height <= 0
                ):
                    self._error = "INVALID_FRAME_FORMAT"
                else:
                    # Never hold a native mapped view after the callback.
                    self._latest = WgcFrame(
                        source.copy(order="C"), timespan, self._sequence, arrived
                    )
                self._pending = False
                self._condition.notify_all()

        @capture.event
        def on_closed() -> None:
            with self._condition:
                self._closed = True
                self._pending = False
                self._latest = None
                self._condition.notify_all()

    def read_after(self, minimum_timespan: int, timeout: float) -> WgcFrame:
        """Wait for an event newer than the supplied native timestamp.

        Static windows may not emit a new event; timeout is a real outcome,
        not a license to return a stale frame. One caller owns each request.
        """
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        deadline = monotonic() + timeout
        with self._condition:
            if self._closed or self._control is None:
                raise WgcCaptureError("SESSION_LOST")
            if self._reading:
                raise WgcCaptureError("SESSION_STATE: concurrent reader")
            self._reading = True
            self._requested_at_ns = perf_counter_ns()
            self._pending = True
            self._latest = None
            self._error = None
            self._minimum_timespan = max(minimum_timespan, self._last_timespan)
            self._condition.notify_all()
            try:
                while True:
                    if self._closed:
                        raise WgcCaptureError("SESSION_LOST")
                    if self._error is not None:
                        raise WgcCaptureError(self._error)
                    if self._latest is not None:
                        return self._latest
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise WgcCaptureError("NO_NEW_FRAME")
                    self._condition.wait(remaining)
            finally:
                self._reading = False
                self._pending = False
                self._latest = None

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._pending = False
            self._latest = None
            self._condition.notify_all()
            capture, control = self._capture, self._control
            self._capture = self._control = None
        self._release(capture, control)

    @staticmethod
    def _release(capture: Any, control: Any) -> None:
        # Never wait for the native worker while holding the callback condition.
        try:
            if control is not None and not control.is_finished():
                control.stop()
        finally:
            release = getattr(capture, "release", None)
            if release is not None:
                release()

    def __enter__(self) -> WgcSession:
        self.start()
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()
