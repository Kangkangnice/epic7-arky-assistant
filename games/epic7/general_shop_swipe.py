"""Background horizontal gestures on the PC general-shop goods list."""
from functools import lru_cache
from pathlib import Path
from time import monotonic

import cv2
import numpy as np

from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
from auto_game_unified.core.matcher import load_template
from auto_game_unified.core.pc_window import LEGACY_TOP, PC_INPUT_BACKGROUND


@lru_cache(maxsize=1)
def _anchors():
    root = Path(__file__).with_name("templates") / "general_shop"
    return [(x, y, load_template(str(root / (name + ".png")))) for name, x, y in (
        ("shop_title", 96, 77), ("general_selected", 468, 165), ("shop_nav_selected", 4, 571),
    )]


def _page_evidence(frame):
    matches = []
    for x, y, template in _anchors():
        h, w = template.shape[:2]
        area = frame[y:y+h, x:x+w]
        # Absolute pixel agreement also rejects a dim modal background.
        matches.append(float(np.mean(cv2.absdiff(area, template))) < 13)
    return matches


def _movement(before, after):
    shifts = []
    for x, y in ((850, 405), (1150, 404), (1460, 769)):
        patch = before[y:y+60, x:x+100]
        scores = cv2.matchTemplate(after[y:y+60, 460:1910], patch, cv2.TM_CCOEFF_NORMED)
        _, score, _, point = cv2.minMaxLoc(scores)
        if score < 0.93 or patch.std() < 12:
            return None
        shifts.append(460 + point[0] - x)
    return shifts[0] if max(shifts) - min(shifts) <= 2 else None


def swipe(window, start, end, duration_ms):
    if (window.input_mode != PC_INPUT_BACKGROUND or start[1] != end[1]
            or not 350 <= start[1] - LEGACY_TOP <= 440
            or not all(630 <= x <= 1500 for x in (start[0], end[0]))):
        return window.swipe(start, end, duration_ms)
    before = window.capture()
    evidence = _page_evidence(before)
    if not any(evidence):
        return window.swipe(start, end, duration_ms)
    if not all(evidence):
        raise SceneEvidenceUnconfirmed("商店横滑来源未确认，保留现场")
    window.drag_background(start, end, duration_ms)
    deadline = monotonic() + 2.5
    previous = None
    while monotonic() < deadline:
        after = window.capture()
        if not all(_page_evidence(after)):
            raise SceneEvidenceUnconfirmed("商店横滑后页面发生变化，保留现场")
        delta = _movement(before, after)
        if delta is not None and delta * (end[0] - start[0]) > 0 and abs(delta) >= 4:
            if previous == delta:
                window.log_shop_displacement(delta)
                return
        previous = delta
    raise SceneEvidenceUnconfirmed("商店后台横滑未确认商品位移，保留现场")
