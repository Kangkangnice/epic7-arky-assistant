"""Replay the recorded achievement entry and reward segments offline."""

import re
from pathlib import Path
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from auto_game_unified import main
from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry, matcher
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.test_achievement import category_frame, load


FIXTURES = main.ROOT / "tests" / "fixtures"


class EndOfRecordedFrames(BaseException):
    """The next capture would need an unrecorded post-reward frame."""


def _read_fixture(*parts: str):
    image = cv2.imread(str(FIXTURES.joinpath(*parts)), cv2.IMREAD_COLOR)
    assert image is not None, f"读不到夹具 {'/'.join(parts)}"
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def _pc_machine(route: str, state: str):
    """按 PC 正常入口的解析规则装配状态机（不读取任何 ``pc/`` 覆盖图）。"""
    templates = resolve_template_dir(main.ROOT / "games" / "epic7" / "templates", "pc")
    return get_mode(route).build_machine(templates, state)


def _legacy_pc_hero_machine():
    """旧 PC 覆盖图口径的英雄合成状态机（只用来验判据本身，不是生产入口）。

    生产入口（``get_mode("hero_synthesis").build_machine``）在 PC 上已经失败关闭
    （缺列表页满 SSS 判据），但视觉层对 PC 现场帧的判断还是要钉住 —— 见下面两条。
    """
    from auto_game_unified.games.epic7.hero_synthesis import (
        HeroSynthStateMachine,
        build_hero_templates,
    )
    from auto_game_unified.games.epic7.template_paths import TemplateDir

    return HeroSynthStateMachine(
        build_hero_templates(
            TemplateDir(main.ROOT / "games" / "epic7" / "templates", "pc")
        )
    )


def test_pc_hero_synthesis_reads_the_shared_badge_and_stops_on_ambiguity():
    """2026-12-01：PC 改用共享徽章判据，不再需要 PC 专用图。

    实测：满 SSS 徽章 0.9999、普通英雄 0.36~0.37；拿不准的（0.55~0.90）一律未知。
    """
    from auto_game_unified.games.epic7.hero_vision import SafetyClass

    machine = _pc_machine("hero_synthesis", "hero_list")
    assert machine._classify_current_hero(
        _read_fixture("epic7_hero_pc", "list_reddot_pc_live_20261108.png")
    ) is SafetyClass.NON_SSS
    assert machine._classify_current_hero(
        _read_fixture("epic7_hero", "list_grey_3s.png")
    ) is SafetyClass.SSS
    assert machine._classify_current_hero(
        _read_fixture("epic7_hero_pc", "imprint_max_level_pc_live_20261108.png")
    ) is SafetyClass.UNKNOWN






@pytest.mark.parametrize(("backend", "recording"), [
    ("pc", "pc-entry"),
    ("emulator", "sim-reward"),
    ("pc", "sim-reward"),
])
def test_achievement_reward_segment(monkeypatch, tmp_path, backend, recording):
    templates = (main.ROOT / "games" / "epic7" / "templates").resolve()
    if recording == "pc-entry":
        names = ("lobby", "quick_menu", "page_alive", "reward_popup")
        frames = [load(f"{name}_pc_live_20261108") for name in names]
        regions = [(1795, 55, 1985, 165), (1395, 750, 1485, 850),
                   (1701, 1041, 1725, 1065), (950, 876, 974, 900)]
    else:
        fixtures = main.ROOT / "tests" / "fixtures" / "epic7_achievement"
        names = ("page", "reward_popup")
        frames = [
            cv2.cvtColor(
                cv2.imread(str(fixtures / f"{name}_sim_live_20261109.png")),
                cv2.COLOR_BGR2RGB,
            )
            for name in names
        ]
        regions = [(1696, 1041, 1720, 1065), (959, 893, 983, 917)]
    clicks = []
    logs = []
    reads = []
    ticks = 0

    def track_read(filename, *args, **kwargs):
        path = Path(filename).absolute()
        if path.is_relative_to(templates):
            reads.append(path.relative_to(templates))
        return imread(filename, *args, **kwargs)

    def capture():
        nonlocal ticks
        ticks += 1
        if len(clicks) == len(frames):
            raise EndOfRecordedFrames
        assert ticks < 100, f"replay stalled at frame {names[len(clicks)]}: {logs[-12:]}"
        return frames[len(clicks)].copy()

    def click(point):
        index = len(clicks)
        assert index < len(regions), f"unexpected click after reward: {point}"
        left, top, right, bottom = regions[index]
        assert left <= point[0] <= right and top <= point[1] <= bottom, (
            f"unexpected click at frame {names[index]}: {point}; {logs[-8:]}"
        )
        clicks.append(point)

    def unexpected_input(*args):
        pytest.fail(f"unexpected window input at frame {len(clicks)}: {args}")

    runtime = Runtime(
        capture=capture, click=click, back=unexpected_input, swipe=unexpected_input,
        emit=logs.append, monotonic=lambda: ticks / 4,
        diagnostic_dir=tmp_path,
    )
    # Keep diagnostic bookkeeping without writing copies of the recorded frames.
    monkeypatch.setattr(runtime, "_write_image", lambda path, frame: None)
    imread = cv2.imread
    monkeypatch.setattr(cv2, "imread", track_read)
    monkeypatch.setattr(matcher, "ACTIVE_BACKEND", matcher.ACTIVE_BACKEND)
    monkeypatch.setattr(matcher, "_TEMPLATE_CACHE", {})
    monkeypatch.setattr(main, "_build_runtime", lambda *args, **kwargs: runtime)

    spec = get_mode("achievement")
    with pytest.raises(EndOfRecordedFrames):
        main.run_mode(
            spec=spec, dry_run=False, max_cycles=1,
            start_state=spec.default_state, window_backend=backend,
            sleep=lambda _seconds: None, raw_landscape_capture=False,
        )

    assert len(clicks) == len(regions)
    assert sum("发起点击 动作=claim-all " in line for line in logs) == 1
    assert sum("发起点击 动作=close-reward-popup " in line for line in logs) == 1
    assert reads
    assert not [path for path in reads if "pc" in path.parts]


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_achievement_normal_lobby_entry_business_completion(monkeypatch, tmp_path, backend):
    """正常大厅入口：快捷菜单 → 成就 → 领取 → 四类 → 回大厅。

    **帧是输入驱动的**：每一格只在收到预期点击之后才换（换帧次数不代表业务进度，
    也不许用换帧代替点击）。成就灰页保留真实底图，合成各目标行的选中高亮，
    覆盖三次点击、三次高亮确认和完成一轮的运行器过程。各分类真实奖励另有实机验收要求。
    """
    templates = (main.ROOT / "games" / "epic7" / "templates").resolve()
    sim_dir = main.ROOT / "tests" / "fixtures" / "epic7_achievement"
    page = cv2.cvtColor(
        cv2.imread(str(sim_dir / "page_sim_live_20261109.png")), cv2.COLOR_BGR2RGB
    )
    reward = cv2.cvtColor(
        cv2.imread(str(sim_dir / "reward_popup_sim_live_20261109.png")), cv2.COLOR_BGR2RGB
    )
    lobby = load("lobby_pc_live_20261108")
    quick_menu = load("quick_menu_pc_live_20261108")
    grey = load("page_grey_pc_live_20261108")
    greys = [category_frame(grey, index) for index in range(4)]

    steps = [
        (lobby, (1795, 55, 1985, 165)),          # 打开快捷菜单
        (quick_menu, (1395, 750, 1485, 850)),    # 进入成就
        (page, (1696, 1041, 1720, 1065)),        # claim-all
        (reward, (959, 893, 983, 917)),          # close-reward-popup
        (greys[0], (83, 332, 99, 348)),          # switch-class → 第 2 个分类 (91, 340)
        (greys[1], (83, 452, 99, 468)),          # switch-class → 第 3 个分类 (91, 460)
        (greys[2], (83, 572, 99, 588)),          # switch-class → 第 4 个分类 (91, 580)
        (greys[3], None),                         # 已收工：只观察，不再点
    ]
    clicks = []
    logs = []
    reads = []
    actions = []
    ticks = 0
    stage = 0

    def track_read(filename, *args, **kwargs):
        path = Path(filename).absolute()
        if path.is_relative_to(templates):
            reads.append(path.relative_to(templates))
        return imread(filename, *args, **kwargs)

    def capture():
        nonlocal ticks
        ticks += 1
        assert ticks < 200, f"回放停滞在第 {stage} 格：{logs[-12:]}"
        # 收尾要求画面已经在大厅：这一格等**生产回执**（完成一轮）再换，
        # 不是按抓帧次数倒计时。
        if stage == len(steps) - 1 and any(
            "模式=成就领取 状态=完成一轮" in line for line in logs
        ):
            return lobby.copy()
        return steps[stage][0].copy()

    def click(point):
        nonlocal stage
        assert stage < len(steps), f"收工后仍有点击 {point}：{logs[-8:]}"
        region = steps[stage][1]
        assert region is not None, f"这一格不该有点击 {point}：{logs[-8:]}"
        left, top, right, bottom = region
        assert left <= point[0] <= right and top <= point[1] <= bottom, (
            f"第 {stage} 格点击落点不对 {point}：{logs[-8:]}"
        )
        match = re.search(r"发起点击 动作=(\S+)", logs[-1])
        assert match is not None, logs[-1]
        actions.append(match.group(1))
        clicks.append(point)
        stage += 1

    def unexpected_input(*args):
        pytest.fail(f"非预期窗口输入：{args}")

    runtime = Runtime(
        capture=capture, click=click, back=unexpected_input, swipe=unexpected_input,
        emit=logs.append, monotonic=lambda: ticks * 5.0,
        diagnostic_dir=tmp_path,
    )
    monkeypatch.setattr(runtime, "_write_image", lambda path, frame: None)
    imread = cv2.imread
    monkeypatch.setattr(cv2, "imread", track_read)
    monkeypatch.setattr(matcher, "_TEMPLATE_CACHE", {})
    monkeypatch.setattr(main, "_build_runtime", lambda *args, **kwargs: runtime)

    spec = get_mode("achievement")
    result = main.run_mode(
        spec=spec, dry_run=False, max_cycles=1,
        start_state=spec.default_state, window_backend=backend,
        sleep=lambda _seconds: None, raw_landscape_capture=False,
    )

    assert [line for line in logs if "模式=导航 页面=" in line and "动作=打开快捷菜单" in line]
    assert any("模式=成就领取 状态=导航完成" in line for line in logs)
    assert actions == [
        "打开快捷菜单", "进入成就", "claim-all", "close-reward-popup",
        "switch-class", "switch-class", "switch-class",
    ], actions
    assert len(clicks) == len(steps) - 1
    switch_clicks = [
        point
        for point, name in zip(clicks, actions, strict=True)
        if name == "switch-class"
    ]
    assert len(switch_clicks) == 3
    assert len(set(switch_clicks)) == 3, f"三次切换落在同一个点上：{switch_clicks}"
    assert sum("发起点击 动作=claim-all " in line for line in logs) == 1
    assert sum("发起点击 动作=close-reward-popup " in line for line in logs) == 1
    assert result.completed_cycles == 1
    assert result.note == "成就领取决策 1 次"
    assert result.closeout_warning is None
    assert any("收尾=已回到首页" in line for line in logs)
    assert reads and not [path for path in reads if "pc" in path.parts]


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize(("reading", "expected"), [
    ({"days": 13, "hours": 12, "raw": "剩余 13天 12小时"}, {"hours": 12}),
    ({"days": 11, "minutes": 51, "raw": "剩余 11天 51分"}, {"minutes": 51}),
    ({"ended": True, "raw": "开启其他支线故事"}, {"ended": True}),
])
def test_countdown_normal_entry_reads_and_returns_home(
    monkeypatch, tmp_path, backend, reading, expected
):
    from auto_game_unified.core import countdown
    from auto_game_unified.games.epic7 import side_story as side_story_module
    from auto_game_unified.tests.test_epic7_side_story_countdown import (
        countdown_ended_page, episode_page, list_page, minutes_page, story_hub_page,
    )

    monkeypatch.setenv("EPIC7_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "read_account", lambda frame: None)
    if reading.get("ended"):
        target = countdown_ended_page()
    elif "minutes" in reading:
        target = minutes_page()
    else:
        target = episode_page()
    original_reader = side_story_module.read_period_countdown
    monkeypatch.setattr(
        side_story_module, "read_period_countdown",
        lambda screen: dict(reading) if np.array_equal(screen, target) else original_reader(screen),
    )
    from auto_game_unified.tests.test_navigation import fixture as navigation_fixture
    lobby = navigation_fixture("lobby")
    if "minutes" in reading:
        stages = [lobby, story_hub_page(), list_page(), target, lobby]
    else:
        stages = [
            lobby, story_hub_page(), list_page(), target,
            navigation_fixture("quick_menu_over_lobby"), lobby,
        ]
    stage = 0
    repeats = 0
    clicks = []
    logs = []
    reads = []
    templates = (main.ROOT / "games" / "epic7" / "templates").resolve()

    def capture():
        nonlocal repeats
        if repeats >= 4:
            pytest.fail(f"倒计时回放停在 {stage}，点击={clicks}，日志={logs[-10:]}")
        repeats += 1
        return stages[stage].copy()

    def advance():
        nonlocal stage, repeats
        stage += 1
        repeats = 0

    def click(point):
        assert stage < 5, f"只读巡检在业务页点击：{point}"
        if stage == 3:
            assert "minutes" not in reading and 1780 <= point[0] <= 1930 and 35 <= point[1] <= 165
        elif stage == 4:
            assert 1580 <= point[0] <= 1830 and 850 <= point[1] <= 1070
        clicks.append((stage, point))
        advance()

    def back():
        assert stage == 3, f"非预期返回，阶段={stage}"
        clicks.append((stage, "back"))
        advance()

    def track_read(filename, *args, **kwargs):
        path = Path(filename).absolute()
        if path.is_relative_to(templates):
            reads.append(path.relative_to(templates))
        return imread(filename, *args, **kwargs)

    runtime = Runtime(
        capture=capture, click=click, back=back, emit=logs.append,
        monotonic=lambda: stage + repeats / 4, diagnostic_dir=tmp_path,
    )
    monkeypatch.setattr(runtime, "_write_image", lambda path, frame: None)
    monkeypatch.setattr(main, "_build_runtime", lambda *args, **kwargs: runtime)
    imread = cv2.imread
    monkeypatch.setattr(cv2, "imread", track_read)
    monkeypatch.setattr(matcher, "_TEMPLATE_CACHE", {})

    reported = main.inspect_side_story_countdown(
        window_backend=backend, stop_file=None, sleep=lambda _seconds: None, raw_landscape_capture=False,
    )

    assert reported is not None
    for key, value in expected.items():
        assert reported[key] == value
    assert [item[0] for item in clicks][:3] == [0, 1, 2]
    assert not any("发起点击 动作=start" in line for line in logs)
    (tmp_path / "countdown.log").write_text("\n".join(logs), encoding="utf-8")
    assert any("收尾=已回到首页" in line for line in logs), (tmp_path / "countdown.log")
    stored = countdown.load_countdown()
    if reading.get("ended"):
        assert stored["ended"] is True
    else:
        for key, value in expected.items():
            assert stored[key] == value
    assert reads and not [path for path in reads if "pc" in path.parts]


def _replay_achievement_business_completion(monkeypatch, tmp_path, backend, *, raw, from_lobby):
    """从成就页接力，把 ``test_achievement_reward_segment`` 延伸到业务完成。

    两端使用**同一组**现成真机帧（各自经 ``resolve_template_dir`` 装配，PC 仍不读
    ``pc/`` 覆盖图）：

    * ``page_sim`` —— 开局接力（导航认出已经站在成就页），「全部领取」亮 ⇒ ``claim-all``
    * ``reward_popup_sim`` —— 关掉奖励弹窗
    * ``page_grey_pc`` ×3 —— 逐个切到第 2/3/4 个分类，每次都发出一条 ``switch-class``
    * 第 4 个分类进去之后的落点 —— 状态机在这里判 DONE，随后回大厅

    帧是**输入驱动**的：收到预期点击后才显示下一分类的合成高亮。回放覆盖三条
    ``switch-class`` 动作、高亮确认及完成一轮，各分类内容仍以真机为证。

    夹具缺口与取舍：共享（模拟器）那次录制只有 ``page`` / ``reward_popup`` 两张帧，
    **没有「领完之后」的灰页落点**。这里用仓库里真实录制的 ``page_grey_pc`` 补上，
    它只提供「全部领取已转灰 + 角标」这一业务事实，不伪造任何业务回执。两端账号状态
    前后一致：领完转灰 → 逐类切换 → DONE → 回大厅，没有互相矛盾的回执。
    """
    templates = (main.ROOT / "games" / "epic7" / "templates").resolve()
    sim_dir = main.ROOT / "tests" / "fixtures" / "epic7_achievement"

    def sim_frame(name: str):
        return cv2.cvtColor(
            cv2.imread(str(sim_dir / f"{name}_sim_live_20261109.png")),
            cv2.COLOR_BGR2RGB,
        )

    page = sim_frame("page")
    reward = sim_frame("reward_popup")
    grey = load("page_grey_pc_live_20261108")
    lobby = load("lobby_pc_live_20261108")
    greys = [category_frame(grey, index) for index in range(4)]

    steps = [
        (page, (1696, 1041, 1720, 1065)),        # claim-all（模拟器页）
        (reward, (959, 893, 983, 917)),          # close-reward-popup（模拟器弹窗）
        (greys[0], (83, 332, 99, 348)),          # switch-class → 第 2 个分类
        (greys[1], (83, 452, 99, 468)),          # switch-class → 第 3 个分类
        (greys[2], (83, 572, 99, 588)),          # switch-class → 第 4 个分类
        (greys[3], None),                         # 已收工：只观察
    ]
    if from_lobby:
        steps[:0] = [
            (lobby, (1795, 55, 1985, 165)),
            (load("quick_menu_pc_live_20261108"), (1395, 750, 1485, 850)),
        ]
    clicks = []
    logs = []
    reads = []
    actions = []
    ticks = 0
    stage = 0

    def track_read(filename, *args, **kwargs):
        path = Path(filename).absolute()
        if path.is_relative_to(templates):
            reads.append(path.relative_to(templates))
        return imread(filename, *args, **kwargs)

    def capture():
        nonlocal ticks
        ticks += 1
        assert ticks < 200, f"回放停滞在第 {stage} 格：{logs[-12:]}"
        if stage == len(steps) - 1 and any(
            "模式=成就领取 状态=完成一轮" in line for line in logs
        ):
            return lobby.copy()
        return steps[stage][0].copy()

    def click(point):
        nonlocal stage
        assert stage < len(steps), f"收工后仍有点击 {point}：{logs[-8:]}"
        region = steps[stage][1]
        assert region is not None, f"这一格不该有点击 {point}：{logs[-8:]}"
        left, top, right, bottom = region
        assert left <= point[0] <= right and top <= point[1] <= bottom, (
            f"第 {stage} 格点击落点不对 {point}：{logs[-8:]}"
        )
        match = re.search(r"发起点击 动作=(\S+)", logs[-1])
        assert match is not None, logs[-1]
        actions.append(match.group(1))
        clicks.append(point)
        stage += 1

    def unexpected_input(*args):
        pytest.fail(f"出现预期之外的窗口输入：{args}")

    def physical_click(point):
        logical = frame_geometry.to_legacy_point(point)
        assert logical is not None
        click(logical)

    window = Mock()
    window.capture_content.side_effect = lambda: frame_geometry.render_view(capture())
    window.click_content.side_effect = physical_click
    window.swipe_content.side_effect = unexpected_input
    window.back.side_effect = unexpected_input
    window.wake_content.side_effect = unexpected_input
    monkeypatch.setattr(main, "Epic7PcWindow" if backend == "pc" else "Epic7Window", lambda: window)
    monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main, "_make_stop_requested", lambda *_: lambda: False)
    capture_options = {} if raw is None else {"raw_landscape_capture": raw}
    if raw is False:
        runtime = Runtime(
            capture=lambda: legacy_frame_archive.embed_render_frame(window.capture_content()),
            click=click, swipe=unexpected_input, back=unexpected_input, diagnostic_dir=tmp_path,
        )
    else:
        runtime = main._build_runtime("achievement", dry_run=False, window_backend=backend)
    monkeypatch.setattr(runtime, "_emit", logs.append)
    monkeypatch.setattr(runtime, "_monotonic", lambda: ticks * 5.0)
    monkeypatch.setattr(runtime, "_write_image", lambda path, frame: None)
    imread = cv2.imread
    monkeypatch.setattr(cv2, "imread", track_read)
    monkeypatch.setattr(matcher, "ACTIVE_BACKEND", matcher.ACTIVE_BACKEND)
    monkeypatch.setattr(matcher, "_TEMPLATE_CACHE", {})
    monkeypatch.setattr(main, "_build_runtime", lambda *args, **kwargs: runtime)

    spec = get_mode("achievement")
    if raw:
        def forbid_embedding(*_args):
            pytest.fail("original achievement must not build the old full canvas")

        monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_embedding)
    result = main.run_mode(
        spec=spec, dry_run=False, max_cycles=1,
        start_state=spec.default_state, window_backend=backend,
        sleep=lambda _seconds: None, **capture_options,
    )

    entry_actions = ["打开快捷菜单", "进入成就"] if from_lobby else []
    assert actions == [*entry_actions, "claim-all", "close-reward-popup",
                       "switch-class", "switch-class", "switch-class"], actions
    assert len(clicks) == len(steps) - 1
    switch_clicks = [
        point
        for point, name in zip(clicks, actions, strict=True)
        if name == "switch-class"
    ]
    assert len(set(switch_clicks)) == 3, f"三次切换落在同一个点上：{switch_clicks}"
    assert result.completed_cycles == 1
    assert result.note == "成就领取决策 1 次"
    assert result.closeout_warning is None
    assert any("收尾=已回到首页" in line for line in logs)
    assert sum("发起点击 动作=claim-all " in line for line in logs) == 1
    assert sum("发起点击 动作=close-reward-popup " in line for line in logs) == 1
    assert reads
    assert not [path for path in reads if "pc" in path.parts]
    return tuple(actions), tuple(clicks), result


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize("from_lobby", [False, True], ids=["resume", "lobby"])
def test_achievement_business_completion_offline_replay(monkeypatch, tmp_path, backend, from_lobby):
    with monkeypatch.context() as legacy:
        before = _replay_achievement_business_completion(legacy, tmp_path / "legacy", backend, raw=False, from_lobby=from_lobby)
    with monkeypatch.context() as original:
        after = _replay_achievement_business_completion(original, tmp_path / "original", backend, raw=True, from_lobby=from_lobby)
    assert before == after
