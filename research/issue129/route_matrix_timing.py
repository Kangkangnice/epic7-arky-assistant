import collections,json
from pathlib import Path
import sys
root=Path(sys.argv[1])
p=next(p for p in root.rglob("reports.jsonl") if p.parent.name=="02-B")
wanted={"test_default_raw_cutover_gate.py","test_shared_pc_business_replay.py","test_shared_pc_remaining_routes.py",
        "test_shared_pc_daily_combo.py","test_shared_pc_scenarios.py","test_arena_raw_settlement_slice.py",
        "test_side_activity_story_original.py","test_community_original_channel.py","test_global_popup_original_contracts.py"}
rows=collections.defaultdict(dict)
for line in p.read_text(encoding="utf-8").splitlines():
    r=json.loads(line)
    if r["type"]!="TestReport" or r["phase"] not in ("setup","call","teardown"):continue
    node=r["node"].replace("\\","/").removeprefix("auto_game_unified/")
    path=node.split("::",1)[0]
    if Path(path).name not in wanted:continue
    fn=node.split("::",1)[1]
    rows[path][fn]=rows[path].get(fn,0)+r["seconds"]
report={}
for path,nodes in sorted(rows.items()):
    groups=collections.defaultdict(list)
    for node,v in nodes.items():
        groups[node.split("[",1)[0]].append([node,round(v,6)])
    grouped=[(name,len(entries),round(sum(v for _,v in entries),6),entries) for name,entries in sorted(groups.items())]
    report[path]={"count":len(nodes),"seconds":sum(nodes.values()),"groups":grouped}
    print("ROUTE_MATRIX "+path+" "+json.dumps(report[path],ensure_ascii=False),flush=True)
(root/"route-matrix-timing.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
