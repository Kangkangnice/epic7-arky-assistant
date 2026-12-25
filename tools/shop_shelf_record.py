"""Record a manual, no-spend Secret Shop shelf sequence from one capture target.

This tool never arms input, enters a page, refreshes or buys. Its output is
evidence for human review, not automatic proof of a shelf endpoint.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import datetime, timezone
import hashlib
import json
from io import BytesIO
import math
from pathlib import Path
from time import perf_counter, sleep

import numpy as np
from PIL import Image

from auto_game_unified.core.frame_geometry import require_render_frame

Capture = Callable[[], tuple[np.ndarray, object, float]]


def _capture_reader(backend: str) -> Capture:
    # The same read-only source used by capture_matching_content_pair(). Keep
    # one backend object and compare its opaque target on every frame, not just
    # pairs. Public preview methods discard the target and cannot detect a
    # change between pairs. Do not create any ContentFrameSlot authorization.
    if backend == "pc":
        from auto_game_unified.core.pc_window import Epic7PcWindow

        class ReadOnlyWindow(Epic7PcWindow):
            def _restore_if_minimized(self, hwnd) -> None:
                # Capture path may otherwise restore a window minimized mid-read.
                if self._user32.IsIconic(hwnd):
                    raise RuntimeError("PC window minimized; recording stopped")

        return ReadOnlyWindow()._read_bound_content
    if backend == "emulator":
        from auto_game_unified.core.window import Epic7Window

        return Epic7Window()._read_bound_content
    raise ValueError("unknown capture backend")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _encode_rgb(frame: np.ndarray) -> bytes:
    buffer = BytesIO()
    Image.fromarray(frame).save(buffer, format="PNG", compress_level=1)
    return buffer.getvalue()


def record_sequence(
    capture: Capture,
    emit: Callable[[dict], None],
    save_png: Callable[[str, bytes], None],
    *,
    duration: float,
    interval: float,
    backend: str,
    now: Callable[[], float] = perf_counter,
    wait: Callable[[float], None] = sleep,
) -> bool:
    """Record every acquired frame in order; stop on identity loss or read failure.

    Return True only when the requested observation window finished. The caller
    must independently assess scene, batch continuity, drag and physical bounds.
    Neither identical frames nor sample count imply shelf position.
    """
    if not math.isfinite(duration) or not 1 <= duration <= 90:
        raise ValueError("duration must be between 1 and 90 seconds")
    if not math.isfinite(interval) or not .1 <= interval <= 5:
        raise ValueError("interval must be between .1 and 5 seconds")

    origin = now()
    emit({"event": "start", "backend": backend, "utc": _utc_now(),
          "duration_s": duration, "requested_interval_s": interval,
          "input": "manual_only", "endpoint": "not_evaluated"})
    reference = None
    last_started = None
    count = 0
    gaps = []
    failure = None
    try:
        while now() < origin + duration:
            requested_at = now()
            frame, target, started = capture()
            finished = now()
            if target is None or not math.isfinite(started) or not (
                requested_at <= started <= finished
            ):
                raise RuntimeError("capture time or target unavailable")
            if finished - started > 5:
                raise RuntimeError("capture exceeds existing five-second freshness bound")
            if reference is None:
                reference = target
            elif target != reference:
                raise RuntimeError("capture target changed")
            if last_started is not None and started <= last_started:
                raise RuntimeError("capture timestamp did not advance")
            require_render_frame(frame)
            if last_started is not None:
                gaps.append(started - last_started)
            # Encode immediately, before another capture can reuse the buffer.
            payload = _encode_rgb(frame)
            filename = f"frame_{count + 1:05d}.png"
            save_png(filename, payload)
            emit({"event": "frame", "index": count + 1, "file": filename,
                  "started_s": round(started - origin, 6),
                  "finished_s": round(finished - origin, 6),
                  "utc_saved": _utc_now(),
                  "sha256": hashlib.sha256(payload).hexdigest(),
                  "width": 1920, "height": 1080, "target_equal_to_first": True,
                  "target_sha256": hashlib.sha256(repr(target).encode("utf-8")).hexdigest()})
            count += 1
            last_started = started
            wait(max(0., min(origin + duration, requested_at + interval) - now()))
    except KeyboardInterrupt:
        failure = "manual_interrupt"
    except Exception as error:
        failure = f"{type(error).__name__}: {error}"

    complete = failure is None and count >= 2
    emit({"event": "end", "utc": _utc_now(), "frames": count,
          "elapsed_s": round(now() - origin, 6), "capture_complete": complete,
          "max_sample_gap_s": round(max(gaps), 6) if gaps else None,
          "sample_gaps_over_250ms": sum(x > .25 for x in gaps),
          "failure": failure, "endpoint": "not_evaluated"})
    return complete


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True, choices=("pc", "emulator"))
    parser.add_argument("--out", required=True, type=Path, help="new local directory")
    parser.add_argument("--duration", type=float, default=40.)
    parser.add_argument("--interval", type=float, default=.15)
    args = parser.parse_args(argv)
    if not math.isfinite(args.duration) or not 1 <= args.duration <= 90:
        parser.error("duration must be between 1 and 90 seconds")
    if not math.isfinite(args.interval) or not .1 <= args.interval <= 5:
        parser.error("interval must be between .1 and 5 seconds")
    args.out.mkdir(parents=True, exist_ok=False)
    print("仅取图，不发送任何游戏输入。请手动操作：自然进店停稳 → 小幅下滑至中段停稳 →"
          "继续下滑至边界并松手停稳 → 向上滑回顶部停稳。不要购买、刷新或切换窗口。"
          "保留全部原图，不将采样完成视为到达端点。")
    with (args.out / "manifest.jsonl").open("x", encoding="utf-8", newline="\n") as manifest:
        def emit(row: dict) -> None:
            manifest.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            manifest.flush()

        def save_png(filename: str, payload: bytes) -> None:
            with (args.out / filename).open("xb") as file:
                file.write(payload)

        try:
            capture = _capture_reader(args.backend)
        except Exception as error:
            emit({"event": "end", "capture_complete": False, "frames": 0,
                  "failure": f"{type(error).__name__}: {error}", "endpoint": "not_evaluated"})
            return 2
        complete = record_sequence(capture, emit, save_png, duration=args.duration,
                                   interval=args.interval, backend=args.backend)
    return 0 if complete else 2


if __name__ == "__main__":
    raise SystemExit(main())
