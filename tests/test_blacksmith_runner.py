"""铁匠之路连续运行回放：真实 Runner + 受控截图/点击/时钟。

这些用例覆盖退回单第 1 项（运行中断与转场超时）与第 3 项（错误起点）。
截图回调只按当前页面返回帧，点击回调只记录落点；只有点中预期控件才切到下一页，
因此能证明「主循环真的走完了」，而不是只测 next_action。
"""

from pathlib import Path

import cv2
import numpy as np
import pytest

from auto_game_unified.core.frame_geometry import is_content_point
from auto_game_unified.core.image_io import imread
from auto_game_unified.core.runtime import ManualStop
from auto_game_unified.tests.fixture_images import read_rgb_fixture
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
    "low": "emu_18_fever_consumed_01.png",
    "reward": "emu_02_reward_01.png",
    "next_reward": "emu_02_after_reward_01.png",
    "done": "emu_02_rewards_done_01.png",
    "skills_ready": "emu_03_after_sell_01.png",
    "moved": "emu_10_skill_upgraded_01.png",
    "locked": "emu_11_skills_no_arrow_01.png",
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
    return read_rgb_fixture(FIXTURES / _FRAMES[name])


class _ScenarioFrames(dict):
    """Decode only the original pages this scenario actually visits.

    Entries are private writable copies; repeated accesses within one runtime
    retain the same array so intentional frame edits are not lost.
    """
    def __missing__(self, key):
        if key not in _FRAMES:
            raise KeyError(key)
        pixels = _frame(key)
        self[key] = pixels
        return pixels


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
        self.frames = _ScenarioFrames()
        # 用真实低库存区域隔离挑战和狂热，原挑战帧 138/175 应先卖。
        self.frames[HOME][803:968, 1200:1460] = self.frames["low"][803:968, 1200:1460]
        self.frames["fever"] = self.frames["skills_ready"].copy()
        self.frames["fever"][578:688, 110:168] = self.frames[HOME][578:688, 110:168]
        self.frames["idle"] = self.frames["fever"].copy()
        self.frames["idle"][793:1078, 1470:1640] = self.frames["low"][793:1078, 1470:1640]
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
        assert is_content_point(point)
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


def _install_popup_guard(rt):
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.global_popups import (
        Epic7GlobalPopupGuard, load_network_reconnect_templates, load_smith_upgrade_templates,
    )

    root = TEMPLATES.parent / "global"
    capture = Runtime(rt.capture, lambda point: rt.click(point, "dismiss-smith-upgrade"),
                      monotonic=rt.now, emit=rt.log)
    capture.set_capture_guard(Epic7GlobalPopupGuard(
        load_network_reconnect_templates(root),
        smith_upgrade_templates=load_smith_upgrade_templates(root),
        sleep=rt.sleep, now=rt.now,
    ))
    rt.capture = capture.capture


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
    if UPGRADE in script.values():
        _install_popup_guard(runtime)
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
        HOME,
        {"open_challenge": CHALLENGE_PANEL, "start_challenge": BATTLE,
         "confirm_challenge_win": UPGRADE, "dismiss-smith-upgrade": "idle"},
        max_captures=24,
        auto_advance=(BATTLE, 6, WIN),
    )
    names = [name for _point, name in runtime.clicks]
    assert names == ["open_challenge", "start_challenge", "confirm_challenge_win", "dismiss-smith-upgrade"]
    assert runtime.clicks[1][0] == (960, 948)
    assert runtime.clicks[2][0] == (960, 775)
    assert "confirm_challenge_win" in names
    assert "重新挑战" not in " ".join(names)


def test_storage_transition_reaches_sell_all():
    """满箱主页 → 保管箱 → 一键出售：两次点击都要发生。"""

    runtime = _run(
        "full_home",
        {"open_storage": STORAGE, "sell_all": "full_home"},
        max_captures=16,
    )
    names = [name for _point, name in runtime.clicks]
    assert names == ["open_storage", "sell_all"]


def test_challenge_transition_reaches_start():
    """主页 → 挑战面板 → 开战。"""

    runtime = _run(
        HOME,
        {"open_challenge": CHALLENGE_PANEL, "start_challenge": BATTLE},
        max_captures=40,
    )
    names = [name for _point, name in runtime.clicks]
    assert names[:2] == ["open_challenge", "start_challenge"]


@pytest.mark.parametrize("start", [STORAGE, SKILL, CHALLENGE_PANEL, BATTLE])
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


def test_home_waits_past_three_minutes_and_finishes_naturally():
    rt = ScriptedRuntime("idle", {})
    runner = BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt,
                              sleep=lambda _: rt.sleep(20), duration_seconds=260)
    runner.run(1)
    assert runner.natural_end and not rt.clicks
    assert any("监控汇总" in line for line in rt.messages)


def test_fever_once_then_wait():
    rt = _run("fever", {"activate_fever": "idle"}, max_captures=10)
    assert [name for _, name in rt.clicks] == ["activate_fever"]
    assert rt.clicks[0][0] == (1548, 968)


def test_fever_uses_shared_four_click_limit():
    rt = ScriptedRuntime("fever", {}, max_captures=65)
    runner = BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep, poll_seconds=0.5)
    with pytest.raises(RuntimeError, match="activate_fever 点击4次后画面未推进"):
        runner.run(max_cycles=1)
    assert [name for _, name in rt.clicks] == ["activate_fever"] * 4


def test_unreadable_fever_does_not_reset_public_attempts():
    rt = ScriptedRuntime("fever", {}, max_captures=60)
    unclear = rt.frames["fever"].copy()
    unclear[971:1021, 1486:1616] = 0
    capture = rt.capture

    def intermittent():
        screen = capture()
        return unclear if 5 <= rt.captures <= 6 else screen

    rt.capture = intermittent
    runner = BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep, poll_seconds=1)
    with pytest.raises(RuntimeError, match="activate_fever 点击4次"):
        runner.run(1)
    assert len(rt.clicks) == 4


def test_fever_retries_until_percentage_drops():
    rt = ScriptedRuntime("fever", {}, max_captures=32)
    times = []

    def click(point, name):
        assert is_content_point(point)
        assert name == "activate_fever"
        times.append(rt.now())
        if len(times) == 2:
            rt.current = "idle"

    rt.click = click
    runner = BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep, poll_seconds=0.5)
    with pytest.raises(ManualStop):
        runner.run(max_cycles=1)
    assert len(times) == 2
    assert 5 <= times[1] - times[0] < 7


def test_fever_flame_alone_is_not_full():
    rt = ScriptedRuntime("fever", {})
    screen = rt.frames["fever"]
    screen[971:1021, 1486:1616] = rt.frames["idle"][971:1021, 1486:1616]
    assert build_blacksmith_machine(TEMPLATES).next_action(screen) is None


def test_fever_still_full_after_reconnect_does_not_block_storage():
    # 全局弹窗处理期间没有业务帧。恢复后满值仍在，但装备已经达到出售条件。
    rt = ScriptedRuntime("fever", {"open_storage": STORAGE, "sell_all": "idle"}, max_captures=16)
    runner = BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep)
    capture = rt.capture

    def reconnect():
        if rt.captures == 5:
            rt.now_value += 206
            rt.current = "full_home"
        return capture()

    rt.capture = reconnect
    with pytest.raises(ManualStop):
        runner.run(max_cycles=1)
    assert [name for _, name in rt.clicks] == ["activate_fever", "open_storage", "sell_all"]


def test_changed_card_allows_next_click():
    rt = ScriptedRuntime("skills_ready", {"open_skill_panel": SKILL}, max_captures=24)
    def click(point, name):
        assert is_content_point(point)
        rt.clicks.append((point, name))
        rt.current = {"skills_ready": SKILL, SKILL: "moved", "moved": "locked", "locked": "idle"}[rt.current]
    rt.click = click
    with pytest.raises(ManualStop):
        BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep).run(1)
    assert [n for _, n in rt.clicks] == ["open_skill_panel", "upgrade_skill", "upgrade_skill", "close_skill_panel"]
    assert rt.clicks[1][0] == (220, 943)
    assert rt.clicks[3][0] == (56, 48)


@pytest.mark.parametrize("start,script,action", [
    ("skills_ready", {}, "open_skill_panel"),
    ("skills_ready", {"open_skill_panel": "locked"}, "close_skill_panel"),
    ("skills_ready", {"open_skill_panel": SKILL}, "upgrade_skill"),
    ("reward", {}, "claim_reward"),
    ("full_home", {}, "open_storage"),
    ("full_home", {"open_storage": STORAGE}, "sell_all"),
    (HOME, {}, "open_challenge"),
    (HOME, {"open_challenge": CHALLENGE_PANEL}, "start_challenge"),
    (HOME, {"open_challenge": CHALLENGE_PANEL, "start_challenge": WIN}, "confirm_challenge_win"),
])
def test_unchanged_target_uses_public_retry_limit(start, script, action):
    rt = ScriptedRuntime(start, script, max_captures=40)
    runner = BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep, poll_seconds=3)
    runner._TIMEOUT_SECONDS = dict.fromkeys(runner._TIMEOUT_SECONDS, 12)
    with pytest.raises(RuntimeError, match=f"{action} 点击4次后画面未推进"):
        runner.run(1)
    assert [name for _, name in rt.clicks].count(action) == 4
    assert any(f"动作={action} 尝试=4/4" in line for line in rt.messages)


def test_same_skill_price_change_resets_attempts():
    rt = ScriptedRuntime("skills_ready", {"open_skill_panel": SKILL}, max_captures=40)
    rt.frames["after"] = rt.frames[SKILL].copy()
    for key, name in [(SKILL, "pc_skill_before_14"), ("after", "pc_skill_after_14")]:
        card = imread(str(FIXTURES / f"{name}.png"))
        rt.frames[key][588:968, 100:370] = card[:, :, ::-1]
    click = rt.click

    def upgrade(point, name):
        assert is_content_point(point)
        click(point, name)
        if name == "upgrade_skill" and len(rt.clicks) == 5:
            rt.current = "after"

    rt.click = upgrade
    runner = BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep, poll_seconds=3)
    with pytest.raises(RuntimeError, match="upgrade_skill 点击4次"):
        runner.run(1)
    assert [n for _, n in rt.clicks].count("upgrade_skill") == 8


def test_one_of_one_reward_precedes_fever():
    rt = ScriptedRuntime("fever", {})
    card = imread(str(FIXTURES / "emu_reward_one_14.png"))
    rt.frames["fever"][93:278, 1460:1890] = card[:, :, ::-1]
    assert build_blacksmith_machine(TEMPLATES).next_action(rt.frames["fever"]).name == "claim_reward"


def test_unreadable_reward_after_click_does_not_allow_another_action():
    rt = ScriptedRuntime("reward", {"claim_reward": "unclear"}, max_captures=12)
    rt.frames["unclear"] = rt.frames["reward"].copy()
    rt.frames["unclear"][218:268, 1595:1755] = 0
    runner = BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep)
    with pytest.raises(ManualStop):
        runner.run(1)
    assert [name for _, name in rt.clicks] == ["claim_reward"]


def test_rewards_then_one_sale_and_no_repeat_on_unchanged_full_box():
    rt = ScriptedRuntime("reward", {}, max_captures=24)
    path = iter([("claim_reward", "next_reward"), ("claim_reward", "done"),
                 ("open_storage", STORAGE), ("sell_all", "full_home")])

    def click(point, name):
        assert is_content_point(point)
        expected, target = next(path)
        assert expected == name
        rt.clicks.append((point, name))
        rt.current = target

    rt.click = click
    with pytest.raises(ManualStop):
        BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep).run(1)
    assert len(rt.clicks) == 4


@pytest.mark.parametrize("stuck", [False, True])
def test_challenge_losses_then_win(monkeypatch, stuck):
    from auto_game_unified.games.epic7 import blacksmith

    # 仅模拟失败页文字框，战斗、胜利及结算取真实帧。
    result = np.zeros_like(_frame(BATTLE))
    rows = [
        ([[240, 50], [560, 50], [560, 120], [240, 120]], "升级挑战失败", .99),
        ([[445, 550], [605, 550], [605, 610], [445, 610]], "重新挑战", .99),
    ]
    original = blacksmith.run_ocr

    def ocr(engine, image, **kwargs):
        if image.shape == (720, 820, 3):
            return rows, None
        return original(engine, image, **kwargs)

    monkeypatch.setattr(blacksmith, "run_ocr", ocr)
    rt = ScriptedRuntime(HOME, {}, max_captures=60)
    rt.frames["failed"] = result
    steps = iter([
        ("open_challenge", CHALLENGE_PANEL), ("start_challenge", BATTLE),
        *[("retry_challenge", BATTLE)] * 4,
        ("confirm_challenge_win", UPGRADE), ("dismiss-smith-upgrade", "idle"),
    ])

    def click(point, name):
        assert is_content_point(point)
        if stuck and name == "retry_challenge":
            rt.clicks.append((point, name))
            return
        expected, target = next(steps)
        assert name == expected
        if name == "retry_challenge":
            assert point == (1075, 788)
        rt.clicks.append((point, name))
        rt.current = target
        rt._page_captures = 0
        if target == BATTLE:
            wins = len(rt.clicks) == 6
            rt.auto_advance = (BATTLE, 4, WIN if wins else "failed")

    rt.click = click
    _install_popup_guard(rt)
    runner = BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep)
    if stuck:
        with pytest.raises(RuntimeError, match="retry_challenge 点击4次"):
            runner.run(1)
        assert [n for _, n in rt.clicks].count("retry_challenge") == 4
        return
    with pytest.raises(ManualStop):
        runner.run(1)
    assert len(rt.clicks) == 8


def test_no_retry_at_deadline():
    rt = ScriptedRuntime(HOME, {"open_challenge": CHALLENGE_PANEL,
                                "start_challenge": BATTLE},
                         auto_advance=(BATTLE, 10, WIN))
    runner = BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep,
                              duration_seconds=6)
    runner.run(1)
    assert runner.natural_end
    assert [name for _, name in rt.clicks] == ["open_challenge", "start_challenge"]


def test_solo_rejects_mixed_cli_and_skips_post_run_navigation():
    from auto_game_unified.games.epic7.daily_tasks import run_daily_tasks
    from types import SimpleNamespace
    for modes in (["blacksmith", "arena"], ["arena", "blacksmith"]):
        with pytest.raises(ValueError, match="单独"):
            run_daily_tasks(selected=modes, dry_run=False, run_mode=lambda **kw: pytest.fail("混跑"))
    run_daily_tasks(selected=["blacksmith"], dry_run=False,
                    run_mode=lambda **kw: SimpleNamespace(completed_cycles=0, natural_end=True),
                    inspect=lambda: pytest.fail("不得离开活动巡检"))


def test_reconnect_does_not_extend_hours():
    from auto_game_unified.core.runtime import Runtime
    elapsed = [0]
    clicks = []
    screen = _frame("reward")
    runtime = Runtime(lambda: screen, clicks.append, monotonic=lambda: elapsed[0])
    def guard(rt, image):
        if elapsed[0] >= 2:
            elapsed[0] += 3600
            return image, True
        return image, False
    runtime.set_capture_guard(guard)
    def sleep(seconds):
        elapsed[0] += seconds
        if elapsed[0] > 8000:
            raise AssertionError("断线时间被排除")
    runner = BlacksmithRunner(build_blacksmith_machine(TEMPLATES), runtime,
                              sleep=sleep, duration_seconds=60)
    # 已确认主页后遇到断线，下一次观察已过截止时刻。
    runner.machine.next_action(screen)
    elapsed[0] = 2
    runner.run(1)
    assert not clicks and runner.natural_end


def test_level_popup_returns_to_skill_panel_and_continues_upgrading():
    rt = _run("skills_ready", {"open_skill_panel": SKILL, "upgrade_skill": UPGRADE,
                               "dismiss-smith-upgrade": "moved"}, max_captures=10)
    assert [name for _, name in rt.clicks] == [
        "open_skill_panel", "upgrade_skill", "dismiss-smith-upgrade", "upgrade_skill",
    ]


def test_dismissing_upgrade_does_not_confirm_stale_sale():
    rt = _run("full_home", {"open_storage": STORAGE, "sell_all": UPGRADE,
                            "dismiss-smith-upgrade": "full_home"}, max_captures=16)
    assert [name for _, name in rt.clicks] == ["open_storage", "sell_all", "dismiss-smith-upgrade"]


def test_sale_followed_by_level_popup_and_resumed_forging():
    rt = _run("full_home", {"open_storage": STORAGE, "sell_all": UPGRADE,
                             "dismiss-smith-upgrade": "skills_ready", "open_skill_panel": SKILL},
              max_captures=16)
    assert [name for _, name in rt.clicks] == [
        "open_storage", "sell_all", "dismiss-smith-upgrade", "open_skill_panel", "upgrade_skill",
    ]


def test_manual_stop_after_sale_prevents_followup():
    rt = ScriptedRuntime("full_home", {"open_storage": STORAGE, "sell_all": "skills_ready"},
                         max_captures=4)
    runner = BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep)
    with pytest.raises(ManualStop):
        runner.run(1)
    assert [name for _, name in rt.clicks] == ["open_storage", "sell_all"]


def test_preview_never_starts_the_timer():
    rt = ScriptedRuntime(HOME, {})
    model = build_blacksmith_machine(TEMPLATES)
    BlacksmithRunner(model, rt, duration_seconds=10)
    model.preview(rt.frames[HOME])
    assert not model._started and model._deadline is None


@pytest.mark.parametrize("popup", [False, True])
def test_pc_skill_navigation_finishes_before_new_reward(popup):
    from auto_game_unified.core.matcher import matching_backend

    rt = ScriptedRuntime("skills_ready", {
        "open_skill_panel": UPGRADE if popup else "reward",
        "dismiss-smith-upgrade": "reward", "upgrade_skill": "locked",
        "close_skill_panel": "reward", "claim_reward": "idle",
    }, max_captures=24)
    rt.frames["reward"] = imread(str(FIXTURES / "pc_reward_1123.png"))[:, :, ::-1].copy()
    click = rt.click

    def advance(point, name):
        assert is_content_point(point)
        click(point, name)
        if name == "open_skill_panel":
            rt.script[name] = SKILL

    rt.click = advance
    if popup:
        _install_popup_guard(rt)
    with matching_backend("pc"), pytest.raises(ManualStop):
        BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep, poll_seconds=3).run(1)
    expected = ["open_skill_panel"]
    if popup:
        expected.append("dismiss-smith-upgrade")
    assert [name for _, name in rt.clicks] == expected + [
        "open_skill_panel", "upgrade_skill", "close_skill_panel", "claim_reward",
    ]
    assert any("动作=open_skill_panel 尝试=2/4" in msg for msg in rt.messages)


@pytest.mark.parametrize("start,action", [
    ("full_home", "open_storage"), ("skills_ready", "open_skill_panel"), (HOME, "open_challenge"),
])
def test_new_reward_does_not_reset_navigation_attempts(start, action):
    rt = ScriptedRuntime(start, {action: "changed", "claim_reward": "idle"}, max_captures=40)
    rt.frames["changed"] = rt.frames[start].copy()
    rt.frames["changed"][218:268, 1595:1755] = rt.frames["reward"][218:268, 1595:1755]
    runner = BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep, poll_seconds=3)
    runner._TIMEOUT_SECONDS = dict.fromkeys(runner._TIMEOUT_SECONDS, 12)
    with pytest.raises(RuntimeError, match=f"{action} 点击4次后画面未推进"):
        runner.run(1)
    assert [name for _, name in rt.clicks] == [action] * 4


def test_missing_skill_arrow_does_not_authorize_blind_retry():
    rt = ScriptedRuntime("skills_ready", {"open_skill_panel": "idle"}, max_captures=12)
    with pytest.raises(ManualStop):
        BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep, poll_seconds=3).run(1)
    assert [name for _, name in rt.clicks] == ["open_skill_panel"]


def test_pc_upgrade_first_affordable_then_fifth():
    from auto_game_unified.core.matcher import matching_backend

    rt = ScriptedRuntime("skills_ready", {"open_skill_panel": SKILL}, max_captures=18)
    rt.frames[SKILL] = imread(str(FIXTURES / "pc_skills_1123.png"))[:, :, ::-1].copy()
    rt.frames["fifth"] = rt.frames[SKILL].copy()
    rt.frames["fifth"][848:933, 610:700] = 0
    rt.script.update({"upgrade_skill": "fifth", "close_skill_panel": "idle"})
    click = rt.click

    def advance(point, name):
        assert is_content_point(point)
        click(point, name)
        if name == "upgrade_skill":
            rt.script["upgrade_skill"] = "locked"

    rt.click = advance
    with matching_backend("pc"), pytest.raises(ManualStop):
        BlacksmithRunner(build_blacksmith_machine(TEMPLATES), rt, sleep=rt.sleep).run(1)
    assert [point for point, name in rt.clicks if name == "upgrade_skill"] == [(561, 943), (1584, 943)]


def test_scripted_runtime_original_assets_and_lazy_copy_isolation():
    # Previously every runtime eagerly decoded all 15 assets, even when only
    # one page was exercised. Keep every asset's real decode as a separate
    # explicit contract, and assert per-runtime writable isolation.
    for name, filename in _FRAMES.items():
        direct = cv2.cvtColor(imread(str(FIXTURES / filename)), cv2.COLOR_BGR2RGB)
        cached = _frame(name)
        assert cached.shape == (1080, 1920, 3) and cached.dtype == np.uint8
        np.testing.assert_array_equal(cached, direct)
        assert not np.shares_memory(cached, direct)
    first = ScriptedRuntime(HOME, {})
    second = ScriptedRuntime(HOME, {})
    assert "reward" not in first.frames and "reward" not in second.frames
    a, b = first.frames["reward"], second.frames["reward"]
    np.testing.assert_array_equal(a, b)
    assert not np.shares_memory(a, b)
    a[0, 0, 0] ^= 255
    assert a[0, 0, 0] != b[0, 0, 0]
    assert first.frames["reward"] is a

@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_blacksmith_sale_receipt_and_closeout(monkeypatch, tmp_path, backend):
    from auto_game_unified.tests.fixture_images import require_original_frame
    from auto_game_unified.tests.test_shared_pc_business_replay import _replay_blacksmith

    require_original_frame(monkeypatch)
    _replay_blacksmith(monkeypatch, tmp_path, backend, scenario="sale")
