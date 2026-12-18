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
    REFERENCE_SIZE,
    RENDER_SIZE,
    is_content_point,
    render_roi_for_legacy_region,
    render_view,
    require_content_search,
    require_render_frame,
)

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


@dataclass(frozen=True, slots=True)
class _ProjectedRecognitionWindow:
    patch: np.ndarray
    source: np.ndarray
    origin: tuple[int, int]
    size: tuple[int, int]
    content: bool


_PROJECTED_WINDOW: ContextVar[_ProjectedRecognitionWindow | None] = ContextVar(
    "projected_recognition_window", default=None,
)


def require_reference_window_source(source: np.ndarray, render: np.ndarray) -> None:
    """Verify an original capture or the exact content view of the supplied frame."""
    require_render_frame(render)
    if source is render:
        return
    expected = render_view(source)
    if (
        expected.shape != render.shape or expected.strides != render.strides
        or expected.ctypes.data != render.ctypes.data or not np.shares_memory(expected, render)
    ):
        raise ValueError("reference window source does not own the original game pixels")


@contextmanager
def trace_reference_window(
    source: np.ndarray,
    render: np.ndarray,
    region: tuple[int, int, int, int],
) -> Iterator[np.ndarray]:
    """Make and attribute one bounded reference ROI, not an arbitrary array alias.

    The patch is constructed here from the exact capture or its direct content
    view. Only this patch identity participates and only until the reader exits.
    """
    require_reference_window_source(source, render)
    native = source is render
    roi = render_roi_for_legacy_region(render, region)
    if roi is None:
        raise ValueError("reference window is outside the original game content")
    x, y, w, h = region
    if not native and (roi.origin[1] < 0 or x + w > RENDER_SIZE[0]):
        if not np.array_equal(roi.pixels, source[y:y+h, x:x+w]):
            raise ValueError("reference window crosses noncanonical legacy padding")
    origin = roi.origin if native else region[:2]
    size = RENDER_SIZE if native else REFERENCE_SIZE
    with _trace_window(source, roi.pixels, origin, size, native) as patch:
        yield patch


@contextmanager
def trace_content_search(
    frame: np.ndarray, region: ContentSearchRegion,
) -> Iterator[np.ndarray]:
    """Read a strict original ROI and attribute observations without recreating padding."""
    require_content_search(frame, region)
    x, y, width, height = region.rect
    patch = frame[y:y + height, x:x + width]
    with _trace_window(frame, patch, (x, y), RENDER_SIZE, True) as pixels:
        yield pixels


@contextmanager
def _trace_window(
    source: np.ndarray, patch: np.ndarray, origin: tuple[int, int],
    size: tuple[int, int], content: bool,
) -> Iterator[np.ndarray]:
    if not recognition_active() or frame_id(source) is None:
        yield patch
        return
    token = _PROJECTED_WINDOW.set(_ProjectedRecognitionWindow(patch, source, origin, size, content))
    try:
        yield patch
    finally:
        _PROJECTED_WINDOW.reset(token)


def _project_event(
    frame: object, event: RecognitionEvent,
) -> RecognitionEvent:
    projection = _PROJECTED_WINDOW.get()
    if projection is None or frame is not projection.patch:
        return event
    identity = frame_id(projection.source)
    if identity is None:
        return event
    dx, dy = projection.origin
    width, height = projection.size
    patch_height, patch_width = projection.patch.shape[:2]

    def canvas_point(point):
        if point is None:
            return None
        x, y = point
        if not (0 <= x < patch_width and 0 <= y < patch_height):
            return None
        x, y = x + dx, y + dy
        return (x, y) if 0 <= x < width and 0 <= y < height else None

    old_region = event["region"] or (0, 0, patch_width, patch_height)
    x, y, w, h = old_region
    x0, y0 = max(0, x + dx), max(0, y + dy)
    x1 = min(width, dx + patch_width, x + dx + w)
    y1 = min(height, dy + patch_height, y + dy + h)
    event["frame"] = identity
    event["center"] = canvas_point(event["center"])
    event["region"] = (x0, y0, x1 - x0, y1 - y0) if x1 > x0 and y1 > y0 else None
    if projection.content:
        event["coordinate_space"] = CONTENT_PIXELS
        event["frame_size"] = RENDER_SIZE
    details = event.get("details")
    if details is not None:
        details = dict(details)
        if "reference_size" in details:
            details["reference_size"] = projection.size
        if "candidate" in details:
            details["candidate"] = canvas_point(details["candidate"])
        if event["name"] == "literal_text" and isinstance(lines := details.get("lines"), list):
            details["lines"] = [
                {**line, "center": canvas_point(line.get("center"))}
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
        if coordinate_space != CONTENT_PIXELS or identity is None:
            raise ValueError("content observations require the registered capture frame")
        if not isinstance(frame, np.ndarray):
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
