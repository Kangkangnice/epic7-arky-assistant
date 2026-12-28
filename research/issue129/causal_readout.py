"""Read-only attribution from existing complete node ledgers, no tests rerun."""
import collections
import json
from pathlib import Path
import sys

root=Path(sys.argv[1])
def norm(s):
    return s.replace("\\","/").removeprefix("auto_game_unified/")
def old_rows(folder):
    p=next(folder.rglob("nodes.jsonl"))
    d=collections.defaultdict(float)
    for line in p.read_text(encoding="utf-8").splitlines():
        row=json.loads(line)
        if row.get("report_type")=="TestReport" and row.get("phase") in ("setup","call","teardown"):
            d[norm(row["nodeid"])]+=row["duration"]
    return d
def new_rows(label):
    p=next(p for p in (root/"final").rglob("reports.jsonl") if p.parent.name==label)
    d=collections.defaultdict(float)
    for line in p.read_text(encoding="utf-8").splitlines():
        row=json.loads(line)
        if row.get("type")=="TestReport" and row.get("phase") in ("setup","call","teardown"):
            d[norm(row["node"])]+=row["seconds"]
    return d

def file(n):
    return n.split("::",1)[0]
def category(path):
    n=Path(path).stem
    if n=="test_default_raw_cutover_gate":
        return "migration_default_gate"
    if n.startswith("test_shared_pc_") or n in {"test_arena_raw_settlement_slice","test_side_activity_story_original","test_community_original_channel"}:
        return "dual_native_existing_route_replays"
    if "blacksmith" in n:
        return "new_iron_road"
    if n.startswith(("test_pc_","test_adb_","test_frame_geometry","test_vision_backend","test_wgc","test_emulator_","test_content_target","test_home_bound_adb","test_battle_return_probe","test_capture_","test_environment_","test_window_","test_device_","test_vision_text_mapping","test_vision_ocr","test_navigation_original_regions")):
        return "pc_emulator_input_capture_font_compat"
    if n.startswith(("test_desktop","test_v65_desktop","test_qt_","test_update","test_cnb_","test_telemetry","test_installation","test_release","test_report_","test_autoupdate","test_run_progress","test_app_","test_usage_","test_account_profile")):
        return "desktop_update_analytics_other_product"
    if n.startswith(("test_check","test_full_regression","test_cloud_scope","test_governance","test_vision_policy","test_visual_evidence","test_route_acceptance","test_matcher","test_scaled_template","test_fixture","test_doc_","test_code_","test_recognition_trace","test_unicode_","test_scoped_vision_reuse","test_test_")):
        return "testing_gate_visual_governance"
    if n.startswith(("test_epic7_","test_labyrinth","test_knights","test_story","test_pet","test_world_boss","test_moonlight","test_navigation","test_global_popup","test_resume","test_arena","test_shop","test_battle","test_hero","test_community","test_achievement","test_activity","test_expedition","test_sanctuary","test_repeat","test_tower","test_craft","test_penguin","test_runtime","test_purchase","test_action_","test_retry","test_countdown")):
        return "existing_route_recognition_safety_regression"
    return "mixed_other_unclassified"

def delta(a,b):
    common=set(a)&set(b);added=set(b)-set(a);removed=set(a)-set(b)
    files=collections.defaultdict(lambda:{"nodes_before":0,"nodes_after":0,"added_nodes":0,"removed_nodes":0,"common_nodes":0,
                    "time_before":0.0,"time_after":0.0,"added_seconds":0.0,"removed_seconds":0.0,"common_delta":0.0})
    for n,v in a.items():
        row=files[file(n)];row["nodes_before"]+=1;row["time_before"]+=v
    for n,v in b.items():
        row=files[file(n)];row["nodes_after"]+=1;row["time_after"]+=v
    for n in added:
        row=files[file(n)];row["added_nodes"]+=1;row["added_seconds"]+=b[n]
    for n in removed:
        row=files[file(n)];row["removed_nodes"]+=1;row["removed_seconds"]+=a[n]
    for n in common:
        row=files[file(n)];row["common_nodes"]+=1;row["common_delta"]+=b[n]-a[n]
    categories=collections.defaultdict(collections.Counter)
    for f,row in files.items():
        row["delta_seconds"]=row["time_after"]-row["time_before"]
        row["category"]=category(f)
        categories[row["category"]].update({k:v for k,v in row.items() if k!="category"})
    return {"nodes_before":len(a),"nodes_after":len(b),"common_nodes":len(common),"added_nodes":len(added),"removed_nodes":len(removed),
            "testreport_seconds_before":sum(a.values()),"testreport_seconds_after":sum(b.values()),
            "added_seconds":sum(b[n] for n in added),"removed_seconds":sum(a[n] for n in removed),
            "common_delta":sum(b[n]-a[n] for n in common),
            "categories":{k:dict(v) for k,v in categories.items()},
            "files":dict(files),"new_hottest":sorted(((n,b[n]) for n in added),key=lambda x:-x[1])[:60]}

old=old_rows(root/"old")
mid=old_rows(root/"mid")
a=new_rows("01-A")
b=new_rows("02-B")
assert [len(x) for x in (old,mid,a,b)]==[4401,7256,8013,7993], [len(x) for x in (old,mid,a,b)]
results={}
for name,x,y in (("old_mid",old,mid),("mid_9ef",mid,a),("old_9ef",old,a),("old_9ca",old,b),("9ef_9ca",a,b)):
    row=delta(x,y)
    results[name]=row
    head={k:v for k,v in row.items() if k not in ("files","new_hottest")}
    print("CAUSAL_TOTAL "+name+" "+json.dumps(head,ensure_ascii=False),flush=True)
    ordered=sorted(row["files"].items(),key=lambda x:-x[1]["delta_seconds"])[:25]
    print("CAUSAL_FILE_TOP "+name+" "+json.dumps(ordered,ensure_ascii=False),flush=True)
    if name in ("old_mid","old_9ca","mid_9ef"):
        print("CAUSAL_NEW_NODE_TOP "+name+" "+json.dumps(row["new_hottest"][:25],ensure_ascii=False),flush=True)
(root/"causal-ledger.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
