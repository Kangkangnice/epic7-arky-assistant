"""对 ROUTES 中登记画像的现有夹具做模板尺度敏感性抽样。

用法：
    python -m auto_game_unified.tools.report_scale_margin [backend]

PC 客户端不同启动实例可能出现 UI 尺寸漂移（标定样本：战斗开始 476x69 → 461x67，
比例 0.9685）。TM_CCOEFF_NORMED 不归一化尺度；2% 漂移的标定分数为 0.6448。

本工具从可读取且原样过阈的夹具选最高分帧，扫模板尺度，统计最佳档两侧连续过阈跨度的较大值。
打印的“最大单侧连续过阈跨度”不表示双侧保证；该值是单侧最大值，不保证正负两个方向同宽或真实客户端的兼容范围。
低于 0.02 只是本工具标记的抽查候选；未登记路线、缺图、无合格正帧均不代表通过。

新增尺度补偿须按现行视觉分类规则验证正反例及点击落点；audit_scale_fallback 为辅助
回归入口之一，不能只按抽样分数向 SCALE_FALLBACK_ANCHORS 增加全局例外。
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2

from auto_game_unified.core.image_io import imread
from auto_game_unified.core.matcher import find_best_template
from auto_game_unified.games.epic7.evidence import (
    hero_synthesis,
    labyrinth_stone,
    moonlight_theater,
    sanctuary,
    shop_refresh,
    story,
    tower,
    world_boss,
)
from auto_game_unified.games.epic7.evidence.arena import build_arena_evidence
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"
FIXTURES = ROOT / "tests" / "fixtures"

SCALES = tuple(round(0.94 + 0.01 * i, 2) for i in range(13))

# 路线 -> (证据构造器, 夹具目录名)
ROUTES = {
    "tower": (tower.build_tower_evidence, "epic7_tower"),
    "arena": (build_arena_evidence, "epic7_arena"),
    "story": (story.build_story_evidence, "epic7_story"),
    "sanctuary": (sanctuary.build_sanctuary_evidence, "epic7_sanctuary"),
    "labyrinth_stone": (labyrinth_stone.build_labyrinth_stone_evidence, "epic7_labyrinth_stone"),
    "moonlight_theater": (moonlight_theater.build_moonlight_evidence, "epic7_moonlight_theater"),
    "shop_refresh": (shop_refresh.build_shop_refresh_evidence, "epic7_shop_refresh"),
    "world_boss": (world_boss.build_world_boss_evidence, "epic7_world_boss"),
    "hero_synthesis": (hero_synthesis.build_hero_evidence, "epic7_hero_synthesis"),
}


def load_rgb(path: Path):
    bgr = imread(path, cv2.IMREAD_COLOR)
    if bgr is None:
        return None
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def fits_reference(screen, reference_size) -> bool:
    """先筛宽高比例；同宽高比不同尺寸也可能通过本筛选。

    完整游戏原图实际尺寸、通道及 dtype 仍由公共 matcher 严格验证；
    本筛选不能据以确认帧适用于原图判据。
    """
    if reference_size is None:
        return True
    return (
        abs(screen.shape[1] / reference_size[0] - screen.shape[0] / reference_size[1])
        <= 0.02
    )


def plateau(atom, template, screen) -> tuple[float, float]:
    """返回 (最高分, 阈值以上的最大连续半宽)。"""
    scores = []
    for scale in SCALES:
        match = find_best_template(
            screen,
            template,
            region=atom.region,
            reference_size=atom.reference_size,
            mode=atom.match_mode,
            template_scale=scale,
        )
        scores.append((scale, match.score if match is not None else -1.0))
    best_scale, best = max(scores, key=lambda kv: kv[1])
    # 以最佳档为中心往两边走，只要还过阈就继续。
    half_width = 0.0
    step = 0.01
    left = best_scale
    while left - step >= SCALES[0] and dict(scores)[round(left - step, 2)] >= atom.threshold:
        left = round(left - step, 2)
        half_width = max(half_width, best_scale - left)
    right = best_scale
    while right + step <= SCALES[-1] and dict(scores)[round(right + step, 2)] >= atom.threshold:
        right = round(right + step, 2)
        half_width = max(half_width, right - best_scale)
    return best, half_width


def main(argv: list[str]) -> int:
    backend = argv[1] if len(argv) > 1 else "pc"
    root = resolve_template_dir(TEMPLATES, backend)
    fragile: list[tuple[str, str, float, float, float]] = []

    for route, (builder, fixture_dir) in ROUTES.items():
        route_dir = root / route
        try:
            profile = builder(route_dir)
        except Exception as error:  # 某条路线的画像构造器签名可能不同
            print(f"[跳过] {route}: 画象构造失败 {error}")
            continue
        frames = sorted((FIXTURES / fixture_dir).glob("*.png"))
        if not frames:
            print(f"[跳过] {route}: 没有夹具")
            continue
        print(f"\n=== {route}（{len(frames)} 帧夹具）===")
        for name, atom in sorted(profile.atoms.items()):
            template_path = route_dir / atom.template_path
            if not template_path.is_file():
                continue
            template = load_rgb(template_path)
            if template is None:
                continue
            # 挑「最能代表它」的一帧：最高分那一帧。
            best_frame = None
            best_score = -1.0
            for frame in frames:
                screen = load_rgb(frame)
                if screen is None or not fits_reference(screen, atom.reference_size):
                    continue
                match = find_best_template(
                    screen,
                    template,
                    region=atom.region,
                    reference_size=atom.reference_size,
                    mode=atom.match_mode,
                )
                if match is not None and match.score > best_score:
                    best_score = match.score
                    best_frame = screen
            if best_frame is None or best_score < atom.threshold:
                continue
            top, half = plateau(atom, template, best_frame)
            flag = "窄" if half < 0.02 else ("中" if half < 0.03 else "宽")
            print(
                f"  {flag:3s} {name:26s} 阈{atom.threshold:.2f} 最高{top:.4f} "
                f"最大单侧连续过阈跨度={half:.2f}"
            )
            if half < 0.02:
                fragile.append((route, name, atom.threshold, top, half))

    print("\n=== 当前夹具最大单侧连续过阈跨度 < 0.02 的抽查候选 ===")
    for route, name, threshold, top, half in fragile:
        print(f"  {route:20s} {name:26s} 阈{threshold:.2f} 最高{top:.4f} 单侧跨度={half:.2f}")
    if not fragile:
        print("  无")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
