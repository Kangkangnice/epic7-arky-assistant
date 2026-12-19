"""Inspect one complete game screenshot against a route evidence profile."""

from argparse import ArgumentParser
from pathlib import Path
import sys

import cv2

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from auto_game_unified.core.frame_geometry import RENDER_SIZE
from auto_game_unified.core.image_io import imread
from auto_game_unified.games.epic7.evidence.diagnostics import inspect_profile
from auto_game_unified.games.epic7.evidence.arena import (
    REFERENCE_SIZE,
    build_arena_evidence,
)
from auto_game_unified.games.epic7.evidence.common import validate_profile


def _parser() -> ArgumentParser:
    parser = ArgumentParser(description="检查第七史诗路线视觉证据")
    parser.add_argument("--mode", required=True)
    parser.add_argument("--screen", required=True, type=Path)
    parser.add_argument("--content-pixels", action="store_true", help="输入为未补边的 1920×1080 游戏原图")
    return parser


def main(argv: list[str] | None = None) -> int:
    # 英文版 Windows 控制台默认是 cp1252，打印中文会抛 UnicodeEncodeError
    # 并让脚本以 1 退出（本机中文环境看不出来）。显式固定成 UTF-8。
    sys.stdout.reconfigure(encoding="utf-8")
    parser = _parser()
    args = parser.parse_args(argv)
    if args.mode != "arena":
        print(f"不支持的模式: {args.mode}")
        return 2

    root = Path(__file__).resolve().parents[1]
    template_root = root / "games" / "epic7" / "templates"
    profile = build_arena_evidence(template_root)
    errors = validate_profile(profile, template_root)
    if errors:
        for error in errors:
            print(f"配置错误: {error}")
        return 2

    screen_bgr = imread(args.screen, cv2.IMREAD_COLOR)
    if screen_bgr is None:
        print(f"截图不存在或无法读取: {args.screen}")
        return 2
    screen = cv2.cvtColor(screen_bgr, cv2.COLOR_BGR2RGB)
    is_content_size = screen.shape[1::-1] == RENDER_SIZE
    if args.content_pixels and not is_content_size:
        print("原图模式要求 1920×1080 游戏画面")
        return 2
    if not args.content_pixels and is_content_size:
        print("1920×1080 游戏原图请明确指定 --content-pixels")
        return 2
    if args.content_pixels:
        print("image_coordinate_space=game_content_px evidence_coordinate_space=legacy_canvas_px")
    reference_width, reference_height = REFERENCE_SIZE
    scale_x = screen.shape[1] / reference_width
    scale_y = screen.shape[0] / reference_height
    if (
        abs(scale_x - scale_y) > 0.02
        and screen.shape[1] >= reference_width
        and screen.shape[0] >= reference_height
    ):
        screen = screen[:reference_height, :reference_width]
    report = inspect_profile(screen, profile, template_root, content_pixels=args.content_pixels)
    for observation in report.atoms.values():
        print(
            "证据 "
            f"key={observation.key} "
            f"config={observation.config or '-'} "
            f"region={observation.region} "
            f"reference_size={observation.reference_size} "
            f"observed={int(observation.observed) if report.atom_truths[observation.key].value != 'UNKNOWN' else 'unknown'} "
            f"truth={report.atom_truths[observation.key].value} "
            f"score={observation.score if observation.score is not None else '-'} "
            f"threshold={observation.threshold} "
            f"center={observation.center if observation.center is not None else '-'} "
            f"template={observation.template}"
        )
    for page, state in report.pages.items():
        print(f"页面 key={page} 状态={state.value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
