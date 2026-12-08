"""Exact replay-only reuse of a complete anonymous popup text ladder.

Verification records hypothetical near-miss gates without applying any gate.
Neither the production popup order nor its action/confirmation contracts change.
"""
from collections import Counter, OrderedDict
import json
import math
import os
from pathlib import Path
from threading import get_ident
from time import perf_counter

import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.games.epic7 import global_popups
from auto_game_unified.tests.prepared_keys import PreparedKeys, is_replay_node


GAPS = (0.2, 0.3, 0.4, 0.5)


class PopupTextLadder:
    def __init__(self, *, verify, capacity=4096):
        if not 1 <= capacity <= 4096:
            raise ValueError("Invalid popup ladder capacity")
        self.verify = verify
        self.capacity = capacity
        self.entries = OrderedDict()
        self.stats = Counter()
        self.rows = []
        self.thread = get_ident()
        self.functions = self._functions()

    @staticmethod
    def _functions():
        return (
            global_popups.locate_with_fallback, matcher.best_match_with_fallback,
            matcher._legacy_best_match_with_fallback, matcher.find_best_template,
            matcher._template_search, matcher.best_match, matcher._prepare,
            matcher._match_key, cv2.resize, cv2.GaussianBlur,
            cv2.matchTemplate, cv2.minMaxLoc, np.nan_to_num,
        )

    def identity(self, screen, template, threshold, region, reference_size, mode):
        if not (
            get_ident() == self.thread and self.functions == self._functions()
            and global_popups.locate_with_fallback is matcher.locate_with_fallback
            and matcher.active_backend() == "pc" and mode == matcher.MATCH_MODE_RAW
            and matcher.MATCH_CACHE_ENABLED
            and matcher._MATCH_ENTRIES.get() is None
            and matcher._MATCH_POLICY.get() is None
            and matcher._MATCH_OBSERVER.get() is None
            and matcher._DIRECT_MATCH_OBSERVER.get() is None
            and "" not in matcher.SMOOTH_FALLBACK_ANCHORS
            and "" not in matcher.SCALE_FALLBACK_ANCHORS
            and type(screen) is np.ndarray and screen.dtype == np.uint8
            and screen.ndim == 3 and screen.shape[2] == 3 and screen.size > 0
            and all(n > 0 for n in screen.strides)
            and PreparedKeys._image_ok(template) and template.ndim == 3
            and type(threshold) in (int, float) and math.isfinite(threshold)
            and 0 <= threshold <= 1
            and (reference_size is None or (
                type(reference_size) is tuple
                and reference_size == (screen.shape[1], screen.shape[0])))
            and type(region) is tuple and len(region) == 4
            and all(type(n) is int for n in region)
            and min(region[:2]) >= 0 and min(region[2:]) > 0
        ):
            return None
        x, y, w, h = region
        roi = screen[y:y + h, x:x + w]
        if not PreparedKeys._image_ok(roi):
            return None
        # No out-of-frame, tiny, or malformed search is treated as a measured negative.
        if roi.shape[:2] != (h, w) or h < template.shape[0] or w < template.shape[1]:
            return None
        return (
            screen.shape, region, reference_size, float(threshold), mode,
            tuple(matcher.TEXT_FALLBACK_SCALES), matcher.SMOOTH_SIGMA,
            cv2.getNumThreads(), cv2.useOptimized(), cv2.ocl.useOpenCL(),
            roi.strides, template.strides, matcher._match_key(roi, template),
        )

    def measured(self, original, screen, template, threshold, options, node):
        attempts = []
        find = matcher.find_best_template

        def record(*args, **kwargs):
            start = perf_counter() if self.verify else 0.0
            value = find(*args, **kwargs)
            attempts.append((kwargs.get("mode", matcher.MATCH_MODE_RAW),
                             float(kwargs.get("template_scale", 1.0)),
                             value, perf_counter() - start if self.verify else 0.0))
            return value

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(matcher, "find_best_template", record)
            result = original(screen, template, threshold, **options)
        self.stats["measured"] += 1
        self.stats["attempts"] += len(attempts)
        if not attempts or attempts[0][:2] != (matcher.MATCH_MODE_RAW, 1.0):
            return result, False
        first = attempts[0][2]
        valid = all(type(value) is matcher.Match and math.isfinite(value.score)
                    for _, _, value, _ in attempts)
        if not valid:
            self.stats["invalid_attempt"] += 1
            return result, False
        if self.verify and len(attempts) > 1:
            self.stats["ladder_calls"] += 1
            self.stats["ladder_attempts"] += len(attempts) - 1
            self.stats["ladder_seconds"] += sum(a[3] for a in attempts[1:])
            self.stats["rescued"] += int(result is not None)
            for gap in GAPS:
                if first.score < threshold - gap:
                    label = str(gap)
                    self.stats["gate_skipped_calls_" + label] += 1
                    self.stats["gate_skipped_attempts_" + label] += len(attempts) - 1
                    self.stats["gate_skipped_seconds_" + label] += sum(a[3] for a in attempts[1:])
                    self.stats["gate_lost_positive_" + label] += int(result is not None)
            # Keep individual fallback observations, not screenshots or mutable frames.
            # Output is optional, streamed per case, and never changes the decision.
            if os.environ.get("EPIC7_POPUP_LADDER_ROWS"):
                if len(self.rows) >= 100000:
                    raise RuntimeError("Popup audit row budget exhausted")
                self.rows.append({
                    "node": node, "template": matcher._match_key(template, template).hex(),
                    "region": options["region"], "reference_size": options["reference_size"],
                    "threshold": threshold, "native_score": first.score,
                    "winner": None if result is None else [result.score, result.center, result.scale],
                    "attempts": [[mode, scale, value.score, value.center, seconds]
                                 for mode, scale, value, seconds in attempts],
                })
        return result, True

    def locate(self, original, screen, template, threshold, region=None, *,
               reference_size=None, mode=matcher.MATCH_MODE_RAW, node=""):
        self.stats["calls"] += 1
        options = dict(region=region, reference_size=reference_size, mode=mode)
        started = perf_counter()
        key = self.identity(screen, template, threshold, region, reference_size, mode)
        self.stats["key_seconds"] += perf_counter() - started
        if key is None:
            self.stats["bypassed"] += 1
            return original(screen, template, threshold, **options)
        known = key in self.entries
        if known:
            self.stats["hits"] += 1
            self.entries.move_to_end(key)
            if not self.verify:
                return self.entries[key]
        else:
            self.stats["misses"] += 1
        result, valid = self.measured(original, screen, template, threshold, options, node)
        if known:
            assert valid and result == self.entries[key], "popup ladder diverged"
            self.stats["verified"] += 1
        elif valid and (result is None or (
                type(result) is matcher.Match and math.isfinite(result.score))):
            self.entries[key] = result
            if len(self.entries) > self.capacity:
                self.entries.popitem(last=False)
            self.stats["peak_entries"] = max(self.stats["peak_entries"], len(self.entries))
        return result


def pytest_addoption(parser):
    parser.addoption("--popup-ladder", choices=("off", "verify", "reuse"), default="off")


@pytest.fixture(scope="session")
def popup_totals():
    totals = Counter()
    yield totals
    print("[popup-ladder] " + json.dumps(dict(totals)))


@pytest.fixture(autouse=True)
def _popup_ladder_scope(request):
    mode = request.config.getoption("--popup-ladder")
    if mode == "off" or not is_replay_node(request.node, daily=True):
        yield
        return
    cache = PopupTextLadder(verify=mode == "verify")
    totals = request.getfixturevalue("popup_totals")
    original = global_popups._locate_text

    def locate(*args, **kwargs):
        return cache.locate(original, *args, **kwargs, node=request.node.nodeid)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(global_popups, "_locate_text", locate)
        yield
    peak = cache.stats.pop("peak_entries", 0)
    totals.update(cache.stats)
    totals["peak_entries"] = max(totals["peak_entries"], peak)
    path = os.environ.get("EPIC7_POPUP_LADDER_ROWS")
    if path and cache.verify:
        with Path(path).open("a", encoding="utf-8") as sink:
            for row in cache.rows:
                sink.write(json.dumps(row, ensure_ascii=False) + "\n")
