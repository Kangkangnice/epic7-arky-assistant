"""以四个 Windows runner 并行执行完整 pytest 收集。"""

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


def partition(nodeids, timings):
    """按文件保留 fixture 局部性，优先分配预计耗时最长的文件。"""
    groups = defaultdict(list)
    seen = set()
    for nodeid in nodeids:
        if nodeid in seen:
            raise ValueError(f"重复收集用例：{nodeid}")
        seen.add(nodeid)
        groups[nodeid.split("::", 1)[0]].append(nodeid)
    if len(groups) < SHARDS:
        raise ValueError("测试文件不足四组")

    def observed(path):
        val = timings.get(path, timings.get(Path(path).name))
        if isinstance(val, (int, float)) and math.isfinite(val) and val >= 0:
            return float(val)
        return None

    supported = [(secs + 0.3) / len(ids) for path, ids in groups.items()
                 if (secs := observed(path)) is not None]
    typical = max(0.05, median(supported)) if supported else 0.1
    weighted = []
    for path, ids in groups.items():
        seconds = observed(path)
        weighted.append(((len(ids) * typical if seconds is None else seconds) + 0.3, path))
    totals = [0.0] * SHARDS
    assignments = [set() for _ in totals]
    for weight, path in sorted(weighted, key=lambda pair: (-pair[0], pair[1])):
        index = min(range(SHARDS), key=lambda shard: (totals[shard], shard))
        assignments[index].update(groups[path])
        totals[index] += weight
    return tuple(assignments)


class Shard:
    def __init__(self, index, timings):
        self.index = index
        self.timings = timings
        self.all_ids = []
        self.selected = set()
        self.finished = set()

    def pytest_collection_modifyitems(self, config, items):
        self.all_ids = [item.nodeid for item in items]
        self.selected = partition(self.all_ids, self.timings)[self.index - 1]
        excluded = [item for item in items if item.nodeid not in self.selected]
        config.hook.pytest_deselected(items=excluded)
        items[:] = [item for item in items if item.nodeid in self.selected]

    def pytest_runtest_logreport(self, report):
        if report.when == "teardown":
            self.finished.add(report.nodeid)


def run(index, manifest):
    import pytest

    revision, key = current_identity()
    if not key:
        raise ValueError("无法确认 Windows 测试环境指纹")
    if manifest.name != f"shard-{index}.json" or manifest.exists():
        raise ValueError("必须使用本轮专用的 shard-N.json 路径")
    if os.environ.get("GITHUB_SHA") and revision != os.environ["GITHUB_SHA"]:
        raise ValueError("分片检出的提交与事件候选不一致")
    timing = ROOT / "tools" / "test_timing" / "per_file_seconds.json"
    timings = json.loads(timing.read_text(encoding="utf-8"))
    shard = Shard(index, timings.get("timings", timings))
    result = pytest.main(["-q", "--durations=10", str(ROOT / "tests")], plugins=[shard])
    if result != pytest.ExitCode.OK:
        return int(result)
    if not shard.selected or shard.selected != shard.finished:
        raise ValueError("分片未实际结束全部预定用例")
    record = {"shard": index, "revision": revision, "key": key,
              "all_count": len(shard.all_ids), "all_digest": inventory_digest(shard.all_ids),
              "nodeids": sorted(shard.finished)}
    manifest.parent.mkdir(parents=True, exist_ok=True)
    with manifest.open("x", encoding="utf-8") as output:
        json.dump(record, output, ensure_ascii=True)
    return 0


def verify(directory, expected_key=None, expected_revision=None):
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
        if (type(index) is not int or not 1 <= index <= SHARDS or index in indices
                or path.name != f"shard-{index}.json"):
            raise ValueError(f"无效或重复的分片编号：{path.name}")
        if (not isinstance(revision, str) or not SHA.fullmatch(revision)
                or not isinstance(key, str) or not DIGEST.fullmatch(key)
                or not isinstance(digest, str) or not DIGEST.fullmatch(digest)
                or type(count) is not int or count < SHARDS):
            raise ValueError(f"无效的候选身份或收集指纹：{path.name}")
        if ((expected_revision is not None and revision != expected_revision)
                or (expected_key is not None and key != expected_key)):
            raise ValueError(f"分片与工作流候选或环境不一致：{path.name}")
        if not isinstance(nodeids, list) or not nodeids or any(not isinstance(n, str) or not n for n in nodeids):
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
    verify_cmd = commands.add_parser("verify")
    verify_cmd.add_argument("--directory", type=Path, required=True)
    verify_cmd.add_argument("--expected-key")
    args = parser.parse_args()
    try:
        if args.command == "run":
            return run(args.shard, args.manifest)
        count = verify(args.directory, args.expected_key, os.environ.get("GITHUB_SHA"))
        print(f"四组覆盖完整：共 {count} 个用例，无重复")
        return 0
    except (OSError, ValueError) as error:
        print(f"全量分片校验失败：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
