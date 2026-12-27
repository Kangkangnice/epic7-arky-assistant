"""#171 read-only parity and veto evidence; no Runtime or device input."""
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from auto_game_unified.tests.fixture_images import ARCHIVED_BATTLE_CONTROLS
from auto_game_unified.core import frame_geometry as geometry
from auto_game_unified.core.matcher import locate_with_fallback
from auto_game_unified.games.epic7 import arena, battle_controls, story, tower
from auto_game_unified.games.epic7.evidence.story import battle_auto_glyph

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games/epic7/templates"
AUTO_OFF = battle_auto_glyph("auto_off", "auto_off.png")

STORY_DARK = "epic7_story/battle_manual_skill_variant_live_20260815"
TOWER_DARK = "epic7_tower/battle_manual_auto_icon_dead_zone"
ARENA_VICTORY = "epic7_arena/result_victory_pc_live_20261101"
TOWER_FAILED = "epic7_tower/battle_failed"


def _read_archive(relative):
    with Image.open(ROOT / "tests/fixtures" / f"{relative}.png") as image:
        frame = np.array(image.convert("RGB"))
    if frame.shape != (1080, 1920, 3):
        assert not frame[:geometry.LEGACY_TOP].any()
        assert not frame[:, geometry.RENDER_SIZE[0]:].any()
    return frame


@pytest.fixture(scope="module")
def routes():
    return {
        "story": story.StoryStateMachine(story.build_story_templates(TEMPLATES / "story")),
        "tower": tower.TowerStateMachine(tower.build_tower_templates(TEMPLATES / "tower"), initial_state=tower.TowerState.BATTLE),
        "arena": arena.ArenaStateMachine(arena.build_templates(TEMPLATES)),
    }


def _local_auto_off(machine, frame):
    """Compare visible raw pixels and hit centers to an independent archived decision."""
    render = frame if frame.shape == (1080, 1920, 3) else geometry.render_view(frame)
    patch = geometry.read_content_roi(render, geometry.ContentSearchRegion((1550, 0, 300, 148)))
    assert patch is not None
    x, y, width, height = 1550, 0, 300, 148
    assert patch.origin == (1550, 0) and np.shares_memory(patch.pixels, render)
    np.testing.assert_array_equal(patch.pixels, render[y : y + height, x : x + width])
    result = locate_with_fallback(
        "auto_off", patch.pixels, battle_controls.visible_auto_glyph(machine.templates.auto_off),
        machine._THRESHOLDS["auto_off"], region=(0, 0, width, height),
        reference_size=(width, height), mode=AUTO_OFF.match_mode,
    )
    native = isinstance(machine, tower.TowerStateMachine)
    legacy = machine._locate(render if native else frame, "auto_off")
    assert (legacy is None) == (result is None)
    if result is not None:
        assert legacy is not None
        assert (result.center[0] + x, result.center[1] + y + (0 if native else 52)) == legacy.center
        assert result.score >= machine._THRESHOLDS["auto_off"]
        assert result.score == pytest.approx(legacy.score, abs=0.002)
    return result


def _paste_region(destination, source, region):
    x, y, width, height = region
    destination[y : y + height, x : x + width] = source[y : y + height, x : x + width]


@pytest.mark.parametrize(("route", "archive"), (("story", STORY_DARK), ("tower", TOWER_DARK)))
def test_dark_manual_controls_have_independent_auto_off_glyph(routes, route, archive):
    frame = _read_archive(archive)
    if route == "story":
        assert battle_controls.observe_battle_controls(frame) is battle_controls.BattleControls.MANUAL_CONTROLS
    render = frame if frame.shape == (1080, 1920, 3) else geometry.render_view(frame)
    assert battle_controls.observe_battle_controls_content(render) is battle_controls.BattleControls.TRANSITION
    assert _local_auto_off(routes[route], frame) is not None


def test_victory_with_synthetic_dark_rings_keeps_victory_and_lacks_auto_off(routes):
    frame = _read_archive(ARENA_VICTORY)
    victory = routes["arena"]._locate(frame, "result_victory")
    assert victory is not None
    _paste_region(frame, _read_archive(STORY_DARK), ARCHIVED_BATTLE_CONTROLS)
    assert battle_controls.observe_battle_controls(frame) is battle_controls.BattleControls.MANUAL_CONTROLS
    assert _local_auto_off(routes["story"], frame) is None
    assert _local_auto_off(routes["tower"], frame) is None
    assert routes["arena"]._locate(frame, "result_victory") == victory


def test_failed_with_both_synthetic_manual_markers_keeps_failure_evidence(routes):
    frame = _read_archive(TOWER_FAILED)
    machine = routes["tower"]
    failed = machine._locate(frame, "battle_failed")
    assert failed is not None
    assert _local_auto_off(machine, frame) is None

    donor = _read_archive(TOWER_DARK)
    _paste_region(frame, donor, (1400, 888, 520, 192))
    _paste_region(frame, donor, (1550, 0, 300, 148))
    assert machine.observe_battle_content(frame) is tower.TowerContentBattleEvidence.FAILED
    assert _local_auto_off(machine, frame) is not None
    assert machine._locate(frame, "battle_failed") == failed

    # Real existing read-only business observation keeps failure evidence despite
    # the contradictory manual layout and glyph. Do not infer authorization
    # just because there is a candidate auto point in this observation.
    assert machine.observe_battle(frame, None).result_visible
