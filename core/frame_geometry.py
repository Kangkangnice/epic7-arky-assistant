"""Strict original game RGB frame geometry and physical-pixel search regions."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

RENDER_SIZE = (1920, 1080)
PORTRAIT_SIZE = (1080, 1920)


def is_content_point(point: tuple[int, int]) -> bool:
    """Validate a sendable physical landscape point without rounding."""
    width, height = RENDER_SIZE
    return (
        isinstance(point, tuple) and len(point) == 2
        and all(type(value) is int for value in point)
        and 0 <= point[0] < width
        and 0 <= point[1] < height
    )


@dataclass(frozen=True, slots=True)
class ContentROI:
    """A local exact pixel window and its origin in game coordinates."""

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


def require_render_frame(render: np.ndarray) -> None:
    """Validate an original 1920×1080 RGB game buffer without allocation or resizing."""
    width, height = RENDER_SIZE
    if not isinstance(render, np.ndarray) or render.shape != (height, width, 3) or render.dtype != np.uint8:
        raise ValueError("expected raw game RGB frame; no implicit resizing")


def require_portrait_frame(frame: np.ndarray) -> None:
    """Validate the explicitly registered original portrait capture."""
    width, height = PORTRAIT_SIZE
    if not isinstance(frame, np.ndarray) or frame.shape != (height, width, 3) or frame.dtype != np.uint8:
        raise ValueError("expected original portrait RGB frame")


@dataclass(frozen=True, slots=True)
class ContentSearchRegion:
    """A fully visible ROI in original landscape game pixels."""

    rect: tuple[int, int, int, int]

    def __post_init__(self) -> None:
        if (not isinstance(self.rect, tuple) or len(self.rect) != 4
                or any(type(value) is not int for value in self.rect)):
            raise ValueError("content search region must be a four-integer rectangle")
        x, y, w, h = self.rect
        if (not is_content_point((x, y)) or min(w, h) <= 0
                or not is_content_point((x + w - 1, y + h - 1))):
            raise ValueError("search rectangle must lie inside game content")


def require_content_search(frame: np.ndarray, region: ContentSearchRegion) -> None:
    require_render_frame(frame)
    if not isinstance(region, ContentSearchRegion):
        raise TypeError("content search requires an explicit ContentSearchRegion")


def read_content_roi(render: np.ndarray, region: ContentSearchRegion) -> ContentROI:
    """Read a fully visible window in original pixels without scaling or allocation."""
    require_content_search(render, region)
    x, y, width, height = region.rect
    pixels = render[y:y + height, x:x + width]
    pixels.setflags(write=False)
    return ContentROI(pixels, (x, y))
