from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import mean
root=Path("profile-artifacts")
for path in sorted(root.rglob("hotspot-profile.json")):
    rows=json.loads(path.read_text(encoding="utf-8-sig"))
    name=path.parts[1]
    totals=defaultdict(Counter)
    self_time=Counter()
    cum_selected=Counter()
    cost_rows=[]
    for row in rows:
        for cat,d in row["costs"].items():totals[cat].update(d)
        for r in row["top_self"]:
            self_time[(r["source"],r["name"])]+=r["self_seconds"]
        for r in row["top_cumulative"]:
            if r["name"] in ("_find_popup","inspect_original","observe","_locate","run_ocr","_read_region",
                 "best_match","find_best_template","scan_unique_template","scan_repeated_templates","_strict_scan_response",
                 "_compute_best_match","_match_key","capture","capture_unguarded","_frame","read_rgb_fixture","__init__") and (
                 r["source"].startswith(("core/","games/epic7/","tests/"))):
                cum_selected[(r["source"],r["name"])]+=r["cumulative_seconds"]
        duration=sum(d["seconds"] for cat,d in row["costs"].items() if cat!="fixture file IO")
        cost_rows.append((duration,row["node"],row["costs"]))
    print("PROFILE",name,"nodes",len(rows),"hash_seconds",round(sum(r["hash_seconds"] for r in rows),3))
    for cat,d in totals.items():print("COST",cat,json.dumps({k:round(v,4) for k,v in d.items()},ensure_ascii=False))
    print("EXCLUSIVE TOP",json.dumps([{"source":k[0],"function":k[1],"s":round(v,3)} for k,v in self_time.most_common(20)],ensure_ascii=False))
    print("CUMULATIVE TOP (nested, do not sum)",json.dumps([{"source":k[0],"function":k[1],"s":round(v,3)} for k,v in cum_selected.most_common(20)],ensure_ascii=False))
    for _,n,cost in sorted(cost_rows,key=lambda r:-r[0])[:12]:
        print("NODE",n,json.dumps({k:{a:round(b,3) for a,b in v.items()} for k,v in cost.items()},ensure_ascii=False))
    summary=path.parent.parent/"summary.json"
    if summary.exists():
        data=json.loads(summary.read_text(encoding="utf-8-sig"))[0]
        print("RUN",data["sha"],data["nodes"],data["returncode"],data["wall_seconds"])
