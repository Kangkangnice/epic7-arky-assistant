"""Candidate: reuse ordinary scores before scale/representation conversion.

Use the existing bounded scalar LRU, never keep a second result cache or
pixel buffers. No skipped business decisions or changed scan order.
"""
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
from threading import get_ident

import cv2
import numpy as np

from auto_game_unified.core import matcher


def _native_functions():
    return (
        matcher.find_best_template, matcher.best_match, matcher._template_search,
        matcher._prepare, matcher.white_mask, matcher._compute_best_match,
        matcher._prepare_search, matcher._resize_template,
        cv2.resize, cv2.GaussianBlur, cv2.inRange, cv2.matchTemplate,
        cv2.minMaxLoc, np.nan_to_num, np.ascontiguousarray,
    )


def _image(image):
    return (
        type(image) is np.ndarray and image.dtype == np.uint8
        and image.ndim in (2, 3)
        and (image.ndim == 2 or image.shape[2] == 3)
        and 0 < image.nbytes <= 4 * 1024**2
        and all(s > 0 for s in image.strides)
    )


class SourceMatch:
    def __init__(self, *, verify=False):
        self.verify = verify
        self.functions = _native_functions()
        self.thread = get_ident()
        self.stats = Counter()
        self.by_backend = {}

    def resolve(self, screen, template, region, reference_size, mode, template_scale):
        # Single raw/native path already has an efficient scalar key.
        if mode == matcher.MATCH_MODE_RAW and template_scale == 1.0:
            return False, None
        self.stats["eligible_requests"] += 1
        if not (
            get_ident() == self.thread
            and _native_functions() == self.functions
            and matcher.MATCH_CACHE_ENABLED
            and matcher._MATCH_ENTRIES.get() is None
            and matcher._MATCH_OBSERVER.get() is None
            and matcher._DIRECT_MATCH_OBSERVER.get() is None
            and matcher._MATCH_POLICY.get() is None
            and mode in matcher.MATCH_MODES
            and type(template_scale) in (int, float)
            and math.isfinite(template_scale) and 0 < template_scale <= 2
            and type(screen) is np.ndarray and screen.dtype == np.uint8
            and screen.ndim in (2, 3)
            and (screen.ndim == 2 or screen.shape[2] == 3)
            and _image(template) and screen.ndim == template.ndim
            and (reference_size is None or (
                type(reference_size) is tuple and len(reference_size) == 2
                and all(type(v) is int and v > 0 for v in reference_size)
                and reference_size == (screen.shape[1], screen.shape[0])))
            and (region is None or (
                type(region) is tuple and len(region) == 4
                and all(type(v) is int for v in region)
                and min(region[:2]) >= 0 and min(region[2:]) > 0))
        ):
            self.stats["bypassed"] += 1
            return False, None
        x, y, w, h = region if region is not None else (
            0, 0, screen.shape[1], screen.shape[0])
        search = screen[y:y + h, x:x + w]
        if not _image(search) or search.shape[:2] != (h, w):
            self.stats["bypassed"] += 1
            return False, None
        scale = float(template_scale)
        width = max(1, round(template.shape[1] * scale))
        height = max(1, round(template.shape[0] * scale))
        if h < height or w < width:
            self.stats["bypassed"] += 1
            return False, None
        # Include effective resize dimensions AND interpolation. Distinct scale
        # labels with identical effective operations can reuse the score; the
        # returned scale remains the actual requested one.
        interpolation = (
            None if scale == 1.0 else
            cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
        )
        config = (
            mode, matcher.SMOOTH_SIGMA, matcher.white_mask.__defaults__,
            cv2.getNumThreads(), cv2.useOptimized(), cv2.ocl.useOpenCL(),
            search.shape, search.dtype.str, search.strides,
            template.shape, template.dtype.str, template.strides,
            width, height, interpolation,
        )
        digest = hashlib.sha256(repr(config).encode("ascii"))
        digest.update(np.ascontiguousarray(search).data)
        digest.update(np.ascontiguousarray(template).data)
        # Old prepared-input keys are exactly 16 bytes. This domain is disjoint
        # and uses the SAME cache, capacity and clear/eviction operations.
        key = b"source-v1:" + digest.digest()
        backend = matcher.active_backend()
        counts = self.by_backend.setdefault(backend, Counter())
        counts["calls"] += 1
        cached = matcher._MATCH_CACHE.get(key)
        if cached is not None:
            counts["hits"] += 1
            self.stats["hits"] += 1
            if self.verify:
                # Real fresh resize, preparation and native scoring, not
                # another cache lookup. Preserve the original score semantics.
                # Bypass the other transform resolver during independent
                # verification: a source hit cannot be verified by a ladder hit.
                token = matcher._LADDER_RESIZE.set(None)
                try:
                    prepared = matcher._template_search(
                        screen, template, region, reference_size, template_scale)
                finally:
                    matcher._LADDER_RESIZE.reset(token)
                assert prepared is not None
                src, ref, ox, oy = prepared
                assert (ox, oy, ref.shape[1], ref.shape[0]) == (x, y, width, height)
                if mode != matcher.MATCH_MODE_RAW:
                    src = matcher._prepare(src, mode)
                    ref = matcher._prepare(ref, mode)
                actual = matcher._compute_best_match(src, ref, mode)
                assert actual == cached, "source score or location differs"
                self.stats["verified"] += 1
                counts["verified"] += 1
            matcher._note_match_entry("best_match")
            matcher._MATCH_CACHE.move_to_end(key)
            score, location = cached
        else:
            counts["misses"] += 1
            self.stats["misses"] += 1
            prepared = matcher._template_search(
                screen, template, region, reference_size, template_scale)
            if prepared is None:
                raise AssertionError("source geometry differs from original")
            src, ref, ox, oy = prepared
            assert (ox, oy, ref.shape[1], ref.shape[0]) == (x, y, width, height)
            score, location = matcher.best_match(src, ref, mode=mode, _source_key=key)
        return True, matcher.Match(
            (x + location[0] + width // 2, y + location[1] + height // 2),
            score, scale,
        )


# Only Windows ABBA-qualified real-image nodes. Do not turn a test-file name
# into permission to cache unrelated matcher, mutation, or tracing tests.
QUALIFIED_SOURCE_NODES = frozenset({
    "tests/test_default_raw_cutover_gate.py::test_default_labyrinth_purchase_scroll_and_return_in_original_pixels[emulator]",
    "tests/test_default_raw_cutover_gate.py::test_default_labyrinth_purchase_scroll_and_return_in_original_pixels[pc]",
    "tests/test_labyrinth_stone.py::test_runner_records_real_swipes_and_requires_verified_shop_bottom[none]",
    "tests/test_labyrinth_stone.py::test_runner_records_real_swipes_and_requires_verified_shop_bottom[once]",
    "tests/test_labyrinth_stone.py::test_runner_records_real_swipes_and_requires_verified_shop_bottom[repeated]",
    "tests/test_shared_pc_business_replay.py::test_labyrinth_default_entry_from_team_with_verified_title[emulator]",
    "tests/test_shared_pc_business_replay.py::test_labyrinth_default_entry_from_team_with_verified_title[pc]",
})


def qualified_source_node(nodeid: str) -> bool:
    node = nodeid.replace("\\", "/").removeprefix("auto_game_unified/")
    return node in QUALIFIED_SOURCE_NODES


@contextmanager
def scoped_source_match(nodeid: str, mode: str):
    if (mode == "off" or not qualified_source_node(nodeid)
            or not matcher.MATCH_CACHE_ENABLED
            or matcher._SOURCE_MATCH_RESOLVER.get() is not None
            or matcher._STRICT_SCAN_RESOLVER.get() is not None
            or matcher._LADDER_FACTORY.get() is not None
            or matcher._LADDER_RESIZE.get() is not None):
        yield
        return
    trial = SourceMatch(verify=mode == "verify")
    token = matcher._SOURCE_MATCH_RESOLVER.set(trial.resolve)
    try:
        yield
    finally:
        matcher._SOURCE_MATCH_RESOLVER.reset(token)
        if mode == "verify":
            assert trial.stats["hits"] == trial.stats["verified"]


def pytest_addoption(parser):
    parser.addoption("--source-match", choices=("off", "verify", "reuse"), default="off")


def pytest_configure(config):
    mode = config.getoption("--source-match")
    config._source_match_trial = None
    if mode != "off":
        trial = SourceMatch(verify=mode == "verify")
        config._source_match_trial = (trial, matcher._SOURCE_MATCH_RESOLVER.set(trial.resolve))


def pytest_unconfigure(config):
    state = config._source_match_trial
    if state is None:
        return
    trial, token = state
    matcher._SOURCE_MATCH_RESOLVER.reset(token)
    payload = {"mode": config.getoption("--source-match"),
               "stats": dict(trial.stats),
               "by_backend": {k: dict(v) for k, v in trial.by_backend.items()}}
    output = os.environ.get("EPIC7_SOURCE_MATCH_STATS")
    if output:
        Path(output).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print("[source-match] " + json.dumps(payload), flush=True)
