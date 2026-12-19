"""Original-frame account Rank overlay, distinct from arena and level notices."""
from pathlib import Path

import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "global"
RANK_UP = "epic7_global/account_rank_up_pc_live_20261102.png"


def _screen(name):
    return read_rgb_fixture(FIXTURES / name, crop_to_reference=False)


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
def test_original_account_rank_keeps_legacy_title_and_close_evidence(guard, name, expected, monkeypatch):
    guard, profile = guard
    if name == RANK_UP and profile == "emulator":
        expected = None  # The archived PC title needs its existing PC matcher fallback.
    legacy = _screen(name)
    raw = frame_geometry.render_view(legacy).copy()

    def forbid_canvas(*_args, **_kwargs):
        pytest.fail("account Rank evidence must not embed a full old canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    match, old, _, _, _ = guard._find_popup(legacy, allow_battle_start=False, allow_unknown_popup=False)
    evidence = guard.inspect_original(raw)
    assert evidence.name == old == expected
    assert evidence.status == ("confirmed" if expected else "not_covered")
    title, candidate = popups._read_account_rank_up(raw, guard.account_rank_up_templates, content_render=raw)
    assert title is (expected is not None)
    assert candidate == match
    assert not hasattr(evidence, "action") and not hasattr(evidence, "center")


def test_account_rank_title_requires_close_for_legacy_and_vetoes_original(guard, monkeypatch):
    guard, profile = guard
    legacy = _screen(RANK_UP)
    raw = frame_geometry.render_view(legacy).copy()
    templates = guard.account_rank_up_templates
    assert templates is not None
    locate = popups._PopupRegionReader.locate

    def without_close(self, template, threshold, region):
        if template is templates.close:
            return None
        return locate(self, template, threshold, region)

    monkeypatch.setattr(popups._PopupRegionReader, "locate", without_close)
    assert popups.find_account_rank_up_close(legacy, templates) is None
    expected = (
        popups.OriginalPopupEvidence("unsafe", "account_rank_up", "close-not-confirmed")
        if profile == "pc"
        else popups.OriginalPopupEvidence("not_covered", reason="unverified-foreground")
    )
    assert guard.inspect_original(raw) == expected
