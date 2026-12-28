"""Independent identical-code Windows runner 1-vs-2 worker qualification.

No release gate, no product change, no default local memory policy adjustment.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import psutil

MIB=1024**2
REV="9ca6463549424acce62776d0784fe6e9aa77f8c8"
WEIGHTS=Path(__file__).with_name("two-worker-final-weights.json")

def git(path,*args):
    return subprocess.check_output(["git","-C",str(path),*args],text=True,encoding="utf-8").strip()

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--repo",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--work",type=Path,required=True)
    p.add_argument("--phase",choices=("serial","parallel"),required=True)
    args=p.parse_args()
    if sys.platform!="win32" or os.environ.get("GITHUB_ACTIONS")!="true":
        raise RuntimeError("Independent hosted Windows research only")
    total=psutil.virtual_memory().total/MIB
    available=psutil.virtual_memory().available/MIB
    affinity=psutil.Process().cpu_affinity()
    if len(affinity)<4 or total<12288 or available<8192:
        raise RuntimeError(f"Runner cannot qualify two workers safely: total={total}, available={available}, affinity={affinity}")
    root=args.output.resolve()
    work=args.work.resolve()
    root.mkdir(parents=True,exist_ok=args.phase=="parallel")
    work.mkdir(parents=True,exist_ok=True)
    checkout=work/"auto_game_unified"
    if checkout.exists():
        raise RuntimeError("Worktree must be fresh")
    subprocess.run(["git","-C",str(args.repo.resolve()),"worktree","add","--detach",str(checkout),REV],check=True)
    try:
        assert git(checkout,"rev-parse","HEAD")==REV
        sys.path.insert(0,str(work))
        os.environ["PYTHONPATH"]=str(work)
        from auto_game_unified.tools import research_full_tests as harness
        from auto_game_unified.tools import check
        # Explicit research-only limits based on the measured current suite's
        # ~1.6 GiB single-worker WSET and ~4 GiB commit; do not override local
        # production or existing formal release budget. Real peak remains logged.
        def limits(profile,workers):
            assert profile=="cloud" and workers in (1,2)
            return 4096,8192,2048
        harness.memory_limits=limits
        targets=[f"{check.PACKAGE}/tests/{f.name}" for f in sorted((checkout/"tests").glob("test_*.py"))]
        weights=json.loads(WEIGHTS.read_text(encoding="utf-8"))
        assert set(weights)=={Path(t).name for t in targets} and len(targets)==295
        identity={"sha":REV,"tree":git(checkout,"rev-parse","HEAD^{tree}"),"host":platform.node(),
                  "python":sys.version,"affinity":affinity,"total_mib":total,"targets":targets,
                  "guard":{"tree_rss_mib":4096,"tree_private_mib":8192,"free_floor_mib":2048,
                           "start_available_mib":8192}}
        if args.phase=="serial":
            harness.write_json(root/"identity.json",identity)
            deps=subprocess.check_output([sys.executable,"-m","pip","freeze","--all"],text=True,encoding="utf-8")
            (root/"dependencies.txt").write_text(deps,encoding="utf-8")
            result=harness.run(root,"serial",1,harness.plan(targets,1,weights),[],profile="cloud")
            assert result["collected_count"]==7993
        else:
            assert identity==json.loads((root/"identity.json").read_text(encoding="utf-8"))
            assert subprocess.check_output([sys.executable,"-m","pip","freeze","--all"],text=True,encoding="utf-8")== (root/"dependencies.txt").read_text(encoding="utf-8")
            first=json.loads((root/"serial"/"report.json").read_text(encoding="utf-8"))
            waves=harness.plan(targets,2,weights)
            print("TWO_WORKER_PLAN "+json.dumps([{"files":len(g),"estimated_seconds":sum(weights[Path(t).name] for t in g)} for g in waves[0]]),flush=True)
            result=harness.run(root,"parallel",2,waves,[],profile="cloud")
            assert result["collected_count"]==7993
            exact=harness.same_outcomes(first,result)
            comparison={"same_outcomes":exact,"serial":{k:v for k,v in first.items() if k!="weights"},
                        "parallel":{k:v for k,v in result.items() if k!="weights"},
                        "actual_wall_saved_seconds":first["seconds"]-result["seconds"]}
            harness.write_json(root/"comparison.json",comparison)
            print("TWO_WORKER_COMPARISON "+json.dumps(comparison),flush=True)
            assert exact,"Two-worker outcomes differ from complete serial reference"
    finally:
        subprocess.run(["git","-C",str(args.repo.resolve()),"worktree","remove","--force",str(checkout)],check=True)

if __name__=="__main__":
    main()
