"""Exact per-ladder transforms, mutation and original scan results."""
from unittest import mock

import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.tests.ladder_preparation_trial import LadderTrial


@pytest.fixture
def isolated():
    factory = matcher._LADDER_FACTORY.set(None)
    source = matcher._SOURCE_MATCH_RESOLVER.set(None)
    try:
        yield
    finally:
        matcher._SOURCE_MATCH_RESOLVER.reset(source)
        matcher._LADDER_FACTORY.reset(factory)


@pytest.mark.parametrize("mode", ["smooth", "white_mask"])
def test_search_exact_content_mutation_and_scope(isolated, mode):
    rng = np.random.default_rng(331)
    frame = rng.integers(0, 256, (160, 180, 3), dtype=np.uint8)
    roi = frame[5:145, 5:165]
    trial = LadderTrial(verify=True)
    with trial.scope():
        first = matcher._prepare_search(roi, mode)
        second = matcher._prepare_search(frame[5:145, 5:165], mode)
        assert np.array_equal(first, second)
        assert trial.stats["prepare_hits"] == trial.stats["prepare_verified"] == 1
        frame[-1, -1] ^= 255
        assert np.array_equal(matcher._prepare_search(roi, mode), first)
        roi[2:5, 3:9] ^= 255
        assert np.array_equal(matcher._prepare_search(roi, mode), matcher._prepare(roi, mode))
        assert trial.stats["prepare_misses"] == 2
    assert matcher._LADDER_PREPARE_SEARCH.get() is None
    with trial.scope():
        matcher._prepare_search(roi, mode)
    assert trial.stats["prepare_misses"] == 3


def test_effective_resize_and_config_are_independent(isolated):
    image = np.arange(12*15*3, dtype=np.uint8).reshape(12, 15, 3)
    trial = LadderTrial(verify=True)
    with trial.scope():
        first = matcher._resize_template(image, (15, 12), cv2.INTER_CUBIC)
        assert np.array_equal(first, matcher._resize_template(image, (15, 12), cv2.INTER_CUBIC))
        matcher._resize_template(image, (15, 12), cv2.INTER_AREA)
        image[0, 0] ^= 255
        assert np.array_equal(matcher._resize_template(image, (15, 12), cv2.INTER_CUBIC), image)
    assert trial.stats["resize_hits"] == trial.stats["resize_verified"] == 1
    assert trial.stats["resize_misses"] == 3


def test_observer_mock_and_exception_scope_restoration(isolated):
    trial = LadderTrial()
    with matcher.observe_match_entries():
        with trial.scope():
            assert matcher._LADDER_PREPARE_SEARCH.get() is None
    with mock.patch.object(cv2, "GaussianBlur", wraps=cv2.GaussianBlur):
        with trial.scope():
            assert matcher._LADDER_PREPARE_SEARCH.get() is None
    with pytest.raises(RuntimeError, match="stop"):
        with trial.scope():
            assert matcher._LADDER_PREPARE_SEARCH.get() is not None
            raise RuntimeError("stop")
    assert matcher._LADDER_PREPARE_SEARCH.get() is None
    assert matcher._LADDER_RESIZE.get() is None


def test_actual_text_ladder_keeps_same_result_and_attempts(isolated):
    rng = np.random.default_rng(332)
    frame = rng.integers(0, 256, (180, 200, 3), dtype=np.uint8)
    template = rng.integers(0, 256, (24, 35, 3), dtype=np.uint8)
    with matcher.matching_backend("pc"):
        expected = matcher.locate_with_fallback(
            "", frame, template, 0.9999, region=(0, 0, 180, 160), text=True)
        trial = LadderTrial(verify=True)
        token = matcher._LADDER_FACTORY.set(trial.scope)
        try:
            actual = matcher.locate_with_fallback(
                "", frame, template, 0.9999, region=(0, 0, 180, 160), text=True)
        finally:
            matcher._LADDER_FACTORY.reset(token)
    assert expected == actual
    assert trial.stats["prepare_hits"] == trial.stats["prepare_verified"] == 4
    assert trial.stats["prepare_calls"] == 5
    assert trial.stats["resize_calls"] == 5
