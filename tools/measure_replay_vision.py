"""Run a focused, explicit replay experiment; never issue full-suite approval."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    experiment = parser.add_mutually_exclusive_group()
    experiment.add_argument("--strict", action="store_true", help="Measure strict final-result reuse instead of response maps")
    experiment.add_argument("--readonly-source", action="store_true",
                            help="Compare internal immutable fixture borrowing with normal copies")
    experiment.add_argument("--fixture-factorial", action="store_true",
                            help="Compare working-set trim and 64/128 MiB fixture budgets")
    experiment.add_argument("--match-probe", action="store_true",
                            help="Measure match owners, cache paths and exact input repetition")
    experiment.add_argument("--ocr-probe", action="store_true",
                            help="Measure true OCR inference and repeated positive observations")
    experiment.add_argument("--prepare", action="store_true",
                            help="Compare exact bounded preprocessing reuse")
    experiment.add_argument("--hash-stream", action="store_true",
                            help="Compare exact SHA-256 keys without contiguous ROI copies")
    experiment.add_argument("--early-best", action="store_true",
                            help="Compare exact nonraw matching reuse before preprocessing")
    experiment.add_argument("--resize-template", action="store_true",
                            help="Compare exact small template resampling reuse")
    experiment.add_argument("--decode-template", action="store_true",
                            help="Compare exact template decoding across real replays")
    parser.add_argument("--expanded", action="store_true",
                        help="Include additional complete real route replays")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    prefix = f"{check.PACKAGE}/tests"
    targets = [
        f"{prefix}/test_shared_pc_business_replay.py::test_world_boss_default_two_battles_receipt_and_closeout",
        f"{prefix}/test_shared_pc_remaining_routes.py::test_world_boss_last_attempt_receipt_and_back_closeout",
        f"{prefix}/test_shared_pc_business_replay.py::test_penguin_purchase_default_fifty_receipt_and_closeout",
        f"{prefix}/test_shared_pc_business_replay.py::test_craft_equipment_default_ten_item_receipt_and_closeout",
        f"{prefix}/test_shared_pc_daily_combo.py::test_real_daily_combo_waits_for_lobby_before_next_route",
    ]
    if args.expanded:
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
    if args.decode_template:
        modes = ("off", "decode-verify", "decode-reuse")
    elif args.early_best:
        modes = ("off", "early-verify", "early-reuse")
    elif args.resize_template:
        modes = ("off", "resize-verify", "resize-reuse")
    elif args.hash_stream:
        modes = ("off", "hash-verify", "hash-stream")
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
    elif args.readonly_source:
        modes = ("off", "readonly-source")
    elif args.fixture_factorial:
        modes = ("trim1-128", "trim0-128", "trim1-64", "trim0-64")
    else:
        modes = ("off", "strict-verify", "strict-reuse") if args.strict else ("off", "verify", "reuse")
    for mode in modes:
        xml = output / f"{mode}.xml"
        xml.unlink(missing_ok=True)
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
            "prepare-verify", "prepare-reuse", "hash-verify", "hash-stream",
            "early-verify", "early-reuse", "resize-verify", "resize-reuse",
            "decode-verify", "decode-reuse",
        ) else "off"
        if mode == "readonly-source":
            env["EPIC7_REPLAY_READONLY_SOURCE"] = "1"
        if args.fixture_factorial:
            trim, budget = mode.split("-")
            env["EPIC7_TEST_TRIM_WS"] = trim[-1]
            env["EPIC7_TEST_FIXTURE_CACHE"] = "1"
            env["EPIC7_TEST_FIXTURE_CACHE_MIB"] = budget
        metrics = output / f"{mode}-metrics.json"
        metrics.unlink(missing_ok=True)
        env["EPIC7_PYTEST_METRICS"] = str(metrics)
        command = [sys.executable, "-m", "pytest", "-q", "-s", f"--junitxml={xml}", *targets]
        started = time.perf_counter()
        result = subprocess.run(command, cwd=check.WORKSPACE, env=env, check=False,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        elapsed = time.perf_counter() - started
        log = result.stdout.decode("utf-8", errors="replace")
        (output / f"{mode}.log").write_text(log, encoding="utf-8")
        print(log, flush=True)
        records = [
            json.loads(line.split("[replay-vision-cache] ", 1)[1])
            for line in log.splitlines() if "[replay-vision-cache] {" in line
        ]
        reports[mode] = {
            "wall_seconds": elapsed, "exit": result.returncode,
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
    baseline = reports[modes[0]]["outcomes"]
    valid = bool(baseline) and all(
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
    elif args.readonly_source or args.fixture_factorial:
        valid = valid and all(bool(item["fixture_cache"]) for item in reports.values())
        if args.readonly_source:
            lines = reports["readonly-source"]["fixture_cache"]
            valid = valid and any(
                int(field.split("=", 1)[1]) > 0
                for line in lines for field in line.split()
                if field.startswith("readonly_hits=")
            )
    else:
        valid = valid and all(bool(reports[mode]["cache"]) for mode in modes[1:])
    if args.hash_stream:
        verify = reports["hash-verify"]["cache"]
        stream = reports["hash-stream"]["cache"]
        valid = valid and sum(r.get("hash_verified", 0) for r in verify) > 0
        valid = valid and sum(r.get("hash_streamed", 0) for r in stream) > 0
        valid = valid and all(r.get("hash_streamed", 0) == r.get("hash_verified", 0)
                              for r in verify)
        valid = valid and all(
            r.get("hash_calls", 0) == r.get("hash_streamed", 0) + r.get("hash_bypassed", 0)
            for r in verify + stream
        )
    candidate = next((name for selected, name in (
        (args.prepare, "prepare"), (args.strict, "strict"),
        (args.early_best, "early"), (args.resize_template, "resize"),
        (args.decode_template, "decode"),
    ) if selected), None)
    if candidate:
        verify = reports[f"{candidate}-verify"]["cache"]
        reuse = reports[f"{candidate}-reuse"]["cache"]
        valid = valid and sum(r.get(f"{candidate}_verified", 0) for r in verify) > 0
        valid = valid and sum(r.get(f"{candidate}_hits", 0) for r in reuse) > 0
        valid = valid and all(
            r.get(f"{candidate}_hits", 0) == r.get(f"{candidate}_verified", 0)
            for r in verify
        )
    print(f"[replay-experiment] outcomes_equal={valid}", flush=True)
    for mode, item in reports.items():
        print(f"[replay-experiment] {mode}: {item['wall_seconds']:.2f}s", flush=True)
        print("[replay-process-metrics] " + json.dumps({
            "mode": mode, "metrics": item["process_metrics"],
        }), flush=True)
    return 0 if valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
