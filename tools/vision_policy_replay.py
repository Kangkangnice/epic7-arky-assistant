"""Offline business replay with an experimental common candidate dispatcher.

The normal CLI cannot enable this override. Only explicitly enumerated fixture
tests run here, with existing mock capture/input and independent assertions.
An experimental failure exits nonzero, never masquerades as a passing release.
"""
from __future__ import annotations

import argparse
from collections import Counter, OrderedDict
import json
from pathlib import Path
from time import perf_counter

import pytest

from auto_game_unified.core import matcher
from auto_game_unified.core.vision_policy import geometry_candidate
from auto_game_unified.core.vision_session import Anchor, current_tracker
from auto_game_unified.tools.vision_shadow_replay import _fingerprint

ROOT = Path(__file__).resolve().parents[1]


class Trial:
    def __init__(self, *, bounded: bool, max_entries: int = 512):
        self.bounded = bounded
        self.max_entries = max_entries
        self.cache = OrderedDict()
        self.counts = Counter()
        self.differences = Counter()
        self.durations = []

    def match(self, name, screen, template, threshold, region, reference_size, mode):
        tracker = current_tracker()
        profile = None if tracker is None else tracker.session.profile
        canvas = reference_size or (screen.shape[1], screen.shape[0])
        roi = region or (0, 0, *canvas)
        sx, sy = screen.shape[1] / canvas[0], screen.shape[0] / canvas[1]
        x, y, w, h = roi
        left, top = round(x * sx), round(y * sy)
        patch = screen[top:top + round(h * sy), left:left + round(w * sx)]
        key = (name, matcher.active_backend(), mode, threshold, roi, canvas, screen.shape, profile,
               _fingerprint(patch), _fingerprint(template))
        self.counts["calls"] += 1
        if key in self.cache:
            self.counts["cache_hit"] += 1
            self.cache.move_to_end(key)
            observed = self.cache[key]
        else:
            start = perf_counter()
            observed = geometry_candidate(
                screen, Anchor(template, roi, threshold, canvas, mode),
                profile, bounded_trial=self.bounded,
            )
            self.durations.append((perf_counter() - start) * 1000)
            self.cache[key] = observed
            if len(self.cache) > self.max_entries:
                self.cache.popitem(last=False)
            self.counts[observed.reason] += 1
            if observed.reason != "native_hit":
                legacy = matcher._legacy_best_match_with_fallback(
                    name, screen, template, threshold, region, reference_size, mode=mode,
                )
                before = legacy is not None and legacy.score >= threshold
                after = observed.candidate is not None and observed.candidate.score >= threshold
                if before != after:
                    self.differences[(name, "legacy_only" if before else "trial_only",
                                      observed.reason)] += 1
                elif before and after and legacy.center != observed.candidate.center:
                    self.differences[(name, "location_difference", observed.reason)] += 1
        return observed.compatibility_score

    def report(self):
        import numpy as np
        return {
            "counts": dict(self.counts),
            "differences": [
                {"anchor": name, "status": status, "reason": reason, "count": count}
                for (name, status, reason), count in self.differences.most_common()
            ],
            "compute_timing_ms": {
                "p50": float(np.percentile(self.durations, 50)),
                "p95": float(np.percentile(self.durations, 95)),
            } if self.durations else {},
        }


class TrialPlugin:
    def __init__(self, *, bounded):
        self.bounded = bounded
        self.reports = {}
        self.outcomes = {}

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self, item):
        trial = Trial(bounded=self.bounded)
        with matcher.experimental_match_policy(trial.match):
            yield
        self.reports[item.nodeid] = trial.report()

    def pytest_runtest_logreport(self, report):
        if report.when == "call":
            self.outcomes[report.nodeid] = report.outcome
        elif report.skipped or report.failed:
            self.outcomes[report.nodeid] = report.outcome


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", choices=("calibrated_geometry", "bounded_geometry"), required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    plugin = TrialPlugin(bounded=args.policy == "bounded_geometry")
    exit_code = pytest.main([
        "-q", str(ROOT / "tests" / "test_shared_pc_business_replay.py"),
        str(ROOT / "tests" / "test_shared_pc_remaining_routes.py"),
    ], plugins=[plugin])
    args.report.parent.mkdir(parents=True, exist_ok=True)
    totals = Counter()
    differences = Counter()
    for row in plugin.reports.values():
        totals.update(row["counts"])
        for diff in row["differences"]:
            differences[(diff["anchor"], diff["status"], diff["reason"])] += diff["count"]
    aggregate = {
        "policy": args.policy, "pytest_exit_code": int(exit_code),
        "counts": dict(totals), "test_outcomes": dict(Counter(plugin.outcomes.values())),
        "differences": [
            {"anchor": name, "status": status, "reason": reason, "count": count}
            for (name, status, reason), count in differences.most_common()
        ],
    }
    args.report.write_text(json.dumps({
        "schema": 1, "scope": "offline experimental action replay, not production approval",
        "summary": aggregate, "outcomes": plugin.outcomes, "tests": plugin.reports,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(aggregate, ensure_ascii=True))
    return int(exit_code)


if __name__ == "__main__":
    raise SystemExit(main())
