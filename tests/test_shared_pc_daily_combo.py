# -*- coding: utf-8 -*-
"""§18D: real daily orchestration, navigation, guard, Runner and countdown replay."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
from unittest.mock import Mock

import numpy as np
import pytest

from auto_game_unified import main
from auto_game_unified.tests import legacy_frame_archive
from auto_game_unified.core import frame_geometry, matcher
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.tests.fixture_images import read_rgb_fixture
from auto_game_unified.tests.test_achievement import category_frame, load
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
def test_daily_original_assembly(monkeypatch, backend):
    args = argparse.Namespace(window_backend=backend)
    run = Mock(return_value=0)
    monkeypatch.setattr(main, "_run_daily_scoped", run)
    main._run_daily(args)
    main._run_daily(args, raw_landscape_capture=True)
    assert run.call_count == 2
    assert run.call_args_list[0] == run.call_args_list[1]
    assert run.call_args.kwargs["raw_landscape_capture"] is True


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize(
    ("raw", "bad_probe", "reminder"),
    [(False, False, "on"), (True, False, "off"), (True, True, "off")],
    ids=["current", "original-only", "original-probe-rejects-legacy"],
)
def test_real_daily_combo_waits_for_lobby_before_next_route(
    monkeypatch, tmp_path, capfd, backend, raw, bad_probe, reminder,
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
        # 分类切换必须有对应的真实高亮，底图来自同一份灰页。
        greys = [category_frame(grey, index) for index in range(4)]
        achievement_steps = [
            (achievement_lobby, (1795, 55, 1985, 165)),
            (achievement_menu, (1395, 750, 1485, 850)),
            (page, (1696, 1041, 1720, 1065)),
            (reward, (959, 893, 983, 917)),
            (greys[0], (83, 332, 99, 348)),
            (greys[1], (83, 452, 99, 468)),
            (greys[2], (83, 572, 99, 588)),
            (greys[3], None),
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

    # Run the real OCR reader. No result stub may hide a translated crop.

    route = "achievement"
    achievement_stage = 0
    stage_index = 0
    countdown_inputs = 0
    countdown_points: list[tuple[int, int]] = []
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
            if reminder == "on" and any("模式=sanctuary 收尾=已回到首页" in line for line in logs):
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
                countdown_points.append(point)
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
    factories: list[str] = []
    if raw is not False:
        window = Mock()

        def device_capture():
            screen = capture()
            if bad_probe and factories[-1] == "daily_probe":
                return screen
            return frame_geometry.render_view(screen)

        window.capture_content.side_effect = device_capture
        window.capture.side_effect = AssertionError("round requested a padded device capture")

        def physical_click(point):
            reference = frame_geometry.to_legacy_point(point)
            assert reference is not None
            click(reference)

        window.click_content.side_effect = physical_click
        window.swipe_content.side_effect = lambda *args: pytest.fail(f"非预期滑动：{args}")
        window.back.side_effect = back
        monkeypatch.setattr(main, "Epic7PcWindow" if backend == "pc" else "Epic7Window", lambda: window)
        monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
        monkeypatch.setattr(main, "_make_stop_requested", lambda *_: None)
        real_factory = main._build_runtime

        def build_runtime(mode, *args, **kwargs):
            if raw is True:
                assert kwargs.get("raw_landscape_capture") is True, mode
            factories.append(mode)
            runtime = real_factory(mode, *args, **kwargs)
            monkeypatch.setattr(runtime, "_emit", logs.append)
            monkeypatch.setattr(runtime, "_monotonic", clock)
            monkeypatch.setattr(runtime, "_write_image", lambda path, frame: None)
            real_capture = runtime.capture

            def read():
                screen = real_capture()
                frame_geometry.require_render_frame(screen)
                return screen

            monkeypatch.setattr(runtime, "capture", read)
            return runtime

        def forbid_full_canvas(*_args):
            pytest.fail("组合路线恢复了完整旧画布")

        monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_full_canvas)
        monkeypatch.setattr(main, "_build_runtime", build_runtime)
    else:
        runtime = Runtime(
            capture=capture,
            click=click,
            back=back,
            swipe=lambda *args: pytest.fail(f"非预期滑动：{args}"),
            emit=logs.append,
            monotonic=clock,
            diagnostic_dir=tmp_path,
        )
        monkeypatch.setattr(runtime, "_write_image", lambda path, frame: None)
        monkeypatch.setattr(main, "_build_runtime", lambda *args, **kwargs: runtime)
    register_source = matcher.register_template_source

    def track_read(image, filename):
        path = Path(filename).resolve()
        if path.is_relative_to(TEMPLATES):
            reads.append(path.relative_to(TEMPLATES))
        return register_source(image, filename)

    monkeypatch.setattr(matcher, "register_template_source", track_read)
    monkeypatch.setattr(matcher, "_TEMPLATE_CACHE", {})

    exit_code = main._run_daily(argparse.Namespace(
        daily_tasks="achievement,sanctuary",
        countdown_reminder=reminder,
        live=True,
        window_backend=backend,
        stop_file=None,
        params_file=None,
    ), sleep=lambda _seconds: None, **({} if raw is None else {"raw_landscape_capture": raw}))

    (tmp_path / "daily.log").write_text("\n".join(logs), encoding="utf-8")
    output = capfd.readouterr().out
    if bad_probe:
        assert exit_code == 1
        assert factories == ["achievement", "daily_probe"]
        assert "圣域收菜 · 未执行" in output
        assert "原图取图通道收到不兼容画面" in output
        assert len(actions) == achievement_action_count
        window.capture.assert_not_called()
        return
    assert exit_code == 0
    assert "成就领取 ✓ / 圣域收菜 ✓" in output
    assert "成就领取 · 完成 · 识别到成就领取选项 1 次" in output
    assert "圣域收菜 · 完成 · 已确认领取：企鹅巢穴、精灵之泉" in output
    assert "奖励种类和数量未读取" not in output
    assert "成就领取决策" not in output
    assert "照料未见可用态" not in output
    if raw is not False:
        expected_factories = ["achievement", "daily_probe", "sanctuary"]
        if reminder == "on":
            expected_factories.extend(["daily_probe", "side_story"])
        assert factories == expected_factories, output
        window.capture.assert_not_called()
    if reminder == "off":
        assert "支线倒计时提醒已关闭" in output
        assert countdown_inputs == 0
        assert "back" not in actions
    else:
        assert "支线刷新倒计时：剩余 11 天 51 分" in output
        assert countdown_inputs == 3
        assert countdown_points == [(1808, 439), (1712, 367), (1842, 767)]
        assert "back" in actions
    assert sum("发起点击 动作=claim-all " in line for line in logs) == 1
    # 成就段：先领一次、关一次奖励，再 3 次 switch-class 落在 3 个不同分类图标上，
    # 之后才允许「完成一轮」。
    assert actions[:achievement_action_count] == [
        "打开快捷菜单", "进入成就", "claim-all", "close-reward-popup",
        "switch-class", "switch-class", "switch-class",
    ], actions[:achievement_action_count]
    assert len({point for point in clicked_points[:achievement_action_count][4:]}) == 3
    assert sum("收尾=已回到首页" in line for line in logs) == (3 if reminder == "on" else 2)
    achievement_done = next(i for i, line in enumerate(logs) if "模式=achievement 收尾=已回到首页" in line)
    lobby_check = next(i for i, line in enumerate(logs) if "段间检查=已在首页" in line)
    sanctuary_start = next(i for i, line in enumerate(logs) if "模式=圣域收菜 状态=导航完成" in line)
    sanctuary_done = next(i for i, line in enumerate(logs) if "模式=sanctuary 收尾=已回到首页" in line)
    assert achievement_done < lobby_check < sanctuary_start < sanctuary_done
    if reminder == "on":
        countdown_read = next(i for i, line in enumerate(logs) if "停止=支线刷新倒计时已读取" in line)
        assert sanctuary_done < countdown_read
    assert not any("发起点击 动作=start" in line for line in logs)
    assert reads and not [path for path in reads if "pc" in path.parts]
