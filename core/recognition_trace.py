"""Bounded route-local observations of actual recognition measurements."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
import math
from typing import Iterator, Protocol, TypedDict

MAX_EVENTS = 4096


class MatchMeasurement(Protocol):
    @property
    def score(self) -> float: ...
    @property
    def scale(self) -> float: ...
    @property
    def center(self) -> tuple[int, int]: ...


class RecognitionEvent(TypedDict):
    name: str
    method: str
    threshold: float
    score: float | None
    scale: float | None
    center: tuple[int, int] | None
    region: tuple[int, int, int, int] | None
    result: str
    frame: int | None


class RecognitionTrace:
    def __init__(self) -> None:
        self.events: deque[RecognitionEvent] = deque(maxlen=MAX_EVENTS)
        self.frame: object | None = None
        self.sequence = 0


_TRACE: ContextVar[RecognitionTrace | None] = ContextVar("recognition_trace", default=None)


@contextmanager
def recognition_scope() -> Iterator[RecognitionTrace]:
    trace = RecognitionTrace()
    token = _TRACE.set(trace)
    try:
        yield trace
    finally:
        _TRACE.reset(token)


def note_frame(frame: object) -> None:
    trace = _TRACE.get()
    if trace is not None:
        trace.sequence += 1
        trace.frame = frame


def record_match(name: str, method: str, threshold: float,
                 region: tuple[int, int, int, int] | None,
                 match: MatchMeasurement | None, *, frame: object) -> None:
    trace = _TRACE.get()
    if trace is None:
        return
    score = float(match.score) if match is not None and math.isfinite(match.score) else None
    trace.events.append({
        "name": name, "method": method, "threshold": float(threshold),
        "score": score, "scale": float(match.scale) if match is not None else None,
        "center": match.center if match is not None else None, "region": region,
        "result": "unavailable" if score is None else ("hit" if score >= threshold else "below_threshold"),
        "frame": trace.sequence if frame is trace.frame else None,
    })


def frame_id(frame: object) -> int | None:
    trace = _TRACE.get()
    return trace.sequence if trace is not None and frame is trace.frame else None


def recognition_snapshot() -> list[RecognitionEvent]:
    trace = _TRACE.get()
    return list(trace.events) if trace is not None else []
