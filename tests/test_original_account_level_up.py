"""Original-frame veto for the account-level small modal, without input."""
from pathlib import Path

import numpy as np
import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
LEVEL = "epic7_global/account_level_up_emulator_live_20261122.png"


def _read(name):
    return read_rgb_fixture(ROOT / "tests" / "fixtures" / name, crop_to_reference=False)


def _forbidden(*_args, **_kwargs):
    pytest.fail("account level inspection must not reconstruct old padding")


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
def test_account_level_original_evidence_matches_legacy(guard, archive, monkeypatch):
    popup_guard, profile = guard
    full = _read(archive)
    raw = frame_geometry.render_view(full).copy()
    templates = popup_guard.account_level_up_templates
    assert templates is not None
    legacy = popups.find_account_level_up_close(full, templates)
    if archive == LEVEL and profile == "emulator":
        assert legacy is not None
    if archive != LEVEL:
        assert legacy is None

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", _forbidden)
    original_roi = frame_geometry.render_roi_for_legacy_region

    def require_unpadded_account_roi(frame, region, **kwargs):
        roi = original_roi(frame, region, **kwargs)
        if region in (popups._ACCOUNT_LEVEL_UP_TITLE_REGION, popups._ACCOUNT_LEVEL_UP_CLOSE_REGION):
            assert roi is not None and np.shares_memory(roi.pixels, frame)
        return roi

    monkeypatch.setattr(frame_geometry, "render_roi_for_legacy_region", require_unpadded_account_roi)
    title, close = popups._read_account_level_up(raw, templates, content_render=raw)
    assert title is (legacy is not None)
    if legacy is None:
        assert close is None
        assert popup_guard.inspect_original(raw).status == "not_covered"
    else:
        assert close is not None and close.center == legacy.center
        assert close.score == pytest.approx(legacy.score, abs=1e-6, rel=0)
        assert popup_guard.inspect_original(raw) == popups.OriginalPopupEvidence("confirmed", "account_level_up")


def test_account_level_original_title_without_close_still_blocks(guard):
    popup_guard, _profile = guard
    full = _read(LEVEL)
    templates = popup_guard.account_level_up_templates
    assert templates is not None
    full[700:850, 860:1160] = 0
    raw = frame_geometry.render_view(full).copy()
    assert popups.find_account_level_up_close(full, templates) is None
    assert popup_guard.inspect_original(raw) == popups.OriginalPopupEvidence(
        "unsafe", "account_level_up", "close-not-confirmed",
    )
