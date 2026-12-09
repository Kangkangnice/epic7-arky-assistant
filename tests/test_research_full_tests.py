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


def test_local_profile_refuses_low_memory_and_never_exceeds_two():
    with pytest.raises(RuntimeError, match="at least"):
        research.local_workers(1023, 16, True)
    assert research.local_workers(1024, 16, True) == 1
    assert research.local_workers(3071, 16, True) == 1
    assert research.local_workers(3072, 16, False) == 1
    assert research.local_workers(3072, 1, True) == 1
    assert research.local_workers(3072, 16, True) == 2
    assert research.memory_limits("local", 1) == (512, 1536, 768)
    assert research.memory_limits("local", 2) == (768, 2048, 768)
    with pytest.raises(ValueError):
        research.memory_limits("local", 4)


def test_research_plugin_options_cannot_change_collection():
    plugin = "auto_game_unified.tests.source_match_trial"
    research.validate_plugin_args(["-p", plugin, "--source-match=reuse"])
    for bad in (["-k", "one"], ["--maxfail=1"], ["-p", plugin, "--source-match=no"],
                ["-p", "unknown", "--source-match=reuse"],
                ["-p", plugin, "--source-match=off", "-k", "one"]):
        with pytest.raises(ValueError):
            research.validate_plugin_args(bad)


def test_frozen_plan_requires_full_serial_outcomes(tmp_path):
    targets = ["a", "b"]
    path = tmp_path / "plan.json"
    expected = dict.fromkeys(research.OUTCOME_KEYS, "proof")
    frozen = {"workers": 2, "waves": [[["a"], ["b"]]], "targets": targets,
              "equivalent": True, "serial_outcomes": expected, "profile": "local"}
    path.write_text(json.dumps(frozen), encoding="utf-8")
    assert research.load_plan(path, targets, maximum_workers=2, profile="local") == frozen
    with pytest.raises(ValueError):
        research.load_plan(path, targets, maximum_workers=4, profile="cloud")
    with pytest.raises(RuntimeError):
        research.require_serial_outcomes(frozen, dict(expected, reports_digest="other"))
    frozen.pop("serial_outcomes")
    path.write_text(json.dumps(frozen), encoding="utf-8")
    with pytest.raises(ValueError):
        research.load_plan(path, targets, maximum_workers=2, profile="local")


def test_worker_targets_are_separate_from_formal_gate():
    assert research.RESEARCH_TARGET_SECONDS == {1: 900, 2: 600, 4: 360}
    assert research.RESEARCH_STRETCH_SECONDS == {1: 720, 2: 450, 4: 300}
    assert research.check.PEAK_MEMORY_LIMIT_MB == 400


def test_combined_plugin_evidence_is_independent_and_requires_real_hits(tmp_path):
    active = research.active_plugins(research.combined_args("verify"))
    assert set(active) == set(research.PLUGIN_STATS)
    for option in active:
        _, hit, verified = research.PLUGIN_STATS[option]
        stats = {hit: 3, verified: 3}
        (tmp_path / (option[2:] + ".json")).write_text(
            json.dumps({"mode": "verify", "stats": stats}), encoding="utf-8")
    totals = research.plugin_evidence(tmp_path, active)
    research.validate_plugin_totals(active, totals)
    totals["--strict-peaks"]["verified"] = 2
    with pytest.raises(RuntimeError, match="Unverified"):
        research.validate_plugin_totals(active, totals)
    totals["--strict-peaks"]["verified"] = 3
    totals["--ladder-preparation"]["prepare_hits"] = 0
    with pytest.raises(RuntimeError, match="did not exercise"):
        research.validate_plugin_totals(active, totals)
    assert research.active_plugins(research.combined_args("off")) == {}
