"""Read-only per-frame cost baseline for the secret-shop refresh route.

Run from the checkout parent::

    python -m auto_game_unified.tools.benchmark_shop_refresh --out runtime_logs/shop_refresh_bench.json

The harness only reads production templates and recorded frames. It never
captures the screen, never clicks and never starts the route, so it is safe to
run while the game is closed.

What it answers: for **one frame**, how many anchors this route actually
locates, how long the observation takes, and what each anchor costs on its own.
It does not answer how long a live round takes -- that needs a connected
emulator or PC window and is reported separately.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import platform
import statistics
import sys
from time import perf_counter

import cv2

from auto_game_unified.core.image_io import imread
from auto_game_unified.games.epic7.evidence.shop_refresh import (
    build_shop_refresh_observer,
    shop_row_fingerprints,
    _yellow_mask,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_shop_refresh"
TEMPLATES = ROOT / "games" / "epic7" / "templates"

#: 观察器登记的全部 12 项锚点，与 ``EvidenceProfile`` 的键一致。
ALL_ANCHORS = (
    "refresh_prompt",
    "refresh_cancel",
    "refresh_confirm",
    "purchase_title",
    "purchase_cancel",
    "purchase_action",
    "mystic_price_current",
    "covenant_price_current",
    "friendship_price_current",
    "shop_title",
    "refresh_button_3",
    "buy_button",
)
#: 货架页判定必需的三项（导航器也只读这三项的分）。
SHELF_ANCHORS = ("shop_title", "refresh_button_3", "buy_button")

#: 稳态货架帧（一次刷新之间最常见的画面），拆解开销时以它为准。
STEADY_FRAME = "shop_top_live"


def _load(name: str):
    bgr = imread(FIXTURES / f"{name}.png")
    if bgr is None:
        raise SystemExit(f"缺少夹具：{FIXTURES / (name + '.png')}")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def _median_ms(call, repeats: int) -> float:
    call()  # 预热：模板缩放、缓存与导入开销不算进基线
    samples = []
    for _ in range(repeats):
        started = perf_counter()
        call()
        samples.append((perf_counter() - started) * 1000)
    return statistics.median(samples)


def _located_anchors(observer, screen) -> list[str]:
    """这一帧的 ``observe()`` 真正定位了哪几项锚点。

    用替换 ``_locate`` 的办法记账，比读代码数调用更可靠：改判定顺序不会让这份
    统计失真。只用于只读基准，不进入生产路径。
    """
    seen: list[str] = []
    original = observer._locate  # noqa: SLF001

    def counting(screen, key):
        seen.append(key)
        return original(screen, key)

    observer._locate = counting  # type: ignore[method-assign]
    try:
        observer.observe(screen)
    finally:
        observer._locate = original  # type: ignore[method-assign]
    return seen


def _anchor_unit_costs(observer, screen, repeats: int) -> dict[str, float]:
    def cost(key: str) -> float:
        return _median_ms(lambda: observer._locate(screen, key), repeats)  # noqa: SLF001

    return {key: cost(key) for key in ALL_ANCHORS}


def frame_costs(observer, name: str, repeats: int) -> dict:
    screen = _load(name)
    observation = observer.observe(screen)
    located = _located_anchors(observer, screen)
    return {
        "frame": name,
        "page": observation.page.value,
        "rows": len(observation.rows),
        "buyable_rows": sum(1 for row in observation.rows if row.buy_point),
        "observe_ms": _median_ms(lambda: observer.observe(screen), repeats),
        "anchors_located": located,
        "anchor_count": len(located),
    }


def steady_breakdown(observer, name: str, repeats: int) -> dict:
    screen = _load(name)
    located = _located_anchors(observer, screen)
    unit = _anchor_unit_costs(observer, screen, repeats)
    unused = [key for key in ALL_ANCHORS if key not in located]
    return {
        "frame": name,
        "observe_ms": _median_ms(lambda: observer.observe(screen), repeats),
        "anchors_located": located,
        "anchor_count": len(located),
        "anchor_unit_cost_ms": unit,
        "anchor_unit_cost_total_ms": sum(unit.values()),
        "unused_anchors": unused,
        "unused_anchor_cost_ms": sum(unit[key] for key in unused),
        "stages_ms": {
            "rows": _median_ms(lambda: observer._rows(screen), repeats),  # noqa: SLF001
            "yellow_mask_full": _median_ms(lambda: _yellow_mask(screen), repeats),
            "row_fingerprints": _median_ms(
                lambda: shop_row_fingerprints(screen), repeats
            ),
            "list_fingerprint": _median_ms(
                lambda: observer._fingerprint(screen), repeats  # noqa: SLF001
            ),
            "frame_readable": _median_ms(
                lambda: observer.frame_readable(screen), repeats
            ),
            "target_peaks_cached": _median_ms(
                lambda: observer._target_peaks(screen), repeats  # noqa: SLF001
            ),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument("--steady-frame", default=STEADY_FRAME)
    args = parser.parse_args(argv)
    if args.repeats < 3:
        parser.error("repeats 至少为 3，否则中位数没有意义")

    observer = build_shop_refresh_observer(TEMPLATES)
    names = sorted(path.stem for path in FIXTURES.glob("*.png") if path.is_file())
    frames = [frame_costs(observer, name, args.repeats) for name in names]
    steady = steady_breakdown(observer, args.steady_frame, args.repeats)

    report = {
        "kind": "shop_refresh_per_frame_cost",
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "repeats": args.repeats,
        "templates": str(TEMPLATES),
        "steady_frame": steady,
        "frames": frames,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"稳态帧 {args.steady_frame}")
    print(f"  observe 单帧              {steady['observe_ms']:8.2f} ms")
    print(
        f"  实际定位锚点              {steady['anchor_count']:8d} 项"
        f"  （货架页必需 {len(SHELF_ANCHORS)} 项）"
    )
    print(f"  未定位锚点的单点成本合计  {steady['unused_anchor_cost_ms']:8.2f} ms"
          f"  —— 全量定位会多花这么多")
    print(f"  12 项锚点单点成本合计     {steady['anchor_unit_cost_total_ms']:8.2f} ms")
    print()
    print("  单项成本：")
    for key, value in steady["anchor_unit_cost_ms"].items():
        mark = "  " if key in steady["anchors_located"] else "未算"
        print(f"    {mark} {key:26s} {value:7.2f} ms")
    print()
    print("  其它阶段：")
    for key, value in steady["stages_ms"].items():
        print(f"    {key:26s} {value:7.2f} ms")
    print()
    print(f"{'夹具':42s} {'页面':16s} {'锚点':>4s} {'observe':>9s}")
    for item in frames:
        print(
            f"{item['frame']:42s} {item['page']:16s} "
            f"{item['anchor_count']:4d} {item['observe_ms']:8.2f}ms"
        )
    print(f"\n已写入 {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
