"""Research-only, exact per-node cv2 response reuse, no business decision cache."""
from collections import Counter, OrderedDict
from functools import wraps
import json
import os
from pathlib import Path
from threading import get_ident
import time
import cv2
import numpy as np
import pytest

BUDGET=16*1024*1024
MAX_ENTRY=4*1024*1024
ROWS=[]
TOTAL=Counter()

def pytest_addoption(parser):
    parser.addoption("--exact-response",choices=("off","verify","reuse"),default="off")

@pytest.hookimpl(hookwrapper=True,tryfirst=True)
def pytest_runtest_protocol(item,nextitem):
    mode=item.config.getoption("--exact-response")
    if mode=="off":
        yield
        return
    original=cv2.matchTemplate
    owner=get_ident()
    entries=OrderedDict()
    used=0
    stats=Counter()

    @wraps(original)
    def match(img,templ,method,*args,**kwargs):
        nonlocal used
        stats["calls"]+=1
        if (get_ident()!=owner or args or kwargs or type(img) is not np.ndarray
            or type(templ) is not np.ndarray or img.dtype!=templ.dtype
            or img.dtype not in (np.uint8,np.float32) or img.ndim not in (2,3)
            or templ.ndim!=img.ndim or (img.ndim==3 and img.shape[2:]!=templ.shape[2:])
            or not all(a>0 for a in img.strides+templ.strides)
            or not img.size or not templ.size or img.shape[0]<templ.shape[0] or img.shape[1]<templ.shape[1]):
            stats["bypassed"]+=1
            return original(img,templ,method,*args,**kwargs)
        estimated=img.nbytes+templ.nbytes+4*(img.shape[0]-templ.shape[0]+1)*(img.shape[1]-templ.shape[1]+1)
        if estimated>MAX_ENTRY:
            stats["bypassed"]+=1
            return original(img,templ,method)
        stats["eligible"]+=1
        t=time.perf_counter()
        key=(method,img.shape,img.dtype.str,img.strides,templ.shape,templ.dtype.str,templ.strides,
             cv2.getNumThreads(),cv2.useOptimized(),cv2.ocl.useOpenCL(),img.tobytes(),templ.tobytes())
        cached=entries.get(key)
        stats["key_seconds"]+=time.perf_counter()-t
        if cached is not None:
            stats["hits"]+=1
            entries.move_to_end(key)
            value,_size=cached
            if mode=="verify":
                t=time.perf_counter()
                actual=original(img,templ,method)
                stats["verify_seconds"]+=time.perf_counter()-t
                assert actual.shape==value.shape and actual.dtype==value.dtype
                assert actual.tobytes()==value.tobytes(), "fresh cv2 response differs"
                stats["verified"]+=1
                return actual
            t=time.perf_counter()
            result=value.copy()
            stats["copy_seconds"]+=time.perf_counter()-t
            return result
        stats["misses"]+=1
        t=time.perf_counter()
        result=original(img,templ,method)
        stats["compute_seconds"]+=time.perf_counter()-t
        if type(result) is not np.ndarray or not result.flags.c_contiguous:
            stats["unretained"]+=1
            return result
        size=len(key[-2])+len(key[-1])+result.nbytes
        if size>MAX_ENTRY:
            stats["unretained"]+=1
            return result
        t=time.perf_counter()
        retained=result.copy()
        retained.setflags(write=False)
        while entries and used+size>BUDGET:
            _,(_,old_size)=entries.popitem(last=False)
            used-=old_size
            stats["evicted"]+=1
        entries[key]=(retained,size)
        used+=size
        stats["peak_bytes"]=max(stats["peak_bytes"],used)
        stats["copy_seconds"]+=time.perf_counter()-t
        return result

    cv2.matchTemplate=match
    try:
        yield
    finally:
        cv2.matchTemplate=original
        TOTAL.update({k:v for k,v in stats.items() if k!="peak_bytes"})
        TOTAL["peak_bytes"]=max(TOTAL["peak_bytes"],stats["peak_bytes"])
        ROWS.append({"node":item.nodeid,"stats":dict(stats)})

def pytest_unconfigure(config):
    mode=config.getoption("--exact-response")
    if mode!="off":
        Path(os.environ["ARKY_RESPONSE_STATS"]).write_text(json.dumps({
            "mode":mode,"stats":dict(TOTAL),"by_node":ROWS
        },indent=2),encoding="utf-8")
