"""Read existing artifacts and Git snapshots only; never collect or execute tests."""
import ast, collections, hashlib, json, re, subprocess, sys
from pathlib import Path
root=Path(sys.argv[1]); OLD="5a386807dff58ed06023739d3d57625f91741131"; B="b7323610944589b5e88d8a624a11bb928716f31f"; MB="75fe24b78e0d47cdb1ab0201c75aaa1feaaee0b5"
def norm(x):return x.replace("\\","/").removeprefix("auto_game_unified/")
def old_rows(folder):
    p=next(folder.rglob("nodes.jsonl"));d=collections.defaultdict(float)
    for line in p.read_text(encoding="utf-8").splitlines():
        row=json.loads(line)
        if row.get("report_type")=="TestReport" and row.get("phase") in ("setup","call","teardown"):d[norm(row["nodeid"])]+=row["duration"]
    return dict(d)
def serial_rows(label):
    p=next(p for p in (root/"serial").rglob("reports.jsonl") if p.parent.name==label);d=collections.defaultdict(float)
    for line in p.read_text(encoding="utf-8").splitlines():
        row=json.loads(line)
        if row.get("type")=="TestReport" and row.get("phase") in ("setup","call","teardown"):d[norm(row["node"])]+=row["seconds"]
    return dict(d)
old=old_rows(root/"old");mid=old_rows(root/"mid");before=serial_rows("01-A");serial=serial_rows("02-B")
current=set();filetime={}
for p in (root/"final").rglob("shard-*.json"):
    row=json.loads(p.read_text());ids={norm(x) for x in row["nodeids"]}
    assert len(ids)==len(row["nodeids"]) and not current&ids
    current.update(ids)
    for path,t in row["per_file_seconds"].items():filetime[norm(path)]=filetime.get(norm(path),0)+t
assert [len(x) for x in (old,mid,before,serial,current)]==[4401,7256,8013,7993,7982]
def fname(n):return n.split("::",1)[0]
def group(n):return n.split("[",1)[0]
oldgroups=collections.Counter(map(group,old));currentgroups=collections.Counter(map(group,current))
added=set(current)-set(old);removed=set(old)-current
print("INVENTORY",len(old),len(current),"common",len(current&old.keys()),"added",len(added),"removed",len(removed),"b732_file_seconds",round(sum(filetime.values()),3),flush=True)
def git(*args):return subprocess.check_output(["git",*args])
for sha in [OLD,B,MB]:
    if subprocess.run(["git","cat-file","-e",sha+"^{commit}"],capture_output=True).returncode:subprocess.run(["git","fetch","--no-tags","origin",sha],check=True)
batch=subprocess.Popen(["git","cat-file","--batch"],stdin=subprocess.PIPE,stdout=subprocess.PIPE)
def src(ref,path):
    batch.stdin.write((ref+":"+path+"\n").encode());batch.stdin.flush();head=batch.stdout.readline().split()
    if len(head)<3:return None
    size=int(head[-1]);data=batch.stdout.read(size);batch.stdout.read(1);return data
def functions(data):
    if data is None:return {}
    try:tree=ast.parse(data)
    except SyntaxError:return {}
    out={}
    def walk(nodes,prefix=""):
        for n in nodes:
            if isinstance(n,ast.ClassDef):walk(n.body,prefix+n.name+"::")
            elif isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name.startswith("test_"):
                key=prefix+n.name
                params=[ast.dump(x,include_attributes=False) for x in n.decorator_list if isinstance(x,ast.Call) and isinstance(x.func,ast.Attribute) and x.func.attr=="parametrize"]
                body=hashlib.sha256(ast.dump(ast.Module(body=n.body,type_ignores=[]),include_attributes=False).encode()).hexdigest()
                calls=collections.Counter()
                for sub in ast.walk(n):
                    if isinstance(sub,ast.Call):
                        f=sub.func
                        if isinstance(f,ast.Name):calls[f.id]+=1
                        elif isinstance(f,ast.Attribute):calls[f.attr]+=1
                out[key]={"line":n.lineno,"params":params,"body":body,"calls":dict(calls)}
    walk(tree.body)
    return out
files=sorted({fname(n) for n in current});oldfiles=sorted({fname(n) for n in old})
olds={p:functions(src(OLD,p)) for p in oldfiles}
now={p:functions(src(B,p)) for p in files}
oldbodies=collections.defaultdict(list)
for p,fs in olds.items():
    for k,v in fs.items():oldbodies[v["body"]].append(p+"::"+k)
present={p:functions(src(MB,p)) for p in files};intro={};paramchange={};meta={"PREMERGE":"existed at shared base"}
for p,fs in present.items():
    for k in fs:intro[p+"::"+k]="PREMERGE"
hist=git("log","--first-parent","--full-history","--diff-merges=first-parent","--reverse","--format=@@%H%x09%as%x09%s","--name-only",MB+".."+B,"--","tests").decode("utf-8","replace")
records=[];commit=None
for x in hist.splitlines():
    if x.startswith("@@"):
        parts=x[2:].split("\t",2);commit=parts[0];meta[commit]=parts[1]+" "+parts[2];records.append((commit,set()))
    elif x in now and records:records[-1][1].add(x)
changes=0
for sha,paths in records:
    for p in paths:
        prev=present[p];nxt=functions(src(sha,p));changes+=1
        for k,v in nxt.items():
            key=p+"::"+k
            if k not in prev:intro[key]=sha;paramchange.pop(key,None)
            elif prev[k]["params"]!=v["params"]:paramchange[key]=sha
        present[p]=nxt
batch.stdin.close();batch.wait()
print("STATIC_SNAPSHOTS",changes,"commits",len(records),flush=True)
def cat(sha):
    if not sha or sha=="PREMERGE":return "unattributed_prebase_or_dynamic"
    s=meta.get(sha,"").lower()
    if re.search(r"#171|#174|#289|canvas|cutover|original.frame|native.frame|raw.frame|原图|画布",s):return "migration_or_original_frame"
    if re.search(r"fix|修复|bug|故障|异常|防止",s):return "repair_or_safety_commit"
    if re.search(r"feat|新增|支持",s):return "feature_or_compat_commit"
    if re.search(r"refactor|重构|收敛|统一",s):return "refactor_commit"
    if re.search(r"test|ci[:(]|测试|治理|门禁",s):return "test_governance_commit"
    return "other_unclassified_commit"
group_seconds=collections.defaultdict(float)
for node in current:group_seconds[group(node)]+=serial.get(node,0)
rows={};origins=collections.Counter();originmeta=collections.Counter();allfiles=collections.defaultdict(lambda:collections.Counter())
for n in sorted(current):
    p=fname(n);g=group(n);key=g[len(p)+2:];v=now[p].get(key);f=allfiles[p]
    f["current_nodes"]+=1
    if n in old:f["common_nodes"]+=1
    if n in added:
        f["added_nodes"]+=1
        if n in serial:f["added_prior_serial_seconds"]+=serial[n]
        if oldgroups[g]:
            mode="existing_function_parameter_or_id_growth" if currentgroups[g]>oldgroups[g] else "existing_function_parameter_id_replacement"
            sha=paramchange.get(g)
        elif v and v["body"] in oldbodies:
            mode="exact_old_body_other_name_or_file";sha=intro.get(g)
        else:
            mode="new_function_definition";sha=intro.get(g)
        origin=cat(sha);origins[(mode,origin)]+=1;originmeta[(sha or "UNKNOWN",meta.get(sha,"unknown"))]+=1
        row=rows.setdefault(g,{"file":p,"baseline_nodes":oldgroups[g],"current_nodes":currentgroups[g],"added":0,
            "prior_serial_seconds_added":0.0,"prior_serial_seconds_all_current":group_seconds[g],
            "shape":mode,"origin":origin,"commit":sha,"commit_title":meta.get(sha,"unknown"),"params":v["params"] if v else [],"calls":v["calls"] if v else {},"nodes":[]})
        row["added"]+=1;row["prior_serial_seconds_added"]+=serial.get(n,0);row["nodes"].append(n)
for n in removed:allfiles[fname(n)]["removed_nodes"]+=1
for p,f in allfiles.items():f["old_nodes"]=sum(1 for n in old if fname(n)==p);f["b732_windows_file_seconds"]=round(filetime.get(p,0),3)
for tag,items in [
    ("ORIGINS",[{ "mode":m,"origin":o,"count":v} for (m,o),v in origins.most_common()]),
    ("INTRO_TOP",[(sha,title,count) for (sha,title),count in originmeta.most_common(55)]),
    ("FILE_COUNT_TOP",[(p,dict(v)) for p,v in sorted(allfiles.items(),key=lambda kv:-kv[1]["added_nodes"])[:45]]),
    ("FILE_TIME_TOP",[(p,dict(v)) for p,v in sorted(allfiles.items(),key=lambda kv:-kv[1]["b732_windows_file_seconds"])[:45]]),
]:
    print(tag+" "+json.dumps(items,ensure_ascii=False),flush=True)
def compact(r):
    return {k:v for k,v in r.items() if k not in ("nodes","params","calls")}|{"param_count":len(r["params"]),"calls_focus":{k:v for k,v in r["calls"].items() if k in {"run","run_mode","_run_replay","observe_page","next_action","find_template","capture","read_rgb_fixture","imread","matching_backend","observe_battle","resume_probe","parametrize"}}}
for tag,sorter in [("FUNCTION_COST_TOP","prior_serial_seconds_added"),("FUNCTION_COUNT_TOP","added"),("FUNCTION_ALL_COST_TOP","prior_serial_seconds_all_current")]:
    print(tag+" "+json.dumps([(g,compact(r)) for g,r in sorted(rows.items(),key=lambda kv:-kv[1][sorter])[:50]],ensure_ascii=False),flush=True)
report={"inventory":{"old":len(old),"b732":len(current),"common":len(current&old.keys()),"added":len(added),"removed":len(removed)},
        "origins":[[m,o,num] for (m,o),num in origins.most_common()],
        "files":{p:dict(v) for p,v in allfiles.items()},"functions":rows,"removed":sorted(removed),"final_file_seconds":filetime}
(root/"architecture-audit.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
