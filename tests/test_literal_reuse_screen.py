"""Literal reuse cannot hide changed pixels, configuration, or failed inference."""
from functools import lru_cache

import numpy as np
import pytest

from auto_game_unified.tests.literal_reuse_screen import LiteralCache


def test_exact_literal_reuse_and_copy():
    calls = []

    @lru_cache(maxsize=1)
    def original(pixels, shape, scale):
        calls.append((pixels, shape, scale))
        return (("确认", 0.9, np.array([10.0, 11.0])),)

    engine = object()
    cache = LiteralCache(verify=True, capacity=2)
    pixels = bytes(range(12))
    shape = (2, 2, 3)
    cache.read(original, engine, pixels, shape)
    cache.read(original, engine, pixels, shape)
    assert cache.stats["verified"] == 1
    assert len(calls) == 2
    cache.verify = False
    hit = cache.read(original, engine, pixels, shape)
    hit[0][2][:] = 99
    assert tuple(cache.read(original, engine, pixels, shape)[0][2]) == (10.0, 11.0)
    cache.read(original, engine, b"x" + pixels[1:], shape)
    cache.read(original, engine, pixels, shape, 3.0)
    assert len(cache.entries) == 2
    assert cache.stats["misses"] == 3
    cache.read(original, object(), pixels, shape)
    assert len(cache.entries) == 1
    cache.clear()
    assert not cache.entries


def test_empty_errors_and_divergence_are_not_hidden():
    cache = LiteralCache(verify=True)
    engine = object()
    shape = (2, 2, 3)
    pixels = bytes(12)
    mode = ["empty"]

    @lru_cache(maxsize=1)
    def original(*args):
        if mode[0] == "error":
            raise RuntimeError("inference")
        if mode[0] == "empty":
            return ()
        return (("确认", 0.8 if mode[0] == "changed" else 0.9,
                 np.array([0.0, 1.0])),)

    assert cache.read(original, engine, pixels, shape) == ()
    assert not cache.entries
    original.cache_clear()
    mode[0] = "error"
    with pytest.raises(RuntimeError):
        cache.read(original, engine, pixels, shape)
    assert not cache.entries
    mode[0] = "text"
    cache.read(original, engine, pixels, shape)
    mode[0] = "changed"
    with pytest.raises(AssertionError, match="diverged"):
        cache.read(original, engine, pixels, shape)


def test_original_lru_divergence_does_not_count_as_verified():
    cache = LiteralCache(verify=True)
    engine = object()

    @lru_cache(maxsize=1)
    def original(*args):
        return (("确认", 0.9, np.array([1.0, 2.0])),)

    result = cache.read(original, engine, bytes(12), (2, 2, 3))
    result[0][2][0] = 9.0
    with pytest.raises(AssertionError, match="existing literal LRU result diverged"):
        cache.read(original, engine, bytes(12), (2, 2, 3))
    assert cache.stats["hits"] == 1
    assert cache.stats["verified"] == 0
