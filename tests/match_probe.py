"""Opt-in owner-scoped timings for real replay matching; never reuse results."""
from collections import Counter
from dataclasses import dataclass
from functools import wraps
from threading import get_ident
from time import perf_counter_ns

import cv2
import numpy as np

from auto_game_unified.core import matcher
from auto_game_unified.tests.replay_vision_cache import fingerprint


OWNERS = (
    "best_match", "_strict_scan_response", "find_all_templates",
    "scan_competing_templates", "scan_repeated_templates",
    "scan_repeated_text_templates", "measure_template_score",
    "find_best_template", "best_match_with_fallback", "locate_with_fallback",
)
STAGES = ("_template_search", "_prepare", "_match_key")


@dataclass
class Span:
    name: str
    owner: str
    child_ns: int = 0
    probe_ns: int = 0
    key_calls: int = 0
    match_calls: int = 0


class MatchProbe:
    """Measure one replay on its invoking thread without modifying image results."""

    def __init__(self, *, content=False, max_keys=4096):
        if max_keys < 1:
            raise ValueError("Invalid probe key capacity")
        self.content = content
        self.max_keys = max_keys
        self.thread = get_ident()
        self.stack: list[Span] = []
        self.counts = Counter()
        self.timings = Counter()
        self.exact = set()
        self.content_ns = 0

    def _owner(self, name):
        if name in OWNERS:
            return name
        return self.stack[-1].owner if self.stack else "unattributed"

    def _content_key(self, args, kwargs):
        if (len(args) != 3 or kwargs or type(args[0]) is not np.ndarray
                or type(args[1]) is not np.ndarray or type(args[2]) is not int):
            self.counts["content_unsupported"] += 1
            return None
        return args[2], fingerprint(args[0]), fingerprint(args[1])

    def wrap(self, name, original):
        @wraps(original)
        def wrapped(*args, **kwargs):
            if get_ident() != self.thread:
                return original(*args, **kwargs)
            span = Span(name, self._owner(name))
            start = perf_counter_ns()
            self.stack.append(span)
            label = f"{span.owner}/{name}"
            self.counts[f"{label}/calls"] += 1
            enabled = matcher.MATCH_CACHE_ENABLED if name == "best_match" else False
            if name == "_match_key":
                for image in args[:2]:
                    if type(image) is np.ndarray:
                        self.counts["hash_input_bytes"] += image.nbytes
                        if not image.flags.c_contiguous:
                            self.counts["hash_noncontiguous_input_bytes"] += image.nbytes
            key = None
            if name == "matchTemplate" and self.content:
                probe_start = perf_counter_ns()
                try:
                    key = self._content_key(args, kwargs)
                finally:
                    span.probe_ns += perf_counter_ns() - probe_start
                    self.content_ns += span.probe_ns
            call_start = perf_counter_ns()
            success = False
            try:
                result = original(*args, **kwargs)
                success = True
                return result
            finally:
                call_ns = perf_counter_ns() - call_start
                if name == "best_match":
                    if not success:
                        category = "error"
                    elif enabled and span.key_calls == 1 and span.match_calls == 0:
                        category = "hit"
                    elif span.match_calls == 1:
                        category = "miss" if enabled and span.key_calls == 1 else (
                            "disabled" if not enabled and span.key_calls == 0 else "unclassified"
                        )
                    else:
                        category = "unclassified"
                    self.counts[f"best_match/{category}"] += 1
                if name == "matchTemplate" and key is not None and success:
                    if key in self.exact:
                        self.counts["content_repeat_calls"] += 1
                        self.timings["content_repeat_observed_ns"] += call_ns
                    elif len(self.exact) < self.max_keys:
                        self.exact.add(key)
                        self.counts["content_first_calls"] += 1
                    else:
                        self.counts["content_untracked_capacity"] += 1
                self.timings[f"{label}/exclusive_ns"] += max(0, call_ns - span.child_ns)
                self.timings[f"{label}/inclusive_ns"] += max(0, call_ns - span.probe_ns)
                if not success:
                    self.counts[f"{label}/errors"] += 1
                self.stack.pop()
                if self.stack:
                    parent = self.stack[-1]
                    parent.child_ns += perf_counter_ns() - start
                    parent.probe_ns += span.probe_ns
                    parent.key_calls += span.key_calls + (name == "_match_key")
                    parent.match_calls += span.match_calls + (name == "matchTemplate")
        return wrapped

    def install(self, patch):
        for name in (*OWNERS, *STAGES):
            patch.setattr(matcher, name, self.wrap(name, getattr(matcher, name)))
        for name in ("matchTemplate", "resize", "cvtColor", "GaussianBlur", "minMaxLoc"):
            patch.setattr(cv2, name, self.wrap(name, getattr(cv2, name)))

    def report(self):
        return {
            "counts": dict(self.counts),
            "timings_ns": dict(self.timings),
            "content_probe_ns": self.content_ns,
            "content_enabled": self.content,
            "content_keys": len(self.exact),
            "content_capacity": self.max_keys,
        }
