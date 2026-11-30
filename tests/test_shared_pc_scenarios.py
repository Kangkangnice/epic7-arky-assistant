"""Replay the recorded achievement entry and reward segments offline."""

from pathlib import Path

import cv2
import pytest

from auto_game_unified import main
from auto_game_unified.core import matcher
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.hero_transition import SafetyClass
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.test_achievement import load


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


def test_pc_max_imprint_page_stays_unknown_and_never_acts():
    """满刻印页必须停在 UNKNOWN：判成 NON_SSS 会把它当材料送进合成或传送。

    2026-11-08 的 PC 现场帧里，底部挂「已达最高献身技能级别」、绿按钮不出现，
    而共享判据既认不出刻印评级、又因按钮区的橙色提示条把
    ``imprint_button_saturation`` 读到 157 ⇒ 原逻辑返回 NON_SSS。
    """
    frame = _read_fixture("epic7_hero_pc", "imprint_max_level_pc_live_20261108.png")
    machine = _pc_machine("hero_synthesis", "hero_list")

    assert machine._classify_current_hero(frame) is SafetyClass.UNKNOWN
    for _ in range(3):
        assert machine.next_action(frame) is None


def test_pc_hero_list_still_reads_an_ordinary_hero_as_non_sss():
    """同一套共享判据在英雄列表上仍能放行普通英雄（保护不能变成一律阻断）。"""
    frame = _read_fixture("epic7_hero_pc", "list_reddot_pc_live_20261108.png")
    machine = _pc_machine("hero_synthesis", "hero_list")

    assert machine._classify_current_hero(frame) is SafetyClass.NON_SSS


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
        path = Path(filename).resolve()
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
        wheel=unexpected_input, emit=logs.append, monotonic=lambda: ticks / 4,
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
        )

    assert len(clicks) == len(regions)
    assert sum("执行点击 动作=claim-all " in line for line in logs) == 1
    assert sum("执行点击 动作=close-reward-popup " in line for line in logs) == 1
    assert reads
    assert not [path for path in reads if "pc" in path.parts]
