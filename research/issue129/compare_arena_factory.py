import json
from pathlib import Path
import sys
root=Path(sys.argv[1])
mode=sys.argv[2]
def key(node):
    params=set(node.split("[",1)[1].rstrip("]").split("-"))
    backend=next(x for x in ("pc","emulator") if x in params)
    quick=next(x for x in ("True","False") if x in params)
    entry=next((x for x in ("receipt","team","list") if x in params),"list")
    return backend,quick,entry
if mode=="audit":
    aa,bb=[json.loads((root/l/"replay-audit.json").read_text(encoding="utf-8"))["records"] for l in ("01-A","02-B")]
    assert len(aa)==16 and len(bb)==12
    bykey={key(r["node"]):r for r in bb}
    assert len(bykey)==12
    report=[]
    for a in aa:
        k=key(a["node"]);b=bykey[k]
        assert a["arena_construction"] and a["arena_actions"]
        for field in a:
            if field=="node":continue
            assert a[field]==b[field],(a["node"],b["node"],field)
        report.append({"A":a["node"],"B":b["node"],"backend":k[0],"quick":k[1],"entry":k[2],
                       "constructor_count":len(a["arena_construction"]),
                       "actual_state_action_observations":len(a["arena_actions"]),
                       "actual_commits":len(a["arena_commits"]),"actual_window_inputs":len(a["actual_input"]),
                       "template_reads":len(a["templates"]),
                       "capture_counts":{k:sum(r["count"] for r in v) for k,v in a["captures"].items()},
                       "result":a["routes"][0]["result"]})
    print("ARENA_FACTORY_AUDIT "+json.dumps(report,ensure_ascii=False),flush=True)
    (root/"comparison.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
else:
    a,b=[set(json.loads((root/l/"collected.json").read_text(encoding="utf-8"))) for l in ("01-A","02-B")]
    assert len(a)==16 and len(b)==12 and b<=a
    assert all("test_default_arena_battle_and_receipt_in_original_pixels" in n for n in a-b)
    print("ARENA_FACTORY_INVENTORY "+json.dumps({"A":len(a),"B":len(b),"removed":sorted(a-b)}),flush=True)
