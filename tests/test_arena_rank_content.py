"""Replay actual promotions, awards and neighbouring original pages on both endpoints."""

from pathlib import Path

import cv2
import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import load_template, matching_backend
from auto_game_unified.games.epic7 import arena, global_popups
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates"
CASES = (
    ("promotion", "epic7_arena/rank_promotion_master.png", "emulator"),
    ("promotion", "epic7_arena/rank_promotion_pc_live_20261103.png", "pc"),
    ("reward", "epic7_global/arena_rank_reward_live_20261020.png", "emulator"),
    ("reward", "epic7_global/arena_rank_reward_pc_live_20261106.png", "pc"),
    (None, "epic7_arena/free_refresh_confirm_pc_live_20261107.png", None),
    (None, "epic7_arena/gold_refresh_confirm_pc_live_20261206.png", None),
    (None, "epic7_arena/weekly_reward_claimed_live_20261117.png", None),
    (None, "epic7_navigation/lobby_bright_illustration_live_20261215.png", None),
)


def _capture(name):
    screen = cv2.imread(str(FIXTURES / name), cv2.IMREAD_COLOR)
    assert screen is not None
    screen = cv2.cvtColor(screen, cv2.COLOR_BGR2RGB)
    frame_geometry.require_render_frame(screen)
    return screen


def _promotion(screen, render_compensation, **kwargs):
    arrow = load_template(str(TEMPLATES / "global" / "arena_rank_promotion_arrow.png"))
    confirm = load_template(str(TEMPLATES / "rank_confirm.png"))
    return arena.find_rank_promotion_confirm(screen, arrow, confirm, render_compensation=render_compensation, **kwargs)


def _reward(screen, render_compensation, **kwargs):
    pair = global_popups.load_arena_rank_reward_templates(TEMPLATES / "navigation")
    return global_popups.find_arena_rank_reward_close(
        screen, pair.title, pair.close, render_compensation=render_compensation, **kwargs,
    )


@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize(("kind", "name", "recorded_profile"), CASES)
def test_rank_detectors_replay_same_archived_pixels(profile, kind, name, recorded_profile):
    raw = _capture(name)
    with matching_backend(profile):
        # Award must remain before promotion: the non-shared promotion detector
        # may see the underlying confirmation beneath this exact dialog.
        promotion = _promotion(raw, profile == "pc")
        expected = {
            ("emulator", "epic7_arena/rank_promotion_master.png"): 0.9999998211860657,
            ("pc", "epic7_arena/rank_promotion_master.png"): 0.9999998211860657,
            ("pc", "epic7_arena/rank_promotion_pc_live_20261103.png"): 0.957477331161499,
        }.get((profile, name))
        if expected is None:
            assert promotion is None
        else:
            assert promotion is not None and promotion.center == (961, 993)
            assert promotion.score == pytest.approx(expected, abs=1e-6)
        reward = _reward(raw, profile == "pc")
        if kind == "reward" and profile == recorded_profile:
            assert reward is not None and frame_geometry.is_content_point(reward.center)
        elif kind != "reward":
            assert reward is None


@pytest.mark.parametrize(("profile", "name"), [
    ("emulator", "arena_rank_reward_live_20261020.png"),
    ("pc", "arena_rank_reward_pc_live_20261106.png"),
])
def test_rank_reward_without_close_keeps_existing_recognition_profile(profile, name):
    raw = _capture("epic7_global/" + name).copy()
    x, y, w, h = (860, 743, 280, 110)
    raw[y:y + h, x:x + w] = 0
    with matching_backend(profile):
        if profile == "pc":
            with pytest.raises(global_popups.SharedNoticeCloseUnconfirmed):
                _reward(raw, True)
        else:
            assert _reward(raw, False) is None


def test_pc_promotion_rejects_grayed_out_button_in_both_sources():
    screen = _capture("epic7_arena/rank_promotion_pc_live_20261103.png").copy()
    with matching_backend("pc"):
        assert _promotion(screen, True) is not None
        area = screen[938:1043, 795:1180]
        area[:] = cv2.cvtColor(cv2.cvtColor(area, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
        assert _promotion(screen, True) is None
    for rect in ((850, 708, 280, 170), (700, 878, 520, 202)):
        x, y, w, h = rect
        no_anchor = _capture("epic7_arena/rank_promotion_pc_live_20261103.png").copy()
        no_anchor[y:y+h, x:x+w] = 0
        assert _promotion(no_anchor, True) is None


@pytest.mark.parametrize(("name", "method"), [
    ("rank_promotion_master.png", "_rank_promotion_match"),
    ("rank_promotion_pc_live_20261103.png", "_rank_promotion_match"),
    ("free_refresh_confirm_live_20260814.png", "free_refresh_confirm"),
    ("free_refresh_confirm_pc_live_20261107.png", "free_refresh_confirm"),
])
def test_confirmation_uses_native_rule_with_render_only_compensation(name, method):
    screen = _capture("epic7_arena/" + name)
    with matching_backend("pc"):
        pc = arena.ArenaStateMachine(arena.build_templates(resolve_template_dir(TEMPLATES, "pc")))
        match = getattr(pc, method)(screen)
        assert match is not None
    x, y = match.center
    strip = screen[y+17:y+41, x-45:x+45]
    strip[:] = cv2.cvtColor(cv2.cvtColor(strip, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
    with matching_backend("emulator"):
        native = arena.ArenaStateMachine(arena.build_templates(resolve_template_dir(TEMPLATES, "emulator")))
        expected = getattr(native, method)(screen)
    with matching_backend("pc"):
        actual = getattr(pc, method)(screen)
    if expected is not None:
        # A direct hit uses exactly the native rule on either backend.
        assert actual is not None and actual.center == expected.center
    else:
        # A render-only fallback must independently confirm the usable button.
        assert actual is None


@pytest.mark.parametrize("profile", ["emulator", "pc"])
def test_rank_supervisor_preserves_existing_profile_transition(profile):
    original = _capture("epic7_arena/rank_promotion_master.png")
    with matching_backend(profile):
        machine = arena.ArenaStateMachine(arena.build_templates(resolve_template_dir(TEMPLATES, profile)))
        observation = machine.observe_battle(original, None)
        if profile == "pc":
            assert observation.allowed_action == ("confirm-vs", (961, 993))
            assert not observation.battle_visible and not observation.result_visible
        else:
            assert observation.allowed_action is None or observation.allowed_action[0] != "confirm-vs"
