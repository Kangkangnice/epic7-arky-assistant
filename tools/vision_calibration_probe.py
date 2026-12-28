"""Independent real-lobby calibration and leave-one-anchor-out experiments.

Frames are historical, not a fresh live session. Negative and unknown results
are reported, never made into pass by substituting a synthetic profile.
"""
import argparse
from dataclasses import asdict
from time import perf_counter
import json
from pathlib import Path

from auto_game_unified.core import frame_geometry, matcher
from auto_game_unified.core.vision_session import Anchor, VisionSession, VisualKind, calibrate
from auto_game_unified.games.epic7.vision_calibration import LobbyCalibration

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
CASES = (
    ("epic7_navigation/lobby.png", True),
    ("epic7_achievement_pc/lobby_pc_live_20261108.png", True),
    # Existing navigation tests independently identify these foregrounds.
    ("epic7_navigation/lobby_animated_updated.png", True),
    ("epic7_navigation/lobby_dark_portrait_live_20261121.png", True),
    ("epic7_navigation/lobby_menu_items_missing_20261121.png", True),
    ("epic7_navigation/lobby_spectator_live_20261122.png", False),
    ("epic7_navigation/story_stage.png", False),
    ("epic7_navigation/arena_mode.png", False),
    ("epic7_navigation/quick_menu_over_lobby.png", False),
    ("epic7_achievement_pc/quick_menu_pc_live_20261108.png", False),
    ("epic7_arena/weekly_reward_claimed_live_20261117.png", False),
    ("epic7_hero/reward_popup.png", False),
)


HUD_SOURCE = "epic7_story/battle_auto_off_live_20260809.png"
INDEPENDENT_HUD_SOURCE = "epic7_story/battle_manual_skill_variant_live_20260815.png"


def hud_transfer(source: str = HUD_SOURCE) -> list[dict]:
    """Calibrate on speed and chat, then locate pause on historical PC frames.

    All patches come from one emulator frame. The third patch and its search
    region never participate in calibration. No image is written to disk.
    """
    reference = matcher.load_template(str(FIXTURES / source))
    size = frame_geometry.RENDER_SIZE

    cases = {
        "battle_after_skip": "epic7_battle_hud_pc/battle_after_skip.png",
        "battle_scaled_ui": "epic7_battle_hud_pc/battle_scaled_ui.png",
        "battle_dark_effect": "epic7_battle_hud_pc/battle_dark_effect.png",
        "non_battle": "epic7_achievement_pc/lobby_pc_live_20261108.png",
    }

    def unresolved(case, path, reason):
        return {"case": case, "source": source, "target": path,
                "profile": None, "candidate": None, "rejection": reason, "attempts": []}

    try:
        frame_geometry.require_render_frame(reference)
    except ValueError:
        return [unresolved(case, path, "invalid_original_source") for case, path in cases.items()]

    def glyph(crop, region):
        x, y, w, h = crop
        return Anchor(reference[y:y + h, x:x + w], region, 0.90, size, matcher.MATCH_MODE_WHITE_MASK)

    speed = glyph((1576, 23, 55, 55), (1540, 3, 105, 100))
    chat = glyph((1753, 20, 58, 57), (1715, 3, 104, 100))
    pause = glyph((1841, 20, 45, 58), (1819, 3, 90, 100))
    rows = []
    for case, path in cases.items():
        frame = matcher.load_template(str(FIXTURES / path))
        try:
            frame_geometry.require_render_frame(frame)
        except ValueError:
            rows.append(unresolved(case, path, "invalid_original_target"))
            continue
        profile = calibrate(frame, (speed, chat))
        row = {"case": case, "source": source, "target": path,
               "profile": None if profile is None else asdict(profile), "candidate": None,
               "rejection": "uncalibrated", "attempts": []}
        if profile is not None:
            session = VisionSession(profile, frozenset({VisualKind.WHITE_GLYPH}))
            observation = session.observe(frame, pause, VisualKind.WHITE_GLYPH)
            row.update(rejection=observation.rejection,
                       attempts=[asdict(attempt) for attempt in observation.attempts],
                       candidate=None if observation.candidate is None else asdict(observation.candidate))
        rows.append(row)
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    reports = []
    incomplete = False
    detector = LobbyCalibration.load(ROOT / "games" / "epic7" / "templates")
    for relative, expected in CASES:
        screen = matcher.load_template(str(FIXTURES / relative))
        try:
            frame_geometry.require_render_frame(screen)
        except ValueError:
            incomplete = True
            row = {"calibration_frame": relative, "is_lobby": expected,
                   "gated_profile": None, "visual_only_profile": None,
                   "rejection": "invalid_original_frame"}
            reports.append(row)
            print(json.dumps(row, ensure_ascii=True))
            continue
        # True here is independent fixture page annotation. On negatives also
        # probe the visual gate alone to expose any unsafe calibration.
        start = perf_counter()
        profile = detector.measure(screen, foreground_is_lobby=expected)
        elapsed_ms = (perf_counter() - start) * 1000
        ungated = detector.measure(screen, foreground_is_lobby=True)
        rows = []
        for story in (detector.story, detector.story_white):
            for secondary in (detector.arena, detector.battle):
                pair = calibrate(screen, (story, secondary))
                if pair is None:
                    continue
                observed = VisionSession(pair, frozenset({VisualKind.ICON})).observe(
                    screen, detector.menu, VisualKind.ICON,
                )
                rows.append({"profile": asdict(pair), "unseen_menu": asdict(observed)})
        anchor_scores = {}
        for name in ("story", "story_white", "arena", "battle", "menu"):
            anchor = getattr(detector, name)
            anchor_scores[name] = [
                {"scale": scale, **asdict(matcher.scan_unique_template(
                    screen, anchor.template, anchor.threshold, anchor.region,
                    anchor.reference_size, mode=anchor.mode, template_scale=scale,
                ))}
                for scale in (1.0, *matcher.SCALE_FALLBACK_STEPS)
            ]
        # Independent two-anchor experiment: the third control is a holdout,
        # not another vote. This is intentionally separate from the stricter
        # three-anchor result; a successful pair cannot authorize production.
        pair = calibrate(screen, (detector.story_white, detector.menu))
        holdout = {}
        if pair is not None:
            session = VisionSession(pair, frozenset({VisualKind.ICON}))
            for name in ("arena", "battle"):
                anchor = getattr(detector, name)
                holdout[name] = asdict(session.observe(screen, anchor, VisualKind.ICON))
        row = {
            "anchor_scores": anchor_scores,
            "pair_experiment": None if pair is None else asdict(pair),
            "pair_holdout": holdout,
            "strict_calibration_elapsed_ms": elapsed_ms,
            "calibration_frame": relative, "is_lobby": expected,
            "gated_profile": None if profile is None else asdict(profile),
            "visual_only_profile": None if ungated is None else asdict(ungated),
            "holdout_anchor_observations": rows,
        }
        reports.append(row)
        print(json.dumps(row, ensure_ascii=True))
    hud_rows = hud_transfer()
    independent_hud = hud_transfer(INDEPENDENT_HUD_SOURCE)
    incomplete |= any(row["rejection"] in {"invalid_original_source", "invalid_original_target"}
                      for row in (*hud_rows, *independent_hud))
    print(json.dumps({"hud_transfer": hud_rows, "independent_hud_transfer": independent_hud}, ensure_ascii=True))
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps({"schema": 1, "scope": "historical frame experiments; no production approval", "frames": reports, "hud_transfer": hud_rows, "independent_hud_transfer": independent_hud}, indent=2), encoding="utf-8")
    return 2 if incomplete else 0


if __name__ == "__main__":
    raise SystemExit(main())
