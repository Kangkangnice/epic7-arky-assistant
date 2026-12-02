import numpy as np
import pytest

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


def test_shadow_budget_counts_duplicates_before_distinct_limit():
    rng = np.random.default_rng(31)
    template = rng.integers(0, 256, (12, 14, 3), dtype=np.uint8)
    frame = rng.integers(0, 256, (50, 60, 3), dtype=np.uint8)
    frame[5:17, 7:21] = template
    args = ("known", frame, template, 0.95)
    observer = ReplayObserver(limit=1)
    with matcher.observe_match_results(observer.observe):
        matcher.best_match_with_fallback(*args)
        matcher.best_match_with_fallback(*args)
        matcher.best_match_with_fallback("new", frame, template, 0.95)
    assert observer.counts["both_hit"] == 1
    assert observer.counts["duplicate"] == 1
    assert observer.counts["budget_skipped"] == 1
    assert observer.timing()["observations"] == 1


def test_shadow_distinguishes_both_no_hit_from_positive_agreement():
    rng = np.random.default_rng(88)
    template = rng.integers(0, 256, (12, 14, 3), dtype=np.uint8)
    frame = rng.integers(0, 256, (50, 60, 3), dtype=np.uint8)
    observer = ReplayObserver()
    with matcher.observe_match_results(observer.observe):
        matcher.best_match_with_fallback("missing", frame, template, 0.99)
    assert observer.counts["agreement"] == 1
    assert observer.counts["both_no_hit"] == 1
    assert observer.counts["both_hit"] == 0

def test_entry_coverage_counts_direct_and_repeated_without_shadow_recursion():
    rng = np.random.default_rng(55)
    template = rng.integers(0, 256, (12, 16, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (70, 120, 3), dtype=np.uint8)
    screen[5:17, 10:26] = template
    screen[40:52, 85:101] = template
    original = matcher.find_template(screen, template, 0.95)
    repeated = matcher.find_all_templates(screen, template, 0.95, min_gap=20)
    assert original is not None and len(repeated) == 2
    fallback = ReplayObserver()
    direct = ReplayObserver()
    with (matcher.matching_backend("pc"),
          matcher.observe_match_entries() as coverage,
          matcher.observe_match_results(fallback.observe, direct_observer=direct.observe_direct)):
        assert matcher.find_template(screen, template, 0.95) == original
        assert matcher.find_all_templates(screen, template, 0.95, min_gap=20) == repeated
        matcher.locate_with_fallback("control", screen, template, 0.95)
        matcher.find_best_template(screen, template)
        matcher.best_match(screen, template)
        matcher.scan_unique_template(screen, template, 0.95)
    report = coverage.report()
    assert report["api_counts"] == {
        "find_template": 1, "find_all_templates": 1, "locate_with_fallback": 1,
        "find_best_template": 1, "best_match": 1, "scan_unique_template": 1,
    }
    assert len(report["sites"]) == 6 and report["unrecorded_calls"] == 0
    assert all(site["backend"] == "pc" for site in report["sites"])
    assert direct.counts["legacy_only"] == 1
    assert fallback.counts["legacy_only"] == 1
    assert direct.rows[0]["name"].startswith("direct:")


def test_entry_coverage_is_bounded_and_nested():
    rng = np.random.default_rng(9)
    template = rng.integers(0, 256, (12, 16, 3), dtype=np.uint8)
    with matcher.observe_match_entries(max_sites=1) as outer:
        matcher.find_template(template, template, 0.95)
        with matcher.observe_match_entries() as inner:
            matcher.find_all_templates(template, template, 0.95)
        matcher.find_best_template(template, template)
    matcher.find_template(template, template, 0.95)
    assert outer.report()["api_counts"] == {"find_template": 1, "find_best_template": 1}
    assert outer.report()["unrecorded_calls"] == 1
    assert inner.report()["api_counts"] == {"find_all_templates": 1}

def test_score_measurement_is_not_a_unique_target_or_shadow_disagreement():
    rng = np.random.default_rng(24)
    template = rng.integers(0, 256, (12, 16, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (70, 120, 3), dtype=np.uint8)
    screen[5:17, 10:26] = template
    screen[40:52, 85:101] = template
    direct = ReplayObserver()
    with (matcher.observe_match_entries() as coverage,
          matcher.observe_match_results(direct.observe, direct_observer=direct.observe_direct)):
        score = matcher.measure_template_score(screen, template)
        scan = matcher.scan_unique_template(screen, template, 0.95)
    assert score is not None and score >= 0.95
    assert scan.rejection == "multiple_peaks"
    assert direct.counts["calls"] == 0
    assert coverage.report()["api_counts"] == {
        "measure_template_score": 1, "scan_unique_template": 1,
    }


def test_score_measurement_keeps_low_scores_and_rejects_missing_nonfinite(monkeypatch):
    image = np.zeros((30, 40, 3), dtype=np.uint8)
    for match in (None, matcher.Match((1, 1), float("nan")),
                  matcher.Match((1, 1), float("inf")), matcher.Match((1, 1), float("-inf"))):
        monkeypatch.setattr(matcher, "find_best_template", lambda *a, match=match, **kw: match)
        assert matcher.measure_template_score(image, image) is None
    monkeypatch.setattr(matcher, "find_best_template",
                        lambda *a, **kw: matcher.Match((1, 1), -0.25))
    assert matcher.measure_template_score(image, image) == -0.25

def test_competing_peaks_compare_classes_at_same_location():
    rng = np.random.default_rng(67)
    a = rng.integers(0, 256, (12, 16, 3), dtype=np.uint8)
    b = rng.integers(0, 256, (12, 16, 3), dtype=np.uint8)
    screen = rng.integers(0, 256, (80, 120, 3), dtype=np.uint8)
    screen[5:17, 10:26] = a
    screen[50:62, 80:96] = b
    with matcher.observe_match_entries() as coverage:
        peaks = matcher.scan_competing_templates(
            screen, (a, b), 0.95, suppression_radius=(20, 20),
        )
    assert coverage.report()["api_counts"] == {"scan_competing_templates": 1}
    by_origin = dict(peaks)
    assert set(by_origin) == {(10, 5), (80, 50)}
    assert by_origin[(10, 5)][0] >= 0.95 > by_origin[(10, 5)][1]
    assert by_origin[(80, 50)][1] >= 0.95 > by_origin[(80, 50)][0]


def test_competing_peaks_reject_invalid_class_not_empty_shelf(monkeypatch):
    image = np.zeros((30, 40, 3), dtype=np.uint8)
    template = image[:10, :10]
    for value in (float("nan"), float("inf"), float("-inf")):
        responses = iter((np.ones((21, 31), dtype=np.float32),
                          np.full((21, 31), value, dtype=np.float32)))
        monkeypatch.setattr(matcher.cv2, "matchTemplate", lambda *a, responses=responses, **kw: next(responses))
        with pytest.raises(matcher.InvalidVisualMeasurement, match="Nonfinite"):
            matcher.scan_competing_templates(
                image, (template, template), 0.95, suppression_radius=(20, 20),
            )
