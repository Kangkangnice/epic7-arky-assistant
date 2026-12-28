"""Independent exact small transform cache for one pytest node.
Only pure template/ROI representation results, no production decision caching.
Large source images never hashed or copied for cache keys.
"""
from collections import Counter,OrderedDict
import json
import os
from pathlib import Path
from threading import get_ident
import time
import cv2
import numpy as np
import pytest
from auto_game_unified.core import matcher

BUDGET=8*1024*1024
MAX_INPUT=256*1024
MAX_ENTRY=1024*1024
TOTAL=Counter()
ROWS=[]

def pytest_addoption(parser):
    parser.addoption("--exact-transform",choices=("off","verify","reuse"),default="off")

class Trial:
    def __init__(self,mode):
        self.mode=mode
        self.owner=get_ident()
        self.prepare_native=matcher._prepare
        self.resize_native=cv2.resize
        self.functions=self._functions()
        self.cache=OrderedDict()
        self.used=0
        self.stats=Counter()
    @staticmethod
    def _functions():
        return (matcher._prepare,cv2.resize,cv2.GaussianBlur,cv2.inRange,matcher.white_mask)
    def _valid(self,image):
        return (get_ident()==self.owner and self.functions==self._functions()
                and type(image) is np.ndarray and image.dtype==np.uint8 and image.ndim in (2,3)
                and 0<image.nbytes<=MAX_INPUT and all(s>0 for s in image.strides))
    def _compute(self,kind,image,params,operation):
        self.stats["calls"]+=1
        if not self._valid(image):
            self.stats["bypassed"]+=1
            return operation()
        self.stats["eligible"]+=1
        t=time.perf_counter()
        key=(kind,params,cv2.getNumThreads(),cv2.useOptimized(),cv2.ocl.useOpenCL(),
             matcher.SMOOTH_SIGMA,matcher.white_mask.__defaults__,image.shape,image.dtype.str,image.strides,image.tobytes())
        cached=self.cache.get(key)
        self.stats["key_seconds"]+=time.perf_counter()-t
        if cached is not None:
            self.stats["hits"]+=1
            self.stats[kind+"_hits"]+=1
            self.cache.move_to_end(key)
            value,_size=cached
            if self.mode=="verify":
                t=time.perf_counter()
                fresh=operation()
                self.stats["verify_seconds"]+=time.perf_counter()-t
                assert fresh.dtype==value.dtype and fresh.shape==value.shape and fresh.tobytes()==value.tobytes()
                self.stats["verified"]+=1
                return fresh
            t=time.perf_counter()
            result=value.copy()
            self.stats["copy_seconds"]+=time.perf_counter()-t
            return result
        self.stats["misses"]+=1
        t=time.perf_counter()
        result=operation()
        self.stats["compute_seconds"]+=time.perf_counter()-t
        if type(result) is not np.ndarray or not result.flags.c_contiguous:
            self.stats["unretained"]+=1
            return result
        size=len(key[-1])+result.nbytes
        if size>MAX_ENTRY:
            self.stats["unretained"]+=1
            return result
        t=time.perf_counter()
        stored=result.copy()
        stored.setflags(write=False)
        while self.cache and self.used+size>BUDGET:
            _,(_,old)=self.cache.popitem(last=False)
            self.used-=old
            self.stats["evicted"]+=1
        self.cache[key]=(stored,size)
        self.used+=size
        self.stats["peak_bytes"]=max(self.stats["peak_bytes"],self.used)
        self.stats["copy_seconds"]+=time.perf_counter()-t
        return result
    def prepare(self,image,mode):
        # RAW returns the caller's own view; do not change identity/aliasing.
        if mode not in (matcher.MATCH_MODE_SMOOTH,matcher.MATCH_MODE_WHITE_MASK):
            return self.prepare_native(image,mode)
        return self._compute("prepare",image,(mode,),lambda:self.prepare_native(image,mode))
    def resize(self,image,size,interpolation):
        if (type(size) is not tuple or len(size)!=2 or not all(type(x) is int and x>0 for x in size)
                or size[0]*size[1]*3>MAX_ENTRY):
            return self.resize_native(image,size,interpolation=interpolation)
        return self._compute("resize",image,(size,interpolation),
                             lambda:self.resize_native(image,size,interpolation=interpolation))

@pytest.hookimpl(hookwrapper=True,tryfirst=True)
def pytest_runtest_protocol(item,nextitem):
    mode=item.config.getoption("--exact-transform")
    if mode=="off":
        yield
        return
    trial=Trial(mode)
    prep=matcher._LADDER_PREPARE_SEARCH.set(trial.prepare)
    resize=matcher._LADDER_RESIZE.set(trial.resize)
    try:
        yield
    finally:
        matcher._LADDER_RESIZE.reset(resize)
        matcher._LADDER_PREPARE_SEARCH.reset(prep)
        TOTAL.update({k:v for k,v in trial.stats.items() if k!="peak_bytes"})
        TOTAL["peak_bytes"]=max(TOTAL["peak_bytes"],trial.stats["peak_bytes"])
        ROWS.append({"node":item.nodeid,"stats":dict(trial.stats)})

def pytest_unconfigure(config):
    mode=config.getoption("--exact-transform")
    if mode!="off":
        Path(os.environ["ARKY_TRANSFORM_STATS"]).write_text(json.dumps({
            "mode":mode,"stats":dict(TOTAL),"by_node":ROWS
        },indent=2),encoding="utf-8")
