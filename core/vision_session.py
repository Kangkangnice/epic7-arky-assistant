"""Backend-independent visual observation, separate from action authorization.

A session freezes calibration and category policies. The existing matcher is
the sole scoring implementation. This module produces candidates only; callers
must still validate foreground, enabled state, business conditions and receipt.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

from auto_game_unified.core.recognition_trace import recognition_active, recognition_scope, record_observation
from dataclasses import asdict, dataclass, replace
from functools import wraps
from typing import Callable, Iterator, ParamSpec, TypeVar
import math

import numpy as np

from . import frame_geometry, matcher
from .visual_evidence import AtomEvidence, EvidenceTruth, VisualKind

Region = tuple[int, int, int, int]
Size = tuple[int, int]


@dataclass(frozen=True)
class RepresentationRule:
    """Explicit category-level experimental representation calibration.

    A different representation owns its own threshold and evidence identifier.
    The default registry is empty. A rule is not a page or input permission.
    Only raw-to-smooth text is supported here; white-mask and color evidence
    must keep their existing representation. Combined scale/representation
    fallback requires a separate evaluation and is not implemented implicitly.
    """

    kind: VisualKind
    threshold: float
    evidence_id: str

    def __post_init__(self) -> None:
        if self.kind is not VisualKind.TEXT:
            raise ValueError("Only independently calibrated raw text may switch representation")
        if not math.isfinite(self.threshold) or not 0 < self.threshold <= 1:
            raise ValueError("Invalid independent representation threshold")
        if not self.evidence_id.strip():
            raise ValueError("Missing representation calibration evidence")


@dataclass(frozen=True)
class Anchor:
    template: np.ndarray
    region: Region
    threshold: float
    reference_size: Size
    mode: str = matcher.MATCH_MODE_RAW

    def __post_init__(self) -> None:
        if not math.isfinite(self.threshold) or not -1 <= self.threshold <= 1:
            raise ValueError("Invalid anchor threshold")
        x, y, w, h = self.region
        width, height = self.reference_size
        # Existing evidence profiles sometimes end beyond the canvas (e.g. arena
        # list_ready y=900,h=250). The authoritative matcher clips the right/bottom
        # edge, so preserve that ROI rather than changing its business meaning.
        if min(x, y) < 0 or min(w, h, width, height) <= 0 or x >= width or y >= height:
            raise ValueError("Anchor region outside reference canvas")
        if self.mode not in matcher.MATCH_MODES:
            raise ValueError("Invalid matching representation")


@dataclass(frozen=True)
class ViewportProfile:
    reference_size: Size
    scale: float
    scales: tuple[float, ...]
    anchor_count: int
    frame_size: Size | None = None
    anchor_scales: tuple[float, ...] = ()
    anchor_peak_scales: tuple[float, ...] = ()
    common_scales: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        allowed = (1.0, *matcher.SCALE_FALLBACK_STEPS)
        if min(self.reference_size) <= 0 or self.anchor_count < 2:
            raise ValueError("Calibration requires two independent anchors")
        if not math.isfinite(self.scale) or not self.scales:
            raise ValueError("Invalid calibration")
        if any(s not in allowed for s in self.scales):
            raise ValueError("Scale outside tested search range")
        if not min(self.scales) - 1e-9 <= self.scale <= max(self.scales) + 1e-9:
            raise ValueError("Estimate outside scale candidates")
        if self.frame_size is not None and min(self.frame_size) <= 0:
            raise ValueError("Invalid calibrated frame size")
        if self.anchor_scales and (
            len(self.anchor_scales) != self.anchor_count
            or any(scale not in allowed for scale in self.anchor_scales)
            or max(self.anchor_scales) - min(self.anchor_scales) > 0.0100001
        ):
            raise ValueError("Inconsistent calibration evidence")
        if self.anchor_peak_scales and (
            len(self.anchor_peak_scales) != self.anchor_count
            or any(scale not in allowed for scale in self.anchor_peak_scales)
        ):
            raise ValueError("Invalid calibration peaks")
        if self.common_scales and (
            any(scale not in allowed for scale in self.common_scales)
            or self.scale not in self.common_scales
        ):
            raise ValueError("Calibration estimate lacks common support")


    @property
    def supported_scales(self) -> tuple[float, ...]:
        """Measured shared support; legacy injected profiles keep their explicit range.

        Per-anchor best peaks and nearby trial scales are diagnostic hypotheses,
        not jointly accepted measurements. Calibrate always supplies common_scales.
        """
        return self.common_scales or self.scales

    @property
    def geometry_search_scales(self) -> tuple[float, ...]:
        """A jointly accepted native scale is not evidence of actual scale drift.

        Keep broad support for diagnostic experiments, but do not promote a
        near-native resampling merely because several rasterized anchors also
        tolerate it. Explicit old experimental profiles retain their range.
        """
        if 1.0 in self.common_scales:
            return (1.0,)
        return self.supported_scales


@dataclass(frozen=True)
class Attempt:
    mode: str
    scale: float
    match: matcher.Match | None
    alternative: matcher.Match | None = None
    rejection: str | None = None
    threshold: float | None = None


@dataclass(frozen=True)
class Observation:
    attempts: tuple[Attempt, ...]
    candidate: matcher.Match | None
    rejection: str | None
    strategy: str | None


@dataclass(frozen=True)
class NativeAtomReading:
    """Single native measurement: absence, ambiguity and a click candidate differ."""
    truth: EvidenceTruth
    attempt: Attempt
    candidate: matcher.Match | None = None


@dataclass(frozen=True)
class NativeGroupReading:
    """All mandatory variants were measured; no hidden alternative may authorize input."""
    truth: EvidenceTruth
    candidate: matcher.Match | None
    selected_index: int | None
    rejection: str | None = None


def combine_native_readings(
    readings: tuple[NativeAtomReading | None, ...],
    frame_size: Size,
    reference_size: Size,
    *,
    cardinality: str = "single",
    tolerance: float = 6.0,
) -> NativeGroupReading:
    """Combine same-semantics, same-representation alternatives.

    Preserve primary-first candidate selection only when all positive variants
    agree in reference coordinates. Missing and ambiguous variants are unknown,
    not permission to pick another variant. Repeated presence has no click point.
    """
    if cardinality not in ("single", "repeated") or min(*frame_size, *reference_size) <= 0:
        raise ValueError("Invalid group geometry or cardinality")
    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("Invalid group tolerance")
    if not readings or any(r is None or r.truth is EvidenceTruth.UNKNOWN for r in readings):
        return NativeGroupReading(EvidenceTruth.UNKNOWN, None, None, "variant_unknown")
    hits = [(i, r) for i, r in enumerate(readings)
            if r is not None and r.truth is EvidenceTruth.PRESENT]
    if not hits:
        return NativeGroupReading(EvidenceTruth.ABSENT, None, None)
    index, first = hits[0]
    if cardinality == "repeated":
        return NativeGroupReading(EvidenceTruth.PRESENT, None, index)
    if first.candidate is None:
        return NativeGroupReading(EvidenceTruth.UNKNOWN, None, None, "variant_missing_candidate")
    sx = frame_size[0] / reference_size[0]
    sy = frame_size[1] / reference_size[1]
    for _, hit in hits[1:]:
        if hit.candidate is None or math.hypot(
            (hit.candidate.center[0] - first.candidate.center[0]) / sx,
            (hit.candidate.center[1] - first.candidate.center[1]) / sy,
        ) > tolerance:
            return NativeGroupReading(EvidenceTruth.UNKNOWN, None, None, "variant_conflict")
    return NativeGroupReading(EvidenceTruth.PRESENT, first.candidate, index)


@dataclass(frozen=True)
class PresenceObservation:
    """Existence evidence only, deliberately no candidate for an input action."""
    truth: EvidenceTruth
    attempt: Attempt


def _overlap(left: Region, right: Region) -> bool:
    x, y, w, h = left
    a, b, c, d = right
    return x < a + c and a < x + w and y < b + d and b < y + h


def _valid_hit(match: matcher.Match | None, threshold: float) -> bool:
    return match is not None and math.isfinite(match.score) and match.score >= threshold


def _locate(
    screen: np.ndarray, anchor: Anchor, mode: str, scale: float,
    *, threshold: float | None = None,
) -> Attempt:
    limit = anchor.threshold if threshold is None else threshold
    scan = matcher.scan_unique_template(
        screen, anchor.template, limit, region=anchor.region,
        reference_size=anchor.reference_size, mode=mode, template_scale=scale,
    )
    return Attempt(mode, scale, scan.best, scan.alternative, scan.rejection, limit)


def calibrate(screen: np.ndarray, anchors: tuple[Anchor, ...]) -> ViewportProfile | None:
    """Estimate local UI scale from non-overlapping, consistent stable anchors.

    Anchor identity and foreground are supplied by the caller's preflight
    contract. This estimator cannot establish that semantic identity itself.
    Require a scale independently supported by every anchor; a different
    local score peak alone is not evidence of a different canvas size.
    """
    if len(anchors) < 2 or screen.ndim != 3 or screen.shape[2] != 3 or screen.size == 0:
        return None
    reference = anchors[0].reference_size
    if any(a.reference_size != reference for a in anchors):
        return None
    if any(
        _overlap(a.region, b.region) or np.array_equal(a.template, b.template)
        for i, a in enumerate(anchors) for b in anchors[i + 1:]
    ):
        return None
    sx = screen.shape[1] / reference[0]
    sy = screen.shape[0] / reference[1]
    if abs(sx - sy) > 0.02:
        return None
    steps = (1.0, *matcher.SCALE_FALLBACK_STEPS)
    ranks: list[dict[float, int]] = []
    peaks: list[float] = []
    for anchor in anchors:
        attempts = [_locate(screen, anchor, anchor.mode, scale) for scale in steps]
        if any(a.rejection == "multiple_peaks" for a in attempts):
            return None
        hits = [a for a in attempts if a.rejection is None and _valid_hit(a.match, anchor.threshold)]
        if not hits:
            return None

        def rank(attempt: Attempt) -> tuple[float, float]:
            return (
                attempt.match.score if attempt.match is not None else -math.inf,
                -abs(attempt.scale - 1.0),
            )

        ordered = sorted(hits, key=rank, reverse=True)
        winner = ordered[0]
        assert winner.match is not None
        for hit in hits:
            assert hit.match is not None
            if math.hypot(
                (hit.match.center[0] - winner.match.center[0]) / sx,
                (hit.match.center[1] - winner.match.center[1]) / sy,
            ) > 6.0:
                return None
        peaks.append(winner.scale)
        ranks.append({hit.scale: index for index, hit in enumerate(ordered)})

    # A rasterized glyph can peak at a slightly different scale from an icon,
    # even though both support the original geometry at their own thresholds.
    # Intersect accepted scales first. No common scale means no calibration.
    # Rank within each anchor, never average scores across representations.
    common = set(ranks[0]).intersection(*(set(rank) for rank in ranks[1:]))
    if not common:
        return None
    estimate = min(common, key=lambda scale: (
        sum(rank[scale] for rank in ranks), abs(scale - 1.0), scale,
    ))
    candidates = tuple(sorted(
        (s for s in steps if abs(s - estimate) <= 0.0100001),
        key=lambda s: (abs(s - estimate), abs(s - 1.0), s),
    ))
    return ViewportProfile(
        reference, estimate, candidates, len(anchors),
        (screen.shape[1], screen.shape[0]), (estimate,) * len(anchors),
        tuple(peaks), tuple(sorted(common)),
    )


@dataclass(frozen=True)
class VisionSession:
    """Read-only candidate session; category policy is explicitly approved.

    Native observations are always available. Non-native strategies require a
    calibrated profile and an approved category, not a template name or backend.
    Candidate agreement across strategies and independent peaks within a
    single strategy are checked. This interface is for single-target anchors.
    """
    profile: ViewportProfile | None = None
    approved_kinds: frozenset[VisualKind] = frozenset()
    # Existing bounded scale steps; position agreement uses reference pixels.
    candidate_tolerance: float = 6.0
    representation_rules: tuple[RepresentationRule, ...] = ()

    def __post_init__(self) -> None:
        if not math.isfinite(self.candidate_tolerance) or self.candidate_tolerance < 0:
            raise ValueError("Invalid candidate tolerance")
        kinds = tuple(rule.kind for rule in self.representation_rules)
        if len(set(kinds)) != len(kinds) or any(kind not in self.approved_kinds for kind in kinds):
            raise ValueError("Duplicate or unapproved representation rule")

    def read_native_atom(
        self, screen: np.ndarray, anchor: Anchor, *, cardinality: str = "single",
        text_fallback: bool = False, arena_state_text: bool = False,
    ) -> NativeAtomReading:
        """Strict native evidence for migrated page and action consumers.

        Repeated presence does not provide a single coordinate. Unmeasured,
        invalid or ambiguous single targets are UNKNOWN, never negative.

        ``text_fallback`` is an explicit matching policy. It keeps
        the raw representation as the first and authoritative measurement; PC
        and the verified overseas emulator profile may re-measure a finite
        raw near miss with their bounded text scales. White-mask anchors
        never switch representation.
        """
        if cardinality not in ("single", "repeated"):
            raise ValueError("Unknown atom cardinality")
        if arena_state_text:
            return self._read_text_atom(screen, anchor, cardinality, arena_state_text=True)
        if text_fallback:
            return self._read_text_atom(screen, anchor, cardinality)
        presence = self.observe_presence(screen, anchor)
        if cardinality == "repeated":
            return NativeAtomReading(presence.truth, presence.attempt)
        if presence.attempt.rejection is not None:
            return NativeAtomReading(EvidenceTruth.UNKNOWN, presence.attempt)
        candidate = (
            presence.attempt.match if presence.truth is EvidenceTruth.PRESENT else None
        )
        return NativeAtomReading(presence.truth, presence.attempt, candidate)

    def _read_text_atom(
        self, screen: np.ndarray, anchor: Anchor, cardinality: str,
        *, arena_state_text: bool = False,
    ) -> NativeAtomReading:
        native = _locate(screen, anchor, anchor.mode, 1.0)
        attempts = [native]
        # The arena state pair compares the same original-size and 1.01
        # text candidates as the actual route; do not widen the state templates.
        scales = (1.0, 1.01) if arena_state_text else matcher.text_fallback_scales()
        if (
            scales
            and anchor.mode == matcher.MATCH_MODE_RAW
            and native.rejection is None
            and not _valid_hit(native.match, anchor.threshold)
            and native.match is not None
            and native.match.score >= (
                anchor.threshold - matcher.TEXT_FALLBACK_NEAR_MISS
            )
        ):
            with matcher.ladder_preparation():
                for scale in scales:
                    if scale != 1.0 or arena_state_text:
                        attempts.append(_locate(
                            screen, anchor, matcher.MATCH_MODE_SMOOTH, scale,
                        ))
        invalid = [a for a in attempts if a.rejection not in (None, "multiple_peaks")]
        if invalid:
            return NativeAtomReading(EvidenceTruth.UNKNOWN, invalid[0])
        peaks = [a for a in attempts if a.rejection == "multiple_peaks"]
        if peaks:
            if cardinality == "single":
                return NativeAtomReading(EvidenceTruth.UNKNOWN, peaks[0])
            # Repeated presence is not ambiguous for a presence question: keep
            # the native verdict (multiple peaks above threshold = PRESENT).
            valid_peaks = [
                a for a in peaks if _valid_hit(a.match, anchor.threshold)
            ]
            if valid_peaks:
                return NativeAtomReading(EvidenceTruth.PRESENT, valid_peaks[0])
        hits = [a for a in attempts if a.rejection is None and _valid_hit(
            a.match, anchor.threshold,
        )]
        if hits and cardinality == "single" and len(hits) > 1:
            first = hits[0].match
            assert first is not None
            width, height = anchor.reference_size
            sx = screen.shape[1] / width if screen.ndim >= 2 else 1.0
            sy = screen.shape[0] / height if screen.ndim >= 2 else 1.0
            for hit in hits[1:]:
                assert hit.match is not None
                if math.hypot(
                    (hit.match.center[0] - first.center[0]) / sx,
                    (hit.match.center[1] - first.center[1]) / sy,
                ) > self.candidate_tolerance:
                    return NativeAtomReading(EvidenceTruth.UNKNOWN, hits[-1])
        if hits:
            hit = max(hits, key=lambda a: a.match.score if a.match is not None else -math.inf) if arena_state_text else hits[0]
            return NativeAtomReading(
                EvidenceTruth.PRESENT, hit,
                hit.match if cardinality == "single" else None,
            )
        measured = max(
            attempts,
            key=lambda a: a.match.score if a.match is not None else -math.inf,
        )
        return NativeAtomReading(EvidenceTruth.ABSENT, measured)

    def observe_presence(self, screen: np.ndarray, anchor: Anchor) -> PresenceObservation:
        """Native presence evidence can include more than one valid instance.

        Repeated controls are not ambiguous for a presence question. No
        unvalidated fallback or multi-target click is enabled here.
        """
        native = _locate(screen, anchor, anchor.mode, 1.0)
        if native.rejection not in (None, "multiple_peaks") or native.match is None:
            truth = EvidenceTruth.UNKNOWN
        elif not math.isfinite(native.match.score):
            truth = EvidenceTruth.UNKNOWN
        elif _valid_hit(native.match, anchor.threshold):
            truth = EvidenceTruth.PRESENT
        else:
            truth = EvidenceTruth.ABSENT
        return PresenceObservation(truth, native)

    def observe_declared(
        self, screen: np.ndarray, atom: AtomEvidence, template: np.ndarray,
    ) -> Observation:
        """Candidate-only category dispatch; repeated controls stay presence-only."""
        if atom.cardinality != "single":
            return Observation((), None, "repeated_target", None)
        if atom.alt_template_paths:
            return Observation((), None, "variant_group_required", None)
        return self.observe(
            screen, Anchor(template, atom.region, atom.threshold, atom.reference_size, atom.match_mode),
            atom.visual_kind,
        )

    def observe(self, screen: np.ndarray, anchor: Anchor,
                kind: VisualKind = VisualKind.NATIVE) -> Observation:
        native = _locate(screen, anchor, anchor.mode, 1.0)
        attempts = [native]
        if native.rejection is not None:
            return Observation(tuple(attempts), None, native.rejection, None)
        if _valid_hit(native.match, anchor.threshold):
            return Observation(tuple(attempts), native.match, None, "native")
        if kind not in (VisualKind.TEXT, VisualKind.ICON, VisualKind.WHITE_GLYPH) or kind not in self.approved_kinds:
            return Observation(tuple(attempts), None, "category_not_approved", None)
        if self.profile is None or self.profile.reference_size != anchor.reference_size:
            return Observation(tuple(attempts), None, "uncalibrated", None)
        if self.profile.frame_size is not None and self.profile.frame_size != (
            screen.shape[1], screen.shape[0]
        ):
            return Observation(tuple(attempts), None, "viewport_changed", None)
        for scale in self.profile.geometry_search_scales:
            if scale != 1.0:
                attempts.append(_locate(screen, anchor, anchor.mode, scale))
        # An approved geometry category does not imply an approved second
        # representation. Measure the latter only with an explicit calibration
        # and at native size; never compare its score against the raw threshold.
        if anchor.mode == matcher.MATCH_MODE_RAW:
            for rule in self.representation_rules:
                if rule.kind is kind:
                    attempts.append(_locate(
                        screen, anchor, matcher.MATCH_MODE_SMOOTH, 1.0,
                        threshold=rule.threshold,
                    ))
        if any(a.rejection == "multiple_peaks" for a in attempts):
            return Observation(tuple(attempts), None, "multiple_peaks", None)
        if any(a.rejection is not None or a.match is None or not math.isfinite(a.match.score)
               for a in attempts):
            return Observation(tuple(attempts), None, "incomplete_measurement", None)
        hits = [
            a for a in attempts
            if a.rejection is None and _valid_hit(
                a.match, anchor.threshold if a.threshold is None else a.threshold,
            )
        ]
        if not hits:
            return Observation(tuple(attempts), None, "below_threshold", None)
        # Do not compare unrelated representation scores as if calibrated.
        # Every hit must agree on location; then prefer original mode and the
        # measured scale order instead of taking an unrestricted global maximum.
        first = hits[0]
        assert first.match is not None
        reference_width, reference_height = anchor.reference_size
        canvas_x = screen.shape[1] / reference_width
        canvas_y = screen.shape[0] / reference_height
        for hit in hits[1:]:
            assert hit.match is not None
            dx = (hit.match.center[0] - first.match.center[0]) / canvas_x
            dy = (hit.match.center[1] - first.match.center[1]) / canvas_y
            if math.hypot(dx, dy) > self.candidate_tolerance:
                return Observation(tuple(attempts), None, "candidate_conflict", None)
        return Observation(tuple(attempts), first.match, None, first.mode)


class VisionTracker:
    """Run-local calibration lifecycle. The old action matcher remains authoritative.

    No additional game capture is requested. A known foreground lobby is the
    only calibration opportunity; network-popup counter or geometry changes invalidate it.
    The immutable VisionSession is replaced, never mutated in another run.
    """
    def __init__(self) -> None:
        self.session = VisionSession()
        self.frame_size: Size | None = None
        self.network_generation: int | None = None
        self.last_page: str | None = None
        self.status = "awaiting_lobby"
        self.attempts = 0

    def invalidate(self, reason: str) -> None:
        self.session = VisionSession()
        self.last_page = None
        self.status = reason

    def note_capture(self, screen: np.ndarray, network_generation: int) -> None:
        if screen.ndim != 3 or screen.shape[2] != 3 or screen.size == 0:
            self.frame_size = None
            self.invalidate("invalid_frame")
            return
        size = (screen.shape[1], screen.shape[0])
        if self.frame_size is not None and size != self.frame_size:
            self.invalidate("viewport_changed")
        if self.network_generation is not None and network_generation != self.network_generation:
            self.invalidate("network_popup_count_changed")
        self.frame_size = size
        self.network_generation = network_generation

    def observe_page(
        self, page: str, screen: np.ndarray,
        measure: Callable[[np.ndarray], ViewportProfile | None],
    ) -> bool:
        """Return True only when an actual calibration attempt was performed."""
        if page != "lobby":
            self.last_page = page
            return False
        if self.last_page == "lobby":
            return False
        self.last_page = page
        self.attempts += 1
        # A fresh lobby visit is a fresh calibration, even at the same size.
        self.session = VisionSession()
        try:
            profile = measure(screen)
        except Exception:  # noqa: BLE001 - observation must not replace legacy route result
            self.status = "calibration_error"
            return True
        if profile is None:
            self.status = "no_common_scale"
        elif profile.frame_size != (screen.shape[1], screen.shape[0]):
            self.status = "calibration_geometry_mismatch"
        else:
            self.session = VisionSession(profile)
            self.status = "measured"
        return True

    def snapshot(self) -> dict:
        return {
            "status": self.status,
            "attempts": self.attempts,
            "frame_size": self.frame_size,
            "network_generation": self.network_generation,
            "profile": None if self.session.profile is None else asdict(self.session.profile),
            "scope": "read-only calibration",
        }


_TRACKER_SCOPE: ContextVar[VisionTracker | None] = ContextVar("vision_tracker", default=None)
_P = ParamSpec("_P")
_R = TypeVar("_R")


def current_tracker() -> VisionTracker | None:
    return _TRACKER_SCOPE.get()


def current_session() -> VisionSession:
    """Read the current run's session without sharing state across runs."""
    tracker = current_tracker()
    return tracker.session if tracker is not None else VisionSession()


def _profile_measurement(
    screen: np.ndarray, atom: AtomEvidence, template: np.ndarray,
) -> NativeAtomReading:
    frame, region, reference_size = screen, atom.region, atom.reference_size
    legacy_offset = (0, 0)
    if atom.prefer_content_view and reference_size == frame_geometry.REFERENCE_SIZE:
        converted = frame_geometry.clip_legacy_region_to_render(region)
        if converted is not None and converted[2:] == region[2:]:
            try:
                frame = frame_geometry.render_view(screen)
            except ValueError:
                pass
            else:
                legacy_offset = (0, region[1] - converted[1])
                region, reference_size = converted, frame_geometry.RENDER_SIZE
        elif converted is not None:
            # Keep the full search rectangle even when it crosses padding.
            patch = frame_geometry.compatible_render_roi(screen, region)
            if patch is not None:
                x, y, width, height = region
                frame, region, reference_size = patch.pixels, (0, 0, width, height), (width, height)
                legacy_offset = (x, y)
    arena_options = (
        {"arena_state_text": True}
        if matcher.overseas_arena_state_text(atom.key) and not atom.alt_template_paths else {}
    )
    reading = current_session().read_native_atom(
        frame, Anchor(template, region, atom.threshold, reference_size, atom.match_mode),
        cardinality=atom.cardinality,
        # Smooth matching must not collapse distinct variants onto one template.
        text_fallback=atom.text_fallback and not atom.alt_template_paths,
        **arena_options,
    )
    if legacy_offset == (0, 0):
        return reading

    def legacy_match(match: matcher.Match | None) -> matcher.Match | None:
        if match is None:
            return None
        x, y = match.center
        dx, dy = legacy_offset
        return replace(match, center=(x + dx, y + dy))

    attempt = reading.attempt
    return replace(reading, candidate=legacy_match(reading.candidate), attempt=replace(
        attempt, match=legacy_match(attempt.match), alternative=legacy_match(attempt.alternative),
    ))


def read_profile_atom(
    screen: np.ndarray, atom: AtomEvidence, template: np.ndarray, *,
    template_path: str | None = None,
) -> NativeAtomReading:
    """One strict native declaration adapter shared by routes and diagnostics."""
    reading = _profile_measurement(screen, atom, template)
    if not recognition_active():
        return reading
    attempt = reading.attempt
    match = attempt.match
    record_observation(
        atom.key, attempt.mode, reading.truth.value, frame=screen, region=atom.region,
        threshold=atom.threshold if attempt.threshold is None else attempt.threshold,
        score=None if match is None else float(match.score),
        scale=attempt.scale,
        center=None if match is None else match.center,
        details={
            "template": template_path or atom.template_path,
            "reference_size": atom.reference_size,
            "rejection": attempt.rejection,
            "cardinality": atom.cardinality,
            "candidate": None if reading.candidate is None else reading.candidate.center,
            "alternative_score": (None if attempt.alternative is None
                                  or not math.isfinite(attempt.alternative.score)
                                  else float(attempt.alternative.score)),
        },
    )
    return reading


def read_profile_group(
    screen: np.ndarray, atom: AtomEvidence, templates: tuple[np.ndarray | None, ...],
) -> NativeGroupReading:
    if len(templates) != 1 + len(atom.alt_template_paths):
        return NativeGroupReading(EvidenceTruth.UNKNOWN, None, None, "variant_count")
    if screen.ndim not in (2, 3) or not screen.size:
        return NativeGroupReading(EvidenceTruth.UNKNOWN, None, None, "invalid_image")
    readings = tuple(
        None if template is None else read_profile_atom(
            screen, atom, template, template_path=path,
        )
        for path, template in zip((atom.template_path, *atom.alt_template_paths), templates, strict=True)
    )
    result = combine_native_readings(
        readings, (screen.shape[1], screen.shape[0]), atom.reference_size,
        cardinality=atom.cardinality,
    )
    record_observation(atom.key, "variant_group", result.truth.value,
                       frame=screen, region=atom.region, threshold=atom.threshold,
                       details={"templates": (atom.template_path, *atom.alt_template_paths),
                                "variant_truths": [None if reading is None else reading.truth.value
                                                   for reading in readings],
                                "selected_index": result.selected_index,
                                "rejection": result.rejection})
    return result


@contextmanager
def vision_execution(backend: str) -> Iterator[VisionTracker]:
    tracker = VisionTracker()
    token = _TRACKER_SCOPE.set(tracker)
    try:
        with matcher.matching_backend(backend), matcher.overseas_text_scope(), recognition_scope():
            yield tracker
    finally:
        _TRACKER_SCOPE.reset(token)


def route_vision_execution(function: Callable[_P, _R]) -> Callable[_P, _R]:
    """Scope each keyword-only route/inspection, including nested daily tasks."""
    @wraps(function)
    def scoped(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        backend = kwargs.get("window_backend", "emulator")
        if not isinstance(backend, str):
            raise ValueError("window_backend must be a string")
        with vision_execution(backend):
            return function(*args, **kwargs)
    return scoped
