"""Read-only evidence of a displaced PC game viewport during desktop preflight."""
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from ...core.frame_geometry import RENDER_SIZE
from ...core.matcher import load_template


@dataclass(frozen=True)
class LayoutEvidence:
    extent: tuple[int, int]
    shifted: tuple[str, ...]
    native: bool
    scores: tuple[tuple[str, float, float, float], ...]


_NAV = Path(__file__).resolve().parent / "templates" / "navigation"
# Top-left of each shared HUD template in native 1920x1080 game pixels.
_ANCHORS = (("story_back", 14, 4, False), ("lobby_quick_menu_button", 1836, 34, True))


def edge_extent(rgb: np.ndarray) -> tuple[int, int] | None:
    """Detect only a sharp upper/right empty margin; no pixel is corrected."""
    w, h = RENDER_SIZE
    if rgb.shape != (h, w, 3) or rgb.dtype != np.uint8 or rgb[0].any() or rgb[:, -1].any():
        return None
    rows = np.flatnonzero(np.any(rgb, axis=(1, 2)))
    cols = np.flatnonzero(np.any(rgb, axis=(0, 2)))
    if not len(rows) or not len(cols) or cols[0] != 0 or rows[-1] != h - 1:
        return None
    y, width = int(rows[0]), int(cols[-1]) + 1
    if not (8 <= y <= h // 8 and 2 <= w - width <= w // 8):
        return None
    # Abrupt, populated inner boundaries on all four sides, not a bright object in a dark scene.
    edges = (rgb[y, :width], rgb[-1, :width], rgb[y:, 0], rgb[y:, width-1])
    if any(np.count_nonzero(e.max(axis=1) > 12) * 2 < len(e) for e in edges):
        return None
    return width, h - y


def _local_score(rgb, template, x, y):
    h, w = template.shape[:2]
    radius = 3
    crop = rgb[max(0, y-radius):y+h+radius+1, max(0, x-radius):x+w+radius+1]
    if crop.shape[0] < h or crop.shape[1] < w:
        return 0.
    response = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
    return float(response.max()) if np.isfinite(response).all() else None


def observe_layout(rgb: np.ndarray) -> LayoutEvidence | None:
    extent = edge_extent(rgb)
    if extent is None:
        return None
    width, height = extent
    w, h = RENDER_SIZE
    scale = height / h
    native, shifted, scores = False, [], []
    for name, x, y, right_aligned in _ANCHORS:
        original = load_template(str(_NAV / f"{name}.png"))
        standard = _local_score(rgb, original, x, y)
        if standard is None:
            return LayoutEvidence(extent, (), False, ())
        native |= standard >= 0.82
        # Scale the diagnostic template only, never the frame or task coordinates.
        t = cv2.resize(original, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
        th, tw = t.shape[:2]
        px = round(width - (w-x)*scale if right_aligned else x*scale)
        py = h-height + round(y*scale)
        band = rgb[:min(h, py + th + 20)]
        response = cv2.matchTemplate(band, t, cv2.TM_CCOEFF_NORMED)
        if not np.isfinite(response).all():
            return LayoutEvidence(extent, (), False, ())
        _, peak, _, (ax, ay) = cv2.minMaxLoc(response)
        # Do not accept a second distinct glyph at another location in the HUD band.
        response[max(0, ay-th//2):ay+th//2+1, max(0, ax-tw//2):ax+tw//2+1] = -1
        other = float(response.max())
        scores.append((name, round(standard, 3), round(peak, 3), round(other, 3)))
        if (abs(ax-px) <= 3 and abs(ay-py) <= 3
                and peak >= 0.94 and peak - other >= 0.08):
            shifted.append(name)
    return LayoutEvidence(extent, tuple(shifted), bool(native), tuple(scores))

def restored_anchors(rgb: np.ndarray, names: tuple[str, ...]) -> frozenset[str]:
    """An unknown new scene or an all-dark redraw is not recovery evidence."""
    if not rgb[0].any() or not rgb[:, -1].any():
        return frozenset()
    return frozenset(
        name for name, x, y, _right in _ANCHORS
        if name in names and (score := _local_score(rgb, load_template(str(_NAV / f"{name}.png")), x, y)) is not None
        and score >= .94
    )
