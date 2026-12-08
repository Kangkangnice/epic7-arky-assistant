"""Read-only probe for shared historical replay nodes; no changes to checked-out code."""
from collections import Counter, defaultdict
from functools import wraps
import json
import os
from pathlib import Path
from time import perf_counter
import sys

import cv2
import pytest

ROWS = {}
ACTIVE = None
PATCH = pytest.MonkeyPatch()
SELECTED = ()
ENVIRONMENT = {}


def instrument(owner, attr, group):
    original = getattr(owner, attr)

    @wraps(original)
    def measured(*args, **kwargs):
        row = ACTIVE
        if row is None:
            return original(*args, **kwargs)
        key = group
        if group == "matchTemplate":
            # Distinguish native calls that bypass the old scalar result cache.
            caller = sys._getframe(1).f_code.co_name
            key += ":" + caller
        start = perf_counter()
        try:
            return original(*args, **kwargs)
        finally:
            row["counts"][key] += 1
            row["seconds"][key] += perf_counter() - start

    PATCH.setattr(owner, attr, measured)


def pytest_sessionstart(session):
    from auto_game_unified.core import matcher
    from auto_game_unified.tests.fixture_images import fixture_image_cache
    from rapidocr_onnxruntime import RapidOCR, utils

    # Normalize the fixture budget and native-thread options explicitly.
    # Early versions hard-code 32 MiB, later versions default to 128 MiB.
    if fixture_image_cache.budget_bytes != 32 * 1024**2:
        raise RuntimeError("Unexpected fixture cache budget")
    cv2.setNumThreads(1)
    original = utils.SessionOptions

    def options():
        value = original()
        value.intra_op_num_threads = 1
        value.inter_op_num_threads = 1
        return value

    PATCH.setattr(utils, "SessionOptions", options)
    ENVIRONMENT.update({
        "python": sys.version, "opencv": cv2.__version__,
        "opencv_threads": cv2.getNumThreads(),
        "fixture_cache_bytes": fixture_image_cache.budget_bytes,
        "match_cache": matcher.MATCH_CACHE_ENABLED,
        "match_cache_size": matcher.MATCH_CACHE_SIZE,
        "onnx_intra": 1, "onnx_inter": 1,
        "trim_env": os.environ.get("EPIC7_TEST_TRIM_WS"),
    })
    if not matcher.MATCH_CACHE_ENABLED or matcher.MATCH_CACHE_SIZE != 20000:
        raise RuntimeError("Unexpected ordinary match cache")
    for name in ("matchTemplate", "GaussianBlur", "resize", "imdecode"):
        instrument(cv2, name, name)
    instrument(RapidOCR, "__call__", "ocr")


def pytest_collection_finish(session):
    global SELECTED
    SELECTED = tuple(sorted(item.nodeid for item in session.items))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item, nextitem):
    global ACTIVE
    row = {"counts": Counter(), "seconds": defaultdict(float), "phases": {}}
    ROWS[item.nodeid] = row
    ACTIVE = row
    start = perf_counter()
    try:
        yield
    finally:
        row["wall_seconds"] = perf_counter() - start
        ACTIVE = None


def pytest_runtest_logreport(report):
    if report.nodeid in ROWS and report.when in ("setup", "call", "teardown"):
        ROWS[report.nodeid]["phases"][report.when] = {
            "outcome": report.outcome, "seconds": report.duration,
        }


def pytest_sessionfinish(session, exitstatus):
    PATCH.undo()
    payload = {
        "exit": int(exitstatus), "nodes": SELECTED,
        "environment": ENVIRONMENT, "rows": ROWS,
    }
    target = Path(os.environ["EPIC7_HISTORY_PROBE_OUTPUT"])
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
