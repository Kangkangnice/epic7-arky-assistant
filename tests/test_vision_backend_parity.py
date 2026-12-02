"""同一帧、两个后端：页面结论必须一致。

背景：2026-12-02 把月光剧场、迷宫、骑士团、成就的若干平台分支统一掉了。
统一之后最容易出的问题不是报错，而是「PC 认得出的页，模拟器认成 None」——
这类差异只有在真实帧上跑一遍才看得见，靠读代码看不出来。

这里不进业务动作，只比 ``observe_page``：动作差异由各路线自己的回放用例覆盖
（``test_shared_pc_business_replay.py`` 等），本文件的职责单一 —— 页面口径不分叉。
"""
from pathlib import Path

import pytest

from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import png_fixtures_of_size, read_rgb_fixture


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"
FIXTURES = ROOT / "tests" / "fixtures"

# 只放「有统一页面观察接口、且能从正常入口装配」的路线。
# story_star 暂停中（模板已随 PC 素材清理删除），不在这里。
PARITY_ROUTES = (
    "achievement",
    "craft_equipment",
    "knights_donation",
    "labyrinth_stone",
    "moonlight_theater",
    "penguin_purchase",
    "pet_adoption",
    "sanctuary",
)

# 每帧都要跑两次装配（两端），单条路线挑这些帧足够暴露页面口径分叉。
MAX_FRAMES = 12


def _frames(route: str) -> list[Path]:
    folder = FIXTURES / f"epic7_{route}"
    if not folder.is_dir():
        return []
    # 只取 1982×1132（或可补边到该尺寸）的整屏帧；局部截图不是页面证据。
    paths = list(png_fixtures_of_size(folder, (1982, 1132)))[:MAX_FRAMES]
    return paths


@pytest.mark.parametrize("route", PARITY_ROUTES)
def test_page_observation_matches_across_backends(route):
    frames = _frames(route)
    if not frames:
        pytest.skip(f"{route} 没有可用的整屏夹具")

    spec = get_mode(route)
    machines = {
        backend: spec.build_machine(
            resolve_template_dir(TEMPLATES, backend), spec.default_state
        )
        for backend in ("emulator", "pc")
    }

    for path in frames:
        screen = read_rgb_fixture(path)
        seen = {}
        for backend, machine in machines.items():
            seen[backend] = machine.observe_page(screen)
        assert seen["pc"] == seen["emulator"], (
            f"{route} / {path.name}：两端认出了不同的页面 "
            f"（pc={seen['pc']}, emulator={seen['emulator']}）"
        )
