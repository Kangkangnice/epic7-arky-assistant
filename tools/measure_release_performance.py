"""Compare selected screened candidates on the whole suite, not a release approval."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess
import sys
from time import perf_counter
from xml.etree import ElementTree

from auto_game_unified.tools import check


def outcomes(path):
    result = Counter()
    for case in ElementTree.parse(path).getroot().iter("testcase"):
        status, reason = "passed", ""
        for tag in ("failure", "error", "skipped"):
            child = case.find(tag)
            if child is not None:
                status, reason = tag, child.get("message", "")
                break
        result[(case.get("classname"), case.get("name"), status, reason)] += 1
    if not result:
        raise ValueError("No JUnit test cases")
    return result


def subtests(log):
    matches = re.findall(r"(\d+) subtests passed", log)
    if not matches:
        raise ValueError("Missing subtest count in pytest summary")
    return int(matches[-1])


def config(match, literal, strict, popup=False):
    return (match, "reuse" if literal else "off", "reuse" if strict else "off",
            "reuse" if popup else "off")


def select_settings(match, literal, strict, popup, incremental_popup):
    if incremental_popup:
        if match != "off" or literal or strict or popup:
            raise ValueError("Incremental popup selects both arms; do not mix other candidate flags")
        return config("reuse", True, True), config("reuse", True, True, True)
    return config("off", False, False), config(match, literal, strict, popup)


def run(root, name, settings, targets):
    match, literal, strict, popup = settings
    basetemp = root / (name + "-pytest")
    metrics = root / (name + "-metrics.json")
    log = root / (name + ".log")
    env = check._pytest_env()
    env.update({
        "EPIC7_RELEASE_PERF": match,
        "EPIC7_MATCH_CACHE": "1",
        "EPIC7_TEST_TRIM_WS": "1",
        "EPIC7_TEST_FIXTURE_CACHE": "1",
        "EPIC7_TEST_FIXTURE_CACHE_MIB": "128",
        "EPIC7_PYTEST_METRICS": str(metrics),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "EPIC7_POPUP_LADDER_ROWS": "",
    })
    cmd = check._pytest_command([sys.executable], basetemp, targets)
    # Identical plugin imports in both variants, no pytest selection filters.
    cmd = cmd[:-len(targets)] + [
        "-p", "auto_game_unified.tests.literal_reuse_screen",
        "-p", "auto_game_unified.tests.strict_reuse_screen",
        "-p", "auto_game_unified.tests.popup_ladder_screen",
        "--literal-reuse=" + literal, "--strict-reuse=" + strict,
        "--popup-ladder=" + popup,
    ] + targets
    print(f"[paired-full] {name}: {settings}; log={log}", flush=True)
    started = perf_counter()
    with log.open("w", encoding="utf-8", errors="replace") as sink:
        exitcode = subprocess.run(cmd, cwd=check.WORKSPACE, env=env,
                                  stdout=sink, stderr=subprocess.STDOUT).returncode
    seconds = perf_counter() - started
    print(f"[paired-full] {name}: {seconds:.2f}s exit={exitcode}", flush=True)
    if exitcode != 0:
        raise RuntimeError(f"{name} failed; inspect {log}")
    cases = outcomes(basetemp / "junit.xml")
    if any(key[2] in ("error", "failure") for key in cases):
        raise RuntimeError(f"{name}: failing JUnit results")
    counts = Counter()
    for key, count in cases.items():
        counts[key[2]] += count
    serialized = json.dumps(sorted(cases.items()), ensure_ascii=False).encode("utf-8")
    report = {
        "variant": name, "settings": settings, "seconds": seconds,
        "exit": exitcode, "outcomes": dict(counts),
        "outcomes_sha256": hashlib.sha256(serialized).hexdigest(),
        "subtests_passed": subtests(log.read_text(encoding="utf-8", errors="replace")),
        "metrics": json.loads(metrics.read_text(encoding="utf-8")),
    }
    if not all(k in report["metrics"] for k in
               ("peak_wset_bytes", "peak_commit_bytes", "cpu_seconds", "page_faults")):
        raise ValueError("Incomplete Windows process metrics")
    (root / (name + "-report.json")).write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def compare(reports):
    reference = reports[0]
    if any((r["outcomes_sha256"], r["subtests_passed"]) !=
           (reference["outcomes_sha256"], reference["subtests_passed"])
           for r in reports[1:]):
        raise ValueError("Full node outcomes or subtests differ")
    baseline = statistics.median(r["seconds"] for r in reports if r["variant"].startswith(("off", "baseline")))
    candidate = statistics.median(r["seconds"] for r in reports if r["variant"].startswith("candidate"))
    peak = max(r["metrics"]["peak_wset_bytes"] for r in reports
               if r["variant"].startswith("candidate")) / 1024**2
    return {
        "baseline_seconds": baseline, "candidate_seconds": candidate,
        "saving_seconds": baseline - candidate,
        "saving_percent": 100 * (baseline - candidate) / baseline,
        "positive_net_benefit": candidate < baseline,
        "candidate_peak_wset_mib": peak,
        "release_trial_900s": candidate <= 900,
        "existing_400mib_target": peak <= 400,
        "reports": reports,
        "note": "Experimental paired comparison; not formal CI or release approval.",
    }


def trial_exit_code(result):
    """A completed experiment is not a positive performance result."""
    return 0 if result["existing_400mib_target"] and result["positive_net_benefit"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--match", choices=("off", "reuse"), default="off")
    parser.add_argument("--literal", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--popup", action="store_true")
    parser.add_argument("--incremental-popup", action="store_true",
                        help="Compare the screened three-candidate baseline against that same baseline plus popup reuse")
    parser.add_argument("--abba", action="store_true",
                        help="Run two fresh pairs instead of the first screening pair")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        baseline, candidate = select_settings(args.match, args.literal, args.strict,
                                              args.popup, args.incremental_popup)
    except ValueError as error:
        parser.error(str(error))
    if candidate == baseline:
        parser.error("Select at least one independently verified candidate")
    if sys.platform != "win32":
        parser.error("Windows required for comparable peak working-set metrics")
    if os.environ.get("PYTEST_ADDOPTS"):
        parser.error("Unset PYTEST_ADDOPTS to avoid silently narrowing the suite")
    root = args.output.resolve()
    if root.is_relative_to(check.PACKAGE_DIR):
        parser.error("Put measurements outside the checkout")
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        parser.error("Output must be a new or empty directory")
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=check.PACKAGE_DIR).strip():
        parser.error("Use a clean committed checkout")
    root.mkdir(parents=True, exist_ok=True)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=check.PACKAGE_DIR,
                                   text=True).strip()
    targets = [f"{check.PACKAGE}/tests/{p.name}" for p in
               sorted((check.PACKAGE_DIR / "tests").glob("test_*.py"))]
    if not targets:
        parser.error("No complete test suite found")
    metadata = {"head": head, "python": sys.version, "executable": sys.executable,
                "platform": platform.platform(), "targets": targets, "candidate": candidate,
                "baseline": baseline, "incremental_popup": args.incremental_popup,
                "abba": args.abba}
    (root / "environment.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    with (root / "dependencies.txt").open("w", encoding="utf-8") as sink:
        subprocess.run([sys.executable, "-m", "pip", "freeze"], stdout=sink, check=True)
    label = "baseline" if args.incremental_popup else "off"
    order = [(label + "-1", baseline), ("candidate-1", candidate)]
    if args.abba:
        order += [("candidate-2", candidate), (label + "-2", baseline)]
    reports = []
    for name, settings in order:
        reports.append(run(root, name, settings, targets))
        if len(reports) > 1:
            reference = reports[0]
            current = reports[-1]
            if (current["outcomes_sha256"], current["subtests_passed"]) != (
                    reference["outcomes_sha256"], reference["subtests_passed"]):
                raise RuntimeError(f"{name}: full outcomes differ; stop further runs")
    result = compare(reports)
    (root / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)
    return trial_exit_code(result)


if __name__ == "__main__":
    raise SystemExit(main())
