import numpy as np

from auto_game_unified.core import matcher
from auto_game_unified.tools.vision_shadow_replay import ReplayObserver


def test_shadow_hook_does_not_replace_legacy_candidate():
    rng = np.random.default_rng(99)
    template = rng.integers(0, 256, (12, 16, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (45, 80, 3), dtype=np.uint8)
    screen[10:22, 10:26] = template
    screen[27:39, 50:66] = template
    arguments = ("same_name", screen, template, 0.95, (0, 0, 80, 45), (80, 45))
    original = matcher.best_match_with_fallback(*arguments)
    assert original is not None
    journal = ReplayObserver()
    with matcher.observe_match_results(journal.observe):
        assert matcher.best_match_with_fallback(*arguments) == original
        assert matcher.best_match_with_fallback(*arguments) == original
    assert matcher.best_match_with_fallback(*arguments) == original
    assert journal.counts["calls"] == 2
    assert journal.counts["duplicate"] == 1
    assert journal.counts["legacy_only"] == 1
    assert journal.rows[0]["session"]["rejection"] == "multiple_peaks"


def test_shadow_observer_is_scoped_and_nested():
    rng = np.random.default_rng(11)
    template = rng.integers(0, 256, (10, 10, 3), dtype=np.uint8)
    args = ("example", template, template, 0.95)
    a = ReplayObserver()
    b = ReplayObserver()
    with matcher.observe_match_results(a.observe):
        matcher.best_match_with_fallback(*args)
        with matcher.observe_match_results(b.observe):
            matcher.best_match_with_fallback(*args)
        matcher.best_match_with_fallback(*args)
    assert a.counts["calls"] == 2
    assert b.counts["calls"] == 1
    assert a.counts["agreement"] == 1
    assert b.counts["agreement"] == 1
