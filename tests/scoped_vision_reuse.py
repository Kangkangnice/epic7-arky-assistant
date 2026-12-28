"""Scoped exact vision reuse for validated real-image test replays only.

Production match decisions, image sources, thresholds, and action assertions
are unchanged. A hit can be independently recomputed via verify mode.
"""
from collections import Counter, OrderedDict
from contextlib import contextmanager
from functools import wraps
from threading import get_ident
import time

import cv2
import numpy as np

from auto_game_unified.core import matcher
from auto_game_unified.tests.source_match_trial import SourceMatch

BUDGET = 16 * 1024 * 1024
MAX_ENTRY = 4 * 1024 * 1024
STATS = Counter()

# Exact scopes qualified by same Windows runner ABBA and every-hit fresh checks.
SOURCE_FILES = frozenset({
    "tests/test_labyrinth_stone.py",
    "tests/test_shared_pc_remaining_routes.py",
    "tests/test_shared_pc_business_replay.py",
    "tests/test_navigation.py",
    "tests/test_navigation_original_regions.py",
    "tests/test_global_popup_original_contracts.py",
    "tests/test_shared_pc_daily_combo.py",
    "tests/test_shared_pc_scenarios.py",
    "tests/test_knights_donation.py",
    "tests/test_arena_raw_settlement_slice.py",
})
SOURCE_NODES = frozenset({
    "tests/test_penguin_purchase.py::test_penguin_purchase_receipt_and_return[pc]",
    "tests/test_penguin_purchase.py::test_penguin_purchase_receipt_and_return[emulator]",
    "tests/test_epic7_craft_equipment.py::test_craft_equipment_sell_receipt_and_return[pc]",
    "tests/test_epic7_craft_equipment.py::test_craft_equipment_sell_receipt_and_return[emulator]",
    "tests/test_pet_adoption.py::test_pet_shop_purchase_drag_and_receipt[pc]",
    "tests/test_pet_adoption.py::test_pet_shop_purchase_drag_and_receipt[emulator]",
    "tests/test_epic7_expedition.py::test_expedition_activity_tab_empty_posters_and_return[pc]",
    "tests/test_epic7_expedition.py::test_expedition_activity_tab_empty_posters_and_return[emulator]",
    "tests/test_hero_synthesis.py::test_hero_synthesis_full_receipt_and_return[pc]",
    "tests/test_hero_synthesis.py::test_hero_synthesis_full_receipt_and_return[emulator]",
    "tests/test_community_original_channel.py::test_community_signin_tasks_and_return",
})
RESPONSE_FILES = frozenset({
    "tests/test_blacksmith_runner.py",
    "tests/test_epic7_blacksmith.py",
})
RESPONSE_NODES = frozenset({
    "tests/test_shared_pc_business_replay.py::test_blacksmith_original_route_keeps_sale_and_challenge_evidence[challenge-pc]",
    "tests/test_shared_pc_business_replay.py::test_blacksmith_original_route_keeps_sale_and_challenge_evidence[challenge-emulator]",
})

def scope_for(node):
    # pytest invoked from the package parent prefixes auto_game_unified/.
    node = node.replace("\\", "/").removeprefix("auto_game_unified/")
    path = node.split("::", 1)[0]
    if node in RESPONSE_NODES or path in RESPONSE_FILES:
        return "response"
    if node in SOURCE_NODES or path in SOURCE_FILES:
        return "source"
    return None


@contextmanager
def exact_response(mode, *, track=False):
    """Only reuse matching C-call inputs with an independent output copy."""
    original=cv2.matchTemplate
    owner=get_ident()
    entries=OrderedDict()
    used=0
    stats=Counter()

    @wraps(original)
    def match(*args, **kwargs):
        nonlocal used
        stats["calls"] += 1
        if len(args) != 3 or kwargs:
            stats["bypassed"] += 1
            return original(*args, **kwargs)
        img, templ, method = args
        if (get_ident()!=owner or type(img) is not np.ndarray
            or type(templ) is not np.ndarray or img.dtype!=templ.dtype
            or img.dtype not in (np.uint8,np.float32) or img.ndim not in (2,3)
            or templ.ndim!=img.ndim or (img.ndim==3 and img.shape[2:]!=templ.shape[2:])
            or not all(a>0 for a in img.strides+templ.strides)
            or not img.size or not templ.size or img.shape[0]<templ.shape[0] or img.shape[1]<templ.shape[1]):
            stats["bypassed"]+=1
            return original(img, templ, method)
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
        if track:
            STATS.update({"response_" + k: v for k, v in stats.items() if k != "peak_bytes"})
            STATS["response_peak_bytes"] = max(STATS["response_peak_bytes"], stats["peak_bytes"])
        if mode == "verify":
            assert stats["hits"] == stats["verified"]

@contextmanager
def scoped_reuse(node, mode):
    if mode == "off" or not matcher.MATCH_CACHE_ENABLED:
        yield
        return
    if (matcher._SOURCE_MATCH_RESOLVER.get() is not None
            or matcher._STRICT_SCAN_RESOLVER.get() is not None
            or matcher._LADDER_FACTORY.get() is not None
            or matcher._LADDER_RESIZE.get() is not None):
        # Explicit research plugins take precedence; never combine unqualified
        # caches or modify assertions inspecting the matching/cache mechanics.
        yield
        return
    scope = scope_for(node)
    if scope == "source":
        STATS["source_nodes"] += 1
        trial = SourceMatch(verify=mode == "verify")
        token = matcher._SOURCE_MATCH_RESOLVER.set(trial.resolve)
        try:
            yield
        finally:
            matcher._SOURCE_MATCH_RESOLVER.reset(token)
            STATS.update({"source_" + k: v for k, v in trial.stats.items()})
            if mode == "verify":
                assert trial.stats["hits"] == trial.stats["verified"]
    elif scope == "response":
        STATS["response_nodes"] += 1
        with exact_response(mode, track=True):
            yield
    else:
        yield
