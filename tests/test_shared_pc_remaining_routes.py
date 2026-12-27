# -*- coding: utf-8 -*-
"""§18B remaining-route replays through the real ``main.run_mode`` stack.

Only the Runtime window boundary is replaced.  Recorded frames are held until the
expected input is consumed, so navigation, resume probes, global guards, Runner,
business receipts, transition contracts and closeout remain production code.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from unittest.mock import Mock

import numpy as np
import pytest

from auto_game_unified import main
from auto_game_unified.tests import legacy_frame_archive
from auto_game_unified.tests.fixture_images import read_rgb_fixture
from auto_game_unified.core import frame_geometry, matcher
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.modes import get_mode


FIXTURES = main.ROOT / "tests" / "fixtures"
TEMPLATES = (main.ROOT / "games" / "epic7" / "templates").resolve()
BACKENDS = ("emulator", "pc")

SCREEN = (0, 0, 1982, 1132)
LOBBY_MENU = (1785, 45, 2005, 175)
TAVERN = (1580, 850, 1830, 1070)
QUICK_MENU_BUTTON = (1780, 35, 1930, 165)
SIDE_STORY_ENTRY = (1700, 350, 1900, 520)
HERO_MENU_ENTRY = (1720, 180, 1900, 350)


class EndOfRecordedFrames(BaseException):
    """The next real transition has no recorded frame in this repository."""


@dataclass(frozen=True)
class InputEvent:
    kind: str
    action: str
    region: tuple[int, int, int, int] | None = None
    start: tuple[int, int] | None = None
    end: tuple[int, int] | None = None
    duration_ms: int | None = None


@dataclass(frozen=True)
class Stage:
    name: str
    frame: np.ndarray
    events: tuple[InputEvent, ...] = ()


#: 同一条用例里「同一张录制帧」只解码一份 —— 理由与数值见
#: ``test_shared_pc_business_replay._FRAME_CACHE``：段构造会把同一批帧取两遍
#: （世界首领那条调两次 ``_world_boss_battle()``），而每次解码都是 6.7 MB 的
#: 独立数组。回放只在 ``capture()`` 里 ``.copy()``，没有原地改帧的地方。
_FRAME_CACHE: dict[tuple[str, str], np.ndarray] = {}


@pytest.fixture(autouse=True)
def _fresh_frame_cache():
    _FRAME_CACHE.clear()
    yield
    _FRAME_CACHE.clear()


def _frame(group: str, name: str) -> np.ndarray:
    key = (group, name)
    cached = _FRAME_CACHE.get(key)
    if cached is None:
        cached = read_rgb_fixture(FIXTURES / group / f"{name}.png", crop_to_reference=False)
        _FRAME_CACHE[key] = cached
    return cached


def _click(action: str, region: tuple[int, int, int, int] = SCREEN) -> InputEvent:
    return InputEvent("click", action, region=region)


def _back(action: str = "受控返回大厅") -> InputEvent:
    return InputEvent("back", action)


def _swipe(
    action: str,
    start: tuple[int, int],
    end: tuple[int, int],
    duration_ms: int,
) -> InputEvent:
    return InputEvent(
        "swipe", action, start=start, end=end, duration_ms=duration_ms
    )


def _closeout(terminal: Stage) -> tuple[Stage, ...]:
    return (
        Stage(
            terminal.name,
            terminal.frame,
            (_click("open-quick-menu", QUICK_MENU_BUTTON),),
        ),
        Stage(
            "closeout_quick_menu",
            _frame("epic7_navigation", "quick_menu_over_lobby"),
            (_click("go-tavern", TAVERN),),
        ),
        Stage("closeout_lobby", _frame("epic7_navigation", "lobby")),
    )


def _run_replay(
    monkeypatch,
    tmp_path,
    route: str,
    stages: tuple[Stage, ...],
    *,
    backend: str,
    max_cycles=1,
    original: bool | None = False,
):
    # Decode all fixtures before installing the imread spy.  Only production
    # template reads belong in the evidence ledger.
    for stage in stages:
        assert stage.frame.ndim == 3 and stage.frame.shape[2] == 3

    logs: list[str] = []
    observed: list[tuple[str, str]] = []
    reads: list[Path] = []
    ticks = 0
    stage_index = 0
    event_index = 0

    def capture() -> np.ndarray:
        nonlocal ticks
        ticks += 1
        if stage_index >= len(stages):
            raise EndOfRecordedFrames(
                f"{route}: missing frame after {stages[-1].name}"
            )
        assert ticks < 3500, (
            f"{route}: replay stalled at {stages[stage_index].name}; "
            f"last logs={logs[-12:]}"
        )
        return stages[stage_index].frame.copy()

    def consume(kind: str, action: str, **payload) -> None:
        nonlocal stage_index, event_index
        # Poster actions carry a fingerprint suffix in production logs.
        action = action.split("#", 1)[0]
        if stage_index >= len(stages):
            raise EndOfRecordedFrames(
                f"{route}: unexpected {kind} {action} after {stages[-1].name}"
            )
        stage = stages[stage_index]
        if event_index >= len(stage.events):
            pytest.fail(
                f"{route}: unexpected {kind} {action} on {stage.name}; "
                f"expected terminal/no input; logs={logs[-8:]}"
            )
        expected = stage.events[event_index]
        assert (kind, action) == (expected.kind, expected.action), (
            f"{route}: action order mismatch on {stage.name}: "
            f"got {kind}/{action}, expected {expected.kind}/{expected.action}; "
            f"logs={logs[-20:]}"
        )
        if kind == "click":
            point = payload["point"]
            assert expected.region is not None
            left, top, right, bottom = expected.region
            assert left <= point[0] <= right and top <= point[1] <= bottom, (
                f"{route}: {action} clicked {point}, outside {expected.region} "
                f"on {stage.name}"
            )
        elif kind == "swipe":
            assert payload["start"] == expected.start
            assert payload["end"] == expected.end
            assert payload["duration_ms"] == expected.duration_ms
        observed.append((stage.name, action))
        event_index += 1
        if event_index == len(stage.events):
            stage_index += 1
            event_index = 0

    def action_from_log() -> str:
        match = re.search(r"动作=(\S+)", logs[-1])
        assert match is not None, logs[-1]
        return match.group(1)

    def click(point):
        consume("click", action_from_log(), point=point)

    def back():
        consume("back", action_from_log())

    def swipe(start, end, duration_ms):
        consume(
            "swipe", action_from_log(), start=start, end=end,
            duration_ms=duration_ms,
        )

    if original is not False:
        window = Mock()
        def capture_game():
            frame = capture()
            return frame if frame.shape == (1080, 1920, 3) else frame_geometry.render_view(frame)

        window.capture_content.side_effect = capture_game
        window.capture.side_effect = AssertionError("original route requested legacy backend capture")
        window.click.side_effect = AssertionError("original route requested legacy backend input")

        def reference(point):
            projected = frame_geometry.to_legacy_point(point)
            assert projected is not None
            return projected

        window.click_content.side_effect = lambda point: click(reference(point))
        window.swipe_content.side_effect = lambda a, b, ms: swipe(reference(a), reference(b), ms)
        window.back.side_effect = back
        monkeypatch.setattr(main, "Epic7PcWindow" if backend == "pc" else "Epic7Window", lambda: window)
        monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
        monkeypatch.setattr(main, "_make_stop_requested", lambda *_args: lambda: False)
        real_runtime = main._build_runtime

        def build_runtime(*args, **kwargs):
            if original is True:
                assert kwargs.get("raw_landscape_capture") is True
            runtime = real_runtime(*args, **kwargs)
            monkeypatch.setattr(runtime, "_emit", logs.append)
            monkeypatch.setattr(runtime, "_monotonic", lambda: ticks / 4)
            monkeypatch.setattr(runtime, "_write_image", lambda path, frame: None)
            return runtime

        monkeypatch.setattr(main, "_build_runtime", build_runtime)

        def forbid_canvas(*_args):
            pytest.fail("original route allocated the old canvas")

        monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    else:
        runtime = Runtime(
            capture=capture,
            click=click,
            back=back,
            swipe=swipe,
            emit=logs.append,
            monotonic=lambda: ticks / 4,
            diagnostic_dir=tmp_path,
        )
        monkeypatch.setattr(runtime, "_write_image", lambda path, frame: None)

        monkeypatch.setattr(main, "_build_runtime", lambda *args, **kwargs: runtime)

    register_source = matcher.register_template_source

    def track_read(image, filename):
        path = Path(filename).absolute()
        if path.is_relative_to(TEMPLATES):
            reads.append(path.relative_to(TEMPLATES))
        return register_source(image, filename)

    monkeypatch.setattr(matcher, "register_template_source", track_read)
    monkeypatch.setattr(matcher, "_TEMPLATE_CACHE", {})
    # 依赖透传护栏（2026-12-02）：回放里的等待只能是**虚拟**那一份。
    # 导航器所有的等页面/转场/ESC 收尾都走 `self.sleep`，只要有一个导航器没拿到
    # 这个替身，它就会按真实 `poll_seconds` 睡 —— 这正是世界首领双方用例花掉
    # 40 秒的原因（同一用例全虚拟化后 7 秒，断言一字未改）。
    # 断言盯「传没传」，不盯秒数：机器快慢不该让普通单元测试变红。
    def virtual_sleep(_seconds: float) -> None:
        return None

    navigator_sleeps: list[object] = []
    real_navigator = main.Epic7Navigator

    class RecordingNavigator(real_navigator):  # type: ignore[misc, valid-type]
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            navigator_sleeps.append(self.sleep)

    monkeypatch.setattr(main, "Epic7Navigator", RecordingNavigator)

    spec = get_mode(route)
    result = main.run_mode(
        spec=spec,
        dry_run=False,
        max_cycles=max_cycles,
        start_state=spec.default_state,
        window_backend=backend,
        # 回放不花真实时间等待：虚拟时钟由帧数推进，sleep 不参与任何判断。
        sleep=virtual_sleep,
        **({} if original is None else {'raw_landscape_capture': original}),
    )
    assert navigator_sleeps, f"{route}: 这次回放根本没建导航器，护栏等于没跑"
    assert all(entry is virtual_sleep for entry in navigator_sleeps), (
        f"{route}: 导航器没拿到回放的虚拟等待，仍在按真实间隔睡"
    )
    expected_index = len(stages) - (0 if stages[-1].events else 1)
    assert stage_index == expected_index, (
        f"{route}: replay stopped at {stages[stage_index].name}, "
        f"before all recorded inputs were consumed; result={result}; "
        f"logs={logs[-20:]}"
    )
    assert reads, f"{route}: production read no templates"
    overlays = [
        path for path in reads
        if "pc" in {part.casefold() for part in path.parts}
    ]
    assert overlays == [], f"{route}: shared run read pc/ overlays: {overlays}"
    assert result.closeout_warning is None
    assert any("收尾=已回到首页" in line for line in logs)
    return result, logs, observed, reads


@pytest.mark.parametrize("backend", BACKENDS)
def test_story_default_resume_completion_receipt(monkeypatch, tmp_path, backend):
    stages = (
        Stage(
            "story_complete",
            _frame("epic7_story", "complete"),
            (_click("complete", (600, 700, 1400, 850)),),
        ),
    ) + _closeout(Stage("story_next_stage", _frame("epic7_story", "next_stage")))

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "story", stages, backend=backend
    )
    assert result.completed_cycles == 1
    assert [action for _, action in observed] == [
        "complete", "open-quick-menu", "go-tavern",
    ]
    assert any("下一关入口" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
def test_knights_donation_default_support_and_weekly_receipts(
    monkeypatch, tmp_path, backend
):
    """骑士团捐赠：**大厅 → 快捷菜单 → 骑士团** → 请求支援 → 支援成员 → 每周任务 → 回大厅。

    前两格是本轮补的生产导航（此前这条回放直接从骑士团主页起跑，等于跳过了「怎么进去」）。
    """
    stages = (
        Stage(
            "lobby",
            _frame("epic7_navigation", "lobby"),
            (_click("打开快捷菜单", LOBBY_MENU),),
        ),
        Stage(
            "quick_menu",
            _frame("epic7_navigation", "quick_menu_over_lobby"),
            (_click("进入骑士团", (1540, 540, 1690, 690)),),
        ),
        Stage(
            "guild_home",
            _frame("epic7_knights_donation", "guild_home_with_dot"),
            (_click("open-activity", (40, 450, 250, 650)),),
        ),
        Stage(
            "support_page",
            _frame("epic7_knights_donation", "support_page"),
            (_click("request-support", (1450, 120, 1800, 260)),),
        ),
        Stage(
            "request_popup",
            _frame("epic7_knights_donation", "request_popup"),
            (_click("select-flower", (1450, 500, 1750, 750)),),
        ),
        Stage(
            "request_popup_selected",
            _frame("epic7_knights_donation", "request_popup_selected"),
            (_click("confirm-request", (1400, 850, 1650, 1030)),),
        ),
        Stage(
            "request_receipt",
            _frame("epic7_knights_donation", "support_page_two_buttons"),
            (_click("support-one", (1550, 730, 1800, 800)),),
        ),
        Stage(
            "support_confirm_again",
            _frame("epic7_knights_donation", "support_confirm"),
            (_click("confirm-support", (850, 680, 1250, 900)),),
        ),
        Stage(
            "reward_popup",
            _frame("epic7_knights_donation", "reward_popup"),
            (_click("dismiss-reward", (750, 350, 1150, 500)),),
        ),
        Stage(
            "weekly_claimable",
            _frame("epic7_knights_donation", "weekly_tasks_claimable"),
            (_click("claim-milestone", (900, 230, 1300, 400)),),
        ),
        Stage(
            "weekly_claimed",
            _frame("epic7_knights_donation", "weekly_tasks_claimed"),
            (_back(),),
        ),
        Stage(
            "knights_after_activity",
            _frame("epic7_knights_donation", "guild_home_no_dot"),
            (_back(),),
        ),
        Stage("knights_lobby", _frame("epic7_navigation", "lobby")),
    )

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "knights_donation", stages, backend=backend, original=None
    )
    assert result.completed_cycles == 1
    assert result.resource_exhausted is False
    assert result.note and "支援与每周任务巡检结束" in result.note
    assert [action for _, action in observed] == [
        "打开快捷菜单", "进入骑士团",
        "open-activity", "request-support", "select-flower",
        "confirm-request", "support-one", "confirm-support",
        "dismiss-reward", "claim-milestone", "受控返回大厅", "受控返回大厅",
    ]
    assert sum("完成=confirm-support" in line for line in logs) == 1


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("original", (False, True), ids=("legacy", "original"))
def test_moonlight_theater_default_no_ticket_cancel_and_closeout(
    monkeypatch, tmp_path, backend, original
):
    stages = (
        Stage(
            "lobby",
            _frame("epic7_navigation", "lobby"),
            (_click("进入支线故事", SIDE_STORY_ENTRY),),
        ),
        Stage(
            "theater_entry",
            _frame("epic7_moonlight_theater", "entry_side_story"),
            (_click("open-theater", (1500, 350, 1850, 650)),),
        ),
        Stage(
            "theater_list_sweep",
            _frame("epic7_moonlight_theater", "list_no_free"),
            (_click("prev-theater", (400, 430, 650, 680)),),
        ),
        Stage(
            "theater_list_enter",
            _frame("epic7_moonlight_theater", "list_no_free"),
            (_click("enter-theater", (1350, 850, 1800, 1050)),),
        ),
        Stage(
            "purchase_popup",
            _frame("epic7_moonlight_theater", "purchase"),
            (_click("cancel-purchase", (500, 700, 900, 950)),),
        ),
        Stage(
            "theater_list_next",
            _frame("epic7_moonlight_theater", "list_no_free"),
            (_click("next-theater", (1300, 450, 1600, 650)),),
        ),
    ) + _closeout(
        Stage(
            "theater_list_finished",
            _frame("epic7_moonlight_theater", "list_no_free"),
        )
    )

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "moonlight_theater", stages,
        backend=backend, original=original, max_cycles=None,
    )
    assert result.completed_cycles == 0
    assert result.resource_exhausted is True
    assert [action for _, action in observed] == [
        "进入支线故事", "open-theater", "prev-theater", "enter-theater",
        "cancel-purchase", "next-theater", "open-quick-menu", "go-tavern",
    ]
    assert "accept-ticket" not in [action for _, action in observed]
    assert any("达到列表停止条件；本轮巡检结束" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("original", (False,), ids=("legacy",))
def test_moonlight_theater_default_free_ticket_watch_and_reward_receipt(
    monkeypatch, tmp_path, backend, original
):
    """月光剧场有票时：进剧场 → 观看 → 剧情 → CLEAR → 领奖 → 关弹窗 → 离开 → 回大厅。

    与上一条（无票取消路径）互补：这条走的是"有免费票"的主干，``completed_cycles=1``
    由真实状态机在「离开剧场」那一步给出。
    """
    stages = (
        Stage(
            "lobby",
            _frame("epic7_navigation", "lobby"),
            (_click("进入支线故事", SIDE_STORY_ENTRY),),
        ),
        Stage(
            "theater_entry",
            _frame("epic7_moonlight_theater", "entry_side_story"),
            (_click("open-theater", (1500, 350, 1850, 650)),),
        ),
        Stage(
            "theater_list_free",
            _frame("epic7_moonlight_theater", "list_free"),
            (_click("prev-theater", (400, 430, 650, 680)),),
        ),
        Stage(
            "theater_list_free_leftmost",
            _frame("epic7_moonlight_theater", "list_free"),
            (_click("enter-theater", (1350, 850, 1800, 1050)),),
        ),
        Stage(
            "theater_episode_fresh",
            _frame("epic7_moonlight_theater", "episode_fresh"),
            (_click("watch-episode", (1100, 980, 1330, 1120)),),
        ),
        Stage(
            "theater_story",
            _frame("epic7_moonlight_theater", "story"),
            (_click("advance-story", (600, 900, 950, 1100)),),
        ),
        Stage(
            "theater_story_b",
            _frame("epic7_moonlight_theater", "story_b"),
            (_click("advance-story", (600, 900, 950, 1100)),),
        ),
        Stage(
            "theater_clear",
            _frame("epic7_moonlight_theater", "clear"),
            (_click("advance-clear", (600, 900, 950, 1100)),),
        ),
        Stage(
            "theater_episode_reward",
            _frame("epic7_moonlight_theater", "episode_reward"),
            (_click("claim-reward", (1200, 880, 1420, 990)),),
        ),
        Stage(
            "theater_reward_popup",
            _frame("epic7_moonlight_theater", "reward_popup"),
            (_click("close-reward", (880, 790, 1060, 900)),),
        ),
    ) + _closeout(
        # 关闭奖励弹窗后记入本轮观览处理进度，画面停在分集页。
        Stage(
            "theater_after_reward",
            _frame("epic7_moonlight_theater", "episode_claimed"),
        )
    )

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "moonlight_theater", stages,
        backend=backend, original=original, max_cycles=1,
    )
    assert result.completed_cycles == 1
    assert [action for _, action in observed] == [
        "进入支线故事", "open-theater", "prev-theater", "enter-theater",
        "watch-episode", "advance-story", "advance-story", "advance-clear",
        "claim-reward", "close-reward", "open-quick-menu", "go-tavern",
    ]
    assert any("模式=月光剧场 观览处理记账=第 1 幕" in line for line in logs)
    assert any("收尾=已回到首页" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
def test_labyrinth_stone_default_real_purchase_and_giveup_receipt(
    monkeypatch, tmp_path, backend
):
    pytest.skip(
        "缺少迷宫商店真实滚动后的序列帧：现有 shop_mostly_bought 只能证明购买后售罄，"
        "重复它无法满足 scroll-shop 的页内视觉证据；不能用静态帧伪造三次滚动回执"
    )


@pytest.mark.parametrize("backend", BACKENDS)
def test_side_story_default_exhausted_entry_terminal(monkeypatch, tmp_path, backend):
    stages = _closeout(
        Stage(
            "exhausted_prep",
            _frame("epic7_side_story", "exhausted_prep"),
        )
    )
    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "side_story", stages,
        backend=backend, max_cycles=None,
    )
    assert result.completed_cycles == 0
    assert result.resource_exhausted is True
    assert [action for _, action in observed] == ["open-quick-menu", "go-tavern"]
    assert any("次数已用尽" in line or "可入场次数已全部耗尽" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
def test_expedition_default_empty_posters_terminal(monkeypatch, tmp_path, backend):
    stages = (
        Stage(
            "empty_posters",
            _frame("epic7_expedition", "empty_posters_live"),
            (_back(),),
        ),
        Stage("expedition_home", _frame("epic7_expedition", "home"), (_back(),)),
    ) + _closeout(
        Stage("expedition_season", _frame("epic7_navigation", "expedition_season_menu"))
    )
    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "expedition", stages,
        backend=backend, max_cycles=None,
    )
    assert result.completed_cycles == 0
    assert result.resource_exhausted is True
    assert [action for _, action in observed] == [
        "受控返回大厅", "受控返回大厅", "open-quick-menu", "go-tavern",
    ]
    assert any("没有可用的通缉传单" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
def test_arena_default_result_confirmation_receipt(monkeypatch, tmp_path, backend):
    stages = (
        Stage(
            "arena_result",
            _frame("epic7_arena", "result"),
            (_click("confirm-result", (1550, 900, 1820, 1080)),),
        ),
    ) + _closeout(Stage("arena_list", _frame("epic7_arena", "list")))

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "arena", stages, backend=backend
    )
    assert result.completed_cycles == 1
    assert result.outcome_summary and "胜" in result.outcome_summary
    assert [action for _, action in observed] == [
        "confirm-result", "open-quick-menu", "go-tavern",
    ]
    assert any("对手列表" in line for line in logs)


def _world_boss_battle() -> tuple[Stage, ...]:
    reward = _frame("epic7_world_boss", "level_reward")
    result = _frame("epic7_world_boss", "battle_result")
    return (
        Stage(
            "world_boss_team_select",
            _frame("epic7_world_boss", "team_select"),
            (_click("build-team", (1570, 980, 1690, 1090)),),
        ),
        Stage(
            "world_boss_team_config",
            _frame("epic7_world_boss", "team_config"),
            (_click("auto-configure", (180, 970, 320, 1090)),),
        ),
        Stage(
            "world_boss_team_configured",
            _frame("epic7_world_boss", "team_config_configured"),
            (_click("battle-start", (1310, 970, 1440, 1100)),),
        ),
        Stage(
            "world_boss_battle_skip",
            _frame("epic7_world_boss", "battle_live_skip"),
            (_click("skip-battle", (1570, 45, 1690, 155)),),
        ),
        Stage(
            "world_boss_result_open_reward",
            result,
            (_click("open-level-reward", (1660, 970, 1800, 1100)),),
        ),
        Stage(
            "world_boss_level_reward",
            reward,
            (_click("open-all-chests", (890, 930, 1030, 1060)),),
        ),
        Stage(
            "world_boss_level_reward_opened",
            _frame("epic7_world_boss", "level_reward_opened_pc_live_20261205"),
            (_click("confirm-level-reward", (890, 930, 1030, 1060)),),
        ),
        Stage(
            "world_boss_result_confirm",
            result,
            (_click("confirm-result", (1660, 970, 1800, 1100)),),
        ),
    )


@pytest.mark.parametrize("backend", BACKENDS)
def test_world_boss_default_two_battle_receipts(monkeypatch, tmp_path, backend):
    stages = (
        Stage(
            "lobby",
            _frame("epic7_navigation", "lobby"),
            (_click("打开快捷菜单", LOBBY_MENU),),
        ),
        Stage(
            "quick_menu",
            _frame("epic7_navigation", "quick_menu_over_lobby"),
            (_click("进入骑士团", (1540, 540, 1690, 690)),),
        ),
        Stage(
            "knights_home",
            _frame("epic7_world_boss", "knights_home"),
            (_click("进入世界首领战", (370, 620, 530, 770)),),
        ),
        Stage(
            "world_boss_home_two_attempts",
            _frame("epic7_world_boss", "worldboss_home_2of2_live_20261127"),
            (_click("open-team-select", (1710, 990, 1840, 1110)),),
        ),
    ) + _world_boss_battle() + (
        Stage(
            "world_boss_home_one_attempt",
            _frame("epic7_world_boss", "worldboss_home"),
            (_click("open-team-select", (1710, 990, 1840, 1110)),),
        ),
    ) + _world_boss_battle() + (
        Stage(
            "world_boss_home_exhausted",
            _frame("epic7_world_boss", "worldboss_home_exhausted"),
            (_back(),),
        ),
        Stage("knights_home", _frame("epic7_world_boss", "knights_home"), (_back(),)),
        Stage("closeout_lobby", _frame("epic7_navigation", "lobby")),
    )

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "world_boss", stages, backend=backend, original=True
    )
    assert result.completed_cycles == 2
    assert result.resource_exhausted is True
    assert result.natural_end is True
    assert result.note == "完成首领战 2 场"
    assert [action for _, action in observed].count("confirm-result") == 2
    assert [action for _, action in observed].count("open-all-chests") == 2
    assert [action for _, action in observed].count("confirm-level-reward") == 2
    assert any("停止=今日次数已用完" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
def test_tower_default_conquered_terminal(monkeypatch, tmp_path, backend):
    stages = (
        Stage("tower_conquered", _frame("epic7_tower", "conquered"), (_back(),)),
    ) + _closeout(Stage("tower_home", _frame("epic7_tower", "home")))
    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "tower", stages,
        backend=backend, max_cycles=None, original=None,
    )
    assert result.completed_cycles == 0
    assert result.resource_exhausted is True
    assert [action for _, action in observed] == [
        "受控返回大厅", "open-quick-menu", "go-tavern",
    ]
    assert any("征服欧多马顿塔" in line or "已经征服" in line for line in logs)


@pytest.mark.parametrize("backend", ["emulator"])
def test_hero_synthesis_default_verified_empty_scan(monkeypatch, tmp_path, backend):
    """英雄合成的空扫描默认闭环（**只有模拟器**）。

    PC 侧 2026-12-01 起改判为「本路线不可用」：共享素材里没有列表页的满 SSS 判据图，
    缺了它列表页上的 SSS 英雄会被当材料合掉（不可逆），所以正常入口在装配期就失败
    关闭，见下一条 `test_hero_synthesis_pc_normal_entry_is_refused_before_any_frame`。
    """
    stages = (
        Stage(
            "lobby",
            _frame("epic7_navigation", "lobby"),
            (_click("打开快捷菜单", LOBBY_MENU),),
        ),
        Stage(
            "quick_menu",
            _frame("epic7_navigation", "quick_menu_over_lobby"),
            (_click("进入英雄列表", HERO_MENU_ENTRY),),
        ),
        Stage(
            "hero_list",
            _frame("epic7_hero", "list_end_of_cards"),
            (_click("open_filter", (1450, 120, 1650, 280)),),
        ),
        Stage(
            "filter_open",
            _frame("epic7_hero", "filter_open"),
            (_click("select_grade_sort", (1500, 250, 1700, 330)),),
        ),
        Stage(
            "hero_list_after_sort",
            _frame("epic7_hero", "list_unfiltered"),
            (_click("open_filter", (1450, 120, 1650, 280)),),
        ),
        Stage(
            "filter_grade_sort",
            _frame("epic7_hero", "filter_open_star3_grade_sort"),
            (_click("close_filter", (1450, 120, 1650, 280)),),
        ),
    ) + _closeout(Stage("hero_list_end", _frame("epic7_hero", "list_end_of_cards")))

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "hero_synthesis", stages, backend=backend
    )
    assert result.completed_cycles == 1
    assert result.resource_exhausted is False
    assert [action for _, action in observed] == [
        "打开快捷菜单",
        "进入英雄列表",
        "open_filter",
        "select_grade_sort",
        "open_filter",
        "close_filter",
        "open-quick-menu",
        "go-tavern",
    ]
    assert not any("confirm_synthesis" in line or "confirm_transmit" in line for line in logs)


@pytest.mark.parametrize("backend", ("emulator", "pc"))
@pytest.mark.parametrize("synthesize", (False,), ids=("empty",))
def test_hero_synthesis_original_scan_and_receipt(monkeypatch, tmp_path, backend, synthesize):
    replay_hero_synthesis(monkeypatch, tmp_path, backend, synthesize=synthesize, raw=True)


def replay_hero_synthesis(monkeypatch, tmp_path, backend, *, synthesize, raw):
    from auto_game_unified.tests.test_shared_pc_business_replay import (
        Stage,
        _click,
        _closeout,
        _run_replay as run_original,
    )

    def forbid(_frame):
        pytest.fail("hero route rebuilt the old canvas")

    if raw is True:
        monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid)
    stages = (
        Stage(
            "lobby",
            _frame("epic7_navigation", "lobby"),
            (_click("打开快捷菜单", LOBBY_MENU),),
        ),
        Stage(
            "quick_menu",
            _frame("epic7_navigation", "quick_menu_over_lobby"),
            (_click("进入英雄列表", HERO_MENU_ENTRY),),
        ),
        Stage(
            "hero_list",
            _frame("epic7_hero", "list_reddot" if synthesize else "list_end_of_cards"),
            (_click("open_filter", (1450, 120, 1650, 280)),),
        ),
        Stage(
            "filter_open",
            _frame("epic7_hero", "filter_open"),
            (_click("select_grade_sort", (1500, 250, 1700, 330)),),
        ),
        Stage(
            "hero_list_after_sort",
            _frame("epic7_hero", "list_unfiltered"),
            (_click("open_filter", (1450, 120, 1650, 280)),),
        ),
        Stage(
            "filter_grade_sort",
            _frame("epic7_hero", "filter_open_star3_grade_sort"),
            (_click("close_filter", (1450, 120, 1650, 280)),),
        ),
    )
    if synthesize:
        from auto_game_unified.tests.test_hero_synthesis import imprint_one_remaining_after_add

        def observed_stage(name, action, bounds):
            return Stage(name, _frame("epic7_hero", name), (_click(action, bounds),))

        stages += (
            observed_stage("list_reddot", "open_imprint", (1000, 900, 1210, 1100)),
            observed_stage("imprint_up_cards_no_sss", "add_material_0_2", (1590, 390, 1820, 510)),
            Stage(
                "imprint_one_remaining",
                imprint_one_remaining_after_add(),
                (_click("add_material_1_1", (1570, 390, 1850, 730)),),
            ),
            observed_stage("imprint_added", "start_synthesis", (900, 990, 1410, 1120)),
            observed_stage("synth_confirm", "confirm_synthesis", (900, 690, 1350, 850)),
            observed_stage("imprint_result_popup", "close_imprint_result", (830, 760, 1140, 920)),
            observed_stage("imprint_after_synth", "back_to_list", (0, 35, 180, 150)),
        )
    stages += _closeout(Stage("hero_list_end", _frame("epic7_hero", "list_end_of_cards")))

    result, logs, observed, _ = run_original(
        monkeypatch, tmp_path, "hero_synthesis", stages, backend=backend,
        runtime_content_capture=True, raw_landscape_capture=raw,
    )
    assert result.completed_cycles == 1
    assert result.resource_exhausted is False
    assert [action for _, action in observed] == [
        "打开快捷菜单",
        "进入英雄列表",
        "open_filter",
        "select_grade_sort",
        "open_filter",
        "close_filter",
        *(
            (
                "open_imprint", "add_material_0_2", "add_material_1_1", "start_synthesis",
                "confirm_synthesis", "close_imprint_result", "back_to_list",
            ) if synthesize else ()
        ),
        "open-quick-menu",
        "go-tavern",
    ]
    assert not any("confirm_transmit" in line for line in logs)


def test_hero_synthesis_pc_normal_entry_assembles_and_classifies_unknown(monkeypatch):
    """2026-12-01：PC 放开后用共享徽章判据：普通英雄可合成、满 SSS 跳过、拿不准则停。"""
    from auto_game_unified.games.epic7.hero_vision import SafetyClass
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    spec = get_mode("hero_synthesis")
    root = resolve_template_dir(main.ROOT / "games" / "epic7" / "templates", "pc")
    machine = spec.build_machine(root, spec.default_state)

    assert machine._classify_current_hero(
        _frame("epic7_hero_pc", "list_reddot_pc_live_20261108")
    ) is SafetyClass.NON_SSS
    assert machine._classify_current_hero(
        _frame("epic7_hero", "list_grey_3s")
    ) is SafetyClass.SSS
    assert machine._classify_current_hero(
        _frame("epic7_hero_pc", "imprint_max_level_pc_live_20261108")
    ) is SafetyClass.UNKNOWN
