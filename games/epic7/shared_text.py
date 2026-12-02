"""Confirm text in a small region using the bundled offline OCR."""

from functools import lru_cache
import math

import cv2
import numpy as np

from auto_game_unified.core.matcher import (
    MATCH_MODE_SMOOTH,
    Match,
    find_best_template,
)


from auto_game_unified.core.vision_ocr import get_ocr_engine, run_ocr


def _engine():
    return get_ocr_engine(single_threaded=True)


@lru_cache(maxsize=48)
def _read_region(pixels: bytes, shape: tuple):
    engine = _engine()
    if engine is None:
        raise RuntimeError("OCR unavailable")
    image = np.frombuffer(pixels, dtype=np.uint8).reshape(shape)
    enlarged = cv2.resize(image, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    lines, _ = run_ocr(engine, cv2.cvtColor(enlarged, cv2.COLOR_RGB2BGR), use_cls=False)
    return tuple(
        ("".join(text.split()), float(score), np.asarray(box).mean(axis=0) / 2)
        for box, text, score in lines or ()
    )


def find_exact_text(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
    expected: str,
    reference_size: tuple[int, int],
) -> Match | None:
    """A unique literal in a reference ROI. The caller supplies page and action guards."""
    if screen.ndim != 3 or screen.shape[2] != 3 or not screen.size or min(reference_size) <= 0:
        return None
    sx = screen.shape[1] / reference_size[0]
    sy = screen.shape[0] / reference_size[1]
    x, y, width, height = region
    if min(x, y) < 0 or min(width, height) <= 0:
        return None
    left, top = round(x * sx), round(y * sy)
    image = screen[top:round((y + height) * sy), left:round((x + width) * sx)]
    if image.size == 0:
        return None
    try:
        lines = _read_region(image.tobytes(), image.shape)
        hits = [
            Match((left + round(cx), top + round(cy)), score)
            for text, score, (cx, cy) in lines
            if text.rstrip("。") == expected.rstrip("。")
            and math.isfinite(score) and score >= 0.62
            and math.isfinite(cx) and math.isfinite(cy)
            and 0 <= cx < image.shape[1] and 0 <= cy < image.shape[0]
        ]
    except Exception:  # noqa: BLE001 - no text evidence if OCR failed
        return None
    return hits[0] if len(hits) == 1 else None


def confirm_text_template(
    screen: np.ndarray,
    template: np.ndarray,
    region: tuple[int, int, int, int],
    expected: str,
    reference_size: tuple[int, int],
) -> Match | None:
    """Try a bounded visual fallback and confirm the candidate with literal text."""
    for scale in (1.0, 1.02, 0.98):
        match = find_best_template(
            screen, template, region, reference_size,
            mode=MATCH_MODE_SMOOTH, template_scale=scale,
        )
        if match is not None and math.isfinite(match.score) and match.score >= 0.80:
            text = find_exact_text(screen, region, expected, reference_size)
            if text is None:
                return None
            width = template.shape[1] * screen.shape[1] / reference_size[0]
            height = template.shape[0] * screen.shape[0] / reference_size[1]
            if (
                abs(match.center[0] - text.center[0]) <= width / 2
                and abs(match.center[1] - text.center[1]) <= height / 2
            ):
                return match
    return None
