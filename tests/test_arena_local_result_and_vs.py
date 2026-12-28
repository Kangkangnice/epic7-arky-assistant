"""Local arena evidence and independent action contracts, never full-frame substitutes."""
import hashlib
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import MATCH_MODE_SMOOTH, Match, find_template, matching_backend
from auto_game_unified.games.epic7.arena import (
    ArenaOutcome, ArenaState, ArenaStateMachine, build_templates, detect_resume_point,
)
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
ARENA = ROOT / "tests" / "fixtures" / "epic7_arena"
LOCAL = ROOT / "tests" / "fixtures" / "epic7_arena_local"
TEMPLATES = ROOT / "games" / "epic7" / "templates"

# Source SHA-256 and crop rectangles are documented in LOCAL/README.md.
# The recorded RGB digests independently pin the exact unscaled source pixels.
ROI = {
    "victory_banner": ((140, 650), "638ef92dea591671e4bef249939e8daa32db998958eaada978001413328591d2"),
    "rating": ((120, 130), "b0e8fc92245c69726a4850b9893d57b3dd74f416dafa66caac6e2b08b756b5f3"),
    "confirm": ((202, 419), "bf441e67b715b5074748b73be046bcb95b1a9510f8a4c6f4b21ff49ca476febd"),
    "pc_vs_arrow": ((170, 280), "082c08855e642d887cb65ab948b51f4aeca2a13edc5aa202c3ee1b379db44376"),
    "pc_vs_confirm": ((202, 520), "e9112136709c803dbce85531680cb57e4ed92bbee040ca983ccf8d9a02403c76"),
}


def _local(name):
    pixels = np.asarray(Image.open(LOCAL / f"{name}.png").convert("RGB"))
    shape, digest = ROI[name]
    assert pixels.shape == (*shape, 3)
    assert hashlib.sha256(pixels.tobytes()).hexdigest() == digest
    return pixels


def _frame(name):
    pixels = np.asarray(Image.open(ARENA / f"{name}.png").convert("RGB"))
    frame_geometry.require_render_frame(pixels)
    return pixels


def _result_anchor(machine, file, name):
    pixels = _local(file)
    local_size = (pixels.shape[1], pixels.shape[0])
    # Retain actual surrounding pixels, not a copy of the production template.
    # The local evidence is unscaled; its source offset is used only to check
    # the physical position of the matched control against the live ROI.
    origin = {"victory_banner": (650, 288), "rating": (900, 573), "confirm": (1500, 878)}[file]
    match = machine._locate_window(pixels, name, (0, 0, *local_size), local_size)
    assert match is not None
    assert match.score >= machine._THRESHOLDS[name]
    center = (origin[0] + match.center[0], origin[1] + match.center[1])
    x, y, width, height = machine._REGIONS[name]
    assert x <= center[0] < x + width and y <= center[1] < y + height
    return Match(center, match.score)


def test_real_emulator_result_local_controls_and_independent_decision():
    # Recognition reads actual local pixels. Only the action-dispatch test
    # doubles the resulting observations, on a separately authentic full frame.
    # It never constructs a victory frame from these crops.
    with matching_backend("emulator"):
        machine = ArenaStateMachine(build_templates(TEMPLATES), initial_state=ArenaState.RESULT)
        victory = _result_anchor(machine, "victory_banner", "result_victory")
        rating = _result_anchor(machine, "rating", "result_rating")
        confirm = _result_anchor(machine, "confirm", "confirm")
        assert victory.score >= 0.99
        assert rating.score >= 0.99
        assert confirm.score >= 0.99
        assert victory.center == (962, 367)
        assert rating.center == (958, 625)
        assert confirm.center == (1747, 993)

        frame = _frame("result_defeat_live_20260925")
        actual = machine._locate
        observed = {
            "result_victory": victory, "result_rating": rating, "confirm": confirm,
            "result_defeat": None,
        }

        def controlled_observation(screen, name):
            return observed[name] if name in observed else actual(screen, name)

        with patch.object(machine, "_locate", side_effect=controlled_observation):
            point = detect_resume_point(machine, frame)
            assert point is not None and point.state is ArenaState.RESULT
            assert machine.observe_outcome(frame) is ArenaOutcome.WIN
            action = machine.next_action(frame)
            assert action.name == "confirm-result"
            assert action.point == confirm.center
            assert action.frame_size == frame_geometry.RENDER_SIZE
            assert action.target_states == (ArenaState.CONFIRMING, ArenaState.LIST)

            # Independent rating-only fallback, not a synthetic defeated image.
            observed["result_victory"] = None
            assert machine.observe_outcome(frame) is ArenaOutcome.LOSE
            assert machine._result_match(frame, ArenaState.RESULT) is not None

            # Confirm alone cannot prove the arena-exclusive result page.
            observed["result_rating"] = None
            assert machine.observe_outcome(frame) is ArenaOutcome.UNKNOWN
            assert machine._result_match(frame, ArenaState.RESULT) is None
            assert detect_resume_point(machine, frame) is None


def _mask(pixels, lower, upper):
    return cv2.inRange(cv2.cvtColor(pixels, cv2.COLOR_RGB2HSV), lower, upper)


def _rank_anchor(pixels, template, lower, upper, threshold, *, smooth=False):
    size = (pixels.shape[1], pixels.shape[0])
    search = _mask(pixels, lower, upper)
    glyph = _mask(template, lower, upper)
    match = find_template(search, glyph, threshold, reference_size=size)
    if match is None and smooth:
        match = find_template(search, glyph, threshold, reference_size=size, mode=MATCH_MODE_SMOOTH)
    return match


def _green_strip_enabled(pixels, point):
    x, y = point
    strip = pixels[y + 17:y + 41, x - 45:x + 45]
    assert strip.shape == (24, 90, 3)
    green = _mask(strip, (35, 70, 100), (100, 255, 255))
    return cv2.countNonZero(green) / green.size >= 0.25


def test_real_pc_prebattle_vs_local_anchors_and_independent_dispatch():
    with matching_backend("pc"):
        machine = ArenaStateMachine(
            build_templates(resolve_template_dir(TEMPLATES, "pc")), initial_state=ArenaState.BATTLE,
        )
        arrow_pixels = _local("pc_vs_arrow")
        confirm_pixels = _local("pc_vs_confirm")
        threshold = machine._THRESHOLDS["rank_promotion_arrow"]
        assert threshold == 0.90
        arrow = _rank_anchor(
            arrow_pixels, machine.templates.rank_promotion_arrow, (35, 80, 70), (100, 255, 255), threshold,
        )
        confirm = _rank_anchor(
            confirm_pixels, machine.templates.rank_confirm, (0, 0, 140), (179, 110, 255), threshold,
            smooth=True,
        )
        assert arrow is not None and confirm is not None
        assert _green_strip_enabled(confirm_pixels, confirm.center)

        # Controlled negative variants are local, not fabricated full captures.
        assert _rank_anchor(
            np.zeros_like(arrow_pixels), machine.templates.rank_promotion_arrow,
            (35, 80, 70), (100, 255, 255), threshold,
        ) is None
        gray = cv2.cvtColor(cv2.cvtColor(confirm_pixels, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
        assert not _green_strip_enabled(gray, confirm.center)

        # The original PC window's full-frame geometry is not asserted.
        # Translate a local control observation into the production ROI purely
        # for this dispatch test, with a separate genuine game frame.
        x, y, _, _ = machine._REGIONS["rank_confirm"]
        local_match = Match((x + confirm.center[0], y + confirm.center[1]), min(arrow.score, confirm.score))
        frame = _frame("normal_battle_ready_live_20260826")
        with patch.object(machine, "_rank_promotion_match", return_value=local_match):
            observation = machine.observe_battle(frame, None)
            assert observation.allowed_action == ("confirm-vs", local_match.center)
            assert not observation.battle_visible
        with patch.object(machine, "_rank_promotion_match", return_value=None):
            observation = machine.observe_battle(frame, None)
            assert observation.allowed_action is None or observation.allowed_action[0] != "confirm-vs"
