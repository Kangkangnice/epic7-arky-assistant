"""Read-only review of existing hero and secret-shop replay material.

The observations are not self-generated truth. The named positive/negative
labels come from existing fixture contracts; unlabelled cases stay exploratory.
No game input, currency transaction or new runtime template is involved.
"""
import json
from pathlib import Path

import cv2

from auto_game_unified.core.matcher import load_template
from auto_game_unified.games.epic7.hero_synthesis import HeroSynthStateMachine, build_hero_templates
from auto_game_unified.games.epic7.evidence.shop_refresh import build_shop_refresh_observer
from auto_game_unified.games.epic7.shared_text import _read_region
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates"
HERO_CASES = (
    ("epic7_hero/list_reddot.png", True, "non_sss"),
    ("epic7_hero/list_no_reddot.png", False, "non_sss"),
    ("epic7_hero/list_grey_3s.png", None, "sss"),
    ("epic7_hero/list_grey_3s_reddot.png", True, "sss"),
    ("epic7_hero_pc/list_reddot_pc_live_20261108.png", True, "non_sss"),
    ("epic7_hero_pc/list_reddot_pc_switch_20261108.png", True, None),
    ("epic7_hero_pc/imprint_max_level_pc_live_20261108.png", None, "unknown"),
    ("epic7_hero_pc/imprint_page_no_reddot_pc_20261108.png", None, None),
    ("epic7_hero/live_equipment_subpage_20260825.png", None, None),
    ("epic7_hero/live_equipment_subpage_20261003.png", None, None),
)


def _screen(path):
    screen = load_template(str(path))
    # Use existing hero replay convention for captures with an outer window margin.
    return screen[:1132, :1982]


def hero_probe():
    for path, dot_truth, rating_truth in HERO_CASES:
        source = "pc" if path.startswith("epic7_hero_pc/") else "emulator"
        machine = HeroSynthStateMachine(build_hero_templates(resolve_template_dir(TEMPLATES, source)))
        frame = _screen(FIXTURES / path)
        zone = machine._REDDOT_ZONE
        hsv = machine._zone_hsv(frame, zone)
        contours = []
        for lower, upper in (((0, 120, 120), (25, 255, 255)),
                             ((165, 120, 120), (180, 255, 255))):
            mask = cv2.inRange(hsv, lower, upper)
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE,
                                    cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
            found, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for c in found:
                x, y, w, h = cv2.boundingRect(c)
                if 100 <= w * h <= 1200:
                    contours.append({"bbox_local": [x, y, w, h],
                                     "area": cv2.contourArea(c),
                                     "fill": cv2.contourArea(c) / (w * h)})
        x, y, w, h = machine._MAX_LEVEL_NOTICE_REGION
        crop = frame[y:y + h, x:x + w]
        texts = [{"text": text, "score": score} for text, score, _ in
                 _read_region(crop.tobytes(), crop.shape)]
        print(json.dumps({
            "hero_frame": path, "dot_truth": dot_truth, "rating_truth": rating_truth,
            "legacy_dot": machine._red_dot_present(frame),
            "rating": machine._classify_current_hero(frame).name.lower(),
            "rating_score": machine._rating_score(frame),
            "contours": contours, "notice_ocr": texts,
        }, ensure_ascii=True))


def shop_probe():
    paths = sorted((FIXTURES / "epic7_shop_refresh_pc").glob("*.png"))
    paths += [
        FIXTURES / "epic7_shop_refresh" / name for name in (
            "covenant_row_live_20260831.png", "mystic_row_live_20260831.png",
            "friendship_row_live_20261031.png", "covenant_purchased_row_live_20260831.png",
            "mystic_purchased_row_live_20260831.png", "shop_frame_blackout_pc_live_20261126.png",
            "covenant_purchase_confirm_live_20260831.png", "purchase_confirm_other_live.png",
        )
    ]
    for backend in ("pc", "emulator"):
        observer = build_shop_refresh_observer(resolve_template_dir(TEMPLATES, backend))
        for path in paths:
            frame = load_template(str(path))
            observed = observer.observe(frame)
            print(json.dumps({
                "shop_frame": path.relative_to(FIXTURES).as_posix(),
                "observer_backend": backend, "page": observed.page.name,
                "purchase_kind": observed.purchase_kind.name,
                "purchase_price": observed.purchase_price,
                "confirm_point": observed.confirm_point,
                "rows": [{"kind": r.kind.name, "item": r.item_center, "buy": r.buy_point,
                          "sold": r.sold_out, "score": r.item_score}
                         for r in observed.rows],
            }, ensure_ascii=True))


def main():
    hero_probe()
    shop_probe()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
