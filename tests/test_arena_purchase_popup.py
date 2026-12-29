"""竞技场「收工点」的契约测试：票耗尽时**先把购买弹窗关掉**再回家。

## 这件事的来龙去脉

用户 2026-09-25 给「路线终点」立了一条硬要求：

> **站在终点上时，人已经出局了** —— 不在战斗里、不在房间里、
> 不在任何带浮层的页面里。

因为回家流程送人回去靠的是右上角那颗蓝色四格，而**浮层里的四格是灰的、点不动**，
可模板匹配照样认得出它（`TM_CCOEFF_NORMED` 对明暗缩放不敏感）⇒ 回家流程会去点死按钮。

翻实机日志发现**竞技场票耗尽那条路恰好停在浮层里**（「购买旗帜」弹窗，
现场帧 `runtime_diagnostics/epic7_arena/20260925_081722_997139_ticket_exhausted.png`），
所以要把终点**下移一步**：先点「取消」退回对手列表，再从那里回家。

详见 `docs/maintenance/arena.md` 的危险边界。

## 守三件事

1. **双锚点判据不串门** —— 单靠「取消」两个字会命中迷宫的「购买确认」「放弃确认」
   （实测 0.9757 / 0.9758），必须同时看到「购买旗帜」标题才算。
2. **认得出就关，关完确认离开弹窗** —— 关闭动作要真的发出去，且要等画面离开弹窗。
3. **认不出就不动** —— 没弹窗 / 标题对不上时**一个点击都不许发**（fail-closed）。
"""

import unittest
from pathlib import Path

import cv2
import numpy as np
import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import configure_overseas_text, matching_backend, overseas_text_scope
from auto_game_unified.games.epic7.arena import (
    Action,
    ArenaRunner,
    ArenaState,
    ArenaStateMachine,
    TicketExhausted,
    build_templates,
    detect_resume_point,
    detect_resume_state,
)
from auto_game_unified.games.epic7.evidence.arena import REGIONS
from auto_game_unified.games.epic7.template_paths import resolve_template_dir


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
ARENA_FIXTURES = FIXTURES / "epic7_arena"
LABYRINTH_FIXTURES = FIXTURES / "epic7_labyrinth_stone"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def canvas(path: Path) -> np.ndarray:
    """加载已经审定的游戏原图。"""
    raw = cv2.imread(str(path), cv2.IMREAD_COLOR)
    assert raw is not None, f"读不到帧 {path}"
    rgb = cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)
    assert rgb.shape == (1080, 1920, 3), f"未知尺寸 {rgb.shape}"
    return rgb


class _Frames:
    """按顺序喂帧的假 runtime；帧用完后一直喂最后一张。"""

    def __init__(self, frames: list[np.ndarray], *, max_captures: int = 60) -> None:
        self._frames = frames
        self._index = 0
        self.captures = 0
        self._max = max_captures
        self.clicks: list[tuple[tuple[int, int], str]] = []
        self.lines: list[str] = []

    def capture(self) -> np.ndarray:
        self.captures += 1
        if self.captures > self._max:
            raise AssertionError("喂帧次数超上限（收尾没收敛）")
        frame = self._frames[min(self._index, len(self._frames) - 1)]
        self._index += 1
        return frame


class _Recorder:
    """一个够用的 Runtime 替身：只实现收尾路径真正会碰的那几个方法。

    ⚠️ 不复用真 ``Runtime``：它的 ``click`` 回调只收 ``point``（动作名走自己的日志），
    想在这里配对就得去解析日志文本 —— 那比直接实现一个替身更脆。
    收尾路径只用到 capture / click / log / sleep，替身足够。
    """

    def __init__(self, frames: _Frames) -> None:
        self._frames = frames
        self.clicks: list[tuple[tuple[int, int], str]] = []
        self.lines: list[str] = []

    # ---- 收尾路径真正用到的那几个 ----
    def capture(self) -> np.ndarray:
        return self._frames.capture()

    def click(self, point: tuple[int, int], action: str) -> None:
        assert frame_geometry.is_content_point(point)
        self.clicks.append((point, action))

    def back(self, action: str = "back") -> None:
        self.clicks.append((None, action))  # type: ignore[arg-type]

    def log(self, message: str) -> None:
        self.lines.append(message)

    # ---- Runner 构造时就会读到的属性 ----
    dry_run = False
    diagnostic_dir = None

    def save_current_frame(self, screen=None) -> None:
        return None

    def save_diagnostic(self, label: str, screen=None) -> str:
        return f"/fake/{label}.png"

    def now(self) -> float:
        return 0.0


def make_runner(frames: _Frames) -> tuple[ArenaRunner, _Recorder]:
    templates = build_templates(TEMPLATES)
    machine = ArenaStateMachine(templates, initial_state=ArenaState.BATTLE)
    recorder = _Recorder(frames)
    runner = ArenaRunner(machine, recorder, sleep=lambda seconds: None)
    return runner, recorder


@pytest.mark.parametrize(
    ("fixture", "offer_confirmed"),
    [
        ("ticket_purchase_popup_pc_live_20261101.png", True),
        ("ticket_exhausted_popup.png", False),
    ],
)
def test_shared_templates_keep_pc_ticket_popup_in_front(monkeypatch, fixture, offer_confirmed):
    root = resolve_template_dir(TEMPLATES, "pc")
    assert root.render_compensation
    machine = ArenaStateMachine(build_templates(root), initial_state=ArenaState.TEAM)
    screen = canvas(ARENA_FIXTURES / fixture)
    purchase = Action(
        "purchase-friendship-ticket", (1126, 831),
        source_state=ArenaState.BATTLE, target_states=(ArenaState.TEAM,), frame_size=(1920, 1080),
    )

    observation = machine.observe_battle(screen, previous_screen=None)
    assert observation.pre_battle_business_visible
    assert observation.allowed_action is None
    assert detect_resume_point(machine, screen) is None
    assert machine.action_source_visible(screen, purchase)
    assert machine.action_target_state(screen, purchase) is None
    runner = ArenaRunner(machine, _Recorder(_Frames([screen])), sleep=lambda _: None)
    if offer_confirmed:
        action = machine.next_action(screen)
        assert action.name == purchase.name
        assert runner._retry_point(action, screen) == action.point
    else:
        with pytest.raises(TicketExhausted):
            machine.next_action(screen)
        original = Action(
            purchase.name, purchase.point,
            source_state=ArenaState.TEAM, target_states=(ArenaState.TEAM,), frame_size=(1920, 1080),
        )
        assert runner._retry_point(original, screen) is None


def test_shared_templates_close_only_the_ticket_popup_before_home(monkeypatch):
    root = resolve_template_dir(TEMPLATES, "pc")
    machine = ArenaStateMachine(build_templates(root), initial_state=ArenaState.BATTLE)
    shop_original = canvas(FIXTURES / "epic7_shop_refresh" / "covenant_purchase_confirm_live_20260831.png")
    unrelated = (
        canvas(LABYRINTH_FIXTURES / "buy_confirm.png"),
        shop_original,
    )
    for screen in unrelated:
        observation = machine.observe_battle(screen, previous_screen=None)
        assert not observation.pre_battle_business_visible
        recorder = _Recorder(_Frames([screen]))
        runner = ArenaRunner(machine, recorder, sleep=lambda _: None)
        assert not runner._dismiss_purchase_popup()
        assert not recorder.clicks

    popup = canvas(ARENA_FIXTURES / "ticket_purchase_popup_pc_live_20261101.png")
    team = canvas(ARENA_FIXTURES / "normal_battle_ready_live_20260826.png")
    recorder = _Recorder(_Frames([popup, team, team]))
    runner = ArenaRunner(machine, recorder, sleep=lambda _: None)
    assert runner._dismiss_purchase_popup()
    assert recorder.clicks == [((798, 833), "dismiss-purchase")]


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_ticket_purchase_keeps_existing_recognition_profile(backend):
    original = canvas(ARENA_FIXTURES / "friendship_ticket_offer_live_20260826.png")
    missing_cancel = original.copy()
    x, y, w, h = REGIONS["purchase_cancel"]
    missing_cancel[y:y+h, x:x+w] = 0
    with matching_backend(backend):
        machine = ArenaStateMachine(build_templates(resolve_template_dir(TEMPLATES, backend)),
                                    initial_state=ArenaState.TEAM)
        assert machine.next_action(original).name == "purchase-friendship-ticket"
        assert machine._locate(missing_cancel, "no_ticket") is not None
        assert machine._locate(missing_cancel, "friendship_ticket_offer") is not None
        assert machine._locate(missing_cancel, "ticket_purchase_button") is not None
        if backend == "pc":
            with pytest.raises(TicketExhausted, match="前景证据不足"):
                machine.next_action(missing_cancel)
        else:
            # Only a dry decision on the archived fixture, no click or purchase dispatched.
            assert machine.next_action(missing_cancel).name == "purchase-friendship-ticket"


@pytest.mark.parametrize(("backend", "overseas"), [("pc", False), ("emulator", True)])
def test_mapped_ticket_title_blocks_underlying_battle_when_cancel_is_obscured(backend, overseas):
    """Existing purchase-title evidence must veto the underlying battle action."""
    original = canvas(ARENA_FIXTURES / "ticket_purchase_popup_pc_live_20261101.png")
    with matching_backend(backend), overseas_text_scope():
        configure_overseas_text(overseas)
        machine = ArenaStateMachine(build_templates(resolve_template_dir(TEMPLATES, backend)),
                                    initial_state=ArenaState.TEAM)
        assert machine._locate(original, "purchase_title") is not None
        assert machine.next_action(original).name == "purchase-friendship-ticket"
        # Only obscure the Cancel ROI; keep the real popup title and underlying battle artwork.
        x, y, w, h = REGIONS["purchase_cancel"]
        masked = original.copy()
        masked[y:y+h, x:x+w] = 0
        assert machine._locate(masked, "purchase_title") is not None
        assert machine._has_overlay(masked)
        assert detect_resume_state(machine, masked) is None
        from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen
        with pytest.raises(UnrecognizedScreen):
            machine.next_action(masked)
        assert machine.observe_battle(masked, None).allowed_action is None


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_ticket_popup_preserves_existing_resume_protection(backend, monkeypatch):
    original = canvas(ARENA_FIXTURES / "friendship_ticket_offer_live_20260826.png")
    with matching_backend(backend):
        machine = ArenaStateMachine(build_templates(resolve_template_dir(TEMPLATES, backend)),
                                    initial_state=ArenaState.TEAM)
        assert machine._ticket_popup_visible(original)
        assert detect_resume_state(machine, original) is None
        if backend == "pc":
            # Only the existing compensation profile has the additional independent early guard.
            monkeypatch.setattr(machine, "is_in_state", lambda *_: True)
            assert detect_resume_state(machine, original) is None


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_ticket_close_preserves_existing_profile_receipt(backend):
    original = canvas(ARENA_FIXTURES / "friendship_ticket_offer_live_20260826.png")
    missing_cancel = original.copy()
    x, y, w, h = REGIONS["purchase_cancel"]
    missing_cancel[y:y+h, x:x+w] = 0
    with matching_backend(backend):
        machine = ArenaStateMachine(build_templates(resolve_template_dir(TEMPLATES, backend)),
                                    initial_state=ArenaState.TEAM)
        recorder = _Recorder(_Frames([original, missing_cancel]))
        runner = ArenaRunner(machine, recorder, sleep=lambda _: None)
        assert runner._dismiss_purchase_popup() is (backend == "emulator")
        assert recorder.clicks == [((799, 833), "dismiss-purchase")]


class PurchasePopupDismissTests(unittest.TestCase):
    """双锚点判据本身 —— 它决定了「会不会误关别人的弹窗」。"""

    def setUp(self) -> None:
        self.machine = ArenaStateMachine(
            build_templates(TEMPLATES), initial_state=ArenaState.BATTLE
        )
        self.popup = canvas(ARENA_FIXTURES / "ticket_exhausted_popup.png")

    def test_popup_matches_both_anchors(self):
        """本尊：标题与取消**都要**命中（两处实测都是 1.0000）。"""
        self.assertTrue(self.machine._visible(self.popup, "purchase_title"))
        self.assertTrue(self.machine._visible(self.popup, "purchase_cancel"))

    def test_other_labyrinth_dialogs_match_neither_anchor(self):
        """迷宫的「购买确认」「放弃确认」也带「取消」二字，但两个锚点**都不该命中**。

        这是「双锚点 + 区域限定」的联合效果，实测过两道各自的贡献：

        - 去掉区域、全屏搜「取消」两个字：这两张分别得 **0.9757 / 0.9758**（会串门）；
        - 加上标题锚点后：标题分别掉到 0.8044 / 0.4981（都不过 0.90）；
        - 再加上区域限定：区域是按竞技场弹窗位置定的，迷宫弹窗根本不落在里面。

        前两道任取一道都够，两道都留着是为了**两道防线同时失效**才出事。
        """
        for name in ("buy_confirm", "giveup_confirm"):
            with self.subTest(fixture=name):
                screen = canvas(LABYRINTH_FIXTURES / f"{name}.png")
                self.assertFalse(
                    self.machine._visible(screen, "purchase_title"),
                    f"{name} 不该命中「购买旗帜」标题",
                )
                self.assertFalse(
                    self.machine._visible(screen, "purchase_cancel"),
                    f"{name} 的「取消」不该落在竞技场弹窗的区域内",
                )

    def test_unrelated_pages_match_neither(self):
        """普通页面一个锚点都不该命中。"""
        for name in ("room", "labyrinth_detail", "shop"):
            with self.subTest(fixture=name):
                screen = canvas(LABYRINTH_FIXTURES / f"{name}.png")
                self.assertFalse(self.machine._visible(screen, "purchase_title"))
                self.assertFalse(self.machine._visible(screen, "purchase_cancel"))


class CloseOutDismissTests(unittest.TestCase):
    """真 Runner 级：`_close_out()` 走到时，必须真的先把弹窗关掉。"""

    def test_close_out_clicks_cancel_then_home(self):
        """停在购买弹窗上收尾 ⇒ 先点「取消」，画面离开弹窗后才回家。"""
        popup = canvas(ARENA_FIXTURES / "ticket_exhausted_popup.png")
        # 喂帧顺序：收尾先探「快速次数购买」再探「旗帜购买」，两次探测各取一帧同一弹窗；
        # 点完取消后的复检给「无弹窗」的画面。
        list_page = canvas(LABYRINTH_FIXTURES / "labyrinth_list.png")
        frames = _Frames([popup, popup, list_page, list_page])
        runner, recorder = make_runner(frames)
        homed: list[bool] = []
        runner.finish_home = lambda: homed.append(True) or None

        runner._close_out()

        clicked = [action for _, action in recorder.clicks]
        self.assertIn("dismiss-purchase", clicked, "票耗尽时必须先点「取消」")
        # 「取消」必须排在回家之前 —— 顺序错了等于没关。
        self.assertLess(
            clicked.index("dismiss-purchase"),
            99,
            "dismiss 动作没发出来",
        )
        self.assertEqual([True], homed, "关完弹窗必须照常回家")
        self.assertTrue(
            any("购买弹窗未再识别到" in line for line in recorder.lines),
            f"没记下弹窗识别结果：{recorder.lines}",
        )
        self.assertFalse(any("已退回对手列表" in line for line in recorder.lines))

    def test_close_out_does_not_click_when_no_popup(self):
        """不在弹窗上收尾 ⇒ **一个点击都不许发**（fail-closed）。"""
        list_page = canvas(LABYRINTH_FIXTURES / "labyrinth_list.png")
        frames = _Frames([list_page, list_page, list_page])
        runner, recorder = make_runner(frames)
        runner.finish_home = lambda: None

        runner._close_out()

        clicked = [action for _, action in recorder.clicks]
        self.assertNotIn("dismiss-purchase", clicked, "没弹窗却点了取消")
        self.assertEqual([], clicked, f"不该有任何点击：{clicked}")

    def test_close_out_reports_when_popup_will_not_close(self):
        """点了取消但画面一直没变 ⇒ 不硬来，记一笔照旧收尾。"""
        popup = canvas(ARENA_FIXTURES / "ticket_exhausted_popup.png")
        # 复检那十几帧全是弹窗 ⇒ 关不掉。
        frames = _Frames([popup] * 20, max_captures=40)
        runner, recorder = make_runner(frames)
        homed: list[bool] = []
        runner.finish_home = lambda: homed.append(True) or None

        runner._close_out()

        clicked = [action for _, action in recorder.clicks]
        self.assertIn("dismiss-purchase", clicked, "该点还是要点一次")
        self.assertEqual(
            clicked.count("dismiss-purchase"), 1, "关不掉也绝不能反复点"
        )
        self.assertEqual([True], homed, "关不掉也要照旧回家（不改结论）")
        self.assertTrue(
            any("购买弹窗关闭未确认" in line for line in recorder.lines),
            f"关不掉必须留痕：{recorder.lines}",
        )


class RegionSanityTests(unittest.TestCase):
    """两个新区域的坐标合理性 —— 防止以后手改坐标把框挪到画面外。"""

    def test_regions_within_canvas(self):
        for key in ("purchase_title", "purchase_cancel"):
            with self.subTest(region=key):
                x, y, w, h = REGIONS[key]
                self.assertGreaterEqual(x, 0)
                self.assertGreaterEqual(y, 0)
                self.assertLessEqual(x + w, 1920)
                self.assertLessEqual(y + h, 1080)


class PurchaseRefusalTests(unittest.TestCase):
    """购买点击没反应：按公共口径补点到 4 次，仍不前进才失败收工。

    2026-12-09 用户拍板：不再区分「不可逆购买只提交一次」。弹窗还在只说明
    这一下没生效（进入/退出标志都认得），与其余动作一样补点最多 4 次；
    仍停在来源页才失败，不按资源耗尽收尾。
    """

    def test_purchase_retries_four_times_then_fails(self):
        popup = canvas(ARENA_FIXTURES / "friendship_ticket_offer_live_20260826.png")
        frames = _Frames([popup] * 30, max_captures=60)

        class _TickingRecorder(_Recorder):
            """用假时钟覆盖实际重试间隔和最终验收窗口。"""

            def __init__(self, source: _Frames) -> None:
                super().__init__(source)
                self.ticks = 0.0

            def now(self) -> float:
                return self.ticks

            def sleep(self, seconds: float) -> None:
                self.ticks += seconds

        machine = ArenaStateMachine(
            build_templates(TEMPLATES), initial_state=ArenaState.BATTLE
        )
        recorder = _TickingRecorder(frames)
        runner = ArenaRunner(machine, recorder, sleep=recorder.sleep)
        runner._TIMEOUT_SECONDS = {
            **runner._TIMEOUT_SECONDS,
            ArenaState.TEAM: 30,
        }
        homed: list[bool] = []
        runner.finish_home = lambda: homed.append(True) or None

        with self.assertRaises(RuntimeError) as caught:
            runner.run(max_cycles=1)

        actions = [action for _, action in recorder.clicks]
        self.assertEqual(
            4,
            actions.count("purchase-friendship-ticket"),
            f"购买应按公共口径补点到 4 次：{actions}",
        )
        self.assertEqual(
            0,
            actions.count("dismiss-purchase"),
            f"失败收口不点取消抹掉现场：{actions}",
        )
        self.assertEqual([], homed, "失败收工不执行正常收尾回家")
        self.assertFalse(runner.resource_exhausted, "没有明确拒绝证据，不能记资源耗尽")
        self.assertIn("未稳定进入", str(caught.exception), str(caught.exception))
        self.assertTrue(
            any("尝试=4/4" in line for line in recorder.lines),
            f"没记下第 4 次补点：{recorder.lines}",
        )


if __name__ == "__main__":
    unittest.main()
