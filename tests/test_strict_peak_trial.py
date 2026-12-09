"""Measured strict peak evidence may only answer thresholds it supports."""
from unittest import mock

import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.tests.strict_peak_trial import PeakEvidence, StrictPeakTrial


@pytest.fixture
def isolated(monkeypatch):
    token = matcher._STRICT_SCAN_RESOLVER.set(None)
    ladder_token = matcher._LADDER_FACTORY.set(None)
    source_token = matcher._SOURCE_MATCH_RESOLVER.set(None)
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", True)
    try:
        yield
    finally:
        matcher._SOURCE_MATCH_RESOLVER.reset(source_token)
        matcher._LADDER_FACTORY.reset(ladder_token)
        matcher._STRICT_SCAN_RESOLVER.reset(token)


def test_peak_evidence_threshold_boundaries():
    best = matcher.Match((12, 12), 0.9)
    alternative = matcher.Match((42, 42), 0.8)
    ambiguous = matcher.CandidateScan(best, alternative, "multiple_peaks")
    evidence = PeakEvidence(0.75, ambiguous)
    assert evidence.at(0.8) == ambiguous
    assert evidence.at(0.81) == matcher.CandidateScan(best)
    assert evidence.at(0.91) == matcher.CandidateScan(best)
    assert PeakEvidence(0.85, matcher.CandidateScan(best)).at(0.8) is None
    assert PeakEvidence(0.95, matcher.CandidateScan(best)).at(0.9) is None
    assert PeakEvidence(0.95, matcher.CandidateScan(best)).at(0.94) == matcher.CandidateScan(best)
    assert PeakEvidence(0.95, matcher.CandidateScan(None, rejection="invalid_image")).at(1) is None


@pytest.mark.parametrize("mode", ["raw", "smooth", "white_mask"])
def test_real_strict_scan_equivalence_and_lower_threshold_remeasure(isolated, mode):
    rng = np.random.default_rng(156)
    frame = rng.integers(0, 256, (120, 160, 3), dtype=np.uint8)
    template = rng.integers(0, 256, (18, 22, 3), dtype=np.uint8)
    frame[10:28, 10:32] = template
    frame[60:78, 70:92] = template
    region = (0, 0, 150, 110)
    limits = (1.0, 0.7, 0.9, 0.7, 0.95, 0.65)
    expected = [matcher.scan_unique_template(frame, template, limit, region, mode=mode)
                for limit in limits]
    trial = StrictPeakTrial(verify=True)
    token = matcher._STRICT_SCAN_RESOLVER.set(trial.resolve)
    try:
        measured = [matcher.scan_unique_template(frame, template, limit, region, mode=mode)
                    for limit in limits]
        assert measured == expected
        assert trial.stats["verified"] == trial.stats["hits"] > 0
        frame[12:20, 12:24] ^= 255
        after = matcher.scan_unique_template(frame, template, 0.7, region, mode=mode)
        assert trial.stats["misses"] >= 2
    finally:
        matcher._STRICT_SCAN_RESOLVER.reset(token)
    assert after == matcher.scan_unique_template(frame, template, 0.7, region, mode=mode)


def test_invalid_observer_mock_and_capacity(isolated):
    rng = np.random.default_rng(157)
    frame = rng.integers(0, 256, (48, 64, 3), dtype=np.uint8)
    template = frame[:12, :12].copy()
    trial = StrictPeakTrial(capacity=1)
    args = (frame, template, 0.8, None, None, "raw", 1.0)
    with matcher.observe_match_entries():
        assert trial.resolve(*args) is None
    with mock.patch.object(cv2, "matchTemplate", wraps=cv2.matchTemplate):
        assert trial.resolve(*args) is None
    assert trial.resolve(frame, template, 0.8, (0, 0, 65, 48), None, "raw", 1.0) is None
    constant = np.zeros((8, 8, 3), dtype=np.uint8)
    invalid = trial.resolve(frame, constant, 0.8, None, None, "raw", 1.0)
    assert invalid.rejection == "uninformative_template"
    assert not trial.entries
    assert trial.resolve(*args) == matcher.scan_unique_template(frame, template, 0.8)
    frame[-2:, -2:] ^= 255
    trial.resolve(*args)
    assert len(trial.entries) == 1
    assert trial.peak_entries == 1
