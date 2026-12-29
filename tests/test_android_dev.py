from pathlib import Path

import pytest

from auto_game_unified.android.install import select
from auto_game_unified.android.src.main.python.phone import Session
from auto_game_unified.core.matcher import load_template
from auto_game_unified.games.epic7.achievement import CLAIM_ALL_GREEN_MIN, claim_all_green_ratio
from auto_game_unified.tools import regression_scope


def test_android_scope():
    for path in ("android/src/main/python/phone.py", "android/build.gradle",
                 "android/src/main/java/dev/arky/GameService.kt"):
        plan = regression_scope.select([path])
        assert not plan.unknown
        assert {"android_dev", "navigation", "manual_stop_propagation"} <= plan.tests


def test_only_named_phone():
    devices = "127.0.0.1:5555 device model:Phone\nUSB device model:Phone"
    select(devices, "USB", "Phone")
    for serial in ("", "other", "127.0.0.1:5555"):
        with pytest.raises(ValueError):
            select(devices, serial, "Phone")


def test_claimable_page_is_not_a_start_or_popup_target():
    root = Path(__file__).parent / "fixtures/epic7_achievement"
    page = load_template(str(root / "page_sim_live_20261109.png"))
    popup = load_template(str(root / "reward_popup_sim_live_20261109.png"))
    sent = []
    session = Session(lambda: page, sent.append, print, lambda: False)
    assert claim_all_green_ratio(page) >= CLAIM_ALL_GREEN_MIN
    assert session.achievement._locate(page, "claim_all") is not None
    session.verify(page, "achievement")
    with pytest.raises(RuntimeError):
        session.verify(popup, "achievement")
    with pytest.raises(RuntimeError):
        session.execute()
    assert not sent
