"""Run a focused, explicit replay experiment; never issue full-suite approval."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
from statistics import median
import subprocess
import sys
import time
from xml.etree import ElementTree

from auto_game_unified.tools import check


def outcomes(path: Path) -> list[tuple[str, str, str]]:
    result = []
    for case in ElementTree.parse(path).getroot().iter("testcase"):
        state = next((tag for tag in ("failure", "error", "skipped") if case.find(tag) is not None), "passed")
        result.append((case.get("classname", ""), case.get("name", ""), state))
    return sorted(result)


def verification_ok(records, candidate: str) -> bool:
    return (
        sum(record.get(f"{candidate}_verified", 0) for record in records) > 0
        and all(record.get(f"{candidate}_hits", 0)
                == record.get(f"{candidate}_verified", 0) for record in records)
    )


def run_order(modes: tuple[str, ...], *, paired: bool) -> list[tuple[str, str]]:
    if not paired:
        return [(mode, mode) for mode in modes]
    baseline, verify, reuse = modes
    return [(verify, verify), (baseline, baseline), (reuse, reuse),
            (f"{reuse}-2", reuse), (f"{baseline}-2", baseline)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    experiment = parser.add_mutually_exclusive_group()
    experiment.add_argument("--strict", action="store_true", help="Measure strict final-result reuse instead of response maps")
    experiment.add_argument("--fixture-factorial", action="store_true",
                            help="Compare working-set trim and 64/128 MiB fixture budgets")
    experiment.add_argument("--match-probe", action="store_true",
                            help="Measure match owners, cache paths and exact input repetition")
    experiment.add_argument("--ocr-probe", action="store_true",
                            help="Measure true OCR inference and repeated positive observations")
    experiment.add_argument("--prepare", action="store_true",
                            help="Compare exact bounded preprocessing reuse")
    experiment.add_argument("--early-best", action="store_true",
                            help="Compare exact nonraw matching reuse before preprocessing")
    experiment.add_argument("--resize-template", action="store_true",
                            help="Compare exact small template resampling reuse")
    experiment.add_argument("--decode-template", action="store_true",
                            help="Compare exact template decoding across real replays")
    experiment.add_argument("--native-atoms", action="store_true",
                            help="Cross-case exact native atom observations on complete route replays")
    parser.add_argument("--expanded", action="store_true",
                        help="Include additional complete real route replays")
    parser.add_argument("--paired", action="store_true",
                        help="Verify once, then measure independent ABBA processes")
    args = parser.parse_args()
    candidate = next((name for selected, name in (
        (args.prepare, "prepare"), (args.strict, "strict"),
        (args.early_best, "early"), (args.resize_template, "resize"),
        (args.decode_template, "decode"), (args.native_atoms, "atom"),
    ) if selected), None)
    if args.paired and candidate is None:
        parser.error("--paired requires an explicit exact-reuse candidate")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        parser.error("--output must be an empty directory; preserve prior evidence")
    prefix = f"{check.PACKAGE}/tests"
    targets = [
        f"{prefix}/test_shared_pc_business_replay.py::test_world_boss_default_two_battles_receipt_and_closeout",
        f"{prefix}/test_shared_pc_remaining_routes.py::test_world_boss_default_two_battle_receipts",
        f"{prefix}/test_shared_pc_business_replay.py::test_penguin_purchase_default_fifty_receipt_and_closeout",
        f"{prefix}/test_shared_pc_business_replay.py::test_craft_equipment_default_ten_item_receipt_and_closeout",
        f"{prefix}/test_shared_pc_daily_combo.py::test_real_daily_combo_waits_for_lobby_before_next_route",
    ]
    if args.expanded or args.native_atoms:
        targets.extend([
            f"{prefix}/test_shared_pc_business_replay.py::test_pet_adoption_default_no_purchase_receipt_and_closeout",
            f"{prefix}/test_shared_pc_business_replay.py::test_sanctuary_default_claim_receipts_and_closeout",
            f"{prefix}/test_shared_pc_business_replay.py::test_story_default_battle_to_reward_and_next_stage",
            f"{prefix}/test_shared_pc_business_replay.py::test_arena_default_battle_to_result_receipt",
            f"{prefix}/test_shared_pc_remaining_routes.py::test_knights_donation_default_support_and_weekly_receipts",
            f"{prefix}/test_shared_pc_remaining_routes.py::test_moonlight_theater_default_free_ticket_watch_and_reward_receipt",
            f"{prefix}/test_shared_pc_remaining_routes.py::test_side_story_default_exhausted_entry_terminal",
        ])
    reports = {}
    if args.native_atoms:
        modes = ("off", "atom-verify", "atom-reuse")
    elif args.decode_template:
        modes = ("off", "decode-verify", "decode-reuse")
    elif args.early_best:
        modes = ("off", "early-verify", "early-reuse")
    elif args.resize_template:
        modes = ("off", "resize-verify", "resize-reuse")
    elif args.prepare:
        modes = ("off", "prepare-verify", "prepare-reuse")
    elif args.ocr_probe:
        targets.extend([
            f"{prefix}/test_shared_pc_remaining_routes.py::test_labyrinth_stone_default_real_purchase_and_giveup_receipt",
            f"{prefix}/test_shared_pc_remaining_routes.py::test_hero_synthesis_default_verified_empty_scan",
        ])
        modes = ("off", "ocr-timing", "ocr-content")
    elif args.match_probe:
        modes = ("off", "probe-timing", "probe-content")
    elif args.fixture_factorial:
        modes = ("trim1-128", "trim0-128", "trim1-64", "trim0-64")
    else:
        modes = ("off", "strict-verify", "strict-reuse") if args.strict else ("off", "verify", "reuse")
    order = run_order(modes, paired=args.paired)
    try:
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=check.WORKSPACE / check.PACKAGE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False,
        )
        head = revision.stdout.strip() if revision.returncode == 0 else None
    except OSError:
        head = None
    (output / "environment.json").write_text(json.dumps({
        "head": head, "python": sys.version, "platform": platform.platform(),
        "targets": targets, "order": order,
        "settings": {name: os.environ.get(name) for name in (
            "EPIC7_MATCH_CACHE", "EPIC7_TEST_FIXTURE_CACHE",
            "EPIC7_TEST_FIXTURE_CACHE_MIB", "EPIC7_TEST_TRIM_WS",
            "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS",
        )},
    }, indent=2), encoding="utf-8")
    for label, mode in order:
        xml = output / f"{label}.xml"
        env = dict(os.environ)
        env.pop("PYTEST_ADDOPTS", None)
        env.pop("EPIC7_REPLAY_READONLY_SOURCE", None)
        env.pop("EPIC7_REPLAY_MATCH_PROBE", None)
        env.pop("EPIC7_REPLAY_OCR_PROBE", None)
        if mode.startswith("ocr-"):
            env["EPIC7_REPLAY_OCR_PROBE"] = mode.removeprefix("ocr-")
        if mode.startswith("probe-"):
            env["EPIC7_REPLAY_MATCH_PROBE"] = mode.removeprefix("probe-")
        env["EPIC7_TEST_CACHE_STATS"] = "1"
        env["EPIC7_REPLAY_VISION_CACHE"] = mode if mode in (
            "verify", "reuse", "strict-verify", "strict-reuse",
            "prepare-verify", "prepare-reuse",
            "early-verify", "early-reuse", "resize-verify", "resize-reuse",
            "decode-verify", "decode-reuse", "atom-verify", "atom-reuse",
        ) else "off"
        if args.fixture_factorial:
            trim, budget = mode.split("-")
            env["EPIC7_TEST_TRIM_WS"] = trim[-1]
            env["EPIC7_TEST_FIXTURE_CACHE"] = "1"
            env["EPIC7_TEST_FIXTURE_CACHE_MIB"] = budget
        metrics = output / f"{label}-metrics.json"
        env["EPIC7_PYTEST_METRICS"] = str(metrics)
        command = [sys.executable, "-m", "pytest", "-q", "-s", f"--junitxml={xml}", *targets]
        started = time.perf_counter()
        result = subprocess.run(command, cwd=check.WORKSPACE, env=env, check=False,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        elapsed = time.perf_counter() - started
        log = result.stdout.decode("utf-8", errors="replace")
        (output / f"{label}.log").write_text(log, encoding="utf-8")
        print(log, flush=True)
        records = [
            json.loads(line.split("[replay-vision-cache] ", 1)[1])
            for line in log.splitlines() if "[replay-vision-cache] {" in line
        ]
        reports[label] = {
            "mode": mode, "wall_seconds": elapsed, "exit": result.returncode,
            "outcomes": outcomes(xml) if xml.exists() else [],
            "cache": records,
            "match_probe": [
                json.loads(line.split("[match-probe] ", 1)[1])
                for line in log.splitlines() if "[match-probe] {" in line
            ],
            "ocr_probe": [
                json.loads(line.split("[ocr-probe] ", 1)[1])
                for line in log.splitlines() if "[ocr-probe] {" in line
            ],
            "fixture_cache": [line for line in log.splitlines() if "[fixture-cache]" in line],
            "process_metrics": json.loads(metrics.read_text(encoding="utf-8")) if metrics.exists() else None,
        }
        (output / "comparison.json").write_text(json.dumps(reports, indent=2), encoding="utf-8")
        if candidate and mode == f"{candidate}-verify" and (
            result.returncode != 0 or not verification_ok(records, candidate)
        ):
            print("[replay-experiment] verification failed; reuse not executed", flush=True)
            return 1
        if result.returncode != 0:
            print(f"[replay-experiment] {label} failed; stopping this experiment", flush=True)
            return 1
    baseline = reports[modes[0]]["outcomes"]
    valid = any(case[2] == "passed" for case in baseline) and all(
        item["exit"] == 0 and item["outcomes"] == baseline
        for item in reports.values()
    )
    if args.ocr_probe:
        valid = valid and all(
            bool(reports[mode]["ocr_probe"]) and any(
                record["counts"].get("calls", 0) > 0
                for record in reports[mode]["ocr_probe"]
            )
            for mode in modes[1:]
        )
        categories = ("unsupported", "mutated_input", "empty_or_unsupported_output",
                      "unserializable_output", "repeat_positive", "first_positive",
                      "untracked_capacity")
        valid = valid and all(
            record["counts"].get("completed", 0)
            == sum(record["counts"].get(category, 0) for category in categories)
            and record["counts"].get("repeat_positive", 0)
            == sum(record["counts"].get(category, 0)
                   for category in ("repeat_equal", "repeat_divergent"))
            for record in reports["ocr-content"]["ocr_probe"]
        )
    elif args.match_probe:
        valid = valid and all(
            bool(reports[mode]["match_probe"]) and any(
                record["counts"].get("best_match/best_match/calls", 0) > 0
                for record in reports[mode]["match_probe"]
            )
            for mode in modes[1:]
        )
        valid = valid and all(
            sum(record["counts"].get(f"best_match/{category}", 0)
                for category in ("hit", "miss", "disabled", "error", "unclassified"))
            == record["counts"].get("best_match/best_match/calls", 0)
            and record["counts"].get("best_match/unclassified", 0) == 0
            for mode in modes[1:] for record in reports[mode]["match_probe"]
        )
    elif args.fixture_factorial:
        valid = valid and all(bool(item["fixture_cache"]) for item in reports.values())
    else:
        valid = valid and all(bool(reports[mode]["cache"]) for mode in modes[1:])
    if candidate:
        verify = reports[f"{candidate}-verify"]["cache"]
        valid = valid and verification_ok(verify, candidate)
        valid = valid and all(
            sum(record.get(f"{candidate}_hits", 0) for record in item["cache"]) > 0
            for item in reports.values() if item["mode"] == f"{candidate}-reuse"
        )
    if args.native_atoms:
        valid = valid and all(
            sum(record.get("atom_cross_case_hits", 0) for record in item["cache"]) > 0
            for item in reports.values() if item["mode"] != "off"
        )
    if args.paired:
        baseline_times = [reports[label]["wall_seconds"] for label in ("off", "off-2")]
        reuse_mode = modes[2]
        reuse_times = [reports[label]["wall_seconds"] for label in (reuse_mode, f"{reuse_mode}-2")]
        summary = {
            "order": order, "outcomes_equal": valid,
            "baseline_seconds": baseline_times, "reuse_seconds": reuse_times,
            "baseline_median_seconds": median(baseline_times),
            "reuse_median_seconds": median(reuse_times),
            "paired_reductions_seconds": [
                baseline_times[0] - reuse_times[0],
                baseline_times[1] - reuse_times[1],
            ],
            "process_metrics_complete": all(item["process_metrics"] is not None
                                            for item in reports.values()),
        }
        (output / "paired-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print("[replay-paired] " + json.dumps(summary), flush=True)
    print(f"[replay-experiment] outcomes_equal={valid}", flush=True)
    for mode, item in reports.items():
        print(f"[replay-experiment] {mode}: {item['wall_seconds']:.2f}s", flush=True)
        print("[replay-process-metrics] " + json.dumps({
            "mode": mode, "metrics": item["process_metrics"],
        }), flush=True)
    return 0 if valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
