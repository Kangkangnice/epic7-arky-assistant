from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.unknown_screen import (
    UnknownScreenWake,
    UnknownWakeResult,
)


ROOT = Path(__file__).resolve().parents[1]


def static_game_screen() -> np.ndarray:
    gradient = np.linspace(20, 180, 1982, dtype=np.uint8)
    gray = np.repeat(gradient[np.newaxis, :], 1132, axis=0)
    screen = np.repeat(gray[:, :, np.newaxis], 3, axis=2)
    screen[:52] = 0
    screen[:, 1920:] = 0
    return screen


def battle_screen() -> np.ndarray:
    path = (
        ROOT
        / "tests"
        / "fixtures"
        / "epic7_story"
        / "battle_auto_on_live_20260809.png"
    )
    return np.asarray(Image.open(path).convert("RGB"))[:1132, :1982]


def test_static_unknown_never_clicks_and_hands_back_to_the_caller():
    """静止的未知页面：**一个点都不点**，直接交还上层（上层按超时收尾）。

    ⚠️ 2026-09-26 这条用例整个翻过来：它以前守的是「点屏幕中央 4 次」，
    而那正是用户当场抓包的现象（「眼睛瞎了一直点中间」）。点中央没有判据、
    常常落在列表空白处，是瞎猜不是处理。现在只等、只报、不动手。
    """
    screen = static_game_screen()
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    with TemporaryDirectory() as directory:
        runtime = Runtime(
            lambda: screen,
            clicks.append,
            diagnostic_dir=Path(directory),
            emit=logs.append,
        )
        wake = UnknownScreenWake(runtime)

        results = [wake.handle(screen, context="story:results") for _ in range(4)]

        diagnostics = sorted(path.name for path in Path(directory).glob("*.png"))

    # 第一帧记基准、第二帧与基准一致 ⇒ 「静止且认不出」这个结论有两帧证据，
    # 从第二帧起就交还上层，此后保持 EXHAUSTED（不再有任何多余动作）。
    assert results[:2] == [
        UnknownWakeResult.WAITING,
        UnknownWakeResult.EXHAUSTED,
    ]
    assert set(results[2:]) == {UnknownWakeResult.EXHAUSTED}
    assert clicks == []
    assert any(name.endswith("_unknown_screen_unresolved.png") for name in diagnostics)
    assert any("不点任何地方" in line for line in logs)


def test_animated_unknown_page_stops_waiting_after_frame_limit():
    """带动画的未知画面（如英雄详情立绘）不能无限等待唤醒。"""
    screen = static_game_screen()
    screen[300:800, 300:1600] = 50
    frame_count = 20
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    with TemporaryDirectory() as directory:
        runtime = Runtime(
            lambda: screen,
            clicks.append,
            diagnostic_dir=Path(directory),
            emit=logs.append,
        )
        wake = UnknownScreenWake(runtime)

        results = []
        for i in range(frame_count):
            screen[300:800, 300:1600] = 50 + i * 10
            results.append(wake.handle(screen, context="hero:英雄列表"))

        diagnostics = sorted(path.name for path in Path(directory).glob("*.png"))

    # 画面始终在变：从未稳定，因此不应触发任何唤醒点击
    # 第 max_waiting_frames 帧起持续 EXHAUSTED
    waiting_count = sum(1 for r in results if r is UnknownWakeResult.WAITING)
    exhausted_count = sum(1 for r in results if r is UnknownWakeResult.EXHAUSTED)
    assert waiting_count == 14
    assert exhausted_count == 6
    assert waiting_count + exhausted_count == frame_count
    assert clicks == []
    assert any(name.endswith("_unknown_animated_page.png") for name in diagnostics)
    assert any("未知画面等待达到" in line for line in logs)


def test_black_dynamic_and_battle_frames_are_never_clicked():
    static = static_game_screen()
    dynamic = static.copy()
    dynamic[200:850, 200:1700] = 240
    clicks: list[tuple[int, int]] = []
    wake = UnknownScreenWake(Runtime(lambda: static, clicks.append, emit=lambda _: None))

    assert wake.handle(np.zeros_like(static), context="story:results") is UnknownWakeResult.SKIPPED
    assert wake.handle(static, context="story:results") is UnknownWakeResult.WAITING
    assert wake.handle(dynamic, context="story:results") is UnknownWakeResult.WAITING
    assert wake.handle(battle_screen(), context="story:results") is UnknownWakeResult.SKIPPED
    assert clicks == []


def test_colorful_non_game_frame_without_render_borders_is_never_clicked():
    desktop = static_game_screen()
    desktop[:52] = 80
    desktop[:, 1920:] = 80
    clicks: list[tuple[int, int]] = []
    wake = UnknownScreenWake(Runtime(lambda: desktop, clicks.append, emit=lambda _: None))

    assert wake.handle(desktop, context="story:results") is UnknownWakeResult.SKIPPED
    assert wake.handle(desktop, context="story:results") is UnknownWakeResult.SKIPPED
    assert clicks == []


def test_locked_recovery_and_dry_run_never_click():
    screen = static_game_screen()
    clicks: list[tuple[int, int]] = []
    gate = RecoveryGate()
    gate.lock(mode="story", cycle=1)
    live = UnknownScreenWake(
        Runtime(lambda: screen, clicks.append, emit=lambda _: None),
        recovery_gate=gate,
    )
    dry = UnknownScreenWake(
        Runtime(
            lambda: screen,
            clicks.append,
            dry_run=True,
            emit=lambda _: None,
        )
    )

    assert live.handle(screen, context="story:results") is UnknownWakeResult.SKIPPED
    assert dry.handle(screen, context="story:results") is UnknownWakeResult.SKIPPED
    assert clicks == []


def test_reset_restarts_the_observation_for_a_new_unknown_page():
    """换了一页（reset）就要从头重新观察，不能拿上一页的结论直接判死。"""
    screen = static_game_screen()
    clicks: list[tuple[int, int]] = []
    wake = UnknownScreenWake(Runtime(lambda: screen, clicks.append, emit=lambda _: None))

    assert wake.handle(screen, context="arena:list") is UnknownWakeResult.WAITING
    wake.reset()
    assert wake.handle(screen, context="arena:list") is UnknownWakeResult.WAITING

    assert clicks == []


def test_unsafe_intermediate_frame_does_not_change_the_verdict():
    """中间夹了黑屏 / 战斗帧（不该动的画面）⇒ 重新观察，结论不提前下。"""
    screen = static_game_screen()
    clicks: list[tuple[int, int]] = []
    wake = UnknownScreenWake(Runtime(lambda: screen, clicks.append, emit=lambda _: None))

    assert wake.handle(screen, context="fodder:results") is UnknownWakeResult.WAITING
    assert wake.handle(np.zeros_like(screen), context="fodder:results") is UnknownWakeResult.SKIPPED
    assert wake.handle(screen, context="fodder:results") is UnknownWakeResult.WAITING
    assert wake.handle(battle_screen(), context="fodder:results") is UnknownWakeResult.SKIPPED
    assert wake.handle(screen, context="fodder:results") is UnknownWakeResult.WAITING
    assert wake.handle(screen, context="fodder:results") is UnknownWakeResult.EXHAUSTED

    assert clicks == []


def test_raw_unknown_matches_legacy_wait_using_real_page_archives(monkeypatch):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = ROOT / "tests" / "fixtures"
    # Historically recorded battle and non-battle pages; no claim of adjacency.
    lobby = read_rgb_fixture(root / "epic7_navigation" / "lobby_battle_event_badge_pc_live_20261203.png", crop_to_reference=False)
    battle = battle_screen()
    raw_lobby = frame_geometry.render_view(lobby)
    raw_battle = frame_geometry.render_view(battle)
    sent = []
    legacy = UnknownScreenWake(Runtime(lambda: lobby, sent.append, emit=lambda _: None))
    content = UnknownScreenWake(Runtime(lambda: raw_lobby, sent.append, emit=lambda _: None))

    def forbid_pad(_render):
        raise AssertionError("Raw observer must not construct the legacy canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_pad)
    for frame in (lobby, lobby, battle, lobby):
        context = "未知页面"
        assert legacy.handle(frame, context=context) is content.handle_content(
            frame_geometry.render_view(frame), context=context,
        )
    assert content.handle_content(raw_battle, context="battle") is UnknownWakeResult.SKIPPED
    assert sent == []


def test_raw_unknown_does_not_mix_domains_or_accept_a_canonical_legacy_frame():
    from auto_game_unified.core import frame_geometry

    legacy = static_game_screen()
    original = frame_geometry.render_view(legacy)
    clicks = []
    wake = UnknownScreenWake(Runtime(lambda: legacy, clicks.append, emit=lambda _: None))
    assert wake.handle(legacy, context="page") is UnknownWakeResult.WAITING
    assert wake.handle_content(original, context="page") is UnknownWakeResult.WAITING
    assert wake.handle_content(legacy, context="page") is UnknownWakeResult.SKIPPED
    assert wake.handle_content(original.astype(np.float32), context="page") is UnknownWakeResult.SKIPPED
    assert wake.handle_content(original, context="page") is UnknownWakeResult.WAITING
    assert wake.handle_content(original, context="page") is UnknownWakeResult.EXHAUSTED
    assert wake.handle(legacy, context="page") is UnknownWakeResult.WAITING
    assert clicks == []


def test_declared_raw_runtime_waits_on_unknown_and_never_uses_legacy_geometry(monkeypatch, tmp_path):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    origin = ROOT / "tests" / "fixtures" / "epic7_navigation" / "lobby_spectator_live_20261122.png"
    archived = read_rgb_fixture(origin, crop_to_reference=False)
    raw = frame_geometry.render_view(archived).copy()
    clicks = []

    def forbidden(*_args, **_kwargs):
        raise AssertionError("original-path unknown observation may not use the legacy canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbidden)
    runtime = Runtime(
        lambda: raw.copy(), clicks.append, raw_landscape_capture=True,
        diagnostic_dir=tmp_path, emit=lambda _: None,
    )
    wake = UnknownScreenWake(runtime)
    assert wake.handle(runtime.capture(), context="等待导航") is UnknownWakeResult.WAITING
    assert wake.handle(archived, context="等待导航") is UnknownWakeResult.SKIPPED
    assert wake.handle(runtime.capture(), context="等待导航") is UnknownWakeResult.WAITING
    assert wake.handle(runtime.capture(), context="等待导航") is UnknownWakeResult.EXHAUSTED
    assert len(list(tmp_path.glob("*unknown_screen_unresolved.png"))) == 1
    assert clicks == []
