import json,sys
from pathlib import Path
def read(path):
    obj=json.loads(Path(path).read_text(encoding="utf-8"))
    assert obj["exitstatus"]==0
    rows={}
    for x in obj["records"]:
        assert x["node"] not in rows,x["node"]
        rows[x["node"]]=x
    return rows
pairs=json.loads(Path(sys.argv[1]).read_text())
a,b=map(read,sys.argv[2:4])
assert len(pairs)==22
assert set(a)=={p[k] for p in pairs for k in ("before_node","after_node")}
assert set(b)=={p["after_node"] for p in pairs}
fields=["route","backend","params","max_cycles","closeout_required","stages","captures","actual_input","result","observed","templates","receipt_logs","runtime_content_capture"]
for p in pairs:
    d,e,bd=a[p["after_node"]],a[p["before_node"]],b[p["after_node"]]
    assert d["raw"] is None and e["raw"] is True and bd["raw"] is None
    assert d["route"]==p["route"] and d["backend"]==p["backend"]
    for label,row in (("A explicit",e),("B default",bd)):
        diff=[k for k in fields if d[k]!=row[k]]
        print(p["before_node"],label,diff or "identical")
        assert not diff,(p,label,diff)
