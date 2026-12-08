"""Opt-in, bounded exact recognition replay for orchestration experiments.

The real visual implementation stays authoritative. This cache is not used by
production, dedicated vision tests, fault injection, or normal full regression.
"""
from __future__ import annotations

from collections import Counter, OrderedDict
from copy import deepcopy
import hashlib
import math
import pickle
import sys
from threading import get_ident
from time import perf_counter

import cv2
import numpy as np

from auto_game_unified.core import matcher, vision_session
from auto_game_unified.core.visual_evidence import EvidenceTruth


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

    def prepare(self, original, image, mode):
        """Reuse only bounded, standard input pixels after geometry preparation."""
        self.stats["prepare_calls"] += 1
        if not (
            type(image) is np.ndarray and image.dtype == np.uint8
            and image.ndim in (2, 3) and image.size
            and (image.ndim == 2 or image.shape[2] == 3)
            and image.flags.c_contiguous and image.nbytes <= 256 * 1024
            and mode in (matcher.MATCH_MODE_SMOOTH, matcher.MATCH_MODE_WHITE_MASK)
        ):
            self.stats["prepare_bypassed"] += 1
            return original(image, mode)
        start = perf_counter()
        # Keep raw, resized, and masked inputs distinct. The current matcher
        # calls white_mask with its declared default threshold.
        key = ("prepare", mode, matcher.SMOOTH_SIGMA,
               matcher.white_mask.__defaults__, fingerprint(image))
        cached = self._get(key)
        self.stats["prepare_key_seconds"] += perf_counter() - start
        if cached is not None:
            self.stats["prepare_hits"] += 1
            if not self.verify:
                start = perf_counter()
                result = cached.copy()
                self.stats["prepare_copy_seconds"] += perf_counter() - start
                return result
        else:
            self.stats["prepare_misses"] += 1
        start = perf_counter()
        result = original(image, mode)
        self.stats["prepare_compute_seconds"] += perf_counter() - start
        self.stats["prepare_computations"] += 1
        if cached is not None:
            assert (type(result) is np.ndarray and result.dtype == cached.dtype
                    and np.array_equal(result, cached)), "exact prepare replay diverged"
            self.stats["prepare_verified"] += 1
        elif type(result) is np.ndarray and result.dtype == np.uint8:
            start = perf_counter()
            self._put(key, result.copy(), result.nbytes)
            self.stats["prepare_copy_seconds"] += perf_counter() - start
        return result

    def best_before_prepare(self, original, search, template, *, mode=matcher.MATCH_MODE_RAW):
        """Exact replay of nonraw best_match results before repeated preparation."""
        self.stats["early_calls"] += 1
        if not (
            mode in (matcher.MATCH_MODE_SMOOTH, matcher.MATCH_MODE_WHITE_MASK)
            and matcher.MATCH_CACHE_ENABLED
            and all(type(image) is np.ndarray and image.dtype == np.uint8
                    and image.ndim in (2, 3) and image.size
                    and (image.ndim == 2 or image.shape[2] == 3)
                    and image.nbytes <= 2 * 1024**2
                    for image in (search, template))
            and search.ndim == template.ndim
            and all(a >= b for a, b in zip(search.shape[:2], template.shape[:2], strict=True))
        ):
            self.stats["early_bypassed"] += 1
            return original(search, template, mode=mode)
        started = perf_counter()
        key = ("early-best", mode, matcher.SMOOTH_SIGMA, matcher.white_mask.__defaults__,
               search.strides, template.strides, fingerprint(search), fingerprint(template))
        cached = self._get(key)
        self.stats["early_key_seconds"] += perf_counter() - started
        if cached is not None:
            self.stats["early_hits"] += 1
            if not self.verify:
                return cached
        else:
            self.stats["early_misses"] += 1
        started = perf_counter()
        result = original(search, template, mode=mode)
        self.stats["early_compute_seconds"] += perf_counter() - started
        self.stats["early_computations"] += 1
        if cached is not None:
            assert cached == result, "early best_match replay diverged"
            self.stats["early_verified"] += 1
        elif (type(result) is tuple and len(result) == 2 and type(result[0]) is float
              and math.isfinite(result[0]) and type(result[1]) is tuple
              and len(result[1]) == 2 and all(type(x) is int for x in result[1])):
            # The entry count also bounds keys and tuple overhead.
            self._put(key, result, 64)
        return result

    def resize_template(self, original, image, size, *, interpolation):
        """Reuse exact small template resampling, retaining all candidate sizes."""
        self.stats["resize_calls"] += 1
        if not (
            type(image) is np.ndarray and image.dtype == np.uint8
            and image.ndim in (2, 3) and image.size
            and (image.ndim == 2 or image.shape[2] == 3)
            and image.flags.c_contiguous and image.nbytes <= 256 * 1024
            and type(size) is tuple and len(size) == 2
            and all(type(n) is int and n > 0 for n in size)
            and size[0] * size[1] * (1 if image.ndim == 2 else image.shape[2]) <= 256 * 1024
            and interpolation in (cv2.INTER_AREA, cv2.INTER_CUBIC)
        ):
            self.stats["resize_bypassed"] += 1
            return original(image, size, interpolation=interpolation)
        started = perf_counter()
        key = ("resize-template", size, interpolation, fingerprint(image))
        cached = self._get(key)
        self.stats["resize_key_seconds"] += perf_counter() - started
        if cached is not None:
            self.stats["resize_hits"] += 1
            if not self.verify:
                started = perf_counter()
                result = cached.copy()
                self.stats["resize_copy_seconds"] += perf_counter() - started
                return result
        else:
            self.stats["resize_misses"] += 1
        started = perf_counter()
        result = original(image, size, interpolation=interpolation)
        self.stats["resize_compute_seconds"] += perf_counter() - started
        self.stats["resize_computations"] += 1
        if cached is not None:
            assert (type(result) is np.ndarray and result.dtype == cached.dtype
                    and np.array_equal(result, cached)), "exact template resize diverged"
            self.stats["resize_verified"] += 1
        elif type(result) is np.ndarray and result.dtype == np.uint8:
            started = perf_counter()
            self._put(key, result.copy(), result.nbytes)
            self.stats["resize_copy_seconds"] += perf_counter() - started
        return result

    def decode_template(self, original, data, flags):
        """Reuse decoded BGR bytes, not file identity or a previous file read."""
        self.stats["decode_calls"] += 1
        if not (
            type(data) is np.ndarray and data.dtype == np.uint8
            and data.ndim == 1 and 0 < data.nbytes <= 1024**2
            and data.flags.c_contiguous and flags == cv2.IMREAD_COLOR
        ):
            self.stats["decode_bypassed"] += 1
            return original(data, flags)
        started = perf_counter()
        key = ("decode-template", flags, fingerprint(data))
        cached = self._get(key)
        self.stats["decode_key_seconds"] += perf_counter() - started
        if cached is not None:
            self.stats["decode_hits"] += 1
            if not self.verify:
                started = perf_counter()
                result = cached.copy()
                self.stats["decode_copy_seconds"] += perf_counter() - started
                return result
        else:
            self.stats["decode_misses"] += 1
        started = perf_counter()
        result = original(data, flags)
        self.stats["decode_compute_seconds"] += perf_counter() - started
        self.stats["decode_computations"] += 1
        if cached is not None:
            assert (type(result) is np.ndarray and result.dtype == cached.dtype
                    and np.array_equal(result, cached)), "exact template decode diverged"
            self.stats["decode_verified"] += 1
        elif (type(result) is np.ndarray and result.dtype == np.uint8
              and result.ndim == 3 and result.shape[2] == 3
              and 0 < result.nbytes <= 512 * 1024):
            started = perf_counter()
            self._put(key, result.copy(), result.nbytes)
            self.stats["decode_copy_seconds"] += perf_counter() - started
        return result

    def install_template_decode(self, patch):
        original = cv2.imdecode
        owner = matcher.load_template.__code__
        thread = get_ident()

        def decode(*args, **kwargs):
            if get_ident() == thread and len(args) == 2 and not kwargs:
                # Inspect only at the decode boundary; direct-import aliases of
                # load_template have the same code object. Never retain frames.
                frame = sys._getframe(1)
                try:
                    while frame is not None:
                        if frame.f_code is owner:
                            return self.decode_template(original, *args)
                        frame = frame.f_back
                finally:
                    del frame
            return original(*args, **kwargs)

        patch.setattr(cv2, "imdecode", decode)

    def install_early_best(self, patch):
        original = matcher.best_match

        def best(search, template, *, mode=matcher.MATCH_MODE_RAW):
            return self.best_before_prepare(original, search, template, mode=mode)

        patch.setattr(matcher, "best_match", best)

    def install_resize(self, patch):
        original_search = matcher._template_search
        original_resize = cv2.resize
        thread = get_ident()
        depth = 0

        def search(*args, **kwargs):
            nonlocal depth
            if get_ident() != thread:
                return original_search(*args, **kwargs)
            depth += 1
            try:
                return original_search(*args, **kwargs)
            finally:
                depth -= 1

        def resize(*args, **kwargs):
            if (get_ident() == thread and depth and len(args) == 2
                    and set(kwargs) == {"interpolation"}):
                return self.resize_template(original_resize, *args, **kwargs)
            return original_resize(*args, **kwargs)

        patch.setattr(matcher, "_template_search", search)
        patch.setattr(cv2, "resize", resize)

    def install_prepare(self, patch):
        original = matcher._prepare

        def prepare(image, mode):
            return self.prepare(original, image, mode)

        patch.setattr(matcher, "_prepare", prepare)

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


class StrictResultCache:
    """Scoped experiment for immutable strict single-target scan results."""

    def __init__(self, *, verify: bool, max_entries: int = 4096):
        if max_entries < 1:
            raise ValueError("Invalid strict result cache capacity")
        self.verify = verify
        self.max_entries = max_entries
        self.entries = OrderedDict()
        self.stats = Counter()

    def scan(self, original, screen, template, threshold, region=None,
             reference_size=None, *, mode=matcher.MATCH_MODE_RAW, template_scale=1.0):
        self.stats["strict_calls"] += 1
        options = dict(region=region, reference_size=reference_size,
                       mode=mode, template_scale=template_scale)
        # Only standard byte arrays and native geometry. Preserve all other
        # validation and resampling paths in the original implementation.
        if not (
            type(screen) is np.ndarray and type(template) is np.ndarray
            and screen.ndim == template.ndim and screen.ndim in (2, 3)
            and screen.dtype == template.dtype == np.uint8
            and screen.size and template.size
            and (screen.ndim == 2 or screen.shape[2] == template.shape[2] == 3)
            and (reference_size is None or reference_size == (screen.shape[1], screen.shape[0]))
            and isinstance(threshold, (int, float)) and math.isfinite(threshold)
            and -1 <= threshold <= 1
            and isinstance(template_scale, (int, float))
            and math.isfinite(template_scale) and template_scale > 0
            and mode in matcher.MATCH_MODES
            and (region is None or (
                isinstance(region, tuple) and len(region) == 4
                and all(type(x) is int for x in region)
                and min(region[:2]) >= 0 and min(region[2:]) > 0
            ))
        ):
            self.stats["strict_bypassed"] += 1
            return original(screen, template, threshold, **options)
        start = perf_counter()
        search = screen
        if region is not None:
            x, y, w, h = region
            search = screen[y:y + h, x:x + w]
        key = (screen.shape, region, reference_size, mode, template_scale, threshold,
               fingerprint(search), fingerprint(template))
        cached = self.entries.get(key)
        self.stats["strict_key_seconds"] += perf_counter() - start
        if cached is not None:
            self.entries.move_to_end(key)
            self.stats["strict_hits"] += 1
            if not self.verify:
                return cached
        else:
            self.stats["strict_misses"] += 1
        start = perf_counter()
        result = original(screen, template, threshold, **options)
        self.stats["strict_compute_seconds"] += perf_counter() - start
        self.stats["strict_computations"] += 1
        if cached is not None:
            assert result == cached, "strict result replay diverged"
            self.stats["strict_verified"] += 1
        elif (
            type(result) is matcher.CandidateScan and result.best is not None
            and result.rejection in (None, "multiple_peaks")
            and math.isfinite(result.best.score)
            and (result.alternative is None or math.isfinite(result.alternative.score))
        ):
            self.entries[key] = result
            if len(self.entries) > self.max_entries:
                self.entries.popitem(last=False)
                self.stats["strict_evictions"] += 1
            self.stats["strict_peak_entries"] = max(
                self.stats["strict_peak_entries"], len(self.entries))
        return result

    def install(self, patch):
        original = matcher.scan_unique_template

        def scan(*args, **kwargs):
            return self.scan(original, *args, **kwargs)

        patch.setattr(matcher, "scan_unique_template", scan)



class NativeObservationCache:
    """Cross-case experiment at the complete native atom observation boundary.

    Only the explicitly selected business replays install this wrapper. Keep
    no images, actions, mutable state, or unknown observations across cases.
    """

    def __init__(self, *, verify: bool, max_entries: int = 8192):
        if not 1 <= max_entries <= 8192:
            raise ValueError("Invalid native observation capacity")
        self.verify = verify
        self.max_entries = max_entries
        self.entries = OrderedDict()
        self.stats = Counter()
        self.case = 0
        self.thread = get_ident()

    def begin_case(self):
        self.case += 1

    def read(self, original, session, screen, anchor, *, cardinality="single",
             text_fallback=False):
        options = dict(cardinality=cardinality, text_fallback=text_fallback)
        self.stats["atom_calls"] += 1
        if not (
            get_ident() == self.thread
            and type(session) is vision_session.VisionSession
            and type(anchor) is vision_session.Anchor
            and type(screen) is np.ndarray and screen.dtype == np.uint8
            and screen.ndim == 3 and screen.shape[2] == 3 and screen.size
            and anchor.reference_size == (screen.shape[1], screen.shape[0])
            and type(anchor.template) is np.ndarray and anchor.template.dtype == np.uint8
            and anchor.template.ndim == 3 and anchor.template.shape[2] == 3
            and 0 < anchor.template.nbytes <= 256 * 1024
            and type(anchor.region) is tuple and len(anchor.region) == 4
            and all(type(n) is int for n in anchor.region)
            and type(text_fallback) is bool and cardinality in ("single", "repeated")
            and anchor.mode in matcher.MATCH_MODES
            and math.isfinite(anchor.threshold) and -1 <= anchor.threshold <= 1
        ):
            self.stats["atom_bypassed"] += 1
            return original(session, screen, anchor, **options)
        x, y, w, h = anchor.region
        roi = screen[y:y + h, x:x + w]
        if not (min(x, y) >= 0 and min(w, h) > 0 and roi.size
                and roi.nbytes <= 2 * 1024**2):
            self.stats["atom_bypassed"] += 1
            return original(session, screen, anchor, **options)
        started = perf_counter()
        key = (
            screen.shape, roi.strides, anchor.template.strides,
            anchor.region, anchor.reference_size, anchor.threshold, anchor.mode,
            cardinality, text_fallback, session.candidate_tolerance,
            matcher.active_backend(), matcher.TEXT_FALLBACK_NEAR_MISS,
            tuple(matcher.TEXT_FALLBACK_SCALES), matcher.SMOOTH_SIGMA,
            matcher.white_mask.__defaults__, cv2.getNumThreads(), cv2.useOptimized(),
            fingerprint(roi), fingerprint(anchor.template),
        )
        entry = self.entries.get(key)
        self.stats["atom_key_seconds"] += perf_counter() - started
        if entry is not None:
            cached, first_case = entry
            self.entries.move_to_end(key)
            self.stats["atom_hits"] += 1
            if first_case != self.case:
                self.stats["atom_cross_case_hits"] += 1
            if not self.verify:
                return cached
        else:
            self.stats["atom_misses"] += 1
        started = perf_counter()
        result = original(session, screen, anchor, **options)
        elapsed = perf_counter() - started
        self.stats["atom_compute_seconds"] += elapsed
        self.stats["atom_computations"] += 1
        if entry is not None:
            assert result == cached, "native atom replay diverged"
            self.stats["atom_verified"] += 1
            self.stats["atom_repeat_compute_seconds"] += elapsed
        elif (
            type(result) is vision_session.NativeAtomReading
            and result.truth in (EvidenceTruth.PRESENT, EvidenceTruth.ABSENT)
            and result.attempt.rejection is None
            and result.attempt.match is not None
            and math.isfinite(result.attempt.match.score)
        ):
            self.entries[key] = (result, self.case)
            if len(self.entries) > self.max_entries:
                self.entries.popitem(last=False)
                self.stats["atom_evictions"] += 1
            self.stats["atom_peak_entries"] = max(
                self.stats["atom_peak_entries"], len(self.entries))
        else:
            self.stats["atom_unretained"] += 1
        return result

    def install(self, patch):
        original = vision_session.VisionSession.read_native_atom

        def read(session, screen, anchor, **kwargs):
            return self.read(original, session, screen, anchor, **kwargs)

        patch.setattr(vision_session.VisionSession, "read_native_atom", read)
