"""Independent popup observation audit, no replacement logic."""
from dataclasses import asdict
from functools import wraps
from hashlib import sha256
import json
import os
from pathlib import Path
import pytest

RECORDS=[]
def image(frame):
    return [list(frame.shape),str(frame.dtype),sha256(frame.tobytes()).hexdigest()]
@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    if "test_actual_native_popup_decisions_and_permission_contract" not in item.nodeid:
        yield
        return
    from auto_game_unified.games.epic7.global_popups import Epic7GlobalPopupGuard
    row={"node":item.nodeid,"scans":[],"inspect":[],"navigation":[]}
    RECORDS.append(row)
    patch=pytest.MonkeyPatch()
    find=Epic7GlobalPopupGuard._find_popup
    inspect=Epic7GlobalPopupGuard.inspect_original
    navigation=Epic7GlobalPopupGuard.navigation_is_blocked
    @wraps(find)
    def find_popup(self,screen,*,allow_battle_start=True,light=False):
        value=find(self,screen,allow_battle_start=allow_battle_start,light=light)
        match,*meta=value
        row["scans"].append({"image":image(screen),"allow":allow_battle_start,"light":light,
                             "match":None if match is None else asdict(match),"meta":meta})
        return value
    @wraps(inspect)
    def inspect_popup(self,screen):
        value=inspect(self,screen)
        row["inspect"].append({"image":image(screen),"result":asdict(value)})
        return value
    @wraps(navigation)
    def navigation_veto(self,screen):
        value=navigation(self,screen)
        row["navigation"].append({"image":image(screen),"result":value})
        return value
    patch.setattr(Epic7GlobalPopupGuard,"_find_popup",find_popup)
    patch.setattr(Epic7GlobalPopupGuard,"inspect_original",inspect_popup)
    patch.setattr(Epic7GlobalPopupGuard,"navigation_is_blocked",navigation_veto)
    try:
        yield
    finally:
        patch.undo()

def pytest_sessionfinish(session,exitstatus):
    Path(os.environ["EPIC7_REPLAY_AUDIT"]).write_text(json.dumps({"exitstatus":int(exitstatus),"records":RECORDS},ensure_ascii=False,default=str,indent=2),encoding="utf-8")
