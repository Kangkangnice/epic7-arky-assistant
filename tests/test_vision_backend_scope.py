"""Production route context and historical standalone matching isolation."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import numpy as np
import pytest

from auto_game_unified.core import matcher


def test_nested_backend_scope_restores_outer_even_after_failure(monkeypatch):
    monkeypatch.setattr(matcher, "ACTIVE_BACKEND", "pc")
    with matcher.matching_backend("emulator"):
        assert matcher.active_backend() == "emulator"
        with pytest.raises(RuntimeError):
            with matcher.matching_backend("pc"):
                assert matcher.active_backend() == "pc"
                raise RuntimeError("route failed")
        assert matcher.active_backend() == "emulator"
    assert matcher.active_backend() == "pc"


def test_backend_scope_isolated_across_concurrent_matching(monkeypatch):
    rng = np.random.default_rng(32)
    image = rng.integers(0, 256, (70, 80, 3), dtype=np.uint8)
    template = rng.integers(0, 256, (16, 18, 3), dtype=np.uint8)
    barrier = Barrier(2)
    calls = {"pc": [], "emulator": []}

    def locate(*args, mode=matcher.MATCH_MODE_RAW, **kwargs):
        calls[matcher.active_backend()].append(mode)
        return matcher.Match((20, 20), 0.2)

    monkeypatch.setattr(matcher, "find_best_template", locate)

    def worker(backend):
        with matcher.matching_backend(backend):
            barrier.wait(timeout=5)
            matcher.best_match_with_fallback("arena_ready", image, template, 0.9)
            return matcher.active_backend()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, ("pc", "emulator")))
    assert results == ["pc", "emulator"]
    assert calls["emulator"] == [matcher.MATCH_MODE_RAW]
    assert matcher.MATCH_MODE_SMOOTH in calls["pc"]


def test_keyword_route_scope_preserves_result_and_default(monkeypatch):
    monkeypatch.setattr(matcher, "ACTIVE_BACKEND", "pc")

    @matcher.route_matching_backend
    def route(*, window_backend="emulator"):
        assert matcher.active_backend() == window_backend
        return 7

    assert route() == 7
    assert route(window_backend="pc") == 7
    assert matcher.active_backend() == "pc"
    assert route.__name__ == "route"
