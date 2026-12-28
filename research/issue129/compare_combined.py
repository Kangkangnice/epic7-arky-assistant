import collections
import json
from pathlib import Path
import sys

root=Path(sys.argv[1])
mode=sys.argv[2]

def stats(folder):
    lines = (folder / "stdout.txt").read_text(encoding="utf-8").splitlines()
    row = [line.split("[scoped-vision-reuse] ",1)[1] for line in lines if "[scoped-vision-reuse] " in line]
    assert len(row) == 1, row
    return json.loads(row[0])

def read(label):
    p=root/label
    ids=json.loads((p/"collected.json").read_text(encoding="utf-8"))
    assert len(ids)==len(set(ids))
    outcomes=collections.defaultdict(collections.Counter)
    for line in (p/"reports.jsonl").read_text(encoding="utf-8").splitlines():
        row=json.loads(line)
        node=row.pop("node")
        row.pop("seconds")
        outcomes[node][json.dumps(row,ensure_ascii=False,sort_keys=True)]+=1
    return set(ids),outcomes

if mode=="verify":
    c=stats(root/"01-A")
    assert c["source_hits"] > 0 and c["response_hits"] > 0
    assert c["source_hits"] == c["source_verified"]
    assert c["response_hits"] == c["response_verified"]
    assert c["response_peak_bytes"] <= 16*1024**2
    print("COMBINED FRESH "+json.dumps(c),flush=True)
else:
    a,ar=read("01-A"); b,br=read("02-B")
    expected={"test_scripted_runtime_original_assets_and_lazy_copy_isolation",
              "test_scope_is_exact_and_never_replaces_unqualified_matcher_tests",
              "test_exact_response_copy_isolation_changed_pixels_and_mask_bypass"}
    changed=[n for n in sorted(a&b) if ar[n]!=br[n]]
    payload={"A":len(a),"B":len(b),"removed":sorted(a-b),"added":sorted(b-a),
             "changed_reports":changed}
    (root/"comparison.json").write_text(json.dumps(payload,indent=2),encoding="utf-8")
    print("COMBINED REPORTS "+json.dumps(payload),flush=True)
    assert not a-b and not changed, payload
    assert {n.split("::")[-1] for n in b-a}==expected and len(b-a)==3
    c=stats(root/"02-B")
    assert c["source_hits"] > 0 and c["response_hits"] > 0
    print("COMBINED REUSE "+json.dumps(c),flush=True)
