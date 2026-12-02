"""Independent real-lobby calibration and leave-one-anchor-out experiments.

Frames are historical, not a fresh live session. Negative and unknown results
are reported, never made into pass by substituting a synthetic profile.
"""
from dataclasses import asdict
import json
from pathlib import Path

from auto_game_unified.core import matcher
from auto_game_unified.core.vision_session import VisionSession, VisualKind, calibrate
from auto_game_unified.games.epic7.vision_calibration import LobbyCalibration

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
CASES = (
    ("epic7_navigation/lobby.png", True),
    ("epic7_achievement_pc/lobby_pc_live_20261108.png", True),
    ("epic7_navigation/quick_menu_over_lobby.png", False),
    ("epic7_achievement_pc/quick_menu_pc_live_20261108.png", False),
    ("epic7_arena/list.png", False),
    ("epic7_hero/reward_popup.png", False),
)


def main():
    detector = LobbyCalibration.load(ROOT / "games" / "epic7" / "templates")
    for relative, expected in CASES:
        screen = matcher.load_template(str(FIXTURES / relative))[:1132, :1982]
        # True here is independent fixture page annotation. On negatives also
        # probe the visual gate alone to expose any unsafe calibration.
        profile = detector.measure(screen, foreground_is_lobby=expected)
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
        print(json.dumps({
            "anchor_scores": anchor_scores,
            "calibration_frame": relative, "is_lobby": expected,
            "gated_profile": None if profile is None else asdict(profile),
            "visual_only_profile": None if ungated is None else asdict(ungated),
            "holdout_anchor_observations": rows,
        }, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
