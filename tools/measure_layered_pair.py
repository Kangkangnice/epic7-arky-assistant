"""Same-machine paired comparison of the layered route candidate.

Compare the original shared nodes separately from candidate-only proof costs.
No test selection changes to the official full gate; no full-suite approval.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time
from xml.etree import ElementTree


def cases(path):
    result = []
    for item in ElementTree.parse(path).getroot().iter("testcase"):
        status = next((tag for tag in ("failure", "error", "skipped")
                       if item.find(tag) is not None), "passed")
        reason = item.find("skipped")
        result.append({
            "key": [item.get("classname"), item.get("name")],
            "status": status,
            "skip_reason": reason.get("message", "") if reason is not None else "",
            "seconds": float(item.get("time", "0")),
        })
    return result


def outcome(rows):
    return Counter((tuple(row["key"]), row["status"], row["skip_reason"]) for row in rows)


def compare(reports):
    original = [report for report in reports if report["side"] == "original"]
    candidate = [report for report in reports if report["side"] == "candidate"]
    if len(original) != 2 or len(candidate) != 2:
        raise ValueError("Need two complete paired rounds")
    old_keys = {tuple(row["key"]) for row in original[0]["cases"]}
    new_keys = {tuple(row["key"]) for row in candidate[0]["cases"]}
    errors = []
    if not old_keys or not old_keys <= new_keys:
        errors.append("Original nodes missing or empty")
    reference = outcome(original[0]["cases"])
    for report in reports:
        if report["exit_code"] != 0:
            errors.append(f"{report['side']} nonzero exit")
        common = [row for row in report["cases"] if tuple(row["key"]) in old_keys]
        if outcome(common) != reference:
            errors.append(f"{report['side']} original outcomes differ")
        if any(row["status"] != "passed" for row in report["cases"] if tuple(row["key"]) not in old_keys):
            errors.append("Candidate-only proof not passed")
        report["common_seconds"] = sum(row["seconds"] for row in common)
        report["additional_seconds"] = sum(row["seconds"] for row in report["cases"]
                                           if tuple(row["key"]) not in old_keys)
    if outcome(candidate[0]["cases"]) != outcome(candidate[1]["cases"]):
        errors.append("Candidate outcomes differ between rounds")
    return {
        "status": "comparable" if not errors else "failed",
        "errors": errors,
        "original_node_keys": len(old_keys),
        "candidate_only_node_keys": len(new_keys - old_keys),
        "missing_node_keys": sorted(old_keys - new_keys),
        "common_seconds_pairs": [[a["common_seconds"], b["common_seconds"]]
                                 for a, b in zip(original, candidate, strict=True)],
        "wall_seconds_pairs": [[a["wall_seconds"], b["wall_seconds"]]
                               for a, b in zip(original, candidate, strict=True)],
        "candidate_proof_seconds": [b["additional_seconds"] for b in candidate],
        "common_median_saving_seconds": statistics.median(
            a["common_seconds"] - b["common_seconds"]
            for a, b in zip(original, candidate, strict=True)),
        "reports": reports,
    }


def run_one(side, root, label, output):
    folder = output / label
    folder.mkdir()
    xml = folder / "junit.xml"
    env = dict(os.environ)
    for key in ("PYTEST_ADDOPTS", "PYTHONPATH", "EPIC7_REPLAY_VISION_CACHE",
                "EPIC7_TEST_COLLECTION", "EPIC7_PYTEST_METRICS", "EPIC7_TEST_FIXTURE_CACHE",
                "EPIC7_TEST_TRIM_WS", "EPIC7_MATCH_CACHE", "EPIC7_LOCAL_EVIDENCE_ROOT",
                "EPIC7_REQUIRE_LOCAL_EVIDENCE"):
        env.pop(key, None)
    env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
               EPIC7_TEST_FIXTURE_CACHE_MIB="128")
    prefix = "auto_game_unified/tests"
    targets = [
        f"{prefix}/test_penguin_purchase.py",
        f"{prefix}/test_epic7_penguin_purchase.py",
        f"{prefix}/test_shared_pc_business_replay.py::test_penguin_purchase_default_fifty_receipt_and_closeout",
    ]
    if side == "candidate":
        targets.append(f"{prefix}/test_route_evidence.py")
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
               f"--basetemp={folder / 'pytest-temp'}", f"--junitxml={xml}", *targets]
    started = time.perf_counter()
    result = subprocess.run(command, cwd=root.parent, env=env, check=False,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    elapsed = time.perf_counter() - started
    log = result.stdout.decode("utf-8", errors="replace")
    (folder / "pytest.log").write_text(log, encoding="utf-8")
    print(log, flush=True)
    return {
        "side": side, "run": label, "exit_code": result.returncode, "wall_seconds": elapsed,
        "cases": cases(xml) if xml.exists() else [],
        "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    roots = {"original": args.original.resolve(), "candidate": args.candidate.resolve()}
    if any(root.name != "auto_game_unified" for root in roots.values()):
        raise ValueError("Both worktrees must preserve the production package name")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    reports = []
    for index, side in enumerate(("original", "candidate", "candidate", "original")):
        reports.append(run_one(side, roots[side], f"{index + 1}-{side}", output))
    report = compare(reports)
    (output / "comparison.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("[layered-pair] " + json.dumps({key: value for key, value in report.items()
                                         if key != "reports"}), flush=True)
    return 0 if report["status"] == "comparable" else 1


if __name__ == "__main__":
    raise SystemExit(main())
