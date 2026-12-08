"""Measure one complete offline suite without changing its selection or process model."""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path
from xml.etree import ElementTree

from auto_game_unified.tools import check


def junit_summary(path: Path) -> dict:
    root = ElementTree.parse(path).getroot()
    cases = list(root.iter("testcase"))
    files: dict[str, float] = {}
    durations = []
    for case in cases:
        name = case.get("name", "")
        classname = case.get("classname", "")
        seconds = float(case.get("time", "0"))
        module = next(
            (part for part in classname.split(".") if part.startswith("test_")),
            classname,
        )
        files[module] = files.get(module, 0.0) + seconds
        durations.append({"case": f"{classname}::{name}", "seconds": seconds})
    return {
        "xml_cases": len(cases),
        "xml_failures": sum(case.find("failure") is not None for case in cases),
        "xml_errors": sum(case.find("error") is not None for case in cases),
        "xml_skipped": sum(case.find("skipped") is not None for case in cases),
        "xml_case_seconds": sum(files.values()),
        "file_seconds": dict(sorted(files.items(), key=lambda item: item[1], reverse=True)),
        "slow_cases": sorted(durations, key=lambda item: item["seconds"], reverse=True)[:30],
    }


def full_command(xml: Path) -> list[str]:
    return [
        sys.executable, "-m", "pytest", "-q", "--durations=10",
        f"--junitxml={xml}", f"{check.PACKAGE}/tests",
    ]


def measure(output: Path) -> int:
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    xml = output / "junit.xml"
    metrics = output / "pytest-metrics.json"
    report = output / "performance.json"
    collection = output / "collection.json"
    inventory = output / "test-inventory.json"
    for path in (xml, metrics, report, collection, inventory):
        path.unlink(missing_ok=True)

    env = dict(os.environ)
    # Neither local selection flags nor this runner's output directory may
    # leak into pytest or auxiliary pytest instances launched by tests.
    env.pop("PYTEST_ADDOPTS", None)
    env.pop("EPIC7_CI_PERFORMANCE_DIR", None)
    env["EPIC7_PYTEST_METRICS"] = str(metrics)
    env["EPIC7_TEST_COLLECTION"] = str(collection)
    env["EPIC7_TEST_CACHE_STATS"] = "1"

    command = full_command(xml)
    started = time.perf_counter()
    result = subprocess.run(command, cwd=check.WORKSPACE, env=env, check=False)
    elapsed = time.perf_counter() - started
    data = {
        "exit_code": result.returncode,
        "wall_seconds": elapsed,
        "platform": platform.platform(),
        "python": sys.version,
        "logical_cpus": os.cpu_count(),
        "revision": os.environ.get("GITHUB_SHA"),
        "runner_image": os.environ.get("ImageVersion"),
        "execution": "single-process-complete-suite",
        "settings": {
            key: env.get(key) for key in (
                "EPIC7_TEST_FIXTURE_CACHE", "EPIC7_TEST_FIXTURE_CACHE_MIB",
                "EPIC7_TEST_TRIM_WS", "EPIC7_MATCH_CACHE",
                "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS",
            )
        },
        "process_metrics": None,
        "junit": None,
        "measurement_errors": [],
    }
    try:
        data["junit"] = junit_summary(xml)
    except (OSError, ValueError, ElementTree.ParseError) as error:
        data["measurement_errors"].append(f"JUnit unavailable: {error}")
    try:
        values = json.loads(metrics.read_text(encoding="utf-8"))
        if not isinstance(values.get("peak_wset_bytes"), int) or values["peak_wset_bytes"] <= 0:
            raise ValueError("invalid working set measurement")
        data["process_metrics"] = values
    except (OSError, ValueError, TypeError, AttributeError) as error:
        data["measurement_errors"].append(f"Process metrics unavailable: {error}")
    try:
        from auto_game_unified.tools.test_inventory import build_report

        coverage = build_report(check.PACKAGE_DIR, collection)
        inventory.write_text(json.dumps(coverage, ensure_ascii=False, indent=2), encoding="utf-8")
        data["collection_summary"] = {
            key: coverage[key] for key in ("collected", "files", "layer_counts", "declared_not_collected")
        }
        print(f"[inventory] {data['collection_summary']}", flush=True)
    except (OSError, ValueError, KeyError, TypeError, SyntaxError) as error:
        data["measurement_errors"].append(f"Test inventory unavailable: {error}")
    report.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[performance] Full suite wall time: {elapsed:.2f}s; exit={result.returncode}", flush=True)
    if data["process_metrics"] is not None:
        peak = data["process_metrics"]["peak_wset_bytes"] / 1024**2
        print(f"[performance] pytest peak working set: {peak:.2f} MiB", flush=True)
    for error in data["measurement_errors"]:
        print(f"[performance] {error}", flush=True)
    # A measurement gap is not a passing performance claim. Functional CI
    # still uses the real pytest exit status, independently of the report.
    return result.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    return measure(parser.parse_args().output)


if __name__ == "__main__":
    raise SystemExit(main())
