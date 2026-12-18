"""Identify a Moonlight viewing reward on original pixels without authorizing input."""

import numpy as np

from auto_game_unified.core.frame_geometry import ContentSearchRegion, require_render_frame
from auto_game_unified.games.epic7.shared_text import find_exact_content_text

# Title is shared by other rewards. Only the viewing-specific body identifies
# this receipt; neither line is a control or a trusted action location.
_RECEIPT_REGION = ContentSearchRegion((430, 223, 1060, 420))
_VIEWING_LITERAL = "若有未领取的观览奖励，则将汇总后统一领取。"


def moonlight_viewing_receipt_content(render: np.ndarray) -> bool:
    """Require both foreground literals. A miss is not evidence of no reward."""
    require_render_frame(render)
    return (
        find_exact_content_text(render, _RECEIPT_REGION, "获得奖励") is not None
        and find_exact_content_text(render, _RECEIPT_REGION, _VIEWING_LITERAL) is not None
    )
