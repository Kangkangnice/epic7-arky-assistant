"""The experimental full comparison fails closed on different node outcomes."""
import pytest

from auto_game_unified.tools import measure_release_performance as measure


def test_junit_preserves_duplicate_names_status_and_reason(tmp_path):
    xml = tmp_path / "junit.xml"
    xml.write_text(
        '<testsuites><testsuite>'
        '<testcase classname="test_m" name="a"/>'
        '<testcase classname="test_m" name="a"/>'
        '<testcase classname="test_m" name="b"><skipped message="no fixture"/></testcase>'
        '</testsuite></testsuites>', encoding="utf-8")
    result = measure.outcomes(xml)
    assert result[("test_m", "a", "passed", "")] == 2
    assert result[("test_m", "b", "skipped", "no fixture")] == 1
    assert measure.subtests("4313 passed, 74 skipped, 1357 subtests passed") == 1357
    with pytest.raises(ValueError, match="Missing subtest"):
        measure.subtests("1 passed")


def report(name, seconds, peak, digest="same", subtests=1357):
    return {"variant": name, "seconds": seconds, "outcomes_sha256": digest,
            "subtests_passed": subtests, "metrics": {"peak_wset_bytes": peak * 1024**2}}


def test_paired_summary_uses_max_candidate_memory_and_rejects_changes():
    rows = [report("off-1", 1250, 350), report("candidate-1", 890, 395),
            report("candidate-2", 870, 401), report("off-2", 1270, 355)]
    result = measure.compare(rows)
    assert result["baseline_seconds"] == 1260
    assert result["candidate_seconds"] == 880
    assert result["saving_seconds"] == 380
    assert result["release_trial_900s"] is True
    assert result["existing_400mib_target"] is False
    assert result["positive_net_benefit"] is True
    assert measure.trial_exit_code(result) == 1
    with pytest.raises(ValueError, match="outcomes"):
        measure.compare([rows[0], report("candidate-1", 900, 395, digest="different")])
    with pytest.raises(ValueError, match="subtests"):
        measure.compare([rows[0], report("candidate-1", 900, 395, subtests=1356)])


@pytest.mark.parametrize(
    "seconds, peak, expected",
    [(1000, 399, 1), (999, 399, 0), (1001, 399, 1), (999, 401, 1)],
)
def test_paired_trial_rejects_no_gain_or_over_budget(seconds, peak, expected):
    result = measure.compare([report("off-1", 1000, 350),
                              report("candidate-1", seconds, peak)])
    assert measure.trial_exit_code(result) == expected
    # 900s is an aspirational trial target, not a changed formal gate.
    assert result["release_trial_900s"] is False


def test_incremental_popup_is_the_only_changed_setting():
    baseline, candidate = measure.select_settings("off", False, False, False, True)
    assert baseline == ("reuse", "reuse", "reuse", "off")
    assert candidate == ("reuse", "reuse", "reuse", "reuse")
    with pytest.raises(ValueError, match="do not mix"):
        measure.select_settings("reuse", False, False, False, True)
    assert measure.select_settings("reuse", True, True, True, False) == (
        ("off", "off", "off", "off"), candidate)
    result = measure.compare([report("baseline-1", 1000, 350),
                              report("candidate-1", 980, 360)])
    assert result["saving_seconds"] == 20
    assert measure.trial_exit_code(result) == 0
