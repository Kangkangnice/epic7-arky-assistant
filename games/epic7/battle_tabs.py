"""Read a battle tab's glyphs and selected state independently."""
from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np

from auto_game_unified.core.matcher import Match


BattleTab = Literal["general", "season"]
TabState = Literal["selected", "unselected", "unknown"]


@dataclass(frozen=True)
class BattleTabEvidence:
    state: TabState
    target: Match | None = None


_UNKNOWN = BattleTabEvidence("unknown")

# Search lanes relative to the matched battle title; glyph ROIs exclude the badge.
_SEARCH_X = {"general": (-12, 188), "season": (258, 473)}
_GLYPH_XY = {"general": ((46, 40), (46, 40)), "season": ((23, 41), (84, 41))}
_GLYPH_WIDTH, _GLYPH_HEIGHT = 65, 34
_GLYPH_MIN_SCORE = .60


def _luminance_detail(rgb: np.ndarray) -> np.ndarray:
    grey = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    return np.maximum(0, grey - cv2.GaussianBlur(grey, (0, 0), 2.2))


def inspect_battle_tab(
    rgb: np.ndarray,
    title: Match,
    name: BattleTab,
    assets: tuple[np.ndarray, np.ndarray],
) -> BattleTabEvidence:
    """Measure the target's own state on a confirmed battle-menu frame.

    The caller owns page confirmation. Unknown is never evidence that the
    target is unselected; this does not depend on who else is selected.
    """
    if rgb.shape != (1132, 1982, 3) or rgb.dtype != np.uint8:
        return _UNKNOWN
    tx, ty = title.center
    x0, x1 = (tx + v for v in _SEARCH_X[name])
    y0, y1 = ty + 88, ty + 171
    if not (0 <= x0 < x1 <= 1982 and 0 <= y0 < y1 <= 1132):
        return _UNKNOWN
    view = _luminance_detail(rgb[y0:y1, x0:x1])
    hits = []
    for asset, (x, y) in zip(assets, _GLYPH_XY[name], strict=True):
        if asset.shape[0] < y + _GLYPH_HEIGHT or asset.shape[1] < x + _GLYPH_WIDTH:
            continue
        glyph = _luminance_detail(asset)[y:y + _GLYPH_HEIGHT, x:x + _GLYPH_WIDTH]
        if np.ptp(glyph) == 0:
            continue
        scores = cv2.matchTemplate(view, glyph, cv2.TM_CCOEFF_NORMED)
        _, score, _, (left, top) = cv2.minMaxLoc(scores)
        if not np.isfinite(score) or score < _GLYPH_MIN_SCORE:
            continue
        scores[max(0, top - _GLYPH_HEIGHT + 1):top + _GLYPH_HEIGHT,
               max(0, left - _GLYPH_WIDTH + 1):left + _GLYPH_WIDTH] = -np.inf
        if float(scores.max()) >= _GLYPH_MIN_SCORE:
            return _UNKNOWN
        hits.append(Match((x0 + left + _GLYPH_WIDTH // 2, y0 + top + _GLYPH_HEIGHT // 2), score))
    if not hits:
        return _UNKNOWN
    best = max(hits, key=lambda hit: hit.score)
    x, y = best.center
    if any(abs(hit.center[0] - x) > 12 or abs(hit.center[1] - y) > 8 for hit in hits):
        return _UNKNOWN
    blue, brightness = _state_pixels(rgb, x, y)
    if blue >= 150 and brightness >= 210:
        return BattleTabEvidence("selected", best)
    if blue <= 90 and 135 <= brightness <= 205:
        return BattleTabEvidence("unselected", best)
    return _UNKNOWN


def _state_pixels(rgb: np.ndarray, x: int, y: int) -> tuple[float, float]:
    glyph = rgb[y - 12:y + 12, x - 26:x + 27]
    glow = rgb[y + 15:y + 30, x - 28:x + 29].astype(np.int16)
    r, g, b = np.moveaxis(glow, -1, 0)
    blue = float(np.median(2 * np.minimum(b - g, g - r) + b - r))
    brightness = float(np.percentile(np.min(glyph, axis=2), 90))
    return blue, brightness


def has_optional_tab_selected(rgb: np.ndarray, title: Match, season: Match) -> bool:
    """Read the next seat's white glyphs and blue glow; its caption can vary."""
    if rgb.shape != (1132, 1982, 3) or rgb.dtype != np.uint8:
        return False
    x, y = season.center
    # The third slot shares the text baseline and tab pitch, not its caption.
    x += 279
    tx, ty = title.center
    if not (tx + 575 <= x <= tx + 710 and ty + 105 <= y <= ty + 152):
        return False
    if not (28 <= x < 1982 - 29 and 12 <= y < 1132 - 30):
        return False
    blue, brightness = _state_pixels(rgb, x, y)
    return blue >= 150 and brightness >= 210
