"""Backend-independent geometry, color and shape measurements; no action permission."""
import math

import cv2
import numpy as np


def scale_reference_point(
    screen: np.ndarray,
    point: tuple[int, int],
    reference_size: tuple[int, int],
) -> tuple[int, int]:
    """Scale each axis with multiply-then-divide rounding.

    This only converts coordinates; validation and action permission belong to
    the caller. No clipping or aspect-ratio policy is introduced here.
    """
    return (
        round(point[0] * screen.shape[1] / reference_size[0]),
        round(point[1] * screen.shape[0] / reference_size[1]),
    )


def clipped_round_badge_present(
    mask: np.ndarray,
    *,
    min_diameter: int,
    max_diameter: int,
    min_fill: float,
    max_fill: float,
    min_core_radius: float,
) -> bool:
    """Retain compact clipped discs; reject strips and solid rectangles.

    The caller supplies a normalized mask and independently verified page
    evidence. This observation alone never authorizes an action.
    """
    if mask.ndim != 2 or mask.size == 0:
        return False
    binary: np.ndarray = (mask > 0).astype(np.uint8) * 255
    binary = cv2.morphologyEx(
        binary, cv2.MORPH_CLOSE,
        cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)),
    )
    contours, _ = cv2.findContours(binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    height, width = binary.shape
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if not (min_diameter <= w <= max_diameter and min_diameter <= h <= max_diameter):
            continue
        if not (x == 0 or y == 0 or x + w == width or y + h == height):
            continue
        if (x == 0 and x + w == width) or (y == 0 and y + h == height):
            continue
        if min(w, h) / max(w, h) < 0.75:
            continue
        fill = cv2.contourArea(contour) / (w * h)
        if not min_fill <= fill <= max_fill:
            continue
        component: np.ndarray = np.zeros_like(binary)
        cv2.drawContours(component, [np.asarray(contour)], -1, (255,), cv2.FILLED)
        padded: np.ndarray = np.pad(component, 1, mode="constant")
        distance = cv2.distanceTransform(padded, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
        if float(distance.max()) >= min_core_radius:
            return True
    return False

def gray_fraction_above(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
    *,
    level: int,
    reference_size: tuple[int, int] | None = None,
) -> float | None:
    """Fraction of grayscale pixels strictly above a level in a complete ROI.

    Preserve RGB-to-gray OpenCV conversion and reference coordinate rounding.
    Missing/partial geometry returns unknown, never a measured zero fraction.
    """
    if not 0 <= level <= 255:
        raise ValueError("Gray threshold outside byte range")
    if (
        screen.ndim not in (2, 3) or screen.size == 0 or screen.dtype != np.uint8
        or (screen.ndim == 3 and screen.shape[2] != 3)
    ):
        return None
    x, y, width, height = region
    if reference_size is not None:
        if min(reference_size) <= 0:
            raise ValueError("Invalid reference size")
        sx = screen.shape[1] / reference_size[0]
        sy = screen.shape[0] / reference_size[1]
        if abs(sx - sy) > 0.02:
            return None
        x, y, width, height = round(x * sx), round(y * sy), round(width * sx), round(height * sy)
    if (
        min(x, y) < 0 or min(width, height) <= 0
        or x + width > screen.shape[1] or y + height > screen.shape[0]
    ):
        return None
    crop = screen[y:y + height, x:x + width]
    gray = crop if crop.ndim == 2 else cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    return float((gray > level).mean())

def _complete_rgb_region(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
    reference_size: tuple[int, int],
    *,
    round_endpoints: bool = False,
) -> np.ndarray | None:
    if screen.ndim != 3 or screen.shape[2] != 3 or screen.dtype != np.uint8 or not screen.size:
        return None
    if min(reference_size) <= 0:
        raise ValueError("Invalid reference size")
    x, y, width, height = region
    if min(x, y) < 0 or min(width, height) <= 0:
        return None
    sx, sy = screen.shape[1] / reference_size[0], screen.shape[0] / reference_size[1]
    if abs(sx - sy) > 0.02:
        return None
    left, top = round(x * sx), round(y * sy)
    right = round((x + width) * sx) if round_endpoints else left + round(width * sx)
    bottom = round((y + height) * sy) if round_endpoints else top + round(height * sy)
    if left >= right or top >= bottom or right > screen.shape[1] or bottom > screen.shape[0]:
        return None
    return screen[top:bottom, left:right]


def hsv_fraction(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
    reference_size: tuple[int, int],
    *,
    lower: tuple[int, int, int],
    upper: tuple[int, int, int],
    round_endpoints: bool = False,
) -> float | None:
    """Inclusive OpenCV HSV band fraction; missing ROI is not zero."""
    if any(not 0 <= lo <= hi <= cap for lo, hi, cap in zip(lower, upper, (179, 255, 255), strict=True)):
        raise ValueError("Invalid HSV band")
    patch = _complete_rgb_region(screen, region, reference_size, round_endpoints=round_endpoints)
    if patch is None:
        return None
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    mask = cv2.inRange(hsv, np.array(lower), np.array(upper))
    return float(mask.sum()) / 255.0 / mask.size


def relative_value_ratio(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
    reference_size: tuple[int, int],
    *,
    percentile: float | None = None,
) -> float | None:
    """ROI V mean/percentile divided by frame V mean, preserving the chosen statistic.

    A zero denominator or incomplete region has no measured ratio. RGB max
    is the exact OpenCV HSV V channel. No route threshold is owned here.
    """
    if percentile is not None and (not math.isfinite(percentile) or not 0 <= percentile <= 100):
        raise ValueError("Invalid V percentile")
    patch = _complete_rgb_region(screen, region, reference_size)
    if patch is None:
        return None
    denominator = float(screen.max(axis=2).mean())
    if denominator <= 0:
        return None
    values = patch.max(axis=2)
    numerator = float(values.mean() if percentile is None else np.percentile(values, percentile))
    return numerator / denominator
