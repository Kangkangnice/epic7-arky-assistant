"""完整回归分片须不漏、不重，且一致绑定候选和环境。"""

import hashlib
import json
from pathlib import Path

import pytest

from auto_game_unified.tools import full_regression_shards as shards

REVISION = "a" * 40
KEY = "b" * 64
IDS = [f"tests/test_{i}.py::test_case[{j}]" for i in range(8) for j in range(i + 1)]


def test_partition_is_stable_exhaustive_disjoint_and_balanced():
    times = {f"test_{i}.py": 50.0 if i < 4 else 1.0 for i in range(8)}
    split = shards.partition(IDS, times)
    assert split == shards.partition(reversed(IDS), times)
    assert len(split) == 4 and all(split)
    assert set().union(*split) == set(IDS)
    assert sum(map(len, split)) == len(IDS)
    heavy = {f"test_{i}.py" for i in range(4)}
    assert all(len({Path(n.split("::")[0]).name for n in group} & heavy) == 1 for group in split)


def test_duplicate_node_ids_fail_closed():
    with pytest.raises(ValueError, match="重复收集"):
        shards.partition([*IDS, IDS[0]], {})


@pytest.mark.parametrize("defect", ["none", "missing", "lost-test", "duplicate", "wrong-key",
                                    "wrong-digest", "invalid-json", "extra-shard"])
def test_verify_requires_exact_four_shards_and_a_complete_inventory(tmp_path, defect):
    paths = []
    for index, selected in enumerate(shards.partition(IDS, {}), 1):
        path = tmp_path / str(index) / f"shard-{index}.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"shard": index, "revision": REVISION, "key": KEY,
                                    "all_count": len(IDS), "all_digest": shards.inventory_digest(IDS),
                                    "nodeids": sorted(selected)}), encoding="utf-8")
        paths.append(path)
    if defect == "none":
        assert shards.verify(tmp_path, KEY, REVISION) == len(IDS)
        return
    path = paths[0]
    report = json.loads(path.read_text(encoding="utf-8"))
    if defect == "missing":
        path.unlink()
    elif defect == "invalid-json":
        path.write_text("{", encoding="utf-8")
    elif defect == "extra-shard":
        (tmp_path / "shard-1.json").write_text(json.dumps(report), encoding="utf-8")
    else:
        if defect == "lost-test":
            report["nodeids"].pop()
        elif defect == "duplicate":
            report["nodeids"].append(report["nodeids"][0])
        elif defect == "wrong-key":
            report["key"] = "c" * 64
        else:
            report["all_digest"] = "d" * 64
        path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError):
        shards.verify(tmp_path, KEY, REVISION)


def test_real_pytest_shards_include_selected_skips_and_reject_failures(tmp_path, monkeypatch):
    tree = tmp_path / "candidate"
    tests = tree / "tests"
    tests.mkdir(parents=True)
    timing = tree / "tools" / "test_timing" / "per_file_seconds.json"
    timing.parent.mkdir(parents=True)
    timing.write_text("{}", encoding="utf-8")
    for index in range(4):
        (tests / f"test_example_{index}.py").write_text(
            "import pytest\ndef test_pass(): pass\ndef test_skip(): pytest.skip('fixture')\n",
            encoding="utf-8",
        )
    monkeypatch.setattr(shards, "ROOT", tree)
    monkeypatch.setattr(shards, "current_identity", lambda: (REVISION, KEY))
    monkeypatch.setenv("GITHUB_SHA", REVISION)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    reports = tmp_path / "reports"
    for index in range(1, 5):
        assert shards.run(index, reports / f"shard-{index}.json") == 0
    assert shards.verify(reports, KEY, REVISION) == 8
    for path in reports.glob("shard-*.json"):
        report = json.loads(path.read_text(encoding="utf-8"))
        assert set(report["per_file_seconds"]) == {n.split("::", 1)[0] for n in report["nodeids"]}
        assert all(seconds >= 0 for seconds in report["per_file_seconds"].values())
        assert report["timing_unmeasured_nodes"] == 0
        assert report["timing_coverage"] == {
            "all_files": 4, "missing_files": 4, "all_nodes": 8, "missing_nodes": 8,
        }
    for index in range(4):
        (tests / f"test_example_{index}.py").unlink()
        (tests / f"test_new_failure_{index}.py").write_text(
            "def test_failure(): assert False\n", encoding="utf-8",
        )
    rejected = tmp_path / "failed" / "shard-1.json"
    assert shards.run(1, rejected) != 0
    assert not rejected.exists()

@pytest.mark.parametrize("count", [1, 3, 7])
def test_targeted_single_file_executes_every_selected_case_once(tmp_path, monkeypatch, count):
    tree = tmp_path / "auto_game_unified"
    tests = tree / "tests"
    tests.mkdir(parents=True)
    timing = tree / "tools" / "test_timing" / "per_file_seconds.json"
    timing.parent.mkdir(parents=True)
    timing.write_text("{}", encoding="utf-8")
    (tests / f"test_selected_{count}.py").write_text(
        "\n".join(f"def test_case_{n}(): pass" for n in range(count))
        + "\ndef test_not_selected(): assert False\n", encoding="utf-8",
    )
    (tests / "test_unselected.py").write_text("def test_bad(): assert False\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(shards, "ROOT", tree)
    monkeypatch.setattr(shards, "current_identity", lambda: (REVISION, KEY))
    monkeypatch.setenv("GITHUB_SHA", REVISION)
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    targets = [f"auto_game_unified/tests/test_selected_{count}.py::test_case_{n}" for n in range(count)]
    signature = hashlib.sha256(json.dumps(targets, ensure_ascii=True, separators=(",", ":")).encode("ascii")).hexdigest()
    output = tmp_path / "manifests"
    for index in range(1, 5):
        assert shards.run(index, output / f"shard-{index}.json", targets=targets, target_hash=signature) == 0
    assert shards.verify(output, KEY, REVISION, expected_target_hash=signature) == count
    with pytest.raises(ValueError, match="分片类型"):
        shards.verify(output, KEY, REVISION)
    with pytest.raises(ValueError, match="分片类型"):
        shards.verify(output, KEY, REVISION, expected_target_hash="d" * 64)
    (output / "shard-4.json").unlink()
    with pytest.raises(ValueError, match="缺少完整四组"):
        shards.verify(output, KEY, REVISION, expected_target_hash=signature)


def test_targeted_wrong_plan_and_empty_inventory_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(shards, "current_identity", lambda: (REVISION, KEY))
    monkeypatch.setenv("GITHUB_SHA", REVISION)
    targets = ["auto_game_unified/tests/test_unknown.py"]
    with pytest.raises(ValueError, match="定向范围"):
        shards.run(1, tmp_path / "shard-1.json", targets=targets, target_hash="a" * 64)
    with pytest.raises(ValueError, match="未收集到"):
        shards.partition([], {}, targeted=True)


def test_timing_coverage_counts_missing_or_invalid_seed_without_omitting_tests():
    timings = {"test_0.py": 2.0, "test_1.py": -1, "test_2.py": float("nan"),
               "test_3.py": 0.0}
    assert shards.timing_coverage(IDS, timings) == {
        "all_files": 8, "missing_files": 6, "all_nodes": 36, "missing_nodes": 31,
    }
    assert set().union(*shards.partition(IDS, timings)) == set(IDS)


def test_missing_timing_diagnostic_does_not_change_completion_inventory():
    from types import SimpleNamespace

    shard = shards.Shard(1, {})
    shard.pytest_runtest_logreport(SimpleNamespace(nodeid=IDS[0], when="teardown"))
    assert shard.finished == {IDS[0]}
    assert not shard.node_seconds
