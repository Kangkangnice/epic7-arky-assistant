"""Explicit replay-only OCR experiment at the existing literal-reading boundary."""
from collections import Counter, OrderedDict
from hashlib import sha256
import math
from threading import get_ident
from time import perf_counter

import cv2
import numpy as np
import pytest

from auto_game_unified.core import vision_ocr
from auto_game_unified.games.epic7 import shared_text
from auto_game_unified.tests.prepared_keys import REPLAY_FILE, REPLAY_NAMES


REMAINING = frozenset({
    "test_story_default_resume_completion_receipt",
    "test_knights_donation_default_support_and_weekly_receipts",
    "test_moonlight_theater_default_no_ticket_cancel_and_closeout",
    "test_moonlight_theater_default_free_ticket_watch_and_reward_receipt",
    "test_labyrinth_stone_default_real_purchase_and_giveup_receipt",
    "test_side_story_default_exhausted_entry_terminal",
    "test_expedition_default_empty_posters_terminal",
    "test_arena_default_result_confirmation_receipt",
    "test_world_boss_default_two_battle_receipts",
    "test_tower_default_conquered_terminal",
    "test_hero_synthesis_default_verified_empty_scan",
})


def freeze(lines):
    """Only retain positive, finite, bounded literal measurements."""
    if type(lines) is not tuple or not 0 < len(lines) <= 16:
        return None
    result = []
    for row in lines:
        if type(row) is not tuple or len(row) != 3:
            return None
        text, score, center = row
        if not (type(text) is str and 0 < len(text) <= 64
                and type(score) is float and math.isfinite(score)
                and type(center) is np.ndarray and center.shape == (2,)
                and center.dtype == np.dtype(np.float64)
                and np.isfinite(center).all()):
            return None
        result.append((text, score.hex(), center.tobytes()))
    return tuple(result)


def thaw(rows):
    return tuple((text, float.fromhex(score), np.frombuffer(center, dtype=np.float64).copy())
                 for text, score, center in rows)


class LiteralCache:
    def __init__(self, *, verify, capacity=512):
        if not 1 <= capacity <= 1024:
            raise ValueError("Invalid literal cache capacity")
        self.verify = verify
        self.capacity = capacity
        self.entries = OrderedDict()
        self.engine = None
        self.stats = Counter()

    def clear(self):
        self.entries.clear()
        self.engine = None

    def read(self, original, engine, pixels, shape, scale=2.0):
        self.stats["calls"] += 1
        if not (engine is not None and type(pixels) is bytes
                and type(shape) is tuple and len(shape) == 3
                and all(type(n) is int and n > 0 for n in shape)
                and shape[2] == 3
                and 0 < len(pixels) == math.prod(shape) <= 2 * 1024**2
                and type(scale) in (int, float) and math.isfinite(scale) and scale > 0):
            self.stats["bypassed"] += 1
            return original(pixels, shape, scale)
        if self.engine is not engine:
            self.clear()
            self.engine = engine
        started = perf_counter()
        key = (shape, float(scale), cv2.getNumThreads(), cv2.useOptimized(),
               cv2.ocl.useOpenCL(), sha256(pixels).digest())
        prior = self.entries.get(key)
        self.stats["key_seconds"] += perf_counter() - started
        if prior is not None:
            self.stats["hits"] += 1
            self.entries.move_to_end(key)
            if not self.verify:
                return thaw(prior)
            # Verify against a new, real inference, not the existing 48-entry LRU.
            fresh = original.__wrapped__(pixels, shape, scale)
            assert freeze(fresh) == prior, "exact OCR literal result diverged"
            actual = original(pixels, shape, scale)
            assert freeze(actual) == prior, "existing literal LRU result diverged"
            self.stats["verified"] += 1
            return actual
        self.stats["misses"] += 1
        started = perf_counter()
        result = original(pixels, shape, scale)
        self.stats["miss_seconds"] += perf_counter() - started
        rows = freeze(result)
        if rows is not None:
            self.entries[key] = rows
            if len(self.entries) > self.capacity:
                self.entries.popitem(last=False)
            self.stats["peak_entries"] = max(self.stats["peak_entries"], len(self.entries))
        else:
            self.stats["unretained"] += 1
        return result


def pytest_addoption(parser):
    parser.addoption("--literal-reuse", choices=("off", "verify", "reuse"), default="off")


@pytest.fixture(scope="session")
def literal_screen_cache(request):
    import json

    cache = LiteralCache(verify=request.config.getoption("--literal-reuse") == "verify")
    yield cache
    print("[literal-reuse] " + json.dumps(dict(cache.stats)))


@pytest.fixture(autouse=True)
def _literal_replay_scope(request):
    mode = request.config.getoption("--literal-reuse")
    name = getattr(request.node, "originalname", None)
    file = request.node.path.name
    if mode == "off":
        yield
        return
    cache = request.getfixturevalue("literal_screen_cache")
    if not ((file == REPLAY_FILE and name in REPLAY_NAMES)
            or (file == "test_shared_pc_remaining_routes.py" and name in REMAINING)):
        # No extension entry survives a test outside the reviewed scope,
        # including tests that clear or replace the original OCR cache.
        cache.clear()
        yield
        return
    original = shared_text._read_region
    engine_getter = shared_text._engine
    run = shared_text.run_ocr
    native = (cv2.resize, cv2.cvtColor)
    thread = get_ident()

    def read(pixels, shape, scale=2.0):
        # A fake engine, monkeypatch, or new model is never hidden by reuse.
        entry = vision_ocr._ENGINES.get((True, False))
        engine = None
        if (entry is not None and shared_text._engine is engine_getter
                and shared_text.run_ocr is run and run is vision_ocr.run_ocr
                and (cv2.resize, cv2.cvtColor) == native and get_ident() == thread):
            from rapidocr_onnxruntime import RapidOCR

            if entry[0] is RapidOCR and type(entry[1]) is RapidOCR:
                engine = entry[1]
        return cache.read(original, engine, pixels, shape, scale)

    def clear():
        cache.clear()
        original.cache_clear()

    read.cache_clear = clear
    read.cache_info = original.cache_info
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(shared_text, "_read_region", read)
        yield
