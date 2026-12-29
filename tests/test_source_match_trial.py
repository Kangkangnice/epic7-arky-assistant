"""Exact source-key equivalence, mutation, effective size and observer contracts."""
from unittest import mock

import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.tests.source_match_trial import SourceMatch, qualified_source_node, scoped_source_match


@pytest.fixture
def fresh(monkeypatch):
    # Unit tests have explicit control over this candidate, independent of
    # the full-suite opt-in state.
    token = matcher._SOURCE_MATCH_RESOLVER.set(None)
    ladder = matcher._LADDER_FACTORY.set(None)
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", True)
    matcher._MATCH_CACHE.clear()
    try:
        yield
    finally:
        matcher._MATCH_CACHE.clear()
        matcher._LADDER_FACTORY.reset(ladder)
        matcher._SOURCE_MATCH_RESOLVER.reset(token)


@pytest.mark.parametrize("mode", ["raw", "smooth", "white_mask"])
@pytest.mark.parametrize("scale", [0.98, 1.01, 1.03])
def test_source_match_exact_and_mutation(fresh, mode, scale):
    rng = np.random.default_rng(85)
    screen = rng.integers(0, 256, (90, 100, 3), dtype=np.uint8)
    template = screen[10:32, 20:50].copy()
    region = (4, 4, 80, 70)
    args = (screen, template, region, (100, 90), mode, scale)

    def original():
        return matcher.find_best_template(
            screen, template, region, (100, 90), mode=mode, template_scale=scale)

    expected = original()
    trial = SourceMatch(verify=True)
    assert trial.resolve(*args) == (True, expected)
    assert trial.resolve(*args) == (True, expected)
    assert trial.stats["verified"] == 1
    screen[-1, -1] ^= 255
    assert trial.resolve(*args) == (True, expected)
    screen[12:20, 21:29] ^= 255
    assert trial.resolve(*args) == (True, original())
    assert trial.stats["misses"] == 2
    template[:4] ^= 255
    assert trial.resolve(*args) == (True, original())
    assert trial.stats["misses"] == 3


def test_same_effective_resize_preserves_scale_label_and_lru_clear(fresh):
    rng = np.random.default_rng(86)
    screen = rng.integers(0, 256, (50, 60, 3), dtype=np.uint8)
    template = rng.integers(0, 256, (10, 12, 3), dtype=np.uint8)
    trial = SourceMatch(verify=True)
    first = trial.resolve(screen, template, None, None, "smooth", 1.01)[1]
    second = trial.resolve(screen, template, None, None, "smooth", 1.02)[1]
    assert first is not None and second is not None
    assert (first.center, first.score) == (second.center, second.score)
    assert first.scale == 1.01 and second.scale == 1.02
    assert trial.stats["verified"] == 1
    matcher._MATCH_CACHE.clear()
    assert trial.resolve(screen, template, None, None, "smooth", 1.02)[1] == second
    assert trial.stats["misses"] == 2


def test_bypass_instrumentation_malformed_and_native_raw(fresh):
    screen = np.zeros((40, 50, 3), dtype=np.uint8)
    template = np.ones((8, 9, 3), dtype=np.uint8)
    trial = SourceMatch()
    assert trial.resolve(screen, template, None, None, "raw", 1.0) == (False, None)
    with matcher.observe_match_entries():
        assert trial.resolve(screen, template, None, None, "smooth", 1.0) == (False, None)
    with mock.patch.object(cv2, "GaussianBlur", wraps=cv2.GaussianBlur):
        assert trial.resolve(screen, template, None, None, "smooth", 1.0) == (False, None)
    assert trial.resolve(screen, template, (0, 0, 51, 40), None, "smooth", 1.0) == (False, None)
    assert trial.resolve(screen, template, None, (100, 80), "smooth", 1.0) == (False, None)
    assert not matcher._MATCH_CACHE


def test_installed_resolver_keeps_public_match_and_skips_native_on_hit(fresh):
    rng = np.random.default_rng(87)
    screen = rng.integers(0, 256, (80, 90, 3), dtype=np.uint8)
    template = screen[15:33, 22:41].copy()
    expected = matcher.find_best_template(screen, template, mode="smooth", template_scale=1.03)
    trial = SourceMatch()
    token = matcher._SOURCE_MATCH_RESOLVER.set(trial.resolve)
    try:
        assert matcher.find_best_template(screen, template, mode="smooth", template_scale=1.03) == expected
        assert matcher.find_best_template(screen, template, mode="smooth", template_scale=1.03) == expected
        assert trial.stats["hits"] == 1
        assert trial.stats["misses"] == 1
    finally:
        matcher._SOURCE_MATCH_RESOLVER.reset(token)


def test_scoped_source_is_exact_and_restores_explicit_resolver(fresh):
    node = ("tests/test_labyrinth_stone.py::"
            "test_runner_records_real_swipes_and_requires_verified_shop_bottom[none]")
    assert qualified_source_node(node)
    assert qualified_source_node("auto_game_unified/" + node)
    assert not qualified_source_node(node.replace("[none]", "[unknown]"))
    assert not qualified_source_node(node.replace("[none]", "[once]"))
    assert qualified_source_node("tests/test_shared_pc_business_replay.py::"
                                 "test_arena_default_battle_to_result_receipt[pc]")
    assert not qualified_source_node("tests/test_shared_pc_remaining_routes.py::"
                                     "test_world_boss_resume_last_attempt_exhaustion_receipt[pc]")
    assert not qualified_source_node("tests/test_matcher.py::test_match_cache")
    with scoped_source_match(node, "off"):
        assert matcher._SOURCE_MATCH_RESOLVER.get() is None
    with scoped_source_match(node, "verify"):
        resolver = matcher._SOURCE_MATCH_RESOLVER.get()
        assert resolver is not None
        with scoped_source_match(node, "reuse"):
            assert matcher._SOURCE_MATCH_RESOLVER.get() is resolver
    assert matcher._SOURCE_MATCH_RESOLVER.get() is None
