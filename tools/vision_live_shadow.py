"""Opt-in local observation of the unchanged game CLI (developer environment).

The normal CLI still owns live authorization, resource limits, inputs and
exit codes. This tool adds bounded, local-only evidence; it never retries
actions, enables a new matcher, or sends images to a remote service.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

import cv2
import numpy as np

from auto_game_unified.core import matcher
from auto_game_unified.tools.vision_shadow_replay import ReplayObserver


class LocalShadow:
    def __init__(self, output: Path, *, limit: int = 300, max_frames: int = 8):
        self.output = output
        self.journal = ReplayObserver(limit=limit)
        self.max_frames = max_frames
        self.frames: dict[str, str] = {}
        self.extra_counts: Counter = Counter()
        self.coverage: matcher.MatchEntryCoverage | None = None

    def __call__(self, name, screen, template, threshold, region, reference_size, mode, legacy):
        # No unbounded hashing or matching after the configured budget is spent.
        if len(self.journal.seen) >= self.journal.limit:
            self.extra_counts["unobserved_after_budget"] += 1
            return
        try:
            before = len(self.journal.rows)
            self.journal.observe(name, screen, template, threshold, region, reference_size, mode, legacy)
            if len(self.journal.rows) == before:
                return
            row = self.journal.rows[-1]
            # Only disagreements/error cases, never every successful frame.
            if self.max_frames <= 0:
                return
            digest = hashlib.sha256(np.ascontiguousarray(screen).data).hexdigest()
            if digest not in self.frames:
                if len(self.frames) >= self.max_frames:
                    self.extra_counts["frame_budget_skipped"] += 1
                    return
                filename = f"frame-{len(self.frames) + 1:02d}-{digest[:12]}.png"
                ok, encoded = cv2.imencode(".png", cv2.cvtColor(screen, cv2.COLOR_RGB2BGR))
                if not ok:
                    raise OSError("Cannot encode diagnostic frame")
                encoded.tofile(self.output / filename)
                self.frames[digest] = filename
            row["local_frame"] = self.frames[digest]
        except Exception:
            # Diagnostic failure must not replace a real game action/result.
            self.extra_counts["observer_errors"] += 1

    def report(self, *, exit_code: int | None, exception_type: str | None) -> dict:
        return {
            "schema": 2,
            "scope": "opt-in native shadow; normal CLI owns all actions",
            "exit_code": exit_code,
            "exception_type": exception_type,
            "counts": dict(self.journal.counts),
            "diagnostic_counts": dict(self.extra_counts),
            "native_shadow_timing": self.journal.timing(),
            "entry_coverage": None if self.coverage is None else self.coverage.report(),
            "differences": self.journal.rows,
            "frames": list(self.frames.values()),
            "limitations": [
                "All external shared matcher entries counted; candidate comparison covers fallback only.",
                "Direct OpenCV, OCR and non-matcher geometry are outside this ledger.",
                "Native candidate agreement is not ground truth or business success.",
                "A separate normal diagnostic may exist for a route failure.",
                "The shadow consumes CPU; not a production performance benchmark.",
                "Local only; inspect and redact before voluntarily sharing.",
            ],
        }


def run_observed(route_main, route_args, output: Path, *, limit=300, max_frames=8):
    if limit < 1 or limit > 4000 or not 0 <= max_frames <= 30:
        raise ValueError("Invalid observation budget")
    output.mkdir(parents=True, exist_ok=False)
    observer = LocalShadow(output, limit=limit, max_frames=max_frames)
    result = None
    exception_type = None
    try:
        with (matcher.observe_match_entries() as coverage,
              matcher.observe_match_results(observer)):
            observer.coverage = coverage
            result = route_main(route_args)
        return result
    except BaseException as error:
        exception_type = type(error).__name__
        raise
    finally:
        try:
            path = output / "vision-shadow.json"
            path.write_text(json.dumps(observer.report(
                exit_code=result, exception_type=exception_type,
            ), ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Local vision observation: {path}", flush=True)
        except Exception:
            # Preserve the original CLI result or exception.
            try:
                print("Local observation report could not be saved.", file=sys.stderr)
            except Exception:
                pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="new local diagnostic directory")
    parser.add_argument("--limit", type=int, default=300)
    parser.add_argument("--max-frames", type=int, default=8)
    parser.add_argument("route_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    route_args = args.route_args
    if route_args[:1] == ["--"]:
        route_args = route_args[1:]
    if not route_args:
        parser.error("Supply explicit existing CLI arguments after --")
    from auto_game_unified.main import main as route_main

    return run_observed(route_main, route_args, args.output,
                        limit=args.limit, max_frames=args.max_frames)


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    raise SystemExit(main())
