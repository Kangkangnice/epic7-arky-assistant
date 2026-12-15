"""Shared geometry for the PC and emulator legacy landscape canvas."""

from __future__ import annotations

import numpy as np

RENDER_SIZE = (1920, 1080)
REFERENCE_SIZE = (1982, 1132)
LEGACY_TOP = 52


def embed_render_frame(render: np.ndarray) -> np.ndarray:
    """Embed the backend's validated RGB frame without resize or interpolation."""
    width, height = REFERENCE_SIZE
    canvas = np.zeros((height, width, 3), dtype=np.uint8)
    canvas[LEGACY_TOP:, : RENDER_SIZE[0]] = render
    return canvas


def to_render_point(point: tuple[int, int]) -> tuple[int, int] | None:
    """Translate a legacy canvas point; reject padding rather than clamp it."""
    x, y = point[0], point[1] - LEGACY_TOP
    width, height = RENDER_SIZE
    if 0 <= x < width and 0 <= y < height:
        return x, y
    return None
