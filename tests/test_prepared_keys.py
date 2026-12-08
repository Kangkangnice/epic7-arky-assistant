"""Exact prepared keys preserve the original result cache and its lifetime."""
from collections import OrderedDict

import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.tests.prepared_keys import PreparedKeys, is_replay_node


@pytest.fixture
def isolated_cache(monkeypatch):
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", True)
    monkeypatch.setattr(matcher, "MATCH_CACHE_SIZE", 3)
    monkeypatch.setattr(matcher, "_MATCH_CACHE", OrderedDict())


@pytest.mark.parametrize("mode", ["smooth", "white_mask"])
def test_verify_reuse_mutation_clear_and_lru(isolated_cache, mode):
    rng = np.random.default_rng(17)
    image = rng.integers(0, 256, (64, 80, 3), dtype=np.uint8)
    search = image[4:40, 4:56]
    template = search[8:18, 8:20].copy()
    resolver = PreparedKeys(verify=True)
    expected = matcher.best_match(search, template, mode=mode)
    with matcher.experimental_prepared_keys(resolver.resolve):
        assert matcher.best_match(search, template, mode=mode) == expected
        assert matcher.best_match(search, template, mode=mode) == expected
        assert resolver.stats["verified"] == 1
        resolver.verify = False
        assert matcher.best_match(search, template, mode=mode) == expected
        assert resolver.stats["early_hits"] == 1
        # A cached mapping must not bypass a clear or a removed score.
        matcher._MATCH_CACHE.clear()
        assert matcher.best_match(search, template, mode=mode) == expected
        assert resolver.stats["early_hits"] == 1
        assert len(matcher._MATCH_CACHE) == 1
        # Changed pixels and templates must go through the original path.
        search[8, 8] ^= 255
        changed = matcher.best_match(search, template, mode=mode)
        with matcher.experimental_prepared_keys(lambda *args: (None, None)):
            assert changed == matcher.best_match(search, template, mode=mode)
        template[0, 0] ^= 255
        changed_template = matcher.best_match(search, template, mode=mode)
    assert changed_template == matcher.best_match(search, template, mode=mode)
    assert resolver.stats["early_hits"] == 1
    assert len(matcher._MATCH_CACHE) <= 3


def test_scope_disabled_cache_and_observation_ledger(isolated_cache, monkeypatch):
    rng = np.random.default_rng(18)
    image = rng.integers(0, 256, (32, 40, 3), dtype=np.uint8)
    template = image[4:12, 8:16].copy()
    resolver = PreparedKeys(verify=False, capacity=1)
    with matcher.observe_match_entries() as entries:
        with matcher.experimental_prepared_keys(resolver.resolve):
            baseline = matcher.best_match(image, template, mode="smooth")
            assert matcher.best_match(image, template, mode="smooth") == baseline
            assert resolver.stats["early_hits"] == 1
            monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", False)
            assert matcher.best_match(image, template, mode="smooth") == baseline
    assert entries.counts["best_match"] == 3
    assert resolver.stats["calls"] == 2


def test_changed_preprocessor_or_unknown_mode_bypasses(isolated_cache, monkeypatch):
    image = np.arange(32 * 32, dtype=np.uint8).reshape(32, 32)
    template = image[2:8, 4:12].copy()
    resolver = PreparedKeys(verify=False)
    with matcher.experimental_prepared_keys(resolver.resolve):
        matcher.best_match(image, template, mode="smooth")
        original = cv2.GaussianBlur
        monkeypatch.setattr(cv2, "GaussianBlur", lambda *a, **kw: original(*a, **kw))
        matcher.best_match(image, template, mode="smooth")
        with pytest.raises(ValueError):
            matcher.best_match(image, template, mode="not-a-mode")
    assert resolver.stats["early_hits"] == 0
    assert resolver.stats["bypassed"] == 2

def test_scope_does_not_select_unreviewed_nodes():
    from pathlib import Path
    from types import SimpleNamespace

    def node(file, name):
        return SimpleNamespace(path=Path(file), originalname=name)

    assert is_replay_node(node("test_shared_pc_remaining_routes.py",
                               "test_world_boss_default_two_battle_receipts"))
    assert not is_replay_node(node("test_shared_pc_business_replay.py",
                                   "test_business_replay_blocked_by_missing_battle_progress_input"))
    daily = node("test_shared_pc_daily_combo.py", "test_real_daily_combo_waits_for_lobby_before_next_route")
    assert not is_replay_node(daily)
    assert is_replay_node(daily, daily=True)
    assert not is_replay_node(node("test_matcher.py", "test_world_boss_default_two_battle_receipts"),
                              daily=True)
