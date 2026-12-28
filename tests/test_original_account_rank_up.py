"""Original-frame account Rank overlay, distinct from arena and level notices."""
from pathlib import Path

import numpy as np
import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "global"
RANK_UP = "epic7_global/account_rank_up_pc_live_20261102.png"


def _screen(name):
    with Image.open(FIXTURES / name) as image:
        frame = np.array(image.convert("RGB"))
    frame_geometry.require_render_frame(frame)
    return frame


@pytest.fixture(params=["pc", "emulator"])
def guard(request):
    root = resolve_template_dir(TEMPLATES, request.param)
    with matching_backend(request.param):
        yield popups.Epic7GlobalPopupGuard(
            popups.load_network_reconnect_templates(root),
            account_rank_up_templates=popups.load_account_rank_up_templates(root),
        ), request.param


@pytest.mark.parametrize(("name", "expected"), [
    (RANK_UP, "account_rank_up"),
    ("epic7_global/account_level_up_emulator_live_20261122.png", None),
    ("epic7_global/arena_rank_reward_pc_live_20261106.png", None),
    ("epic7_navigation/lobby_bright_illustration_live_20261215.png", None),
    ("epic7_navigation/battle_menu_season_tab_glow_live_20261210.png", None),
])
def test_original_account_rank_keeps_frozen_title_and_close_evidence(guard, name, expected):
    guard, profile = guard
    if name == RANK_UP and profile == "emulator":
        expected = None  # The recorded PC title needs its existing PC matcher fallback.
    raw = _screen(name)
    match, identified, _, _, _ = guard._find_popup(raw, allow_battle_start=False)
    evidence = guard.inspect_original(raw)
    assert evidence.name == identified == expected
    assert evidence.status == ("confirmed" if expected else "not_covered")
    title, candidate = popups._read_account_rank_up(raw, guard.account_rank_up_templates)
    assert title is (expected is not None)
    assert candidate == match
    if expected:
        assert candidate.center == (950, 1037)
        assert candidate.score == pytest.approx(0.9606364965438843, abs=1e-6)
    assert not hasattr(evidence, "action") and not hasattr(evidence, "center")


def test_account_rank_title_requires_close_and_vetoes_original(guard, monkeypatch):
    guard, profile = guard
    raw = _screen(RANK_UP)
    templates = guard.account_rank_up_templates
    assert templates is not None
    locate = popups._PopupRegionReader.locate

    def without_close(self, template, threshold, region):
        if template is templates.close:
            return None
        return locate(self, template, threshold, region)

    monkeypatch.setattr(popups._PopupRegionReader, "locate", without_close)
    assert popups.find_account_rank_up_close(raw, templates) is None
    expected = (
        popups.OriginalPopupEvidence("unsafe", "account_rank_up", "close-not-confirmed")
        if profile == "pc"
        else popups.OriginalPopupEvidence("not_covered", reason="unverified-foreground")
    )
    assert guard.inspect_original(raw) == expected
