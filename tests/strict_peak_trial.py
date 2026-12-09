"""Bounded exact strict peak evidence reuse; no business verdict caching."""
from collections import Counter, OrderedDict
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
from threading import get_ident

import cv2
import numpy as np

from auto_game_unified.core import matcher


@dataclass(frozen=True)
class PeakEvidence:
    # This is a measured result at a known threshold, not a general absence.
    threshold: float
    scan: matcher.CandidateScan

    def at(self, threshold):
        best = self.scan.best
        if best is None:
            return None
        if best.score < threshold:
            return matcher.CandidateScan(best)
        alternate = self.scan.alternative
        if alternate is not None:
            if alternate.score >= threshold:
                return self.scan
            return matcher.CandidateScan(best)
        # At the original threshold no independent second peak qualified.
        # Higher thresholds cannot introduce one. Lower thresholds might.
        if threshold >= self.threshold:
            return matcher.CandidateScan(best)
        return None


def native_functions():
    return (
        matcher.scan_unique_template, matcher._scan_unique_uncached,
        matcher._strict_scan_response, matcher._strict_image_pair_valid,
        matcher._template_search, matcher._prepare, matcher.white_mask,
        matcher._prepare_search, matcher._resize_template,
        cv2.resize, cv2.GaussianBlur, cv2.inRange, cv2.matchTemplate,
        cv2.minMaxLoc, np.isfinite, np.any, np.ptp, np.ascontiguousarray,
    )


def valid(image):
    return (
        type(image) is np.ndarray and image.dtype == np.uint8
        and image.ndim in (2, 3)
        and (image.ndim == 2 or image.shape[2] == 3)
        and image.size > 0 and all(s > 0 for s in image.strides)
    )


class StrictPeakTrial:
    def __init__(self, *, verify=False, capacity=8192):
        if not 1 <= capacity <= 8192:
            raise ValueError("Invalid strict evidence capacity")
        self.verify = verify
        self.capacity = capacity
        self.entries = OrderedDict()
        self.thread = get_ident()
        self.functions = native_functions()
        self.stats = Counter()
        self.by_backend = {}
        self.peak_entries = 0

    def key(self, screen, template, threshold, region, reference_size, mode, scale):
        if not (
            get_ident() == self.thread and self.functions == native_functions()
            and matcher.MATCH_CACHE_ENABLED
            and matcher._MATCH_ENTRIES.get() is None
            and matcher._MATCH_POLICY.get() is None
            and matcher._MATCH_OBSERVER.get() is None
            and matcher._DIRECT_MATCH_OBSERVER.get() is None
            and valid(screen) and valid(template)
            and screen.ndim == template.ndim and template.nbytes <= 2 * 1024**2
            and type(threshold) in (int, float) and math.isfinite(threshold)
            and -1 <= threshold <= 1
            and type(scale) in (int, float) and math.isfinite(scale) and 0 < scale <= 2
            and mode in matcher.MATCH_MODES
            and (reference_size is None or (
                type(reference_size) is tuple and len(reference_size) == 2
                and all(type(v) is int and v > 0 for v in reference_size)
                and reference_size == (screen.shape[1], screen.shape[0])))
            and (region is None or (
                type(region) is tuple and len(region) == 4
                and all(type(v) is int for v in region)
                and min(region[:2]) >= 0 and min(region[2:]) > 0))
        ):
            return None
        x, y, w, h = region or (0, 0, screen.shape[1], screen.shape[0])
        roi = screen[y:y + h, x:x + w]
        if not valid(roi) or roi.nbytes > 4 * 1024**2 or roi.shape[:2] != (h, w):
            return None
        if h < max(1, round(template.shape[0] * scale)) or w < max(1, round(template.shape[1] * scale)):
            return None
        # No sampling, object identity or timestamp substitutes for pixels.
        # Threshold is deliberately not part of the key: the measured
        # evidence determines whether a new threshold can use it.
        params = (
            screen.shape, region, reference_size, mode, float(scale),
            matcher.active_backend(), matcher.SMOOTH_SIGMA,
            matcher.white_mask.__defaults__, cv2.getNumThreads(),
            cv2.useOptimized(), cv2.ocl.useOpenCL(),
            roi.shape, roi.dtype.str, roi.strides,
            template.shape, template.dtype.str, template.strides,
        )
        digest = hashlib.sha256(repr(params).encode("ascii"))
        digest.update(np.ascontiguousarray(roi).data)
        digest.update(np.ascontiguousarray(template).data)
        return digest.digest()

    @staticmethod
    def retainable(scan):
        if type(scan) is not matcher.CandidateScan or type(scan.best) is not matcher.Match:
            return False
        if not math.isfinite(scan.best.score):
            return False
        if scan.rejection is None:
            return scan.alternative is None
        return (
            scan.rejection == "multiple_peaks"
            and type(scan.alternative) is matcher.Match
            and math.isfinite(scan.alternative.score)
            and scan.alternative.score <= scan.best.score
        )

    def resolve(self, screen, template, threshold, region, reference_size, mode, scale):
        self.stats["calls"] += 1
        key = self.key(screen, template, threshold, region, reference_size, mode, scale)
        if key is None:
            self.stats["bypassed"] += 1
            return None
        counts = self.by_backend.setdefault(matcher.active_backend(), Counter())
        counts["eligible"] += 1
        previous = self.entries.get(key)
        derived = previous.at(threshold) if previous is not None else None
        if derived is not None:
            self.stats["hits"] += 1
            counts["hits"] += 1
            if threshold != previous.threshold:
                self.stats["different_threshold_hits"] += 1
            if self.verify:
                # Fresh strict measurement must not consume cached transforms.
                prepare_token = matcher._LADDER_PREPARE_SEARCH.set(None)
                resize_token = matcher._LADDER_RESIZE.set(None)
                try:
                    actual = matcher._scan_unique_uncached(
                        screen, template, threshold, region, reference_size, mode, scale,
                    )
                finally:
                    matcher._LADDER_RESIZE.reset(resize_token)
                    matcher._LADDER_PREPARE_SEARCH.reset(prepare_token)
                assert actual == derived, "strict peak evidence differs from fresh measurement"
                self.stats["verified"] += 1
                counts["verified"] += 1
            self.entries.move_to_end(key)
            return derived
        if previous is not None:
            self.stats["insufficient_evidence"] += 1
        self.stats["misses"] += 1
        counts["misses"] += 1
        actual = matcher._scan_unique_uncached(
            screen, template, threshold, region, reference_size, mode, scale,
        )
        if self.retainable(actual):
            self.entries[key] = PeakEvidence(float(threshold), actual)
            self.entries.move_to_end(key)
            if len(self.entries) > self.capacity:
                self.entries.popitem(last=False)
            self.peak_entries = max(self.peak_entries, len(self.entries))
        else:
            self.stats["unretained"] += 1
        return actual


def pytest_addoption(parser):
    parser.addoption("--strict-peaks", choices=("off", "verify", "reuse"), default="off")


def pytest_configure(config):
    mode = config.getoption("--strict-peaks")
    config._strict_peak_trial = None
    if mode != "off":
        trial = StrictPeakTrial(verify=mode == "verify")
        config._strict_peak_trial = (
            trial, matcher._STRICT_SCAN_RESOLVER.set(trial.resolve),
        )


def pytest_unconfigure(config):
    state = config._strict_peak_trial
    if state is None:
        return
    trial, token = state
    matcher._STRICT_SCAN_RESOLVER.reset(token)
    payload = {
        "mode": config.getoption("--strict-peaks"),
        "stats": dict(trial.stats) | {"peak_entries": trial.peak_entries},
        "by_backend": {key: dict(value) for key, value in trial.by_backend.items()},
    }
    output = os.environ.get("EPIC7_STRICT_PEAK_STATS")
    if output:
        Path(output).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print("[strict-peaks] " + json.dumps(payload), flush=True)
