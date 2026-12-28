import json
from pathlib import Path
import sys
root=Path(sys.argv[1]);mode=sys.argv[2]
def subsequence(a,b):
    it=iter(b)
    return all(any(x==y for y in it) for x in a)
if mode=="audit":
    A,B=[json.loads((root/l/"replay-audit.json").read_text(encoding="utf-8"))["records"] for l in ("01-A","02-B")]
    assert len(A)==6 and len(B)==4
    bnodes={r["node"]:r for r in B}
    report=[]
    for a in A:
        node=a["node"]
        if node in bnodes:
            b=bnodes[node]
            assert a==b,(node,"retained replay changed")
        else:
            backend=a["routes"][0]["backend"]
            b=next(r for r in B if r["routes"][0]["backend"]==backend and "lobby" in r["node"])
            assert a["actual_input"]==b["actual_input"]
            assert a["routes"]==b["routes"]
            assert a["captures"]==b["captures"],(node,"recorded frame sequence changed")
            assert subsequence(a["templates"],b["templates"]),(node,"template evidence missing")
            assert subsequence(a["business_logs"],b["business_logs"]),(node,"business log missing")
            assert a["exceptions"]==b["exceptions"]
            assert b["runtime"],(node,"retained test must construct actual device-bound Runtime")
        report.append({"A":node,"B":b["node"],"input":len(a["actual_input"]),
                       "captures":{k:sum(x["count"] for x in vs) for k,vs in a["captures"].items()},
                       "result":a["routes"][0]["result"],"A_template_reads":len(a["templates"]),
                       "B_template_reads":len(b["templates"])})
    print("ACHIEVEMENT_AUDIT "+json.dumps(report,ensure_ascii=False),flush=True)
    (root/"comparison.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
else:
    a,b=[set(json.loads((root/l/"collected.json").read_text(encoding="utf-8"))) for l in ("01-A","02-B")]
    assert len(a)==6 and len(b)==4 and b<=a
    assert all("test_achievement_normal_lobby_entry_business_completion" in n for n in a-b)
    print("ACHIEVEMENT_INVENTORY "+json.dumps({"A":len(a),"B":len(b),"removed":sorted(a-b)}),flush=True)
