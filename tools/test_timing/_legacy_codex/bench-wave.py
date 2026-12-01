import json
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import uuid4

import psutil


scratch = Path(__file__).parent
baseline = json.loads((scratch / "continued-final-venv-timings.json").read_text(encoding="utf-8"))
timings = baseline["timings"]
package = Path("auto_game_unified")
available = {file.relative_to(package).as_posix() for file in (package / "tests").rglob("test_*.py")}
if available != timings.keys():
    raise SystemExit("Run from D:/AI/codex/auto_game with the test file set used to calibrate this plan.")
solo_names = {
    "test_arena_hero_lists", "test_route_acceptance", "test_vendor_manifest",
    "test_packaging_self_check", "test_evidence_diagnostics",
}
solo, other = [], []
small, duration = [], 0
for filename, seconds in sorted(timings.items()):
    if Path(filename).stem in solo_names:
        solo.append((seconds, [filename]))
    elif seconds >= 4:
        other.append((seconds, [filename]))
    else:
        small.append(filename)
        duration += seconds
        if duration >= 11:
            other.append((duration, small))
            small, duration = [], 0
if small:
    other.append((duration, small))
other.sort(reverse=True)
waves = [[group] for group in solo] + [other[i:i+2] for i in range(0, len(other), 2)]
label = sys.argv[1] if len(sys.argv) > 1 else "wave"
if label == "calibrated":
    old = json.loads((scratch / "wave-results.json").read_text(encoding="utf-8"))["waves"]
    removed = {1, 2, 3, 4, 7, 8, 11, 20}
    kept = [wave for i, wave in enumerate(waves) if i not in removed]
    new_pairs = [
        ((7, 0), (4, 0)),
        ((7, 1), (1, 0)),
        ((11, 0), (3, 0)),
        ((11, 1), (20, 0)),
        ((8, 1),),
        ((8, 0), (2, 0)),
    ]
    waves = kept + [[(0, old[wave]["files"][index]) for wave, index in pair] for pair in new_pairs]

assert sorted(file for wave in waves for _, files in wave for file in files) == sorted(timings)
runner = psutil.Process()
run_id = uuid4().hex[:8]
start = time.monotonic()
total_peak, passed, skipped, subtests, count = 0, 0, 0, 0, 0
results = []
for index, wave in enumerate(waves):
    workers = []
    wave_peak = 0
    wave_start = time.monotonic()
    for worker_index, (estimate, files) in enumerate(wave):
        prefix = scratch / f"{label}-{run_id}-{index:02}-{worker_index}"
        log = prefix.with_suffix(".log").open("w", encoding="utf-8")
        state = prefix.with_suffix(".state.json")
        profile = prefix.with_suffix(".timings.json")
        cmd = [
            sys.executable, str(scratch / "suite-architecture.py"), str(state), str(profile),
            "-q", "-p", "no:cacheprovider", "--tb=short", f"--basetemp={prefix}-pytest",
            *(f"auto_game_unified/{file}" for file in files),
        ]
        child = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
        workers.append((child, log, Path(log.name), profile, files))
    while any(child.poll() is None for child, *_ in workers):
        rss = runner.memory_info().rss
        for child, *_ in workers:
            try:
                root = psutil.Process(child.pid)
                processes = [root, *root.children(recursive=True)]
            except psutil.Error:
                continue
            for process in processes:
                try:
                    rss += process.memory_info().rss
                except psutil.Error:
                    continue
        wave_peak = max(wave_peak, rss)
        time.sleep(.08)
    for child, log, logfile, profile, files in workers:
        log.close()
        output = logfile.read_text(encoding="utf-8", errors="replace")
        if child.returncode != 0:
            print(output[-4000:], flush=True)
            raise SystemExit(child.returncode)
        run = json.loads(profile.read_text(encoding="utf-8"))
        count += run["count"]
        passed += int(re.search(r"(\d+) passed", output)[1])
        if match := re.search(r"(\d+) skipped", output):
            skipped += int(match[1])
        if match := re.search(r"(\d+) subtests passed", output):
            subtests += int(match[1])
    result = dict(index=index, seconds=round(time.monotonic()-wave_start, 2),
                  tree_peak_mib=round(wave_peak/2**20, 1), files=[files for _, files in wave])
    results.append(result)
    total_peak = max(total_peak, wave_peak)
    print(f"wave {index+1}/{len(waves)} {result['seconds']}s, {result['tree_peak_mib']} MiB: " +
          " + ".join(Path(files[0]).stem for _, files in wave), flush=True)

assert count == baseline["count"], (count, baseline["count"])
result = dict(seconds=round(time.monotonic()-start, 2), tree_peak_mib=round(total_peak/2**20, 1),
              count=count, passed=passed, skipped=skipped, subtests=subtests, waves=results)
(scratch / f"{label}-results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps({k: v for k, v in result.items() if k != "waves"}), flush=True)
