"""Shared game-pixel geometry and projections from historical reference coordinates."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

RENDER_SIZE = (1920, 1080)
PORTRAIT_SIZE = (1080, 1920)
REFERENCE_SIZE = (1982, 1132)
LEGACY_TOP = 52


def to_render_point(point: tuple[int, int]) -> tuple[int, int] | None:
    """Translate a legacy canvas point; reject padding rather than clamp it."""
    x, y = point[0], point[1] - LEGACY_TOP
    width, height = RENDER_SIZE
    if 0 <= x < width and 0 <= y < height:
        return x, y
    return None


def render_view(legacy: np.ndarray) -> np.ndarray:
    """Return the physical game area of a verified-shape RGB legacy frame."""
    ref_w, ref_h = REFERENCE_SIZE
    if legacy.shape != (ref_h, ref_w, 3) or legacy.dtype != np.uint8:
        raise ValueError("expected legacy RGB canvas; no implicit resizing")
    width, height = RENDER_SIZE
    return legacy[LEGACY_TOP:LEGACY_TOP + height, :width]


def canonical_render_view(legacy: np.ndarray) -> np.ndarray | None:
    """Expose game pixels only when the compatibility canvas has truly blank margins."""
    try:
        content = render_view(legacy)
    except ValueError:
        return None
    right = RENDER_SIZE[0]
    if legacy[:LEGACY_TOP].any() or legacy[LEGACY_TOP:, right:].any():
        return None
    return content


def is_content_point(point: tuple[int, int]) -> bool:
    """Validate a sendable native pixel without rounding or mapping through legacy."""
    width, height = RENDER_SIZE
    return (
        len(point) == 2
        and all(type(value) is int for value in point)
        and 0 <= point[0] < width
        and 0 <= point[1] < height
    )


def to_legacy_point(point: tuple[int, int]) -> tuple[int, int] | None:
    """Translate a content point for callers still using legacy coordinates."""
    x, y = point
    width, height = RENDER_SIZE
    if 0 <= x < width and 0 <= y < height:
        return x, y + LEGACY_TOP
    return None


def point_for_capture(point: tuple[int, int], *, content_pixels: bool) -> tuple[int, int]:
    """Keep physical targets unchanged and project only for archived replays."""
    if not is_content_point(point):
        raise ValueError("point outside game content")
    return point if content_pixels else (point[0], point[1] + LEGACY_TOP)


@dataclass(frozen=True, slots=True)
class ContentROI:
    """A local pixel window and its origin in game coordinates, not desktop coordinates."""

    pixels: np.ndarray
    origin: tuple[int, int]

    def content_point(self, local: tuple[int, int]) -> tuple[int, int]:
        """Translate one ROI-local hit, rejecting points outside the crop or game."""
        x, y = local
        if (type(x) is not int or type(y) is not int
                or not 0 <= x < self.pixels.shape[1] or not 0 <= y < self.pixels.shape[0]):
            raise ValueError("point outside search region")
        point = (self.origin[0] + x, self.origin[1] + y)
        if not is_content_point(point):
            raise ValueError("point outside game content")
        return point


def crop_at_content_region(
    legacy_frame: np.ndarray, region: tuple[int, int, int, int],
) -> tuple[np.ndarray, tuple[int, int]]:
    """Read a content rectangle and return its legacy origin for downstream consumers."""
    x, y, width, height = region
    origin = to_legacy_point((x, y))
    if (
        origin is None or min(width, height) <= 0
        or x + width > RENDER_SIZE[0] or y + height > RENDER_SIZE[1]
    ):
        raise ValueError("region must lie inside game content")
    try:
        content = render_view(legacy_frame)
    except ValueError:
        # Noncanonical archives keep their original legacy slice.
        left, top = origin
        return legacy_frame[top:top + height, left:left + width], origin
    return content[y:y + height, x:x + width], origin


def clip_legacy_region_to_render(
    region: tuple[int, int, int, int],
) -> tuple[int, int, int, int] | None:
    """Translate a supported legacy rectangle and intersect it with game content."""
    x, y, w, h = region
    ref_w, ref_h = REFERENCE_SIZE
    if min(x, y) < 0 or min(w, h) <= 0 or x + w > ref_w or y + h > ref_h:
        return None
    render_w, render_h = RENDER_SIZE
    top = y - LEGACY_TOP
    x1, y0, y1 = min(render_w, x + w), max(0, top), min(render_h, top + h)
    if x1 <= x or y1 <= y0:
        return None
    return x, y0, x1 - x, y1 - y0


def crop_at_legacy_region(
    legacy_frame: np.ndarray, region: tuple[int, int, int, int],
) -> np.ndarray:
    """Use content for interior crops; preserve the full legacy slice otherwise."""
    x, y, width, height = region
    content_region = clip_legacy_region_to_render(region)
    if content_region is not None and content_region[2:] == (width, height):
        return crop_at_content_region(legacy_frame, content_region)[0]
    return legacy_frame[y:y + height, x:x + width]


def require_render_frame(render: np.ndarray) -> None:
    """Validate a raw 1920×1080 RGB game buffer without allocation or resizing."""
    width, height = RENDER_SIZE
    if render.shape != (height, width, 3) or render.dtype != np.uint8:
        raise ValueError("expected raw game RGB frame; no implicit resizing")


def require_portrait_frame(frame: np.ndarray) -> None:
    """Validate the explicitly selected original portrait capture."""
    width, height = PORTRAIT_SIZE
    if not isinstance(frame, np.ndarray) or frame.shape != (height, width, 3) or frame.dtype != np.uint8:
        raise ValueError("expected original portrait RGB frame")


def render_roi_for_legacy_region(
    render: np.ndarray, region: tuple[int, int, int, int], *,
    clip_reference: bool = False,
) -> ContentROI | None:
    """Expose only captured pixels, including for searches crossing an edge."""
    require_render_frame(render)
    if clip_reference:
        x, y, w, h = region
        ref_w, ref_h = REFERENCE_SIZE
        region = (x, y, min(w, ref_w - x), min(h, ref_h - y))
    clipped = clip_legacy_region_to_render(region)
    if clipped is None:
        return None
    x, y, w, h = clipped
    patch = render[y:y + h, x:x + w]
    patch.setflags(write=False)
    return ContentROI(patch, (x, y))


def visible_reference_region(
    region: tuple[int, int, int, int],
) -> tuple[int, int, int, int]:
    """Bound an older route's search and local hit origin to the same visible pixels."""
    x, y, w, h = region
    top = max(y, LEGACY_TOP)
    width = min(x + w, RENDER_SIZE[0]) - x
    height = min(y + h, LEGACY_TOP + RENDER_SIZE[1]) - top
    if min(x, y) < 0 or min(width, height) <= 0:
        raise ValueError("reference window is outside the original game content")
    return x, top, width, height


def compatible_render_roi(
    legacy: np.ndarray, region: tuple[int, int, int, int],
) -> ContentROI | None:
    """Read the exact archived slice only when its historical margins are blank."""
    try:
        render_view(legacy)
    except ValueError:
        return None
    if clip_legacy_region_to_render(region) is None:
        return None
    x, y, w, h = region
    patch = legacy[y:y + h, x:x + w]
    if ((y < LEGACY_TOP and patch[:LEGACY_TOP - y].any())
            or (x + w > RENDER_SIZE[0] and patch[:, RENDER_SIZE[0] - x:].any())):
        return None
    patch.setflags(write=False)
    return ContentROI(patch, (x, y - LEGACY_TOP))


@dataclass(frozen=True, slots=True)
class ContentSearchRegion:
    """A fully visible ROI in physical game pixels; no legacy padding."""

    rect: tuple[int, int, int, int]

    def __post_init__(self) -> None:
        if (not isinstance(self.rect, tuple) or len(self.rect) != 4
                or any(type(value) is not int for value in self.rect)):
            raise ValueError("content search region must be a four-integer rectangle")
        x, y, w, h = self.rect
        if (not is_content_point((x, y)) or min(w, h) <= 0
                or not is_content_point((x + w - 1, y + h - 1))):
            raise ValueError("search rectangle must lie inside game content")

    @classmethod
    def from_legacy(cls, rect: tuple[int, int, int, int]) -> ContentSearchRegion:
        """Map a complete legacy pixel window without silently removing edge pixels."""
        native = clip_legacy_region_to_render(rect)
        if native is None or native[2:] != rect[2:]:
            raise ValueError("legacy search rectangle intersects canvas padding")
        return cls(native)


def require_content_search(frame: np.ndarray, region: ContentSearchRegion) -> None:
    require_render_frame(frame)
    if not isinstance(region, ContentSearchRegion):
        raise TypeError("content search requires an explicit ContentSearchRegion")


def read_content_roi(render: np.ndarray, region: ContentSearchRegion) -> ContentROI:
    """Read a fully visible window in original pixels, without scaling or padding."""
    require_content_search(render, region)
    x, y, width, height = region.rect
    pixels = render[y:y + height, x:x + width]
    pixels.setflags(write=False)
    return ContentROI(pixels, (x, y))
