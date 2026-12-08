"""Verify exact keys, bounded retention, isolation and fail-closed replay checks."""
import cv2
import numpy as np
import pytest

from auto_game_unified.tests.replay_vision_cache import ReplayVisionCache


def test_match_exact_input_and_returned_map_isolation():
    cache = ReplayVisionCache(verify=False)
    image = np.arange(64, dtype=np.uint8).reshape(8, 8)
    template = image[:2, :2].copy()
    args = (image, template, cv2.TM_SQDIFF)
    expected = cv2.matchTemplate(*args)
    first = cache.match(cv2.matchTemplate, *args)
    first[:] = -1
    assert np.array_equal(cache.match(cv2.matchTemplate, *args), expected)
    image[0, 0] += 10
    assert np.array_equal(cache.match(cv2.matchTemplate, *args), cv2.matchTemplate(*args))
    assert cache.stats["match_hits"] == 1
    assert cache.stats["match_computations"] == 2


def test_match_large_maps_and_explicit_buffers_are_not_cached():
    cache = ReplayVisionCache(verify=False, budget_bytes=128)
    image = np.zeros((400, 400), dtype=np.uint8)
    template = np.zeros((2, 2), dtype=np.uint8)
    cache.match(cv2.matchTemplate, image, template, cv2.TM_SQDIFF)
    cache.match(cv2.matchTemplate, image, template, cv2.TM_SQDIFF, mask=template)
    assert not cache.entries
    assert cache.stats["match_bypassed_map"] == 1


def test_verification_rejects_changed_match():
    cache = ReplayVisionCache(verify=True)
    pixels = np.ones((4, 4), dtype=np.uint8)
    template = pixels[:2, :2].copy()
    cache.match(lambda *args: np.zeros((3, 3), dtype=np.float32), pixels, template, 0)
    with pytest.raises(AssertionError, match="diverged"):
        cache.match(lambda *args: np.ones((3, 3), dtype=np.float32), pixels, template, 0)


def test_ocr_keys_engine_options_pixels_and_returns_independent_results():
    cache = ReplayVisionCache(verify=False)
    first, second = object(), object()
    pixels = np.zeros((4, 4, 3), dtype=np.uint8)
    calls = []

    def infer(engine, image, **options):
        calls.append((engine, options))
        return ([["text", 0.99]], [0.1])

    result = cache.ocr(infer, first, pixels, use_cls=False)
    result[0][0][0] = "changed"
    assert cache.ocr(infer, first, pixels, use_cls=False)[0][0][0] == "text"
    cache.ocr(infer, second, pixels, use_cls=False)
    cache.ocr(infer, first, pixels, use_cls=True)
    pixels[0, 0] = 1
    cache.ocr(infer, first, pixels, use_cls=False)
    assert len(calls) == 4
    assert cache.stats["ocr_hits"] == 1


def test_empty_ocr_and_mutated_inputs_never_memoized():
    cache = ReplayVisionCache(verify=False)
    pixels = np.zeros((4, 4, 3), dtype=np.uint8)
    engine = object()
    assert cache.ocr(lambda *args: (None, None), engine, pixels) == (None, None)

    def changed(engine, image):
        image[:] = 1
        return ([["text", 0.99]], None)

    cache.ocr(changed, engine, pixels)
    assert not cache.entries


def test_ocr_verification_does_not_compare_inference_elapsed():
    cache = ReplayVisionCache(verify=True)
    pixels = np.zeros((4, 4, 3), dtype=np.uint8)
    engine = object()
    cache.ocr(lambda *args: ([["text", 0.99]], [1]), engine, pixels)
    assert cache.ocr(lambda *args: ([["text", 0.99]], [2]), engine, pixels)[1] == [2]
    with pytest.raises(AssertionError, match="diverged"):
        cache.ocr(lambda *args: ([["wrong", 0.99]], [3]), engine, pixels)


def test_shared_payload_budget_is_enforced():
    cache = ReplayVisionCache(verify=False, budget_bytes=40)
    cache._put("one", "a", 25)
    cache._put("two", "b", 25)
    assert cache.retained_bytes == 25
    assert cache.peak_bytes == 25
    assert cache._get("one") is None
