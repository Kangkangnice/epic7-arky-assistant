"""同一完整帧的双端页面结论应一致；仅比较 observe_page，业务动作由路线回放验证。"""
from pathlib import Path

import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import png_fixtures_of_size, read_rgb_fixture


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"
FIXTURES = ROOT / "tests" / "fixtures"

# 只放「有统一页面观察接口、且能从正常入口装配」的路线。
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
    paths = list(png_fixtures_of_size(folder, frame_geometry.RENDER_SIZE))
    paths.extend(png_fixtures_of_size(folder, (1982, 1132)))
    return sorted(paths)[:MAX_FRAMES]


@pytest.mark.parametrize("route", PARITY_ROUTES)
def test_page_observation_matches_across_backends(route):
    frames = _frames(route)
    assert frames, f"{route} 没有可用的整屏夹具"
    spec = get_mode(route)
    assert spec.build_content_machine is not None
    machines = {
        backend: spec.build_content_machine(
            resolve_template_dir(TEMPLATES, backend), spec.default_state
        )
        for backend in ("emulator", "pc")
    }

    for path in frames:
        screen = read_rgb_fixture(path)
        if screen.shape == (1132, 1982, 3):
            screen = frame_geometry.render_view(screen)
        frame_geometry.require_render_frame(screen)
        seen = {}
        for backend, machine in machines.items():
            seen[backend] = machine.observe_page(screen)
        assert seen["pc"] == seen["emulator"], (
            f"{route} / {path.name}：两端认出了不同的页面 "
            f"（pc={seen['pc']}, emulator={seen['emulator']}）"
        )
