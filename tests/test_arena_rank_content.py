"""Replay actual promotions, awards and neighbouring original pages on both endpoints."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from auto_game_unified.tests import legacy_frame_archive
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
    (None, "epic7_arena/weekly_reward_claimed_live_20261117.png", None),
    (None, "epic7_navigation/lobby_bright_illustration_live_20261215.png", None),
)


def _capture(name):
    screen = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
    if screen.shape == (1132, 1982, 3):
        # 共享全局、导航夹具将在各自阶段迁移；这些截图的额外边缘已核实为全零。
        assert not np.any(screen[:52]) and not np.any(screen[:, 1920:])
        screen = screen[52:1132, :1920].copy()
    frame_geometry.require_render_frame(screen)
    return screen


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

    raw = _capture(name)
    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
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
        reward = _reward(raw, profile == "pc", content_render=raw)
        if kind == "reward" and profile == recorded_profile:
            assert reward is not None and frame_geometry.to_render_point(reward.center) is not None
        elif kind != "reward":
            assert reward is None


def test_pc_reward_known_title_without_close_stops_in_both_sources():
    raw = _capture("epic7_global/arena_rank_reward_pc_live_20261106.png").copy()
    x, y, w, h = (860, 743, 280, 110)
    raw[y:y + h, x:x + w] = 0
    with matching_backend("pc"):
        with pytest.raises(global_popups.SharedNoticeCloseUnconfirmed):
            _reward(raw, True, content_render=raw)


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
