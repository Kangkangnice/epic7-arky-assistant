"""One-off #129 full-file Windows research: ABBA and every-hit verification."""
from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

ROOT = Path.cwd()
REPO = ROOT / "auto_game_unified"
FILES = {
    "business": ("test_shared_pc_business_replay.py", 102),
    "maze": ("test_labyrinth_stone.py", 181),
    "remaining": ("test_shared_pc_remaining_routes.py", None),
}


def main() -> None:
    experiment = sys.argv[1]
    file, expected_count = FILES[experiment]
    sample = "auto_game_unified/tests/" + file
    output = ROOT / "research-129-results"
    output.mkdir(exist_ok=True)
    revision = subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], text=True).strip()
    env0 = os.environ.copy()
    env0.update({"EPIC7_TEST_TRIM_WS": "1", "EPIC7_MATCH_CACHE": "1", "EPIC7_TEST_SCOPED_SOURCE": "off"})
    with (output / "dependencies.txt").open("w", encoding="utf-8") as log:
        subprocess.run([sys.executable, "-m", "pip", "freeze"], stdout=log, check=True)
    runs: list[dict] = []
    expected = None
    for index, variant in enumerate(("A", "B", "B", "A", "verify"), 1):
        stem = f"{index:02}-{variant}"
        env = env0.copy()
        metrics = output / (stem + "-metrics.json")
        stats_file = output / (stem + "-source.json")
        xml = output / (stem + ".xml")
        env["EPIC7_PYTEST_METRICS"] = str(metrics)
        env["EPIC7_SCOPED_RESEARCH_STATS"] = str(stats_file)
        mode = {"A": "off", "B": "reuse", "verify": "verify"}[variant]
        env["EPIC7_TEST_SCOPED_SOURCE"] = mode
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                   "--durations=40", "--junitxml", str(xml), sample]
        start = time.perf_counter()
        with (output / (stem + ".log")).open("w", encoding="utf-8") as log:
            process = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=env)
        elapsed = time.perf_counter() - start
        if process.returncode:
            raise RuntimeError(f"{stem}: exit {process.returncode}; inspect log")
        cases = ET.parse(xml).findall(".//testcase")
        nodes = sorted((case.attrib["classname"], case.attrib["name"], case.find("skipped") is not None) for case in cases)
        assert nodes and len(nodes) == len(set(nodes)), (stem, len(nodes))
        if expected_count is not None:
            assert len(nodes) == expected_count, (stem, len(nodes), expected_count)
        assert all(case.find(tag) is None for case in cases for tag in ("failure", "error"))
        if expected is None:
            expected = nodes
        else:
            assert nodes == expected, (stem, nodes)
        record = {"variant": variant, "revision": revision, "wall_seconds": elapsed,
                  "test_protocol_seconds": sum(float(case.attrib["time"]) for case in cases),
                  "nodes": nodes, "metrics": json.loads(metrics.read_text(encoding="utf-8"))}
        if variant != "A":
            stats = [json.loads(line) for line in stats_file.read_text(encoding="utf-8").splitlines()]
            assert len({r["nodeid"] for r in stats}) == len(stats)
            assert all(r["mode"] == mode for r in stats)
            hits = sum(r["stats"].get("hits", 0) for r in stats)
            verified = sum(r["stats"].get("verified", 0) for r in stats)
            record["source_stats"] = {"hits": hits, "verified": verified, "nodes": stats}
            assert hits > 0
            if variant == "verify":
                assert hits == verified
        else:
            assert not stats_file.exists()
        runs.append(record)
        (output / "report.json").write_text(json.dumps({"experiment": experiment, "file": file, "platform": platform.platform(), "python": sys.version, "cpus": os.cpu_count(), "runs": runs}, indent=2), encoding="utf-8")
    a = statistics.mean(r["wall_seconds"] for r in runs if r["variant"] == "A")
    b = statistics.mean(r["wall_seconds"] for r in runs if r["variant"] == "B")
    summary = {"A_seconds": a, "B_seconds": b, "observed_saving_seconds": a - b, "saving_percent": (a-b)/a*100}
    print(json.dumps(summary))
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
