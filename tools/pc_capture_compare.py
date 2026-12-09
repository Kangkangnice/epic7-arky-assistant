"""Read-only Windows GDI/WGC comparison; emits JSON metadata, never sends input.

Optional visible reference captures only the selected game's client rectangle.
Run it separately with the game foreground and wholly visible; a visually
changing (or unverified) reference is not evidence of a stale render.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import perf_counter_ns, sleep
from typing import Any

import numpy as np
from numpy.typing import NDArray

from auto_game_unified.core.pc_capture_wgc import WgcCaptureError, WgcSession

Array = NDArray[np.uint8]


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    width: int
    height: int

    @property
    def bounds(self) -> tuple[int, int, int, int]:
        return self.left, self.top, self.left + self.width, self.top + self.height


def client_rgb(raw: Array, client: Rect, outer: Rect) -> Array:
    """Map only an exact client-size or known outer-size image; reject other shapes."""
    if raw.dtype != np.uint8 or raw.ndim != 3 or raw.shape[2] != 4:
        raise ValueError("WGC_FORMAT_UNCONFIRMED")
    if client.width <= 0 or client.height <= 0:
        raise ValueError("CLIENT_RECT_INVALID")
    if raw.shape[:2] == (client.height, client.width):
        return np.ascontiguousarray(raw[:, :, 2::-1])
    x, y = client.left - outer.left, client.top - outer.top
    if (
        raw.shape[:2] != (outer.height, outer.width)
        or not 0 <= x <= outer.width - client.width
        or not 0 <= y <= outer.height - client.height
    ):
        raise ValueError("WGC_CROP_UNCONFIRMED")
    return np.ascontiguousarray(raw[y:y + client.height, x:x + client.width, 2::-1])


def _digest(image: Array | None) -> str | None:
    return None if image is None else sha256(image.tobytes()).hexdigest()


def reference_comparison(
    before: Array | None,
    candidate: Array | None,
    after: Array | None,
) -> str:
    if before is None or after is None or candidate is None:
        return "not_compared"
    if before.shape != after.shape or candidate.shape != before.shape:
        return "shape_mismatch"
    if not np.array_equal(before, after):
        return "reference_changed"
    # Pixel disagreement may be composition, crop or color, not necessarily stale.
    return "matches_reference" if np.array_equal(before, candidate) else "pixel_disagreement"


def annotate_prior_reference(rows: list[dict[str, Any]]) -> None:
    """Flag an exact match to the previous stable visible image, never an estimate."""
    current: str | None = None
    previous: str | None = None
    for row in rows:
        for backend in row["order"]:
            capture = row[backend]
            before = capture["reference_before_hash"]
            after = capture["reference_after_hash"]
            if before is None or before != after:
                continue
            if before != current:
                previous, current = current, before
            if (
                previous is not None
                and capture["reference"] == "pixel_disagreement"
                and capture["hash"] == previous
            ):
                capture["reference"] = "matches_prior_reference"


def _percentiles(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    return {
        "p50": float(np.percentile(values, 50)),
        "p95": float(np.percentile(values, 95)),
    }


def _mark_timing(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        backend: {
            "requests": len(rows),
            "matches_prior_reference": sum(
                row[backend]["reference"] == "matches_prior_reference" for row in rows
            ),
            "usable": sum(row[backend]["hash"] is not None for row in rows),
            "elapsed_ms_all_requests": _percentiles([
                row[backend]["elapsed_ms"] for row in rows
            ]),
            "elapsed_ms_usable": _percentiles([
                row[backend]["elapsed_ms"] for row in rows if row[backend]["hash"] is not None
            ]),
        }
        for backend in ("gdi", "wgc")
    }


def _take(
    capture: Callable[[], Array | None],
    reference: Callable[[], Array] | None,
) -> tuple[dict[str, Any], Array | None]:
    older = reference() if reference is not None else None
    started = perf_counter_ns()
    error = None
    try:
        pixels = capture()
        if pixels is None:
            error = "NO_VALID_FRAME"
    except (RuntimeError, OSError, ValueError) as exc:
        pixels = None
        error = f"{type(exc).__name__}: {exc}"
    ended = perf_counter_ns()
    newer = reference() if reference is not None else None
    return {
        "started_perf_ns": started,
        "ended_perf_ns": ended,
        "elapsed_ms": (ended - started) / 1_000_000,
        "hash": _digest(pixels),
        "error": error,
        "reference": reference_comparison(older, pixels, newer),
        "reference_before_hash": _digest(older),
        "reference_after_hash": _digest(newer),
    }, pixels


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=60)
    parser.add_argument("--timeout", type=float, default=0.35)
    parser.add_argument("--interval", type=float, default=0.05)
    parser.add_argument("--visible-reference", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if not (1 <= args.samples <= 5000 and 0 < args.timeout <= 5 and 0 <= args.interval <= 5):
        parser.error("invalid sample count or time budget")
    if sys.platform != "win32":
        parser.error("the native capture comparison requires Windows")

    from PIL import ImageGrab

    from auto_game_unified.core.pc_window import Epic7PcWindow, RENDER_SIZE

    game = Epic7PcWindow()
    hwnd = game._find_window()

    def geometry() -> tuple[Rect, Rect]:
        if game._find_window() != hwnd or game._user32.IsIconic(hwnd):
            raise RuntimeError("TARGET_WINDOW_CHANGED_OR_MINIMIZED")
        game._ensure_windowed(hwnd)
        client, outer = game._rect(hwnd), game._outer_rect(hwnd)
        if (client.width, client.height) != RENDER_SIZE:
            raise RuntimeError("CLIENT_DIMENSIONS_UNEXPECTED")
        return (
            Rect(client.left, client.top, client.width, client.height),
            Rect(outer.left, outer.top, outer.width, outer.height),
        )

    fixed_rects = geometry()

    def check_geometry() -> None:
        if geometry() != fixed_rects:
            raise RuntimeError("TARGET_WINDOW_MOVED_OR_RESIZED")

    def visible() -> Array:
        check_geometry()
        if game._user32.GetForegroundWindow() != hwnd:
            raise RuntimeError("VISIBLE_REFERENCE_REQUIRES_GAME_IN_FOREGROUND")
        image = ImageGrab.grab(bbox=fixed_rects[0].bounds, all_screens=True)
        return np.asarray(image.convert("RGB"), dtype=np.uint8)

    ref = visible if args.visible_reference else None
    rows: list[dict[str, Any]] = []
    last_ticks = -1
    native_metadata: dict[str, int] = {}
    terminal_error = None
    try:
        with WgcSession(hwnd) as session:
            def read_wgc() -> Array:
                nonlocal last_ticks
                check_geometry()
                frame = session.read_after(last_ticks, args.timeout)
                last_ticks = frame.native_timespan
                native_metadata.update(
                    native_timespan=frame.native_timespan,
                    arrival_perf_ns=frame.arrival_ns,
                    sequence=frame.sequence,
                )
                return client_rgb(frame.bgra, *fixed_rects)

            def read_gdi() -> Array | None:
                check_geometry()
                return game._capture_client_bitblt(hwnd)

            for i in range(args.samples):
                check_geometry()
                native_metadata.clear()
                # Alternate order so only one backend is not always measured first.
                captures = (("gdi", read_gdi), ("wgc", read_wgc))
                if i % 2:
                    captures = captures[::-1]
                report: dict[str, Any] = {"sample": i + 1, "order": [item[0] for item in captures]}
                for label, capture in captures:
                    report[label], _ = _take(capture, ref)
                    if label == "wgc":
                        report[label].update(native_metadata)
                    check_geometry()
                rows.append(report)
                if args.interval:
                    sleep(args.interval)
    except (WgcCaptureError, RuntimeError, OSError) as exc:
        terminal_error = f"{type(exc).__name__}: {exc}"
    finally:
        annotate_prior_reference(rows)
        data = {
            "scope": "read_only_native_comparison",
            "source_clock_calibrated_to_input": False,
            "game_foreground_required_for_visible_reference": args.visible_reference,
            "client_bounds": fixed_rects[0].bounds,
            "terminal_error": terminal_error,
            "requested": args.samples,
            "summary": _mark_timing(rows),
            "samples": rows,
        }
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    # A complete sampling command is not evidence that either backend passed.
    return 0 if terminal_error is None and len(rows) == args.samples else 1


if __name__ == "__main__":
    raise SystemExit(main())
