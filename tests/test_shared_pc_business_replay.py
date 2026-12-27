# -*- coding: utf-8 -*-
"""§18B shared-template business replays through the real ``main.run_mode`` stack.

Only the Runtime window boundary is replaced.  Frames are held until the expected
input arrives, so navigation, the global popup guard, Runner, state machine,
business receipts and closeout all consume the recorded frames in production order.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
import re
from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from auto_game_unified import main
from auto_game_unified.tests import legacy_frame_archive
from auto_game_unified.core import frame_geometry, matcher
from auto_game_unified.core.runtime import PurchaseReceiptUnclear, Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.core.vision_session import current_tracker
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.tests.fixture_images import ARCHIVED_BATTLE_CONTROLS, read_rgb_fixture


FIXTURES = main.ROOT / "tests" / "fixtures"
TEMPLATES = (main.ROOT / "games" / "epic7" / "templates").resolve()
BACKENDS = ("emulator", "pc")

# Regions are the production control regions, with only a small anti-aliasing margin.
LOBBY_MENU = (1785, 45, 2005, 175)
SANCTUARY_ENTRY = (55, 285, 125, 395)
PET_ENTRY = (1530, 350, 1710, 525)
CRAFT_ENTRY = (1740, 545, 1890, 710)
TAVERN = (1580, 850, 1830, 1070)
QUICK_MENU_BUTTON = (1780, 35, 1930, 165)
STORY_BUTTON = (1440, 985, 1875, 1105)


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
    # 等待型分段：这一页的生产合同就是「不点、只等」—— 自动战斗页（自动已开）、
    # 转场中间帧、结算/奖励等待。抓够 ``wait_captures`` 次就自动换下一帧。
    #
    # ⚠️ 只允许用在**合同等于等待**的页面上：任何需要点击的页面都必须写成
    # ``events``，否则「抓帧推进」就成了绕过操作的捷径。等待段一律不许声明窗口
    # 输入（构造时就断言），跑到一半收到点击/滑动/返回直接判失败。
    wait_captures: int = 0


#: 同一条用例里「同一张录制帧」只解码一份（2026-12-02 实测）。
#:
#: 段构造会把同一批帧取两遍：世界首领那条用例调两次 ``_world_boss_battle()``，
#: ``_closeout()`` 又会再取一次大厅页。而 ``read_rgb_fixture`` 每次都给一份拷贝
#: （1982x1132 RGB ≈ 6.7 MB），于是同一张图会在内存里同时存在两三份 ——
#: 世界首领双方那条因此到 423 MiB，是那一轮全量峰值的唯一来源。
#:
#: 共用是安全的：回放只在 ``capture()`` 里 ``.copy()`` 交给消费者，没有任何地方
#: 原地改录制帧（``grep stage.frame[`` 为空）。缓存按用例清空，不跨用例常驻。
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
        cached = read_rgb_fixture(FIXTURES / group / f"{name}.png")
        _FRAME_CACHE[key] = cached
    return cached


def _click(action: str, region: tuple[int, int, int, int]) -> InputEvent:
    return InputEvent("click", action, region=region)


def _back(action: str) -> InputEvent:
    return InputEvent("back", action)


def _closeout(terminal: Stage) -> tuple[Stage, ...]:
    """Recorded common UI pages: terminal -> quick menu -> tavern -> lobby."""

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


def _lobby_entry(target: Stage, *, region: tuple[int, int, int, int]) -> tuple[Stage, ...]:
    return (
        Stage(
            "lobby",
            _frame("epic7_navigation", "lobby"),
            (_click("进入圣域" if region == SANCTUARY_ENTRY else
                    "进入宠物小屋" if region == PET_ENTRY else
                    "进入钢铁工坊", region),),
        ),
        target,
    )


def _quick_menu_entry(target: Stage, *, region: tuple[int, int, int, int]) -> tuple[Stage, ...]:
    action = "进入宠物小屋" if region == PET_ENTRY else "进入钢铁工坊"
    return (
        Stage(
            "lobby",
            _frame("epic7_navigation", "lobby"),
            (_click("打开快捷菜单", LOBBY_MENU),),
        ),
        Stage(
            "quick_menu",
            _frame("epic7_navigation", "quick_menu_over_lobby"),
            (_click(action, region),),
        ),
        target,
    )


def _run_replay(
    monkeypatch,
    tmp_path,
    route: str,
    stages: tuple[Stage, ...],
    *,
    backend: str,
    max_cycles=1,
    expect_closeout: bool = True,
    runtime_content_capture: bool = False,
    raw_landscape_capture: bool | None = False,
    params=None,
):
    # Decode every fixture before installing the imread spy: only production
    # template reads belong in the evidence ledger.
    for stage in stages:
        assert stage.frame.ndim == 3 and stage.frame.shape[2] == 3
        assert not (stage.wait_captures and stage.events), (
            f"{route}: 等待型分段 {stage.name} 不许声明窗口输入"
        )

    logs: list[str] = []
    observed: list[tuple[str, str]] = []
    reads: list[Path] = []
    shop_capture_stages: list[str] = []
    ticks = 0
    stage_index = 0
    event_index = 0
    waits: dict[str, int] = {}

    def capture() -> np.ndarray:
        nonlocal ticks, stage_index, event_index
        tracker = current_tracker()
        assert tracker is not None and runtime.vision_tracker is tracker
        ticks += 1
        if stage_index >= len(stages):
            raise EndOfRecordedFrames(
                f"{route}: missing frame after {stages[-1].name}"
            )
        assert ticks < 2500, (
            f"{route}: replay stalled at {stages[stage_index].name}; "
            f"last logs={logs[-12:]}"
        )
        stage = stages[stage_index]
        frame = stage.frame.copy()
        if stage.wait_captures:
            waits[stage.name] = waits.get(stage.name, 0) + 1
            if waits[stage.name] >= stage.wait_captures:
                stage_index += 1
                event_index = 0
        return frame

    def consume(kind: str, action: str, **payload) -> None:
        nonlocal stage_index, event_index
        if stage_index >= len(stages):
            raise EndOfRecordedFrames(
                f"{route}: unexpected {kind} {action} after {stages[-1].name}"
            )
        stage = stages[stage_index]
        if event_index >= len(stage.events):
            note = "等待型分段（合同=不点只等）" if stage.wait_captures else "终点页"
            pytest.fail(
                f"{route}: {note} {stage.name} 收到窗口输入 {kind}/{action}; "
                f"logs={logs[-8:]}"
            )
        expected = stage.events[event_index]
        assert (kind, action) == (expected.kind, expected.action), (
            f"{route}: action order mismatch on {stage.name}: "
            f"got {kind}/{action}, expected {expected.kind}/{expected.action}"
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

    if runtime_content_capture:
        # Replace only the device boundary. Archive frames are cropped to
        # physical pixels, as supplied by real PC and emulator backends.
        window = Mock()
        window.capture_content.side_effect = lambda: frame_geometry.render_view(capture())
        window.capture.side_effect = AssertionError("route requested legacy backend capture")
        # The fixture assertions describe the same controls in their archival
        # coordinates; invert only at the test boundary, never inside a route.
        def reference(point):
            projected = frame_geometry.to_legacy_point(point)
            assert projected is not None
            return projected

        window.click_content.side_effect = lambda point: click(reference(point))
        window.swipe_content.side_effect = lambda a, b, ms: swipe(reference(a), reference(b), ms)
        window.back.side_effect = back
        # Archived frames model the same original RGB content for both capture
        # paths. Raw transport qualification and bound inputs are tested separately.
        def shop_capture(check_stop):
            check_stop()
            if stage_index < len(stages):
                shop_capture_stages.append(stages[stage_index].name)
            return frame_geometry.render_view(capture())

        def shop_click(point, check_stop):
            check_stop()
            click(reference(point))

        def shop_swipe(a, b, ms, check_stop):
            check_stop()
            swipe(reference(a), reference(b), ms)

        def shop_back(check_stop):
            check_stop()
            back()

        window.capture_shop_trial.side_effect = shop_capture
        window.click_shop_trial.side_effect = shop_click
        window.swipe_shop_trial.side_effect = shop_swipe
        window.back_shop_trial.side_effect = shop_back
        for name in ("click", "swipe", "wake", "wake_content"):
            getattr(window, name).side_effect = AssertionError(f"unexpected backend dispatch: {name}")
        monkeypatch.setattr(main, "Epic7PcWindow" if backend == "pc" else "Epic7Window", lambda: window)
        monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
        monkeypatch.setattr(main, "_make_stop_requested", lambda *_args: lambda: False)
        real_build_runtime = main._build_runtime

        def build_replay_runtime(*args, **kwargs):
            nonlocal runtime
            if raw_landscape_capture is None:
                assert "raw_landscape_capture" not in kwargs or kwargs["raw_landscape_capture"] is True
            else:
                assert kwargs.get("raw_landscape_capture", False) is raw_landscape_capture
            if raw_landscape_capture is False:
                # 归档截图与预期动作共用参考坐标，仅在回放端装配。
                runtime = Runtime(
                    capture=lambda: legacy_frame_archive.embed_render_frame(window.capture_content()),
                    click=click, swipe=swipe, back=back, diagnostic_dir=tmp_path,
                )
            else:
                runtime = real_build_runtime(*args, **kwargs)
            monkeypatch.setattr(runtime, "_monotonic", lambda: ticks / 4)
            monkeypatch.setattr(runtime, "_emit", logs.append)
            monkeypatch.setattr(runtime, "_write_image", lambda path, frame: None)
            return runtime
    else:
        assert not raw_landscape_capture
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

        def build_replay_runtime(*_args, **_kwargs):
            return runtime

    imread = cv2.imread

    def track_read(filename, *args, **kwargs):
        path = Path(filename).absolute()
        if path.is_relative_to(TEMPLATES):
            reads.append(path.relative_to(TEMPLATES))
        return imread(filename, *args, **kwargs)

    monkeypatch.setattr(cv2, "imread", track_read)
    monkeypatch.setattr(matcher, "_TEMPLATE_CACHE", {})
    monkeypatch.setattr(main, "_build_runtime", build_replay_runtime)

    spec = get_mode(route)
    if spec.emulator_raw_capture_trial_env is not None:
        monkeypatch.delenv(spec.emulator_raw_capture_trial_env, raising=False)
    result = main.run_mode(
        spec=spec,
        dry_run=False,
        max_cycles=max_cycles,
        start_state=spec.default_state,
        window_backend=backend,
        **({} if raw_landscape_capture is None else {"raw_landscape_capture": raw_landscape_capture}),
        params=params,
        # 回放不花真实时间等待：虚拟时钟由帧数推进，sleep 不参与任何判断。
        sleep=lambda _seconds: None,
    )
    if runtime_content_capture:
        assert window.capture_content.call_count + window.capture_shop_trial.call_count == ticks
        # None omits the option and exercises the production original-frame default.
        # False explicitly selects the historical archive path.
        if route == "shop_refresh" and backend == "emulator" and raw_landscape_capture is not False:
            assert window.capture_shop_trial.call_count > 0
            assert set(shop_capture_stages) <= {"top", "moving", "bottom"}
            assert window.capture_content.call_count > 0
        else:
            window.capture_shop_trial.assert_not_called()
        window.capture.assert_not_called()
    expected_index = len(stages) - (0 if stages[-1].events else 1)
    assert stage_index == expected_index, (
        f"{route}: replay stopped at {stages[stage_index].name}, "
        f"before all recorded inputs were consumed; logs={logs[-20:]}"
    )
    assert reads, f"{route}: production read no templates"
    overlays = [
        path for path in reads
        if "pc" in {part.casefold() for part in path.parts}
    ]
    assert overlays == [], f"{route}: PC run read pc/ overlays: {overlays}"
    if expect_closeout:
        assert result.closeout_warning is None
    return result, logs, observed, reads


@pytest.mark.parametrize("backend", BACKENDS)
def test_explicit_original_runtime_excludes_padding_and_rejects_wrong_domain(monkeypatch, tmp_path, backend):
    original = frame_geometry.render_view(_frame("epic7_sanctuary", "home")).copy()

    def reject_embed(_frame):
        pytest.fail("explicit original Runtime allocated a full padded canvas")

    window = Mock()
    window.capture_content.return_value = original
    monkeypatch.setattr(main, "Epic7PcWindow" if backend == "pc" else "Epic7Window", lambda: window)
    monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main, "_make_stop_requested", lambda *_args: None)
    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", reject_embed)
    runtime = main._build_runtime(
        "sanctuary", dry_run=False, window_backend=backend, raw_landscape_capture=True,
    )
    assert runtime.capture() is original
    runtime.click((90, 260), "原图点直达", content_pixels=True)
    window.click_content.assert_called_once_with((90, 260))
    for shape in ((1132, 1982, 3), (1920, 1080, 3)):
        window.capture_content.return_value = np.zeros(shape, dtype=np.uint8)
        with pytest.raises(SceneEvidenceUnconfirmed, match="原图取图通道"):
            runtime.capture()
    window.capture.assert_not_called()
    assert window.click_content.call_count == 1


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("route", ["labyrinth_stone", "world_boss", "story"])
def test_sample_default_and_explicit_original_assembly(monkeypatch, tmp_path, backend, route):
    """Both entry forms select the same native runtime and registered route factory.

    Full business execution, including actions, receipts and closeout, belongs
    to the corresponding default-cutover replay. Stop at the factory boundary
    here, after checking the real runtime assembly.
    """
    class ReachedNativeFactory(Exception):
        pass

    spec = get_mode(route)
    assert callable(spec.build_content_machine)
    old_factory = Mock(side_effect=AssertionError("selected old route factory"))
    native_factory = Mock(side_effect=ReachedNativeFactory)
    candidate = replace(spec, build_machine=old_factory, build_content_machine=native_factory)
    original = np.zeros((1080, 1920, 3), dtype=np.uint8)
    original[0, 0] = (12, 45, 78)
    window = Mock()
    window.capture_content.return_value = original
    window.capture.side_effect = AssertionError("requested old backend capture")
    factory = "Epic7PcWindow" if backend == "pc" else "Epic7Window"
    monkeypatch.setattr(main, factory, lambda: window)
    monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main, "_make_stop_requested", lambda *_args: None)
    real_build_runtime = main._build_runtime
    calls = []

    def build_runtime(*args, **kwargs):
        runtime = real_build_runtime(*args, **kwargs)
        assert runtime.raw_landscape_capture is True
        assert runtime.capture() is original
        calls.append((args, kwargs))
        return runtime

    monkeypatch.setattr(main, "_build_runtime", build_runtime)
    for capture_option in ({}, {"raw_landscape_capture": True}):
        with pytest.raises(ReachedNativeFactory):
            main.run_mode(
                spec=candidate, dry_run=False, max_cycles=1,
                start_state=spec.default_state, window_backend=backend, **capture_option,
            )
    assert len(calls) == 2 and calls[0] == calls[1]
    assert calls[0][1]["raw_landscape_capture"] is True
    assert native_factory.call_count == 2
    assert native_factory.call_args_list[0] == native_factory.call_args_list[1]
    assert native_factory.call_args.args[1] == spec.default_state
    old_factory.assert_not_called()
    assert window.capture_content.call_count == 2
    window.capture.assert_not_called()
    window.click_content.assert_not_called()
    window.swipe_content.assert_not_called()
    window.back.assert_not_called()


def test_original_route_rejected_before_opening_device_without_registered_factory(monkeypatch):
    factory = Mock(side_effect=AssertionError("unsupported route opened its device"))
    monkeypatch.setattr(main, "_build_runtime", factory)
    spec = replace(get_mode("pet_adoption"), build_content_machine=None)
    with pytest.raises(SceneEvidenceUnconfirmed, match="没有登记原图状态机"):
        main.run_mode(
            spec=spec, dry_run=False, max_cycles=1, start_state=spec.default_state,
            raw_landscape_capture=True,
        )
    factory.assert_not_called()


@pytest.mark.parametrize("backend", BACKENDS)
def test_activity_story_default_manual_start(monkeypatch, tmp_path, backend):
    select = Stage(
        "activity_select_pending",
        _frame("epic7_activity_story", "select_pending"),
        (_click("start_activity_story", STORY_BUTTON),),
    )
    story = Stage(
        "activity_story_skip",
        _frame("epic7_side_story", "story_skip"),
        (_click("skip", (1820, 35, 1975, 150)),),
    )
    confirm = Stage(
        "activity_skip_confirm",
        _frame("epic7_side_story", "skip_confirm"),
        (_click("skip_confirm", (700, 650, 1300, 950)),),
    )
    stages = (
        select, story, confirm, select, story, confirm,
        Stage("activity_select_finished", select.frame),
    )

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "activity_story", stages,
        backend=backend, max_cycles=None,
    )
    assert result.completed_cycles == 1
    assert result.resource_exhausted is True
    assert [action for _, action in observed] == [
        "start_activity_story", "skip", "skip_confirm",
        "start_activity_story", "skip", "skip_confirm",
    ]
    assert any("未确认活动剧情推进" in line for line in logs)
    assert not any("本期活动剧情已看完" in line for line in logs)
    assert result.closeout_warning is None


@pytest.mark.parametrize("backend", BACKENDS)
def test_sanctuary_default_claim_receipts_and_closeout(monkeypatch, tmp_path, backend):
    _replay_sanctuary(monkeypatch, tmp_path, backend)


@pytest.mark.parametrize("backend", BACKENDS)
def test_sanctuary_original_claim_receipts_and_closeout(monkeypatch, tmp_path, backend):
    def reject_embed(_frame):
        pytest.fail("explicit Sanctuary replay allocated the full compatibility canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", reject_embed)
    _replay_sanctuary(monkeypatch, tmp_path, backend, raw_landscape_capture=True)


def _replay_sanctuary(monkeypatch, tmp_path, backend, *, raw_landscape_capture=False):
    stages = _lobby_entry(
        Stage(
            "sanctuary_home",
            _frame("epic7_sanctuary", "home"),
            (_click("open-forest", (1700, 250, 1900, 390)),),
        ),
        region=SANCTUARY_ENTRY,
    ) + (
        Stage(
            "forest_two_claimable",
            _frame("epic7_sanctuary", "forest_two_claimable_00"),
            (_click("claim-row", (1480, 400, 1660, 490)),),
        ),
        Stage(
            "claim_penguin",
            _frame("epic7_sanctuary", "popup_penguin"),
            (_click("dismiss-claim", (900, 790, 1030, 900)),),
        ),
        Stage(
            "forest_after_penguin",
            _frame("epic7_sanctuary", "forest_after_penguin"),
            (_click("claim-row", (1480, 575, 1660, 665)),),
        ),
        Stage(
            "claim_spring",
            _frame("epic7_sanctuary", "popup_spring"),
            (_click("dismiss-claim", (900, 790, 1030, 900)),),
        ),
    ) + _closeout(
        Stage("forest_all_done", _frame("epic7_sanctuary", "forest_all_done"))
    )

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "sanctuary", stages, backend=backend, runtime_content_capture=True,
        raw_landscape_capture=raw_landscape_capture,
    )
    assert result.completed_cycles == 1
    assert result.note and result.note == "已确认领取：企鹅巢穴、精灵之泉；奖励种类和数量未读取"
    assert result.closeout_warning is None
    assert [action for _, action in observed] == [
        "进入圣域", "open-forest", "claim-row", "dismiss-claim",
        "claim-row", "dismiss-claim", "open-quick-menu", "go-tavern",
    ]
    assert any("收尾=已回到首页" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
def test_pet_adoption_default_no_purchase_receipt_and_closeout(monkeypatch, tmp_path, backend):
    _replay_pet_adoption(monkeypatch, tmp_path, backend, raw=False)


@pytest.mark.parametrize("backend", BACKENDS)
def test_pet_adoption_original_no_purchase_receipt_and_closeout(monkeypatch, tmp_path, backend):
    _replay_pet_adoption(monkeypatch, tmp_path, backend, raw=True)


@pytest.mark.parametrize("backend", BACKENDS)
def test_pet_adoption_original_food_receipt_and_closeout(monkeypatch, tmp_path, backend):
    _replay_pet_adoption(monkeypatch, tmp_path, backend, raw=True, buy_food=True)


def _replay_pet_adoption(monkeypatch, tmp_path, backend, *, raw, buy_food=False):
    if raw is not False:
        def forbid(*_args):
            pytest.fail("原图宠物路线重建了完整旧画布")

        monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid)
    scroll = InputEvent(
        "swipe", "pet-shop-scroll", start=(1400, 900), end=(1400, 400),
        duration_ms=600,
    )
    stages = _quick_menu_entry(
        Stage(
            "pet_house",
            _frame("epic7_pet_adoption", "house"),
            (_click("open-adopt", (1280, 1000, 1400, 1110)),),
        ),
        region=PET_ENTRY,
    ) + (
        Stage(
            "adopt_popup_paid",
            _frame("epic7_pet_adoption", "adopt_popup_paid"),
            (_click("close-adopt", (930, 1040, 1060, 1130)),),
        ),
        Stage(
            "house_after_adopt",
            _frame("epic7_pet_adoption", "house_after_adopt"),
            (_click("open-shop", (130, 990, 290, 1110)),),
        ),
        Stage(
            "shop_top",
            _frame("epic7_pet_adoption", "shop_top"),
            (_click("scroll-shop", (630, 980, 770, 1080)), scroll),
        ),
    )
    purchase_actions = []
    if buy_food:
        stages += (
            Stage("food_row", _frame("epic7_pet_adoption", "shop_bottom_bright"),
                  (_click("open-purchase", (1580, 595, 1730, 720)),)),
            Stage("food_confirmation", _frame("epic7_pet_adoption", "purchase_modal"),
                  (_click("confirm-purchase", (1180, 760, 1300, 850)),)),
        )
        purchase_actions = ["open-purchase", "confirm-purchase"]
    stages += _closeout(Stage(
        "shop_bottom", _frame("epic7_pet_adoption", "purchase_done" if buy_food else "shop_bottom"),
    ))

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "pet_adoption", stages, backend=backend,
        runtime_content_capture=raw is not False, raw_landscape_capture=raw,
        params={"buy_food": "yes"} if buy_food else None
    )
    assert result.completed_cycles == 1
    assert result.note
    if buy_food:
        assert "一般饲料 1 件" in result.note
    else:
        assert "3/3 行在冷却或本周已购入" in result.note
    from auto_game_unified.games.epic7.daily_tasks import DailyOutcome, DailyReport

    spec = get_mode("pet_adoption")
    report = DailyReport([DailyOutcome(spec.name, spec.label, "completed", note=result.note)])
    line = report.result_lines()[1]
    if not buy_food:
        assert "3 项显示冷却或本周已购；未开启用品购买" in line
    assert "领养成功" not in line and "3/3 行" not in line
    assert result.closeout_warning is None
    assert [action for _, action in observed] == [
        "打开快捷菜单", "进入宠物小屋", "open-adopt",
        "close-adopt", "open-shop", "scroll-shop", "pet-shop-scroll",
        *purchase_actions, "open-quick-menu", "go-tavern",
    ]
    assert any("收尾=已回到首页" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
def test_penguin_purchase_default_fifty_receipt_and_closeout(
    monkeypatch, tmp_path, backend
):
    _replay_penguin_purchase(monkeypatch, tmp_path, backend)


@pytest.mark.parametrize("backend", BACKENDS)
def test_penguin_purchase_original_fifty_receipt_and_closeout(monkeypatch, tmp_path, backend):
    def reject_embed(_frame):
        pytest.fail("explicit Penguin replay allocated the full compatibility canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", reject_embed)
    _replay_penguin_purchase(monkeypatch, tmp_path, backend, raw_landscape_capture=True)


def _replay_penguin_purchase(monkeypatch, tmp_path, backend, *, raw_landscape_capture=False):
    stages = _lobby_entry(
        Stage(
            "sanctuary_home",
            _frame("epic7_penguin_purchase", "sanctuary_home"),
            (_click("open-forest", (1700, 250, 1900, 390)),),
        ),
        region=SANCTUARY_ENTRY,
    ) + (
        Stage(
            "forest_with_altar",
            _frame("epic7_penguin_purchase", "forest_with_altar"),
            (_click("open-altar", (1350, 760, 1800, 1030)),),
        ),
        Stage(
            "altar_popup",
            _frame("epic7_penguin_purchase", "altar_popup"),
            (_click("open-quantity", (300, 760, 650, 1040)),),
        ),
        Stage(
            "quantity_initial",
            _frame("epic7_penguin_purchase", "quantity_initial"),
            (_click("set-max", (1300, 720, 1430, 810)),),
        ),
        Stage(
            "quantity_max",
            _frame("epic7_penguin_purchase", "quantity_max"),
            (_click("buy", (1150, 850, 1600, 1080)),),
        ),
        Stage(
            "complete_popup",
            _frame("epic7_penguin_purchase", "complete_popup"),
            (_click("close-complete", (900, 790, 1030, 900)),),
        ),
        Stage(
            "altar_after_receipt",
            _frame("epic7_penguin_purchase", "altar_popup"),
            (_back("受控返回大厅"),),
        ),
    ) + _closeout(
        Stage("forest_after_altar", _frame("epic7_penguin_purchase", "forest_with_altar"))
    )

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "penguin_purchase", stages, backend=backend,
        runtime_content_capture=raw_landscape_capture is not False,
        raw_landscape_capture=raw_landscape_capture,
    )
    assert result.completed_cycles == 1
    assert result.note == "已购入 50 只企鹅，共 1 轮"
    assert result.closeout_warning is None
    assert [action for _, action in observed] == [
        "进入圣域", "open-forest", "open-altar", "open-quantity",
        "set-max", "buy", "close-complete", "受控返回大厅", "open-quick-menu", "go-tavern",
    ]
    assert any("收尾=已回到首页" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
def test_craft_equipment_default_ten_item_receipt_and_closeout(
    monkeypatch, tmp_path, backend
):
    home = _frame("epic7_craft_equipment", "home")
    stages = _quick_menu_entry(
        Stage(
            "craft_home_select_hunt",
            home,
            (_click("select-hunt", (230, 160, 370, 280)),),
        ),
        region=CRAFT_ENTRY,
    ) + (
        Stage(
            "craft_home_select_slot",
            home,
            (_click("select-slot", (690, 325, 835, 440)),),
        ),
        Stage(
            "quantity_one",
            _frame("epic7_craft_equipment", "qty_1"),
            (_click("set-quantity-10", (1790, 750, 1920, 850)),),
        ),
        Stage(
            "quantity_ten",
            _frame("epic7_craft_equipment", "qty_10"),
            (_click("open-confirm", (1680, 1000, 1820, 1110)),),
        ),
        Stage(
            "craft_confirm",
            _frame("epic7_craft_equipment", "confirm"),
            (_click("confirm-craft", (1150, 790, 1300, 910)),),
        ),
        Stage(
            "craft_result",
            _frame("epic7_craft_equipment", "result"),
            (_back("受控返回大厅"),),
        ),
    ) + _closeout(Stage("craft_home_after_result", home))

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "craft_equipment", stages, backend=backend, runtime_content_capture=True
    )
    assert result.completed_cycles == 1
    assert result.note == "已制作 10 件双足飞龙·武器，共 1 轮，整理方式=不整理"
    assert result.closeout_warning is None
    assert [action for _, action in observed] == [
        "打开快捷菜单", "进入钢铁工坊", "select-hunt",
        "select-slot", "set-quantity-10", "open-confirm", "confirm-craft",
        "受控返回大厅", "open-quick-menu", "go-tavern",
    ]
    assert any("收尾=已回到首页" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("tidy", ["none", "sell"])
def test_craft_original_runs_from_lobby_through_receipt_and_returns(
    monkeypatch, tmp_path, backend, tidy,
):
    _replay_craft_original(monkeypatch, tmp_path, backend, tidy, raw=True)


def _replay_craft_original(monkeypatch, tmp_path, backend, tidy, *, raw):
    def forbid(*_args):
        pytest.fail("Original craft route built the full old canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid)
    group = "epic7_craft_equipment"
    home = _frame(group, "home")
    stages = _quick_menu_entry(
        Stage("select_slot", home, (_click("select-slot", (690, 325, 835, 440)),)),
        region=CRAFT_ENTRY,
    ) + (
        Stage("quantity_one", _frame(group, "qty_1"), (_click("set-quantity-10", (1790, 750, 1920, 850)),)),
        Stage("quantity_ten", _frame(group, "qty_10"), (_click("open-confirm", (1680, 1000, 1820, 1110)),)),
        Stage("confirm", _frame(group, "confirm"), (_click("confirm-craft", (1150, 790, 1300, 910)),)),
    )
    sort_actions = []
    if tidy == "sell":
        stages += (
            Stage("result", _frame(group, "result"), (_click("open-tidy", (1570, 850, 1750, 965)),)),
            Stage("tidy", _frame(group, "tidy"), (_click("quick-select", (0, 900, 530, 1115)),)),
            Stage("selected", _frame(group, "quick_selected"), (_click("sell", (530, 980, 695, 1115)),)),
            Stage("sell_confirm", _frame(group, "sell_confirm"), (_click("confirm-sell", (1100, 720, 1440, 1000)),)),
        )
        sort_actions = ["open-tidy", "quick-select", "sell", "confirm-sell"]
    stages += (
        Stage("receipt", _frame(group, "after_sell" if tidy == "sell" else "result"), (_back("受控返回大厅"),)),
    ) + _closeout(Stage("craft_home_after_result", home))

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "craft_equipment", stages, backend=backend,
        runtime_content_capture=True, raw_landscape_capture=raw, params={"tidy": tidy},
    )
    assert result.completed_cycles == 1
    assert result.note == f"已制作 10 件双足飞龙·武器，共 1 轮，整理方式={'出售' if tidy == 'sell' else '不整理'}"
    assert result.closeout_warning is None
    assert [action for _, action in observed] == [
        "打开快捷菜单", "进入钢铁工坊", "select-slot", "set-quantity-10", "open-confirm", "confirm-craft",
        *sort_actions, "受控返回大厅", "open-quick-menu", "go-tavern",
    ]
    assert any("收尾=已回到首页" in line for line in logs)


def _world_boss_battle() -> tuple[Stage, ...]:
    """One recorded, click-driven world-boss battle through its real receipt."""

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
def test_world_boss_default_two_battles_receipt_and_closeout(
    monkeypatch, tmp_path, backend
):
    _replay_world_boss(monkeypatch, tmp_path, backend)


def _replay_world_boss(monkeypatch, tmp_path, backend, *, raw_landscape_capture=False):
    first_home = Stage(
        "world_boss_home_two_attempts",
        _frame("epic7_world_boss", "worldboss_home_2of2_live_20261127"),
        (_click("open-team-select", (1710, 990, 1840, 1110)),),
    )
    second_home = Stage(
        "world_boss_home_one_attempt",
        _frame("epic7_world_boss", "worldboss_home"),
        (_click("open-team-select", (1710, 990, 1840, 1110)),),
    )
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
        first_home,
    ) + _world_boss_battle() + (
        second_home,
    ) + _world_boss_battle() + _closeout(
        Stage(
            "world_boss_home_exhausted",
            _frame("epic7_world_boss", "worldboss_home_manage_support_team"),
        )
    )

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "world_boss", stages, backend=backend, runtime_content_capture=True,
        raw_landscape_capture=raw_landscape_capture,
    )
    assert result.completed_cycles == 2
    assert result.resource_exhausted is True
    assert result.natural_end is True
    assert result.note == "完成首领战 2 场"
    assert result.closeout_warning is None
    assert [action for _, action in observed] == [
        "打开快捷菜单", "进入骑士团", "进入世界首领战",
        "open-team-select", "build-team", "auto-configure", "battle-start",
        "skip-battle", "open-level-reward", "open-all-chests",
        "confirm-level-reward", "confirm-result",
        "open-team-select", "build-team", "auto-configure", "battle-start",
        "skip-battle", "open-level-reward", "open-all-chests",
        "confirm-level-reward", "confirm-result",
        "open-quick-menu", "go-tavern",
    ]
    assert any("主页按钮为「管理辅助队伍」" in line for line in logs)
    assert any("收尾=已回到首页" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("raw", [False], ids=["legacy"])
def test_story_battle_to_reward_and_next_stage(monkeypatch, tmp_path, backend, raw):
    _replay_story_battle(monkeypatch, tmp_path, backend, raw=raw)


def _replay_story_battle(monkeypatch, tmp_path, backend, *, raw):
    """主线：关卡入口 → 队伍 → 自动战斗（只等）→ 奖励结算 → 通关 → 下一关入口。

    自动战斗页的生产合同就是「不点、只等」：自动已开、``allowed_action=None``、
    ``auto_point=None``。所以这一格写成**等待型分段**（抓帧推进 + 断言零窗口输入），
    其余每一格仍然只在收到预期点击后才换帧；结算、奖励、通关这些回执全部由生产
    Runner / 战斗监督 / 状态机产出。
    """
    if raw is True:
        _forbid_original_replay_canvas(monkeypatch)
    stages = (
        Stage(
            "story_stage",
            _frame("epic7_story", "stage"),
            (_click("prepare_battle", (1600, 1000, 1800, 1110)),),
        ),
        Stage(
            "story_team",
            _frame("epic7_story", "team_live_20260809"),
            (_click("start_mission", (1600, 980, 1800, 1100)),),
        ),
        Stage(
            "story_battle_auto_on",
            _frame("epic7_story", "battle_auto_on_live_20260809"),
            wait_captures=3,
        ),
        Stage(
            "story_reward",
            _frame("epic7_story", "reward"),
            (_click("reward", (600, 400, 1400, 850)),),
        ),
        Stage(
            "story_results",
            _frame("epic7_story", "results"),
            (_click("results_confirm", (1650, 980, 1850, 1100)),),
        ),
        Stage(
            "story_complete",
            _frame("epic7_story", "complete"),
            (_click("complete", (600, 700, 1400, 850)),),
        ),
    ) + _closeout(Stage("story_next_stage", _frame("epic7_story", "next_stage")))

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "story", stages, backend=backend,
        runtime_content_capture=raw is not False, raw_landscape_capture=raw,
    )
    assert result.completed_cycles == 1
    assert [action for _, action in observed] == [
        "prepare_battle", "start_mission", "reward", "results_confirm",
        "complete", "open-quick-menu", "go-tavern",
    ]
    assert any("下一关入口" in line for line in logs)
    # 战斗页那一段没有任何窗口输入（等待型分段的硬要求）。
    assert "story_battle_auto_on" not in [name for name, _ in observed]


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("raw", [False, True], ids=["legacy", "original"])
def test_repeat_battle_to_replay_receipt(monkeypatch, tmp_path, backend, raw):
    _replay_repeat_battle(monkeypatch, tmp_path, backend, raw=raw)


def _replay_repeat_battle(monkeypatch, tmp_path, backend, *, raw):
    """重复刷图：队伍 → 开战 → 自动战斗（只等）→ CLEAR → 结算 → 重开页。

    这条路线 ``needs_navigation=False``、``finish_at_home=False``（跑满轮次停在重开页，
    不做回大厅动作），所以不套 ``_closeout``，也不断言「收尾=已回到首页」。
    战斗页与主线同一条合同：自动已开 ⇒ 不点、只等。跑满 1 轮即停在重开页，
    重开动作属于下一轮，本用例不代点。
    """
    if raw is True:
        _forbid_original_replay_canvas(monkeypatch)
    stages = (
        Stage(
            "repeat_team",
            _frame("epic7_repeat", "team"),
            (_click("start_battle", (1690, 1010, 1815, 1090)),),
        ),
        Stage(
            "repeat_battle",
            _frame("epic7_repeat", "battle"),
            wait_captures=3,
        ),
        Stage(
            "repeat_clear",
            _frame("epic7_repeat", "clear"),
            (_click("dismiss_clear", (800, 400, 1150, 600)),),
        ),
        Stage(
            "repeat_results",
            _frame("epic7_repeat", "results"),
            (_click("confirm_results", (1650, 980, 1850, 1100)),),
        ),
        Stage("repeat_replay", _frame("epic7_repeat", "replay")),
    )

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "repeat", stages, backend=backend, expect_closeout=False,
        runtime_content_capture=raw is not False, raw_landscape_capture=raw,
    )
    assert result.completed_cycles == 1
    assert [action for _, action in observed] == [
        "start_battle", "dismiss_clear", "confirm_results",
    ]
    assert "repeat_battle" not in [name for name, _ in observed]
    assert any("完成一轮 cycles=1" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("raw", (False, True))
def test_expedition_battle_to_result_receipt(monkeypatch, tmp_path, backend, raw):
    _replay_expedition_battle_receipt(monkeypatch, tmp_path, backend, raw=raw)


def _replay_expedition_battle_receipt(monkeypatch, tmp_path, backend, *, raw, manual=False):
    """远征：自动战斗（只等）→ 结算确认 → 胜利结算 → 返回远征主页。

    战斗页自动已开 ⇒ 生产合同是「不点、只等」，写成等待型分段；结算、胜利结算、
    返回主页三处回执与 ``completed_cycles`` 全部由真实 Runner 的状态提交产出。
    """
    if raw is True:
        _forbid_original_replay_canvas(monkeypatch)
    start = (
        Stage(
            "expedition_manual",
            _frame("epic7_expedition", "battle_manual_waiting_live"),
            (_click("enable-auto-battle", (1670, 75, 1710, 120)),),
        ),
    ) if manual else ()
    stages = start + (
        Stage(
            "expedition_battle_auto_already_on",
            _frame("epic7_expedition", "battle_auto_already_on_live"),
            wait_captures=3,
        ),
        Stage(
            "expedition_result",
            _frame("epic7_expedition", "result"),
            (_click("confirm-result", (1650, 980, 1850, 1100)),),
        ),
        Stage(
            "expedition_victory",
            _frame("epic7_expedition", "victory_popup_live"),
            (_click("close-expedition-victory", (880, 740, 1100, 860)),),
        ),
        Stage(
            "expedition_list",
            _frame("epic7_expedition", "expedition_list"),
            (_click("return-to-expedition-home", (60, 60, 200, 180)),),
        ),
        # 远征主页不在大厅：收尾第一下是 ESC（真实 HomeReturn 的兜底动作）。
        Stage(
            "expedition_home",
            _frame("epic7_expedition", "home"),
            (_back("受控返回大厅"),),
        ),
        Stage("closeout_lobby", _frame("epic7_navigation", "lobby")),
    )

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "expedition", stages, backend=backend,
        runtime_content_capture=raw is not False, raw_landscape_capture=raw,
    )
    assert result.completed_cycles == 1
    assert [action for _, action in observed] == (["enable-auto-battle"] if manual else []) + [
        "confirm-result", "close-expedition-victory",
        "return-to-expedition-home", "受控返回大厅",
    ]
    assert "expedition_battle_auto_already_on" not in [name for name, _ in observed]
    assert any("收尾=已回到首页" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
def test_expedition_original_manually_started_battle_toggles_once(monkeypatch, tmp_path, backend):
    _replay_expedition_battle_receipt(monkeypatch, tmp_path, backend, raw=True, manual=True)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize(("frame_name", "expected"), [
    ("difficulty_3_selected", "confirm-difficulty-3"),
    ("difficulty_pc_live_20261205_phase1", "confirm-difficulty-1"),
])
def test_expedition_original_difficulty_receipt_matches_archived_screen(backend, frame_name, expected):
    frame = _frame("epic7_expedition", frame_name)
    spec = get_mode("expedition")
    assert spec.build_content_machine is not None
    with matcher.matching_backend(backend):
        legacy = spec.build_machine(TEMPLATES, "difficulty")
        native = spec.build_content_machine(TEMPLATES, "difficulty")
        previous = legacy.next_action(frame)
        assert previous is not None and previous.name == expected
        assert previous.point == (1125, 945)
        observation = native.next_action(frame_geometry.render_view(frame))
        assert observation == replace(previous, point=(1125, 893), content_pixels=True)


@pytest.mark.parametrize("backend", BACKENDS)
def test_expedition_original_from_lobby_via_activity_tab_to_empty_posters(monkeypatch, tmp_path, backend):
    _replay_expedition_empty_posters(monkeypatch, tmp_path, backend, raw=True)


def _replay_expedition_empty_posters(monkeypatch, tmp_path, backend, *, raw):
    if raw is True:
        _forbid_original_replay_canvas(monkeypatch)
    nav = "epic7_navigation"
    route = "epic7_expedition"
    stages = (
        Stage("lobby", _frame(nav, "lobby"), (_click("进入战斗菜单", (1700, 400, 1920, 580)),)),
        Stage(
            "activity_tab", _frame(nav, "battle_menu_third_tab_20261012"),
            (_click("切换到赛季", (410, 185, 540, 275)),),
        ),
        Stage(
            "season_tab", _frame(nav, "expedition_season_menu_live_20260917"),
            (_click("进入远征队", (1430, 290, 1910, 445)),),
        ),
        Stage("home", _frame(route, "home"), (_click("open-my-posters", (1250, 940, 1840, 1110)),)),
        Stage("empty_posters", _frame(route, "empty_posters_live"), (_back("受控返回大厅"),)),
        Stage("home_after_close", _frame(route, "home"), (_back("受控返回大厅"),)),
    ) + _closeout(Stage("season_after_close", _frame(nav, "expedition_season_menu_live_20260917")))
    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "expedition", stages,
        backend=backend, max_cycles=None, runtime_content_capture=True, raw_landscape_capture=raw,
    )
    assert result.completed_cycles == 0
    assert result.resource_exhausted is True
    assert "confirm-result" not in [action for _, action in observed]
    assert any("没有可用的通缉传单" in line for line in logs)
    assert any("收尾=已回到首页" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
def test_arena_default_battle_to_result_receipt(monkeypatch, tmp_path, backend):
    """竞技场：队伍 → 开战 → 战斗（只等）→ 结算（含胜负摘要）→ 回大厅。"""
    stages = (
        Stage(
            "arena_team",
            _frame("epic7_arena", "team"),
            (_click("battle-start", (1200, 980, 1330, 1100)),),
        ),
        Stage(
            "arena_battle_auto_dead_three",
            _frame("epic7_arena", "battle_auto_dead_three_live_20260814"),
            wait_captures=3,
        ),
        Stage(
            "arena_result",
            _frame("epic7_arena", "result"),
            (_click("confirm-result", (1550, 900, 1820, 1080)),),
        ),
    ) + _closeout(Stage("arena_list", _frame("epic7_arena", "list")))

    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "arena", stages, backend=backend, runtime_content_capture=True
    )
    assert result.completed_cycles == 1
    assert result.outcome_summary and "胜" in result.outcome_summary
    assert [action for _, action in observed] == [
        "battle-start", "confirm-result", "open-quick-menu", "go-tavern",
    ]
    assert "arena_battle_auto_dead_three" not in [name for name, _ in observed]


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("raw", (False, True))
def test_tower_resume_selected_card_to_floor_receipt_and_closeout(monkeypatch, tmp_path, backend, raw):
    _replay_tower_receipt(monkeypatch, tmp_path, backend, raw=raw)


def _replay_tower_receipt(monkeypatch, tmp_path, backend, *, raw):
    """Resume from an independently recorded selected card, not a simulated battle.

    The earlier auto-battle gap is still open. These real historical screens
    test only decide -> result -> next floor -> confirmed team -> closeout.
    """
    if raw is True:
        _forbid_original_replay_canvas(monkeypatch)

    stages = (
        Stage("tower_card_selected", _frame("epic7_tower", "card_selected"),
              (_click("decide-device", (1090, 980, 1190, 1100)),)),
        Stage("tower_result", _frame("epic7_tower", "result"),
              (_click("next-floor", (1690, 970, 1870, 1110)),)),
        Stage("tower_next_team", _frame("epic7_tower", "team_next_floor"),
              (_back("受控返回大厅"),)),
    ) + _closeout(Stage("tower_floor_list", _frame("epic7_tower", "floor_list")))
    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "tower", stages, backend=backend,
        runtime_content_capture=raw is not False, raw_landscape_capture=raw,
    )
    assert result.completed_cycles == 1
    assert [action for _, action in observed] == [
        "decide-device", "next-floor", "受控返回大厅", "open-quick-menu", "go-tavern",
    ]
    assert any("收尾=已回到首页" in line for line in logs)
    assert not result.resource_exhausted



@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("manual", (False, True))
def test_tower_original_from_activity_tab_to_fast_clear_receipt(monkeypatch, tmp_path, backend, manual):
    """Use known Tower stages; manual replay borrows an Expedition auto-on HUD."""
    _forbid_original_replay_canvas(monkeypatch)
    nav, route = "epic7_navigation", "epic7_tower"
    combat = (
        Stage("tower_manual_archive", _frame(route, "battle_manual_auto_icon_dead_zone"),
              (_click("enable-auto-battle", (1660, 75, 1720, 120)),)),
        # Cross-route real screenshot of the shared HUD, not a Tower receipt.
        Stage("shared_auto_hud_from_expedition",
              _frame("epic7_expedition", "battle_auto_already_on_live"), wait_captures=5),
    ) if manual else ()
    stages = (
        Stage("lobby", _frame(nav, "lobby"), (_click("进入战斗菜单", (1700, 400, 1920, 580)),)),
        Stage("activity", _frame(nav, "battle_menu_third_tab_20261012"),
              (_click("切换到赛季", (410, 185, 540, 275)),)),
        Stage("season", _frame(nav, "expedition_season_menu_live_20260917"),
              (_click("进入月塔", (970, 390, 1050, 450)),)),
        Stage("tower_home", _frame(route, "home"),
              (_click("enter-tower", (1610, 1020, 1680, 1090)),)),
        Stage("floor_list", _frame(route, "floor_list"),
              (_click("select-team", (1660, 1000, 1740, 1090)),)),
        Stage("tower_team", _frame(route, "team"),
              (_click("battle-start", (1690, 1000, 1790, 1080)),)),
    ) + combat + (
        Stage("tower_card", _frame(route, "card_unselected"),
              (_click("pick-middle-card", (935, 470, 990, 530)),)),
        Stage("selected", _frame(route, "card_selected"),
              (_click("decide-device", (1090, 980, 1190, 1100)),)),
        Stage("result", _frame(route, "result"),
              (_click("next-floor", (1690, 970, 1870, 1110)),)),
        Stage("next_team", _frame(route, "team_next_floor"), (_back("受控返回大厅"),)),
    ) + _closeout(Stage("floor_list_after", _frame(route, "floor_list")))
    result, logs, steps, _ = _run_replay(
        monkeypatch, tmp_path, "tower", stages,
        backend=backend, runtime_content_capture=True, raw_landscape_capture=True,
    )
    assert result.completed_cycles == 1 and not result.resource_exhausted
    assert [action for _, action in steps] == [
        "进入战斗菜单", "切换到赛季", "进入月塔", "enter-tower", "select-team",
        "battle-start",
    ] + (["enable-auto-battle"] if manual else []) + [
        "pick-middle-card", "decide-device", "next-floor",
        "受控返回大厅", "open-quick-menu", "go-tavern",
    ]
    assert any("收尾=已回到首页" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize(
    ("route", "first_gap"),
    (
        (
            "tower",
            "缺「点击自动战斗之后的自动战斗帧」：现有 "
            "battle_manual_auto_icon_dead_zone.png 只能产生一次 enable-auto-battle；"
            "同一张静态帧既当「手动」又当「自动」等于伪造状态变化，"
            "所以 card.png/result.png 之前这一段仍然没有可输入的推进帧",
        ),
    ),
)
def test_business_replay_blocked_by_missing_battle_progress_input(
    backend, route, first_gap
):
    pytest.skip(f"{route}: {first_gap}")

@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("raw", [False, True], ids=["current", "original"])
@pytest.mark.parametrize("start", ["lobby", "top", "bottom"])
def test_shop_from_lobby_zero_paid_refresh_scans_same_archived_shelf_then_returns(
    monkeypatch, tmp_path, backend, raw, start,
):
    # The three shelf frames are one recorded top/peak/bottom sequence. The
    # lobby is an independent archive. Friendship is off; neither endpoint
    # contains a covenant or mystic purchase target in this sequence.
    lobby = _frame("epic7_shop_refresh", "lobby_shop_entry")
    top, peak, bottom = (
        _frame("epic7_shop_refresh", f"shop_scroll_{stage}_live_20260914_a")
        for stage in ("top", "peak", "bottom")
    )
    entry = () if start != "lobby" else (
        Stage("lobby", lobby, (_click("进入秘密商店", (35, 290, 135, 630)),)),
    )
    # Both callbacks are compared in the archive's reference space.
    scroll_swipe = ((1380, 850), (1380, 220))
    scroll = () if start == "bottom" else (
        Stage("top", top, (
            InputEvent("swipe", "shop-scroll-bottom", start=scroll_swipe[0], end=scroll_swipe[1], duration_ms=500),
        )),
        Stage("moving", peak, wait_captures=1),
    )
    stages = entry + scroll + (
        Stage("bottom", bottom, (_click("open-quick-menu", QUICK_MENU_BUTTON),)),
        Stage("menu", _frame("epic7_navigation", "quick_menu_over_lobby"), (
            _click("go-tavern", TAVERN),
        )),
        Stage("returned", lobby),
    )
    if raw:
        def forbid(*_args):
            pytest.fail("original shop route built the full old canvas")
        monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid)
    result, logs, inputs, _reads = _run_replay(
        monkeypatch, tmp_path, "shop_refresh", stages,
        backend=backend, max_cycles=0, runtime_content_capture=True,
        raw_landscape_capture=raw, params={"friendship_enabled": "no"},
    )
    assert result.completed_cycles == 0
    assert result.closeout_warning is None
    expected = ["进入秘密商店"] if start == "lobby" else []
    if start != "bottom":
        expected.append("shop-scroll-bottom")
    assert [name for _stage, name in inputs] == expected + ["open-quick-menu", "go-tavern"]
    if start == "bottom":
        assert not any("批次顶部=扫描完成" in line for line in logs)
    assert any("批次底部=扫描完成" in line for line in logs)
    assert any("收尾=已回到首页" in line for line in logs)


@pytest.mark.parametrize("backend", ("emulator", "pc"))
def test_knights_donation_original_requests_support_and_claims_weekly(monkeypatch, tmp_path, backend):
    _replay_knights_donation(monkeypatch, tmp_path, backend, raw=True)


@pytest.mark.parametrize(("fixture", "expected"), [
    ("request_popup_pc_live_20261108", ("select-flower", (1616, 644))),
    ("request_receipt_pc_live_20261203", ("support-one", (1681, 570))),
    ("resource_support_pc_live_20261102", ("support-one", (1681, 569))),
    ("resource_support_pc_live_20261205_zero_holding", ("scroll-support", (233, 275))),
])
def test_knights_donation_original_preserves_pc_receipts_and_stock_guard(fixture, expected):
    frame = _frame("epic7_knights_donation_pc", fixture)
    content = frame_geometry.render_view(frame)
    spec = get_mode("knights_donation")
    assert spec.build_content_machine is not None
    with matcher.matching_backend("pc"):
        legacy = spec.build_machine(TEMPLATES, spec.default_state)
        native = spec.build_content_machine(TEMPLATES, spec.default_state)
        assert legacy.observe_page(frame) == native.observe_page(content)
        decision = native.next_action(content)
        previous = legacy.next_action(frame)
        assert previous is not None and (previous.name, previous.point) == expected
        assert decision is not None and decision.content_pixels
        assert (decision.name, decision.point) == (expected[0], frame_geometry.to_render_point(expected[1]))
        assert replace(decision, point=previous.point, content_pixels=False, reason=previous.reason) == previous
        if decision.name == "scroll-support":
            from unittest.mock import Mock
            from auto_game_unified.games.epic7.knights_donation import KnightsDonationRunner

            runtime = Mock()
            runner = KnightsDonationRunner(native, runtime)
            runner._after_action_click(decision)
            runtime.swipe.assert_called_once_with(
                (1036, 848), (1036, 548), 400, "knights-support-scroll", content_pixels=True,
            )


def _replay_knights_donation(monkeypatch, tmp_path, backend, *, raw):
    # Recorded route frames exercised with both matching strategies; not a live PC session.
    group = "epic7_knights_donation"

    def stage(name, action, rect):
        return Stage(name, _frame(group, name), (_click(action, rect),))

    stages = (
        Stage("lobby", _frame("epic7_navigation", "lobby"), (_click("打开快捷菜单", LOBBY_MENU),)),
        Stage(
            "quick_menu", _frame("epic7_navigation", "quick_menu_over_lobby"),
            (_click("进入骑士团", (1540, 540, 1690, 690)),),
        ),
        stage("guild_home_no_dot", "open-activity", (70, 530, 90, 550)),
        stage("support_page", "request-support", (1610, 160, 1710, 215)),
        stage("request_popup", "select-flower", (1580, 610, 1660, 690)),
        stage("request_popup_selected", "confirm-request", (1470, 920, 1590, 1000)),
        stage("support_page_two_buttons", "support-one", (1640, 730, 1735, 800)),
        stage("support_confirm", "confirm-support", (1090, 810, 1150, 875)),
        stage("reward_popup", "dismiss-reward", (930, 395, 995, 460)),
        stage("support_limit_full", "open-weekly-tab", (230, 440, 280, 490)),
        stage("weekly_tasks_claimable", "claim-milestone", (1090, 300, 1130, 336)),
    ) + (
        Stage("weekly_tasks_claimed", _frame(group, "weekly_tasks_claimed"), (_back("受控返回大厅"),)),
        Stage("guild_after_close", _frame(group, "guild_home_no_dot"), (_back("受控返回大厅"),)),
        Stage("closeout_lobby", _frame("epic7_navigation", "lobby")),
    )
    result, logs, observed, _ = _run_replay(
        monkeypatch, tmp_path, "knights_donation", stages,
        backend=backend, runtime_content_capture=True, raw_landscape_capture=raw,
    )
    assert result.completed_cycles == 1
    assert result.closeout_warning is None
    assert result.note == "请求支援环节已结束（含开局灰态）；支援与每周任务巡检结束"
    assert any(action == "confirm-support" for _, action in observed)
    assert any("收尾=已回到首页" in line for line in logs)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("receipt", [False], ids=["unchanged-row"])
def test_labyrinth_original_purchase_scroll_and_return(monkeypatch, tmp_path, backend, receipt):
    _replay_labyrinth_purchase(monkeypatch, tmp_path, backend, raw=True, receipt=receipt)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("resumed", [False, True], ids=["from-lobby", "from-team"])
@pytest.mark.parametrize("title_state", ["missing", "other-map"])
def test_labyrinth_default_entry_refuses_unconfirmed_map_title(
    monkeypatch, tmp_path, backend, resumed, title_state,
):
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed

    group = "epic7_labyrinth_stone"
    team = _frame(group, "team_ready").copy()
    # Keep the prepare page and its enabled start button intact. Paint out
    # only the title line, or substitute pixels from a real other-map detail
    # screen. The latter is a composite, not an archived team-screen negative.
    team[225:283, 1384:1642] = team[229, 1600]
    if title_state == "other-map":
        detail = _frame("epic7_labyrinth_stone_pc", "region1_completed_pc_20261104")
        team[225:274, 1384:1642] = detail[219:268, 1507:1765]

    stages = ()
    if not resumed:
        stages = (
            Stage("lobby", _frame("epic7_navigation", "lobby"),
                  (_click("进入战斗菜单", (1790, 500, 1850, 580)),)),
            Stage("battle_menu", _frame(group, "battle_menu"),
                  (_click("open-labyrinth", (1035, 320, 1090, 380)),)),
            Stage("labyrinth_list", _frame(group, "labyrinth_list"),
                  (_click("open-labyrinth-entry", (1640, 450, 1690, 520)),)),
            Stage("labyrinth_detail", _frame(group, "labyrinth_detail"),
                  (_click("open-team", (1590, 1015, 1660, 1100)),)),
        )
    # An unexpected start (or any other device input at this stage) fails the
    # replay before the intended exception assertion can succeed.
    with pytest.raises(SceneEvidenceUnconfirmed, match="未确认地图名称「寂静回廊」"):
        _run_replay(
            monkeypatch, tmp_path, "labyrinth_stone", stages + (Stage("team_unconfirmed", team),),
            backend=backend, runtime_content_capture=True, raw_landscape_capture=None,
        )


@pytest.mark.parametrize("backend", BACKENDS)
def test_labyrinth_default_entry_from_team_with_verified_title(monkeypatch, tmp_path, backend):
    _replay_labyrinth_purchase(monkeypatch, tmp_path, backend, raw=None, receipt=True, resumed=True)


def _replay_labyrinth_purchase(monkeypatch, tmp_path, backend, *, raw, receipt, resumed=False):
    from auto_game_unified.games.epic7 import labyrinth_stone as maze
    from auto_game_unified.tests.test_labyrinth_stone import sold_row

    if raw is True:
        _forbid_original_replay_canvas(monkeypatch)
    group = "epic7_labyrinth_stone"

    def frame(name):
        return _frame(group, name)

    def stage(name, action, rect):
        return Stage(name, frame(name), (_click(action, rect),))

    # Preserve the actual purchase dialog and final shelf. Composite
    # intervening shelf frames isolate one eligible stone and its receipt.
    shop = frame("shop")
    for y in (299, 516, 951):
        shop = sold_row(shop, y)
    sold = sold_row(shop, 734)
    map_drag = InputEvent(
        "swipe", "labyrinth-map-pan", start=maze.MAP_PAN_START, end=maze.MAP_PAN_END,
        duration_ms=maze.MAP_PAN_DURATION_MS,
    )
    shop_drag = InputEvent(
        "swipe", "labyrinth-shop-scroll", start=maze.SHOP_SCROLL_START, end=maze.SHOP_SCROLL_END,
        duration_ms=maze.SHOP_SCROLL_DURATION_MS,
    )
    stages = (
        Stage(
            "lobby", _frame("epic7_navigation", "lobby"),
            (_click("进入战斗菜单", (1790, 500, 1850, 580)),),
        ),
        stage("battle_menu", "open-labyrinth", (1035, 320, 1090, 380)),
        stage("labyrinth_list", "open-labyrinth-entry", (1640, 450, 1690, 520)),
        stage("labyrinth_detail", "open-team", (1590, 1015, 1660, 1100)),
        stage("team_ready", "start-battle", (1590, 1015, 1660, 1100)),
        stage("story", "skip-story", (1780, 80, 1850, 135)),
        stage("room", "open-map", (75, 100, 125, 160)),
        Stage("map", frame("map"), (map_drag,)),
        stage("map_pinned", "use-exit-pin", (675, 105, 725, 155)),
        stage("teleport_confirm", "confirm-teleport", (1080, 750, 1160, 845)),
        stage("room_west", "walk-west", (145, 805, 200, 875)),
        stage("merchant_room", "open-shop", (910, 580, 1005, 640)),
        Stage("shop", shop, (_click("buy-stone", (1775, 715, 1810, 752)),)),
        stage("buy_confirm", "confirm-buy", (1090, 790, 1160, 855)),
    )
    if resumed:
        stages = stages[4:]
    if not receipt:
        # Returning to an unchanged shelf cannot confirm a debit or authorize
        # another input, including a second purchase or premature closeout.
        stages += (Stage("shop_unconfirmed", shop),)
        monkeypatch.setitem(maze.LabyrinthStoneRunner._TIMEOUT_SECONDS, maze.LabyrinthStoneState.SHOP, 6)
        with pytest.raises(PurchaseReceiptUnclear, match="购买已提交"):
            _run_replay(
                monkeypatch, tmp_path, "labyrinth_stone", stages, backend=backend,
                runtime_content_capture=True, raw_landscape_capture=raw,
            )
        return

    stages += (
        Stage("shop_receipt", sold, (shop_drag,)),
        stage("shop_mostly_bought", "leave-shop", (45, 75, 110, 140)),
        Stage("merchant_room_return", frame("merchant_room"), (_click("open-pause", (1810, 65, 1880, 120)),)),
        stage("pause_menu", "give-up", (925, 420, 1000, 500)),
        stage("giveup_confirm", "confirm-give-up", (1090, 705, 1160, 775)),
        stage("detail_after_giveup", "open-quick-menu", (1810, 75, 1890, 135)),
        stage("quick_menu", "go-tavern", (1640, 900, 1740, 1000)),
        Stage("lobby_done", _frame("epic7_navigation", "lobby")),
    )
    result, _, observed, _ = _run_replay(
        monkeypatch, tmp_path, "labyrinth_stone", stages, backend=backend,
        runtime_content_capture=True, raw_landscape_capture=raw,
    )
    assert result.completed_cycles == 1
    assert result.closeout_warning is None
    assert sum(action == "start-battle" for _, action in observed) == 1
    assert sum(action == "confirm-buy" for _, action in observed) == 1
    assert "强化石 1 件" in result.note
    assert ("shop_receipt", "labyrinth-shop-scroll") in observed


def _forbid_original_replay_canvas(monkeypatch):
    def forbid(_frame):
        pytest.fail("explicit original replay built the full old canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid)


@pytest.mark.parametrize("backend", BACKENDS)
@pytest.mark.parametrize("scenario", ["challenge", "sale"])
def test_blacksmith_original_route_keeps_sale_and_challenge_evidence(monkeypatch, tmp_path, backend, scenario):
    _replay_blacksmith(monkeypatch, tmp_path, backend, raw=True, scenario=scenario)


def _replay_blacksmith(monkeypatch, tmp_path, backend, *, raw, scenario):
    from auto_game_unified.tests.test_blacksmith_runner import ScriptedRuntime

    # The fixture provides archived route frames; composites isolate the
    # intended priority without inventing a successful sale or victory state.
    frames = ScriptedRuntime("home", {}).frames
    if raw is True:
        _forbid_original_replay_canvas(monkeypatch)
    if scenario == "sale":
        stages = (
            Stage("full_home", frames["full_home"], (_click("open_storage", (1350, 995, 1350, 995)),)),
            Stage("storage", frames["storage"], (_click("sell_all", (780, 880, 1130, 1030)),)),
        )
    else:
        stages = (
            Stage("challenge_ready", frames["home"], (_click("open_challenge", (700, 180, 1240, 300)),)),
            Stage("challenge_panel", frames["challenge_panel"], (_click("start_challenge", (960, 1000, 960, 1000)),)),
            Stage("battle", frames["battle"], wait_captures=6),
            Stage("win", frames["challenge_win"], (_click("confirm_challenge_win", (960, 827, 960, 827)),)),
            Stage("smith_upgrade", frames["smith_upgrade"], (_click("dismiss-smith-upgrade", (940, 1080, 980, 1105)),)),
        )
    result, _, observed, _ = _run_replay(
        monkeypatch, tmp_path, "blacksmith", stages + (Stage("idle_after_action", frames["idle"]),),
        backend=backend, runtime_content_capture=True, raw_landscape_capture=raw,
        params={"hours": 0.006}, expect_closeout=False,
    )
    assert result.natural_end and result.resource_reason
    assert result.resource_reason.startswith("运行时长已到")
    assert result.completed_cycles == 0
    assert result.closeout_warning is None
    assert all(stage not in ("battle", "idle_after_action") for stage, _ in observed)


@pytest.mark.parametrize("backend", BACKENDS)
def test_story_original_dark_battle_to_reward_and_next_stage(monkeypatch, tmp_path, backend):
    """主线原图实际暗手动页与自动战斗结算、收尾。

    自动战斗页的生产合同就是「不点、只等」：自动已开、``allowed_action=None``、
    ``auto_point=None``。所以这一格写成**等待型分段**（抓帧推进 + 断言零窗口输入），
    其余每一格仍然只在收到预期点击后才换帧；结算、奖励、通关这些回执全部由生产
    Runner / 战斗监督 / 状态机产出。
    """

    def forbid_canvas(*_args):
        pytest.fail("story original path allocated a legacy canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    stages = (
        Stage(
            "story_stage",
            _frame("epic7_story", "stage"),
            (_click("prepare_battle", (1600, 1000, 1800, 1110)),),
        ),
        Stage(
            "story_team",
            _frame("epic7_story", "team_live_20260809"),
            (_click("start_mission", (1600, 980, 1800, 1100)),),
        ),
        Stage(
            "story_battle_dark_manual",
            _frame("epic7_story", "battle_manual_skill_variant_live_20260815"),
            (_click("enable-auto-battle", (1665, 70, 1710, 119)),),
        ),
        Stage(
            "story_battle_auto_on",
            _frame("epic7_story", "battle_auto_on_live_20260809"),
            wait_captures=3,
        ),
        Stage(
            "story_reward",
            _frame("epic7_story", "reward"),
            (_click("reward", (600, 400, 1400, 850)),),
        ),
        Stage(
            "story_results",
            _frame("epic7_story", "results"),
            (_click("results_confirm", (1650, 980, 1850, 1100)),),
        ),
        Stage(
            "story_complete",
            _frame("epic7_story", "complete"),
            (_click("complete", (600, 700, 1400, 850)),),
        ),
    ) + _closeout(Stage("story_next_stage", _frame("epic7_story", "next_stage")))

    result, logs, observed, _ = _run_replay(
        monkeypatch,
        tmp_path,
        "story",
        stages,
        backend=backend,
        runtime_content_capture=True,
        raw_landscape_capture=True,
    )
    assert result.completed_cycles == 1
    assert [action for _, action in observed] == [
        "prepare_battle",
        "start_mission",
        "enable-auto-battle",
        "reward",
        "results_confirm",
        "complete",
        "open-quick-menu",
        "go-tavern",
    ]
    assert any("下一关入口" in line for line in logs)
    # 战斗页那一段没有任何窗口输入（等待型分段的硬要求）。
    assert "story_battle_auto_on" not in [name for name, _ in observed]


@pytest.mark.parametrize("backend", BACKENDS)
def test_repeat_original_quick_switch_and_two_receipts(monkeypatch, tmp_path, backend):
    def F(folder, name):
        return _frame("epic7_" + folder, name)

    def forbid_canvas(*_args):
        pytest.fail("repeat original path allocated a legacy canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    stages = [
        Stage(
            "quick_extension",
            F("story", "team_quick_battle_live_20260918"),
            (_click("switch-to-normal-battle", (1830, 1000, 1895, 1080)),),
        ),
    ]
    for n in range(2):
        stages.extend(
            (
                Stage(
                    f"team{n}",
                    F("repeat", "team"),
                    (_click("start_battle", (1650, 1000, 1815, 1090)),),
                ),
                Stage(f"battle{n}", F("repeat", "battle"), wait_captures=3),
                Stage(
                    f"clear{n}",
                    F("repeat", "clear"),
                    (_click("dismiss_clear", (800, 400, 1150, 600)),),
                ),
                Stage(
                    f"results{n}",
                    F("repeat", "results"),
                    (_click("confirm_results", (1650, 980, 1850, 1100)),),
                ),
                Stage(
                    f"replay{n}",
                    F("repeat", "replay"),
                    (_click("replay", (1700, 980, 1860, 1090)),) if n == 0 else (),
                ),
            )
        )
    result, _, calls, _ = _run_replay(
        monkeypatch,
        tmp_path,
        "repeat",
        tuple(stages),
        backend=backend,
        max_cycles=2,
        expect_closeout=False,
        runtime_content_capture=True,
        raw_landscape_capture=True,
    )
    assert result.completed_cycles == 2
    assert [action for _, action in calls] == [
        "switch-to-normal-battle",
        "start_battle",
        "dismiss_clear",
        "confirm_results",
        "replay",
        "start_battle",
        "dismiss_clear",
        "confirm_results",
    ]


@pytest.mark.parametrize("backend", BACKENDS)
def test_story_original_dark_layout_does_not_override_failure(backend):
    from auto_game_unified.games.epic7 import story

    failed = _frame("epic7_story_pc", "story_failed_pc_live_20261106").copy()
    donor = _frame("epic7_story", "battle_manual_skill_variant_live_20260815")
    machine = story.StoryStateMachine(
        story.build_story_templates(TEMPLATES / "story"),
        story.StoryState.ACTIVE,
        content_pixels=True,
    )
    # Synthetic contradiction: retain real terminal content and overlay only
    # the genuine manual ring and icon ROIs. This is not a live failure log.
    for x, y, width, height in (
        ARCHIVED_BATTLE_CONTROLS,
        machine._REGIONS["auto_off"],
    ):
        failed[y : y + height, x : x + width] = donor[y : y + height, x : x + width]
    with matcher.matching_backend(backend):
        render = frame_geometry.render_view(failed)
        assert machine._locate(render, "auto_off") is not None
        observation = machine.observe_battle(render, None)
        assert observation.result_visible and observation.auto_point is None
        with pytest.raises(story.StageTooHard):
            machine.next_action(render)
