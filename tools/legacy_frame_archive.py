"""Offline fixture/comparison helper; not part of live route or device capture."""

from __future__ import annotations

import numpy as np

from auto_game_unified.core.frame_geometry import LEGACY_TOP, REFERENCE_SIZE, RENDER_SIZE, require_render_frame


def embed_render_frame(render: np.ndarray) -> np.ndarray:
    """Embed raw RGB without broadcasting, implicit conversion or resizing."""
    require_render_frame(render)
    width, height = REFERENCE_SIZE
    canvas = np.zeros((height, width, 3), dtype=np.uint8)
    canvas[LEGACY_TOP:, : RENDER_SIZE[0]] = render
    return canvas
