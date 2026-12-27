"""Original-frame veto for the account-level small modal, without input."""
from pathlib import Path
from contextlib import contextmanager

import numpy as np
import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
LEVEL = "epic7_global/account_level_up_emulator_live_20261122.png"


def _read(name):
    with Image.open(ROOT / "tests" / "fixtures" / name) as image:
        frame = np.array(image.convert("RGB"))
    frame_geometry.require_render_frame(frame)
    return frame


@pytest.fixture(params=["pc", "emulator"])
def guard(request):
    root = resolve_template_dir(ROOT / "games" / "epic7" / "templates" / "global", request.param)
    with matching_backend(request.param):
        yield popups.Epic7GlobalPopupGuard(
            popups.load_network_reconnect_templates(root),
            account_level_up_templates=popups.load_account_level_up_templates(root),
        ), request.param


@pytest.mark.parametrize("archive", [
    LEVEL,
    "epic7_global/account_rank_up_pc_live_20261102.png",
    "epic7_global/arena_rank_reward_pc_live_20261106.png",
    "epic7_navigation/lobby_bright_illustration_live_20261215.png",
    "epic7_navigation/battle_menu_season_tab_glow_live_20261210.png",
])
def test_account_level_original_evidence_matches_frozen_contract(guard, archive, monkeypatch):
    popup_guard, _profile = guard
    raw = _read(archive)
    templates = popup_guard.account_level_up_templates
    assert templates is not None
    original_roi = popups.trace_content_search
    observed_regions = []

    @contextmanager
    def require_native_account_roi(frame, region):
        with original_roi(frame, region) as pixels:
            if region.rect in (popups._ACCOUNT_LEVEL_UP_TITLE_REGION, popups._ACCOUNT_LEVEL_UP_CLOSE_REGION):
                assert frame is raw and np.shares_memory(pixels, raw)
                x, y, w, h = region.rect
                assert pixels.shape == (h, w, 3)
                assert np.array_equal(pixels, raw[y:y+h, x:x+w])
                observed_regions.append(region.rect)
            yield pixels

    monkeypatch.setattr(popups, "trace_content_search", require_native_account_roi)
    title, close = popups._read_account_level_up(raw, templates)
    assert observed_regions and observed_regions[0] == popups._ACCOUNT_LEVEL_UP_TITLE_REGION
    if archive != LEVEL:
        assert not title and close is None
        assert popup_guard.inspect_original(raw).status == "not_covered"
    else:
        # Frozen independent native observations on both endpoints.
        assert title and close is not None
        assert close.center == (965, 718)
        assert close.score == pytest.approx(1.0, abs=1e-6, rel=0)
        assert popups._ACCOUNT_LEVEL_UP_CLOSE_REGION in observed_regions
        assert popup_guard.inspect_original(raw) == popups.OriginalPopupEvidence("confirmed", "account_level_up")


def test_account_level_original_title_without_close_still_blocks(guard):
    popup_guard, _profile = guard
    raw = _read(LEVEL)
    templates = popup_guard.account_level_up_templates
    assert templates is not None
    raw[648:798, 860:1160] = 0
    assert popups.find_account_level_up_close(raw, templates) is None
    assert popup_guard.inspect_original(raw) == popups.OriginalPopupEvidence(
        "unsafe", "account_level_up", "close-not-confirmed",
    )
