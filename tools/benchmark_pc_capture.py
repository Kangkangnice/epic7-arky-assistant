"""Read-only PC capture benchmark (no clicks, no game-window activation).

Run from the checkout parent:
python -m auto_game_unified.tools.benchmark_pc_capture --samples 1000 --out capture.json
"""
from __future__ import annotations

import argparse
import json
import platform
import time
from pathlib import Path

import numpy as np
import psutil

from auto_game_unified.core.pc_window import Epic7PcWindow


class _ReadOnlyWindow(Epic7PcWindow):
    def _restore_if_minimized(self, hwnd) -> None:
        if self._user32.IsIconic(hwnd):
            raise RuntimeError("测试要求保持窗口非最小化；不自动还原")


def summarize(rows: list[dict]) -> dict:
    success = [r for r in rows if r["ok"]]
    elapsed = np.array([r["elapsed_ms"] for r in rows], dtype=float)
    good_elapsed = np.array([r["elapsed_ms"] for r in success], dtype=float)
    first = sum(r["ok"] and r["retries"] == 0 for r in rows)

    def percentiles(values: np.ndarray) -> dict:
        if not values.size:
            return {}
        return {f"p{p}_ms": float(np.percentile(values, p)) for p in (50, 95, 99)}

    return {
        "requests": len(rows),
        "success": len(success),
        "first_attempt_success": first,
        "first_attempt_success_rate": first / len(rows) if rows else None,
        "failed_requests": len(rows) - len(success),
        "retry_events": sum(r["retries"] for r in rows),
        "all_request_latency": percentiles(elapsed),
        "successful_request_latency": percentiles(good_elapsed),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=int, default=1000)
    parser.add_argument("--interval", type=float, default=0.05, help="请求间隔（秒）")
    parser.add_argument("--scenario", default="stable")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.samples < 1 or not 0 <= args.interval <= 10:
        parser.error("samples 必须为正整数，interval 必须在 0～10 秒")
    events: list[str] = []
    window = _ReadOnlyWindow(event_sink=events.append)
    rows: list[dict] = []
    process = psutil.Process()
    rss_start = process.memory_info().rss
    cpu_start = process.cpu_times()
    started = time.perf_counter()
    interrupted = False
    try:
        for _ in range(args.samples):
            events.clear()
            begin = time.perf_counter()
            error = None
            try:
                window.capture()
            except RuntimeError as exc:
                error = str(exc)
            elapsed_ms = (time.perf_counter() - begin) * 1000
            rows.append({
                "ok": error is None,
                "error": error,
                "elapsed_ms": elapsed_ms,
                "retries": sum("事件=后台抓帧失败" in event for event in events),
                "events": list(events),
            })
            if args.interval:
                time.sleep(args.interval)
    except KeyboardInterrupt:
        interrupted = True
    finally:
        cpu_end = process.cpu_times()
        report = {
            "scenario": args.scenario,
            "platform": platform.platform(),
            "requested_samples": args.samples,
            "interval_seconds": args.interval,
            "interrupted": interrupted,
            "elapsed_seconds": time.perf_counter() - started,
            "rss_start_bytes": rss_start,
            "rss_end_bytes": process.memory_info().rss,
            "cpu_seconds": (cpu_end.user + cpu_end.system) - (cpu_start.user + cpu_start.system),
            "summary": summarize(rows),
            "samples": rows,
        }
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    if interrupted:
        return 130
    return 0 if rows and all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
