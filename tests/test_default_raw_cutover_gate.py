"""Guard the PC/emulator routes' original-frame contract in ordinary regression."""

from functools import wraps
from unittest.mock import Mock

import numpy as np
import pytest

from auto_game_unified import main
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.runtime import Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.desktop.catalog import ROUTES
from auto_game_unified.games.epic7 import battle_controls
from auto_game_unified.games.epic7.modes import MODE_SPECS
from auto_game_unified.games.epic7.community import attach_dual_channel
from auto_game_unified.tests.test_arena_raw_settlement_slice import replay_original_arena
from auto_game_unified.tests.test_community_original_channel import _replay_community_original
from auto_game_unified.tests.test_shared_pc_business_replay import (
    _frame,
    _replay_craft_original,
    _replay_blacksmith,
    _replay_expedition_battle_receipt,
    _replay_expedition_empty_posters,
    _replay_knights_donation,
    _replay_labyrinth_purchase,
    _replay_penguin_purchase,
    _replay_pet_adoption,
    _replay_repeat_battle,
    _replay_sanctuary,
    _replay_story_battle,
    _replay_tower_receipt,
    _replay_world_boss,
    test_shop_from_lobby_zero_paid_refresh_scans_same_archived_shelf_then_returns as _replay_shop,
)
from auto_game_unified.tests.test_shared_pc_remaining_routes import (
    test_moonlight_theater_default_free_ticket_watch_and_reward_receipt as _replay_moonlight,
)
from auto_game_unified.tests.test_shared_pc_daily_combo import (
    test_real_daily_combo_waits_for_lobby_before_next_route as _replay_combo,
)
from auto_game_unified.tests.test_side_activity_story_original import (
    replay_activity_manual_selector,
    replay_side_story_exhausted,
)
from auto_game_unified.tests.test_shared_pc_remaining_routes import replay_hero_synthesis
from auto_game_unified.tests.test_shared_pc_scenarios import _replay_achievement_business_completion


def _require_original_frame(monkeypatch, *, allow_portrait=False):
    allowed = {(1080, 1920, 3)}
    if allow_portrait:
        allowed.add((1920, 1080, 3))

    def guarded_read(read):
        @wraps(read)
        def validate_shape(runtime):
            received = read(runtime)
            assert received.dtype == np.uint8
            assert received.shape in allowed, f"{read.__name__} published unsupported frame {received.shape}"
            return received

        return validate_shape

    # Check both backend captures and the frame actually returned after guards.
    for name in ("capture_unguarded", "capture"):
        monkeypatch.setattr(Runtime, name, guarded_read(getattr(Runtime, name)))


@pytest.fixture(params=["pc", "emulator"])
def backend(request):
    return request.param


def _runtime(monkeypatch, tmp_path, backend, raw):
    window = Mock()
    window.capture_content.return_value = raw
    window.capture.side_effect = AssertionError("device returned a legacy backend capture")
    factory = "Epic7PcWindow" if backend == "pc" else "Epic7Window"
    monkeypatch.setattr(main, factory, lambda: window)
    monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main, "_make_stop_requested", lambda *_args: None)
    return main._build_runtime("sanctuary", dry_run=False, window_backend=backend), window


def test_default_landscape_publishes_unchanged_game_pixels(monkeypatch, tmp_path, backend):
    raw = _frame("epic7_sanctuary", "home").copy()
    _require_original_frame(monkeypatch)
    runtime, window = _runtime(monkeypatch, tmp_path, backend, raw)
    seen = []
    def remember(_runtime, frame):
        seen.append(frame)
        return frame, False

    runtime.set_capture_guard(remember)
    actual = runtime.capture()
    assert seen[0] is actual
    assert actual.shape == raw.shape
    np.testing.assert_array_equal(actual, raw)
    window.capture_content.assert_called_once_with()
    window.capture.assert_not_called()


@pytest.mark.parametrize(
    "replay", [_replay_sanctuary, _replay_world_boss, _replay_penguin_purchase],
    ids=["sanctuary", "worldboss", "penguin"],
)
def test_archived_route_completes_receipts_and_return_in_original_pixels(
    monkeypatch, tmp_path, backend, replay,
):
    _require_original_frame(monkeypatch)
    # Replay follows the real factory and route entry point, and checks the
    # observed inputs, route receipts and the actual return-to-lobby.
    replay(monkeypatch, tmp_path, backend)


def test_community_portrait_untouched_and_return_uses_plain_landscape(monkeypatch, tmp_path):
    portrait_pixels = np.zeros((1920, 1080, 3), dtype=np.uint8)
    portrait_pixels[1900, 110] = (175, 8, 30)
    raw = _frame("epic7_sanctuary", "lobby_entry").copy()
    _require_original_frame(monkeypatch, allow_portrait=True)
    runtime, window = _runtime(monkeypatch, tmp_path, "emulator", raw)
    portrait = Mock()
    portrait.capture.return_value = portrait_pixels
    portrait.is_portrait.return_value = True
    switch = attach_dual_channel(runtime, portrait)
    switch.expect("portrait")
    assert runtime.capture() is portrait_pixels
    runtime.click((110, 1900), "portrait-only")
    portrait.click.assert_called_once_with((110, 1900))
    window.capture_content.assert_not_called()
    window.click_content.assert_not_called()

    switch.expect("landscape")
    portrait.is_portrait.return_value = False
    landscape = runtime.capture()
    assert landscape.shape == raw.shape
    np.testing.assert_array_equal(landscape, raw)
    window.capture_content.assert_called_once_with()
    portrait.capture.assert_called_once_with()


def test_default_shop_drag_and_return_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    _replay_shop(monkeypatch, tmp_path, backend, start="lobby")


def test_default_craft_sells_and_returns_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    _replay_craft_original(monkeypatch, tmp_path, backend, "sell")


def test_default_daily_combo_in_original_pixels(monkeypatch, tmp_path, capfd, backend):
    _require_original_frame(monkeypatch)
    _replay_combo(monkeypatch, tmp_path, capfd, backend, False, "on")


def test_selectable_routes_have_original_frame_factories():
    # Registration is required but cannot replace running the real route.
    missing = sorted(
        route.mode for route in ROUTES if route.selectable
        and not callable(MODE_SPECS[route.mode].build_machine)
    )
    assert not missing, f"Selectable routes lack an original-frame machine: {', '.join(missing)}"


def test_default_pet_shop_drag_and_receipt_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    _replay_pet_adoption(monkeypatch, tmp_path, backend, buy_food=True)


def test_default_knights_donation_route_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    _replay_knights_donation(monkeypatch, tmp_path, backend)


def test_default_expedition_receipts_and_return_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    _replay_expedition_battle_receipt(monkeypatch, tmp_path, backend)


def test_default_expedition_from_activity_tab_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    _replay_expedition_empty_posters(monkeypatch, tmp_path, backend)


def test_default_labyrinth_purchase_scroll_and_return_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    _replay_labyrinth_purchase(monkeypatch, tmp_path, backend, receipt=True)


def test_default_repeat_battle_receipt_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    _replay_repeat_battle(monkeypatch, tmp_path, backend)


def test_default_blacksmith_sale_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    _replay_blacksmith(monkeypatch, tmp_path, backend, scenario="sale")


def test_default_story_battle_receipt_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    _replay_story_battle(monkeypatch, tmp_path, backend)


def test_default_activity_manual_selector_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    replay_activity_manual_selector(monkeypatch, tmp_path, backend)


def test_default_side_story_exhausted_closeout_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    replay_side_story_exhausted(monkeypatch, tmp_path, backend)


def test_default_hero_synthesis_receipt_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    replay_hero_synthesis(monkeypatch, tmp_path, backend, synthesize=True)


def test_default_community_runs_landscape_and_portrait_in_original_pixels(monkeypatch, tmp_path):
    _require_original_frame(monkeypatch, allow_portrait=True)
    _replay_community_original(monkeypatch, tmp_path)


def test_default_tower_card_receipt_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    _replay_tower_receipt(monkeypatch, tmp_path, backend)


def test_default_moonlight_theater_owned_receipt_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    _replay_moonlight(monkeypatch, tmp_path, backend)


@pytest.mark.parametrize("quick", [False, True])
def test_default_arena_battle_and_receipt_in_original_pixels(monkeypatch, tmp_path, backend, quick):
    _require_original_frame(monkeypatch)
    replay_original_arena(monkeypatch, tmp_path, backend, quick, "list", candidate_default=True)


def test_default_achievement_claim_and_exit_in_original_pixels(monkeypatch, tmp_path, backend):
    _require_original_frame(monkeypatch)
    _replay_achievement_business_completion(monkeypatch, tmp_path, backend, from_lobby=True)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_unsupported_capture_option_never_reaches_live_runtime(monkeypatch, backend):
    def no_device():
        pytest.fail("An obsolete capture option touched the live device")

    monkeypatch.setattr(main, "Epic7PcWindow" if backend == "pc" else "Epic7Window", no_device)
    with pytest.raises(TypeError, match="raw_landscape_capture"):
        main._build_runtime("sanctuary", False, window_backend=backend, raw_landscape_capture=False)


def test_game_runtime_does_not_import_archive_allocator():
    from pathlib import Path

    root = Path(main.__file__).parent
    assert not (root / "tools/legacy_frame_archive.py").exists()
    assert not (root / "tests/legacy_frame_archive.py").exists()
    for source in (root / "main.py", *root.joinpath("core").glob("*.py"),
                   *root.joinpath("desktop").glob("*.py"),
                   *root.joinpath("games", "epic7").rglob("*.py"),
                   root / "tools/battle_return_probe.py", root / "tools/lobby_battle_acceptance.py",
                   root / "tools/frame_geometry_check.py"):
        code = source.read_text(encoding="utf8")
        assert "legacy_frame_archive" not in code, source
        assert "embed_render_frame" not in code, source

def test_raw_battle_controls_cannot_enter_old_resize(monkeypatch):
    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    assert not hasattr(battle_controls, "_reference_frame")
    assert battle_controls.observe_battle_controls(raw) == battle_controls.BattleControls.TRANSITION
    assert not battle_controls.battle_scene_visible(raw)


@pytest.mark.parametrize("reader", ["story_skip", "artwork_wake_veto"])
def test_top_edge_readers_use_only_game_pixels(monkeypatch, reader):
    from auto_game_unified.games.epic7 import story, unknown_screen

    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    native_read = frame_geometry.read_content_roi

    def check_pixels(*args, **kwargs):
        roi = native_read(*args, **kwargs)
        assert np.shares_memory(roi.pixels, raw)
        return roi

    monkeypatch.setattr(frame_geometry, "read_content_roi", check_pixels)
    if reader == "story_skip":
        glyph = np.zeros((24, 30, 3), dtype=np.uint8)
        glyph[2:21, 6:18] = 250
        raw[:24, 1890:] = glyph
        match = story.find_story_skip_button(raw, glyph)
        assert match is not None and match.center == (1905, 12)
    else:
        raw[68:848, :140] = 255
        band = raw[:113, 1780:].reshape(-1, 3)
        # Only 113 × 140 visible pixels contribute to the 8%–85% wake veto.
        # Bright artwork alone cannot confirm battle controls.
        for count, expected in [(1265, False), (1266, True), (13447, True), (13448, False)]:
            band[:count] = 255
            raw[:113, 1780:] = band.reshape(113, 140, 3)
            assert unknown_screen._artwork_wake_veto(raw) is expected
            assert not battle_controls.battle_scene_visible(raw)


def test_runtime_rejects_points_outside_original_game(monkeypatch, tmp_path, backend):
    raw = _frame("epic7_sanctuary", "home").copy()
    _require_original_frame(monkeypatch)
    runtime, window = _runtime(monkeypatch, tmp_path, backend, raw)
    runtime.capture()
    with pytest.raises(SceneEvidenceUnconfirmed, match="游戏内容外"):
        runtime.click((1920, 842), "outside-game")
    with pytest.raises(SceneEvidenceUnconfirmed, match="游戏内容外"):
        runtime.swipe((750, 842), (760, 1080), 200, "outside-game")
    window.click_content.assert_not_called()
    window.swipe_content.assert_not_called()
