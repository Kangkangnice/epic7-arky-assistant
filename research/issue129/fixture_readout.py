import json
from pathlib import Path
from statistics import mean
root=Path("fixture-artifacts")
for path in sorted(root.glob("*/summary.json")):
    rows=json.loads(path.read_text(encoding="utf-8-sig"))
    print("FIXTURE",path.parent.name)
    if not rows:continue
    for r in rows:
        folder=path.parent/f"{r['round']:02}-{r['label']}"
        process=json.loads((folder/"process.json").read_text(encoding="utf-8-sig"))
        stdout=(folder/"stdout.txt").read_text(encoding="utf-8-sig",errors="replace")
        cache=[s for s in stdout.splitlines() if "[fixture-cache]" in s]
        print("ROUND",r["round"],r["label"],"nodes",r["nodes"],"wall",round(r["wall_seconds"],3),"reports",r["report_counts"],"RSS_peak_MiB",round(process["peak_wset_bytes"]/2**20,2),"commit_peak_MiB",round(process["peak_commit_bytes"]/2**20,2),"cache",cache)
    if len(rows)==4:
        aa=mean(r["wall_seconds"] for r in rows if r["label"]=="A")
        bb=mean(r["wall_seconds"] for r in rows if r["label"]=="B")
        a=set(json.loads((path.parent/"01-A/collected.json").read_text()))
        b=set(json.loads((path.parent/"02-B/collected.json").read_text()))
        print("A/B",round(aa,3),round(bb,3),"net",round(aa-bb,3),"pct",round((aa-bb)/aa*100,3))
        print("NODE DELTA",json.dumps({"removed":sorted(a-b),"added":sorted(b-a)},ensure_ascii=False))
    else:
        audit=path.parent/"01-A/fixture-equivalence.json"
        if audit.exists():
            data=json.loads(audit.read_text(encoding="utf-8-sig"))
            print("FRESH PIXEL AUDIT",data["verified"],"source names",len(data["by_fixture"]))
