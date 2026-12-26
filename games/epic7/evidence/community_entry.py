"""Shared observed entry control for the original-frame game community route."""

import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import Match, locate_with_fallback
from auto_game_unified.core.recognition_trace import trace_content_search

# Legacy 1982×1132 declaration retained for the navigation region table.
WEB_COMMUNITY_REGION = (1540, 180, 400, 160)
# Original 1920×1080 visible intersection: right 20px of the legacy region were padding.
WEB_COMMUNITY_CONTENT_REGION = frame_geometry.ContentSearchRegion((1540, 128, 380, 160))
WEB_COMMUNITY_THRESHOLD = 0.82


def locate_original_web_community(screen: np.ndarray, template: np.ndarray) -> Match | None:
    """Locate the visible community label on this original landscape frame."""
    frame_geometry.require_render_frame(screen)
    with trace_content_search(screen, WEB_COMMUNITY_CONTENT_REGION) as patch:
        x, y, width, height = WEB_COMMUNITY_CONTENT_REGION.rect
        match = locate_with_fallback(
            "web_community", patch, template, WEB_COMMUNITY_THRESHOLD,
            region=(0, 0, width, height), reference_size=(width, height),
        )
    if match is None:
        return None
    center = (x + int(match.center[0]), y + int(match.center[1]))
    if not frame_geometry.is_content_point(center):
        return None
    return Match(center, match.score, match.scale)
