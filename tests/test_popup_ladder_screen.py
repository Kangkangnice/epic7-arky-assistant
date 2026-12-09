"""Validate the exact popup ladder boundary and counterfactual semantics."""
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.games.epic7 import global_popups
from auto_game_unified.tests.popup_ladder_screen import PopupTextLadder


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", True)
    matcher._MATCH_CACHE.clear()
    with matcher.matching_backend("pc"):
        yield
    matcher._MATCH_CACHE.clear()


def test_negative_ladder_exact_roi_and_pixel_changes(enabled):
    rng = np.random.default_rng(91)
    screen = rng.integers(0, 256, (64, 80, 3), dtype=np.uint8)
    template = rng.integers(0, 256, (14, 15, 3), dtype=np.uint8)
    region = (4, 4, 44, 40)
    opts = dict(region=region, reference_size=(80, 64))
    original = global_popups._locate_text
    cache = PopupTextLadder(verify=True)
    expected = original(screen, template, 0.9999, **opts)
    assert expected is None
    assert cache.locate(original, screen, template, 0.9999, **opts) is None
    screen[-1, -1] ^= 255
    assert cache.locate(original, screen, template, 0.9999, **opts) is None
    assert cache.stats["verified"] == 1
    assert cache.stats["ladder_attempts"] == 10
    cache.verify = False
    assert cache.locate(original, screen, template, 0.9999, **opts) is None
    assert cache.stats["hits"] == 2
    screen[10:24, 10:25] = template
    assert cache.locate(original, screen, template, 0.9999, **opts) == original(
        screen, template, 0.9999, **opts)
    assert cache.stats["misses"] == 2


def test_near_miss_shadow_never_changes_winner(enabled, monkeypatch):
    screen = np.zeros((32, 40, 3), dtype=np.uint8)
    template = np.arange(12 * 9 * 3, dtype=np.uint8).reshape(12, 9, 3)

    def find(*args, **kwargs):
        scale = kwargs.get("template_scale", 1.0)
        score = 0.1 if scale == 1.0 else 0.95
        return matcher.Match((10, 11), score, scale)

    monkeypatch.setattr(matcher, "find_best_template", find)
    cache = PopupTextLadder(verify=True)
    result = cache.locate(global_popups._locate_text, screen, template, 0.9,
                          region=(0, 0, 40, 32))
    assert result is not None and result.score == 0.95
    assert cache.stats["gate_lost_positive_0.4"] == 1
    assert cache.stats["rescued"] == 1
    assert cache.stats["gate_skipped_attempts_0.4"] == 5


def test_observers_invalid_geometry_and_emulator_bypass(enabled):
    screen = np.zeros((32, 40, 3), dtype=np.uint8)
    template = np.arange(12 * 9 * 3, dtype=np.uint8).reshape(12, 9, 3)
    cache = PopupTextLadder(verify=False)
    original = global_popups._locate_text
    with matcher.observe_match_entries() as ledger:
        cache.locate(original, screen, template, 0.9, region=(0, 0, 40, 32))
        assert ledger.counts["locate_with_fallback"] == 1
    cache.locate(original, screen, template, 0.9, region=(0, 0, 50, 32))
    with matcher.matching_backend("emulator"):
        cache.locate(original, screen, template, 0.9, region=(0, 0, 40, 32))
    assert cache.stats["bypassed"] == 3
    assert not cache.entries
