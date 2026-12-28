import json
from pathlib import Path
import sys
root=Path(sys.argv[1])
def read(label):
    return {r["node"]:r for r in json.loads((root/label/"replay-audit.json").read_text(encoding="utf-8"))["records"]}
A,B=read("01-A"),read("02-B")
assert set(A)==set(B) and len(A)==2
rows=[]
for n,a in A.items():
    b=B[n]
    assert a["inspect"]==b["inspect"] and len(a["inspect"])==40
    assert a["navigation"]==b["navigation"] and len(a["navigation"])==40
    assert len(a["scans"])==200 and len(b["scans"])==160
    for i in range(40):
        av=a["scans"][5*i:5*i+5]
        bv=b["scans"][4*i:4*i+4]
        assert av[0]==av[2] and av[0]["allow"] is True and av[0]["light"] is False
        assert [av[0],av[1],av[3],av[4]]==bv, (n,i)
    rows.append({"node":n,"actual_frames":40,"A_full_or_light_calls":200,"B_full_or_light_calls":160,
                 "transparent_repeated_full_calls_removed":40,
                 "all_remaining_real_outputs_match":True,"navigation_and_read_only_inspect_identical":True})
print("POPUP_DEDUP "+json.dumps(rows,ensure_ascii=False),flush=True)
(root/"comparison.json").write_text(json.dumps(rows,indent=2),encoding="utf-8")
