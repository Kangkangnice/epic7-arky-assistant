"""完整回归分片须不漏、不重，且一致绑定候选和环境。"""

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
    for index in range(4):
        (tests / f"test_example_{index}.py").unlink()
        (tests / f"test_new_failure_{index}.py").write_text(
            "def test_failure(): assert False\n", encoding="utf-8",
        )
    rejected = tmp_path / "failed" / "shard-1.json"
    assert shards.run(1, rejected) != 0
    assert not rejected.exists()
