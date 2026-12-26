"""#129 research-only pytest plugin; no business predicates or assertions changed."""
from __future__ import annotations
import collections
import hashlib
import json
import os
import sys
import time
import weakref
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort
import psutil
import pytest

MODE = os.environ.get("ARKY129_MODE", "baseline")
OUTPUT = Path(os.environ["ARKY129_OUTPUT"])
OUTPUT.mkdir(parents=True, exist_ok=True)
STREAM = (OUTPUT / "nodes.jsonl").open("w", encoding="utf-8")
PROCESS = psutil.Process()
START = time.perf_counter()
CACHE = collections.OrderedDict()
STATS = collections.defaultdict(collections.Counter)
NATIVE_CV = cv2.matchTemplate
NATIVE_ORT = ort.InferenceSession.run
SESSIONS = weakref.WeakKeyDictionary()
LIMIT = 16 * 1024**2
MAX_ITEM = 2 * 1024**2
RETAINED = 0
MODULES = (
    "auto_game_unified.tests.test_shared_pc_business_replay",
    "auto_game_unified.tests.test_shared_pc_remaining_routes",
)

def frame_caches():
    return [getattr(sys.modules[n], "_FRAME_CACHE") for n in MODULES
            if n in sys.modules and hasattr(sys.modules[n], "_FRAME_CACHE")]

def retained_frame_pixels():
    return sum(x.nbytes for c in frame_caches() for x in c.values())

def log(row):
    STREAM.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    STREAM.flush()

def memory():
    m = PROCESS.memory_info()
    return {"rss": m.rss, "peak_wset": getattr(m, "peak_wset", None),
            "peak_commit": getattr(m, "peak_pagefile", None),
            "private": getattr(m, "private", None)}

def pytest_runtest_logreport(report):
    log({"nodeid": report.nodeid, "phase": report.when,
         "duration": report.duration, "outcome": report.outcome,
         "report_type": type(report).__name__,
         "reason": str(report.longrepr) if report.outcome != "passed" else None,
         "frame_bytes": retained_frame_pixels(), **memory()})

def digest_array(h, a):
    if type(a) is not np.ndarray or a.dtype.kind not in "biuf" or not a.size:
        return False
    h.update(repr((a.shape, a.dtype.str, a.strides)).encode("ascii"))
    h.update(np.ascontiguousarray(a).data)
    return True

def copy_output(v):
    return v.copy() if isinstance(v, np.ndarray) else [x.copy() for x in v]

def exact_equal(a, b):
    if isinstance(a, np.ndarray):
        return (isinstance(b, np.ndarray) and a.dtype == b.dtype and
                a.shape == b.shape and a.tobytes() == b.tobytes())
    return len(a) == len(b) and all(exact_equal(x, y) for x, y in zip(a, b))

def compute(kind, key, perform):
    global RETAINED
    s = STATS[kind]
    s["eligible"] += 1
    start = time.perf_counter()
    if key in CACHE:
        s["hits"] += 1
        v, n = CACHE.pop(key)
        CACHE[key] = (v, n)
        if MODE == "verify":
            actual = perform()
            assert exact_equal(actual, v), f"{kind}: fresh output differs"
            s["verified"] += 1
        out = copy_output(v)
        s["reuse_seconds"] += time.perf_counter() - start
        return out
    s["misses"] += 1
    v = perform()
    s["native_seconds"] += time.perf_counter() - start
    if isinstance(v, np.ndarray):
        n = v.nbytes
    elif isinstance(v, list) and all(type(x) is np.ndarray for x in v):
        n = sum(x.nbytes for x in v)
    else:
        return v
    if 0 < n <= MAX_ITEM:
        while RETAINED + n > LIMIT and CACHE:
            _, (_, removed) = CACHE.popitem(last=False)
            RETAINED -= removed
            s["evictions"] += 1
        CACHE[key] = (copy_output(v), n)
        RETAINED += n
        s["peak_bytes"] = max(s["peak_bytes"], RETAINED)
    return v

def cv_match(img, templ, method, *args, **kwargs):
    s = STATS["cv_match"]
    s["calls"] += 1
    if (args or kwargs or type(method) is not int or type(img) is not np.ndarray
            or type(templ) is not np.ndarray or img.ndim < 2 or templ.ndim < 2
            or max(0, img.shape[0] - templ.shape[0] + 1) *
            max(0, img.shape[1] - templ.shape[1] + 1) * 4 > MAX_ITEM):
        return NATIVE_CV(img, templ, method, *args, **kwargs)
    start = time.perf_counter()
    h = hashlib.sha256(repr(("cv", method, cv2.getNumThreads(),
                            cv2.useOptimized(), cv2.ocl.useOpenCL())).encode("ascii"))
    if not digest_array(h, img) or not digest_array(h, templ):
        return NATIVE_CV(img, templ, method)
    s["hash_seconds"] += time.perf_counter() - start
    return compute("cv_match", h.digest(), lambda: NATIVE_CV(img, templ, method))

def onnx_run(self, output_names, input_feed, run_options=None):
    s = STATS["onnx"]
    s["calls"] += 1
    if (run_options is not None or self.get_providers() != ["CPUExecutionProvider"]
            or not isinstance(input_feed, dict)):
        return NATIVE_ORT(self, output_names, input_feed, run_options)
    start = time.perf_counter()
    # Keep the session identity strongly alive during at most this research session.
    if self not in SESSIONS:
        SESSIONS[self] = len(STATS["session_ids"]) + 1
        STATS["session_ids"][str(SESSIONS[self])] = 1
    h = hashlib.sha256(repr(("onnx", SESSIONS[self], output_names)).encode("utf-8"))
    for k, v in sorted(input_feed.items()):
        h.update(k.encode("utf-8") + b"\0")
        if not digest_array(h, v):
            return NATIVE_ORT(self, output_names, input_feed, run_options)
    s["hash_seconds"] += time.perf_counter() - start
    return compute("onnx", h.digest(),
                   lambda: NATIVE_ORT(self, output_names, input_feed, run_options))

@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_protocol(item):
    if MODE == "scope":
        for c in frame_caches():
            c.clear()
    yield
    if MODE == "scope":
        for c in frame_caches():
            c.clear()
    log({"nodeid": item.nodeid, "phase": "post_protocol", "frame_bytes": retained_frame_pixels(),
         **memory()})

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    if MODE not in ("exact", "verify") or not (
            "test_default_raw_cutover_gate.py" in item.nodeid or
            "test_shared_pc_business_replay.py" in item.nodeid):
        yield
        return
    cv_orig, ort_orig = cv2.matchTemplate, ort.InferenceSession.run
    try:
        cv2.matchTemplate = cv_match
        ort.InferenceSession.run = onnx_run
        yield
    finally:
        cv2.matchTemplate, ort.InferenceSession.run = cv_orig, ort_orig

def pytest_sessionfinish(session, exitstatus):
    t = PROCESS.cpu_times()
    result = {"mode": MODE, "wall_seconds": time.perf_counter() - START,
              "exitstatus": int(exitstatus), "collected": session.testscollected,
              "failed": session.testsfailed, "cpu_seconds": t.user + t.system,
              "frame_bytes": retained_frame_pixels(), "statistics": STATS,
              "cache_retained_bytes": RETAINED, **memory()}
    STREAM.close()
    (OUTPUT / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("ARKY129 SUMMARY", json.dumps(result))
