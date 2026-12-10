import cv2
import numpy as np

from auto_game_unified.core.visual_geometry import (
    clipped_round_badge_present, gray_fraction_above, hsv_fraction, relative_value_ratio,
    scale_reference_point,
)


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

def test_gray_fraction_distinguishes_valid_zero_from_unknown_geometry():
    image = np.zeros((10, 20, 3), dtype=np.uint8)
    image[2:4, 4:8] = 235
    image[4:6, 4:8] = 255
    assert gray_fraction_above(image, (4, 2, 4, 4), level=235) == 0.5
    assert gray_fraction_above(image, (0, 0, 2, 2), level=235) == 0.0
    assert gray_fraction_above(image, (19, 0, 4, 4), level=235) is None
    assert gray_fraction_above(image, (-1, 0, 4, 4), level=235) is None
    assert gray_fraction_above(image, (0, 0, 4, 4), level=235, reference_size=(10, 10)) is None
    assert gray_fraction_above(image, (2, 1, 2, 2), level=235, reference_size=(10, 5)) == 0.5

def test_hsv_and_relative_value_keep_valid_zero_separate_from_unmeasured():
    image = np.full((40, 60, 3), 30, dtype=np.uint8)
    image[10:20, 10:20] = (30, 180, 30)
    ref = (60, 40)
    green = {"lower": (35, 90, 90), "upper": (85, 255, 255)}
    assert hsv_fraction(image, (10, 10, 10, 10), ref, **green) == 1
    assert hsv_fraction(image, (0, 0, 10, 10), ref, **green) == 0
    assert hsv_fraction(image, (55, 10, 10, 10), ref, **green) is None
    assert hsv_fraction(image, (0, 0, 10, 10), (60, 60), **green) is None
    expected = 180 / image.max(axis=2).mean()
    assert relative_value_ratio(image, (10, 10, 10, 10), ref, percentile=99.9) == expected
    assert relative_value_ratio(image, (10, 10, 10, 10), ref) == expected
    assert relative_value_ratio(image, (55, 10, 10, 10), ref) is None
    assert relative_value_ratio(np.zeros_like(image), (10, 10, 10, 10), ref) is None
    image[0:5, 0:5] = 0
    assert relative_value_ratio(image, (0, 0, 5, 5), ref) == 0



def test_reference_point_scaling_preserves_axis_rounding_and_unclipped_coordinates():
    for width, height in ((1982, 1132), (1920, 1080), (997, 571), (1080, 1920)):
        frame = np.zeros((height, width), dtype=np.uint8)
        for ref in ((1982, 1132), (1080, 1920), (2, 2)):
            for point in ((0, 0), (1, 1), (539, 1665), (ref[0] - 1, ref[1] - 1), (-3, 4), ref):
                expected = (
                    round(point[0] * width / ref[0]),
                    round(point[1] * height / ref[1]),
                )
                assert scale_reference_point(frame, point, ref) == expected
    assert scale_reference_point(np.zeros((5, 5)), (1, 1), (2, 2)) == (2, 2)
