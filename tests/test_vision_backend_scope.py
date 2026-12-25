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


def test_overseas_profile_is_scoped_and_does_not_change_backend(monkeypatch):
    from auto_game_unified.core.vision_session import vision_execution

    monkeypatch.setattr(matcher, "ACTIVE_BACKEND", "emulator")
    matcher.configure_overseas_text(True)  # outside an actual scope
    assert not matcher.overseas_text_enabled()
    with vision_execution("emulator"):
        assert matcher.text_fallback_scales() == ()
        matcher.configure_overseas_text(True)
        assert matcher.active_backend() == "emulator"
        assert matcher.text_fallback_scales() == (1.01,)
        with pytest.raises(RuntimeError), vision_execution("emulator"):
            assert not matcher.overseas_text_enabled()
            raise RuntimeError("nested route")
        assert matcher.overseas_text_enabled()
        with vision_execution("pc"):
            matcher.configure_overseas_text(True)
            assert not matcher.overseas_text_enabled()
            assert matcher.text_fallback_scales() == matcher.TEXT_FALLBACK_SCALES
        assert matcher.overseas_text_enabled()
    assert not matcher.overseas_text_enabled()


@pytest.mark.parametrize("backend,overseas,expected", [
    ("emulator", False, []),
    ("emulator", True, [1.01]),
    ("pc", False, [1.01, 1.02, 1.03, .99, .98]),
])
def test_existing_single_match_ladder_only_changes_overseas(monkeypatch, backend, overseas, expected):
    from auto_game_unified.core.vision_session import vision_execution

    calls = []
    def locate(*args, mode=matcher.MATCH_MODE_RAW, template_scale=1.0, **kwargs):
        calls.append((mode, template_scale))
        return matcher.Match((20, 20), .70 if mode == matcher.MATCH_MODE_RAW else .91, template_scale)
    monkeypatch.setattr(matcher, "find_best_template", locate)
    frame = np.zeros((80, 90, 3), np.uint8)
    template = np.zeros((10, 12, 3), np.uint8)
    with vision_execution(backend):
        matcher.configure_overseas_text(overseas)
        result = matcher.locate_with_fallback("title", frame, template, .85, text=True)
    assert calls == [(matcher.MATCH_MODE_RAW, 1.0)] + [(matcher.MATCH_MODE_SMOOTH, v) for v in expected]
    assert (result is not None) == bool(expected)


@pytest.mark.parametrize("name,mode,text,raw_score,retries", [
    ("arena_ready", matcher.MATCH_MODE_RAW, False, .84, 1),
    ("list_ready", matcher.MATCH_MODE_RAW, False, .84, 1),
    ("require_confirm", matcher.MATCH_MODE_RAW, False, .75, 0),
    ("title", matcher.MATCH_MODE_WHITE_MASK, True, .75, 0),
    ("title", matcher.MATCH_MODE_RAW, True, .95, 0),
    ("title", matcher.MATCH_MODE_RAW, True, .20, 0),
])
def test_overseas_near_miss_and_approved_named_gate(monkeypatch, name, mode, text, raw_score, retries):
    from auto_game_unified.core.vision_session import vision_execution

    calls = []
    def locate(*args, mode=matcher.MATCH_MODE_RAW, template_scale=1.0, **kwargs):
        calls.append((mode, template_scale))
        return matcher.Match((20, 20), raw_score if len(calls) == 1 else .95, template_scale)
    monkeypatch.setattr(matcher, "find_best_template", locate)
    image = np.zeros((80, 90, 3), np.uint8)
    template = np.zeros((10, 12, 3), np.uint8)
    with vision_execution("emulator"):
        matcher.configure_overseas_text(True)
        matcher.locate_with_fallback(name, image, template, .88, mode=mode, text=text)
    assert calls == [(mode, 1.0)] + [(matcher.MATCH_MODE_SMOOTH, 1.01)] * retries


@pytest.mark.parametrize("backend,overseas,scales", [
    ("emulator", False, []),
    ("emulator", True, [1.01]),
    ("pc", False, [1.01, 1.02, 1.03, .99, .98]),
])
def test_repeated_text_uses_same_scoped_ladder(monkeypatch, backend, overseas, scales):
    from auto_game_unified.core.vision_session import vision_execution

    calls = []
    def scan(*args, mode=matcher.MATCH_MODE_RAW, template_scale=1.0, **kwargs):
        calls.append((mode, template_scale))
        if mode == matcher.MATCH_MODE_RAW:
            return matcher.RepeatedScan(best_score=.70)
        return matcher.RepeatedScan(matches=(matcher.Match((20, 20), .91, template_scale),))
    monkeypatch.setattr(matcher, "scan_repeated_templates", scan)
    frame = np.zeros((80, 90, 3), np.uint8)
    template = np.zeros((10, 12, 3), np.uint8)
    with vision_execution(backend):
        matcher.configure_overseas_text(overseas)
        result = matcher.scan_repeated_with_fallback("label", frame, template, .85, text=True)
    assert calls == [(matcher.MATCH_MODE_RAW, 1.0)] + [(matcher.MATCH_MODE_SMOOTH, v) for v in scales]
    assert bool(result.matches) == bool(scales)
