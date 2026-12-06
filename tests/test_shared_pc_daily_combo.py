# -*- coding: utf-8 -*-
"""§18D: real daily orchestration, navigation, guard, Runner and countdown replay."""

from __future__ import annotations

import argparse
from pathlib import Path
import re

import cv2
import numpy as np
import pytest

from auto_game_unified import main
from auto_game_unified.core import matcher
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7 import side_story as side_story_module
from auto_game_unified.tests.fixture_images import read_rgb_fixture
from auto_game_unified.tests.test_achievement import load
from auto_game_unified.tests.test_epic7_side_story_countdown import (
    list_page,
    minutes_page,
    story_hub_page,
)
from auto_game_unified.tests.test_navigation import fixture as navigation_fixture


FIXTURES = main.ROOT / "tests" / "fixtures"
TEMPLATES = (main.ROOT / "games" / "epic7" / "templates").resolve()
BACKENDS = ("emulator", "pc")


@pytest.mark.parametrize("backend", BACKENDS)
def test_real_daily_combo_waits_for_lobby_before_next_route(
    monkeypatch, tmp_path, capfd, backend
):
    monkeypatch.setenv("EPIC7_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "read_account", lambda frame: None)
    monkeypatch.setattr(main, "_notify_daily", lambda **kwargs: None)

    def frame(group: str, name: str) -> np.ndarray:
        return read_rgb_fixture(FIXTURES / group / f"{name}.png")

    # 三个路线按段惰性加载、离开即释放：任意时刻只保留当前段的整屏（每张约 6.4 MiB），
    # 不再一次把 20 多张全屏同时压在内存里。大厅页跨段复用，圣域段结束才随下一段换出。
    lobby: np.ndarray | None = None
    quick_menu: np.ndarray | None = None
    achievement_steps: list = []
    achievement_action_count = 0
    achievement_lobby: np.ndarray | None = None
    sanctuary_stages: list = []
    countdown_stages: list = []
    target: np.ndarray | None = None

    def build_achievement() -> None:
        """成就段：每一格只在**收到预期点击**后才换（输入驱动，不按抓帧次数推进）。"""
        nonlocal achievement_steps, achievement_lobby, achievement_action_count
        achievement_dir = FIXTURES / "epic7_achievement"
        page = read_rgb_fixture(achievement_dir / "page_sim_live_20261109.png")
        reward = read_rgb_fixture(achievement_dir / "reward_popup_sim_live_20261109.png")
        achievement_lobby = load("lobby_pc_live_20261108")
        achievement_menu = load("quick_menu_pc_live_20261108")
        grey = load("page_grey_pc_live_20261108")
        # 灰页只用来表示「领完转灰 + 切过去之后画面变了」；三个分类页的视觉差异不是本用例
        # 能证明的（见 test_shared_pc_scenarios.py 同名说明）。
        greys = []
        for index in range(3):
            tick = grey.copy()
            tick[0, 0, 0] = index + 1
            tick[1, 1, 1] = (index + 1) * 7 % 256
            greys.append(tick)
        settled = grey.copy()
        settled[0, 0, 0] = 200
        settled[1, 1, 1] = 201
        del grey
        achievement_steps = [
            (achievement_lobby, (1795, 55, 1985, 165)),
            (achievement_menu, (1395, 750, 1485, 850)),
            (page, (1696, 1041, 1720, 1065)),
            (reward, (959, 893, 983, 917)),
            (greys[0], (83, 332, 99, 348)),
            (greys[1], (83, 452, 99, 468)),
            (greys[2], (83, 572, 99, 588)),
            (settled, None),
        ]
        achievement_action_count = len(achievement_steps) - 1

    def enter_sanctuary() -> None:
        """切到圣域段：先释放成就帧，再按本段路线加载。"""
        nonlocal route, stage_index, lobby, quick_menu, sanctuary_stages
        nonlocal achievement_steps, achievement_lobby
        achievement_steps = []
        achievement_lobby = None
        route = "sanctuary"
        stage_index = 0
        lobby = navigation_fixture("lobby")
        quick_menu = navigation_fixture("quick_menu_over_lobby")
        sanctuary_stages = [
            (lobby, "进入圣域", (55, 285, 125, 395)),
            (frame("epic7_sanctuary", "home"), "open-forest", (1700, 250, 1900, 390)),
            (frame("epic7_sanctuary", "forest_two_claimable_00"), "claim-row", (1480, 400, 1660, 490)),
            (frame("epic7_sanctuary", "popup_penguin"), "dismiss-claim", (900, 790, 1030, 900)),
            (frame("epic7_sanctuary", "forest_after_penguin"), "claim-row", (1480, 575, 1660, 665)),
            (frame("epic7_sanctuary", "popup_spring"), "dismiss-claim", (900, 790, 1030, 900)),
            (frame("epic7_sanctuary", "forest_all_done"), "open-quick-menu", (1780, 35, 1930, 165)),
            (quick_menu, "go-tavern", (1580, 850, 1830, 1070)),
            (lobby, None, None),
        ]

    def enter_countdown() -> None:
        """切到倒计时段：释放圣域帧（大厅页留用），再加载支线页。"""
        nonlocal route, stage_index, sanctuary_stages, quick_menu, countdown_stages, target
        sanctuary_stages = []
        quick_menu = None
        route = "countdown"
        stage_index = 0
        target = minutes_page()
        countdown_stages = [
            (lobby, "进入支线故事", (1700, 350, 1910, 550)),
            (story_hub_page(), "open_sub_story_list", (1600, 280, 1820, 460)),
            (list_page(), "enter_normal_sub_story", (1750, 680, 1910, 850)),
            (target, None, None),
            (lobby, None, None),
        ]

    reading = {"days": 11, "minutes": 51, "raw": "剩余 11天 51分"}
    original_reader = side_story_module.read_period_countdown
    monkeypatch.setattr(
        side_story_module,
        "read_period_countdown",
        lambda screen: dict(reading) if np.array_equal(screen, target) else original_reader(screen),
    )

    route = "achievement"
    achievement_stage = 0
    stage_index = 0
    countdown_inputs = 0
    captures = 0
    clock_base = 0.0
    logs: list[str] = []
    actions: list[str] = []
    clicked_points: list[tuple[int, int]] = []
    reads: list[Path] = []

    def clock() -> float:
        """成就段按 5 秒/帧走（分类切换后有 8 秒的同名动作重试窗口）；
        其余段回到 0.25 秒/帧，两段之间保持连续，不制造时间跳变。"""
        if route == "achievement":
            return captures * 5.0
        return clock_base + captures * 0.25

    def capture():
        nonlocal route, achievement_stage, stage_index, captures, clock_base
        captures += 1
        assert captures < 400, f"每日回放停滞：{route}/{stage_index} {logs[-12:]}"
        if route == "achievement":
            if any("模式=achievement 收尾=已回到首页" in line for line in logs):
                clock_base = captures * 5.0
                enter_sanctuary()
            elif achievement_stage == len(achievement_steps) - 1 and any(
                "模式=成就领取 状态=完成一轮" in line for line in logs
            ):
                # 收工之后收尾要求画面已在大厅：等生产回执，不按抓帧次数倒计时。
                return achievement_lobby.copy()
            else:
                return achievement_steps[achievement_stage][0].copy()
        elif route == "sanctuary" and stage_index == len(sanctuary_stages) - 1:
            if any("模式=sanctuary 收尾=已回到首页" in line for line in logs):
                enter_countdown()
        stages = sanctuary_stages if route == "sanctuary" else countdown_stages
        return stages[stage_index][0].copy()

    def advance():
        nonlocal stage_index
        stage_index += 1

    def click(point):
        nonlocal countdown_inputs, achievement_stage
        match = re.search(r"动作=(\S+)", logs[-1])
        assert match is not None, logs[-1]
        action = match.group(1)
        actions.append(action)
        clicked_points.append(point)
        if route == "achievement":
            assert achievement_stage < len(achievement_steps), f"成就非预期动作：{action}"
            region = achievement_steps[achievement_stage][1]
            assert region is not None, f"这一格不该有点击：{action} {point}"
            achievement_stage += 1
        else:
            stages = sanctuary_stages if route == "sanctuary" else countdown_stages
            assert stage_index < len(stages), f"终点后仍点击：{action}"
            _, expected, region = stages[stage_index]
            assert action == expected, f"{route} 动作次序错误：{action} != {expected}"
            assert region is not None
            if route == "countdown":
                countdown_inputs += 1
        left, top, right, bottom = region
        assert left <= point[0] <= right and top <= point[1] <= bottom, (
            f"{route}/{action} 落点越界：{point}"
        )
        if route != "achievement":
            advance()

    def back():
        assert route == "countdown" and stage_index == 3, f"非预期返回：{route}/{stage_index}"
        actions.append("back")
        advance()

    build_achievement()
    runtime = Runtime(
        capture=capture,
        click=click,
        back=back,
        swipe=lambda *args: pytest.fail(f"非预期滑动：{args}"),
        wheel=lambda *args: pytest.fail(f"非预期滚轮：{args}"),
        emit=logs.append,
        monotonic=clock,
        diagnostic_dir=tmp_path,
    )
    monkeypatch.setattr(runtime, "_write_image", lambda path, frame: None)
    monkeypatch.setattr(main, "_build_runtime", lambda *args, **kwargs: runtime)
    imread = cv2.imread

    def track_read(filename, *args, **kwargs):
        path = Path(filename).resolve()
        if path.is_relative_to(TEMPLATES):
            reads.append(path.relative_to(TEMPLATES))
        return imread(filename, *args, **kwargs)

    monkeypatch.setattr(cv2, "imread", track_read)
    monkeypatch.setattr(matcher, "_TEMPLATE_CACHE", {})

    exit_code = main._run_daily(argparse.Namespace(
        daily_tasks="achievement,sanctuary",
        countdown_reminder="on",
        live=True,
        window_backend=backend,
        stop_file=None,
        params_file=None,
    ), sleep=lambda _seconds: None)

    (tmp_path / "daily.log").write_text("\n".join(logs), encoding="utf-8")
    assert exit_code == 0
    output = capfd.readouterr().out
    assert "成就领取 ✓ / 圣域收菜 ✓" in output
    assert "领取成就奖励 1 次" in output
    assert "三行产出与照料均已处理" in output
    assert "支线刷新倒计时：剩余 11 天 51 分" in output
    assert countdown_inputs == 3
    assert "back" in actions
    assert sum("执行点击 动作=claim-all " in line for line in logs) == 1
    # 成就段：先领一次、关一次奖励，再 3 次 switch-class 落在 3 个不同分类图标上，
    # 之后才允许「完成一轮」。
    assert actions[:achievement_action_count] == [
        "打开快捷菜单", "进入成就", "claim-all", "close-reward-popup",
        "switch-class", "switch-class", "switch-class",
    ], actions[:achievement_action_count]
    assert len({point for point in clicked_points[:achievement_action_count][4:]}) == 3
    assert sum("收尾=已回到首页" in line for line in logs) == 3
    achievement_done = next(i for i, line in enumerate(logs) if "模式=achievement 收尾=已回到首页" in line)
    lobby_check = next(i for i, line in enumerate(logs) if "段间检查=已在首页" in line)
    sanctuary_start = next(i for i, line in enumerate(logs) if "模式=圣域收菜 状态=导航完成" in line)
    sanctuary_done = next(i for i, line in enumerate(logs) if "模式=sanctuary 收尾=已回到首页" in line)
    countdown_read = next(i for i, line in enumerate(logs) if "停止=支线刷新倒计时已读取" in line)
    assert achievement_done < lobby_check < sanctuary_start < sanctuary_done < countdown_read
    assert not any("执行点击 动作=start" in line for line in logs)
    assert reads and not [path for path in reads if "pc" in path.parts]
