import collections
import json
from pathlib import Path
import sys
root=Path(sys.argv[1])
mode=sys.argv[2]
def stats(folder):
    lines=(folder/"stdout.txt").read_text(encoding="utf-8").splitlines()
    parsed=[l.split("[scoped-vision-reuse] ",1)[1] for l in lines if "[scoped-vision-reuse] " in l]
    assert len(parsed)==1,parsed
    return json.loads(parsed[0])
def read(label):
    p=root/label
    ids=json.loads((p/"collected.json").read_text(encoding="utf-8"))
    assert len(ids)==len(set(ids))
    outcome=collections.defaultdict(collections.Counter)
    for line in (p/"reports.jsonl").read_text(encoding="utf-8").splitlines():
        row=json.loads(line);node=row.pop("node");row.pop("seconds")
        outcome[node][json.dumps(row,ensure_ascii=False,sort_keys=True)]+=1
    return set(ids),outcome
if mode=="verify":
    c=stats(root/"01-A")
    assert c["source_hits"]>0 and c["source_hits"]==c["source_verified"]
    print("PHASE3_FRESH "+json.dumps(c),flush=True)
else:
    a,ar=read("01-A");b,br=read("02-B")
    changed=[n for n in sorted(a&b) if ar[n]!=br[n]]
    removed,added=sorted(a-b),sorted(b-a)
    report={"A":len(a),"B":len(b),"removed":removed,"added":added,"common_report_changes":changed}
    (root/"comparison.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print("PHASE3_REPORTS "+json.dumps(report),flush=True)
    assert len(a)==len(b) and len(removed)==len(added)==2 and not changed
    assert all("test_world_boss_default_two_battle_receipts" in n for n in removed)
    assert all("test_world_boss_resume_last_attempt_exhaustion_receipt" in n for n in added)
    c=stats(root/"02-B")
    assert c["source_hits"]>0
    print("PHASE3_REUSE "+json.dumps(c),flush=True)
