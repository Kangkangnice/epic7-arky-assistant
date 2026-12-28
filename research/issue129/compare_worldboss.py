import json
from pathlib import Path
import sys
root=Path(sys.argv[1])
mode=sys.argv[2]
def read(label):
    return json.loads((root/label/"replay-audit.json").read_text(encoding="utf-8"))["records"]
if mode=="audit":
    A,B=read("01-A"),read("02-B")
    assert len(A)==len(B)==4
    rows=[]
    for backend in ("emulator","pc"):
        def get(records,canonical):
            return next(x for x in records if x["routes"][0]["backend"]==backend
                        and ("test_shared_pc_business_replay.py" in x["node"])==canonical)
        a_full,b_full=get(A,True),get(B,True)
        assert a_full==b_full, (backend,"canonical two-battle real route differs")
        assert a_full["routes"][0]["result"]["completed_cycles"]==2
        a,b=get(A,False),get(B,False)
        a_input,b_input=a["actual_input"],b["actual_input"]
        assert len(b_input)==11 and a_input[-11:]==b_input
        ar,br=dict(a["routes"][0]["result"]),dict(b["routes"][0]["result"])
        assert ar.pop("completed_cycles")==2 and br.pop("completed_cycles")==1
        assert ar.pop("note")=="完成首领战 2 场" and br.pop("note")=="完成首领战 1 场"
        assert ar==br and br["resource_exhausted"] and br["natural_end"]
        assert "0/2" in br["resource_reason"]
        def suffix(r):
            events=r["timeline"]
            hits=[i for i,v in enumerate(events) if v.get("input",{}).get("action")=="open-team-select"]
            return events[hits[-1]:]
        assert suffix(a)==suffix(b), (backend,"last-fight/terminal exact capture suffix differs",len(suffix(a)),len(suffix(b)))
        rows.append({"backend":backend,"A_inputs":len(a_input),"B_inputs":len(b_input),
                     "unchanged_last_attempt_events":len(suffix(a)),
                     "A_result":a["routes"][0]["result"],"B_result":b["routes"][0]["result"],
                     "canonical_result":a_full["routes"][0]["result"]})
    print("WORLD_BOSS_AUDIT "+json.dumps(rows,ensure_ascii=False),flush=True)
    (root/"comparison.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf-8")
else:
    a,b=[set(json.loads((root/label/"collected.json").read_text(encoding="utf-8"))) for label in ("01-A","02-B")]
    assert len(a)==len(b)==4 and len(a&b)==2
    assert all("test_world_boss_default_two_battle_receipts" in n for n in a-b)
    assert all("test_world_boss_resume_last_attempt_exhaustion_receipt" in n for n in b-a)
    print("WORLD_BOSS_INVENTORY "+json.dumps({"A":sorted(a),"B":sorted(b)}),flush=True)
