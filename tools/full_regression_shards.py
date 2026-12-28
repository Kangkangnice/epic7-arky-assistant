"""以四个 Windows runner 并行执行完整或指定范围的 pytest 收集。"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import re
from statistics import median
import sys

from auto_game_unified.tools.full_regression import current_identity

SHARDS = 4
ROOT = Path(__file__).resolve().parents[1]
SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
DIGEST = re.compile(r"[0-9a-f]{64}")


def inventory_digest(ids):
    payload = json.dumps(sorted(ids), ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def observed_seconds(path, timings):
    val = timings.get(path, timings.get(Path(path).name))
    if isinstance(val, (int, float)) and math.isfinite(val) and val >= 0:
        return float(val)
    return None


def timing_coverage(nodeids, timings):
    files = defaultdict(int)
    for nodeid in nodeids:
        files[nodeid.split("::", 1)[0]] += 1
    missing = {path: count for path, count in files.items()
               if observed_seconds(path, timings) is None}
    return {"all_files": len(files), "missing_files": len(missing),
            "all_nodes": len(nodeids), "missing_nodes": sum(missing.values())}


def partition(nodeids, timings, *, targeted=False):
    """按文件保留 fixture 局部性，优先分配预计耗时最长的文件。"""
    groups = defaultdict(list)
    seen = set()
    for nodeid in nodeids:
        if nodeid in seen:
            raise ValueError(f"重复收集用例：{nodeid}")
        seen.add(nodeid)
        groups[nodeid.split("::", 1)[0]].append(nodeid)
    if len(groups) < SHARDS and not targeted:
        raise ValueError("测试文件不足四组")
    if not seen:
        raise ValueError("未收集到指定测试")
    if targeted and len(groups) < SHARDS:
        # 小范围定向测试按用例均分，使单测试文件也可使用四个 runner。
        assignments = [set() for _ in range(SHARDS)]
        for index, nodeid in enumerate(sorted(seen)):
            assignments[index % SHARDS].add(nodeid)
        return tuple(assignments)

    supported = [(secs + 0.3) / len(ids) for path, ids in groups.items()
                 if (secs := observed_seconds(path, timings)) is not None]
    typical = max(0.05, median(supported)) if supported else 0.1
    weighted = []
    for path, ids in groups.items():
        seconds = observed_seconds(path, timings)
        weighted.append(((len(ids) * typical if seconds is None else seconds) + 0.3, path))
    totals = [0.0] * SHARDS
    assignments = [set() for _ in totals]
    for weight, path in sorted(weighted, key=lambda pair: (-pair[0], pair[1])):
        index = min(range(SHARDS), key=lambda shard: (totals[shard], shard))
        assignments[index].update(groups[path])
        totals[index] += weight
    return tuple(assignments)


class Shard:
    def __init__(self, index, timings, *, targeted=False):
        self.index = index
        self.timings = timings
        self.targeted = targeted
        self.all_ids = []
        self.selected = set()
        self.finished = set()
        self.node_seconds = defaultdict(float)

    def pytest_collection_modifyitems(self, config, items):
        self.all_ids = [item.nodeid for item in items]
        self.selected = partition(self.all_ids, self.timings, targeted=self.targeted)[self.index - 1]
        excluded = [item for item in items if item.nodeid not in self.selected]
        config.hook.pytest_deselected(items=excluded)
        items[:] = [item for item in items if item.nodeid in self.selected]

    def pytest_runtest_logreport(self, report):
        # Base test reports cover setup, call and teardown. Nested subtest
        # reports describe work within call; counting them again overstates it.
        seconds = getattr(report, "duration", None)
        if (type(report).__name__ == "TestReport" and isinstance(seconds, (int, float))
                and math.isfinite(seconds) and seconds >= 0):
            self.node_seconds[report.nodeid] += seconds
        if report.when == "teardown":
            self.finished.add(report.nodeid)


def run(index, manifest, *, targets=None, target_hash=None):
    import pytest

    revision, key = current_identity()
    if not key:
        raise ValueError("无法确认 Windows 测试环境指纹")
    if manifest.name != f"shard-{index}.json" or manifest.exists():
        raise ValueError("必须使用本轮专用的 shard-N.json 路径")
    if os.environ.get("GITHUB_SHA") and revision != os.environ["GITHUB_SHA"]:
        raise ValueError("分片检出的提交与事件候选不一致")
    targeted = targets is not None
    if targeted:
        payload = json.dumps(targets, ensure_ascii=True, separators=(",", ":"))
        if not targets or not target_hash or hashlib.sha256(payload.encode("ascii")).hexdigest() != target_hash:
            raise ValueError("定向范围与计划不一致")
        if len(set(targets)) != len(targets) or any(not isinstance(t, str) or not t.startswith("auto_game_unified/tests/test_") or "\\n" in t or "\\r" in t for t in targets):
            raise ValueError("无效定向测试范围")
    timing = ROOT / "tools" / "test_timing" / "per_file_seconds.json"
    timings = json.loads(timing.read_text(encoding="utf-8"))
    shard = Shard(index, timings.get("timings", timings), targeted=targeted)
    result = pytest.main(["-q", "--durations=10", *(targets if targeted else [str(ROOT / "tests")])], plugins=[shard])
    coverage = timing_coverage(shard.all_ids, shard.timings)
    print(f"[分片权重] 缺少实测权重 {coverage['missing_files']}/{coverage['all_files']} 文件，"
          f"{coverage['missing_nodes']}/{coverage['all_nodes']} 用例；未覆盖文件使用既有估算。")
    # 定向小于四个用例时允许合法空片；必须确实收集到非空的整体范围。
    empty_targeted = targeted and shard.all_ids and not shard.selected and result == pytest.ExitCode.NO_TESTS_COLLECTED
    if result != pytest.ExitCode.OK and not empty_targeted:
        return int(result)
    if not shard.all_ids or (not targeted and not shard.selected) or shard.selected != shard.finished:
        raise ValueError("分片未实际结束全部预定用例")
    record = {"shard": index, "revision": revision, "key": key,
              "all_count": len(shard.all_ids), "all_digest": inventory_digest(shard.all_ids),
              "nodeids": sorted(shard.finished)}
    if targeted:
        record["target_hash"] = target_hash
    else:
        # Diagnostic timing is not part of the gate signature; the same
        # exact four-shard inventory and failure checks above still apply.
        per_file = defaultdict(float)
        measured = shard.finished.intersection(shard.node_seconds)
        for node in sorted(measured):
            per_file[node.split("::", 1)[0]] += shard.node_seconds[node]
        record["timing_unmeasured_nodes"] = len(shard.finished - measured)
        record["per_file_seconds"] = {p: round(seconds, 6) for p, seconds in sorted(per_file.items())}
        record["timing_coverage"] = coverage
    manifest.parent.mkdir(parents=True, exist_ok=True)
    with manifest.open("x", encoding="utf-8") as output:
        json.dump(record, output, ensure_ascii=True)
    return 0


def verify(directory, expected_key=None, expected_revision=None, *, expected_target_hash=None):
    targeted = expected_target_hash is not None
    if targeted and not DIGEST.fullmatch(expected_target_hash):
        raise ValueError("无效定向计划指纹")
    indices, combined = set(), set()
    reference = None
    for path in sorted(directory.rglob("shard-*.json")):
        if path.stat().st_size > 8_000_000:
            raise ValueError(f"分片清单过大：{path.name}")
        row = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(row, dict):
            raise ValueError("无效分片清单")
        index, revision, key = row.get("shard"), row.get("revision"), row.get("key")
        count, digest, nodeids = row.get("all_count"), row.get("all_digest"), row.get("nodeids")
        if row.get("target_hash") != expected_target_hash:
            raise ValueError("分片类型或定向计划指纹不一致")
        if (type(index) is not int or not 1 <= index <= SHARDS or index in indices
                or path.name != f"shard-{index}.json"):
            raise ValueError(f"无效或重复的分片编号：{path.name}")
        if (not isinstance(revision, str) or not SHA.fullmatch(revision)
                or not isinstance(key, str) or not DIGEST.fullmatch(key)
                or not isinstance(digest, str) or not DIGEST.fullmatch(digest)
                or type(count) is not int or count < (1 if targeted else SHARDS)):
            raise ValueError(f"无效的候选身份或收集指纹：{path.name}")
        if ((expected_revision is not None and revision != expected_revision)
                or (expected_key is not None and key != expected_key)):
            raise ValueError(f"分片与工作流候选或环境不一致：{path.name}")
        if not isinstance(nodeids, list) or (not targeted and not nodeids) or any(not isinstance(n, str) or not n for n in nodeids):
            raise ValueError(f"缺少通过的用例清单：{path.name}")
        selected = set(nodeids)
        if len(selected) != len(nodeids) or combined & selected:
            raise ValueError(f"发现重复用例：{path.name}")
        identity = (revision, key, count, digest)
        if reference is not None and identity != reference:
            raise ValueError("四组候选、环境或完整收集范围不一致")
        reference = identity
        combined.update(selected)
        indices.add(index)
    if reference is None or indices != set(range(1, SHARDS + 1)):
        raise ValueError("缺少完整四组测试清单")
    if len(combined) != reference[2] or inventory_digest(combined) != reference[3]:
        raise ValueError("四组通过范围不等于完整收集范围")
    return len(combined)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run_cmd = commands.add_parser("run")
    run_cmd.add_argument("--shard", type=int, choices=range(1, SHARDS + 1), required=True)
    run_cmd.add_argument("--manifest", type=Path, required=True)
    targeted_cmd = commands.add_parser("run-targeted")
    targeted_cmd.add_argument("--shard", type=int, choices=range(1, SHARDS + 1), required=True)
    targeted_cmd.add_argument("--manifest", type=Path, required=True)
    verify_cmd = commands.add_parser("verify")
    verify_cmd.add_argument("--directory", type=Path, required=True)
    verify_cmd.add_argument("--expected-key")
    verify_cmd.add_argument("--expected-target-hash")
    args = parser.parse_args()
    try:
        if args.command == "run":
            return run(args.shard, args.manifest)
        if args.command == "run-targeted":
            targets = json.loads(os.environ["ARKY_TARGETED_PLAN"])
            if not isinstance(targets, list) or any(not isinstance(t, str) for t in targets):
                raise ValueError("无效定向计划")
            return run(args.shard, args.manifest, targets=targets, target_hash=os.environ["ARKY_TARGETED_HASH"])
        count = verify(args.directory, args.expected_key, os.environ.get("GITHUB_SHA"), expected_target_hash=args.expected_target_hash)
        print(f"四组覆盖完整：共 {count} 个用例，无重复")
        return 0
    except (OSError, ValueError, KeyError) as error:
        print(f"回归分片校验失败：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
