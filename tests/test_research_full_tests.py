"""Research scheduler must preserve complete partitions and exact outcome identity."""
import json

import pytest

from auto_game_unified.tools import research_full_tests as research


def test_packing_covers_files_once_and_respects_workers():
    targets = [f"auto_game_unified/tests/test_sample_{n}.py" for n in range(35)]
    weights = {f"test_sample_{n}.py": float(n % 11) for n in range(35)}
    for workers in (2, 4):
        waves = research.plan(targets, workers, weights)
        research.validate_partition(targets, waves, workers)
        assert waves == research.plan(targets, workers, weights)
        assert len(waves) == 1 and len(waves[0]) == workers
        assert all(group == sorted(group) for group in waves[0])
    assert research.plan(targets, 1, weights) == [[[f"{research.check.PACKAGE}/tests"]]]


def test_reject_lost_duplicate_and_empty_bundles():
    targets = ["a", "b"]
    for bad in ([[["a"]]], [[["a", "b", "b"]]], [[["a"], ["b"], []]]):
        with pytest.raises(ValueError):
            research.validate_partition(targets, bad, 2)


def test_outcome_identity_is_not_only_pass_count():
    baseline = dict(collection_digest="c", reports_digest="r", junit_digest="j",
                    subtests=3, collected_count=5, report_count=15, junit_count=5)
    assert research.same_outcomes(baseline, dict(baseline))
    for key in baseline:
        changed = dict(baseline)
        changed[key] = "different"
        assert not research.same_outcomes(baseline, changed)


def test_ledger_digest_preserves_subtest_identity_and_multiplicity(tmp_path):
    row = {"node": "test_x.py::test_a", "phase": "call", "outcome": "passed",
           "type": "SubtestReport", "context": {"i": 1}}
    another = dict(row, context={"i": 2})
    path = tmp_path / "reports.jsonl"
    path.write_text("\n".join(json.dumps(x) for x in [row, another]), encoding="utf-8")
    one = research.read_reports(tmp_path)
    path.write_text("\n".join(json.dumps(x) for x in [another, row]), encoding="utf-8")
    assert research.digest(one) == research.digest(research.read_reports(tmp_path))
    path.write_text("\n".join(json.dumps(x) for x in [row, row]), encoding="utf-8")
    assert research.digest(one) != research.digest(research.read_reports(tmp_path))


def test_native_desktop_family_stays_together_in_lexical_order():
    targets = ["test_desktop_qqbot_dialog.py", "test_desktop_qt_arky.py",
               "test_desktop_preflight.py", "test_v65_desktop_window.py",
               "test_heavy.py", "test_other.py"]
    weights = dict.fromkeys(targets, 10.0)
    waves = research.plan(targets, 2, weights)
    group = next(g for g in waves[0] if targets[0] in g)
    assert set(targets[:4]) <= set(group)
    assert group == sorted(group)
