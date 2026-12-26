"""Research-only same-runner ABBA of the three existing exact-evidence plugins."""
from __future__ import annotations
import argparse, collections, json, os, pathlib, statistics, subprocess, sys, time
from xml.etree import ElementTree as ET
import psutil

QUICK = [
    "auto_game_unified/tests/test_default_raw_cutover_gate.py::test_default_labyrinth_purchase_scroll_and_return_without_old_canvas[pc]",
    "auto_game_unified/tests/test_default_raw_cutover_gate.py::test_default_labyrinth_purchase_scroll_and_return_without_old_canvas[emulator]",
    "auto_game_unified/tests/test_shared_pc_business_replay.py::test_labyrinth_original_purchase_scroll_and_return[confirmed-row-pc]",
    "auto_game_unified/tests/test_shared_pc_business_replay.py::test_labyrinth_original_purchase_scroll_and_return[confirmed-row-emulator]",
]
HEAVY = [
    "auto_game_unified/tests/test_default_raw_cutover_gate.py",
    "auto_game_unified/tests/test_labyrinth_stone.py",
    "auto_game_unified/tests/test_shared_pc_business_replay.py",
    "auto_game_unified/tests/test_shared_pc_remaining_routes.py",
]
PLUGINS = (
    ("source_match_trial", "source-match", "EPIC7_SOURCE_MATCH_STATS", "hits", "verified"),
    ("ladder_preparation_trial", "ladder-preparation", "EPIC7_LADDER_PREPARATION_STATS", "prepare_hits", "prepare_verified"),
    ("strict_peak_trial", "strict-peaks", "EPIC7_STRICT_PEAK_STATS", "hits", "verified"),
)
MODES = dict(A1="off", B1="reuse", B2="reuse", A2="off", verify="verify")

def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

def read(path):
    return json.loads(path.read_text(encoding="utf-8"))

def run(root, selection, name):
    root.mkdir(parents=True, exist_ok=False)
    mode = MODES[name]
    env = os.environ.copy()
    env.update(
        EPIC7_RESEARCH_LEDGER=str(root),
        EPIC7_PYTEST_METRICS=str(root / "pytest-metrics.json"),
        EPIC7_TEST_CACHE_STATS="1",
        EPIC7_MATCH_CACHE="1",
        EPIC7_TEST_TRIM_WS="1",
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
        QT_QPA_PLATFORM="offscreen",
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
    )
    argv = [sys.executable, "-m", "pytest", "-p", "auto_game_unified.tests.research_ledger"]
    for module, option, stats_env, _, _ in PLUGINS:
        argv += ["-p", "auto_game_unified.tests." + module, "--" + option + "=" + mode]
        env[stats_env] = str(root / (option + ".json"))
    argv += ["-q", *(QUICK if selection == "quick" else HEAVY),
             "--durations=20", "--junitxml=" + str(root / "junit.xml")]
    before = psutil.virtual_memory()
    hw = {"cpu": os.environ.get("PROCESSOR_IDENTIFIER"), "logical_cpus": psutil.cpu_count(),
          "physical_cpus": psutil.cpu_count(logical=False), "memory_total": before.total,
          "initial_available": before.available, "argv": argv}
    write(root / "environment.json", hw)
    start = time.perf_counter()
    p = subprocess.Popen(argv, env=env)
    process = psutil.Process(p.pid)
    peak_rss = peak_private = peak_commit = peak_page_faults = 0
    cpu_seconds = 0.0
    min_available = before.available
    samples = 0
    while p.poll() is None:
        try:
            m = process.memory_info()
            t = process.cpu_times()
            peak_rss = max(peak_rss, m.rss, getattr(m, "peak_wset", 0))
            peak_private = max(peak_private, getattr(m, "private", 0))
            peak_commit = max(peak_commit, getattr(m, "peak_pagefile", 0))
            peak_page_faults = max(peak_page_faults, getattr(m, "num_page_faults", 0))
            cpu_seconds = max(cpu_seconds, t.user + t.system)
            min_available = min(min_available, psutil.virtual_memory().available)
            samples += 1
        except psutil.NoSuchProcess:
            pass
        try:
            p.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            pass
    wall = time.perf_counter() - start
    metrics = root / "pytest-metrics.json"
    result = {"name":name, "selection":selection, "mode":mode, "returncode":p.returncode,
              "wall_seconds":wall, "sampled_peak_rss":peak_rss,
              "sampled_peak_private":peak_private,"sampled_peak_commit":peak_commit,
              "sampled_page_faults":peak_page_faults,"sampled_cpu_seconds":cpu_seconds,
              "samples":samples,"minimum_available_bytes":min_available}
    if metrics.exists():
        result["pytest_metrics"]=read(metrics)
    result["plugins"]={option:read(root / (option+".json")) for _,option,_,_,_ in PLUGINS
                       if (root / (option+".json")).is_file()}
    if (root/"collected.json").exists():
        result["collected"] = len(read(root/"collected.json"))
    write(root/"summary.json",result)
    print("ARKY129_COMBO_SUMMARY",json.dumps(result),flush=True)
    if p.returncode:
        raise SystemExit(p.returncode)

def xml_counter(path):
    counts=collections.Counter()
    for case in ET.parse(path).getroot().iter("testcase"):
        status="passed"
        reason=""
        for tag in ("failure","error","skipped"):
            child=case.find(tag)
            if child is not None:
                status=tag
                reason=child.get("message","")
                break
        counts[(case.get("classname"),case.get("name"), status,reason)]+=1
    return counts

def reports(root):
    return collections.Counter(json.dumps(json.loads(l),sort_keys=True,ensure_ascii=False)
                               for l in (root/"reports.jsonl").read_text(encoding="utf-8").splitlines())

def compare(parent):
    base=parent/"A1"
    collected=read(base/"collected.json")
    baseline=reports(base)
    junit=xml_counter(base/"junit.xml")
    summaries={}
    plugin_hits={}
    for name,mode in MODES.items():
        root=parent/name
        s=summaries[name]=read(root/"summary.json")
        if s["returncode"] or read(root/"collected.json")!=collected or reports(root)!=baseline or xml_counter(root/"junit.xml")!=junit:
            raise RuntimeError("Changed outcome ledger: "+name)
        if mode!="off":
            for _,option,_,hit,verified in PLUGINS:
                row=s["plugins"][option]
                if row["mode"]!=mode:
                    raise RuntimeError("Unexpected mode: "+option)
                stats=row["stats"]
                hits=stats.get(hit,0)
                plugin_hits[(name,option)]=hits
                if mode=="verify" and hits!=stats.get(verified,0):
                    raise RuntimeError("fresh verification count differs: "+option)
                if mode=="verify" and option=="ladder-preparation" and stats.get("resize_hits",0)!=stats.get("resize_verified",0):
                    raise RuntimeError("fresh resize verification count differs")
                # Zero is reported faithfully, not presented as tested reuse.
    a=statistics.mean(summaries[n]["wall_seconds"] for n in ("A1","A2"))
    b=statistics.mean(summaries[n]["wall_seconds"] for n in ("B1","B2"))
    result={"collected":len(collected),"report_count":sum(baseline.values()),"junit_count":sum(junit.values()),
            "exact_outcomes":True,"A_mean":a,"B_mean":b,"saved_seconds":a-b,"saved_pct":(a-b)/a*100,
            "wall_seconds":{n:s["wall_seconds"] for n,s in summaries.items()},
            "plugin_hits":{".".join(k):v for k,v in plugin_hits.items()},
            "fresh_verified":{option:plugin_hits[("verify",option)] for _,option,_,_,_ in PLUGINS}}
    write(parent/"comparison.json",result)
    print("ARKY129_COMBO_COMPARISON",json.dumps(result),flush=True)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("command",choices=("run","compare"))
    parser.add_argument("path",type=pathlib.Path)
    parser.add_argument("--selection",choices=("quick","heavy"),default="quick")
    parser.add_argument("--name",choices=tuple(MODES),default="A1")
    args=parser.parse_args()
    if args.command=="compare":
        compare(args.path.resolve())
    else:
        run(args.path.resolve(),args.selection,args.name)
