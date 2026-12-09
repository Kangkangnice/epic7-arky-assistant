"""Full-suite research harness, independent of the release gate.

Cloud uses a qualified four-worker plan; local research caps itself at two
workers and falls back to serial when memory or qualification is insufficient.
Paired comparisons freeze the plan, verify outcomes and enforce memory guards.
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
from time import monotonic, sleep
from xml.etree import ElementTree

import psutil

from auto_game_unified.tools import check


MIB = 1024**2
RESEARCH_LIMIT_MIB = 2048
FREE_FLOOR_MIB = 1024
LOCAL_START_MIB = 1024
LOCAL_TWO_START_MIB = 3072
LOCAL_FREE_FLOOR_MIB = 768
# Research targets, not release acceptance thresholds.
RESEARCH_TARGET_SECONDS = {1: 900, 2: 600, 4: 360}
RESEARCH_STRETCH_SECONDS = {1: 720, 2: 450, 4: 300}
OUTCOME_KEYS = ("collection_digest", "reports_digest", "junit_digest", "subtests",
                "collected_count", "report_count", "junit_count")
PLUGIN_OPTIONS = {
    "auto_game_unified.tests.source_match_trial": "--source-match",
    "auto_game_unified.tests.ladder_preparation_trial": "--ladder-preparation",
    "auto_game_unified.tests.strict_peak_trial": "--strict-peaks",
}


# Each worker writes its own stats, never another worker's artifact.
PLUGIN_STATS = {
    "--source-match": ("EPIC7_SOURCE_MATCH_STATS", "hits", "verified"),
    "--ladder-preparation": ("EPIC7_LADDER_PREPARATION_STATS", "prepare_hits", "prepare_verified"),
    "--strict-peaks": ("EPIC7_STRICT_PEAK_STATS", "hits", "verified"),
}


def combined_args(mode):
    return [arg for plugin, option in PLUGIN_OPTIONS.items()
            for arg in ("-p", plugin, option + "=" + mode)]


def active_plugins(extra):
    validate_plugin_args(extra)
    return {option.split("=", 1)[0]: option.split("=", 1)[1]
            for option in extra[2::3] if not option.endswith("=off")}


def plugin_evidence(root, active):
    evidence = {}
    for option, mode in active.items():
        name = option[2:]
        data = json.loads((root / (name + ".json")).read_text(encoding="utf-8"))
        if data.get("mode") != mode or not isinstance(data.get("stats"), dict):
            raise RuntimeError(f"Wrong plugin evidence: {name}")
        evidence[option] = data["stats"]
    return evidence


def validate_plugin_totals(active, totals):
    for option, mode in active.items():
        _, hit, verified = PLUGIN_STATS[option]
        counts = totals[option]
        if counts.get(hit, 0) <= 0:
            raise RuntimeError(f"Plugin did not exercise actual reuse: {option}")
        if mode == "verify" and counts[hit] != counts.get(verified, 0):
            raise RuntimeError(f"Unverified plugin hits: {option}")
        if (mode == "verify" and option == "--ladder-preparation"
                and counts.get("resize_hits", 0) != counts.get("resize_verified", 0)):
            raise RuntimeError("Unverified resize hits")


def local_workers(available_mib, logical_cpus, qualified_two):
    if available_mib < LOCAL_START_MIB:
        raise RuntimeError("Local research needs at least 1 GiB available memory")
    return 2 if (qualified_two and available_mib >= LOCAL_TWO_START_MIB
                 and logical_cpus >= 2) else 1


def memory_limits(profile, workers):
    if profile == "cloud":
        return RESEARCH_LIMIT_MIB, None, FREE_FLOOR_MIB
    if profile != "local" or workers not in (1, 2):
        raise ValueError("Invalid research memory profile")
    return (512, 1536, LOCAL_FREE_FLOOR_MIB) if workers == 1 else (
        768, 2048, LOCAL_FREE_FLOOR_MIB)


def check_start_memory(profile, workers):
    if profile == "local":
        available = psutil.virtual_memory().available / MIB
        if local_workers(available, len(psutil.Process().cpu_affinity()), True) < workers:
            raise RuntimeError("Local memory/CPU insufficient for fixed two-worker plan")


def validate_plugin_args(args):
    # Exact opt-in research switches only, not arbitrary pytest selectors,
    # collection modifiers, maxfail, or other coverage-changing arguments.
    remaining = list(args)
    seen = set()
    while remaining:
        if len(remaining) < 3 or remaining[0] != "-p":
            raise ValueError("Use registered -p PLUGIN --option=off|reuse|verify triples")
        _, plugin, option = remaining[:3]
        del remaining[:3]
        prefix = PLUGIN_OPTIONS.get(plugin)
        if not prefix or plugin in seen or option not in {
                prefix + "=" + mode for mode in ("off", "reuse", "verify")}:
            raise ValueError("Unregistered or repeated research plugin option")
        seen.add(plugin)


def load_plan(path, targets, *, maximum_workers, profile):
    frozen = json.loads(path.read_text(encoding="utf-8"))
    workers = frozen.get("workers")
    if workers not in (2, 4) or workers > maximum_workers:
        raise ValueError("Worker profile differs")
    if (frozen.get("profile") != profile
            or not frozen.get("equivalent") or frozen.get("targets") != targets
            or set(frozen.get("serial_outcomes", {})) != set(OUTCOME_KEYS)):
        raise ValueError("Plan not qualified or current test inventory changed")
    validate_partition(targets, frozen["waves"], workers)
    return frozen


def require_serial_outcomes(frozen, result):
    if not same_outcomes(frozen["serial_outcomes"], result):
        raise RuntimeError("Full research ledger differs from qualified serial reference")


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def digest(counter):
    return hashlib.sha256(json.dumps(sorted(counter.items()), ensure_ascii=False).encode()).hexdigest()


def read_reports(root):
    return Counter(
        json.dumps(json.loads(line), ensure_ascii=False, sort_keys=True)
        for line in (root / "reports.jsonl").read_text(encoding="utf-8").splitlines()
    )


def read_junit(path):
    rows = Counter()
    for case in ElementTree.parse(path).getroot().iter("testcase"):
        status, reason = "passed", ""
        for tag in ("failure", "error", "skipped"):
            child = case.find(tag)
            if child is not None:
                status, reason = tag, child.get("message", "")
                break
        if status in ("failure", "error"):
            raise RuntimeError(f"Nonpassing JUnit node: {case.get('name')}")
        rows[json.dumps((case.get("classname"), case.get("name"), status, reason))] += 1
    return rows


def per_file_seconds(path):
    weights = Counter()
    for case in ElementTree.parse(path).getroot().iter("testcase"):
        module = next((part for part in (case.get("classname") or "").split(".")
                       if part.startswith("test_")), None)
        if module:
            weights[module + ".py"] += float(case.get("time") or 0)
    return weights


def validate_partition(targets, waves, workers):
    flat = [target for wave in waves for bundle in wave for target in bundle]
    if not waves or any(not wave or len(wave) > workers for wave in waves):
        raise ValueError("Invalid worker wave")
    if any(not bundle for wave in waves for bundle in wave):
        raise ValueError("Empty test bundle")
    if Counter(flat) != Counter(targets) or len(set(flat)) != len(flat):
        raise ValueError("Plan loses or duplicates test files")


def plan(targets, workers, weights):
    if workers == 1:
        return [[[f"{check.PACKAGE}/tests"]]]
    fallback = statistics.median(weights.values()) if weights else 1.0
    estimates = {
        target: weights.get(Path(target).name, fallback) + check.PER_FILE_OVERHEAD_SECONDS
        for target in targets
    }
    # Keep desktop UI tests together in original lexical order. They share
    # native GUI process state. Other files remain indivisible scheduling units.
    desktop = sorted(t for t in targets if Path(t).name.startswith("test_desktop_")
                     or Path(t).name == "test_v65_desktop_window.py")
    groups = [[t] for t in targets if t not in desktop]
    if desktop:
        groups.append(desktop)
    loads = [0.0] * workers
    lanes = [[] for _ in range(workers)]
    for group in sorted(groups, key=lambda g: (-sum(estimates[t] for t in g), tuple(g))):
        slot = min(range(workers), key=lambda i: (loads[i], i))
        lanes[slot].extend(group)
        loads[slot] += sum(estimates[t] for t in group)
    # Few long-lived processes remove repeated collection/import, per-worker
    # cache cold starts, and the barrier between dozens of tiny waves.
    waves = [[sorted(lane) for lane in lanes if lane]]
    validate_partition(targets, waves, workers)
    return waves


def same_outcomes(baseline, candidate):
    return all(baseline[k] == candidate[k] for k in OUTCOME_KEYS)


def terminate_all(processes):
    for process in processes:
        try:
            root = psutil.Process(process.pid)
            for child in root.children(recursive=True):
                try:
                    child.kill()
                except psutil.NoSuchProcess:
                    pass
            root.kill()
        except psutil.NoSuchProcess:
            pass
    for process in processes:
        process.wait()


def watch(processes, profile, workers):
    rss_limit, private_limit, free_floor = memory_limits(profile, workers)
    peak_rss = 0
    peak_private = 0
    historical_sum = 0
    samples = 0
    minimum_available = psutil.virtual_memory().available
    while True:
        alive = [p for p in processes if p.poll() is None]
        if not alive:
            break
        members = {}
        for process in alive:
            try:
                root = psutil.Process(process.pid)
                for member in (root, *root.children(recursive=True)):
                    members[member.pid] = member
            except psutil.NoSuchProcess:
                continue
        rss = private = historical = 0
        for member in members.values():
            try:
                info = member.memory_info()
                rss += info.rss
                private += info.private
                historical += info.peak_wset
            except psutil.NoSuchProcess:
                continue
        samples += 1
        peak_rss = max(peak_rss, rss)
        peak_private = max(peak_private, private)
        historical_sum = max(historical_sum, historical)
        free = psutil.virtual_memory().available
        minimum_available = min(minimum_available, free)
        if (rss > rss_limit * MIB or free < free_floor * MIB
                or (private_limit is not None and private > private_limit * MIB)):
            raise RuntimeError(
                f"{profile} research memory guard: RSS={rss/MIB:.1f} MiB, "
                f"private={private/MIB:.1f} MiB, available={free/MIB:.1f} MiB"
            )
        sleep(0.2)
    if not samples:
        raise RuntimeError("No concurrent memory samples")
    return {
        "samples": samples, "sampled_peak_tree_rss_mib": peak_rss / MIB,
        "sampled_peak_tree_private_mib": peak_private / MIB,
        "sampled_sum_historical_wset_mib": historical_sum / MIB,
        "minimum_available_mib": minimum_available / MIB,
    }


def worker_env(root, workers):
    env = check._pytest_env()
    env.pop("PYTEST_ADDOPTS", None)
    env.update({
        "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONFAULTHANDLER": "1",
        "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1", "NUMEXPR_NUM_THREADS": "1",
        "EPIC7_MATCH_CACHE": "1", "EPIC7_TEST_FIXTURE_CACHE": "1",
        # Keep total fixture budget bounded; 1-worker is the original 128.
        "EPIC7_TEST_FIXTURE_CACHE_MIB": str(128 // workers),
        "EPIC7_TEST_TRIM_WS": "1",
        "EPIC7_PYTEST_METRICS": str(root / "metrics.json"),
        "EPIC7_RESEARCH_LEDGER": str(root),
        "EPIC7_DATA_DIR": str(root / "data"),
    })
    for option, (variable, _, _) in PLUGIN_STATS.items():
        env[variable] = str(root / (option[2:] + ".json"))
    return env


def run(output, label, workers, waves, extra, *, profile="cloud"):
    check_start_memory(profile, workers)
    root = output / label
    root.mkdir()
    write_json(root / "plan.json", {"workers": workers, "waves": waves, "extra": extra,
                                    "profile": profile})
    collected = Counter()
    reports = Counter()
    junit = Counter()
    weights = Counter()
    subtests = 0
    cpu = 0.0
    worker_peak = 0.0
    worker_commit = 0.0
    stats = []
    active = active_plugins(extra)
    totals_by_plugin = {option: Counter() for option in active}
    began = monotonic()
    for index, wave in enumerate(waves):
        started = monotonic()
        children = []
        roots = []
        try:
            for slot, group in enumerate(wave):
                worker = root / f"wave-{index:03d}-{slot}"
                worker.mkdir()
                roots.append(worker)
                cmd = check._pytest_command([sys.executable], worker / "pytest", group)
                cmd = cmd[:-len(group)] + [
                    "-p", "auto_game_unified.tests.research_ledger", *extra,
                ] + group
                with (worker / "pytest.log").open("w", encoding="utf-8") as sink:
                    children.append(subprocess.Popen(
                        cmd, cwd=check.WORKSPACE, env=worker_env(worker, workers),
                        stdout=sink, stderr=subprocess.STDOUT,
                    ))
            sample = watch(children, profile, workers)
        finally:
            if any(process.poll() is None for process in children):
                terminate_all(children)
        for process, worker in zip(children, roots, strict=True):
            log = (worker / "pytest.log").read_text(encoding="utf-8", errors="replace")
            if process.returncode:
                print(log[-16000:], flush=True)
                raise RuntimeError(f"{label}/{worker.name}: pytest exit {process.returncode}")
            env = json.loads((worker / "threads.json").read_text(encoding="utf-8"))
            if (env["opencv_threads"] != 1 or not env["match_cache"]
                    or env["match_cache_size"] != 20000
                    or env["fixture_cache_bytes"] != (128 // workers) * MIB
                    or env["trim"] != "1" or env["omp"] != "1" or env["blas"] != "1"):
                raise RuntimeError("Actual worker environment differs")
            nodes = json.loads((worker / "collected.json").read_text(encoding="utf-8"))
            ledger = read_reports(worker)
            if not nodes or not ledger:
                raise RuntimeError("Missing collection or execution ledger")
            collected.update(nodes)
            reports.update(ledger)
            xml = worker / "pytest" / "junit.xml"
            junit.update(read_junit(xml))
            weights.update(per_file_seconds(xml))
            totals = re.findall(r"(\d+) subtests passed", log)
            subtests += int(totals[-1]) if totals else 0
            metrics = json.loads((worker / "metrics.json").read_text(encoding="utf-8"))
            cpu += metrics["cpu_seconds"]
            worker_peak = max(worker_peak, metrics["peak_wset_bytes"] / MIB)
            worker_commit = max(worker_commit, metrics["peak_commit_bytes"] / MIB)
            for option, counts in plugin_evidence(worker, active).items():
                totals_by_plugin[option].update(counts)
        sample["seconds"] = monotonic() - started
        stats.append(sample)
        print("[research-wave] " + json.dumps({
            "label": label, "wave": index + 1, "total_waves": len(waves),
            "elapsed": monotonic() - began, **sample,
        }), flush=True)
    if any(n != 1 for n in collected.values()):
        raise RuntimeError("Duplicate collected node across workers")
    # Normal call reports plus skipped setup prove each collected node ran.
    executed = {json.loads(k)["node"] for k in reports
                if json.loads(k)["phase"] == "call"
                or (json.loads(k)["phase"] == "setup" and json.loads(k)["outcome"] == "skipped")}
    if executed != set(collected):
        raise RuntimeError("Collected and executed node sets differ")
    validate_plugin_totals(active, totals_by_plugin)
    result = {
        "label": label, "workers": workers, "seconds": monotonic() - began,
        "plugin_totals": {option: dict(counts) for option, counts in totals_by_plugin.items()},
        "profile": profile,
        "target_seconds": RESEARCH_TARGET_SECONDS[workers],
        "stretch_seconds": RESEARCH_STRETCH_SECONDS[workers],
        "cpu_seconds": cpu, "worker_peak_wset_mib": worker_peak,
        "worker_peak_commit_mib": worker_commit,
        "sampled_peak_tree_rss_mib": max(s["sampled_peak_tree_rss_mib"] for s in stats),
        "sampled_peak_tree_private_mib": max(s["sampled_peak_tree_private_mib"] for s in stats),
        "sampled_sum_historical_wset_mib": max(s["sampled_sum_historical_wset_mib"] for s in stats),
        "minimum_available_mib": min(s["minimum_available_mib"] for s in stats),
        "collection_digest": digest(collected), "reports_digest": digest(reports),
        "junit_digest": digest(junit), "collected_count": sum(collected.values()),
        "report_count": sum(reports.values()), "junit_count": sum(junit.values()),
        "subtests": subtests, "weights": dict(weights),
    }
    result["target_met"] = result["seconds"] <= result["target_seconds"]
    result["stretch_met"] = result["seconds"] <= result["stretch_seconds"]
    write_json(root / "report.json", result)
    print("[research-result] " + json.dumps({k: v for k, v in result.items()
          if k != "weights"}), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--calibrate", action="store_true")
    parser.add_argument("--compare-combined", action="store_true",
                        help="Qualify and compare the validated three-plugin combination on four workers")
    parser.add_argument("--diagnose-shard", action="store_true")
    parser.add_argument("--profile", choices=("cloud", "local"),
                        default="cloud" if os.environ.get("GITHUB_ACTIONS") == "true" else "local")
    parser.add_argument("--local-run", action="store_true",
                        help="Auto-select one or qualified two workers; --plan optional")
    parser.add_argument("--workers", type=int, choices=(2, 4))
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--baseline-arg", action="append", default=[])
    parser.add_argument("--candidate-arg", action="append", default=[])
    args = parser.parse_args()
    if sys.platform != "win32":
        parser.error("Windows research only, not the formal gate")
    if args.profile == "cloud" and os.environ.get("GITHUB_ACTIONS") != "true":
        parser.error("Four-worker cloud profile is restricted to GitHub Actions")
    if args.local_run and args.profile != "local":
        parser.error("Local auto mode requires local profile")
    if args.diagnose_shard and args.profile != "cloud":
        parser.error("Native crash reproduction is cloud-only")
    if os.environ.get("PYTEST_ADDOPTS"):
        parser.error("Unexpected PYTEST_ADDOPTS")
    if sum((args.calibrate, args.diagnose_shard, args.local_run, args.compare_combined,
            bool(args.plan) and not args.local_run)) != 1:
        parser.error("Choose calibration, diagnosis, local auto run or a qualified paired plan")
    if (args.calibrate or args.diagnose_shard or args.compare_combined) and (
            args.baseline_arg or args.candidate_arg or args.workers or args.plan):
        parser.error("Calibration/diagnosis uses unmodified tests and fixed profiles")
    if args.compare_combined and args.profile != "cloud":
        parser.error("Combined four-worker qualification requires cloud")
    if args.local_run and (args.baseline_arg or args.workers):
        parser.error("Local auto run chooses workers itself")
    try:
        validate_plugin_args(args.baseline_arg)
        validate_plugin_args(args.candidate_arg)
    except ValueError as exc:
        parser.error(str(exc))
    output = args.output.resolve()
    if output.is_relative_to(check.PACKAGE_DIR) or (output.exists() and any(output.iterdir())):
        parser.error("Output must be new/empty outside checkout")
    output.mkdir(parents=True, exist_ok=True)
    targets = [f"{check.PACKAGE}/tests/{p.name}"
               for p in sorted((check.PACKAGE_DIR / "tests").glob("test_*.py"))]
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=check.PACKAGE_DIR,
                                   text=True).strip()
    with (output / "dependencies.txt").open("w", encoding="utf-8") as sink:
        subprocess.run([sys.executable, "-m", "pip", "freeze"], stdout=sink, check=True)
    write_json(output / "environment.json", {
        "sha": head, "python": sys.version, "targets": targets,
        "cpu_count": psutil.cpu_count(), "affinity": psutil.Process().cpu_affinity(),
        "total_mib": psutil.virtual_memory().total / MIB,
        "profile": args.profile,
        "research_target_seconds": RESEARCH_TARGET_SECONDS,
        "research_stretch_seconds": RESEARCH_STRETCH_SECONDS,
        "formal_target_seconds": 360, "formal_worker_peak_mib": 400,
        "cloud_research_limit_mib": RESEARCH_LIMIT_MIB,
        "formal_gate": False,
    })
    if args.diagnose_shard:
        # Exact file order from the failed calibration plan, artifact
        # 16241594398, wave index 16. No failure is converted to success.
        original_names = (
            "test_unknown_screen.py", "test_evidence_diagnostics.py",
            "test_epic7_side_story_boss_ladder.py", "test_template_paths.py",
            "test_desktop_qt_arky.py", "test_desktop_qqbot_dialog.py",
            "test_daily_tasks.py", "test_finish_at_home.py", "test_vision_policy.py",
            "test_public_flow_verification.py", "test_desktop_preflight.py",
            "test_vision_tracking.py", "test_arena_outcome.py",
            "test_pc_capture_gdi.py", "test_docs_index.py",
        )
        prefix = f"{check.PACKAGE}/tests/"
        original = [prefix + name for name in original_names]
        peer = [prefix + "test_epic7_side_story_countdown.py"]
        if not set(original + peer) <= set(targets):
            raise RuntimeError("Failed-shard evidence inventory changed")
        observed = []
        test_path = check.PACKAGE_DIR / "tests" / "test_desktop_qt_arky.py"
        patched = test_path.read_bytes()
        baseline = subprocess.check_output(
            ["git", "show", "cfe774f42e6ac54e5e4af9afaf83e098ffedbdac:tests/test_desktop_qt_arky.py"],
            cwd=check.PACKAGE_DIR,
        )
        if baseline == patched:
            raise RuntimeError("Missing cleanup candidate")
        arky = [prefix + "test_desktop_qt_arky.py"]
        qq = [prefix + "test_desktop_qqbot_dialog.py"]
        # Same runner, identical settings and exact test targets. The only
        # source change in the paired diagnosis is the Arky window teardown.
        def attempt(label, groups, workers):
            try:
                result = run(output, label, workers, [groups], [])
            except RuntimeError as exc:
                observed.append({"label": label, "error": str(exc), "success": False})
            else:
                observed.append({"label": label, "success": True, "result": result})
            write_json(output / "diagnosis.json", observed)
            print("[research-teardown-case] " + json.dumps({
                "label": label, "success": observed[-1]["success"],
                "error": observed[-1].get("error"),
            }), flush=True)

        try:
            test_path.write_bytes(baseline)
            attempt("before-arky-alone", [arky], 1)
            attempt("before-qq-alone", [qq], 1)
            attempt("before-qt-pair", [arky + qq], 1)
            attempt("before-shard-alone", [original], 2)
            attempt("before-shard-parallel", [original, peer], 2)
            test_path.write_bytes(patched)
            attempt("after-arky-alone", [arky], 1)
            attempt("after-qt-pair", [arky + qq], 1)
            attempt("after-shard-alone", [original], 2)
            attempt("after-shard-parallel-1", [original, peer], 2)
            attempt("after-shard-parallel-2", [original, peer], 2)
        finally:
            test_path.write_bytes(patched)
        # Failed baseline may have completed reports before native shutdown.
        # Compare exact node/report/JUnit ledgers even in that case; never
        # change the recorded exit status or count a crash as success.
        def evidence(label):
            root = output / label
            collection = Counter()
            reports = Counter()
            junit = Counter()
            for worker in sorted(root.glob("wave-*")):
                collection.update(json.loads(
                    (worker / "collected.json").read_text(encoding="utf-8")))
                reports.update(read_reports(worker))
                junit.update(read_junit(worker / "pytest" / "junit.xml"))
            if not collection or not reports or not junit:
                raise RuntimeError(f"Missing completed evidence: {label}")
            return digest(collection), digest(reports), digest(junit)

        by_label = {row["label"]: row for row in observed}
        pairs = (
            ("before-arky-alone", "after-arky-alone"),
            ("before-qt-pair", "after-qt-pair"),
            ("before-shard-alone", "after-shard-alone"),
            ("before-shard-parallel", "after-shard-parallel-1"),
            ("before-shard-parallel", "after-shard-parallel-2"),
        )
        equivalent = {}
        for before, after in pairs:
            try:
                equivalent[after] = evidence(before) == evidence(after)
            except (OSError, ValueError, RuntimeError, ElementTree.ParseError):
                equivalent[after] = False
        stable = all(by_label[after]["success"] and equivalent[after] for _, after in pairs)
        reproduced = not by_label["before-shard-parallel"]["success"]
        summary = {"cases": observed, "equivalent": equivalent,
                   "reproduced": reproduced, "fixed_cases_stable": stable}
        write_json(output / "teardown-summary.json", summary)
        print("[research-teardown-summary] " + json.dumps({
            "reproduced": reproduced, "fixed_cases_stable": stable,
            "equivalent": equivalent,
        }), flush=True)
        return 0 if reproduced and stable else 1
    if args.compare_combined:
        # New branch inventory requires its own true serial reference. Reuse
        # the first qualified four-worker baseline as pair A1, not another run.
        workers = 4
        if len(psutil.Process().cpu_affinity()) < workers:
            parser.error("Four logical CPUs are required")
        off, reuse, verify = (combined_args(mode) for mode in ("off", "reuse", "verify"))
        serial = run(output, "serial-reference", 1, plan(targets, 1, {}), off)
        waves = plan(targets, workers, serial["weights"])
        first = run(output, "off-1", workers, waves, off)
        frozen = {"targets": targets, "workers": workers, "waves": waves,
                  "profile": "cloud", "calibrated_sha": head,
                  "equivalent": same_outcomes(serial, first),
                  "serial_outcomes": {key: serial[key] for key in OUTCOME_KEYS}}
        write_json(output / "plan-4.json", frozen)
        require_serial_outcomes(frozen, first)
        rows = [first]

        def measure(label, extra):
            result = run(output, label, workers, waves, extra)
            require_serial_outcomes(frozen, result)
            rows.append(result)
            write_json(output / "summary.json", {"serial": serial, "rows": rows,
                                                  "formal_gate": False})
            return result

        second = measure("reuse-1", reuse)
        if second["seconds"] >= first["seconds"]:
            raise RuntimeError("Combined first pair not positive")
        third = measure("reuse-2", reuse)
        fourth = measure("off-2", off)
        if third["seconds"] >= fourth["seconds"]:
            raise RuntimeError("Combined reverse pair not positive")
        checked = measure("verify-full", verify)
        baseline = statistics.mean([first["seconds"], fourth["seconds"]])
        candidate = statistics.mean([second["seconds"], third["seconds"]])
        summary = {"serial": serial, "rows": rows, "baseline_seconds": baseline,
                   "candidate_seconds": candidate, "saving_percent": 100 * (1 - candidate / baseline),
                   "both_pairs_positive": True, "full_verified": True,
                   "target_met": max(second["seconds"], third["seconds"]) <= RESEARCH_TARGET_SECONDS[4],
                   "stretch_met": max(second["seconds"], third["seconds"]) <= RESEARCH_STRETCH_SECONDS[4],
                   "candidate_peak_tree_rss_mib": max(second["sampled_peak_tree_rss_mib"],
                                                       third["sampled_peak_tree_rss_mib"]),
                   "verify_plugins": checked["plugin_totals"], "formal_gate": False}
        write_json(output / "summary.json", summary)
        print("[research-combined-summary] " + json.dumps({
            key: val for key, val in summary.items() if key not in ("serial", "rows")
        }), flush=True)
        return 0
    if args.local_run:
        frozen = None
        if args.plan:
            frozen = load_plan(args.plan, targets, maximum_workers=2, profile="local")
        workers = local_workers(psutil.virtual_memory().available / MIB,
                                len(psutil.Process().cpu_affinity()), frozen is not None)
        waves = frozen["waves"] if workers == 2 else plan(targets, 1, {})
        result = run(output, "local-research", workers, waves, args.candidate_arg,
                     profile="local")
        if frozen is not None:
            require_serial_outcomes(frozen, result)
        write_json(output / "summary.json", {"result": result, "formal_gate": False})
        return 0
    if args.calibrate:
        serial = run(output, "serial", 1, plan(targets, 1, {}), [], profile=args.profile)
        candidates = []
        for workers in ((4, 2) if args.profile == "cloud" else (2,)):
            if (args.profile == "local" and local_workers(
                    psutil.virtual_memory().available / MIB,
                    len(psutil.Process().cpu_affinity()), True) < 2):
                print("[research] Local memory insufficient for two-worker qualification", flush=True)
                continue
            if workers > len(psutil.Process().cpu_affinity()):
                print(f"[research] {workers} workers exceeds CPU affinity; skip", flush=True)
                continue
            waves = plan(targets, workers, serial["weights"])
            try:
                result = run(output, f"workers-{workers}", workers, waves, [],
                             profile=args.profile)
            except RuntimeError as exc:
                candidates.append({"workers": workers, "equivalent": False,
                                   "error": str(exc)})
                write_json(output / "summary.json", {"serial": serial, "candidates": candidates})
                print(f"[research-profile-failed] workers={workers}: {exc}", flush=True)
                continue
            result["equivalent"] = same_outcomes(serial, result)
            result["saving_percent"] = 100 * (1 - result["seconds"] / serial["seconds"])
            candidates.append(result)
            write_json(output / f"plan-{workers}.json", {
                "targets": targets, "workers": workers, "waves": waves,
                "equivalent": result["equivalent"], "calibrated_sha": head,
                "profile": args.profile,
                "serial_outcomes": {key: serial[key] for key in OUTCOME_KEYS},
            })
            write_json(output / "summary.json", {"serial": serial, "candidates": candidates})
        eligible = [r for r in candidates if r["equivalent"] and r["saving_percent"] > 0]
        # A research recommendation is not a release result. Explicitly retain
        # the 400 MiB threshold as a separate informational comparison.
        best = min(eligible, key=lambda r: r["seconds"]) if eligible else None
        result = {"serial": serial, "candidates": candidates,
                  "recommended_workers": best["workers"] if best else None,
                  "formal_gate": False}
        write_json(output / "summary.json", result)
        print("[research-calibration] " + json.dumps({
            "recommended_workers": result["recommended_workers"],
            "profiles": [{k: v for k, v in r.items() if k != "weights"}
                         for r in [serial, *candidates]],
        }), flush=True)
        return 0 if best else 1
    frozen = load_plan(args.plan, targets,
                       maximum_workers=4 if args.profile == "cloud" else 2,
                       profile=args.profile)
    workers = frozen["workers"]
    if args.workers and args.workers != workers:
        parser.error("Worker profile differs")
    if workers > len(psutil.Process().cpu_affinity()):
        parser.error("Profile exceeds available logical CPUs")
    waves = frozen["waves"]
    validate_partition(targets, waves, workers)
    if args.baseline_arg == args.candidate_arg:
        parser.error("Specify distinct opt-in baseline and candidate settings")
    # Keep the plan fixed across every paired run; no adaptive replanning.
    rows = [
        run(output, "off-1", workers, waves, args.baseline_arg, profile=args.profile),
        run(output, "candidate-1", workers, waves, args.candidate_arg, profile=args.profile),
    ]
    for row in rows:
        require_serial_outcomes(frozen, row)
    for r in rows[1:]:
        if not same_outcomes(rows[0], r):
            raise RuntimeError("Research A/B outcomes differ")
    positive = rows[1]["seconds"] < rows[0]["seconds"]
    if positive:
        rows.extend([
            run(output, "candidate-2", workers, waves, args.candidate_arg, profile=args.profile),
            run(output, "off-2", workers, waves, args.baseline_arg, profile=args.profile),
        ])
        for row in rows[2:]:
            require_serial_outcomes(frozen, row)
        if not all(same_outcomes(rows[0], r) for r in rows[1:]):
            raise RuntimeError("Research reverse-pair outcomes differ")
        positive = rows[2]["seconds"] < rows[3]["seconds"]
    write_json(output / "summary.json", {
        "rows": rows, "positive_both_pairs": positive and len(rows) == 4,
        "formal_gate": False,
    })
    return 0 if positive and len(rows) == 4 else 1


if __name__ == "__main__":
    raise SystemExit(main())
