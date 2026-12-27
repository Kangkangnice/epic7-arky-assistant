"""Audit exact #289 existing native route behavior with real bundled OCR.

Run under the existing isolated Windows regression environment. This read-only
script never constructs a Runtime or interacts with a client. BASELINE must be
the exact 63969960 tree. Pass output filename and import package from checkout.
"""
from pathlib import Path
from dataclasses import asdict,is_dataclass
from enum import Enum
from hashlib import sha256
import json
import sys
import cv2
import numpy as np

from auto_game_unified import main
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import ResourceExhausted
from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.games.epic7.world_boss import WorldBossStateMachine
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT=main.ROOT
FIXTURES=ROOT/"tests"/"fixtures"
TEMPLATES=ROOT/"games"/"epic7"/"templates"

def normal(value):
    if isinstance(value,Enum): return value.value
    if isinstance(value,np.integer):return int(value)
    if isinstance(value,np.floating):return float(value)
    if is_dataclass(value):
        return normal(asdict(value))
    if isinstance(value,dict):
        return {str(k):normal(v) for k,v in value.items() if k not in ("content_pixels","capture_space")}
    if isinstance(value,(list,tuple)):return [normal(v) for v in value]
    return value

def trim_scan(message):
    # The native implementation computes the same accepted brightness ratio
    # threshold in real game pixels; this diagnostic numeric line is separately
    # verified with the exact cutoff boundary ledger.
    return message.split("；宝箱扫描=",1)[0]

def popup_result(guard,raw):
    try:
        match,name,action,diag,failure=guard._find_popup(raw,content_render=raw,allow_battle_start=False)
    except popups.SharedNoticeCloseUnconfirmed as error:
        return {"error":type(error).__name__,"message":str(error)}
    if match is None:return {"match":None,"name":name,"action":action,"diagnostic":diag,"failure":failure}
    point=frame_geometry.to_render_point(match.center)
    assert point is not None
    return {"match":{"center":list(point),"score":float(match.score),"scale":float(match.scale)},
            "name":name,"action":action,"diagnostic":diag,"failure":failure}

def worldboss_result(machine,raw):
    result={
        "page":normal(machine.observe_page(raw)),
        "knights_home":machine.at_knights_home(raw),
        "battle":normal(machine.observe_battle(raw,None)),
    }
    try:
        action,state=machine.preview(raw)
    except (ResourceExhausted,UnrecognizedScreen) as error:
        result["preview"]={"error":type(error).__name__,"message":trim_scan(str(error))}
    else:
        norm_action=normal(action)
        if norm_action and "reason" in norm_action:
            norm_action["reason"]=trim_scan(norm_action["reason"])
        result["preview"]={"action":norm_action,"state":normal(state)}
    return result

def native(path):
    image=read_rgb_fixture(path,crop_to_reference=False)
    raw=frame_geometry.canonical_render_view(image)
    assert raw is not None and raw.shape==(1080,1920,3),path
    return raw

def main_run():
    cv2.setNumThreads(1)
    out={"baseline":"639699605565b3e37316d529361eac9c3b5b52f7","popup":{},"worldboss":{}}
    for backend in ("emulator","pc"):
        with matching_backend(backend):
            root=resolve_template_dir(TEMPLATES,backend)
            guard=main.build_route_popup_guard(get_mode("sanctuary"),{},root,allow_battle_start_confirm=True)
            for path in sorted((FIXTURES/"epic7_global").glob("*.png")):
                frame=native(path);key=f"{backend}/{path.name}"
                out["popup"][key]={"pixels":sha256(frame.tobytes()).hexdigest(),**popup_result(guard,frame)}
            for path in sorted((FIXTURES/"epic7_world_boss").glob("*.png")):
                frame=native(path);key=f"{backend}/{path.name}"
                # Match existing archive parity tests: source templates are the
                # shared route folder; backend context supplies profile matching.
                machine=WorldBossStateMachine(TEMPLATES/"world_boss",content_pixels=True)
                out["worldboss"][key]={"pixels":sha256(frame.tobytes()).hexdigest(),**worldboss_result(machine,frame)}
        print("completed",backend,len(out["popup"]),len(out["worldboss"]),flush=True)
    Path(sys.argv[1]).write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
if __name__=="__main__":main_run()
