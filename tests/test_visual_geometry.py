import cv2
import numpy as np

from auto_game_unified.core.visual_geometry import clipped_round_badge_present


def _seen(mask):
    return clipped_round_badge_present(
        mask, min_diameter=18, max_diameter=29,
        min_fill=0.45, max_fill=0.80, min_core_radius=5.0,
    )


def test_clipped_compact_badge_and_solid_strip_are_distinct():
    mask = np.zeros((35, 32), dtype=np.uint8)
    cv2.circle(mask, (10, 11), 13, 255, -1)
    assert _seen(mask)
    solid = np.zeros_like(mask)
    solid[:26, :28] = 255
    assert not _seen(solid)
    stripe = np.zeros_like(mask)
    cv2.line(stripe, (0, 0), (25, 27), 255, 3)
    assert not _seen(stripe)
    assert not _seen(np.full_like(mask, 255))
