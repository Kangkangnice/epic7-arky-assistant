"""Compare audit records: A default vs explicit/legacy, B default vs A default."""
import json,sys
from pathlib import Path

def read(path):
    obj=json.loads(Path(path).read_text(encoding="utf-8"))
    assert obj["exitstatus"] == 0, obj["exitstatus"]
    return obj["records"]

a,b=map(read,sys.argv[1:3])
FIELDS=["route","backend","params","max_cycles","closeout_required","stages","captures","actual_input","result","observed","templates","receipt_logs"]
defaults=[x for x in a if x["raw"] is None]
expected={(r,be) for r in ("labyrinth_stone","world_boss","story") for be in ("emulator","pc")}
assert len(defaults)==6 and {(x["route"],x["backend"]) for x in defaults}==expected
for d in defaults:
    key=(d["route"],d["backend"])
    for name, rows in [("A explicit", [x for x in a if (x["route"],x["backend"])==key and x["raw"] is True]),
                       ("A legacy", [x for x in a if (x["route"],x["backend"])==key and x["raw"] is False]),
                       ("B default", [x for x in b if (x["route"],x["backend"])==key and x["raw"] is None])]:
        if name == "A legacy" and key[0] == "labyrinth_stone":
            assert not rows, (key,name,len(rows))
            print(key,name,"not applicable"); continue
        assert len(rows)==1,(key,name,len(rows))
        r=rows[0]
        fields=[k for k in FIELDS if d.get(k)!=r.get(k)]
        print(key,name,"identical" if not fields else "DIFFERENCES: "+", ".join(fields))
        if name != "A legacy":
            assert not fields, (key,name,fields)
        else:
            # Old frames have a different published shape by design; compare native
            # hashes and order separately, then report any remaining differences.
            norm=lambda x:[(z["sha256"],z["count"]) for z in x["captures"]]
            print("legacy capture pixels and order equal:", norm(d)==norm(r))
            for k in fields:
                if k not in ("stages","captures","templates"):
                    print("  ",k,"default:",d.get(k),"legacy:",r.get(k))
