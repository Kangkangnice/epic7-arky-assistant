"""Opt-in, bounded exact recognition replay for orchestration experiments.

The real visual implementation stays authoritative. This cache is not used by
production, dedicated vision tests, fault injection, or normal full regression.
"""
from __future__ import annotations

from collections import Counter, OrderedDict
from copy import deepcopy
import hashlib
import pickle
from time import perf_counter

import cv2
import numpy as np


def fingerprint(image: np.ndarray) -> tuple:
    return (image.shape, image.dtype.str,
            hashlib.sha256(np.ascontiguousarray(image).data).digest())


class ReplayVisionCache:
    def __init__(self, *, verify: bool, budget_bytes: int = 8 * 1024**2):
        self.verify = verify
        self.budget_bytes = budget_bytes
        self.retained_bytes = 0
        self.peak_bytes = 0
        self.entries = OrderedDict()
        self.stats = Counter()
        self.engines = {}

    def _get(self, key):
        entry = self.entries.get(key)
        if entry is not None:
            self.entries.move_to_end(key)
            return entry[0]
        return None

    def _put(self, key, value, size):
        if size > self.budget_bytes:
            return
        old = self.entries.pop(key, None)
        if old is not None:
            self.retained_bytes -= old[1]
        while self.entries and (
            self.retained_bytes + size > self.budget_bytes or len(self.entries) >= 512
        ):
            _, (_, removed) = self.entries.popitem(last=False)
            self.retained_bytes -= removed
        self.entries[key] = (value, size)
        self.retained_bytes += size
        self.peak_bytes = max(self.peak_bytes, self.retained_bytes)

    def match(self, original, *args, **kwargs):
        self.stats["match_calls"] += 1
        # Do not intercept output buffers, masks, unusual argument layouts,
        # invalid shapes, or the expensive large response-map allocations.
        if len(args) != 3 or kwargs:
            return original(*args, **kwargs)
        image, template, method = args
        if not (
            isinstance(image, np.ndarray) and isinstance(template, np.ndarray)
            and image.ndim in (2, 3) and template.ndim == image.ndim
            and image.dtype == template.dtype and image.dtype in (np.uint8, np.float32)
            and isinstance(method, int)
        ):
            return original(*args, **kwargs)
        height = image.shape[0] - template.shape[0] + 1
        width = image.shape[1] - template.shape[1] + 1
        if min(height, width) <= 0 or height * width * 4 > 512 * 1024:
            self.stats["match_bypassed_map"] += 1
            return original(*args, **kwargs)
        key = ("match", method, fingerprint(image), fingerprint(template))
        cached = self._get(key)
        if cached is not None:
            self.stats["match_hits"] += 1
            if not self.verify:
                return cached.copy()
        start = perf_counter()
        result = original(*args, **kwargs)
        self.stats["match_compute_seconds"] += perf_counter() - start
        self.stats["match_computations"] += 1
        if cached is not None:
            assert fingerprint(result) == fingerprint(cached), "exact match replay diverged"
            self.stats["match_verified"] += 1
        elif isinstance(result, np.ndarray) and np.isfinite(result).all():
            self._put(key, result.copy(), result.nbytes)
        return result

    def ocr(self, original, engine, image, *args, **kwargs):
        self.stats["ocr_calls"] += 1
        if args or not isinstance(image, np.ndarray) or image.dtype != np.uint8:
            return original(engine, image, *args, **kwargs)
        if not all(
            name in {"use_det", "use_cls", "use_rec"}
            and (value is None or isinstance(value, bool))
            for name, value in kwargs.items()
        ):
            return original(engine, image, *args, **kwargs)
        # Never share across engine profiles or instances, even if inputs agree.
        self.engines[id(engine)] = engine
        pixels = fingerprint(image)
        key = ("ocr", id(engine), pixels, tuple(sorted(kwargs.items())))
        cached = self._get(key)
        if cached is not None:
            self.stats["ocr_hits"] += 1
            if not self.verify:
                return deepcopy(cached)
        start = perf_counter()
        result = original(engine, image, *args, **kwargs)
        self.stats["ocr_compute_seconds"] += perf_counter() - start
        self.stats["ocr_computations"] += 1
        # Empty observations and errors can be transient; never memoize them.
        # Elapsed metadata is not an evidence field in these business replays.
        positive = (
            isinstance(result, tuple) and len(result) == 2
            and isinstance(result[0], list) and bool(result[0])
            and fingerprint(image) == pixels
        )
        if cached is not None:
            assert positive, "OCR replay changed a positive observation"
            assert pickle.dumps(result[0], protocol=5) == pickle.dumps(cached[0], protocol=5), (
                "exact OCR replay diverged"
            )
            self.stats["ocr_verified"] += 1
        elif positive:
            size = len(pickle.dumps(result, protocol=5))
            self._put(key, deepcopy(result), size)
        return result

    def install(self, patch):
        original_match = cv2.matchTemplate

        def match(*args, **kwargs):
            return self.match(original_match, *args, **kwargs)

        patch.setattr(cv2, "matchTemplate", match)
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError:
            return
        original_ocr = RapidOCR.__call__

        def ocr(engine, image, *args, **kwargs):
            return self.ocr(original_ocr, engine, image, *args, **kwargs)

        patch.setattr(RapidOCR, "__call__", ocr)
