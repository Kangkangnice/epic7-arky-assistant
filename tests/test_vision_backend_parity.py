"""同一完整帧的双端页面结论应一致；仅比较 observe_page，业务动作由路线回放验证。"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from auto_game_unified.core import matcher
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

# Keep the existing sample selection until its exact witnesses are reviewed.
MAX_FRAMES = 12


def _frames(route: str) -> list[Path]:
    folder = FIXTURES / f"epic7_{route}"
    if not folder.is_dir():
        return []
    # Only native-size full frames qualify for page-level comparison.
    paths = list(png_fixtures_of_size(folder, (1982, 1132)))[:MAX_FRAMES]
    return paths


def _observe_backends(machines, screen):
    """Directory metadata alone does not select the runtime matching policy."""
    seen = {}
    for backend, machine in machines.items():
        with matcher.matching_backend(backend):
            seen[backend] = machine.observe_page(screen)
    return seen


def test_parity_observes_each_backend_in_its_actual_matching_scope(monkeypatch):
    monkeypatch.setattr(matcher, "ACTIVE_BACKEND", "pc")
    machines = {
        backend: SimpleNamespace(observe_page=lambda _: matcher.active_backend())
        for backend in ("emulator", "pc")
    }
    assert _observe_backends(machines, None) == {"emulator": "emulator", "pc": "pc"}
    assert matcher.active_backend() == "pc"


@pytest.mark.parametrize("route", PARITY_ROUTES)
def test_page_observation_matches_across_backends(route):
    frames = _frames(route)
    assert frames, f"{route} 缺少必需的整屏一致性证据"

    spec = get_mode(route)
    machines = {}
    for backend in ("emulator", "pc"):
        with matcher.matching_backend(backend):
            machines[backend] = spec.build_machine(
                resolve_template_dir(TEMPLATES, backend), spec.default_state
            )

    for path in frames:
        screen = read_rgb_fixture(path)
        seen = _observe_backends(machines, screen)
        assert seen["pc"] == seen["emulator"], (
            f"{route} / {path.name}：两端认出了不同的页面 "
            f"（pc={seen['pc']}, emulator={seen['emulator']}）"
        )
