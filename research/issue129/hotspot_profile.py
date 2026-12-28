"""Research-only attribution. No cache, no substituted operations or business verdicts."""
import cProfile
from collections import Counter
from functools import wraps
import hashlib
import json
import os
from pathlib import Path
import pstats
import time
import pytest

ROWS=[]
CURRENT=None
ORIGINALS=[]
SESSION_SEEN={}

def exact_key(*arrays,details=()):
    import numpy as np
    h=hashlib.sha256(repr(details).encode())
    for a in arrays:
        h.update(repr((a.shape,a.dtype.str,a.strides)).encode())
        h.update(np.ascontiguousarray(a).data)
    return h.digest()

def record(category,key,seconds):
    if CURRENT is None:return
    stat=CURRENT["costs"].setdefault(category,{"calls":0,"seconds":0.0,"repeat_calls":0,"repeat_seconds":0.0,
        "cross_node_repeat_calls":0,"cross_node_repeat_seconds":0.0})
    stat["calls"]+=1
    stat["seconds"]+=seconds
    if key is None:return
    seen=CURRENT["seen"].setdefault(category,set())
    if key in seen:
        stat["repeat_calls"]+=1
        stat["repeat_seconds"]+=seconds
    else:
        history=SESSION_SEEN.setdefault(category,set())
        if key in history:
            stat["cross_node_repeat_calls"]+=1
            stat["cross_node_repeat_seconds"]+=seconds
        elif len(history)<200000:
            history.add(key)
        if len(seen)<200000:seen.add(key)

@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    import cv2
    import numpy as np
    from auto_game_unified.core import vision_ocr
    match=cv2.matchTemplate
    @wraps(match)
    def measured_match(img,templ,method,*args,**kwargs):
        if CURRENT is None:return match(img,templ,method,*args,**kwargs)
        kh=time.perf_counter();key=None
        if isinstance(img,np.ndarray) and isinstance(templ,np.ndarray) and not args and not kwargs:
            key=exact_key(img,templ,details=(method,cv2.getNumThreads(),cv2.useOptimized(),cv2.ocl.useOpenCL()))
        CURRENT["hash_seconds"]+=time.perf_counter()-kh
        t=time.perf_counter()
        try:return match(img,templ,method,*args,**kwargs)
        finally:record("cv2.matchTemplate",key,time.perf_counter()-t)
    cv2.matchTemplate=measured_match
    ORIGINALS.append((cv2,"matchTemplate",match))

    fromfile=np.fromfile
    @wraps(fromfile)
    def read(file,*args,**kwargs):
        if CURRENT is None:return fromfile(file,*args,**kwargs)
        try:path=Path(file).resolve()
        except (TypeError,ValueError,OSError):path=None
        t=time.perf_counter()
        try:return fromfile(file,*args,**kwargs)
        finally:
            if path is not None and "fixtures" in path.parts:
                name="/".join(path.parts[path.parts.index("fixtures")+1:])
                CURRENT["fixture_files"][name]+=1
                record("fixture file IO",name,time.perf_counter()-t)
    np.fromfile=read
    ORIGINALS.append((np,"fromfile",fromfile))

    decode=cv2.imdecode
    @wraps(decode)
    def measured_decode(buffer,flags,*args,**kwargs):
        if CURRENT is None:return decode(buffer,flags,*args,**kwargs)
        kh=time.perf_counter()
        key=exact_key(buffer,details=(flags,)) if isinstance(buffer,np.ndarray) else None
        CURRENT["hash_seconds"]+=time.perf_counter()-kh
        t=time.perf_counter()
        try:return decode(buffer,flags,*args,**kwargs)
        finally:record("cv2.imdecode",key,time.perf_counter()-t)
    cv2.imdecode=measured_decode
    ORIGINALS.append((cv2,"imdecode",decode))

    ocr=vision_ocr.run_ocr
    @wraps(ocr)
    def measured_ocr(engine,image,**options):
        if CURRENT is None:return ocr(engine,image,**options)
        kh=time.perf_counter()
        key=exact_key(image,details=(id(engine),sorted(options.items()))) if isinstance(image,np.ndarray) else None
        CURRENT["hash_seconds"]+=time.perf_counter()-kh
        t=time.perf_counter()
        try:return ocr(engine,image,**options)
        finally:record("OCR execution",key,time.perf_counter()-t)
    vision_ocr.run_ocr=measured_ocr
    ORIGINALS.append((vision_ocr,"run_ocr",ocr))

@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item,nextitem):
    global CURRENT
    CURRENT={"node":item.nodeid,"costs":{},"seen":{},"fixture_files":Counter(),"hash_seconds":0.0}
    p=cProfile.Profile()
    p.enable()
    try:
        yield
    finally:
        p.disable()
        rows=[]
        for (file,line,name),(cc,nc,tt,ct,_callers) in pstats.Stats(p).stats.items():
            source=file.replace("\\","/")
            if "/auto_game_unified/" in source:source=source.split("/auto_game_unified/",1)[1]
            elif "site-packages/" in source:source=source.split("site-packages/",1)[1]
            rows.append({"source":source,"line":line,"name":name,"calls":nc,"self_seconds":tt,"cumulative_seconds":ct})
        CURRENT["top_self"]=sorted(rows,key=lambda r:-r["self_seconds"])[:70]
        CURRENT["top_cumulative"]=sorted(rows,key=lambda r:-r["cumulative_seconds"])[:100]
        CURRENT.pop("seen")
        ROWS.append(CURRENT)
        CURRENT=None

def pytest_unconfigure(config):
    for obj,name,original in reversed(ORIGINALS):setattr(obj,name,original)
    Path(os.environ["ARKY_HOTSPOT_PROFILE"]).write_text(json.dumps(ROWS,ensure_ascii=False,indent=2),encoding="utf-8")
