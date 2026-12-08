"""Experimental complete-suite scheduling, never a release approval.

Reuse check.py's pytest commands, packing and isolation. Schedule only known
memory weights concurrently; unmeasured bundles are run alone. Compare every
collected node and JUnit outcome with a same-revision serial reference.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
import math
import os
import platform
from pathlib import Path
import subprocess
import sys
import time
from xml.etree import ElementTree

from auto_game_unified.tools import check
from auto_game_unified.tests.report_outcomes import read_results


@dataclass(frozen=True)
class Bundle:
    files: tuple[str, ...]
    seconds: float
    peak_tree_mib: float | None


def collection_keys(records):
    return Counter(
        (record["file"], record["nodeid"].partition("::")[2])
        for record in records
    )


def junit_outcomes(path: Path):
    result = Counter()
    for case in ElementTree.parse(path).getroot().iter("testcase"):
        status = "passed"
        reason = ""
        for tag in ("error", "failure", "skipped"):
            detail = case.find(tag)
            if detail is not None:
                status = tag
                if tag == "skipped":
                    reason = detail.get("message", "")
                break
        result[(case.get("classname"), case.get("name"), status, reason)] += 1
    return result


def build_bundles(files: set[str], profiles: list[dict]) -> list[Bundle]:
    """Measured bundles are exact file sets, not optimistic sums of per-file peaks."""
    remaining = set(files)
    result = []
    for profile in profiles:
        group = tuple(profile["files"])
        seconds = float(profile["seconds"])
        peak = float(profile["peak_tree_mib"])
        if (not group or len(set(group)) != len(group) or not set(group) <= remaining
                or not math.isfinite(seconds) or seconds <= 0
                or not math.isfinite(peak) or peak <= 0):
            raise ValueError(f"Invalid or overlapping measured bundle: {group}")
        remaining.difference_update(group)
        result.append(Bundle(group, seconds, peak))
    # Reuse the existing duration-based packing for unprofiled files, but do
    # not assume that a previously unseen process can safely run concurrently.
    estimates = check._estimate_seconds(sorted(remaining))
    for group in check._pack_by_time(estimates):
        result.append(Bundle(tuple(group), sum(estimates[name] for name in group), None))
    return result


def plan_waves(bundles: list[Bundle], workers: int, budget_mib: int) -> list[list[Bundle]]:
    if not 1 <= workers <= check.PARALLEL_MAX_WORKERS or not 0 < budget_mib <= check.PEAK_MEMORY_FAIL_MB:
        raise ValueError("Trial may not exceed the existing worker or tree memory ceiling")
    waves: list[list[Bundle]] = []
    for bundle in sorted(bundles, key=lambda item: item.seconds, reverse=True):
        peak = bundle.peak_tree_mib
        if peak is not None and peak > budget_mib:
            raise ValueError(f"Measured bundle exceeds budget: {bundle.files}")
        if peak is not None:
            for wave in waves:
                weights = [item.peak_tree_mib for item in wave]
                if len(wave) < workers and all(weight is not None for weight in weights):
                    if peak + sum(weight for weight in weights if weight is not None) <= budget_mib:
                        wave.append(bundle)
                        break
            else:
                waves.append([bundle])
        else:
            waves.append([bundle])
    return waves


def sample_tree(processes, psutil) -> tuple[int, int | None]:
    """Simultaneous current RSS/commit, deduplicated by PID, not sum of peaks."""
    members = {}
    for process in processes:
        try:
            root = psutil.Process(process.pid)
            for member in (root, *root.children(recursive=True)):
                members[member.pid] = member
        except psutil.NoSuchProcess:
            continue
    rss = 0
    commit = 0
    complete_commit = True
    for member in members.values():
        try:
            info = member.memory_info()
        except psutil.NoSuchProcess:
            continue
        rss += info.rss
        if hasattr(info, "pagefile"):
            commit += info.pagefile
        else:
            complete_commit = False
    return rss, commit if complete_commit else None


def wait_wave(processes, *, psutil, budget_mib: int) -> dict:
    peak_rss = peak_commit = samples = 0
    budget_exceeded = False
    while any(process.poll() is None for process in processes):
        rss, commit = sample_tree(processes, psutil)
        samples += 1
        peak_rss = max(peak_rss, rss)
        if commit is not None:
            peak_commit = max(peak_commit, commit)
        budget_exceeded |= rss > budget_mib * 1024**2
        time.sleep(0.1)
    return {
        "sampled_peak_tree_rss_bytes": peak_rss,
        "sampled_peak_tree_commit_bytes": peak_commit or None,
        "samples": samples,
        "budget_exceeded": budget_exceeded,
    }


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def revision() -> str:
    return subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=check.PACKAGE_DIR, text=True,
    ).strip()


def write_report(path: Path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def trial_environment(baseline: dict) -> dict[str, str]:
    """Reject incomparable measurement settings before launching any worker."""
    env = check._pytest_env()
    for key in ("PYTEST_ADDOPTS", "EPIC7_TEST_COLLECTION", "EPIC7_PYTEST_METRICS",
                "EPIC7_REPLAY_VISION_CACHE", "EPIC7_CI_PERFORMANCE_DIR",
                "EPIC7_TEST_OUTCOMES"):
        env.pop(key, None)
    env["EPIC7_TEST_CACHE_STATS"] = "1"
    identity = {
        "platform": platform.platform(),
        "python": sys.version,
        "logical_cpus": os.cpu_count(),
        "runner_image": os.environ.get("ImageVersion"),
    }
    if any(key not in baseline or baseline[key] != value for key, value in identity.items()):
        raise ValueError("Current execution environment differs from the serial reference")
    settings = baseline["settings"]
    if settings.get("EPIC7_TEST_CACHE_STATS") != "1":
        raise ValueError("Serial reference lacks matching cache statistics settings")
    if any(env.get(key) != value for key, value in settings.items()):
        raise ValueError("Current test settings differ from the serial reference")
    return env


def cpu_seconds(metrics: dict) -> float:
    value = metrics.get("cpu_seconds")
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0):
        raise ValueError("Invalid pytest CPU measurement")
    return float(value)


def execute(waves, reference: Path, output: Path, budget_mib: int) -> dict:
    import psutil

    expected = collection_keys(read_json(reference / "collection.json"))
    expected_results = junit_outcomes(reference / "junit.xml")
    expected_terminal = read_results(reference / "pytest-outcomes.json")
    actual = Counter()
    results = Counter()
    terminal = Counter()
    reports = []
    errors = []
    started = time.perf_counter()
    baseline = read_json(reference / "performance.json")
    env = trial_environment(baseline)
    serial_cpu = cpu_seconds(baseline["process_metrics"])
    worker_cpu = []
    for wave_no, wave in enumerate(waves):
        free = check.available_memory_gb()
        if free is None or free < check.MACHINE_FREE_FLOOR_GB:
            errors.append("Machine memory floor unavailable or violated before wave")
            break
        processes = []
        outputs = []
        for slot, bundle in enumerate(wave):
            folder = output / f"wave-{wave_no:03d}-{slot}"
            folder.mkdir()
            base = folder / "pytest-temp"
            collection = folder / "collection.json"
            metrics = folder / "metrics.json"
            outcomes = folder / "pytest-outcomes.json"
            log = folder / "pytest.log"
            child_env = dict(env, EPIC7_TEST_COLLECTION=str(collection),
                             EPIC7_PYTEST_METRICS=str(metrics),
                             EPIC7_TEST_OUTCOMES=str(outcomes))
            targets = [f"{check.PACKAGE}/tests/{name}" for name in bundle.files]
            with log.open("w", encoding="utf-8", errors="replace") as sink:
                process = subprocess.Popen(
                    check._pytest_command([sys.executable], base, targets),
                    cwd=check.WORKSPACE, env=child_env, stdout=sink, stderr=subprocess.STDOUT,
                )
            processes.append(process)
            outputs.append((bundle, base, collection, metrics, outcomes))
        wave_report = wait_wave(processes, psutil=psutil, budget_mib=budget_mib)
        wave_report["workers"] = []
        if wave_report["budget_exceeded"] or not wave_report["samples"] or not wave_report["sampled_peak_tree_rss_bytes"]:
            errors.append(f"wave {wave_no}: tree memory budget exceeded or measurement missing")
        for process, (bundle, base, collection, metrics, outcomes) in zip(processes, outputs, strict=True):
            worker = {"files": bundle.files, "exit_code": process.wait()}
            if worker["exit_code"] != 0:
                errors.append(f"worker failed: {bundle.files}")
            try:
                actual.update(collection_keys(read_json(collection)))
                results.update(junit_outcomes(base / "junit.xml"))
                terminal.update(read_results(outcomes))
                values = read_json(metrics)
                worker["metrics"] = values
                worker_cpu.append(cpu_seconds(values))
                if (not isinstance(values.get("peak_wset_bytes"), int)
                        or not 0 < values["peak_wset_bytes"] <= check.PEAK_MEMORY_LIMIT_MB * 1024**2):
                    errors.append(f"worker memory limit exceeded or invalid: {bundle.files}")
            except (OSError, ValueError, KeyError, TypeError, ElementTree.ParseError) as error:
                errors.append(f"worker evidence missing: {bundle.files}: {error}")
            wave_report["workers"].append(worker)
        reports.append(wave_report)
        if errors:
            # Do not launch additional waves after a measured safety or
            # functional failure. Missing coverage is reported explicitly.
            break
        free = check.available_memory_gb()
        if free is None or free < check.MACHINE_FREE_FLOOR_GB:
            errors.append("Machine memory floor unavailable or violated")
            break
    collection_equal = actual == expected
    results_equal = results == expected_results
    terminal_equal = terminal == expected_terminal
    if not collection_equal:
        errors.append("Collected node multiset differs from the serial reference")
    if not results_equal:
        errors.append("JUnit outcome multiset differs from the serial reference")
    if not terminal_equal:
        errors.append("Pytest terminal outcomes differ from the serial reference")
    return {
        "status": "trial_passed" if not errors else "trial_failed",
        "wall_seconds": time.perf_counter() - started,
        "serial_pytest_cpu_seconds": serial_cpu,
        "observed_worker_cpu_seconds": sum(worker_cpu),
        "worker_cpu_measurements": len(worker_cpu),
        "worker_cpu_complete": len(worker_cpu) == sum(len(wave) for wave in waves),
        "collection_equal": collection_equal,
        "junit_outcomes_equal": results_equal,
        "pytest_terminal_outcomes_equal": terminal_equal,
        "missing_terminal_outcomes": list((expected_terminal - terminal).items()),
        "extra_terminal_outcomes": list((terminal - expected_terminal).items()),
        "missing_nodes": list((expected - actual).items()),
        "extra_nodes": list((actual - expected).items()),
        "missing_outcomes": list((expected_results - results).items()),
        "extra_outcomes": list((results - expected_results).items()),
        "waves": reports,
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True,
                        help="Same-revision serial measurement directory")
    parser.add_argument("--reference-sha", required=True,
                        help="Verified Git SHA of the reference run")
    parser.add_argument("--profiles", type=Path, help="Measured exact bundle weights JSON")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--budget-mib", type=int, default=check.PEAK_MEMORY_FAIL_MB)
    parser.add_argument("--execute", action="store_true", help="Explicit experimental run")
    args = parser.parse_args()
    sha = revision()
    if sha != args.reference_sha:
        raise ValueError("Reference SHA must match the candidate checkout exactly")
    reference = args.reference.resolve()
    baseline = read_json(reference / "performance.json")
    if baseline.get("revision") != sha:
        raise ValueError("Measured serial reference SHA differs from checkout")
    if baseline["exit_code"] != 0 or baseline.get("measurement_errors"):
        raise ValueError("Reference must be a successful measured complete run")
    records = read_json(reference / "collection.json")
    files = {item["file"] for item in records}
    if not files or any(not name.endswith(".py") or not (check.PACKAGE_DIR / "tests" / name).is_file()
                        or Path(name).is_absolute() or ".." in Path(name).parts for name in files):
        raise ValueError("Reference collection is empty or contains invalid targets")
    profiles = []
    if args.profiles is not None:
        profile_data = read_json(args.profiles)
        if profile_data["revision"] != sha:
            raise ValueError("Measured profiles must use the same revision")
        profiles = profile_data["bundles"]
    waves = plan_waves(build_bundles(files, profiles), args.workers, args.budget_mib)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    plan = {
        "revision": sha,
        "reference": str(reference),
        "serial_wall_seconds": baseline["wall_seconds"],
        "workers": args.workers,
        "budget_mib": args.budget_mib,
        "estimated_wave_seconds": sum(max(item.seconds for item in wave) for wave in waves),
        "waves": [[vars(item) for item in wave] for wave in waves],
        "unmeasured_bundles": sum(item.peak_tree_mib is None for wave in waves for item in wave),
    }
    write_report(output / "plan.json", plan)
    print(f"[schedule-trial] plan: {output / 'plan.json'}", flush=True)
    if not args.execute:
        return 0
    if sys.platform != "win32":
        raise RuntimeError("Execution trial requires Windows process peak metrics")
    if not profiles:
        raise ValueError("Execution requires measured bundle profiles; dry plan remains available")
    report = execute(waves, reference, output, args.budget_mib)
    report["revision"] = sha
    report["serial_wall_seconds"] = baseline["wall_seconds"]
    report["effective_speedup"] = (
        baseline["wall_seconds"] / report["wall_seconds"]
        if report["status"] == "trial_passed" else None
    )
    write_report(output / "trial.json", report)
    print(f"[schedule-trial] {report['status']}; wall={report['wall_seconds']:.2f}s", flush=True)
    return 0 if report["status"] == "trial_passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
