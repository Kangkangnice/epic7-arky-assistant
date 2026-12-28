import json
from pathlib import Path
import sys
root=Path(sys.argv[1])
mode=sys.argv[2]
if mode=="audit":
    records=json.loads((root/"01-A"/"replay-audit.json").read_text(encoding="utf-8"))["records"]
    assert len(records)==4
    rows=[]
    for backend in ("pc","emulator"):
        selected=[r for r in records if r["routes"][0]["backend"]==backend]
        assert len(selected)==2
        a=next(r for r in selected if "default_ten_item" in r["node"])
        b=next(r for r in selected if "original_runs_from_lobby" in r["node"])
        for name in ("captures","actual_input","runtime","templates","business_logs","exceptions","craft_plans","cleaned_options","popup_preferences"):
            assert a[name]==b[name], (backend,name)
        assert a["craft_plans"] and a["cleaned_options"] and a["popup_preferences"]
        aa,bb=dict(a["routes"][0]),dict(b["routes"][0])
        assert aa.pop("params") is None and bb.pop("params")=={"tidy":"none"}
        assert aa==bb
        rows.append({"backend":backend,"actual_input":len(a["actual_input"]),
                     "captured":{k:sum(v["count"] for v in vals) for k,vals in a["captures"].items()},
                     "template_reads":len(a["templates"]),
                     "plan":a["craft_plans"],"cleaned":a["cleaned_options"],
                     "popup_preferences":a["popup_preferences"],
                     "result":aa["result"]})
    print("CRAFT AUDIT "+json.dumps(rows,ensure_ascii=False),flush=True)
    (root/"comparison.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf-8")
else:
    a,b=[set(json.loads((root/label/"collected.json").read_text(encoding="utf-8"))) for label in ("01-A","02-B")]
    assert len(a)==4 and len(b)==3 and len(a&b)==2
    assert all("test_craft_original_runs_from_lobby_through_receipt_and_returns" in n for n in a-b)
    assert all("test_craft_explicit_default_options_match_assembly" in n for n in b-a)
    print("CRAFT INVENTORY "+json.dumps({"A":sorted(a),"B":sorted(b)}),flush=True)
