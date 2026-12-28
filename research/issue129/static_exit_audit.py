import ast, collections, json, pathlib, subprocess
root=pathlib.Path(__file__).resolve().parents[2]
def git(*args):
    return subprocess.check_output(["git", *args], cwd=root)
refs=["5a386807dff58ed06023739d3d57625f91741131","414e87e96f1eb45a2faa57c8fb1392528b136d73","639699605565b3e37316d529361eac9c3b5b52f7","9ef2070faf3da03a68377e5025ae734ec1cbdeb1","9ca6463549424acce62776d0784fe6e9aa77f8c8","d30a284dfd1f7ed1e4e25caddedfb4bfffb7ed47","07a4cda576a9deb8a673c8bfab3432bcc3d9ff03"]
available=[]
for ref in refs:
    if subprocess.run(["git", "cat-file", "-e", ref+"^{commit}"],cwd=root,capture_output=True).returncode:
        fetch=subprocess.run(["git", "fetch", "--no-tags", "origin", ref],cwd=root,capture_output=True,text=True)
        if fetch.returncode:
            print("UNAVAILABLE_TREE",ref,fetch.stderr.strip(),flush=True)
            continue
    available.append(ref)
    entries=[]
    for line in git("ls-tree","-r","-l",ref,"--","tests").splitlines():
        meta,path=line.split(b"\t",1); mode,kind,sha,size=meta.split()
        entries.append((path.decode("utf-8","replace"),sha.decode(),int(size)))
    py=[e for e in entries if e[0].startswith("tests/test_") and e[0].endswith(".py")]
    imgs=[e for e in entries if pathlib.Path(e[0]).suffix.lower() in {".png",".jpg",".jpeg",".bmp",".webp"}]
    p=subprocess.Popen(["git","cat-file","--batch"],cwd=root,stdin=subprocess.PIPE,stdout=subprocess.PIPE)
    defs=param=decor=0
    for path,sha,size in py:
        p.stdin.write((sha+"\n").encode());p.stdin.flush()
        header=p.stdout.readline().split()
        raw=p.stdout.read(int(header[-1]));p.stdout.read(1)
        tree=ast.parse(raw)
        for fn in ast.walk(tree):
            if isinstance(fn,(ast.FunctionDef,ast.AsyncFunctionDef)) and fn.name.startswith("test_"):
                defs+=1
                pars=[d for d in fn.decorator_list if isinstance(d,ast.Call) and isinstance(d.func,ast.Attribute) and d.func.attr=="parametrize"]
                param+=bool(pars);decor+=len(pars)
    p.stdin.close();p.wait()
    print("TREE",ref,len(py),defs,param,decor,len(imgs),sum(e[2] for e in imgs),flush=True)
for a,b in zip(available,available[1:]):
    stats=collections.Counter()
    for line in git("diff","--name-status","-M",a,b,"--","tests","tools",".github").decode("utf-8","replace").splitlines():
        status,*paths=line.split("\t"); path=paths[-1]
        k="testpy" if path.startswith("tests/") and path.endswith(".py") else "testimage" if path.startswith("tests/") and pathlib.Path(path).suffix.lower() in {".png",".jpg",".jpeg",".bmp",".webp"} else "other"
        stats[(k,status[:1])]+=1
    print("CHANGE",a[:8],b[:8],dict(stats),flush=True)
pattern="legacy_frame_archive|embed_render_frame|raw_landscape_capture|default_raw_cutover_gate|DEFAULT_NATIVE_REPLAYS|candidate_default|old_canvas|旧画布|旧坐标|双画布|切换门禁"
for ref in refs[-2:]:
    result=subprocess.run(["git","grep","-n","-E",pattern,ref,"--","tests","tools","core","games",".github/workflows","docs"],cwd=root,capture_output=True,text=True,encoding="utf-8",errors="replace")
    lines=result.stdout.splitlines()
    cp=collections.Counter(line.split(":",2)[1] for line in lines if ":" in line)
    print("GREP_COUNTS",ref,json.dumps(cp,ensure_ascii=False),flush=True)
    if ref==refs[-1]:
        for line in lines: print("GREP",line[:450],flush=True)
