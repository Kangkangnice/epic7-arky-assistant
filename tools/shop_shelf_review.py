"""Isolated archive-only Secret Shop review; never sends real game input."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum

import cv2
import numpy as np

from auto_game_unified.core.failure_history import operation_basis
from auto_game_unified.core.frame_geometry import require_render_frame
from auto_game_unified.core.supervisor import StableObservation
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.shop_refresh import ShopRefreshRunner
from auto_game_unified.tools.shop_shelf_geometry import admits_stroke, covered_slots, read_geometry


class ShelfReplayRuntime(Runtime):
    """Only in-memory captures and planned swipe records; never a platform channel."""

    def __init__(self, frames: Sequence[np.ndarray], *, monotonic: Callable[[], float]):
        if not frames:
            raise ValueError("shelf review needs an archived frame sequence")
        for frame in frames:
            require_render_frame(frame)
        self._frames = tuple(frame.copy() for frame in frames)
        self._index = 0
        self.planned_swipes: list[tuple[tuple[int, int], tuple[int, int], int]] = []
        self.forbidden_actions: list[tuple] = []
        super().__init__(
            self._read_fixture, self._deny, swipe=self._record_swipe,
            wake=self._deny, back=self._deny, emit=lambda _message: None,
            monotonic=monotonic, raw_landscape_capture=True,
            landscape_input_is_content=True,
        )

    def _read_fixture(self) -> np.ndarray:
        frame = self._frames[min(self._index, len(self._frames) - 1)]
        self._index += 1
        return frame.copy()

    def _record_swipe(self, start, end, duration_ms) -> None:
        self.planned_swipes.append((start, end, duration_ms))

    def _deny(self, *args) -> None:
        self.forbidden_actions.append(args)
        raise RuntimeError("archive shelf review forbids game input")

    def isolated(self) -> bool:
        # Refuse even a subclass or a test/runtime that has attached a real
        # capture guard, callbacks, or portrait channel after construction.
        return (
            type(self) is ShelfReplayRuntime
            and self._capture_guard is None and self._portrait_input is None
            and self.vision_tracker is None and self.failure_history is None
            and self._capture == self._read_fixture and self._swipe == self._record_swipe
            and self._click == self._deny and self._wake == self._deny and self._back == self._deny
        )


class ShelfScrollReview(Enum):
    COVERAGE_CONFIRMED = "coverage_confirmed"
    ENDPOINT_UNCONFIRMED = "endpoint_unconfirmed"
    PATH_UNCONFIRMED = "path_unconfirmed"
    SHELF_LOST = "shelf_lost"


_START, _END = (1300, 798), (1300, 168)
_DURATION_MS = ShopRefreshRunner._SCROLL_DURATION_MS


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
    # Replay calibration: real A/B/C ~.92, unrelated refresh substitute ~.68,
    # other plausible peaks ~.69. Unknown/ambiguous shifts must not advance.
    return ShelfDisplacement(shift, score, alternative)


def _native_shelf_displacement(before: np.ndarray, after: np.ndarray) -> int | None:
    evidence = measure_shelf_displacement(before, after)
    return evidence.shift_y if evidence and evidence.verified else None


def review_native_shelf_descent(
    runner: ShopRefreshRunner, *, divider: np.ndarray, expected_slots: int | None = None,
) -> ShelfScrollReview:
    """Replay one proposed stroke without changing the retail phase or sending input.

    The divider is calibrated from independent, full-row visual evidence. The
    optional slot count is an explicit fixture/contract expectation, not a
    universal game fact. Full coverage does not independently prove a physical
    scrollbar boundary. Missing evidence never requests another stroke.
    """
    runtime = runner.runtime
    if type(runtime) is not ShelfReplayRuntime or not runtime.isolated() or runtime.planned_swipes:
        return ShelfScrollReview.PATH_UNCONFIRMED
    if not runner._uses_original_capture() or runtime.dry_run:
        return ShelfScrollReview.PATH_UNCONFIRMED
    # No guard is run in the archive-only review, even if a caller mutates it.
    source = Runtime.capture_unguarded(runtime)
    require_render_frame(source)
    baseline = runner._observe(source)
    if not runner._shelf_readable(source, baseline) or not baseline.list_fingerprint:
        return ShelfScrollReview.SHELF_LOST
    initial = read_geometry(source, divider)
    if initial is None or not admits_stroke(initial, _START, _END, frame=source):
        return ShelfScrollReview.PATH_UNCONFIRMED
    if not runtime.isolated():
        return ShelfScrollReview.PATH_UNCONFIRMED
    with operation_basis(runtime, source):
        Runtime.swipe(runtime, _START, _END, _DURATION_MS, "shop-review-scroll-bottom", content_pixels=True)
    stable = StableObservation(required=2)
    motion = False
    deadline = runner.now() + runner.transaction_timeout
    while runner.now() < deadline:
        if not runtime.isolated():
            return ShelfScrollReview.SHELF_LOST
        frame = Runtime.capture_unguarded(runtime)
        require_render_frame(frame)
        observation = runner._observe(frame)
        if not runtime.isolated() or not runner._shelf_readable(frame, observation):
            return ShelfScrollReview.SHELF_LOST
        if not observation.list_fingerprint or observation.list_fingerprint == baseline.list_fingerprint:
            stable.reset()
            if motion:
                return ShelfScrollReview.ENDPOINT_UNCONFIRMED
            runner.sleep(runner.poll_seconds)
            continue
        shift = _native_shelf_displacement(source, frame)
        if shift is not None and shift < -8:
            motion = True
        else:
            stable.reset()
            # A known reverse move or a stable replacement does not authorize a new gesture.
            if shift is not None and (shift > 8 or (motion and abs(shift) <= 8)):
                # A measured return to the source is rebound, not lower-end coverage.
                return ShelfScrollReview.ENDPOINT_UNCONFIRMED
            runner.sleep(runner.poll_seconds)
            continue
        final = read_geometry(frame, divider)
        slots = covered_slots(source, frame, initial, final, shift) if final is not None else None
        if final is None or expected_slots is None or slots != tuple(range(expected_slots)):
            stable.reset()
        else:
            signature = (
                observation.list_fingerprint, runner._observation_signature(observation),
                final.rails, slots,
            )
            if stable.update(repr(signature)):
                return ShelfScrollReview.COVERAGE_CONFIRMED
        runner.sleep(runner.poll_seconds)
    return ShelfScrollReview.ENDPOINT_UNCONFIRMED
