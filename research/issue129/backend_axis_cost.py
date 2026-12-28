"""Read prior reports and current manifest to bound, not claim, backend-axis deduplication."""
from pathlib import Path
import collections, json, re, sys, ast, subprocess
root=Path(sys.argv[1]);B="b7323610944589b5e88d8a624a11bb928716f31f"
def norm(n): return n.replace("\\","/").removeprefix("auto_game_unified/")
p=next(p for p in (root/"serial").rglob("reports.jsonl") if p.parent.name=="02-B")
prior=collections.defaultdict(float)
for line in p.read_text(encoding="utf-8").splitlines():
    r=json.loads(line)
    if r.get("type")=="TestReport" and r.get("phase") in ("setup","call","teardown"):prior[norm(r["node"])]+=r["seconds"]
ids=set()
for p in (root/"final").rglob("shard-*.json"):
    m=json.loads(p.read_text()); ids.update(norm(n) for n in m["nodeids"])
assert len(ids)==7982 and len(prior)==7993
def group(n):return n.split("[",1)[0]
pair=collections.defaultdict(dict); groups=collections.defaultdict(lambda:collections.Counter())
for n in ids:
    g=group(n);row=groups[g];row["nodes"]+=1
    if n in prior:row["measured"]+=1;row["prior_seconds"]+=prior[n]
    if "[" not in n:continue
    # Only an exact stand-alone backend token, not reference image names containing _pc_.
    head,par=n.split("[",1); parts=par.removesuffix("]").split("-")
    indexes=[i for i,p in enumerate(parts) if p.lower() in {"pc","emulator"}]
    if len(indexes)!=1:continue
    i=indexes[0];backend=parts[i].lower();parts[i]="<backend>"
    key=head+"["+"-".join(parts)+"]"
    if backend in pair[key]:pair[key][backend]=None
    else:pair[key][backend]=n
pairgroups=collections.defaultdict(lambda:collections.Counter()); complete=[]
for key,back in pair.items():
    if set(back)!={"pc","emulator"} or not all(back.values()):continue
    g=group(key);r=pairgroups[g];r["pairs"]+=1
    if not all(n in prior for n in back.values()):continue
    r["measured_pairs"]+=1;pc=prior[back["pc"]];emu=prior[back["emulator"]]
    r["pc_seconds"]+=pc;r["emulator_seconds"]+=emu;r["hypothetical_min_drop"]+=min(pc,emu);r["hypothetical_max_drop"]+=max(pc,emu)
    complete.append((key,pc,emu))
print("PAIR_TOTAL",json.dumps(dict(sum((collections.Counter(v) for v in pairgroups.values()),collections.Counter())),ensure_ascii=False),flush=True)
for g,v in sorted(pairgroups.items(),key=lambda kv:-kv[1]["hypothetical_max_drop"])[:65]:
    print("PAIRGROUP",g,json.dumps(dict(v),ensure_ascii=False),flush=True)
for g,v in sorted(groups.items(),key=lambda kv:-kv[1]["prior_seconds"])[:90]:
    print("ALLGROUP",g,json.dumps(dict(v),ensure_ascii=False),flush=True)
(root/"backend_axis.json").write_text(json.dumps({"pair_groups":{k:dict(v) for k,v in pairgroups.items()},"complete_pairs":complete,"all_groups":{k:dict(v) for k,v in groups.items()}},indent=2),encoding="utf-8")
