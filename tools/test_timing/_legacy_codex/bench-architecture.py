import json
import os
from pathlib import Path
import subprocess
import sys
import time

import psutil

run = sys.argv[1]
extra = sys.argv[2:]
temp = Path(__file__).parent
log = temp / f"{run}.log"
results = temp / f"{run}.json"
base = temp / f"{run}-pytest"
state = temp / f"{run}-state.json"
profile = temp / f"{run}-timings.json"
cmd = [
    sys.executable, str(temp / "suite-architecture.py"), str(state), str(profile),
    "-q", "-p", "no:cacheprovider", "--durations=35", "--tb=short",
    f"--basetemp={base}", "auto_game_unified/tests", *extra,
]
env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
for key in ("EPIC7_TEST_FIXTURE_CACHE", "EPIC7_TEST_CV_THREADS", "EPIC7_MATCH_CACHE", "PYTEST_ADDOPTS"):
    env.pop(key, None)
start = time.monotonic()
peak_tree = peak_rss = peak_private = 0
peak_node = ""
min_available = psutil.virtual_memory().available
with log.open("w", encoding="utf-8") as sink:
    child = subprocess.Popen(cmd, env=env, stdout=sink, stderr=subprocess.STDOUT)
    root = psutil.Process(child.pid)
    print(f"pid={child.pid} log={log}", flush=True)
    while child.poll() is None:
        try:
            processes = [root, *root.children(recursive=True)]
        except psutil.Error:
            continue
        tree = private = 0
        for process in processes:
            try:
                info = process.memory_info()
            except psutil.Error:
                continue
            tree += info.rss
            private += info.private
            if process.pid == root.pid:
                peak_rss = max(peak_rss, info.peak_wset)
        if tree > peak_tree:
            peak_tree = tree
            try:
                peak_node = json.loads(state.read_text(encoding="utf-8"))["node"]
            except (OSError, ValueError, KeyError):
                pass
        peak_private = max(peak_private, private)
        min_available = min(min_available, psutil.virtual_memory().available)
        time.sleep(0.4)
details = dict(run=run, exit_code=child.returncode, seconds=round(time.monotonic()-start, 2), pytest_peak_mib=round(peak_rss/2**20, 1), tree_peak_mib=round(peak_tree/2**20, 1), tree_private_peak_mib=round(peak_private/2**20, 1), min_available_mib=round(min_available/2**20, 1), peak_sample_near=peak_node)
results.write_text(json.dumps(details), encoding="utf-8")
print(json.dumps(details), flush=True)

