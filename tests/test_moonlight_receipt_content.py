"""Archived fixtures separate a route receipt from the shared close affordance."""

from pathlib import Path

import pytest

from auto_game_unified import main
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7.evidence.moonlight_receipt_content import moonlight_viewing_receipt_content
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.games.epic7.moonlight_theater import MoonlightStateMachine, build_moonlight_templates
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games/epic7/templates"
FIXTURES = ROOT / "tests/fixtures"


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_original_receipt_does_not_inherit_generic_close(backend, monkeypatch):
    root = resolve_template_dir(TEMPLATES, backend)
    spec = get_mode("moonlight_theater")
    guard = main.build_route_popup_guard(spec, {}, root, allow_battle_start_confirm=False)
    machine = MoonlightStateMachine(build_moonlight_templates(root / "moonlight_theater"))
    archives = (
        ("epic7_moonlight_theater/reward_popup.png", True),
        ("epic7_global/unregistered_click_close_live_20261122.png", False),
        ("epic7_global/unregistered_click_close_with_arrow_live_20261122.png", False),
        ("epic7_global/unregistered_click_close_with_arrow_second_live_20261122.png", False),
    )

    def no_canvas(*_args):
        pytest.fail("Receipt identification must not reconstruct the full compatibility canvas")

    monkeypatch.setattr(frame_geometry, "embed_render_frame", no_canvas)
    with matching_backend(backend):
        for name, viewing_receipt in archives:
            frame = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)[:1132, :1982]
            raw = frame_geometry.render_view(frame).copy()
            local_close = machine._locate(frame, "reward_popup_close")
            generic_point, classification, *_ = guard._find_popup(frame, allow_unknown_popup=True)
            assert local_close is not None and generic_point is not None
            assert classification == "unknown_popup"
            assert guard._find_popup(frame, allow_unknown_popup=False)[0] is None
            if viewing_receipt:
                # Receipt and generic closure are not interchangeable actions.
                assert local_close.center[1] < generic_point.center[1]
            assert moonlight_viewing_receipt_content(raw) is viewing_receipt
