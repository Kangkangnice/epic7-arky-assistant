"""Experimental WGC read-only probe. No production backend selection.

Install the candidate dependency only in an isolated Windows test environment:
    python -m pip install windows-capture==2.0.1
Run from the checkout parent:
    python -m auto_game_unified.tools.probe_pc_wgc --samples 100 --out wgc.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time

import numpy as np

from auto_game_unified.core.pc_window import Epic7PcWindow, RENDER_SIZE
from auto_game_unified.core.pc_capture_wgc import WgcCaptureError, WgcSession


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=100)
    parser.add_argument("--timeout", type=float, default=1.0)
    parser.add_argument("--interval", type=float, default=0.05)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.samples < 1 or not 0 < args.timeout <= 10 or not 0 <= args.interval <= 10:
        parser.error("invalid samples/timeout/interval")

    window = Epic7PcWindow()
    hwnd = window._find_window()
    if window._user32.IsIconic(hwnd):
        raise RuntimeError("请保持游戏非最小化；探针不自动还原")
    window._ensure_windowed(hwnd)
    rect = window._rect(hwnd)
    if (rect.width, rect.height) != RENDER_SIZE:
        raise RuntimeError("请先手工设置 1920x1080 客户区；探针不调整窗口")
    outer = window._outer_rect(hwnd)
    rows: list[dict] = []
    minimum = -1
    error = None
    try:
        with WgcSession(hwnd) as session:
            for _ in range(args.samples):
                if window._find_window() != hwnd or window._user32.IsIconic(hwnd):
                    raise WgcCaptureError("WINDOW_INVALID_OR_MINIMIZED")
                started = time.perf_counter_ns()
                try:
                    frame = session.read_after(minimum, args.timeout)
                except WgcCaptureError as exc:
                    rows.append({"error": str(exc), "elapsed_ms": (time.perf_counter_ns() - started) / 1e6})
                    if str(exc) != "NO_NEW_FRAME":
                        raise
                else:
                    minimum = frame.native_timespan
                    rows.append({
                        "elapsed_ms": (time.perf_counter_ns() - started) / 1e6,
                        "shape": list(frame.bgra.shape),
                        "native_timespan": frame.native_timespan,
                        "arrival_perf_counter_ns": frame.arrival_ns,
                        "sequence": frame.sequence,
                        # Raw full-window stats only; no guessed crop or business frame.
                        "raw_std": float(frame.bgra[:, :, :3].std()),
                    })
                if args.interval:
                    time.sleep(args.interval)
    except (RuntimeError, OSError) as exc:
        error = str(exc)
    finally:
        success = [row for row in rows if "error" not in row]
        elapsed = np.array([row["elapsed_ms"] for row in success], dtype=float)
        report = {
            "mode": "experimental_wgc_new_event_only",
            "hwnd": hwnd,
            "client_rect": vars(rect),
            "outer_rect": vars(outer),
            "error": error,
            "requested": args.samples,
            "received": len(success),
            "new_event_p50_p95_p99_ms": np.percentile(elapsed, [50, 95, 99]).tolist() if elapsed.size else None,
            "samples": rows,
        }
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({key: value for key, value in report.items() if key != "samples"}, ensure_ascii=False, indent=2))
    # A static page timeout is recorded, not labeled a valid frame or a native fault.
    return 0 if error is None and len(success) == args.samples else 1


if __name__ == "__main__":
    raise SystemExit(main())
