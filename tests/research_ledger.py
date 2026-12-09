"""Record exact executed pytest node/phase outcomes, including subtests.

No test selection, monkeypatching or result reuse. Each worker owns its own
ledger; the launcher compares the complete multiset to the serial baseline.
"""
import json
import os
from pathlib import Path

import pytest


_LEDGER = None
_COLLECTED = None
_ENV_PATH = None


def pytest_configure(config):
    global _LEDGER, _COLLECTED, _ENV_PATH
    path = os.environ.pop("EPIC7_RESEARCH_LEDGER", None)
    if path is None:
        raise pytest.UsageError("Research ledger needs its own output path")
    root = Path(path)
    _LEDGER = (root / "reports.jsonl").open("w", encoding="utf-8")
    _COLLECTED = root / "collected.json"
    _ENV_PATH = root / "threads.json"


def pytest_collection_finish(session):
    _COLLECTED.write_text(
        json.dumps(sorted(item.nodeid.replace("\\", "/") for item in session.items)),
        encoding="utf-8",
    )


def pytest_sessionstart(session):
    import cv2
    import psutil

    from auto_game_unified.core import matcher
    from auto_game_unified.tests.fixture_images import fixture_image_cache

    # This hook runs after conftest configuration. The launcher supplies the
    # expected values and the actual process records them independently.
    data = {
        "pid": os.getpid(),
        "opencv_threads": cv2.getNumThreads(),
        "logical_cpus": psutil.cpu_count(),
        "physical_cpus": psutil.cpu_count(logical=False),
        "affinity": len(psutil.Process().cpu_affinity()),
        "available_bytes": psutil.virtual_memory().available,
        "total_bytes": psutil.virtual_memory().total,
        "fixture_cache_bytes": fixture_image_cache.budget_bytes,
        "match_cache": matcher.MATCH_CACHE_ENABLED,
        "match_cache_size": matcher.MATCH_CACHE_SIZE,
        "trim": os.environ.get("EPIC7_TEST_TRIM_WS", "1"),
        "omp": os.environ.get("OMP_NUM_THREADS"),
        "blas": os.environ.get("OPENBLAS_NUM_THREADS"),
    }
    _ENV_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def pytest_runtest_logreport(report):
    # pytest subtests reports are emitted on this hook as well. Record the
    # actual class/context, not just a terminal count. Never serialize a
    # failure traceback or arbitrary locals into a persistent data ledger.
    context = getattr(report, "context", None)
    context_data = None
    if context is not None:
        if hasattr(context, "to_json"):
            context_data = context.to_json()
        else:
            context_data = str(context)
    reason = ""
    if report.skipped:
        if isinstance(report.longrepr, tuple):
            reason = str(report.longrepr[-1])
        else:
            reason = str(report.longrepr)
    row = {
        "node": report.nodeid.replace("\\", "/"),
        "phase": report.when,
        "outcome": report.outcome,
        "type": type(report).__name__,
        "context": context_data,
        "skip": reason,
        "xfail": getattr(report, "wasxfail", None),
    }
    _LEDGER.write(json.dumps(row, ensure_ascii=False, sort_keys=True, default=str) + "\n")


def pytest_unconfigure(config):
    global _LEDGER
    if _LEDGER is not None:
        _LEDGER.close()
        _LEDGER = None
