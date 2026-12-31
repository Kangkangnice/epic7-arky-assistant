"""Confirm text in a small region using the bundled offline OCR."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
import math
import re

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import (
    MATCH_MODE_SMOOTH,
    TEXT_FALLBACK_SCALES,
    TEXT_FALLBACK_NEAR_MISS,
    best_match_with_fallback,
    text_fallback_scales,
    Match,
    find_best_template,
    scan_repeated_templates,
    white_mask,
)


from auto_game_unified.core.recognition_trace import (
    CONTENT_PIXELS, frame_id, recognition_active, record_match, record_observation,
)
from auto_game_unified.core.vision_ocr import get_ocr_engine, run_ocr
from auto_game_unified.core.vision_session import Attempt, NativeAtomReading, read_profile_atom
from auto_game_unified.core.visual_evidence import AtomEvidence, EvidenceTruth


def _engine(*, shop_fast_literal: bool = False):
    if shop_fast_literal:
        return get_ocr_engine(single_threaded=True, shop_fast_literal=True)
    return get_ocr_engine(single_threaded=True)


def prepare_literal_ocr() -> None:
    """Load the existing navigation OCR profile before a decision frame is captured."""
    _engine()


@lru_cache(maxsize=48)
def _read_region(pixels: bytes, shape: tuple, scale: float = 2.0, *, shop_fast_literal: bool = False):
    engine = _engine(shop_fast_literal=True) if shop_fast_literal else _engine()
    if engine is None:
        raise RuntimeError("OCR unavailable")
    image = np.frombuffer(pixels, dtype=np.uint8).reshape(shape)
    enlarged = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    lines, _ = run_ocr(engine, cv2.cvtColor(enlarged, cv2.COLOR_RGB2BGR), use_cls=False)
    return tuple(
        ("".join(text.split()), float(score), np.asarray(box).mean(axis=0) / scale)
        for box, text, score in lines or ()
    )


def read_single_content_literal(
    screen: np.ndarray, region: frame_geometry.ContentSearchRegion,
    *, pattern: re.Pattern[str] | None = None,
) -> str | None:
    """Read one complete visible field on the canonical frame, without authorizing input.

    Compare the shared enlarged and original OCR measurements. Conflicting
    nonempty labels or multiple lines are unconfirmed; a single label must
    pass the public literal confidence gate. A supplied format excludes malformed
    readings (e.g. a clipped numeric delimiter); two valid differing values conflict.
    The caller validates its business meaning.
    """
    frame_geometry.require_content_search(screen, region)
    patch = frame_geometry.read_content_roi(screen, region).pixels
    observed: dict[str, tuple[float, tuple[int, int]]] = {}
    rejection = None
    try:
        for scale in (2.0, 1.0):
            rows = _read_region(patch.tobytes(), patch.shape, scale)
            if len(rows) > 1:
                rejection = "multiple_lines"
                break
            if not rows:
                continue
            label, score, (cx, cy) = rows[0]
            if not label or not math.isfinite(score) or not (
                math.isfinite(cx) and math.isfinite(cy)
                and 0 <= round(cx) < patch.shape[1] and 0 <= round(cy) < patch.shape[0]
            ):
                rejection = "invalid_text"
                break
            if pattern is not None and pattern.fullmatch(label) is None:
                continue
            point = (region.rect[0] + round(cx), region.rect[1] + round(cy))
            if label not in observed or score > observed[label][0]:
                observed[label] = (score, point)
        if len(observed) > 1:
            rejection = "conflicting_text"
    except Exception:  # OCR unavailable is not permission to act.
        rejection = "unavailable"
    accepted = next(iter(observed.items())) if len(observed) == 1 and rejection is None else None
    if accepted is not None and not 0.62 <= accepted[1][0] <= 1:
        rejection = "low_confidence"
        accepted = None
    if recognition_active() and frame_id(screen) is not None:
        record_observation(
            "single_content_literal", "ocr", "unique" if accepted else (rejection or "absent"),
            frame=screen, region=region.rect, threshold=0.62,
            score=accepted[1][0] if accepted else None,
            center=accepted[1][1] if accepted else None,
            coordinate_space=CONTENT_PIXELS,
            details={"readings": [{"text": label, "confidence": result[0]} for label, result in observed.items()]},
        )
    return accepted[0] if accepted else None


@dataclass(frozen=True, slots=True)
class ExactTextTraceSource:
    """Captured frame and pixel origin of an unscaled, equivalent local OCR view."""

    frame: np.ndarray
    origin: tuple[int, int]
    reference_size: tuple[int, int]


def find_exact_text(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
    expected: str,
    reference_size: tuple[int, int],
    *,
    white_text: bool = False,
    prefer_white_mask: bool = False,
    trace_source: ExactTextTraceSource | None = None,
) -> Match | None:
    """精确区域内唯一字面；调用方提供页面/动作保护。prefer_white_mask 仅商店专用。"""
    return _find_literal(screen, region, expected, reference_size,
                         white_text=white_text, prefer_white_mask=prefer_white_mask,
                         trace_source=trace_source)


def _find_literal(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
    expected: str,
    reference_size: tuple[int, int],
    *,
    white_text: bool,
    prefer_white_mask: bool = False,
    trace_source: ExactTextTraceSource | None = None,
    strict_original: bool = False,
) -> Match | None:
    """Existing callers keep the Match | None contract; status is for strict atoms."""
    return _find_literal_outcome(
        screen, region, expected, reference_size, white_text=white_text,
        prefer_white_mask=prefer_white_mask, trace_source=trace_source,
        strict_original=strict_original,
    )[0]


def _find_literal_outcome(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
    expected: str,
    reference_size: tuple[int, int],
    *,
    white_text: bool,
    prefer_white_mask: bool = False,
    trace_source: ExactTextTraceSource | None = None,
    strict_original: bool = False,
) -> tuple[Match | None, str]:
    if screen.ndim != 3 or screen.shape[2] != 3 or not screen.size or min(reference_size) <= 0:
        return None, "invalid_frame"
    if (reference_size in (frame_geometry.RENDER_SIZE, frame_geometry.PORTRAIT_SIZE)
            and (screen.dtype != np.uint8 or screen.shape[:2] != reference_size[::-1])):
        return None, "invalid_frame"
    sx = screen.shape[1] / reference_size[0]
    sy = screen.shape[0] / reference_size[1]
    x, y, width, height = region
    if min(x, y) < 0 or min(width, height) <= 0:
        return None, "invalid_frame"
    left, top = round(x * sx), round(y * sy)
    image = screen[top:round((y + height) * sy), left:round((x + width) * sx)]
    if image.size == 0:
        return None, "invalid_frame"
    trace_frame, trace_region, trace_reference = screen, region, reference_size
    dx = dy = 0
    if trace_source is not None:
        dx, dy = trace_source.origin
        trace_frame = trace_source.frame
        trace_reference = trace_source.reference_size
        trace_region = (left + dx, top + dy, image.shape[1], image.shape[0])

    def trace_point(point: tuple[int, int]) -> tuple[int, int]:
        return point[0] + dx, point[1] + dy

    def point_in_content_region(cx: float, cy: float) -> bool:
        return 0 <= round(cx) < image.shape[1] and 0 <= round(cy) < image.shape[0]

    def should_trace() -> bool:
        return recognition_active() and (not strict_original or frame_id(trace_frame) is not None)

    trace_space = CONTENT_PIXELS if strict_original else None

    def matches(lines, representation):
        hits = [
            Match((left + round(cx), top + round(cy)), score)
            for text, score, (cx, cy) in lines
            if text.rstrip("。") == expected.rstrip("。")
            and math.isfinite(score) and score >= 0.62
            and math.isfinite(cx) and math.isfinite(cy)
            and 0 <= cx < image.shape[1] and 0 <= cy < image.shape[0]
            and (not strict_original or point_in_content_region(cx, cy))
        ]
        if should_trace():
            cap = 32
            record_observation(
                "literal_text", "ocr", "unique" if len(hits) == 1 else
                "ambiguous" if hits else "not_accepted", frame=trace_frame,
                region=trace_region, threshold=0.62,
                score=hits[0].score if len(hits) == 1 else None,
                center=trace_point(hits[0].center) if len(hits) == 1 else None,
                coordinate_space=trace_space,
                details={
                    "expected": expected, "representation": representation,
                    "reference_size": trace_reference,
                    "line_count": len(lines),
                    "retained_line_count": min(len(lines), cap),
                    "lines": [
                        {"text": text[:160], "text_truncated": len(text) > 160,
                         "confidence": float(score) if math.isfinite(score) else None,
                         "center": trace_point((left + round(cx), top + round(cy)))
                         if math.isfinite(cx) and math.isfinite(cy)
                         and (not strict_original or point_in_content_region(cx, cy)) else None}
                        for text, score, (cx, cy) in lines[:cap]
                    ],
                    "accepted_count": len(hits),
                },
            )
        return hits

    try:
        hits = []
        white_only = prefer_white_mask
        if white_only:
            # White UI lettering: OCR only the bright-pixel mask. This skips
            # detector work over busy animated backgrounds and is the sole
            # representation for these callers; sparse white pixels cannot
            # hold the expected bright literal.
            mask = white_mask(image)
            if int(np.count_nonzero(mask)) >= 16:
                masked = cv2.cvtColor(mask, cv2.COLOR_GRAY2RGB)
                hits = matches(
                    _read_region(masked.tobytes(), masked.shape, shop_fast_literal=True),
                    "white_mask_2x",
                )
        else:
            hits = matches(_read_region(image.tobytes(), image.shape), "raw_2x")
        if not hits and white_text and not white_only:
            # The bundled model may join a nearby icon to white lettering.
            # Keep the same literal and bounds when changing its input.
            masked = cv2.cvtColor(white_mask(image), cv2.COLOR_GRAY2RGB)
            hits = matches(_read_region(masked.tobytes(), masked.shape), "white_mask_2x")
            if not hits:
                hits = matches(_read_region(image.tobytes(), image.shape, 0.85), "raw_0.85x")
    except Exception as error:  # noqa: BLE001 - no text evidence if OCR failed
        if should_trace():
            record_observation("literal_text", "ocr", "unavailable", frame=trace_frame,
                               region=trace_region, coordinate_space=trace_space,
                               details={"expected": expected, "error_type": type(error).__name__})
        return None, "unavailable"
    status = "unique" if len(hits) == 1 else "ambiguous" if hits else "not_accepted"
    return (hits[0] if len(hits) == 1 else None), status


def find_exact_content_text(
    screen: np.ndarray,
    region: frame_geometry.ContentSearchRegion,
    expected: str,
    *,
    white_text: bool = False,
) -> Match | None:
    """Read a literal from a canonical capture and return its content-pixel center."""
    frame_geometry.require_content_search(screen, region)
    return _find_literal(screen, region.rect, expected, frame_geometry.RENDER_SIZE,
                         white_text=white_text, strict_original=True)


def read_literal_atom(screen: np.ndarray, atom: AtomEvidence) -> NativeAtomReading:
    """Read a declared OCR-only atom through the same literal reader as other routes.

    Both the route state machine and evidence diagnostics call this single
    function so their truth and click center never diverge.
    """
    if atom.reference_size == frame_geometry.RENDER_SIZE:
        region = frame_geometry.ContentSearchRegion(atom.region)
        frame_geometry.require_content_search(screen, region)
        match, status = _find_literal_outcome(
            screen, region.rect, atom.ocr_literal, frame_geometry.RENDER_SIZE,
            white_text=False, strict_original=True,
        )
    elif atom.reference_size == frame_geometry.PORTRAIT_SIZE:
        frame_geometry.require_portrait_frame(screen)
        x, y, w, h = atom.region
        if min(x, y) < 0 or min(w, h) <= 0 or x+w > screen.shape[1] or y+h > screen.shape[0]:
            raise ValueError("literal OCR region outside portrait frame")
        match, status = _find_literal_outcome(
            screen, atom.region, atom.ocr_literal, atom.reference_size, white_text=False,
        )
    else:
        raise ValueError("literal atom must declare an original game frame size")
    if status == "unique":
        truth = EvidenceTruth.PRESENT
    elif status == "not_accepted":
        truth = EvidenceTruth.ABSENT
    else:
        # Ambiguity or an OCR failure is not an independently observed absence;
        # strict page contracts must not treat it as a confirmed exclusion.
        truth = EvidenceTruth.UNKNOWN
    return NativeAtomReading(
        truth,
        Attempt(
            mode="ocr", scale=2.0, match=match, threshold=0.62,
            rejection=None if truth is not EvidenceTruth.UNKNOWN else status,
        ),
        match if truth is EvidenceTruth.PRESENT else None,
    )


def find_foreground_white_text(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
    expected: str,
    reference_size: tuple[int, int],
) -> Match | None:
    """Read bright white text. Callers still confirm the visible page and enablement."""
    match = find_exact_text(screen, region, expected, reference_size, white_text=True)
    return match if match and foreground_text_is_bright(screen, match.center, reference_size) else None


def foreground_text_is_bright(
    screen: np.ndarray, point: tuple[int, int], reference_size: tuple[int, int],
) -> bool:
    x, y = point
    dx = max(1, round(32 * screen.shape[1] / reference_size[0]))
    dy = max(1, round(12 * screen.shape[0] / reference_size[1]))
    glyph = screen[max(0, y - dy):y + dy, max(0, x - dx):x + dx]
    measured = float(np.percentile(glyph.min(axis=2), 99)) if glyph.size else None
    result = measured is not None and measured >= 130
    record_observation("foreground_text_brightness", "color", "hit" if result else
                       "unavailable" if measured is None else "below_threshold",
                       frame=screen, threshold=130,
                       details={"percentile_99": measured, "point": point})
    return result


def button_highlight_visible(
    screen: np.ndarray, point: tuple[int, int], reference_size: tuple[int, int],
) -> bool:
    """Verify a colored surface just below a button's text, including gold and blue variants."""
    sx, sy = screen.shape[1] / reference_size[0], screen.shape[0] / reference_size[1]
    x, y = point
    dx = max(1, round(42 * sx))
    strip = screen[y + round(17 * sy):y + round(38 * sy), max(0, x - dx):x + dx]
    if not strip.size:
        return False
    mask = cv2.inRange(
        cv2.cvtColor(strip, cv2.COLOR_RGB2HSV),
        np.array((0, 60, 70), dtype=np.uint8),
        np.array((179, 255, 255), dtype=np.uint8),
    )
    ratio = cv2.countNonZero(mask) / mask.size
    result = ratio >= 0.25
    record_observation("button_highlight", "color", "hit" if result else "below_threshold",
                       frame=screen, threshold=0.25,
                       details={"coverage": ratio, "point": point})
    return result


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


def _candidate_region(screen, template, region, reference_size, match):
    """Intersect a repeated control's footprint with the reference OCR bounds."""
    frame_height, frame_width = screen.shape[:2]
    ref_width, ref_height = reference_size
    width = max(1, round(template.shape[1] * match.scale))
    height = max(1, round(template.shape[0] * match.scale))
    x, y = match.center
    left = round(x * ref_width / frame_width) - width // 2
    top = round(y * ref_height / frame_height) - height // 2
    roi_x, roi_y, roi_width, roi_height = region
    right = min(left + width, roi_x + roi_width, ref_width)
    bottom = min(top + height, roi_y + roi_height, ref_height)
    left = max(left, roi_x)
    top = max(top, roi_y)
    return left, top, right - left, bottom - top


def confirm_text_template(
    screen: np.ndarray,
    template: np.ndarray,
    region: tuple[int, int, int, int],
    expected: str,
    reference_size: tuple[int, int],
    *,
    threshold: float = 0.80,
    white_text: bool = False,
    repeated: bool = False,
    trace_source: ExactTextTraceSource | None = None,
) -> Match | None:
    """Try a bounded visual fallback and confirm the candidate with literal text.

    ``threshold`` 是**调用方页面自己的**视觉门槛（默认 0.80）。
    低通扫描与文字佐证的语义不随它改变：先低通、再过阈、再要求限区文字唯一且
    与该候选位置一致。标题类锚点可传入自身阈值。
    """
    if not math.isfinite(threshold) or not 0 < threshold <= 1:
        raise ValueError(f"Invalid text-template threshold: {threshold!r}")
    for scale in TEXT_FALLBACK_SCALES:
        match = find_best_template(
            screen, template, region, reference_size,
            mode=MATCH_MODE_SMOOTH, template_scale=scale,
        )
        if match is not None and math.isfinite(match.score) and match.score >= threshold:
            text_region = (
                _candidate_region(screen, template, region, reference_size, match) if repeated else region
            )
            if trace_source is not None:
                text = find_exact_text(screen, text_region, expected, reference_size,
                                       white_text=white_text, trace_source=trace_source)
            else:
                text = (
                    find_exact_text(screen, text_region, expected, reference_size, white_text=True)
                    if white_text else find_exact_text(screen, text_region, expected, reference_size)
                )
            if text is None and repeated:
                continue
            if text is None:
                return None
            # The existing multi-scale loop may continue when a literal exists
            # at another location, but not when no literal could be read.
            confirmed = _agree_text_candidate(screen, template, reference_size, match, text)
            if confirmed is not None:
                return confirmed
    return None


def confirm_scoped_modal_title(
    screen: np.ndarray,
    template: np.ndarray,
    region: tuple[int, int, int, int],
    expected: str,
    reference_size: tuple[int, int],
    threshold: float,
    raw: Match | None,
) -> Match | None:
    """Only a PC/verified overseas near miss can invoke exact title corroboration."""
    if (
        raw is None or not math.isfinite(raw.score) or raw.score >= threshold
        or not text_fallback_scales() or raw.score < threshold - TEXT_FALLBACK_NEAR_MISS
    ):
        return None
    return confirm_text_template(
        screen, template, region, expected, reference_size, threshold=threshold,
    )


def locate_scoped_modal_title(
    name: str,
    screen: np.ndarray,
    template: np.ndarray,
    region: tuple[int, int, int, int],
    expected: str,
    reference_size: tuple[int, int],
    threshold: float,
) -> Match | None:
    raw = best_match_with_fallback(name, screen, template, threshold, region, reference_size)
    if raw is not None and math.isfinite(raw.score) and raw.score >= threshold:
        return raw
    confirmed = confirm_scoped_modal_title(screen, template, region, expected, reference_size, threshold, raw)
    if confirmed is not None:
        record_match(name, "smooth+exact_text", threshold, region, confirmed, frame=screen, template=template)
    return confirmed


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


# ---- 逐行控件的身份判据：像素给位置，文字给身份 --------------------------
#
# 为什么需要它：``scan_repeated_*`` 一律按像素分认行，而像素比对**不具备尺度
# 不变性** —— 同一行画小 6%，分数可以从 0.928 掉到 0.683（阈 0.80），整行静默
# 消失，业务分不出「这行没有控件」与「这行没认出来」。
#
# 为什么不能靠 ``scan_repeated_with_fallback`` 补：它的补测条件是**原样空手**。
# 一屏四行认出三行、漏掉一行时原样并非空手，不会触发任何补测 —— 而「部分命中」
# 恰恰是漏行最常见的形态。
#
# 边界（改之前先读这三条）：
#   ① 不改任何阈值。``passed`` 仍由调用方自己的像素口径给出，本入口不参与判定。
#   ② 位置永远来自模板。文字只回答「这一行是不是它」，**不用文字坐标去点**
#      （0009 §3「不允许 OCR 单独点击」）。
#   ③ 不静默。既不 accept 也不 reject 的读数一律进 ``unconfirmed``，调用方必须
#      报出去，不许当成「这一行没有控件」。


@dataclass(frozen=True)
class RepeatedRowScan:
    """一屏多行控件的读数结果，按「身份怎么定下来的」分开记。

    ``candidates`` 是业务可用的行（调用方像素已确认的 + 文字确认救回的）；
    ``rescued`` 是像素没过阈、靠文字救回的那些；
    ``rejected`` 是读成明确非本行文案的行（业务上就该跳过）；
    ``unconfirmed`` 是身份没定下来的行 —— 不许用，但**必须报出去**。
    ``rejection`` 只在结构性失败（比例不符 / 模板大于区域 / 候选预算耗尽）时非空。
    """

    candidates: tuple[Match, ...] = ()
    rescued: tuple[Match, ...] = ()
    rejected: tuple[Match, ...] = ()
    unconfirmed: tuple[Match, ...] = ()
    rejection: str | None = None


def scan_repeated_by_literal(
    screen: np.ndarray,
    template: np.ndarray,
    *,
    region: tuple[int, int, int, int],
    reference_size: tuple[int, int],
    passed: Sequence[Match],
    probe_threshold: float,
    min_gap: int,
    accept: str | re.Pattern[str],
    reject_prefixes: tuple[str, ...] = (),
    label_min_score: float = 0.62,
    label_cache: dict[int, str] | None = None,
    max_matches: int = 128,
) -> RepeatedRowScan:
    """逐行控件：**像素给位置，控件本体的文字给身份**。

    调用方给三样东西：``passed``（自己那套像素口径已经确认的行，判定与从前一字
    不差）、``accept``（这一行该写什么字；``str`` 为全等，``re.Pattern`` 为
    ``fullmatch``）、``reject_prefixes``（明确不属于本行的文案前缀）。

    其余读数一律归 ``unconfirmed``：读不出、或读成一个既不 accept 也 reject 不掉
    的字（多为误读，如「支援1个」被读成「支覆1个」）—— 这种必须报出去，否则一次
    误读就把真控件吞了。

    ``label_cache`` 按行 y 缓存读数：同一行会被逐帧重判，而读字很贵（首次约
    1.3 秒，同帧同区域第二次起 0 毫秒）；列表滚动或重排后**调用方负责清空**。
    """

    # 探测可从内容区取图，但文字复核和行缓存仍绑定原帧、原坐标。
    probe = scan_repeated_templates(
        screen, template, probe_threshold, region=region,
        reference_size=reference_size, min_gap=min_gap, max_matches=max_matches,
    )
    if probe.rejection is not None:
        return RepeatedRowScan(rejection=probe.rejection)
    height, width = template.shape[:2]
    # 与 ``scan_repeated_templates`` 的方形抑制同一把尺子：它按画布比例放大
    # ``min_gap``，这里若用未缩放的值，窗口尺度 ≠ 1 时同一行会被算两次。
    gap = max(1, round(min_gap * screen.shape[1] / reference_size[0]))
    rescued: list[Match] = []
    rejected: list[Match] = []
    unconfirmed: list[Match] = []
    for match in probe.matches:
        if any(abs(match.center[1] - row.center[1]) < gap for row in passed):
            continue
        label = read_row_label(
            screen, (int(match.center[0]), int(match.center[1])), (width, height),
            label_cache, label_min_score,
        )
        if label is not None and _label_accepts(label, accept):
            rescued.append(match)
        elif label is not None and reject_prefixes and label.startswith(reject_prefixes):
            rejected.append(match)
        else:
            unconfirmed.append(match)
    return RepeatedRowScan(
        candidates=(*passed, *rescued),
        rescued=tuple(rescued),
        rejected=tuple(rejected),
        unconfirmed=tuple(unconfirmed),
    )


def _label_accepts(label: str, accept: str | re.Pattern[str]) -> bool:
    return accept.fullmatch(label) is not None if isinstance(accept, re.Pattern) else label == accept


def read_row_label(
    screen: np.ndarray,
    center: tuple[int, int],
    size: tuple[int, int],
    cache: dict[int, str] | None = None,
    min_score: float = 0.62,
) -> str | None:
    """读出一行控件本体上的字；读不出返回 ``None``。

    只裁控件本体（按模板宽高），**不扩边**：同一列上方常有计数之类的文字
    （如「持有：N」），裁进来说明取错了地方。

    读字失败按「读不出」处理，不外抛 —— OCR 故障不许影响判据本身。
    """

    width, height = size
    if cache is not None and center[1] in cache:
        return cache[center[1]] or None
    left, top = center[0] - width // 2, center[1] - height // 2
    if left < 0 or top < 0:
        return None
    patch = screen[top:top + height, left:left + width]
    if patch.ndim != 3 or patch.shape[0] != height or patch.shape[1] != width:
        return None
    try:
        hits = _read_region(patch.tobytes(), patch.shape)
    except Exception:  # noqa: BLE001 - 读字失败按「读不出」处理，不许影响判据
        return None
    for text, score, _center in hits:
        if score < min_score:
            continue
        if cache is not None:
            cache[center[1]] = text
        return text
    if cache is not None:
        cache[center[1]] = ""
    return None
