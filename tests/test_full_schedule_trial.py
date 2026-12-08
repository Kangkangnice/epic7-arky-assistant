"""Experimental planner guarantees measured-memory admission and exact coverage."""
from types import SimpleNamespace

import pytest

from auto_game_unified.tools import full_schedule_trial as trial


def test_heavy_and_light_bundles_share_budget_without_losing_files():
    bundles = [
        trial.Bundle(("heavy1.py",), 100, 340),
        trial.Bundle(("heavy2.py",), 90, 320),
        trial.Bundle(("light1.py",), 30, 140),
        trial.Bundle(("light2.py",), 20, 170),
        trial.Bundle(("unknown.py",), 10, None),
    ]
    waves = trial.plan_waves(bundles, 2, 500)
    assert waves == [[bundles[0], bundles[2]], [bundles[1], bundles[3]], [bundles[4]]]
    assert sorted(item.files for wave in waves for item in wave) == sorted(item.files for item in bundles)


def test_unmeasured_and_over_budget_bundles_are_not_admitted_together():
    unknown = trial.Bundle(("unknown.py",), 20, None)
    light = trial.Bundle(("light.py",), 10, 100)
    assert trial.plan_waves([unknown, light], 2, 500) == [[unknown], [light]]
    with pytest.raises(ValueError, match="exceeds budget"):
        trial.plan_waves([trial.Bundle(("large.py",), 1, 501)], 2, 500)
    with pytest.raises(ValueError, match="ceiling"):
        trial.plan_waves([light], 2, 501)


def test_measured_bundle_profiles_must_be_exact_disjoint_file_sets(monkeypatch):
    monkeypatch.setattr(trial.check, "_estimate_seconds", lambda files: dict.fromkeys(files, 1.0))
    profile = {"files": ["a.py", "b.py"], "seconds": 10, "peak_tree_mib": 200}
    bundles = trial.build_bundles({"a.py", "b.py", "c.py"}, [profile])
    assert bundles[0] == trial.Bundle(("a.py", "b.py"), 10, 200)
    assert bundles[1].files == ("c.py",)
    assert bundles[1].peak_tree_mib is None
    with pytest.raises(ValueError, match="overlapping"):
        trial.build_bundles({"a.py", "b.py"}, [profile, profile])


def test_collection_preserves_parameters_and_multiplicity():
    records = [
        {"file": "test_route.py", "nodeid": "tests/test_route.py::test_one[pc::x]"},
        {"file": "test_route.py", "nodeid": "other/test_route.py::test_one[pc::x]"},
    ]
    assert trial.collection_keys(records) == {("test_route.py", "test_one[pc::x]"): 2}


def test_junit_comparison_counts_skips_failures_and_subtest_records(tmp_path):
    xml = tmp_path / "junit.xml"
    xml.write_text(
        '<testsuite><testcase classname="module" name="test_a"/>'
        '<testcase classname="module" name="test_a"/>'
        '<testcase classname="module" name="test_b"><skipped message="missing"/></testcase>'
        '<testcase classname="module" name="test_c"><failure/></testcase></testsuite>',
        encoding="utf-8",
    )
    assert trial.junit_outcomes(xml) == {
        ("module", "test_a", "passed", ""): 2,
        ("module", "test_b", "skipped", "missing"): 1,
        ("module", "test_c", "failure", ""): 1,
    }


def test_tree_sampling_counts_current_rss_not_historical_peak():
    child = SimpleNamespace(pid=2, memory_info=lambda: SimpleNamespace(rss=20, pagefile=50, peak_wset=999))
    parent = SimpleNamespace(pid=1, children=lambda recursive: [child],
                             memory_info=lambda: SimpleNamespace(rss=100, pagefile=200, peak_wset=999))
    second = SimpleNamespace(pid=2, children=lambda recursive: [],
                             memory_info=child.memory_info)
    fake = SimpleNamespace(Process=lambda pid: {1: parent, 2: second}[pid],
                           NoSuchProcess=ProcessLookupError)
    assert trial.sample_tree([SimpleNamespace(pid=1), SimpleNamespace(pid=2)], fake) == (120, 250)


def test_terminal_reports_detect_missing_subtests_even_when_parent_passes(tmp_path):
    from auto_game_unified.tests.report_outcomes import read_results, terminal_records
    import json

    class SubTestReport(SimpleNamespace):
        pass

    ordinary = SimpleNamespace(nodeid="tests/test_route.py::test_one", when="call", outcome="passed")
    first = SubTestReport(nodeid=ordinary.nodeid, when="call", outcome="passed", context="case 1")
    second = SubTestReport(nodeid=ordinary.nodeid, when="call", outcome="passed", context="case 2")
    path = tmp_path / "outcomes.json"
    path.write_text(json.dumps(terminal_records({"passed": [ordinary], "subtests passed": [first, second]})),
                    encoding="utf-8")
    reference = read_results(path)
    path.write_text(json.dumps(terminal_records({"passed": [ordinary], "subtests passed": [first]})),
                    encoding="utf-8")
    candidate = read_results(path)
    assert reference != candidate
    assert sum((reference - candidate).values()) == 1


def test_terminal_outcomes_reject_empty_evidence(tmp_path):
    from auto_game_unified.tests.report_outcomes import read_results

    path = tmp_path / "outcomes.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="Missing"):
        read_results(path)


def test_trial_environment_matches_reference_and_clears_selection(monkeypatch):
    monkeypatch.setattr(trial.check, "_pytest_env", lambda: {
        "PYTEST_ADDOPTS": "-k narrow",
        "EPIC7_REPLAY_VISION_CACHE": "reuse",
        "EPIC7_TEST_TRIM_WS": "1",
    })
    baseline = {
        "platform": trial.platform.platform(),
        "python": trial.sys.version,
        "logical_cpus": trial.os.cpu_count(),
        "runner_image": trial.os.environ.get("ImageVersion"),
        "settings": {
            "EPIC7_TEST_TRIM_WS": "1",
            "EPIC7_TEST_CACHE_STATS": "1",
        },
    }
    env = trial.trial_environment(baseline)
    assert env == {"EPIC7_TEST_TRIM_WS": "1", "EPIC7_TEST_CACHE_STATS": "1"}
    with pytest.raises(ValueError, match="execution environment"):
        trial.trial_environment(dict(baseline, python="another interpreter"))
    with pytest.raises(ValueError, match="cache statistics"):
        trial.trial_environment(dict(baseline, settings={}))
    baseline["settings"]["EPIC7_TEST_TRIM_WS"] = "0"
    with pytest.raises(ValueError, match="test settings"):
        trial.trial_environment(baseline)


@pytest.mark.parametrize("value", [None, True, 0, -1, float("nan"), float("inf"), "1"])
def test_cpu_measurement_rejects_missing_or_invalid_values(value):
    with pytest.raises(ValueError, match="CPU measurement"):
        trial.cpu_seconds({"cpu_seconds": value})


def test_cpu_measurement_preserves_seconds():
    assert trial.cpu_seconds({"cpu_seconds": 2.5}) == 2.5
