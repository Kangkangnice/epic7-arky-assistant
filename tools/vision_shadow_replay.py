"""Observe existing business replays without changing a single action.

Run from the repository parent:
    python -m auto_game_unified.tools.vision_shadow_replay --report runtime_logs/vision_shadow.json

The fallback and direct single-target comparisons are separate. The entry
ledger also counts score-only, repeated-target and unique-scan callers; it does
not compare their distinct contracts or claim a full runtime call graph.
Replay assertions, not candidate agreement, determine the business test result.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
from time import perf_counter

import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.core.vision_session import Anchor, VisionSession

ROOT = Path(__file__).resolve().parents[1]


def _fingerprint(image: np.ndarray) -> str:
    h = hashlib.sha256()
    h.update(str((image.shape, image.dtype.str)).encode())
    h.update(np.ascontiguousarray(image).data)
    return h.hexdigest()


def _hit(match, threshold):
    return match is not None and math.isfinite(match.score) and match.score >= threshold


class ReplayObserver:
    def __init__(self, *, limit=4000):
        self.session = VisionSession()
        self.limit = limit
        self.counts = Counter()
        self.rows = []
        self.seen = set()
        self.durations_ms = []

    def observe_direct(self, *args):
        try:
            self.observe(*args)
        except Exception as error:  # noqa: BLE001 - report without changing the business replay
            self.counts["error"] += 1
            self.rows.append({"name": args[0], "error": type(error).__name__})

    def timing(self):
        if not self.durations_ms:
            return {"observations": 0}
        values = np.asarray(self.durations_ms, dtype=float)
        return {"observations": len(values), "p50_ms": float(np.percentile(values, 50)),
                "p95_ms": float(np.percentile(values, 95)), "max_ms": float(values.max())}

    def observe(self, name, screen, template, threshold, region, reference_size, mode, legacy):
        self.counts["calls"] += 1
        canvas = reference_size or (screen.shape[1], screen.shape[0])
        roi = region or (0, 0, *canvas)
        sx, sy = screen.shape[1] / canvas[0], screen.shape[0] / canvas[1]
        x, y, w, h = roi
        left, top = round(x * sx), round(y * sy)
        patch = screen[top:top + round(h * sy), left:left + round(w * sx)]
        key = (
            matcher.active_backend(), name, mode, threshold, roi, canvas,
            screen.shape, _fingerprint(patch), _fingerprint(template),
        )
        if key in self.seen:
            self.counts["duplicate"] += 1
            return
        if len(self.seen) >= self.limit:
            self.counts["budget_skipped"] += 1
            return
        self.seen.add(key)
        start = perf_counter()
        try:
            observation = self.session.observe(
                screen, Anchor(template, roi, threshold, canvas, mode),
            )
        except (ValueError, RuntimeError) as error:
            self.counts["error"] += 1
            self.rows.append({"name": name, "error": str(error), "roi": roi})
            return
        finally:
            self.durations_ms.append((perf_counter() - start) * 1000)
        before = _hit(legacy, threshold)
        after = _hit(observation.candidate, threshold)
        if before and not after:
            status = "legacy_only"
        elif after and not before:
            status = "session_only"
        elif before and after and legacy.center != observation.candidate.center:
            status = "location_difference"
        else:
            status = "agreement"
        self.counts[status] += 1
        if status == "agreement":
            self.counts["both_hit" if before else "both_no_hit"] += 1
        # Keep all distinct disagreement evidence; successful agreement is counted,
        # not copied into another potentially enormous screenshot collection.
        if status != "agreement":
            self.rows.append({
                "name": name, "backend": matcher.active_backend(),
                "mode": mode, "threshold": threshold, "roi": roi,
                "reference_size": canvas, "patch_sha256": key[-2],
                "template_sha256": key[-1],
                "legacy": None if legacy is None else asdict(legacy),
                "session": asdict(observation), "status": status,
            })


class ReplayPlugin:
    def __init__(self):
        self.reports = {}

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self, item):
        observer = ReplayObserver()
        direct = ReplayObserver()
        with (matcher.observe_match_entries() as coverage,
              matcher.observe_match_results(observer.observe, direct_observer=direct.observe_direct)):
            yield
        self.reports[item.nodeid] = {
            "counts": dict(observer.counts),
            "differences": observer.rows,
            "native_shadow_timing": observer.timing(),
            "entry_coverage": coverage.report(),
            "direct_shadow": {
                "counts": dict(direct.counts),
                "differences": direct.rows,
                "native_shadow_timing": direct.timing(),
            },
        }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    plugin = ReplayPlugin()
    exit_code = pytest.main([
        "-q", str(ROOT / "tests" / "test_shared_pc_business_replay.py"),
        str(ROOT / "tests" / "test_shared_pc_remaining_routes.py"),
    ], plugins=[plugin])
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps({
        "schema": 2, "scope": "native shadow and external matcher entry coverage; production result unchanged",
        "timing_note": "Shadow scan timing only; not legacy comparison or live latency. Both no-hit is not proven negative truth.",
        "pytest_exit_code": int(exit_code), "tests": plugin.reports,
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    totals = Counter()
    direct_totals = Counter()
    entry_totals = Counter()
    unrecorded_calls = 0
    for report in plugin.reports.values():
        totals.update(report["counts"])
        direct_totals.update(report["direct_shadow"]["counts"])
        entry_totals.update(report["entry_coverage"]["api_counts"])
        unrecorded_calls += report["entry_coverage"]["unrecorded_calls"]
    difference_groups = Counter(
        (row["name"], row.get("status", "error"), row.get("session", {}).get("rejection"))
        for report in plugin.reports.values() for row in report["differences"]
    )
    for (name, status, rejection), count in difference_groups.most_common():
        print(json.dumps({"anchor": name, "status": status, "rejection": rejection, "count": count}))
    print(json.dumps({"shadow_tests": len(plugin.reports), "counts": dict(totals)},
                     ensure_ascii=True))
    print(json.dumps({
        "direct_shadow_counts": dict(direct_totals),
        "external_entry_counts": dict(entry_totals),
        "unrecorded_calls": unrecorded_calls,
    }, ensure_ascii=True))
    incomplete = (
        totals["error"] or totals["budget_skipped"] or direct_totals["error"]
        or direct_totals["budget_skipped"] or unrecorded_calls
    )
    return int(exit_code) or (2 if incomplete else 0)


if __name__ == "__main__":
    raise SystemExit(main())
