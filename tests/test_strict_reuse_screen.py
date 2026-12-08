"""Strict cache preserves positions, scores, ambiguity, and invalid evidence."""
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.tests.strict_reuse_screen import StrictResults


@pytest.mark.parametrize("mode", ["raw", "smooth", "white_mask"])
def test_strict_exact_roi_and_configuration(mode):
    rng = np.random.default_rng(202)
    screen = rng.integers(0, 256, (56, 72, 3), dtype=np.uint8)
    template = screen[10:20, 14:26].copy()
    region = (4, 4, 44, 40)
    original = matcher.scan_unique_template
    cache = StrictResults(verify=True)
    expected = original(screen, template, 0.95, region, (72, 56), mode=mode)
    assert expected.best is not None
    assert cache.scan(original, screen, template, 0.95, region, (72, 56), mode=mode) == expected
    screen[55, 71] ^= 255
    assert cache.scan(original, screen, template, 0.95, region, (72, 56), mode=mode) == expected
    assert cache.stats["verified"] == 1
    cache.verify = False
    assert cache.scan(original, screen, template, 0.95, region, (72, 56), mode=mode) == expected
    assert cache.stats["hits"] == 2
    screen[10, 14] ^= 255
    assert cache.scan(original, screen, template, 0.95, region, (72, 56), mode=mode) == (
        original(screen, template, 0.95, region, (72, 56), mode=mode))
    assert cache.scan(original, screen, template, 0.90, region, (72, 56), mode=mode) == (
        original(screen, template, 0.90, region, (72, 56), mode=mode))
    assert cache.stats["misses"] == 3


def test_strict_ambiguity_invalid_and_verification():
    rng = np.random.default_rng(203)
    screen = np.zeros((40, 64, 3), dtype=np.uint8)
    template = rng.integers(0, 256, (8, 9, 3), dtype=np.uint8)
    screen[4:12, 4:13] = template
    screen[20:28, 35:44] = template
    original = matcher.scan_unique_template
    cache = StrictResults(verify=True, capacity=1)
    first = cache.scan(original, screen, template, 0.9)
    assert first.rejection == "multiple_peaks" and first.alternative is not None
    assert cache.scan(original, screen, template, 0.9) == first
    with pytest.raises(AssertionError, match="diverged"):
        cache.scan(lambda *a, **kw: matcher.CandidateScan(None), screen, template, 0.9)
    for _ in range(2):
        invalid = cache.scan(original, screen, np.zeros_like(template), 0.9)
        assert invalid.rejection == "uninformative_template"
    assert cache.stats["unretained"] == 2
    assert len(cache.entries) == 1
    with pytest.raises(ValueError):
        cache.scan(original, screen, template, float("nan"))


def test_strict_bypasses_observation_and_changed_functions(monkeypatch):
    screen = np.arange(32 * 40, dtype=np.uint8).reshape(32, 40)
    template = screen[5:12, 7:14].copy()
    original = matcher.scan_unique_template
    cache = StrictResults(verify=False)
    cache.scan(original, screen, template, 0.9)
    with matcher.observe_match_entries():
        cache.scan(original, screen, template, 0.9)
    prepare = matcher._prepare
    monkeypatch.setattr(matcher, "_prepare", lambda *a, **kw: prepare(*a, **kw))
    cache.scan(original, screen, template, 0.9)
    assert cache.stats["hits"] == 0
    assert cache.stats["bypassed"] == 2
