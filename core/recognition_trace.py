"""Bounded route-local observations of actual recognition measurements."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
import math
from typing import Iterator, NotRequired, Protocol, TypedDict
from weakref import ReferenceType, ref

from auto_game_unified.core.frame_geometry import RENDER_SIZE, is_content_point, require_render_frame

MAX_EVENTS = 4096
MAX_FRAME_IDENTITIES = 64
CONTENT_PIXELS = "game_content_px"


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
    threshold: float | None
    score: float | None
    scale: float | None
    center: tuple[int, int] | None
    region: tuple[int, int, int, int] | None
    result: str
    frame: int | None
    details: NotRequired[dict[str, object]]
    coordinate_space: NotRequired[str]
    frame_size: NotRequired[tuple[int, int]]


class RecognitionTrace:
    def __init__(self) -> None:
        self.events: deque[RecognitionEvent] = deque(maxlen=MAX_EVENTS)
        self.frame: object | None = None
        self.sequence = 0
        self.frame_identities: deque[tuple[ReferenceType[object], int]] = deque(
            maxlen=MAX_FRAME_IDENTITIES
        )


_TRACE: ContextVar[RecognitionTrace | None] = ContextVar("recognition_trace", default=None)


@contextmanager
def recognition_scope() -> Iterator[RecognitionTrace]:
    trace = RecognitionTrace()
    token = _TRACE.set(trace)
    try:
        yield trace
    finally:
        _TRACE.reset(token)


def recognition_active() -> bool:
    return _TRACE.get() is not None


def note_frame(frame: object) -> None:
    trace = _TRACE.get()
    if trace is not None:
        trace.sequence += 1
        trace.frame = frame
        try:
            trace.frame_identities.append((ref(frame), trace.sequence))
        except TypeError:
            # Non-weak-referenceable objects can only be associated while current.
            pass


_TEMPLATE_SOURCES: dict[int, tuple[ReferenceType[object], str]] = {}


def register_template_source(template: object, path: str) -> None:
    """Associate the loaded array with its actual file without retaining the array."""
    key = id(template)
    def release(reference: ReferenceType[object]) -> None:
        current = _TEMPLATE_SOURCES.get(key)
        if current is not None and current[0] is reference:
            _TEMPLATE_SOURCES.pop(key, None)
    _TEMPLATE_SOURCES[key] = (ref(template, release), path)


def template_source(template: object | None) -> str | None:
    entry = _TEMPLATE_SOURCES.get(id(template))
    return entry[1] if entry is not None and entry[0]() is template else None


def record_match(name: str, method: str, threshold: float,
                 region: tuple[int, int, int, int] | None,
                 match: MatchMeasurement | None, *, frame: object,
                 template: object | None = None) -> None:
    trace = _TRACE.get()
    if trace is None:
        return
    score = float(match.score) if match is not None and math.isfinite(match.score) else None
    trace.events.append({
        "name": name, "method": method, "threshold": float(threshold),
        "score": score, "scale": float(match.scale) if match is not None else None,
        "center": match.center if match is not None else None, "region": region,
        "result": "unavailable" if score is None else ("hit" if score >= threshold else "below_threshold"),
        "frame": frame_id(frame),
        "details": {"template": template_source(template)},
    })


def record_observation(name: str, method: str, result: str, *,
                       frame: object, details: dict[str, object],
                       region: tuple[int, int, int, int] | None = None,
                       threshold: float | None = None,
                       score: float | None = None,
                       scale: float | None = None,
                       center: tuple[int, int] | None = None,
                       coordinate_space: str | None = None) -> None:
    trace = _TRACE.get()
    if trace is None:
        return
    identity = frame_id(frame)
    event: RecognitionEvent = {
        "name": name, "method": method, "threshold": threshold,
        "score": score if score is not None and math.isfinite(score) else None,
        "scale": scale if scale is not None and math.isfinite(scale) else None,
        "center": center, "region": region,
        "result": result, "frame": identity, "details": details,
    }
    if coordinate_space is not None:
        if coordinate_space != CONTENT_PIXELS or identity is None:
            raise ValueError("content observations require the registered capture frame")
        if not hasattr(frame, "shape") or not hasattr(frame, "dtype"):
            raise ValueError("content observations require the raw game RGB frame")
        require_render_frame(frame)
        if center is not None and not is_content_point(center):
            raise ValueError("center must lie inside game content")
        if region is not None:
            x, y, w, h = region
            if (not is_content_point((x, y)) or type(w) is not int or type(h) is not int
                    or min(w, h) < 1 or not is_content_point((x + w - 1, y + h - 1))):
                raise ValueError("region must lie inside game content")
        event["coordinate_space"] = CONTENT_PIXELS
        event["frame_size"] = RENDER_SIZE
    trace.events.append(event)


def frame_id(frame: object) -> int | None:
    trace = _TRACE.get()
    if trace is None or frame is None:
        return None
    if frame is trace.frame:
        return trace.sequence
    for captured, sequence in reversed(trace.frame_identities):
        if captured() is frame:
            return sequence
    return None


def recognition_snapshot() -> list[RecognitionEvent]:
    trace = _TRACE.get()
    return list(trace.events) if trace is not None else []
