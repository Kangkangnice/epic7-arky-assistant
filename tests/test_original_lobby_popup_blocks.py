"""Read-only original-frame lobby blockers on actual archived captures."""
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
CASES = (
    ("epic7_global/intimacy_level_up_live_20260815.png", "intimacy"),
    ("epic7_global/intimacy_level_up_short_live_20261216.png", "intimacy"),
    ("epic7_global/tutorial_skip_pc_live_20261106.png", "tutorial_skip"),
    ("epic7_global/tutorial_skip_emulator_live_20261122.png", "tutorial_skip"),
    ("epic7_global/arena_rank_reward_pc_live_20261106.png", None),
    ("epic7_navigation/lobby_bright_illustration_live_20261215.png", None),
    ("epic7_navigation/battle_menu_season_tab_glow_live_20261210.png", None),
)


def _screen(name):
    return read_rgb_fixture(FIXTURES / name, crop_to_reference=False)


@pytest.fixture(params=["pc", "emulator"])
def guard(request):
    root = resolve_template_dir(TEMPLATES, request.param)
    with matching_backend(request.param):
        yield popups.Epic7GlobalPopupGuard(
            popups.load_network_reconnect_templates(root),
            intimacy_templates=popups.load_intimacy_level_up_templates(root),
            tutorial_skip_templates=popups.load_tutorial_skip_templates(root),
        )


@pytest.mark.parametrize(("name", "expected"), CASES)
def test_inspector_confirms_actual_blocker_but_never_authorizes_input(guard, name, expected, monkeypatch):
    legacy = _screen(name)
    raw = frame_geometry.render_view(legacy).copy()

    def forbidden(*_args, **_kwargs):
        pytest.fail("the foreground evidence must not embed a full legacy frame")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbidden)
    match, legacy_name, _, _, _ = guard._find_popup(
        legacy, allow_battle_start=False, allow_unknown_popup=False,
    )
    evidence = guard.inspect_original(raw)
    assert evidence.name == legacy_name == expected
    assert evidence.status == ("confirmed" if expected else "not_covered")
    assert not hasattr(evidence, "action") and not hasattr(evidence, "center")
    if expected == "intimacy":
        assert popups.find_intimacy_level_up_dismiss(raw, guard.intimacy_templates, content_render=raw) == match


def test_tutorial_title_without_close_is_blocking_not_a_click(guard, monkeypatch):
    legacy = _screen(CASES[2][0])
    raw = frame_geometry.render_view(legacy).copy()
    templates = guard.tutorial_skip_templates
    assert templates is not None
    template_until_probe = popups._PopupRegionReader.template

    def without_close(self, template, threshold, region):
        if template is templates.confirm:
            return None
        return template_until_probe(self, template, threshold, region)

    monkeypatch.setattr(popups._PopupRegionReader, "template", without_close)
    assert popups.find_tutorial_skip_point(legacy, templates) is None
    assert guard.inspect_original(raw) == popups.OriginalPopupEvidence(
        "unsafe", "tutorial_skip", "close-not-confirmed",
    )
