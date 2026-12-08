"""Measure OCR repetition without replacing any inference or retaining images."""
from collections import Counter
import hashlib
import pickle
from threading import get_ident
from time import perf_counter_ns
import weakref

import numpy as np

from auto_game_unified.tests.replay_vision_cache import fingerprint


class OCRProbe:
    """Per-replay input and output fingerprints, scoped to one engine lifetime."""

    def __init__(self, *, content=False, max_keys=4096, max_engines=32):
        if min(max_keys, max_engines) < 1:
            raise ValueError("Invalid OCR probe capacity")
        self.content = content
        self.max_keys = max_keys
        self.max_engines = max_engines
        self.thread = get_ident()
        self.engines = {}
        self.next_engine = 0
        self.results = {}
        self.counts = Counter()
        self.timings = Counter()

    def _engine_token(self, engine):
        identity = id(engine)
        entry = self.engines.get(identity)
        if entry is not None and entry[0]() is engine:
            return entry[1]
        self.engines = {key: value for key, value in self.engines.items()
                        if value[0]() is not None}
        if len(self.engines) >= self.max_engines:
            return None
        try:
            reference = weakref.ref(engine)
        except TypeError:
            return None
        self.next_engine += 1
        self.engines[identity] = (reference, self.next_engine)
        return self.next_engine

    def _key(self, engine, image, args, kwargs):
        if (args or type(image) is not np.ndarray or image.dtype != np.uint8
                or image.ndim not in (2, 3) or not image.size
                or not all(name in {"use_det", "use_cls", "use_rec"}
                           and (value is None or type(value) is bool)
                           for name, value in kwargs.items())):
            return None
        token = self._engine_token(engine)
        if token is None:
            return None
        return token, fingerprint(image), tuple(sorted(kwargs.items()))

    def call(self, original, engine, image, *args, **kwargs):
        if get_ident() != self.thread:
            return original(engine, image, *args, **kwargs)
        self.counts["calls"] += 1
        key = None
        if self.content:
            started = perf_counter_ns()
            key = self._key(engine, image, args, kwargs)
            self.timings["input_probe_ns"] += perf_counter_ns() - started
        started = perf_counter_ns()
        try:
            result = original(engine, image, *args, **kwargs)
        except BaseException:
            self.counts["errors"] += 1
            raise
        finally:
            elapsed = perf_counter_ns() - started
            self.timings["inference_ns"] += elapsed
        self.counts["completed"] += 1
        if not self.content:
            return result
        if key is None:
            self.counts["unsupported"] += 1
            return result

        started = perf_counter_ns()
        try:
            if fingerprint(image) != key[1]:
                self.counts["mutated_input"] += 1
                return result
            if not (isinstance(result, tuple) and len(result) == 2
                    and isinstance(result[0], list) and result[0]):
                self.counts["empty_or_unsupported_output"] += 1
                return result
            # Timing metadata is deliberately excluded; retain only a digest
            # of the recognized payload (including coordinates and scores).
            try:
                digest = hashlib.sha256(pickle.dumps(result[0], protocol=5)).digest()
            except (pickle.PickleError, TypeError, ValueError):
                self.counts["unserializable_output"] += 1
                return result
            previous = self.results.get(key)
            if previous is not None:
                self.counts["repeat_positive"] += 1
                self.timings["repeat_positive_inference_ns"] += elapsed
                if previous == digest:
                    self.counts["repeat_equal"] += 1
                    self.timings["repeat_equal_inference_ns"] += elapsed
                else:
                    self.counts["repeat_divergent"] += 1
            elif len(self.results) < self.max_keys:
                self.results[key] = digest
                self.counts["first_positive"] += 1
            else:
                self.counts["untracked_capacity"] += 1
            return result
        finally:
            self.timings["output_probe_ns"] += perf_counter_ns() - started

    def install(self, patch):
        from rapidocr_onnxruntime import RapidOCR

        original = RapidOCR.__call__

        def ocr(engine, image, *args, **kwargs):
            return self.call(original, engine, image, *args, **kwargs)

        patch.setattr(RapidOCR, "__call__", ocr)

    def report(self):
        return {
            "counts": dict(self.counts),
            "timings_ns": dict(self.timings),
            "content_enabled": self.content,
            "retained_keys": len(self.results),
            "key_capacity": self.max_keys,
        }
