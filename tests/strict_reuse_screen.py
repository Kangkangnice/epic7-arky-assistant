"""Replay-only strict single-target result reuse, with real verification."""
from collections import Counter, OrderedDict
import math
from threading import get_ident
from time import perf_counter

import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.tests.prepared_keys import PreparedKeys, REPLAY_FILE, REPLAY_NAMES
from auto_game_unified.tests.literal_reuse_screen import REMAINING


class StrictResults:
    def __init__(self, *, verify, capacity=4096):
        if not 1 <= capacity <= 4096:
            raise ValueError("Invalid strict result capacity")
        self.verify = verify
        self.capacity = capacity
        self.entries = OrderedDict()
        self.stats = Counter()
        self.thread = get_ident()
        self.functions = self._functions()

    @staticmethod
    def _functions():
        return (matcher._strict_scan_response, matcher._strict_image_pair_valid,
                matcher._template_search, matcher._prepare, matcher.white_mask,
                matcher._match_key, cv2.resize, cv2.GaussianBlur, cv2.inRange,
                cv2.matchTemplate, cv2.minMaxLoc, np.ptp, np.isfinite)

    def scan(self, original, screen, template, threshold, region=None,
             reference_size=None, *, mode=matcher.MATCH_MODE_RAW, template_scale=1.0):
        options = dict(region=region, reference_size=reference_size,
                       mode=mode, template_scale=template_scale)
        self.stats["calls"] += 1
        if not (
            get_ident() == self.thread and self._functions() == self.functions
            and matcher._MATCH_ENTRIES.get() is None
            and matcher._MATCH_POLICY.get() is None
            and matcher._MATCH_OBSERVER.get() is None
            and matcher._DIRECT_MATCH_OBSERVER.get() is None
            and type(screen) is np.ndarray and screen.dtype == np.uint8
            and screen.ndim in (2, 3) and screen.size > 0
            and (screen.ndim == 2 or screen.shape[2] == 3)
            and all(stride > 0 for stride in screen.strides)
            and PreparedKeys._image_ok(template)
            and screen.ndim == template.ndim
            and (reference_size is None or (
                type(reference_size) is tuple
                and reference_size == (screen.shape[1], screen.shape[0])))
            and type(threshold) in (int, float) and math.isfinite(threshold)
            and -1 <= threshold <= 1
            and type(template_scale) in (int, float)
            and math.isfinite(template_scale) and template_scale > 0
            and mode in matcher.MATCH_MODES
            and (region is None or (
                type(region) is tuple and len(region) == 4
                and all(type(n) is int for n in region)
                and min(region[:2]) >= 0 and min(region[2:]) > 0))
        ):
            self.stats["bypassed"] += 1
            return original(screen, template, threshold, **options)
        roi = screen
        if region is not None:
            x, y, w, h = region
            roi = screen[y:y + h, x:x + w]
        if not PreparedKeys._image_ok(roi):
            self.stats["bypassed"] += 1
            return original(screen, template, threshold, **options)
        started = perf_counter()
        key = (screen.shape, region, reference_size, mode, float(threshold),
               float(template_scale), matcher.active_backend(), matcher.SMOOTH_SIGMA,
               matcher.white_mask.__defaults__, cv2.getNumThreads(), cv2.useOptimized(),
               cv2.ocl.useOpenCL(), roi.strides, template.strides,
               matcher._match_key(roi, template))
        previous = self.entries.get(key)
        self.stats["key_seconds"] += perf_counter() - started
        if previous is not None:
            self.stats["hits"] += 1
            self.entries.move_to_end(key)
            if not self.verify:
                return previous
        else:
            self.stats["misses"] += 1
        started = perf_counter()
        result = original(screen, template, threshold, **options)
        self.stats["compute_seconds"] += perf_counter() - started
        if previous is not None:
            assert result == previous, "strict result diverged"
            self.stats["verified"] += 1
        elif (type(result) is matcher.CandidateScan and result.best is not None
              and result.rejection in (None, "multiple_peaks")
              and math.isfinite(result.best.score)
              and (result.alternative is None or math.isfinite(result.alternative.score))):
            self.entries[key] = result
            if len(self.entries) > self.capacity:
                self.entries.popitem(last=False)
            self.stats["peak_entries"] = max(self.stats["peak_entries"], len(self.entries))
        else:
            self.stats["unretained"] += 1
        return result


def pytest_addoption(parser):
    parser.addoption("--strict-reuse", choices=("off", "verify", "reuse"), default="off")


@pytest.fixture(scope="session")
def strict_screen_totals():
    import json

    totals = Counter()
    yield totals
    print("[strict-reuse] " + json.dumps(dict(totals)))


@pytest.fixture(autouse=True)
def _strict_replay_scope(request):
    mode = request.config.getoption("--strict-reuse")
    name = getattr(request.node, "originalname", None)
    file = request.node.path.name
    if mode == "off" or not (
        (file == REPLAY_FILE and name in REPLAY_NAMES)
        or (file == "test_shared_pc_remaining_routes.py" and name in REMAINING)
        or (file == "test_shared_pc_daily_combo.py"
            and name == "test_real_daily_combo_waits_for_lobby_before_next_route")
    ):
        yield
        return
    totals = request.getfixturevalue("strict_screen_totals")
    cache = StrictResults(verify=mode == "verify")
    original = matcher.scan_unique_template

    def scan(*args, **kwargs):
        return cache.scan(original, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(matcher, "scan_unique_template", scan)
        yield
    peak = cache.stats.pop("peak_entries", 0)
    totals.update(cache.stats)
    totals["peak_entries"] = max(totals["peak_entries"], peak)
