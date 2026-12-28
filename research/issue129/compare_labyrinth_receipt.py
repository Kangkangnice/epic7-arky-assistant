import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
rows = [json.loads((root / label / "replay-audit.json").read_text(encoding="utf-8"))["records"]
        for label in ("01-A","02-B")]
A,B = [{r["node"]:r for r in side} for side in rows]
assert set(A) == set(B) and len(A) == 2
report = []
for node in sorted(A):
    a,b = A[node],B[node]
    aa,bb = a["actual_input"], b["actual_input"]
    assert [v["action"] for v in bb] == ["buy-stone", "confirm-buy"]
    assert aa[-2:] == bb
    assert a["routes"][0]["exception"] == b["routes"][0]["exception"] == "PurchaseReceiptUnclear"
    assert a["routes"][0]["exception_message"].split("。",1)[0] == b["routes"][0]["exception_message"].split("。",1)[0]
    assert a["routes"][0]["backend"] == b["routes"][0]["backend"]
    assert a["routes"][0]["params"] == b["routes"][0]["params"]
    assert a["routes"][0]["max_cycles"] == b["routes"][0]["max_cycles"]
    assert a["routes"][0]["start_state"] == b["routes"][0]["start_state"]
    def suffix(r):
        events = r["timeline"]
        index = next(i for i,v in enumerate(events) if v.get("input",{}).get("action") == "buy-stone")
        return events[index:]
    assert suffix(a) == suffix(b), (node, len(suffix(a)), len(suffix(b)))
    report.append({"node":node,"A_inputs":len(aa),"B_inputs":len(bb),
                   "common_suffix_events":len(suffix(a)), "error":b["routes"][0]["exception_message"],
                   "A_capture_events":sum("capture" in v for v in a["timeline"]),
                   "B_capture_events":sum("capture" in v for v in b["timeline"])})
print(json.dumps(report,ensure_ascii=False),flush=True)
(root / "comparison.json").write_text(json.dumps(report,ensure_ascii=False, indent=2),encoding="utf-8")
