"""Category-independent same-representation geometry policy.

This is a candidate policy, not a click or page authorizer. Preserve the
native hot path; only search additional scales after a native miss. A common
calibration supplies allowed hypotheses, while bounded uncalibrated probes
are explicitly an offline experiment. No anchor name or backend is consulted.
"""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from . import matcher
from .vision_session import Anchor, ViewportProfile


@dataclass(frozen=True)
class GeometryResult:
    native: matcher.Match | None
    candidate: matcher.Match | None
    attempts: tuple[tuple[float, matcher.Match | None], ...]
    reason: str
    calibrated: bool

    @property
    def compatibility_score(self) -> matcher.Match | None:
        """Return a low native score for old diagnostic APIs on rejected fallback."""
        result = self.candidate if self.candidate is not None else self.native
        return result if result is not None and math.isfinite(result.score) else None


def _hit(result: matcher.Match | None, threshold: float) -> bool:
    return result is not None and math.isfinite(result.score) and result.score >= threshold


def geometry_candidate(
    screen: np.ndarray, anchor: Anchor,
    profile: ViewportProfile | None = None, *, bounded_trial: bool = False,
) -> GeometryResult:
    def locate(scale: float) -> matcher.Match | None:
        return matcher.find_best_template(
            screen, anchor.template, anchor.region, anchor.reference_size,
            mode=anchor.mode, template_scale=scale,
        )

    calibrated = (
        profile is not None and profile.reference_size == anchor.reference_size
        and profile.frame_size == (screen.shape[1], screen.shape[0])
    )
    native = locate(1.0)
    attempts = [(1.0, native)]
    if _hit(native, anchor.threshold):
        return GeometryResult(native, native, tuple(attempts), "native_hit", calibrated)
    if calibrated and profile is not None:
        supported = set(profile.supported_scales if bounded_trial else profile.geometry_search_scales)
        if not bounded_trial and 1.0 in profile.common_scales:
            return GeometryResult(native, None, tuple(attempts), "native_scale_supported", True)
        scales = sorted(
            (s for s in matcher.SCALE_FALLBACK_STEPS if s in supported),
            key=lambda s: (abs(s - profile.scale), abs(s - 1.0), s),
        )
    elif bounded_trial:
        scales = sorted(matcher.SCALE_FALLBACK_STEPS, key=lambda s: (abs(s - 1.0), s))
    else:
        return GeometryResult(native, None, tuple(attempts), "uncalibrated", False)
    hits: list[matcher.Match] = []
    for scale in scales:
        result = locate(scale)
        attempts.append((scale, result))
        if not _hit(result, anchor.threshold):
            continue
        unique = matcher.scan_unique_template(
            screen, anchor.template, anchor.threshold, anchor.region,
            anchor.reference_size, mode=anchor.mode, template_scale=scale,
        )
        if unique.rejection == "multiple_peaks":
            return GeometryResult(native, None, tuple(attempts), "multiple_peaks", calibrated)
        if unique.rejection is None and _hit(unique.best, anchor.threshold):
            assert unique.best is not None
            hits.append(unique.best)
    if not hits:
        return GeometryResult(native, None, tuple(attempts), "below_threshold", calibrated)
    first = hits[0]
    sx, sy = screen.shape[1] / anchor.reference_size[0], screen.shape[0] / anchor.reference_size[1]
    if any(math.hypot((h.center[0] - first.center[0]) / sx,
                      (h.center[1] - first.center[1]) / sy) > 6.0 for h in hits[1:]):
        return GeometryResult(native, None, tuple(attempts), "candidate_conflict", calibrated)
    return GeometryResult(native, first, tuple(attempts), "geometry_hit", calibrated)
