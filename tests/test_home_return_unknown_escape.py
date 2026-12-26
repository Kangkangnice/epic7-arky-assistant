"""公共回大厅的原图未知页 ESC 回放。"""

from pathlib import Path
from unittest import mock

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.navigation import (
    Epic7Navigator,
    build_navigation_templates,
    resolve_template_dir,
)

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"


class _FakeClock:
    def __init__(self):
        self.time = 0.0

    def __call__(self):
        return self.time

    def advance(self, seconds):
        self.time += seconds


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("scenario", ["menu", "exit_dialog", "unchanged"])
def test_original_unknown_home_return_esc_then_observes_new_frame(backend, scenario):
    """真实截图回放；游戏对 ESC 的反应由测试喂帧，不假定所有面板能用 ESC 关闭。"""
    fixture_root = ROOT / "tests" / "fixtures"

    def original(path):
        image = np.asarray(Image.open(fixture_root / path).convert("RGB"))
        return frame_geometry.render_view(image).copy()

    lobby = "epic7_navigation/lobby.png"
    support = "epic7_knights_donation/support_page.png"
    spectator = "epic7_navigation/lobby_spectator_live_20261122.png"
    paths, expected_pages, expected_actions = {
        "menu": (
            [support, "epic7_navigation/arena_mode_regular_rank_20261005.png",
             "epic7_navigation/quick_menu_over_arena_live_20261030.png", lobby],
            ["unknown", "arena_mode", "quick_menu", "lobby"], ["ESC", "点击", "点击"],
        ),
        "exit_dialog": (
            [spectator, "epic7_navigation/exit_dialog.png", lobby],
            ["unknown", "exit_dialog", "lobby"], ["ESC", "点击"],
        ),
        "unchanged": ([support], ["unknown"], ["ESC", "ESC"]),
    }[scenario]
    frames = [original(path) for path in paths]
    actions, logs = [], []
    position = 0
    clock = _FakeClock()

    def advance(action):
        nonlocal position
        actions.append(action)
        position = min(position + 1, len(frames) - 1)

    runtime = Runtime(
        lambda: frames[position], lambda _: advance("点击"),
        back=lambda: advance("ESC"), raw_landscape_capture=True, landscape_input_is_content=True,
        monotonic=clock, emit=logs.append,
    )
    root = resolve_template_dir(TEMPLATES, backend)
    with matching_backend(backend):
        navigator = Epic7Navigator(
            build_navigation_templates(root), runtime, sleep=clock.advance,
            template_root=root,
        )
        assert [navigator.observe(frame).name for frame in frames] == expected_pages
        with mock.patch.object(navigator.lobby_spectator_wake, "handle") as wake:
            if scenario == "unchanged":
                with pytest.raises(RuntimeError, match="连按 2 次 ESC 页面都没有变化"):
                    navigator.return_home()
            else:
                assert navigator.return_home() is frames[-1]
        wake.assert_not_called()
    assert actions == expected_actions
    if scenario == "menu":
        assert any("动作=打开快捷菜单" in line for line in logs)
        assert any("动作=点酒馆" in line for line in logs)
    elif scenario == "exit_dialog":
        assert any("取消退出游戏" in line for line in logs)
