"""Source and ladder resolvers cooperate without changing measurements."""
import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.tests.ladder_preparation_trial import LadderTrial
from auto_game_unified.tests.source_match_trial import SourceMatch
from auto_game_unified.tests.strict_peak_trial import StrictPeakTrial


@pytest.fixture
def isolated(monkeypatch):
    source = matcher._SOURCE_MATCH_RESOLVER.set(None)
    ladder = matcher._LADDER_FACTORY.set(None)
    strict = matcher._STRICT_SCAN_RESOLVER.set(None)
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", True)
    matcher._MATCH_CACHE.clear()
    try:
        yield
    finally:
        matcher._MATCH_CACHE.clear()
        matcher._STRICT_SCAN_RESOLVER.reset(strict)
        matcher._LADDER_FACTORY.reset(ladder)
        matcher._SOURCE_MATCH_RESOLVER.reset(source)


@pytest.mark.parametrize("verify", [False, True])
def test_cold_ladder_transforms_and_warm_source_hits(isolated, verify):
    rng = np.random.default_rng(20261209)
    frame = rng.integers(0, 256, (180, 200, 3), dtype=np.uint8)
    template = rng.integers(0, 256, (24, 35, 3), dtype=np.uint8)
    roi = (0, 0, 180, 160)
    scales = (0.98, 1.01, 1.03)

    def scan():
        with matcher.ladder_preparation():
            return [matcher.find_best_template(frame, template, roi, mode="smooth",
                                               template_scale=scale)
                    for scale in scales]

    expected = scan()
    matcher._MATCH_CACHE.clear()
    source = SourceMatch(verify=verify)
    ladder = LadderTrial(verify=verify)
    source_token = matcher._SOURCE_MATCH_RESOLVER.set(source.resolve)
    ladder_token = matcher._LADDER_FACTORY.set(ladder.scope)
    try:
        assert scan() == expected
        assert source.stats["misses"] == len(scales)
        assert ladder.stats["prepare_hits"] == len(scales) - 1
        before = ladder.stats.copy()
        assert scan() == expected
        assert source.stats["hits"] == len(scales)
        assert ladder.stats["prepare_calls"] == before["prepare_calls"]
        assert ladder.stats["resize_calls"] == before["resize_calls"]
        assert source.stats["verified"] == (len(scales) if verify else 0)
        if verify:
            assert ladder.stats["prepare_verified"] == ladder.stats["prepare_hits"]
        frame[10:15, 12:19] ^= 255
        changed = scan()
        assert source.stats["misses"] == 2 * len(scales)
    finally:
        matcher._LADDER_FACTORY.reset(ladder_token)
        matcher._SOURCE_MATCH_RESOLVER.reset(source_token)
    matcher._MATCH_CACHE.clear()
    assert changed == scan()


def test_strict_ambiguity_still_uses_real_strict_measurements(isolated):
    rng = np.random.default_rng(20261210)
    frame = rng.integers(0, 256, (180, 200, 3), dtype=np.uint8)
    template = rng.integers(0, 256, (24, 35, 3), dtype=np.uint8)
    frame[20:44, 20:55] = template
    frame[100:124, 100:135] = template

    def strict():
        with matcher.ladder_preparation():
            return [
                matcher.scan_unique_template(frame, template, 0.9, mode="smooth"),
                matcher.scan_unique_template(frame, template, 0.9, mode="smooth"),
            ]

    expected = strict()
    assert all(row.rejection == "multiple_peaks" for row in expected)
    source = SourceMatch(verify=True)
    ladder = LadderTrial(verify=True)
    source_token = matcher._SOURCE_MATCH_RESOLVER.set(source.resolve)
    ladder_token = matcher._LADDER_FACTORY.set(ladder.scope)
    try:
        assert strict() == expected
        assert not source.stats
        assert ladder.stats["prepare_hits"] == ladder.stats["prepare_verified"] == 1
    finally:
        matcher._LADDER_FACTORY.reset(ladder_token)
        matcher._SOURCE_MATCH_RESOLVER.reset(source_token)


def test_source_verify_bypasses_resize_resolver(isolated):
    rng = np.random.default_rng(20261211)
    frame = rng.integers(0, 256, (160, 180, 3), dtype=np.uint8)
    template = frame[10:34, 20:55].copy()
    trial = SourceMatch(verify=True)
    args = (frame, template, None, None, "smooth", 1.03)
    first = trial.resolve(*args)
    calls = []

    def no_reuse(image, size, interpolation):
        calls.append(size)
        return cv2.resize(image, size, interpolation=interpolation)

    token = matcher._LADDER_RESIZE.set(no_reuse)
    try:
        assert trial.resolve(*args) == first
        assert not calls
        assert matcher._LADDER_RESIZE.get() is no_reuse
        assert trial.stats["verified"] == 1
    finally:
        matcher._LADDER_RESIZE.reset(token)


@pytest.mark.parametrize("verify", [False, True])
def test_all_three_resolvers_preserve_ordinary_and_strict_evidence(isolated, verify):
    rng = np.random.default_rng(20261212)
    frame = rng.integers(0, 256, (180, 200, 3), dtype=np.uint8)
    template = rng.integers(0, 256, (24, 35, 3), dtype=np.uint8)
    frame[20:44, 20:55] = template
    frame[100:124, 100:135] = template
    roi = (0, 0, 180, 160)

    def scan():
        with matcher.ladder_preparation():
            ordinary = matcher.find_best_template(
                frame, template, roi, mode="smooth", template_scale=1.03)
            strict = matcher.scan_unique_template(frame, template, 0.8, roi, mode="smooth")
            return ordinary, strict

    expected = scan()
    assert expected[1].rejection == "multiple_peaks"
    matcher._MATCH_CACHE.clear()
    source = SourceMatch(verify=verify)
    ladder = LadderTrial(verify=verify)
    strict = StrictPeakTrial(verify=verify)
    source_token = matcher._SOURCE_MATCH_RESOLVER.set(source.resolve)
    ladder_token = matcher._LADDER_FACTORY.set(ladder.scope)
    strict_token = matcher._STRICT_SCAN_RESOLVER.set(strict.resolve)
    try:
        assert scan() == expected
        assert source.stats["misses"] == strict.stats["misses"] == 1
        assert ladder.stats["prepare_hits"] == 1
        before = ladder.stats["prepare_calls"], ladder.stats["resize_calls"]
        assert scan() == expected
        assert source.stats["hits"] == strict.stats["hits"] == 1
        # Even verification uses fresh native operations, not either transform
        # resolver; the ladder counters must remain unchanged on warm scores.
        assert (ladder.stats["prepare_calls"], ladder.stats["resize_calls"]) == before
        if verify:
            assert source.stats["verified"] == strict.stats["verified"] == 1
            assert ladder.stats["prepare_verified"] == 1
        frame[100:124, 100:135] = 0
        changed = scan()
        assert source.stats["misses"] == strict.stats["misses"] == 2
    finally:
        matcher._STRICT_SCAN_RESOLVER.reset(strict_token)
        matcher._LADDER_FACTORY.reset(ladder_token)
        matcher._SOURCE_MATCH_RESOLVER.reset(source_token)
    matcher._MATCH_CACHE.clear()
    assert changed == scan()
    assert changed[1].rejection is None
