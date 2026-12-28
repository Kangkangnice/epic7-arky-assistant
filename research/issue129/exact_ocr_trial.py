"""Independent research only: exact shared_text OCR input reuse within one node.
_source _read_region intentionally discards the OCR elapsed return value.
No literal decision, position, threshold, guard result, or route state is cached.
"""
from collections import Counter, OrderedDict
from copy import deepcopy
from functools import wraps
import json
import os
from pathlib import Path
from threading import get_ident
import time
import numpy as np
import pytest

BUDGET=16*1024*1024
MAX_ENTRY=4*1024*1024
TOTAL=Counter()
ROWS=[]

def exact_tree(value):
    if isinstance(value,np.ndarray):
        return ("array",value.dtype.str,value.shape,value.tobytes())
    if isinstance(value,np.generic):
        return ("scalar",value.dtype.str,value.tobytes())
    if isinstance(value,float):
        return ("float",value.hex())
    if isinstance(value,(tuple,list)):
        return (type(value).__name__,tuple(exact_tree(x) for x in value))
    if isinstance(value,dict):
        return ("dict",tuple((k,exact_tree(v)) for k,v in sorted(value.items())))
    return (type(value).__name__,value)

def pytest_addoption(parser):
    parser.addoption("--exact-ocr",choices=("off","verify","reuse"),default="off")

@pytest.hookimpl(hookwrapper=True,tryfirst=True)
def pytest_runtest_protocol(item,nextitem):
    from auto_game_unified.games.epic7 import shared_text
    mode=item.config.getoption("--exact-ocr")
    if mode=="off":
        yield
        return
    original=shared_text.run_ocr
    owner=get_ident()
    entries=OrderedDict()
    used=0
    stats=Counter()
    @wraps(original)
    def ocr(engine,image,**options):
        nonlocal used
        stats["calls"]+=1
        if (get_ident()!=owner or options!={"use_cls":False} or type(image) is not np.ndarray
            or image.dtype!=np.uint8 or image.ndim!=3 or image.shape[2]!=3
            or not image.size or not all(s>0 for s in image.strides) or image.nbytes>MAX_ENTRY
            or not type(engine).__module__.startswith("rapidocr_onnxruntime")):
            stats["bypassed"]+=1
            return original(engine,image,**options)
        # Model object is reused by production engine lifecycle. Bind to
        # its exact identity, callable, detector/recognizer/classifier
        # identities plus input geometry/options and every actual BGR byte.
        stats["eligible"]+=1
        t=time.perf_counter()
        key=(id(engine),type(engine),type(engine).__call__,
             *(id(getattr(engine,k,None)) for k in ("text_det","text_rec","text_cls")),
             (("use_cls",False),),image.shape,image.dtype.str,image.strides,image.tobytes())
        cached=entries.get(key)
        stats["key_seconds"]+=time.perf_counter()-t
        if cached is not None:
            stats["hits"]+=1
            entries.move_to_end(key)
            result,_size=cached
            if mode=="verify":
                t=time.perf_counter()
                fresh=original(engine,image,**options)
                stats["verify_seconds"]+=time.perf_counter()-t
                assert exact_tree(fresh[0])==exact_tree(result[0]), "fresh OCR boxes/text/confidence differ"
                stats["verified"]+=1
                return fresh
            t=time.perf_counter()
            copied=deepcopy(result)
            stats["copy_seconds"]+=time.perf_counter()-t
            return copied
        stats["misses"]+=1
        t=time.perf_counter()
        actual=original(engine,image,**options)
        stats["compute_seconds"]+=time.perf_counter()-t
        size=len(key[-1])+len(repr(exact_tree(actual[0])))+256
        if size>MAX_ENTRY:
            stats["unretained"]+=1
            return actual
        t=time.perf_counter()
        stored=deepcopy(actual)
        while entries and used+size>BUDGET:
            _,(_,old_size)=entries.popitem(last=False)
            used-=old_size
            stats["evicted"]+=1
        entries[key]=(stored,size)
        used+=size
        stats["peak_bytes"]=max(stats["peak_bytes"],used)
        stats["copy_seconds"]+=time.perf_counter()-t
        return actual
    shared_text.run_ocr=ocr
    try:
        yield
    finally:
        shared_text.run_ocr=original
        TOTAL.update({k:v for k,v in stats.items() if k!="peak_bytes"})
        TOTAL["peak_bytes"]=max(TOTAL["peak_bytes"],stats["peak_bytes"])
        ROWS.append({"node":item.nodeid,"stats":dict(stats)})

def pytest_unconfigure(config):
    mode=config.getoption("--exact-ocr")
    if mode!="off":
        Path(os.environ["ARKY_OCR_STATS"]).write_text(json.dumps({
            "mode":mode,"stats":dict(TOTAL),"by_node":ROWS
        },indent=2),encoding="utf-8")
