"""Confirm text in a small region using the bundled offline OCR."""

from dataclasses import replace
from functools import lru_cache
import math

import cv2
import numpy as np

from auto_game_unified.core.matcher import (
    MATCH_MODE_SMOOTH,
    TEXT_FALLBACK_SCALES,
    Match,
    find_best_template,
    white_mask,
)


from auto_game_unified.core.vision_ocr import get_ocr_engine, run_ocr
from auto_game_unified.core.vision_session import NativeAtomReading, read_profile_atom
from auto_game_unified.core.visual_evidence import AtomEvidence, EvidenceTruth


def _engine():
    return get_ocr_engine(single_threaded=True)


@lru_cache(maxsize=48)
def _read_region(pixels: bytes, shape: tuple, scale: float = 2.0):
    engine = _engine()
    if engine is None:
        raise RuntimeError("OCR unavailable")
    image = np.frombuffer(pixels, dtype=np.uint8).reshape(shape)
    enlarged = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    lines, _ = run_ocr(engine, cv2.cvtColor(enlarged, cv2.COLOR_RGB2BGR), use_cls=False)
    return tuple(
        ("".join(text.split()), float(score), np.asarray(box).mean(axis=0) / scale)
        for box, text, score in lines or ()
    )


def find_exact_text(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
    expected: str,
    reference_size: tuple[int, int],
    *,
    white_text: bool = False,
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
    def matches(lines):
        return [
            Match((left + round(cx), top + round(cy)), score)
            for text, score, (cx, cy) in lines
            if text.rstrip("。") == expected.rstrip("。")
            and math.isfinite(score) and score >= 0.62
            and math.isfinite(cx) and math.isfinite(cy)
            and 0 <= cx < image.shape[1] and 0 <= cy < image.shape[0]
        ]

    try:
        hits = matches(_read_region(image.tobytes(), image.shape))
        if not hits and white_text:
            # The bundled model may join a nearby icon to white lettering.
            # Keep the same literal and bounds when changing its input.
            masked = cv2.cvtColor(white_mask(image), cv2.COLOR_GRAY2RGB)
            hits = matches(_read_region(masked.tobytes(), masked.shape))
            if not hits:
                hits = matches(_read_region(image.tobytes(), image.shape, 0.85))
    except Exception:  # noqa: BLE001 - no text evidence if OCR failed
        return None
    return hits[0] if len(hits) == 1 else None


def corroborate_text_candidate(
    screen: np.ndarray,
    template: np.ndarray,
    region: tuple[int, int, int, int],
    expected: str,
    reference_size: tuple[int, int],
    candidate: Match,
) -> Match | None:
    """Return the visual candidate only with a unique literal at its position.

    OCR supplies semantic corroboration, never an independent click location.
    Preserve the existing native template half-width/height tolerance.
    The caller owns the visual representation threshold and page exclusions.
    """
    if (
        screen.ndim != 3 or screen.shape[2] != 3 or not screen.size
        or template.ndim < 2 or not template.size or min(reference_size) <= 0
        or not expected.strip() or not math.isfinite(candidate.score)
        or not all(math.isfinite(value) for value in candidate.center)
    ):
        return None
    text = find_exact_text(screen, region, expected, reference_size)
    if text is None:
        return None
    return _agree_text_candidate(screen, template, reference_size, candidate, text)


def _agree_text_candidate(
    screen: np.ndarray,
    template: np.ndarray,
    reference_size: tuple[int, int],
    candidate: Match,
    text: Match,
) -> Match | None:
    width = template.shape[1] * screen.shape[1] / reference_size[0]
    height = template.shape[0] * screen.shape[0] / reference_size[1]
    if (
        abs(candidate.center[0] - text.center[0]) <= width / 2
        and abs(candidate.center[1] - text.center[1]) <= height / 2
    ):
        return candidate
    return None


def confirm_text_template(
    screen: np.ndarray,
    template: np.ndarray,
    region: tuple[int, int, int, int],
    expected: str,
    reference_size: tuple[int, int],
    *,
    threshold: float = 0.80,
    white_text: bool = False,
) -> Match | None:
    """Try a bounded visual fallback and confirm the candidate with literal text.

    ``threshold`` 是**调用方页面自己的**视觉门槛（默认沿用本函数历史的 0.80）。
    低通扫描与文字佐证的语义不随它改变：先低通、再过阈、再要求限区文字唯一且
    与该候选位置一致。标题类锚点可传自己原有的阈值，不必改成 0.80。
    """
    if not math.isfinite(threshold) or not 0 < threshold <= 1:
        raise ValueError(f"Invalid text-template threshold: {threshold!r}")
    for scale in TEXT_FALLBACK_SCALES:
        match = find_best_template(
            screen, template, region, reference_size,
            mode=MATCH_MODE_SMOOTH, template_scale=scale,
        )
        if match is not None and math.isfinite(match.score) and match.score >= threshold:
            text = (
                find_exact_text(screen, region, expected, reference_size, white_text=True)
                if white_text else find_exact_text(screen, region, expected, reference_size)
            )
            if text is None:
                return None
            # The existing multi-scale loop may continue when a literal exists
            # at another location, but not when no literal could be read.
            confirmed = _agree_text_candidate(screen, template, reference_size, match, text)
            if confirmed is not None:
                return confirmed
    return None


def read_text_backed_atom(
    screen: np.ndarray, atom: AtomEvidence, template: np.ndarray
) -> NativeAtomReading:
    reading = read_profile_atom(screen, atom, template)
    if reading.truth is not EvidenceTruth.ABSENT or not atom.title_literal:
        return reading
    match = confirm_text_template(
        screen, template, atom.region, atom.title_literal, atom.reference_size,
        threshold=atom.threshold,
    )
    if match is None:
        return reading
    attempt = replace(
        reading.attempt, mode=MATCH_MODE_SMOOTH, scale=match.scale,
        match=match, alternative=None, rejection=None,
    )
    return NativeAtomReading(EvidenceTruth.PRESENT, attempt, match)
