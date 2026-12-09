"""Offline-testable WGC freshness and recovery policy; not a production backend."""
from __future__ import annotations

from collections.abc import Callable
from math import isfinite
from time import monotonic
from typing import Protocol

from auto_game_unified.core.pc_capture_wgc import WgcCaptureError, WgcFrame


class ProbeSession(Protocol):
    def read_after(self, minimum_timespan: int, timeout: float) -> WgcFrame: ...
    def close(self) -> None: ...


class FreshFrameProbe:
    """Single-reader owner. Native clock conversion must be validated by the caller.

    open_session returns a started session for the same verified window, or raises.
    The wait budget is shared across both sessions; native start/close calls
    themselves are synchronous and must be timed separately on Windows.
    """

    def __init__(
        self,
        open_session: Callable[[], ProbeSession],
        source_now: Callable[[], int],
        *,
        max_age_ticks: int,
        max_rebuilds: int = 1,
        monotonic_now: Callable[[], float] = monotonic,
    ) -> None:
        if max_age_ticks <= 0 or max_rebuilds < 0:
            raise ValueError("invalid age/rebuild budget")
        self._open_session = open_session
        self._source_now = source_now
        self._max_age = max_age_ticks
        self._max_rebuilds = max_rebuilds
        self._now = monotonic_now
        self._session: ProbeSession | None = None
        self._last_delivered = -1
        self._rebuilds = 0
        self._closed = False

    @property
    def rebuilds(self) -> int:
        return self._rebuilds

    def read(
        self,
        *,
        after_input_ticks: int,
        timeout: float,
        initial_wait: float,
        expect_change: bool = False,
    ) -> WgcFrame:
        if self._closed:
            raise WgcCaptureError("PROBE_CLOSED")
        if (
            after_input_ticks < 0
            or not isfinite(timeout)
            or not isfinite(initial_wait)
            or not 0 < initial_wait <= timeout
        ):
            raise ValueError("invalid source barrier or wait budget")
        started = self._now()
        deadline = started + timeout
        initial_deadline = started + initial_wait
        floor = max(after_input_ticks, self._last_delivered)
        rebuilt = False
        while True:
            if self._session is None:
                self._session = self._open_session()
            stage_deadline = deadline if rebuilt or not expect_change else initial_deadline
            try:
                while (remaining := stage_deadline - self._now()) > 0:
                    frame = self._session.read_after(floor, remaining)
                    if self._now() >= stage_deadline:
                        break
                    stamp = frame.native_timespan
                    age = self._source_now() - stamp
                    if stamp > floor and 0 <= age <= self._max_age:
                        self._last_delivered = stamp
                        return frame
                    # Request the next candidate using the last accepted/input
                    # barrier; never make an untrusted timestamp the new floor.
            except WgcCaptureError as error:
                if str(error) != "NO_NEW_FRAME":
                    raise
            if (
                not expect_change or rebuilt
                or self._rebuilds >= self._max_rebuilds
                or self._now() >= deadline
            ):
                raise WgcCaptureError("NO_FRESH_FRAME")
            previous, self._session = self._session, None
            self._rebuilds += 1
            try:
                previous.close()
            except Exception:
                # Do not open another native session after teardown failed.
                self._closed = True
                raise
            rebuilt = True
            if self._now() >= deadline:
                raise WgcCaptureError("NO_FRESH_FRAME")

    def close(self) -> None:
        self._closed = True
        session, self._session = self._session, None
        if session is not None:
            session.close()

    def __enter__(self) -> FreshFrameProbe:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()
