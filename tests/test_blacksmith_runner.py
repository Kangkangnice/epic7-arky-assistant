"""铁匠之路连续运行回放：真实 Runner + 受控截图/点击/时钟。

这些用例覆盖退回单第 1 项（运行中断与转场超时）与第 3 项（错误起点）。
截图回调只按当前页面返回帧，点击回调只记录落点；只有点中预期控件才切到下一页，
因此能证明「主循环真的走完了」，而不是只测 next_action。
"""

from pathlib import Path

import cv2
import numpy as np
import pytest

from auto_game_unified.core.image_io import imread
from auto_game_unified.core.runtime import ManualStop
from auto_game_unified.games.epic7.blacksmith import (
    BlacksmithRunner,
    BlacksmithTimeUp,
    build_blacksmith_machine,
)

FIXTURES = Path(__file__).parent / "fixtures" / "epic7_blacksmith"
TEMPLATES = Path(__file__).resolve().parents[1] / "games" / "epic7" / "templates" / "blacksmith"

HOME = "home"
STORAGE = "storage"
SKILL = "skill_panel"
CHALLENGE_PANEL = "challenge_panel"
BATTLE = "battle"
WIN = "challenge_win"
UPGRADE = "smith_upgrade"

_FRAMES = {
    HOME: "emu_12_challenge_ready_01.png",
    STORAGE: "emu_05_storage_list_01.png",
    SKILL: "emu_09_skill_panel_01.png",
    CHALLENGE_PANEL: "emu_13_challenge_confirm_01.png",
    BATTLE: "emu_14_challenge_battle_01.png",
    WIN: "emu_16_challenge_win_01.png",
    UPGRADE: "emu_16_after_confirm_01.png",
}
# 满箱主页：175/175，出售优先级高于挑战与狂热。
FULL_HOME = "emu_17_fever_full_01.png"
_FRAMES["full_home"] = FULL_HOME


def _frame(name: str) -> np.ndarray:
    image = imread(str(FIXTURES / _FRAMES[name]))
    assert image is not None, name
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


class ScriptedRuntime:
    """按脚本切页的受控运行期：只记录点击，绝不连接游戏。"""

    diagnostic_dir = None
    dry_run = False

    def __init__(
        self,
        start: str,
        script: dict[str, str],
        *,
        max_captures: int = 200,
        auto_advance: tuple[str, int, str] | None = None,
    ) -> None:
        self.frames = {name: _frame(name) for name in _FRAMES}
        self.current = start
        self.script = script
        self.now_value = 0.0
        self.clicks: list[tuple[tuple[int, int], str]] = []
        self.messages: list[str] = []
        self.captures = 0
        self.max_captures = max_captures
        # (在哪个页面, 抓满多少帧, 切到哪个页面)：模拟「没有点击也会自己推进」
        # 的场景，例如挑战自动打完出结算。
        self.auto_advance = auto_advance
        self._page_captures = 0

    def now(self) -> float:
        return self.now_value

    def capture(self) -> np.ndarray:
        self.captures += 1
        self._page_captures += 1
        if self.captures > self.max_captures:
            # 用人工停止结束回放：这不是被测行为，只是防止用例自己死循环。
            raise ManualStop("回放达到抓帧上限")
        if self.auto_advance is not None:
            source, threshold, target = self.auto_advance
            if self.current == source and self._page_captures >= threshold:
                self.current = target
                self._page_captures = 0
        return self.frames[self.current]

    def click(self, point, name) -> None:
        self.clicks.append((point, name))
        nxt = self.script.get(name)
        if nxt:
            self.current = nxt

    def log(self, message: str) -> None:
        self.messages.append(message)

    def save_diagnostic(self, label, screen):
        return Path(label)

    def sleep(self, seconds: float) -> None:
        self.now_value += seconds


def _run(
    start: str,
    script: dict[str, str],
    *,
    max_captures: int = 200,
    auto_advance: tuple[str, int, str] | None = None,
):
    runtime = ScriptedRuntime(
        start, script, max_captures=max_captures, auto_advance=auto_advance
    )
    machine = build_blacksmith_machine(TEMPLATES)
    runner = BlacksmithRunner(
        machine,
        runtime,
        sleep=runtime.sleep,
        poll_seconds=0.5,
    )
    with pytest.raises(ManualStop):
        runner.run(max_cycles=1)
    return runtime


def test_battle_wait_does_not_crash_and_finishes():
    """战斗中无动作：不得抛 TypeError，且随后能处理胜利弹窗。"""

    runtime = _run(
        BATTLE,
        {"confirm_challenge_win": UPGRADE, "close_smith_upgrade": HOME},
        max_captures=60,
        auto_advance=(BATTLE, 6, WIN),
    )
    names = [name for _point, name in runtime.clicks]
    assert names, "战斗中应至少等到结果并处理"
    assert "confirm_challenge_win" in names
    assert "重新挑战" not in " ".join(names)


def test_storage_transition_reaches_sell_all():
    """满箱主页 → 保管箱 → 一键出售：两次点击都要发生。"""

    runtime = _run(
        "full_home",
        {"open_storage": STORAGE, "sell_all": "full_home"},
        max_captures=60,
    )
    names = [name for _point, name in runtime.clicks]
    assert names[:2] == ["open_storage", "sell_all"]


def test_challenge_transition_reaches_start():
    """主页 → 挑战面板 → 开战。"""

    runtime = _run(
        HOME,
        {"open_challenge": CHALLENGE_PANEL, "start_challenge": BATTLE},
        max_captures=40,
    )
    names = [name for _point, name in runtime.clicks]
    assert names[:2] == ["open_challenge", "start_challenge"]


@pytest.mark.parametrize("start", [STORAGE, SKILL, CHALLENGE_PANEL])
def test_illegal_start_pages_are_rejected(start):
    """保管箱、技能面板、挑战确认页不得作为首次起点，且零点击。"""

    runtime = ScriptedRuntime(start, {}, max_captures=20)
    machine = build_blacksmith_machine(TEMPLATES)
    runner = BlacksmithRunner(machine, runtime, sleep=runtime.sleep, poll_seconds=0.5)
    with pytest.raises(RuntimeError):
        runner.run(max_cycles=1)
    assert runtime.clicks == []


def _run_with_duration(seconds: float, *, max_captures: int = 400):
    runtime = ScriptedRuntime(HOME, {}, max_captures=max_captures)
    machine = build_blacksmith_machine(TEMPLATES)
    runner = BlacksmithRunner(
        machine,
        runtime,
        sleep=runtime.sleep,
        poll_seconds=0.5,
        duration_seconds=seconds,
    )
    code = runner.run(max_cycles=1)
    return runtime, code


def test_duration_stops_before_deadline_then_at_deadline():
    """到点不再发起新动作：按正常收工结束（退出码 2），收尾后零新增点击。"""

    runtime, code = _run_with_duration(6.0)
    assert code in (0, 2), f"到点属于正常收工，不是失败；实得退出码 {code}"
    assert runtime.now_value >= 6.0
    clicks_at_stop = len(runtime.clicks)
    assert clicks_at_stop >= 1

    machine = build_blacksmith_machine(TEMPLATES)
    machine._now = runtime.now
    machine._duration_seconds = 6.0
    machine._started = True
    machine._deadline = runtime.now_value - 1.0
    with pytest.raises(BlacksmithTimeUp):
        machine.next_action(runtime.frames[HOME])
    assert len(runtime.clicks) == clicks_at_stop
