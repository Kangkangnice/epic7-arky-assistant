"""Offline acceptance for an explicitly observed PC background-input trial.

This module sends no input. A Windows sampler must continuously monitor
foreground/cursor for the trial and map source timestamps to a calibrated clock.
Page labels and signed displacement are provided by the trial's visual observer.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Action = Literal["wheel", "drag", "escape"]
Verdict = Literal["confirmed", "changed_desktop", "unknown", "no_effect", "unexpected_effect"]


@dataclass(frozen=True)
class Sample:
    target_window: int
    source_ticks: int | None
    page: str | None
    displacement_px: int | None = None


def evaluate_trial(
    action: Action,
    *,
    target_window: int,
    original_page: str,
    original_foreground_window: int,
    input_completed_ticks: int,
    watch_complete: bool,
    foreground_changed: bool,
    cursor_moved: bool,
    source_clock_verified: bool,
    samples: tuple[Sample, ...],
    expected_page: str | None = None,
    expected_direction: int = 0,
    minimum_displacement_px: int = 0,
) -> Verdict:
    """Require two consecutive post-input, independently timestamped observations."""
    if action not in ("wheel", "drag", "escape") or target_window <= 0:
        raise ValueError("invalid input trial")
    if not original_page or input_completed_ticks < 0:
        raise ValueError("missing source page or input timestamp")
    if action == "escape":
        if not expected_page or expected_page == original_page:
            raise ValueError("escape requires a distinct expected target page")
    elif expected_direction not in (-1, 1) or minimum_displacement_px <= 0:
        raise ValueError("motion requires direction and positive displacement")
    if foreground_changed or cursor_moved:
        return "changed_desktop"
    if (not watch_complete or not source_clock_verified
            or original_foreground_window <= 0 or original_foreground_window == target_window):
        return "unknown"
    if any(sample.target_window != target_window for sample in samples):
        return "unknown"

    last_ticks = input_completed_ticks
    consecutive = 0
    unchanged = 0
    unexpected = False
    for sample in samples:
        ticks = sample.source_ticks
        if ticks is None or ticks <= last_ticks:
            # A repeated or stale observation is not a second confirmation.
            continue
        last_ticks = ticks
        if sample.page is None:
            consecutive = 0
            continue
        if action == "escape":
            matches = sample.page == expected_page
            unchanged += sample.page == original_page
            unexpected |= not matches and sample.page != original_page
        elif sample.page != original_page:
            matches = False
            unexpected = True
        elif sample.displacement_px is None:
            consecutive = 0
            continue
        else:
            directed = sample.displacement_px * expected_direction
            matches = directed >= minimum_displacement_px
            unchanged += directed == 0
            unexpected |= directed < 0
        consecutive = consecutive + 1 if matches else 0
        if consecutive >= 2:
            return "confirmed"
    if unexpected:
        return "unexpected_effect"
    if unchanged >= 2 and not consecutive:
        return "no_effect"
    return "unknown"
