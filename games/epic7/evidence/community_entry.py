"""Shared observed entry control for the original-frame game community route."""

import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import Match, locate_with_fallback
from auto_game_unified.core.recognition_trace import trace_reference_window

WEB_COMMUNITY_REGION = (1540, 180, 400, 160)
WEB_COMMUNITY_THRESHOLD = 0.82


def locate_original_web_community(screen: np.ndarray, template: np.ndarray) -> Match | None:
    """Locate the visible community label on this original landscape frame."""
    x, y, width, height = WEB_COMMUNITY_REGION
    with trace_reference_window(screen, screen, WEB_COMMUNITY_REGION) as patch:
        match = locate_with_fallback(
            "web_community", patch, template, WEB_COMMUNITY_THRESHOLD,
            region=(0, 0, width, height), reference_size=(width, height),
        )
    if match is None:
        return None
    center = (x + match.center[0], y + match.center[1])
    if frame_geometry.to_render_point(center) is None:
        return None
    return Match(center, match.score, match.scale)
