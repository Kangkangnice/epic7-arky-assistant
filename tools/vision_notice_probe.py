"""Read-only inspection of actual notification fixtures after PC overlay removal.

Prints independent title/close OCR and shared-label scores. No inputs, no new
template files, no assumed truth for unlabelled controls. Existing user resource
rules remain unchanged. This probe is exploratory, not release approval.
"""
from pathlib import Path
import json

from auto_game_unified.core import frame_geometry, matcher
from auto_game_unified.games.epic7 import global_popups as gp
from auto_game_unified.games.epic7.shared_text import find_exact_text

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates"
CASES = (
    ("gift_claim", "epic7_global/gift_claim_pc_live_20261102.png",
     gp._GIFT_CLAIM_TITLE_REGION, "领取支援物品", gp._GIFT_CLAIM_CLOSE_REGION),
    ("side_story_notice", "epic7_global/side_story_notice_pc_live_20261101.png",
     gp._SIDE_STORY_NOTICE_TITLE_REGION, "支线故事通知", gp._SIDE_STORY_NOTICE_CLOSE_REGION),
    ("reward_notice", "epic7_global/reward_notice_pc_live_20261101.png",
     gp._REWARD_NOTICE_TITLE_REGION, "获得奖励", gp._REWARD_NOTICE_CLOSE_REGION),
)
NEGATIVES = (
    "epic7_hero/reward_popup.png",
    "epic7_arena/weekly_reward_claimed_live_20261117.png",
    "epic7_world_boss/gift_support_popup.png",
    "epic7_world_boss/level_reward.png",
    "epic7_world_boss/worldboss_support_reward_live_20261019.png",
)


def _match_dict(match):
    if match is None:
        return None
    return {"center": match.center, "score": match.score, "scale": match.scale}


def main() -> int:
    template_paths = (
        "navigation/worldboss_support_reward_close.png",
        "navigation/gift_support_close.png",
        "navigation/arena_rank_reward_close.png",
        "hero/transmit_reward_close.png",
    )
    templates = {
        path: matcher.load_template(str(TEMPLATES / path)) for path in template_paths
    }
    incomplete = False
    for truth, name in [(c[0], c[1]) for c in CASES] + [("other", n) for n in NEGATIVES]:
        screen = matcher.load_template(str(FIXTURES / name))
        try:
            frame_geometry.require_render_frame(screen)
        except ValueError:
            incomplete = True
            print(json.dumps({"fixture": name, "truth": truth,
                              "rejection": "invalid_original_frame"}, ensure_ascii=True))
            continue
        for key, _, title_region, title_text, close_region in CASES:
            title = find_exact_text(screen, title_region, title_text, gp._REFERENCE_SIZE)
            close = find_exact_text(screen, close_region, "点击关闭", gp._REFERENCE_SIZE)
            hits = []
            for path, template in templates.items():
                for mode in (matcher.MATCH_MODE_RAW, matcher.MATCH_MODE_SMOOTH):
                    for scale in (1.0, *matcher.SCALE_FALLBACK_STEPS):
                        hit = matcher.find_best_template(
                            screen, template, region=close_region,
                            reference_size=gp._REFERENCE_SIZE, mode=mode,
                            template_scale=scale,
                        )
                        if hit is not None:
                            hits.append({"path": path, "mode": mode, **_match_dict(hit)})
            hits.sort(key=lambda row: row["score"], reverse=True)
            print(json.dumps({
                "frame": name, "label": truth, "notice": key,
                "title_ocr": _match_dict(title), "close_ocr": _match_dict(close),
                "best_shared_close": hits[:3],
            }, ensure_ascii=True))
    return 2 if incomplete else 0


if __name__ == "__main__":
    raise SystemExit(main())
