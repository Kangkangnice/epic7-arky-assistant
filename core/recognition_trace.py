"""Bounded route-local observations of actual recognition measurements."""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import math
from typing import Iterator, NotRequired, Protocol, TypedDict
from weakref import ReferenceType, ref

import numpy as np

from auto_game_unified.core.frame_geometry import (
    ContentSearchRegion,
    RENDER_SIZE,
    PORTRAIT_SIZE,
    require_content_search,
    require_render_frame,
    require_portrait_frame,
)

MAX_EVENTS = 4096
MAX_FRAME_IDENTITIES = 64
CONTENT_PIXELS = "game_content_px"
PORTRAIT_PIXELS = "community_portrait_px"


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


@dataclass(frozen=True, slots=True)
class _ProjectedRecognitionWindow:
    patch: np.ndarray
    source: np.ndarray
    origin: tuple[int, int]
    size: tuple[int, int]


_PROJECTED_WINDOW: ContextVar[_ProjectedRecognitionWindow | None] = ContextVar(
    "projected_recognition_window", default=None,
)


@contextmanager
def trace_content_search(
    frame: np.ndarray, region: ContentSearchRegion,
) -> Iterator[np.ndarray]:
    """Read a strict ROI and attribute observations to its physical original frame."""
    require_content_search(frame, region)
    x, y, width, height = region.rect
    patch = frame[y:y + height, x:x + width]
    with _trace_window(frame, patch, (x, y), RENDER_SIZE) as pixels:
        yield pixels


@contextmanager
def _trace_window(
    source: np.ndarray, patch: np.ndarray, origin: tuple[int, int],
    size: tuple[int, int],
) -> Iterator[np.ndarray]:
    if size == RENDER_SIZE:
        require_render_frame(source)
    elif size == PORTRAIT_SIZE:
        require_portrait_frame(source)
    else:
        raise ValueError("trace window must use an original game frame")
    x, y = origin
    h, w = patch.shape[:2]
    if min(x,y) < 0 or min(w,h) <= 0 or x+w > size[0] or y+h > size[1]:
        raise ValueError("trace window outside original frame")
    expected = source[y:y+h, x:x+w]
    if (patch.shape != expected.shape or patch.strides != expected.strides
            or patch.ctypes.data != expected.ctypes.data or not np.shares_memory(patch, expected)):
        raise ValueError("trace window does not belong to its original frame")
    if not recognition_active() or frame_id(source) is None:
        yield patch
        return
    token = _PROJECTED_WINDOW.set(_ProjectedRecognitionWindow(patch, source, origin, size))
    try:
        yield patch
    finally:
        _PROJECTED_WINDOW.reset(token)


def _project_event(
    frame: object, event: RecognitionEvent,
) -> RecognitionEvent:
    projection = _PROJECTED_WINDOW.get()
    if projection is None or frame is not projection.patch:
        if isinstance(frame, np.ndarray) and frame.dtype == np.uint8 and event["frame"] is not None:
            if frame.shape == (*RENDER_SIZE[::-1], 3):
                event["coordinate_space"], event["frame_size"] = CONTENT_PIXELS, RENDER_SIZE
            elif frame.shape == (*PORTRAIT_SIZE[::-1], 3):
                event["coordinate_space"], event["frame_size"] = PORTRAIT_PIXELS, PORTRAIT_SIZE
        return event
    identity = frame_id(projection.source)
    if identity is None:
        return event
    dx, dy = projection.origin
    width, height = projection.size
    patch_height, patch_width = projection.patch.shape[:2]

    def original_point(point):
        if point is None:
            return None
        x, y = point
        if not (0 <= x < patch_width and 0 <= y < patch_height):
            return None
        x, y = x + dx, y + dy
        return (x, y) if 0 <= x < width and 0 <= y < height else None

    local_region = event["region"] or (0, 0, patch_width, patch_height)
    x, y, w, h = local_region
    x0, y0 = max(0, x + dx), max(0, y + dy)
    x1 = min(width, dx + patch_width, x + dx + w)
    y1 = min(height, dy + patch_height, y + dy + h)
    event["frame"] = identity
    event["center"] = original_point(event["center"])
    event["region"] = (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None
    event["coordinate_space"] = CONTENT_PIXELS if projection.size == RENDER_SIZE else PORTRAIT_PIXELS
    event["frame_size"] = projection.size
    details = event.get("details")
    if details is not None:
        details = dict(details)
        if "reference_size" in details:
            details["reference_size"] = projection.size
        if "candidate" in details:
            details["candidate"] = original_point(details["candidate"])
        if event["name"] == "literal_text" and isinstance(lines := details.get("lines"), list):
            details["lines"] = [
                {**line, "center": original_point(line.get("center"))}
                for line in lines
            ]
        event["details"] = details
    return event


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
    trace.events.append(_project_event(frame, {
        "name": name, "method": method, "threshold": float(threshold),
        "score": score, "scale": float(match.scale) if match is not None else None,
        "center": match.center if match is not None else None, "region": region,
        "result": "unavailable" if score is None else ("hit" if score >= threshold else "below_threshold"),
        "frame": frame_id(frame),
        "details": {"template": template_source(template)},
    }))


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
        if identity is None or not isinstance(frame, np.ndarray):
            raise ValueError("original observations require the registered capture frame")
        if coordinate_space == CONTENT_PIXELS:
            require_render_frame(frame)
            size = RENDER_SIZE
        elif coordinate_space == PORTRAIT_PIXELS:
            require_portrait_frame(frame)
            size = PORTRAIT_SIZE
        else:
            raise ValueError("unknown original frame direction")
        def point_in_frame(point):
            return (isinstance(point, tuple) and len(point) == 2
                    and all(type(v) is int for v in point)
                    and 0 <= point[0] < size[0] and 0 <= point[1] < size[1])
        if center is not None and not point_in_frame(center):
            raise ValueError("center must lie inside game content")
        if region is not None:
            x, y, w, h = region
            if (not point_in_frame((x, y)) or type(w) is not int or type(h) is not int
                    or min(w, h) < 1 or not point_in_frame((x + w - 1, y + h - 1))):
                raise ValueError("region must lie inside game content")
        event["coordinate_space"] = coordinate_space
        event["frame_size"] = size
    trace.events.append(_project_event(frame, event))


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
