"""Offline business replay with an experimental common candidate dispatcher.

The normal CLI cannot enable this override. Only explicitly enumerated fixture
tests run here, with existing mock capture/input and independent assertions.
An experimental failure exits nonzero, never masquerades as a passing release.
"""
from __future__ import annotations

import argparse
from collections import Counter, OrderedDict
from contextlib import contextmanager
from dataclasses import asdict
import json
import math
from pathlib import Path
from time import perf_counter

import numpy as np
import pytest

from auto_game_unified.core import matcher, recognition_trace
from auto_game_unified.core.vision_policy import geometry_candidate
from auto_game_unified.core.vision_session import Anchor, current_tracker
from auto_game_unified.tools.vision_shadow_replay import _fingerprint

ROOT = Path(__file__).resolve().parents[1]


class Trial:
    def __init__(self, *, bounded: bool, max_entries: int = 512, max_details: int = 128):
        self.bounded = bounded
        self.max_entries = max_entries
        self.cache = OrderedDict()
        self.counts = Counter()
        self.differences = Counter()
        self.durations = []
        self.profile_counts = Counter()
        self.max_details = max_details
        self.difference_details = []
        self.fixture_origins: dict[str, set[str]] = {}
        self.fixture_frames: dict[str, np.ndarray] = {}
        self.detail_budget_skipped = 0
        self.active_window = None

    def register_fixture(self, group, name, screen):
        digest = _fingerprint(screen)
        origin = f"{group}/{name}.png"
        self.fixture_origins.setdefault(digest, set()).add(origin)
        self.fixture_frames[origin] = screen

    def fixture_regions(self, screen):
        """Attribute only rectangular views with a provable offset in a decoded frame."""
        matches = []
        for origin, frame in sorted(self.fixture_frames.items()):
            if (screen.ndim != 3 or frame.ndim != 3 or screen.dtype != frame.dtype
                    or screen.shape[2] != frame.shape[2] or screen.strides != frame.strides
                    or not frame.flags.c_contiguous or not np.shares_memory(screen, frame)):
                continue
            delta = screen.ctypes.data - frame.ctypes.data
            if delta < 0:
                continue
            y, remaining = divmod(delta, frame.strides[0])
            x, extra = divmod(remaining, frame.strides[1])
            height, width = screen.shape[:2]
            if extra or x + width > frame.shape[1] or y + height > frame.shape[0]:
                continue
            matches.append({"origin": origin, "region": [x, y, width, height]})
        return matches

    def traced_fixture_regions(self, screen):
        """Attribute a trace crop only to byte-identical original source images."""
        if self.active_window is None or self.active_window[0] is not screen:
            return []
        _, source, (x, y), size = self.active_window
        height, width = screen.shape[:2]
        if (
            size != (source.shape[1], source.shape[0])
            or min(x, y) < 0 or x + width > size[0] or y + height > size[1]
            or not np.array_equal(source[y:y + height, x:x + width], screen)
        ):
            return []
        identities = self.fixture_origins.get(_fingerprint(source), ())
        return [
            {"origin": origin, "region": [x, y, width, height], "source_size": list(size)}
            for origin in sorted(identities)
            if np.array_equal(self.fixture_frames[origin], source)
        ]

    def record_difference(self, name, status, screen, key, observed, legacy, profile):
        self.differences[(name, status, observed.reason)] += 1
        if len(self.difference_details) >= self.max_details:
            self.detail_budget_skipped += 1
            return
        digest = _fingerprint(screen)
        fixture_regions = self.traced_fixture_regions(screen) or self.fixture_regions(screen)

        def match_data(value):
            return asdict(value) if value is not None and math.isfinite(value.score) else None

        self.difference_details.append({
            "anchor": name, "status": status, "reason": observed.reason,
            "backend": key[1], "mode": key[2], "threshold": key[3],
            "roi": key[4], "reference_size": key[5], "frame_shape": key[6],
            "frame_sha256": digest, "patch_sha256": key[-2], "template_sha256": key[-1],
            "fixture_origins": sorted(set(self.fixture_origins.get(digest, ()))
                                      | {item["origin"] for item in fixture_regions}),
            "fixture_regions": fixture_regions,
            "profile": None if profile is None else asdict(profile),
            "legacy": match_data(legacy), "native": match_data(observed.native),
            "candidate": match_data(observed.candidate),
            "attempts": [{"scale": scale, "match": match_data(match)}
                         for scale, match in observed.attempts],
        })

    def match(self, name, screen, template, threshold, region, reference_size, mode):
        tracker = current_tracker()
        profile = None if tracker is None else tracker.session.profile
        frame_size = (screen.shape[1], screen.shape[0])
        if reference_size is not None and reference_size != frame_size:
            raise ValueError("trial requires matching source and search-image sizes")
        roi = region or (0, 0, *frame_size)
        self.profile_counts["tracker:" + ("absent" if tracker is None else tracker.status)] += 1
        measured = (
            profile is not None and bool(profile.common_scales)
            and profile.reference_size == frame_size
            and profile.frame_size == (screen.shape[1], screen.shape[0])
        )
        self.profile_counts["measured_calls" if measured else "unmeasured_calls"] += 1
        x, y, w, h = roi
        if min(x, y) < 0 or min(w, h) <= 0 or x + w > frame_size[0] or y + h > frame_size[1]:
            raise ValueError("trial ROI outside observed pixels")
        patch = screen[y:y + h, x:x + w]
        key = (name, matcher.active_backend(), mode, threshold, roi, frame_size, screen.shape, profile,
               _fingerprint(patch), _fingerprint(template))
        self.counts["calls"] += 1
        if key in self.cache:
            self.counts["cache_hit"] += 1
            self.cache.move_to_end(key)
            observed = self.cache[key]
        else:
            start = perf_counter()
            observed = geometry_candidate(
                screen, Anchor(template, roi, threshold, frame_size, mode),
                profile, bounded_trial=self.bounded,
            )
            self.durations.append((perf_counter() - start) * 1000)
            self.cache[key] = observed
            if len(self.cache) > self.max_entries:
                self.cache.popitem(last=False)
            self.counts[observed.reason] += 1
            if measured:
                self.profile_counts["measured_computations"] += 1
                if observed.reason != "native_hit":
                    self.profile_counts["measured_native_misses"] += 1
                if len(observed.attempts) > 1:
                    self.profile_counts["measured_scale_searches"] += 1
                if observed.reason == "native_scale_supported":
                    self.profile_counts["native_scale_vetoes"] += 1
                if observed.reason == "geometry_hit":
                    self.profile_counts["measured_geometry_hits"] += 1
            if observed.reason != "native_hit":
                legacy = matcher._legacy_best_match_with_fallback(
                    name, screen, template, threshold, region, reference_size, mode=mode,
                )
                before = (legacy is not None and math.isfinite(legacy.score)
                          and legacy.score >= threshold)
                after = (observed.candidate is not None and math.isfinite(observed.candidate.score)
                         and observed.candidate.score >= threshold)
                status = None
                if before != after:
                    status = "legacy_only" if before else "trial_only"
                elif before and after and legacy.center != observed.candidate.center:
                    status = "location_difference"
                if status is not None:
                    self.record_difference(name, status, screen, key, observed, legacy, profile)
        return observed.compatibility_score

    def report(self):
        return {
            "counts": dict(self.counts),
            "profile_counts": dict(self.profile_counts),
            "difference_details": self.difference_details,
            "detail_budget_skipped": self.detail_budget_skipped,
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
        self.collected = []
        self.failures = {}

    def pytest_collection_finish(self, session):
        self.collected = [item.nodeid for item in session.items]

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self, item):
        trial = Trial(bounded=self.bounded)
        # Register the actual decoded fixture used by the independent replay.
        # Do not infer provenance from a filename that merely looks plausible.
        original_frame = item.module._frame

        def track_frame(group, name):
            screen = original_frame(group, name)
            trial.register_fixture(group, name, screen)
            return screen

        original_window = recognition_trace._trace_window

        @contextmanager
        def track_window(source, patch, origin, size):
            with original_window(source, patch, origin, size) as pixels:
                previous = trial.active_window
                trial.active_window = (pixels, source, origin, size)
                try:
                    yield pixels
                finally:
                    trial.active_window = previous

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(item.module, "_frame", track_frame)
            patch.setattr(recognition_trace, "_trace_window", track_window)
            with matcher.experimental_match_policy(trial.match):
                yield
        self.reports[item.nodeid] = trial.report()

    def pytest_runtest_logreport(self, report):
        if report.failed:
            crash = getattr(report.longrepr, "reprcrash", None)
            self.failures.setdefault(report.nodeid, []).append({
                "phase": report.when, "message": getattr(crash, "message", report.longreprtext),
            })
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
    profiles = Counter()
    detail_skipped = 0
    unattributed = 0
    for nodeid, row in plugin.reports.items():
        totals.update(row["counts"])
        profiles.update(row["profile_counts"])
        detail_skipped += row["detail_budget_skipped"]
        for detail in row["difference_details"]:
            if not detail["fixture_origins"]:
                unattributed += 1
            print(json.dumps({"difference_test": nodeid, **detail}, ensure_ascii=True))
        for diff in row["differences"]:
            differences[(diff["anchor"], diff["status"], diff["reason"])] += diff["count"]
    aggregate = {
        "policy": args.policy, "pytest_exit_code": int(exit_code),
        "counts": dict(totals), "test_outcomes": dict(Counter(plugin.outcomes.values())),
        "profile_counts": dict(profiles),
        "profile_trial_exercised": bool(profiles["measured_native_misses"]),
        "measured_scale_search_exercised": bool(profiles["measured_scale_searches"]),
        "measured_recovery_exercised": bool(profiles["measured_geometry_hits"]),
        "unattributed_differences": unattributed, "detail_budget_skipped": detail_skipped,
        "policy_note": ("Calibrated trial requires jointly supported non-native geometry and "
                        "rejects resampling when native is jointly supported. Bounded trial keeps "
                        "the previous broad diagnostic scan. Native misses, searches, and "
                        "recoveries are reported separately; no measured search is not recovery validation."),
        "differences": [
            {"anchor": name, "status": status, "reason": reason, "count": count}
            for (name, status, reason), count in differences.most_common()
        ],
    }
    args.report.write_text(json.dumps({
        "schema": 3, "scope": "offline experimental action replay, not production approval",
        "detail_note": "Distinct computations only, not all calls. Origins require decoded image identity or a verified rectangular view; candidate differences are not ground truth.",
        "summary": aggregate, "outcomes": plugin.outcomes, "tests": plugin.reports,
        "collected": plugin.collected, "failures": plugin.failures,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(aggregate, ensure_ascii=True))
    # Exercise measured-policy decisions, including deliberate vetoes. Search
    # and recovery coverage are separate report fields, not implied by this gate.
    incomplete = (detail_skipped or unattributed or
                  (args.policy == "calibrated_geometry" and not profiles["measured_native_misses"]))
    return int(exit_code) or (2 if incomplete else 0)


if __name__ == "__main__":
    raise SystemExit(main())
