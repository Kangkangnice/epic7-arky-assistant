"""Measure the same existing tests from fixed Git snapshots in one Windows job."""
from __future__ import annotations

import argparse
import ast
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from time import perf_counter

SNAPSHOTS = (
    ("46", "1ccbbd71f534f6d9d0cc017cd57c8b41c3dfa774"),
    ("47", "abe1cac112e16ebd4e2c649776c22c7a5f2f1caa"),
    ("48", "6e985046536ea61cf6139665ce9d913da6ccdc75"),
    ("50", "1d18aa78529929bd50d2669fc68c19cb49cd0553"),
    ("77", "9af43f4552643b9acd8906b6cdd2d2b18a7356ec"),
)

CASES = {
    "test_shared_pc_business_replay.py": (
        "test_activity_story_default_manual_start",
        "test_pet_adoption_default_no_purchase_receipt_and_closeout",
        "test_story_default_battle_to_reward_and_next_stage",
        "test_repeat_default_battle_to_replay_receipt",
        "test_expedition_default_battle_to_result_receipt",
        "test_arena_default_battle_to_result_receipt",
    ),
    "test_shared_pc_remaining_routes.py": (
        "test_story_default_resume_completion_receipt",
        "test_labyrinth_stone_default_real_purchase_and_giveup_receipt",
        "test_side_story_default_exhausted_entry_terminal",
        "test_expedition_default_empty_posters_terminal",
        "test_arena_default_result_confirmation_receipt",
        "test_tower_default_conquered_terminal",
        "test_hero_synthesis_default_verified_empty_scan",
    ),
    "test_navigation.py": (
        "test_arena_navigation_uses_mode_selection_page",
        "test_expedition_navigation_uses_verified_three_step_route",
        "test_worldboss_home_is_reached_after_the_support_reward_popup_is_closed",
        "test_expedition_navigation_follows_the_card_after_season_rotation",
    ),
}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def manifest(checkout):
    bodies = {}
    files = {}
    for filename, names in CASES.items():
        path = checkout / "tests" / filename
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        files[filename] = digest(path)
        for name in names:
            matches = [n for n in ast.walk(tree)
                       if isinstance(n, ast.FunctionDef) and n.name == name]
            if len(matches) != 1:
                raise RuntimeError(f"{filename}:{name} not unique")
            bodies[f"{filename}::{name}"] = sha256(
                ast.dump(matches[0], include_attributes=False).encode("utf-8")
            ).hexdigest()
    return {"test_definitions": bodies, "test_files": files}


def command(*args, cwd):
    return subprocess.check_output(args, cwd=cwd, text=True, encoding="utf-8",
                                   errors="replace").strip()


def summarize(payload, seconds, meta):
    counts = Counter()
    durations = Counter()
    outcomes = {}
    for node, row in payload["rows"].items():
        counts.update(row["counts"])
        durations.update(row["seconds"])
        outcomes[node] = {phase: info["outcome"] for phase, info in row["phases"].items()}
    return {
        **meta, "wall_seconds": seconds, "exit": payload["exit"],
        "nodes": payload["nodes"], "outcomes": outcomes,
        "native_counts": dict(counts), "native_seconds": dict(durations),
        "environment": payload["environment"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--worktrees", required=True, type=Path)
    args = parser.parse_args()
    repo, output, worktrees = (p.resolve() for p in (args.repo, args.output, args.worktrees))
    if output.exists() and any(output.iterdir()):
        parser.error("Output must be new")
    output.mkdir(parents=True, exist_ok=True)
    worktrees.mkdir(parents=True, exist_ok=True)
    with (output / "dependencies.txt").open("w", encoding="utf-8") as sink:
        subprocess.run([sys.executable, "-m", "pip", "freeze"], stdout=sink, check=True)
    plugin = Path(__file__).resolve().parent
    results = []
    for label, sha in SNAPSHOTS:
        parent = worktrees / label
        parent.mkdir()
        checkout = parent / "auto_game_unified"
        subprocess.run(["git", "worktree", "add", "--detach", str(checkout), sha],
                       cwd=repo, check=True)
        definitions = manifest(checkout)
        measured = output / f"{label}-probe.json"
        env = os.environ.copy()
        env.update({
            "PYTHONPATH": str(plugin),
            "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
            "PYTEST_ADDOPTS": "", "OMP_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
            "EPIC7_MATCH_CACHE": "1", "EPIC7_TEST_FIXTURE_CACHE": "1",
            "EPIC7_TEST_FIXTURE_CACHE_MIB": "32",
            "EPIC7_TEST_TRIM_WS": "0",
            "EPIC7_HISTORY_PROBE_OUTPUT": str(measured),
        })
        targets = [f"auto_game_unified/tests/{name}" for name in CASES]
        selector = " or ".join(name for names in CASES.values() for name in names)
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
               "-p", "history_perf_probe", "-k", selector,
               "--junitxml=" + str(output / f"{label}.xml"),
               "--basetemp=" + str(output / f"{label}-tmp"), *targets]
        started = perf_counter()
        with (output / f"{label}.log").open("w", encoding="utf-8") as sink:
            completed = subprocess.run(cmd, cwd=parent, env=env, stdout=sink,
                                       stderr=subprocess.STDOUT, timeout=600)
        seconds = perf_counter() - started
        meta = {"label": label, "sha": command("git", "rev-parse", "HEAD", cwd=checkout),
                **definitions, "process_exit": completed.returncode}
        if not measured.exists():
            raise RuntimeError(f"{label}: missing probe data; inspect log")
        data = json.loads(measured.read_text(encoding="utf-8"))
        result = summarize(data, seconds, meta)
        results.append(result)
        (output / "summary.json").write_text(
            json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print("[history-perf] " + json.dumps({
            k: v for k, v in result.items()
            if k not in ("test_definitions", "test_files", "nodes", "outcomes")
        } | {"node_count": len(result["nodes"])}, ensure_ascii=False), flush=True)
        if completed.returncode != 0 or data["exit"] != 0:
            raise RuntimeError(f"{label}: baseline replay failed; no valid performance comparison")
        expected = {name for names in CASES.values() for name in names}
        actual = {node.rsplit("::", 1)[-1].split("[", 1)[0] for node in data["nodes"]}
        if actual != expected:
            raise RuntimeError(f"{label}: selected function set differs")
    first = results[0]
    for row in results[1:]:
        if row["nodes"] != first["nodes"] or row["outcomes"] != first["outcomes"]:
            raise RuntimeError("Historical nodes/outcomes differ; inspect reports")
        if row["test_definitions"] != first["test_definitions"]:
            print(f"[history-perf] {row['label']}: test definition changed; "
                  "interpret affected nodes separately", flush=True)
    print("[history-perf] identical collected nodes and outcomes; sample only", flush=True)


if __name__ == "__main__":
    main()
