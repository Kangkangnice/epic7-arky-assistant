"""Opt-in, per-capture telemetry. A measurement never changes frame acceptance."""

from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter_ns
from typing import Iterator, Literal

CapturePart = Literal[
    "weekly_rank", "date_change", "login_reward",
    "wgc_start", "wgc_wait", "wgc_validate", "wgc_convert", "wgc_retry",
    "callback", "runtime_guard", "adb_png", "adb_guarded", "decode",
]


@dataclass
class CaptureTiming:
    elapsed_ns: Counter[CapturePart] = field(default_factory=Counter)
    calls: Counter[CapturePart] = field(default_factory=Counter)
    transports: Counter[str] = field(default_factory=Counter)

    @contextmanager
    def collect(self) -> Iterator[None]:
        token = _active.set(self)
        try:
            yield
        finally:
            _active.reset(token)


_active: ContextVar[CaptureTiming | None] = ContextVar("capture_timing", default=None)


@contextmanager
def capture_part(part: CapturePart, *, transport: str | None = None) -> Iterator[None]:
    timing = _active.get()
    if timing is None:
        yield
        return
    start = perf_counter_ns()
    timing.calls[part] += 1
    if transport is not None:
        timing.transports[transport] += 1  # Attempts, not accepted frames.
    try:
        yield
    finally:
        timing.elapsed_ns[part] += perf_counter_ns() - start
