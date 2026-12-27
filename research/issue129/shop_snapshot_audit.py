"""Capture the actual native ShopObserver result in the existing 14 formal cases.

No model substitution or changed recognition. Delegates the original observer
function and retains the original assertions and conftest configuration.
"""
from dataclasses import asdict
from enum import Enum
import json
import os
from pathlib import Path

import pytest

ROWS = {}
EXPECTED = {
    ("emulator","shop_top_live"),("emulator","shop_bottom_live"),
    ("emulator","covenant_row_live_20260831"),
    ("emulator","covenant_purchase_confirm_live_20260831"),
    ("emulator","covenant_purchased_row_live_20260831"),
    ("emulator","mystic_purchase_confirm_live_20260831"),
    ("emulator","purchase_confirm_other_live"),("emulator","refresh_confirm_live"),
    ("emulator","refresh_source_20261106"),("emulator","refresh_after_20261106"),
    ("pc","friendship_purchase_confirm_pc_live_20261203"),("pc","refresh_confirm_pc_live_20261203"),
    ("pc","shop_frame_blackout_pc_live_20261126"),("pc","lobby_shop_entry"),
}


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_call(item):
    if "test_original_shop_exact_business_evidence" not in item.nodeid:
        yield
        return
    from auto_game_unified.games.epic7.evidence.shop_refresh import ShopRefreshObserver
    backend, name = item.callspec.params["backend"],item.callspec.params["name"]
    key = (backend, name)
    assert key in EXPECTED
    original = ShopRefreshObserver.observe
    def observe(instance, screen, *, content_pixels=False):
        result = original(instance, screen, content_pixels=content_pixels)
        if content_pixels:
            assert screen.shape == (1080,1920,3)
            assert key not in ROWS
            ROWS[key] = asdict(result)
        return result
    with pytest.MonkeyPatch.context() as monkey:
        monkey.setattr(ShopRefreshObserver, "observe", observe)
        yield


def json_value(value):
    import numpy as np
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(type(value).__name__)


def pytest_sessionfinish(session, exitstatus):
    destination = Path(os.environ["ARKY129_SHOP_SNAPSHOT"])
    if exitstatus == 0 and (set(ROWS)!=EXPECTED or len(session.items)!=14):
        session.exitstatus=1
    snapshot = {f"{backend}/{name}": record for (backend,name),record in sorted(ROWS.items())}
    destination.write_text(json.dumps(snapshot,ensure_ascii=False,indent=2,default=json_value),encoding="utf-8")
    (destination.parent/"snapshot-status.json").write_text(json.dumps({
        "pytest_exit_status":int(session.exitstatus), "collected":len(session.items),
        "record_count":len(ROWS), "missing":[list(x) for x in sorted(EXPECTED-set(ROWS))],
    },indent=2),encoding="utf-8")
