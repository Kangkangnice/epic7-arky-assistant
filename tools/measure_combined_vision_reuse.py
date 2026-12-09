"""Same-runner full-suite comparison of the three validated test-only candidates.

The serial fallback is used until the parallel research harness is qualified.
Off/reuse/verify use identical collection and the same three plugin modules.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
from time import perf_counter
from xml.etree import ElementTree

from auto_game_unified.tools import check


def outcomes(path):
    rows = Counter()
    for case in ElementTree.parse(path).getroot().iter("testcase"):
        status, reason = "passed", ""
        for tag in ("failure", "error", "skipped"):
            child = case.find(tag)
            if child is not None:
                status, reason = tag, child.get("message", "")
                break
        rows[(case.get("classname"), case.get("name"), status, reason)] += 1
    if not rows:
        raise RuntimeError("No JUnit nodes")
    if any(k[2] in ("failure", "error") for k in rows):
        raise RuntimeError("Failed JUnit node")
    return rows


def run(output, label, mode, targets):
    temp = output / (label + "-pytest")
    metrics = output / (label + "-metrics.json")
    stats_paths = {name: output / (label + "-" + name + ".json")
                   for name in ("source", "ladder", "strict")}
    log = output / (label + ".log")
    env = check._pytest_env()
    env.update({
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
        "EPIC7_MATCH_CACHE": "1", "EPIC7_TEST_FIXTURE_CACHE": "1",
        "EPIC7_TEST_FIXTURE_CACHE_MIB": "128", "EPIC7_TEST_TRIM_WS": "1",
        "EPIC7_PYTEST_METRICS": str(metrics),
        "EPIC7_STRICT_PEAK_STATS": str(stats_paths["strict"]),
        "EPIC7_SOURCE_MATCH_STATS": str(stats_paths["source"]),
        "EPIC7_LADDER_PREPARATION_STATS": str(stats_paths["ladder"]),
        "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
        "EPIC7_RELEASE_PERF": "off",
    })
    cmd = check._pytest_command([sys.executable], temp, targets)
    cmd = cmd[:-len(targets)] + [
        "-p", "auto_game_unified.tests.source_match_trial", "--source-match=" + mode,
        "-p", "auto_game_unified.tests.ladder_preparation_trial", "--ladder-preparation=" + mode,
        "-p", "auto_game_unified.tests.strict_peak_trial", "--strict-peaks=" + mode,
    ] + targets
    print("[full-combined-start] " + label, flush=True)
    started = perf_counter()
    with log.open("w", encoding="utf-8") as sink:
        code = subprocess.run(cmd, cwd=check.WORKSPACE, env=env,
                              stdout=sink, stderr=subprocess.STDOUT).returncode
    seconds = perf_counter() - started
    if code:
        print(log.read_text(encoding="utf-8", errors="replace")[-18000:], flush=True)
        raise RuntimeError(f"{label}: pytest exit={code}")
    cases = outcomes(temp / "junit.xml")
    counts = Counter()
    for row, count in cases.items():
        counts[row[2]] += count
    summary = log.read_text(encoding="utf-8", errors="replace")
    subtests = re.findall(r"(\d+) subtests passed", summary)
    if not subtests:
        raise RuntimeError(f"{label}: no subtest total")
    process = json.loads(metrics.read_text(encoding="utf-8"))
    candidate_stats = {}
    if mode != "off":
        candidate_stats = {name: json.loads(path.read_text(encoding="utf-8"))
                           for name, path in stats_paths.items()}
        for name, hit_key, verified_key in (
                ("source", "hits", "verified"),
                ("ladder", "prepare_hits", "prepare_verified"),
                ("strict", "hits", "verified")):
            counts_for_plugin = candidate_stats[name]["stats"]
            hits = counts_for_plugin.get(hit_key, 0)
            if hits <= 0:
                raise RuntimeError(f"Candidate not exercised: {name}")
            if mode == "verify" and hits != counts_for_plugin.get(verified_key, 0):
                raise RuntimeError(f"Unverified hits: {name}")
        ladder = candidate_stats["ladder"]["stats"]
        if mode == "verify" and ladder.get("resize_hits", 0) != ladder.get("resize_verified", 0):
            raise RuntimeError("Unverified ladder resize hits")
    report = {
        "label": label, "mode": mode, "seconds": seconds,
        "nodes": sum(cases.values()), "outcomes": dict(counts),
        "outcomes_sha256": hashlib.sha256(json.dumps(sorted(cases.items())).encode()).hexdigest(),
        "subtests": int(subtests[-1]), "metrics": process, "plugins": candidate_stats,
        "command": cmd,
    }
    (output / (label + "-report.json")).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("[full-combined-result] " + json.dumps({k: v for k, v in report.items()
          if k != "command"}), flush=True)
    return report


def compare(rows):
    first = rows[0]
    if any((r["outcomes_sha256"], r["subtests"]) !=
           (first["outcomes_sha256"], first["subtests"]) for r in rows):
        raise RuntimeError("Full node outcomes or subtests changed")
    off = statistics.median(r["seconds"] for r in rows if r["mode"] == "off")
    reuse = statistics.median(r["seconds"] for r in rows if r["mode"] == "reuse")
    peak = max(r["metrics"]["peak_wset_bytes"] for r in rows if r["mode"] == "reuse") / 1024**2
    return {"baseline_seconds": off, "candidate_seconds": reuse,
            "saving_seconds": off - reuse, "saving_percent": 100 * (off - reuse) / off,
            "candidate_peak_wset_mib": peak, "pair_count": len(rows)//2,
            "release_trial_900s": reuse <= 900 and peak <= 400,
            "formal_360s": reuse <= 360 and peak <= 400,
            "positive": reuse < off and peak <= 400,
            "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if sys.platform != "win32" or os.environ.get("PYTEST_ADDOPTS"):
        parser.error("Use Windows without PYTEST_ADDOPTS")
    output = args.output.resolve()
    if output.is_relative_to(check.PACKAGE_DIR) or (output.exists() and any(output.iterdir())):
        parser.error("Output must be new/empty and outside checkout")
    output.mkdir(parents=True, exist_ok=True)
    targets = [f"{check.PACKAGE}/tests/{p.name}"
               for p in sorted((check.PACKAGE_DIR / "tests").glob("test_*.py"))]
    with (output / "dependencies.txt").open("w", encoding="utf-8") as sink:
        subprocess.run([sys.executable, "-m", "pip", "freeze"], stdout=sink, check=True)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=check.PACKAGE_DIR,
                                   text=True).strip()
    (output / "environment.json").write_text(json.dumps({
        "python": sys.version, "sha": head, "targets": targets,
        "cache_mib": 128, "match_entries": 20000, "trim": True,
    }, indent=2), encoding="utf-8")
    rows = [run(output, "off-1", "off", targets), run(output, "reuse-1", "reuse", targets)]
    result = compare(rows)
    (output / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    # A positive first pair is not enough. Confirm on the same runner with
    # reversed order; a nonpositive/over-budget result stops exploration.
    if result["positive"]:
        rows += [run(output, "reuse-2", "reuse", targets), run(output, "off-2", "off", targets)]
        result = compare(rows)
        result["both_pairs_positive"] = (
            rows[0]["seconds"] > rows[1]["seconds"] and rows[3]["seconds"] > rows[2]["seconds"]
        )
        (output / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    # Broader scope requires exact fresh-result verification across the
    # entire suite, not only the replay subset, before candidate acceptance.
    if result["positive"] and result.get("both_pairs_positive", False):
        verified = run(output, "verify-full", "verify", targets)
        if (verified["outcomes_sha256"], verified["subtests"]) != (
                rows[0]["outcomes_sha256"], rows[0]["subtests"]):
            raise RuntimeError("Full verification outcomes differ")
        # run() has required independently fresh verification of every hit
        # in all three layers, with unchanged node outcomes and subtest count.
        result["full_verified"] = True
        result["verification"] = verified
        (output / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("[full-combined-summary] " + json.dumps({k: v for k, v in result.items()
          if k not in ("rows", "verification")}), flush=True)
    return 0 if result["positive"] and result.get("both_pairs_positive") and result.get("full_verified") else 1


if __name__ == "__main__":
    raise SystemExit(main())
