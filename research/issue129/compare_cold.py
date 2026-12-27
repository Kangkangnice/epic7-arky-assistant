import json,sys
from pathlib import Path
def read(p):
    obj=json.loads(Path(p).read_text(encoding="utf-8"))
    assert obj["exitstatus"]==0
    return obj["records"]
a,b=map(read,sys.argv[1:3])
assert len(a)==2 and len(b)==1,(len(a),len(b))
d=next(r for r in a if r["raw"] is None)
e=next(r for r in a if r["raw"] is True)
c=b[0]
assert c["raw"] is None
fields=["route","backend","params","max_cycles","closeout_required","stages","captures","actual_input","result","observed","templates","receipt_logs"]
for r in [d,e,c]:
    assert (r["route"],r["backend"])==("labyrinth_stone","emulator")
    assert r["digit_cache_before"]["currsize"]==0,r["digit_cache_before"]
    digits=[s for s in r["templates"] if s.replace("\\","/").startswith("community/digits/")]
    assert sorted(s.replace("\\","/") for s in digits)==[f"community/digits/{i}.png" for i in range(10)],digits
for label,r in (("A explicit",e),("B default",c)):
    different=[f for f in fields if d.get(f)!=r.get(f)]
    assert not different,(label,different)
    print(label,"identical",len(r["templates"]),"template reads, ten numeric glyphs once")
