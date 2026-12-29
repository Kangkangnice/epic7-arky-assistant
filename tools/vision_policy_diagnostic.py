"""Validate completed offline geometry experiments, not production approval.

A rejected candidate is evidence, not a successful business replay. Execute
the unchanged experiment CLI and preserve its original report and return code.
Only specifically reproduced candidate rejections may satisfy this diagnostic
contract; execution errors, new failure signatures and incomplete evidence fail.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import subprocess
import sys

POLICIES = {"bounded_geometry": "below_threshold", "calibrated_geometry": "uncalibrated"}
FIXTURE = "epic7_arena/result_victory_pc_live_20261101.png"
FRAME_SHA = "d04973339c0d6de857992190a28031df8d31c55106c98cb6e31fe35be6b140ca"
TEMPLATE_SHA = "d074ad383d7de7c73cabb5f7c6716e1ab74e1107a3537c6f3d3a1fff303d1ba7"
# The same real PC confirmation crop has two independent business consumers.
# Match the observed failure phase/message AND the immutable rejection evidence.
CONFIRM_REJECTIONS = {
    "tests/test_shared_pc_business_replay.py::test_arena_default_battle_to_result_receipt[pc]":
        "RuntimeError: 战斗画面持续无法识别超时；诊断=",
    "tests/test_shared_pc_remaining_routes.py::test_arena_default_result_confirmation_receipt[pc]":
        "AssertionError: arena: action order mismatch on arena_result: got click/opening-resume-probe, expected click/confirm-result;",
}
# These deliberately unavailable real progression sequences are skipped by
# both the production replay and the experiments. New skips need review.
KNOWN_SKIPS = {
    "tests/test_shared_pc_business_replay.py::test_business_replay_blocked_by_missing_battle_progress_input[tower-first_gap0-emulator]",
    "tests/test_shared_pc_business_replay.py::test_business_replay_blocked_by_missing_battle_progress_input[tower-first_gap0-pc]",
    "tests/test_shared_pc_remaining_routes.py::test_labyrinth_stone_default_real_purchase_and_giveup_receipt[emulator]",
    "tests/test_shared_pc_remaining_routes.py::test_labyrinth_stone_default_real_purchase_and_giveup_receipt[pc]",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def score(match):
    value = match["score"]
    require(type(value) in (int, float) and math.isfinite(value), "invalid match score")
    return value


def difference_counts(rows):
    counts = Counter()
    for row in rows:
        key = (row["anchor"], row["status"], row["reason"])
        count = row["count"]
        require(key not in counts and type(count) is int and count > 0, "invalid difference summary")
        counts[key] = count
    return counts


def verify_confirmation_rejection(nodeid, failures, details, policy):
    require(nodeid in CONFIRM_REJECTIONS, f"new experimental failure: {nodeid}")
    require(len(failures) == 1 and failures[0]["phase"] == "call"
            and failures[0]["message"].startswith(CONFIRM_REJECTIONS[nodeid]),
            f"unexpected failure signature: {nodeid}")
    require(len(details) == 1, f"unexpected/missing rejection details: {nodeid}")
    row = details[0]
    expected = {
        "anchor": "confirm", "status": "legacy_only", "reason": POLICIES[policy],
        "backend": "pc", "mode": "raw", "threshold": 0.9, "roi": [0, 0, 420, 202],
        "reference_size": [420, 202], "frame_shape": [202, 420, 3],
        "frame_sha256": FRAME_SHA, "patch_sha256": FRAME_SHA, "template_sha256": TEMPLATE_SHA,
        "fixture_origins": [FIXTURE], "fixture_regions": [
            {"origin": FIXTURE, "region": [1500, 878, 420, 202], "source_size": [1920, 1080]},
        ],
        "profile": None, "candidate": None,
    }
    require(all(row[key] == value for key, value in expected.items()),
            f"PC confirmation rejection evidence changed: {nodeid}")
    # Preserve the caller's original threshold, not a fitted acceptance score.
    require(score(row["native"]) < row["threshold"] <= score(row["legacy"])
            and row["legacy"]["center"] == [249, 118] and row["legacy"]["scale"] == 1.0,
            f"production compatibility no longer proves the expected confirmation: {nodeid}")
    attempts = row["attempts"]
    expected_scales = {1.0, 0.97, 0.98, 0.99, 1.01, 1.02, 1.03} if policy == "bounded_geometry" else {1.0}
    require(len(attempts) == len(expected_scales)
            and {a["scale"] for a in attempts} == expected_scales
            and attempts[0]["match"] == row["native"]
            and all(score(a["match"]) < row["threshold"] for a in attempts),
            f"incomplete or changed pure geometry attempts: {nodeid}")


def verify_report(report, policy, exit_code):
    require(exit_code in (0, 1), f"experiment execution failed: exit={exit_code}")
    require(report["schema"] == 3
            and report["scope"] == "offline experimental action replay, not production approval",
            "unexpected experimental report schema/scope")
    summary, outcomes, tests = report["summary"], report["outcomes"], report["tests"]
    collected, failures = report["collected"], report["failures"]
    require(summary["policy"] == policy and summary["pytest_exit_code"] == exit_code,
            "experiment process/report exit or policy mismatch")
    require(collected and len(set(collected)) == len(collected)
            and set(collected) == set(outcomes) == set(tests),
            "missing, duplicate or incomplete experimental replay collection")
    require(set(CONFIRM_REJECTIONS) <= set(collected), "missing independent PC confirmation replays")
    require(set(outcomes.values()) <= {"passed", "failed", "skipped"}
            and Counter(outcomes.values()) == summary["test_outcomes"],
            "invalid experiment outcomes")
    skipped = {node for node, outcome in outcomes.items() if outcome == "skipped"}
    require(skipped <= KNOWN_SKIPS, f"unexpected experimental skips: {sorted(skipped - KNOWN_SKIPS)}")
    failed = {node for node, outcome in outcomes.items() if outcome == "failed"}
    require(failed == set(failures) and bool(failed) == (exit_code == 1),
            "experiment exit/failure records mismatch")
    require(summary["unattributed_differences"] == 0 and summary["detail_budget_skipped"] == 0,
            "experimental difference evidence is incomplete")

    totals, profiles, differences = Counter(), Counter(), Counter()
    for node, row in tests.items():
        totals.update(row["counts"])
        profiles.update(row["profile_counts"])
        details = row["difference_details"]
        counts = Counter((d["anchor"], d["status"], d["reason"]) for d in details)
        require(row["detail_budget_skipped"] == 0 and all(d["fixture_origins"] for d in details)
                and counts == difference_counts(row["differences"]),
                f"missing or unattributed difference report: {node}")
        differences.update(counts)
        if node in failed:
            verify_confirmation_rejection(node, failures[node], details, policy)
    require(totals == summary["counts"] and profiles == summary["profile_counts"]
            and differences == difference_counts(summary["differences"]) and totals["calls"] > 0,
            "experimental aggregate does not match complete reports")
    require(policy != "calibrated_geometry" or profiles["measured_native_misses"] > 0,
            "calibrated decision coverage missing")
    return {
        "policy": policy, "experiment_exit_code": exit_code,
        "experiment_result": "candidate_rejected" if failed else "candidate_replay_passed",
        "production_approved": False, "diagnostic_evidence_valid": True,
        "rejected_replays": sorted(failed),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", choices=sorted(POLICIES), required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.report.exists():
        parser.error("use a fresh report path; previous reports cannot certify this run")
    result = subprocess.run([
        sys.executable, "-m", "auto_game_unified.tools.vision_policy_replay",
        "--policy", args.policy, "--report", str(args.report),
    ], check=False)
    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        status = verify_report(report, args.policy, result.returncode)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
        print(f"::error::Geometry experimental diagnostic failed (exit={result.returncode}): {error}")
        return 1
    print(json.dumps(status, ensure_ascii=False))
    if status["rejected_replays"]:
        print("::warning::Pure geometry candidate rejected; original failure report retained. Not production approval.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
