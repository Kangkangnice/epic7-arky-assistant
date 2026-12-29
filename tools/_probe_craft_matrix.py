"""装备制作判据模板的跨页分离度矩阵（一次性探针）。

对每个现役页面证据模板，在**它的生产 ROI** 里比对原图，打印最高分页面。
数量切换和部位识别由相应动态控件测试验证，不把旧固定部位模板当生产判据。
用途：定阈值、看有没有跨页串味。
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from auto_game_unified.core.frame_geometry import RENDER_SIZE, require_render_frame  # noqa: E402
from auto_game_unified.core.image_io import imread  # noqa: E402
from auto_game_unified.core.matcher import find_template, load_template  # noqa: E402
from auto_game_unified.games.epic7.evidence.craft_equipment import REGIONS  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "epic7_craft_equipment"
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "craft_equipment"

def main() -> int:
    frames = {}
    incomplete = []
    for path in sorted(FIXTURES.glob("*.png")):
        bgr = imread(path)
        if bgr is None:
            incomplete.append(path.name)
            continue
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        try:
            require_render_frame(rgb)
        except ValueError:
            incomplete.append(path.name)
            continue
        frames[path.stem] = rgb
    for name, region in REGIONS.items():
        template = load_template(str(TEMPLATES / f"{name}.png"))
        scores = []
        for key, frame in frames.items():
            match = find_template(
                frame, template, 0.0, region=region, reference_size=RENDER_SIZE
            )
            if match is not None:
                scores.append((match.score, key))
        scores.sort(reverse=True)
        top = "  ".join(f"{key}={score:.4f}" for score, key in scores[:3])
        print(f"{name:24s} {top}")
    if incomplete:
        print("未验的非原图规格或不可读样本：", ", ".join(incomplete))
    return 2 if incomplete else 0


if __name__ == "__main__":
    raise SystemExit(main())
