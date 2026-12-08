"""Check the probe's owner accounting without substituting visual behavior."""
import cv2
import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.tests.match_probe import MatchProbe


def test_best_match_cache_counts_are_not_global_cv_calls(monkeypatch):
    rng = np.random.default_rng(44)
    screen = rng.integers(0, 256, (40, 50, 3), dtype=np.uint8)
    template = screen[5:13, 7:15].copy()
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", True)
    monkeypatch.setattr(matcher, "_MATCH_CACHE", matcher.OrderedDict())
    expected = matcher.best_match(screen, template)
    matcher._MATCH_CACHE.clear()
    probe = MatchProbe(content=True)
    probe.install(monkeypatch)
    assert matcher.best_match(screen, template) == expected
    assert matcher.best_match(screen.copy(), template.copy()) == expected
    matcher.scan_unique_template(screen, template, 0.95)
    counts = probe.report()["counts"]
    assert counts["best_match/hit"] == 1
    assert counts["best_match/miss"] == 1
    assert counts["best_match/matchTemplate/calls"] == 1
    assert counts["_strict_scan_response/matchTemplate/calls"] == 1
    assert counts["content_repeat_calls"] == 1
    assert counts["hash_input_bytes"] == 2 * (screen.nbytes + template.nbytes)
    assert probe.report()["content_probe_ns"] > 0


def test_probe_tracks_noncontiguous_hash_and_disabled_cache(monkeypatch):
    rng = np.random.default_rng(52)
    source = rng.integers(0, 256, (20, 30, 3), dtype=np.uint8)
    search = source[:, :20]
    template = source[:5, :5].copy()
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", True)
    monkeypatch.setattr(matcher, "_MATCH_CACHE", matcher.OrderedDict())
    probe = MatchProbe()
    probe.install(monkeypatch)
    matcher.best_match(search, template)
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", False)
    matcher.best_match(search, template)
    assert probe.counts["hash_noncontiguous_input_bytes"] == search.nbytes
    assert probe.counts["best_match/disabled"] == 1
    assert probe.counts["best_match/miss"] == 1
    assert probe.report()["content_keys"] == 0


def test_probe_content_capacity_and_errors_do_not_skip_real_calls(monkeypatch):
    probe = MatchProbe(content=True, max_keys=1)
    probe.install(monkeypatch)
    image = np.arange(100, dtype=np.uint8).reshape(10, 10)
    template = image[:3, :3].copy()
    cv2.matchTemplate(image, template, cv2.TM_CCOEFF_NORMED)
    cv2.matchTemplate(image + 1, template, cv2.TM_CCOEFF_NORMED)
    cv2.matchTemplate(image, template, cv2.TM_CCOEFF_NORMED)
    assert probe.counts["content_untracked_capacity"] == 1
    assert probe.counts["content_repeat_calls"] == 1
    assert probe.counts["unattributed/matchTemplate/calls"] == 3
    failing = probe.wrap("best_match", lambda: (_ for _ in ()).throw(ValueError("bad")))
    with pytest.raises(ValueError, match="bad"):
        failing()
    assert probe.counts["best_match/error"] == 1
    assert not probe.stack
