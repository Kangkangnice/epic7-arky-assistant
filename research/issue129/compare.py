"""Strict comparison of each baseline replay and the surviving candidate."""
import json,sys
from pathlib import Path
pairs=json.loads(Path(sys.argv[1]).read_text())
def read(path):
    payload=json.loads(Path(path).read_text(encoding="utf-8"))
    assert payload["exitstatus"] == 0,path
    records={r["node"].replace("auto_game_unified/",""):r for r in payload["records"]}
    assert len(records)==len(payload["records"])
    return records
a,b=map(read,sys.argv[2:])
assert set(a)=={x for p in pairs for x in (p['shared'],p['gate'])}
assert set(b)=={p['shared'] for p in pairs}
failed=[]
for p in pairs:
    good=True
    target=b[p['shared']]
    for field in target.keys()-{'node'}:
        for source in ('shared','gate'):
            if a[p[source]][field]!=target[field]:
                failed.append((p['shared'],source,field))
                good=False
    assert target['routes'] or target['daily']
    assert target['captures'] and target['actual_input'] and target['templates']
    assert not target['exceptions']
    print('PASS' if good else 'DIFFERENT',p['shared'])
print(json.dumps(failed,ensure_ascii=False))
raise SystemExit(bool(failed))
