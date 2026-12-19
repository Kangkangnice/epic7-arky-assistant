"""Replay archived promotion, award and neighbouring pages on both frame paths."""

from pathlib import Path

import cv2
import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import load_template, matching_backend
from auto_game_unified.games.epic7 import arena, global_popups
from auto_game_unified.tests.fixture_images import read_rgb_fixture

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
    (None, "epic7_navigation/arena_list.png", None),
    (None, "epic7_navigation/lobby_bright_illustration_live_20261215.png", None),
)


def _capture(name):
    screen = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    return screen, frame_geometry.render_view(screen).copy()


def _promotion(screen, shared_only, **kwargs):
    arrow = load_template(str(TEMPLATES / "global" / "arena_rank_promotion_arrow.png"))
    confirm = load_template(str(TEMPLATES / "rank_confirm.png"))
    return arena.find_rank_promotion_confirm(screen, arrow, confirm, shared_only=shared_only, **kwargs)


def _reward(screen, shared_only, **kwargs):
    pair = global_popups.load_arena_rank_reward_templates(TEMPLATES / "navigation")
    return global_popups.find_arena_rank_reward_close(
        screen, pair.title, pair.close, shared_only=shared_only, **kwargs,
    )


@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize(("kind", "name", "recorded_profile"), CASES)
def test_rank_detectors_replay_same_archived_pixels(profile, kind, name, recorded_profile, monkeypatch):
    def forbid_canvas(*_args):
        pytest.fail("original frame branch must not allocate the reference canvas")

    screen, raw = _capture(name)
    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    with matching_backend(profile):
        # Award must remain before promotion: the non-shared promotion detector
        # may see the underlying confirmation beneath this exact dialog.
        for key, locate in (("reward", _reward), ("promotion", _promotion)):
            reference = locate(screen, profile == "pc")
            candidate = locate(raw, profile == "pc", content_render=raw)
            assert candidate == reference
            if kind == key and profile == recorded_profile:
                assert candidate is not None
                assert frame_geometry.to_render_point(candidate.center) is not None
            elif kind != key and not (key == "promotion" and kind == "reward" and profile == "emulator"):
                assert candidate is None


def test_pc_reward_known_title_without_close_stops_in_both_sources():
    screen, raw = _capture("epic7_global/arena_rank_reward_pc_live_20261106.png")
    region = global_popups._ARENA_RANK_REWARD_CLOSE_REGION
    x, y, w, h = region
    screen[y:y + h, x:x + w] = 0
    x, y, w, h = frame_geometry.clip_legacy_region_to_render(region)
    raw[y:y + h, x:x + w] = 0
    with matching_backend("pc"):
        with pytest.raises(global_popups.SharedNoticeCloseUnconfirmed):
            _reward(screen, True)
        with pytest.raises(global_popups.SharedNoticeCloseUnconfirmed):
            _reward(raw, True, content_render=raw)


def test_pc_promotion_rejects_grayed_out_button_in_both_sources():
    screen, _ = _capture("epic7_arena/rank_promotion_pc_live_20261103.png")
    with matching_backend("pc"):
        assert _promotion(screen, True) is not None
        area = screen[990:1095, 795:1180]
        area[:] = cv2.cvtColor(cv2.cvtColor(area, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
        raw = frame_geometry.render_view(screen).copy()
        assert _promotion(screen, True) is None
        assert _promotion(raw, True, content_render=raw) is None
