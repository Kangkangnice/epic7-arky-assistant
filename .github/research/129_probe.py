"""One-off #129 Windows research: ABBA, same runner, intact assertions."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import pstats
import statistics
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ROOT = Path.cwd()
REPO = ROOT / "auto_game_unified"
BASE = "684cb8fd17b7d5c9580bc32131bd6642e6fe41a2"
CANDIDATE = "cd550b25a72b0bb77d1aab62b1f8c215ebb66b4b"
BUSINESS = "auto_game_unified/tests/test_shared_pc_business_replay.py::"
MAZE = "auto_game_unified/tests/test_labyrinth_stone.py::"
GATE = "auto_game_unified/tests/test_default_raw_cutover_gate.py::"
NEGATIVE = [BUSINESS + "test_labyrinth_original_purchase_scroll_and_return"]
HOT = [
    MAZE + "test_runner_records_real_swipes_and_requires_verified_shop_bottom",
    BUSINESS + "test_labyrinth_default_entry_from_team_with_verified_title",
    GATE + "test_default_labyrinth_purchase_scroll_and_return_in_original_pixels",
]


def main() -> None:
    experiment = sys.argv[1]
    output = ROOT / "research-129-results"
    output.mkdir(exist_ok=True)
    samples = NEGATIVE if experiment == "replay" else HOT
    expected_count = 2 if experiment == "replay" else 7
    runs: list[dict] = []
    expected_nodes = None
    env0 = os.environ.copy()
    env0.update({"EPIC7_TEST_TRIM_WS": "1", "EPIC7_MATCH_CACHE": "1"})
    with (output / "dependencies.txt").open("w", encoding="utf-8") as log:
        subprocess.run([sys.executable, "-m", "pip", "freeze"], stdout=log, check=True)
    for index, variant in enumerate(("A", "B", "B", "A", "verify") if experiment == "source" else ("A", "B", "B", "A"), 1):
        stem = f"{index:02}-{variant}"
        env = env0.copy()
        metrics = output / (stem + "-metrics.json")
        source_stats = output / (stem + "-source.json")
        xml = output / (stem + ".xml")
        env["EPIC7_PYTEST_METRICS"] = str(metrics)
        options: list[str] = []
        if experiment == "replay":
            revision = BASE if variant == "A" else CANDIDATE
            subprocess.run(["git", "-C", str(REPO), "checkout", "--detach", revision], check=True)
        elif experiment == "source":
            mode = {"A": "off", "B": "reuse", "verify": "verify"}[variant]
            options = ["-p", "auto_game_unified.tests.source_match_trial", "--source-match", mode]
            env["EPIC7_SOURCE_MATCH_STATS"] = str(source_stats)
        elif experiment == "trim":
            env["EPIC7_TEST_TRIM_WS"] = "1" if variant == "A" else "0"
        else:
            raise ValueError(experiment)
        revision = subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--durations=30", "--junitxml", str(xml), *options, *samples]
        start = time.perf_counter()
        with (output / (stem + ".log")).open("w", encoding="utf-8") as log:
            process = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=env)
        elapsed = time.perf_counter() - start
        if process.returncode:
            raise RuntimeError(f"{stem}: exit {process.returncode}; inspect log")
        cases = ET.parse(xml).findall(".//testcase")
        nodes = sorted((case.attrib["classname"], case.attrib["name"]) for case in cases)
        assert len(nodes) == expected_count == len(set(nodes)), (stem, nodes)
        assert all(case.find(name) is None for case in cases for name in ("skipped", "failure", "error"))
        if expected_nodes is None:
            expected_nodes = nodes
        else:
            assert nodes == expected_nodes, (stem, nodes)
        record = {
            "variant": variant, "revision": revision, "wall_seconds": elapsed,
            "test_protocol_seconds": sum(float(case.attrib["time"]) for case in cases),
            "nodes": nodes, "metrics": json.loads(metrics.read_text(encoding="utf-8")),
        }
        if experiment == "source" and variant != "A":
            assert source_stats.exists(), "Missing source-match evidence"
        if source_stats.exists():
            stats = json.loads(source_stats.read_text(encoding="utf-8"))
            record["source_stats"] = stats
            if variant in ("B", "verify"):
                assert stats["stats"]["hits"] > 0
            if variant == "verify":
                assert stats["stats"]["hits"] == stats["stats"]["verified"]
        runs.append(record)
        (output / "report.json").write_text(json.dumps({"experiment": experiment, "platform": platform.platform(), "python": sys.version, "cpus": os.cpu_count(), "runs": runs}, indent=2), encoding="utf-8")
    a = statistics.mean(r["wall_seconds"] for r in runs if r["variant"] == "A")
    b = statistics.mean(r["wall_seconds"] for r in runs if r["variant"] == "B")
    summary = {"A_seconds": a, "B_seconds": b, "observed_saving_seconds": a - b, "saving_percent": (a - b) / a * 100}
    print(json.dumps(summary))
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if experiment == "trim":
        # Separate non-timed run: identify hot Python/OpenCV calls, not part of ABBA.
        profile = output / "maze-profile.prof"
        with (output / "maze-profile.log").open("w", encoding="utf-8") as log:
            subprocess.run([sys.executable, "-m", "cProfile", "-o", str(profile), "-m", "pytest", "-q", "-p", "no:cacheprovider", MAZE + "test_runner_records_real_swipes_and_requires_verified_shop_bottom[none]"], env=env0, stdout=log, stderr=subprocess.STDOUT, check=True)
        with (output / "maze-profile-top.txt").open("w", encoding="utf-8") as log:
            pstats.Stats(str(profile), stream=log).sort_stats("cumulative").print_stats(100)
            pstats.Stats(str(profile), stream=log).sort_stats("tottime").print_stats(100)


if __name__ == "__main__":
    main()
