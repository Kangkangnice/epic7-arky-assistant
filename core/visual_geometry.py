"""Backend-independent color and shape measurements; no action permission."""
import cv2
import numpy as np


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
