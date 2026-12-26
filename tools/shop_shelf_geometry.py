"""Offline-only shelf geometry and displacement helpers for archive review.

These algorithms are not used by the normal secret-shop production path, which
recognizes only the stable top and bottom shelf layouts via ``shelf_layout``.
They remain here for read-only archive diagnostics.
"""

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from auto_game_unified.core.frame_geometry import require_render_frame
from auto_game_unified.core.image_io import imread

SHOP_SHELF_SLOTS = 6


@dataclass(frozen=True)
class ShelfDisplacement:
    shift_y: int
    correlation: float
    next_distinct_correlation: float

    @property
    def verified(self) -> bool:
        return self.correlation >= .86 and self.correlation - self.next_distinct_correlation >= .10


def measure_shelf_displacement(before: np.ndarray, after: np.ndarray) -> ShelfDisplacement | None:
    """Inspect relative row overlap on original pixels; never infer an endpoint."""
    require_render_frame(before)
    require_render_frame(after)
    # Use the icon/name side of the shelf. Price buttons and NPC chat do not
    # participate. Compare real overlap, never wrap or repeat edge pixels.
    first, second = [
        cv2.cvtColor(frame[108:1048, 650:1200:10], cv2.COLOR_RGB2GRAY).astype(np.float32)
        for frame in (before, after)
    ]
    scores: list[tuple[float, int]] = []
    for shift in range(-480, 481):
        start, end = max(0, -shift), min(len(first), len(first) - shift)
        a = first[start:end:4]
        b = second[start + shift:end + shift:4]
        a = a - a.mean(axis=0)
        b = b - b.mean(axis=0)
        denominator = float(np.sqrt(np.sum(a * a) * np.sum(b * b)))
        if denominator > 1.0:
            scores.append((float(np.sum(a * b) / denominator), shift))
    if not scores:
        return None
    score, shift = max(scores)
    alternative = max((value for value, y in scores if abs(y - shift) > 8), default=-1.0)
    return ShelfDisplacement(shift, score, alternative)


@dataclass(frozen=True)
class ShelfGeometry:
    rails: tuple[int, ...]
    rail_x: int
    button_left: int
    paired_rows: int


def rail_pixels(rgb: np.ndarray) -> np.ndarray:
    """Horizontal divider gradient used to locate shelf row bounds."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    return gray[:, :-2] + gray[:, 2:] - 2 * gray[:, 1:-1]


def load_shelf_divider(template_root: Path) -> np.ndarray | None:
    """Load the stock-independent divider ornament calibration from templates."""
    path = Path(template_root) / "shop_refresh" / "shelf_divider.png"
    if not path.is_file():
        return None
    image = imread(path, cv2.IMREAD_COLOR)
    if image is None:
        return None
    divider = rail_pixels(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    if divider.shape != (161, 15) or divider.dtype != np.float32:
        return None
    return divider


def read_geometry(rgb: np.ndarray, divider: np.ndarray) -> ShelfGeometry | None:
    """Verify repeatable shelf dividers and aligned full purchase controls."""
    if rgb.shape != (1080, 1920, 3) or rgb.dtype != np.uint8:
        return None
    if divider.shape != (161, 15) or divider.dtype != np.float32:
        return None
    gradient = rail_pixels(rgb)
    response = cv2.matchTemplate(gradient[:, 943:1055], divider, cv2.TM_CCOEFF_NORMED)
    rails: list[tuple[int, int]] = []
    # Exclude incomplete rows and stop on duplicate or inconsistent peaks.
    while True:
        _, peak, _, (x, y) = cv2.minMaxLoc(response)
        if peak < .90:
            break
        if y >= 100 and y + 161 <= 1080:
            rails.append((x + 944, y))
        response[max(0, y-65):y+66, :] = -1
        if len(rails) > 5:
            return None
    rails.sort(key=lambda p: p[1])
    if len(rails) < 3 or max(x for x, _ in rails) - min(x for x, _ in rails) > 3:
        return None
    rows = tuple(y for _, y in rails)
    if any(not 209 <= b-a <= 221 for a,b in zip(rows, rows[1:], strict=False)):
        return None

    red, green, blue = np.moveaxis(rgb[100:, 1480:1900].astype(np.int16), -1, 0)
    mask: np.ndarray = np.asarray((green-red > 18) & (green-blue > 12) & (green >= 58), dtype=np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7,11), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    controls = [(int(x)+1480, int(y)+100) for x,y,w,h,area in stats[1:]
                if w>=160 and h>=16 and area>=2000]
    pairs = []
    for y in rows:
        candidates = [x for x, cy in controls if abs(cy-y-79) <= 5]
        if len(candidates) > 1:
            return None
        if candidates:
            pairs.append(candidates[0])
    if len(pairs) < 3 or max(pairs)-min(pairs) > 4:
        return None
    return ShelfGeometry(rows, max(x for x,_ in rails), min(pairs), len(pairs))


def stroke_corridor_continuous(
    rgb: np.ndarray, start: tuple[int, int], end: tuple[int, int],
) -> bool:
    """Conservative pixel evidence for a vertical no-spend pilot stroke.

    Stock text may itself make a corridor inconclusive. This does not assert
    that text blocks dragging, nor can pixels distinguish an overlay which
    reproduces the background. The result is not physical endpoint evidence.
    """
    if rgb.shape != (1080, 1920, 3) or rgb.dtype != np.uint8 or start[0] != end[0]:
        return False
    x = start[0]
    low, high = min(start[1], end[1]) - 14, max(start[1], end[1]) + 15
    if not (28 <= x < rgb.shape[1]-28 and 0 <= low < high <= rgb.shape[0] and high-low >= 24):
        return False
    core = rgb[low:high, x-14:x+15].astype(np.int16)
    flank = rgb[low:high, x-28:x+29].astype(np.int16)

    # A constant 16-row tile is not affirmative evidence of the shelf surface.
    tiles = np.lib.stride_tricks.sliding_window_view(core, 16, axis=0)
    spans = tiles.max(axis=(1, 3)) - tiles.min(axis=(1, 3))
    if np.any(np.max(spans, axis=1) == 0):
        return False
    # Continuous abrupt edges along or across the stroke are ambiguous. The
    # thresholds reject obvious opaque/bounded changes in archive calibration,
    # not every possible translucent obstruction.
    vertical = np.max(np.abs(np.diff(flank, axis=1)), axis=-1)
    for threshold, count in ((5, 18), (18, 12)):
        mask = vertical > threshold
        sums = np.vstack((np.zeros(mask.shape[1], np.int32),
                          np.cumsum(mask, axis=0, dtype=np.int32)))
        if np.any(sums[24:] - sums[:-24] > count):
            return False
    horizontal = np.max(np.abs(np.diff(core, axis=0)), axis=-1)
    if np.any(np.sum(horizontal > 10, axis=1) >= 15):
        return False
    # Compare each tile's actual lower-quantile colors with adjacent strips on
    # both sides. Isolated bright glyphs need not overturn the comparison.
    starts = list(range(low, high-15, 8))
    if starts[-1] != high-16:
        starts.append(high-16)
    for y in starts:
        center, left, right = (
            np.percentile(rgb[y:y+16, a:b], 20, axis=(0, 1))
            for a, b in ((x-14, x+15), (x-28, x-15), (x+16, x+29))
        )
        if np.max(np.abs(center - (left + right) / 2)) > 12:
            return False
    return True


def admits_stroke(
    geometry: ShelfGeometry | None, start: tuple[int,int], end: tuple[int,int],
    *, frame: np.ndarray,
) -> bool:
    """Require both row bounds and evidence on the actual same-frame corridor."""
    if geometry is None:
        return False
    return (
        min(start[0],end[0])-28 > geometry.rail_x+15
        and max(start[0],end[0])+28 < geometry.button_left
        and min(start[1],end[1])-14 >= geometry.rails[0]
        and max(start[1],end[1])+14 <= geometry.rails[-1]+160
        and stroke_corridor_continuous(frame, start, end)
    )


def covered_slots(
    before: np.ndarray, after: np.ndarray, initial: ShelfGeometry, final: ShelfGeometry,
    displacement: int,
) -> tuple[int, ...] | None:
    """Read complete, contiguous slots covered by one same-batch descent.

    This is not a guarantee that a game merchant has no additional rows.
    """
    if displacement >= -8:
        return None
    pitch = float(np.median(np.diff(initial.rails)))
    first = initial.rails[0]
    mapped: dict[int,int] = {}
    for y in final.rails:
        index = round((y-displacement-first)/pitch)
        if index < 0 or index in mapped or abs(y-displacement-(first+index*pitch)) > 5:
            return None
        mapped[index] = y
    if tuple(mapped) != tuple(range(min(mapped), max(mapped)+1)):
        return None
    previous = dict(enumerate(initial.rails))
    shared = set(previous) & set(mapped)
    if len(shared) < 2:
        return None
    for index in shared:
        y1, y2 = previous[index], mapped[index]
        # Compare the actual icon and name separately, with a shared subpixel tolerance.
        # The row must match both fields; a common icon alone is not enough.
        def agrees(delta: int, y1: int = y1, y2: int = y2) -> bool:
            a = before[y1+34:y1+122,832:978].astype(np.int16)
            b = after[y2+34+delta:y2+122+delta,832:978].astype(np.int16)
            c = before[y1+34:y1+122,1034:1265].astype(np.int16)
            d = after[y2+34+delta:y2+122+delta,1034:1265].astype(np.int16)
            return (a.shape == b.shape and c.shape == d.shape
                    and np.mean(np.abs(a-b)) <= 12 and np.mean(np.abs(c-d)) <= 15)
        if not any(agrees(delta) for delta in (-2,-1,0,1,2)):
            return None
    union = set(previous) | set(mapped)
    if union != set(range(max(union)+1)):
        return None
    return tuple(sorted(union))


_rail_pixels = rail_pixels

__all__ = [
    "SHOP_SHELF_SLOTS", "ShelfDisplacement", "ShelfGeometry", "_rail_pixels",
    "admits_stroke", "covered_slots", "load_shelf_divider",
    "measure_shelf_displacement", "rail_pixels", "read_geometry",
    "stroke_corridor_continuous",
]
