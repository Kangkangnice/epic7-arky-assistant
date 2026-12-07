"""Shared fixed-size render canvas and input coordinate mapping.

Only geometry belongs here: capture, color conversion, permissions, focus,
retry and actual input remain the responsibility of each backend.
"""

from __future__ import annotations

import numpy as np

RENDER_SIZE = (1920, 1080)
REFERENCE_SIZE = (1982, 1132)
LEGACY_TOP = 52


def embed_render(
    render: np.ndarray, *, error_prefix: str, expected_prefix: str
) -> np.ndarray:
    """Embed already-normalized RGB pixels without interpolation."""
    width, height = RENDER_SIZE
    if render.shape[:2] != (height, width):
        raise RuntimeError(
            f"{error_prefix}：{render.shape[1]}x{render.shape[0]}；"
            f"{expected_prefix} {width}x{height}"
        )
    canvas = np.zeros((REFERENCE_SIZE[1], REFERENCE_SIZE[0], 3), dtype=np.uint8)
    canvas[LEGACY_TOP:, :width] = render
    return canvas


def to_render_point(
    point: tuple[int, int], *, render_area: str, action: str
) -> tuple[int, int]:
    """Translate a canvas point; never permit input on the padded border."""
    x, y = point[0], point[1] - LEGACY_TOP
    width, height = RENDER_SIZE
    if not (0 <= x < width and 0 <= y < height):
        raise RuntimeError(f"拒绝在{render_area}外{action}：{point}")
    return x, y
