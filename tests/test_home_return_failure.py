"""异常收尾与回大厅契约。普通故障在允许安全退场时尝试回大厅，并保留原异常；ManualStop 不发后续游戏输入。交易回执未明等保留现场的异常不得进入通用收尾。使用真实 run_mode 接线验证。"""

import unittest
from io import BytesIO
from pathlib import Path
from unittest import mock
from zipfile import ZipFile

import numpy as np
import pytest
from PIL import Image

from auto_game_unified import main as main_module
from auto_game_unified.core import frame_geometry
from auto_game_unified.tests import legacy_frame_archive
from auto_game_unified.core.matcher import find_template, load_template
from auto_game_unified.core.runtime import (
    ManualStop, PurchaseReceiptUnclear, Runtime, SceneEvidenceUnconfirmed, ShopScanUnconfirmed,
)
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.games.epic7.navigation import (
    Epic7Navigator,
    build_navigation_templates,
)
import auto_game_unified.games.epic7.home_return as home_return_module


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"
NAVIGATION_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_navigation"


def _lobby_frame() -> np.ndarray:
    """真大厅帧 —— 全黑帧认不出来，会掉进兜底分支，测不出「到家」这条路。"""
    image = np.asarray(
        Image.open(NAVIGATION_FIXTURES / "lobby.png").convert("RGB")
    )
    return image[:1132, :1982]


def _indoor_frame() -> np.ndarray:
    """真「局内」帧 —— 右上角有 ``‖`` 暂停图标，会走进「按 ESC」那条分支。

    用迷宫的房间帧（``pause_icon`` 在这张上 1.0000 命中），不是临时造的图：
    这条测试要说的是**实跑里真实发生的事**，用真帧才有说服力。
    """
    image = np.asarray(
        Image.open(
            ROOT / "tests" / "fixtures" / "epic7_labyrinth_stone" / "room.png"
        ).convert("RGB")
    )
    return image[:1132, :1982]


def _quick_menu_over_arena_frame() -> np.ndarray:
    """竞技场底页上的快捷菜单真实帧；与大厅底页样本的区别是底图及段位变更压暗，菜单结构一致，大网格匹配受底图影响。"""
    image = np.asarray(
        Image.open(NAVIGATION_FIXTURES / "quick_menu_over_arena_live_20261030.png").convert(
            "RGB"
        )
    )
    return image[:1132, :1982]


LOBBY_FRAME: np.ndarray
INDOOR_FRAME: np.ndarray
QUICK_MENU_OVER_ARENA_FRAME: np.ndarray


def setUpModule() -> None:
    global LOBBY_FRAME, INDOOR_FRAME, QUICK_MENU_OVER_ARENA_FRAME
    LOBBY_FRAME = _lobby_frame()
    INDOOR_FRAME = _indoor_frame()
    QUICK_MENU_OVER_ARENA_FRAME = _quick_menu_over_arena_frame()


def tearDownModule() -> None:
    global LOBBY_FRAME, INDOOR_FRAME, QUICK_MENU_OVER_ARENA_FRAME
    del LOBBY_FRAME, INDOOR_FRAME, QUICK_MENU_OVER_ARENA_FRAME


def _sequence_runtime(
    frames: list,
    *,
    sleeps: list | None = None,
    logs: list | None = None,
    clicks: list | None = None,
    backs: list | None = None,
):
    """真 Runtime，但截图器按给定序列回放（用完最后一张就一直回放它）。

    给「回家必须连续两帧稳定才返回」这类守卫测试用：回家要连吃两帧才能稳定，
    所以截图器必须能多喂几张、而不是只回放同一张。
    """
    clock = _FakeClock()

    def capture():
        if frames:
            capture._sent.append(frames.pop(0))
        return capture._sent[-1]

    capture._sent = []

    def sleep(seconds: float) -> None:
        if sleeps is not None:
            sleeps.append(seconds)
        clock.advance(seconds)

    runtime = Runtime(
        capture,
        click=(clicks.append if clicks is not None else lambda *_a, **_k: None),
        back=(lambda: backs.append(1)) if backs is not None else (lambda: None),
        emit=(logs.append if logs is not None else lambda _m: None),
        monotonic=clock,
    )
    return runtime, sleep


@pytest.mark.parametrize(
    ("directory", "fixture"),
    [
        ("epic7_labyrinth_stone", "shop_clipped_bottom_row_live_20261019.png"),
        ("epic7_arena", "ticket_purchase_popup_pc_live_20261101.png"),
    ],
)
def test_home_return_skips_the_dimmed_quick_menu_button(directory, fixture):
    lobby = frame_geometry.render_view(LOBBY_FRAME)
    blocked = np.asarray(
        Image.open(ROOT / "tests" / "fixtures" / directory / fixture).convert("RGB")
    )[:1132, :1982]
    templates = home_return_module.build_home_return_templates(
        TEMPLATES, build_navigation_templates(TEMPLATES)
    )
    if blocked.shape != (1080, 1920, 3):
        blocked = frame_geometry.render_view(blocked)
    # These frames still contain the button shape, despite the foreground overlay.
    assert find_template(
        blocked, templates.quick_menu_button, 0.82,
        region=home_return_module._CONTENT_REGIONS["quick_menu_button"].rect,
        reference_size=frame_geometry.RENDER_SIZE,
    ) is not None

    current = blocked
    clicks, backs = [], []
    clock = _FakeClock()

    def back():
        nonlocal current
        backs.append(True)
        current = lobby

    runtime = Runtime(
        lambda: current, clicks.append, back=back,
        raw_landscape_capture=True, landscape_input_is_content=True, monotonic=clock, emit=lambda _: None,
    )
    result = home_return_module.return_home_v2(
        templates=templates, runtime=runtime, sleep=clock.advance, poll_seconds=0.5,
        observe=lambda frame: "lobby" if frame is lobby else "unknown",
    )

    assert result is lobby
    assert clicks == []
    assert backs == [True]


@pytest.mark.parametrize("dialog_leaves", [True, False])
def test_home_return_prioritizes_the_give_up_dialog_over_a_bright_quick_menu(dialog_leaves):
    lobby = frame_geometry.render_view(LOBBY_FRAME)
    dialog = np.asarray(Image.open(
        ROOT / "tests" / "fixtures" / "epic7_labyrinth_stone" / "giveup_confirm.png"
    ).convert("RGB")).copy()
    active = np.asarray(Image.open(
        NAVIGATION_FIXTURES / "arena_mode_regular_rank_20261005.png"
    ).convert("RGB"))
    active = frame_geometry.render_view(active)
    x, y, width, height = home_return_module._CONTENT_REGIONS["quick_menu_button"].rect
    dialog[y:y + height, x:x + width] = active[y:y + height, x:x + width]
    templates = home_return_module.build_home_return_templates(
        TEMPLATES, build_navigation_templates(TEMPLATES)
    )
    current = dialog
    clicks = []
    clock = _FakeClock()

    def back():
        nonlocal current
        current = lobby

    def click(point):
        clicks.append(point)
        if dialog_leaves:
            back()

    runtime = Runtime(lambda: current, click, back=back, raw_landscape_capture=True, landscape_input_is_content=True, monotonic=clock, emit=lambda _: None)
    result = home_return_module.return_home_v2(
        templates=templates, runtime=runtime, sleep=clock.advance, poll_seconds=0.5,
        observe=lambda frame: "lobby" if frame is lobby else "unknown",
    )

    expected = home_return_module._locate(
        dialog, templates.giveup_dialog_finish, "giveup_dialog_finish", content_pixels=True,
    )
    assert expected is not None
    assert result is lobby
    assert clicks == [expected.center] * (1 if dialog_leaves else 2)


@pytest.mark.parametrize("next_page", ["button", "still_missing", "lobby"])
def test_pause_recovery_rechecks_a_late_give_up_button(next_page):
    import cv2

    fixtures = ROOT / "tests" / "fixtures" / "epic7_labyrinth_stone"
    lobby = frame_geometry.render_view(LOBBY_FRAME)
    pause = np.asarray(Image.open(fixtures / "pause_menu.png").convert("RGB"))
    confirm = np.asarray(Image.open(fixtures / "giveup_confirm.png").convert("RGB"))
    missing = pause.copy()
    missing[348:488, 700:1200] = 0
    softened = pause.copy()
    button = softened[348:488, 700:1200]
    button[:] = cv2.GaussianBlur(button, (0, 0), 3)
    clicks = []
    backs = []
    clock = _FakeClock()
    initial = iter((missing, missing))
    after_pause = {"button": softened, "still_missing": missing, "lobby": lobby}

    def capture():
        if not clicks:
            return next(initial, after_pause[next_page])
        if len(clicks) == 1:
            return confirm
        return lobby

    runtime = Runtime(
        capture, clicks.append, back=lambda: backs.append(1),
        raw_landscape_capture=True, landscape_input_is_content=True, monotonic=clock, emit=lambda _line: None,
    )
    templates = home_return_module.build_home_return_templates(
        TEMPLATES, build_navigation_templates(TEMPLATES),
    )

    def observe(frame):
        if frame is lobby:
            return "lobby"
        return "giveup-confirm" if frame is confirm else "pause"

    def go_home():
        return home_return_module.return_home_v2(
            templates=templates, runtime=runtime, observe=observe, sleep=clock.advance,
        )

    if next_page == "button":
        assert go_home() is lobby
        assert len(clicks) == 2
        assert 890 <= clicks[0][0] <= 1030 and 378 <= clicks[0][1] <= 448
    elif next_page == "still_missing":
        with pytest.raises(RuntimeError, match="找不到「放弃战斗」"):
            go_home()
        assert clicks == []
    else:
        assert go_home() is lobby
        assert clicks == []
    assert backs == []


def test_route_failure_keeps_the_frames_from_before_the_return_home(tmp_path):
    frames = iter(np.full((2, 3, 3), n, np.uint8) for n in range(16))
    runtime = Runtime(lambda: next(frames), lambda _: None, diagnostic_dir=tmp_path)
    spec = get_mode("story")

    def collect_eight():
        for _ in range(8):
            runtime.capture_unguarded()

    def fail(**kwargs):
        collect_eight()
        raise RuntimeError("页面未推进")

    with (
        mock.patch.object(main_module, "_build_runtime", return_value=runtime),
        mock.patch.object(main_module, "_enter_mode"),
        mock.patch.object(main_module, "HomeReturn", return_value=collect_eight),
        mock.patch.object(spec.runner_type, "run", side_effect=fail),
        pytest.raises(RuntimeError, match="页面未推进"),
    ):
        main_module.run_mode(spec=spec, dry_run=False, max_cycles=1, start_state=spec.default_state)
    assert runtime.last_frame()[0, 0, 0] == 15
    with ZipFile(tmp_path / "last_failure.zip") as window:
        values = [
            Image.open(BytesIO(window.read(name))).getpixel((0, 0))[0]
            for name in sorted(window.namelist()) if name.startswith("frames/")
        ]
    assert values == [3, 4, 5, 6, 7]


def _run_mode_with_exception(
    *,
    mode: str,
    raised: BaseException,
) -> mock.MagicMock:
    """跑一次 ``run_mode``，让路线的 ``run()`` 抛出指定异常。

    返回那个假的「回大厅」对象 —— 用来断言「有没有真的去回家」。

    ⚠️ 用 ``HomeReturn`` 这个正式接口做替身，而不是去替换 ``navigator.return_home``：
    「回大厅」由前者统一入口，替换后者什么也拦不住。
    """
    runtime = mock.MagicMock()
    runtime.sleep = lambda _seconds: None
    navigator = mock.MagicMock()
    navigator.templates = object()
    navigator.poll_seconds = 0.5
    home_return = mock.MagicMock()

    with (
        mock.patch.object(main_module, "_build_runtime", return_value=runtime),
        mock.patch.object(main_module, "Epic7Navigator", return_value=navigator),
        mock.patch.object(main_module, "HomeReturn", return_value=home_return),
        mock.patch.object(main_module, "_enter_mode"),
    ):
        spec = get_mode(mode)
        with mock.patch.object(spec.runner_type, "run", side_effect=raised):
            try:
                main_module.run_mode(
                    spec=spec,
                    dry_run=False,
                    max_cycles=1,
                    start_state=spec.default_state,
                )
            except BaseException as caught:  # noqa: BLE001 —— 就是要把抛出来的接住
                # 原异常要**原样**出去，不能被「回家」这件事换掉或盖住。
                if caught is not raised:
                    raise AssertionError(
                        f"应当原样抛出 {raised!r}，实际是 {caught!r}"
                    ) from caught
            else:
                raise AssertionError(f"应当抛出 {raised!r}，实际正常返回了")

    return home_return


class FailureReturnHomeTests(unittest.TestCase):
    """出岔子之后该不该回家。"""

    def test_exception_triggers_return_home_and_reraises(self):
        """跑挂了 ⇒ 回家一次，且**原异常照旧抛出**（结论还是「运行失败」）。"""
        error = RuntimeError("页面认不出来")

        home_return = _run_mode_with_exception(mode="arena", raised=error)

        home_return.assert_called_once_with()

    def test_manual_stop_does_not_touch_the_game(self):
        """用户按 P 停 ⇒ **一个动作都不许发**（这是「我要停了」，不是「出岔子」）。"""
        error = ManualStop("用户按下 P")
        home_return = _run_mode_with_exception(mode="arena", raised=error)

        home_return.assert_not_called()

    def test_purchase_receipt_unclear_preserves_reconciliation_scene(self):
        """购买回执未明时保留弹窗与当前对账页面，不进入通用异常回大厅，不发后续游戏输入。"""
        error = PurchaseReceiptUnclear("购买已提交一次，回执未明")
        home_return = _run_mode_with_exception(mode="arena", raised=error)

        home_return.assert_not_called()

    def test_evidence_hold_preserves_the_current_route_screen(self):
        cases = (
            ("expedition", SceneEvidenceUnconfirmed("最高阶段未知")),
            ("labyrinth_stone", ShopScanUnconfirmed("商店页底未确认")),
        )
        for mode, error in cases:
            with self.subTest(mode=mode):
                home_return = _run_mode_with_exception(mode=mode, raised=error)
                home_return.assert_not_called()

    def test_every_route_goes_home_after_a_failure(self):
        """普通异常的安全收尾不按具名路线白名单分叉；保留停止及交易回执待确认等安全例外。"""
        error = RuntimeError("页面认不出来")
        home_return = _run_mode_with_exception(mode="labyrinth_stone", raised=error)

        home_return.assert_called_once_with()


class CloseoutReportingTests(unittest.TestCase):
    def test_run_mode_preserves_business_result_and_reports_closeout(self):
        spec = get_mode("story")

        def run_to_closeout(runner, *, max_cycles):
            runner._close_out()
            return max_cycles

        cases = (
            (None, None, False, False),
            (RuntimeError("回大厅超时"), "RuntimeError: 回大厅超时", False, False),
            (ManualStop("P"), "用户手动停止", True, False),
            (
                main_module.SharedNoticeCloseUnconfirmed("关闭标签无法确认"),
                "关闭标签无法确认", False, True,
            ),
        )
        for error, warning, stopped, aborted in cases:
            with (
                self.subTest(error=error),
                mock.patch.object(main_module, "_build_runtime"),
                mock.patch.object(main_module, "Epic7Navigator"),
                mock.patch.object(main_module, "HomeReturn") as builder,
                mock.patch.object(main_module, "_enter_mode"),
                mock.patch.object(spec.runner_type, "run", run_to_closeout),
            ):
                builder.return_value.side_effect = error
                result = main_module.run_mode(
                    spec=spec, dry_run=False, max_cycles=1, start_state=spec.default_state
                )
                self.assertEqual(result.completed_cycles, 1)
                self.assertEqual(result.closeout_warning, warning)
                self.assertEqual(result.stopped_during_closeout, stopped)
                self.assertEqual(result.closeout_aborted, aborted)
                builder.return_value.assert_called_once_with()


class RealWiringTests(unittest.TestCase):
    """仅替换窗口截图、点击、返回，使用真实 Runtime、Epic7Navigator、HomeReturn 验证接口接线及开局大厅接力探针。"""

    def test_a_real_home_return_object_can_be_built_and_called(self):
        """真对象真跑一遍：能构造、能调用、最后能落到大厅。

        这条就是抓 bug ① 的 —— 只要 `HomeReturn.__call__` 里引用了 `Runtime`/
        `Epic7Navigator` 上不存在的属性，这里立刻炸。
        """
        navigator = _real_navigator(LOBBY_FRAME)
        runtime = navigator.runtime

        home_return = main_module.HomeReturn(navigator, runtime, mode="arena")

        result = home_return()

        # 大厅帧进、大厅帧出（第一帧就确认到家），且**没有任何点击**。
        self.assertIs(LOBBY_FRAME, result)
        self.assertEqual([], navigator.runtime.clicks)

    def test_lobby_start_never_asks_the_resume_probe(self):
        """开局确认大厅后，不允许路线探针覆盖其身份。"""
        navigator = _real_navigator(LOBBY_FRAME)
        home_return = main_module.HomeReturn(
            navigator, navigator.runtime, mode="arena"
        )
        asked: list[np.ndarray] = []

        def probe(screen: np.ndarray) -> bool:
            asked.append(screen)
            return False

        home_return(stop_probe=probe)

        self.assertEqual([], asked, "确认大厅不应执行路线探针")

    def test_another_route_uses_the_same_single_flow(self):
        """换用狗粮路线时仍须满足同一普通故障收尾契约。"""
        navigator = _real_navigator(LOBBY_FRAME)
        home_return = main_module.HomeReturn(
            navigator, navigator.runtime, mode="repeat"
        )

        self.assertIs(LOBBY_FRAME, home_return())
        self.assertEqual([], navigator.runtime.clicks)

    def test_home_return_v2_returns_on_second_consecutive_lobby_frame_not_the_first(self):
        """回大厅须连续两帧稳定识别 lobby 后返回第二帧；两个不同大厅帧避免首帧过渡导致下游锚点未命中。"""
        lobby_a = LOBBY_FRAME
        lobby_b = LOBBY_FRAME.copy()

        def observe(screen: np.ndarray) -> str:
            return "lobby"

        templates = home_return_module.build_home_return_templates(
            TEMPLATES, build_navigation_templates(TEMPLATES)
        )
        runtime, sleep = _sequence_runtime([lobby_a, lobby_b])
        result = home_return_module.return_home_v2(
            templates=templates,
            runtime=runtime,
            observe=observe,
            sleep=sleep,
            poll_seconds=0.5,
        )
        # 返回的必须是第 2 帧（连续两帧稳定后的那一帧），而不是第 1 帧。
        self.assertIs(lobby_b, result)

    def test_the_tavern_is_clicked_when_the_page_says_the_menu_is_open(self):
        """竞技场底页菜单样本 quick_menu_over_arena_live_20261030.png：酒杯 0.9979、大网格 0.7977（阈值 0.82）。独立断言大网格不过阈；有效菜单身份和酒杯须允许点酒馆，而非重复 ESC。"""
        menu = QUICK_MENU_OVER_ARENA_FRAME
        self.assertIsNone(
            find_template(
                menu,
                load_template(
                    str(TEMPLATES / "labyrinth_stone" / "quick_menu_grid_top.png")
                ),
                0.82,
                region=(1500, 230, 300, 240),
                reference_size=(1982, 1132),
            ),
            "夹具前提变了：大网格在这一帧上已经过阈，这条测试抓不住 2026-10-30 的回退",
        )

        templates = home_return_module.build_home_return_templates(
            TEMPLATES, build_navigation_templates(TEMPLATES)
        )
        clicks: list[tuple[int, int]] = []
        backs: list[int] = []
        runtime, sleep = _sequence_runtime(
            [menu, menu, LOBBY_FRAME, LOBBY_FRAME], clicks=clicks, backs=backs
        )

        def observe(screen: np.ndarray) -> str:
            return "quick_menu" if screen is menu else "lobby"

        home_return_module.return_home_v2(
            templates=templates,
            runtime=runtime,
            observe=observe,
            sleep=sleep,
            poll_seconds=0.5,
        )

        self.assertEqual([], backs, f"菜单开着就不该按 ESC，实际按了 {len(backs)} 次")
        self.assertEqual(1, len(clicks), f"应当点一次酒馆，实际点了 {clicks}")
        x, y = clicks[0]
        self.assertTrue(
            1590 <= x <= 1820 and 860 <= y <= 1060,
            f"点下去的位置不是酒杯图标：{clicks[0]}",
        )

    def test_esc_waits_long_enough_for_the_screen_to_turn_over(self):
        """ESC 后须等待转场，防止同一层退两层。真实两次输入间隔 2 秒不足，等待范围独立断言 3~5 秒，拒绝 1 秒。"""
        waited: list[float] = []
        navigator = _real_navigator(INDOOR_FRAME, sleeps=waited)
        home_return = main_module.HomeReturn(
            navigator, navigator.runtime, mode="arena"
        )

        try:
            home_return()
        except RuntimeError:
            # 单帧反复喂同一张局内图，永远到不了家 ⇒ 最后会撞上限。
            # 这条测试只关心「按 ESC 之后等了多久」，撞上限无所谓。
            pass

        self.assertTrue(waited, "ESC 之后必须有一次等待，否则下一帧还是旧画面")
        esc_waits = [w for w in waited if w >= 2.0]
        self.assertTrue(
            esc_waits,
            f"按完 ESC 之后没有任何 ≥2 秒的等待，实际等过：{waited}",
        )
        for seconds in esc_waits:
            self.assertGreaterEqual(seconds, 3.0, f"等得太短（实跑会重复按）：{seconds}")
            self.assertLessEqual(seconds, 5.0, f"等得太久（比老流程还慢）：{seconds}")

    def test_repeated_esc_on_a_page_that_does_not_move_is_stopped(self):
        """INDOOR_FRAME 恒定回放模拟 ESC 无效；连续两次无效应止损，断言最多 3 次，显著小于总预算 8 次。"""
        navigator = _real_navigator(INDOOR_FRAME)
        home_return = main_module.HomeReturn(
            navigator, navigator.runtime, mode="arena"
        )

        try:
            home_return()
        except RuntimeError:
            pass  # 止损报错是**预期**结果，不是测试失败

        presses = len(navigator.runtime.backs)
        self.assertGreaterEqual(presses, 1, "这一帧应当会触发按 ESC")
        self.assertLessEqual(
            presses,
            3,
            f"ESC 在这一页上没用，却按了 {presses} 次（上限 8）—— "
            "说明「按完回头看」的验收没了，正在重复按同一个 ESC",
        )

    def test_a_click_that_does_not_move_the_page_is_reported(self):
        """点击后页面无变化须记录固定字段「点击验收=无效」，与点击次数护栏共同覆盖动作验收。"""
        logs: list[str] = []
        navigator = _real_navigator(INDOOR_FRAME, logs=logs)
        home_return = main_module.HomeReturn(
            navigator, navigator.runtime, mode="arena"
        )

        try:
            home_return()
        except RuntimeError:
            pass

        joined = "\n".join(logs)
        self.assertIn(
            "返回验收=无效",
            joined,
            f"按了 ESC 但页面没动，必须留下「返回验收=无效」的日志；实际日志：{joined}",
        )

    def test_the_verdict_follows_the_page_identity_not_the_pixels(self):
        """**生效与否只看页面身份，不看画面像素** —— 用「反着来」的夹具钉死。

        做法：截图器**永远回放同一张帧**（像素零变化），但让 ``observe``
        从第 3 次调用起开始报另一个页面名。两种判据会得出相反结论：

        | 判据 | 会判成 | 日志里留下什么 |
        | --- | --- | --- |
        | 画面像素差 | **无效**（一像素没动） | `点击验收=无效` |
        | 页面身份 | **生效**（页面换了） | `点击验收=生效` |

        ⚠️ 为什么不断言「按了几次 ESC」：**主循环压根不看 ``observe``**，
        它只认模板。这一帧里有 ``pause_icon``，所以主循环每轮都会重新走
        「按 ESC」分支 —— 按几次取决于主循环的轮数，跟验收判据无关。
        真正能区分的证据是**验收那一句日志**。

        ⚠️ 为什么非要这么绕：真帧实测「同一页自己动」的画面差（``frac_gt8`` 到
        0.9004）**盖过**了「真实换页」的下限（0.7840），两个区间完全重叠。
        也就是说像素判据在这个项目里**根本没法当验收用**。
        这条测试就是不让它悄悄混进来。

        变异验证：把 ``_wait_for_change`` 里的页面身份分支改成 ``if False``
        （等于退回纯像素判据）⇒ 这条立刻红（日志里只会出现 `点击验收=无效`，
        以及一行「验收降级」）。
        """
        logs: list[str] = []
        navigator = _real_navigator(INDOOR_FRAME, logs=logs)
        original = navigator.observe
        calls = {"n": 0}

        def shifting_observe(screen: np.ndarray):
            """前两次报「局内」（让流程决定按 ESC），之后改报另一个页面。"""
            calls["n"] += 1
            result = original(screen)
            if calls["n"] <= 2:
                return result
            return type(result)("some_other_page", result.confidence)

        navigator.observe = shifting_observe  # type: ignore[method-assign]
        home_return = main_module.HomeReturn(
            navigator, navigator.runtime, mode="arena"
        )

        try:
            home_return()
        except RuntimeError:
            pass

        joined = "\n".join(logs)
        self.assertGreaterEqual(calls["n"], 1, "整个流程一次都没问过页面识别")
        self.assertIn(
            "点击验收=生效",
            joined,
            "画面一像素没动、但页面身份变了 —— 这时候应当判「生效」。"
            f"实际没有这一行，说明验收看的是像素、不是页面身份。日志：\n{joined}",
        )

    def test_the_page_identity_path_is_not_a_downgrade(self):
        """真接了 ``observe`` 时**不许走降级分支** —— 防止「接了但没用上」。

        ``_ActionVerifier`` 有两条路：有页面身份走验收、没有就降级到整帧比对
        （并打一行「验收降级」）。如果哪天接错了参数，程序**不会崩**，
        只是悄悄退回降级路径 —— 那种退化没有任何测试会红。

        所以这里断言：**接了 ``observe`` 的场合，日志里不该有「验收降级」。**
        """
        logs: list[str] = []
        navigator = _real_navigator(INDOOR_FRAME, logs=logs)
        home_return = main_module.HomeReturn(
            navigator, navigator.runtime, mode="arena"
        )

        try:
            home_return()
        except RuntimeError:
            pass

        joined = "\n".join(logs)
        self.assertNotIn(
            "验收降级",
            joined,
            "已经接入了页面识别，却还在走降级路径 —— 说明 observe 没传到验收器。"
            f"日志：\n{joined}",
        )

    def test_a_click_that_never_moves_the_page_is_retired_instead_of_retried(self):
        """亮蓝按钮仍可点。点击未转场时，保留两次止损和 ESC 退场。"""
        visible = np.asarray(Image.open(
            NAVIGATION_FIXTURES / "arena_mode_regular_rank_20261005.png"
        ).convert("RGB"))[:1132, :1982]
        logs: list[str] = []
        navigator = _real_navigator(visible, logs=logs)
        home_return = main_module.HomeReturn(
            navigator, navigator.runtime, mode="labyrinth_stone"
        )

        with self.assertRaises(RuntimeError) as caught:
            home_return()

        message = str(caught.exception)
        self.assertNotIn(
            "超过 120 秒",
            message,
            "点无效之后应当立刻换招，而不是把 120 秒预算原地烧光；"
            f"实际报错：{message}",
        )
        self.assertIn("ESC", message, f"换招应当落到 ESC 兜底；实际报错：{message}")

        clicks = navigator.runtime.clicks
        self.assertEqual(
            len(clicks),
            2,
            f"同一个无效点击被重复了 {len(clicks)} 次（上限 2）：{clicks}",
        )
        self.assertIn(
            "停用该动作改走ESC兜底",
            "\n".join(logs),
            "停用动作必须留下日志 —— 不许悄悄换招",
        )

    def test_original_without_observe_refuses_input(self):
        navigator = _real_navigator(INDOOR_FRAME)
        templates = home_return_module.build_home_return_templates(
            TEMPLATES, navigator.templates
        )
        with self.assertRaisesRegex(SceneEvidenceUnconfirmed, "未接入页面识别"):
            home_return_module.return_home_v2(
                templates=templates,
                runtime=navigator.runtime,
                observe=None,
                sleep=navigator.sleep,
                poll_seconds=navigator.poll_seconds,
            )
        self.assertEqual(navigator.runtime.clicks, [])
        self.assertEqual(navigator.runtime.backs, [])


def _real_navigator(
    frame: np.ndarray,
    *,
    sleeps: list[float] | None = None,
    logs: list[str] | None = None,
) -> Epic7Navigator:
    """造一个**真的**导航器：真模板、真 Runtime，只有窗口层被换成喂帧。

    返回的导航器上挂了两个便于断言的列表（`clicks` / `backs`）—— 是测试自加的属性，
    不改生产代码。

    ``sleeps`` 给了就把每次等待的秒数记进去。**记录的同时还要推进假时钟** ——
    ``return_home_v2`` 靠 ``runtime.now()`` 判 120 秒超时，真实时钟在 no-op sleep
    下几乎不动，不推就会绕到超时上去。

    ``logs`` 给了就把每条日志收进去（用于断言「有没有留下验收痕迹」）。
    """
    clicks: list[tuple[int, int]] = []
    backs: list[int] = []
    clock = _FakeClock()

    def sleep(seconds: float) -> None:
        if sleeps is not None:
            sleeps.append(seconds)
        clock.advance(seconds)

    runtime = Runtime(
        lambda: frame,
        clicks.append,
        back=lambda: backs.append(1),
        raw_landscape_capture=frame is INDOOR_FRAME, landscape_input_is_content=frame is INDOOR_FRAME,
        emit=(logs.append if logs is not None else lambda _message: None),
        monotonic=clock,
    )
    runtime.clicks = clicks  # type: ignore[attr-defined]
    runtime.backs = backs  # type: ignore[attr-defined]
    navigator = Epic7Navigator(
        build_navigation_templates(TEMPLATES),
        runtime,
        sleep=sleep,
        transition_frames=1,
    )
    observe = navigator.observe
    observation = None

    def observe_replayed_frame(screen: np.ndarray):
        nonlocal observation
        if screen is not frame:
            return observe(screen)
        if observation is None:
            # This runtime returns the same fixture on every poll. Execute the
            # real classifier once and replay its result while exercising retries.
            observation = observe(frame)
        return observation

    navigator.observe = observe_replayed_frame  # type: ignore[method-assign]
    return navigator


class _FakeClock:
    """单调递增的假时钟：`time.sleep` 被换成 no-op 之后，真时钟几乎不动，
    而 `return_home_v2` 要靠时间判超时，所以这里每次读都往前走一点。"""

    def __init__(self) -> None:
        self._t = 0.0

    def __call__(self) -> float:
        self._t += 0.01
        return self._t

    def advance(self, seconds: float) -> None:
        self._t += seconds


if __name__ == "__main__":
    unittest.main()


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_bounded_home_return_readers_equal_canonical_legacy_archives(backend, monkeypatch):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.matcher import matching_backend

    fixture_root = ROOT / "tests" / "fixtures"
    cases = (
        "epic7_navigation/lobby.png",
        "epic7_navigation/lobby_bright_illustration_live_20261215.png",
        "epic7_navigation/quick_menu_over_lobby.png",
        "epic7_navigation/exit_dialog.png",
        "epic7_labyrinth_stone/pause_menu.png",
        "epic7_labyrinth_stone/giveup_confirm.png",
        "epic7_labyrinth_stone/battle.png",
        "epic7_labyrinth_stone/shop_clipped_bottom_row_live_20261019.png",
        "epic7_arena/ticket_purchase_popup_pc_live_20261101.png",
        "epic7_story/complete_story_live_20261122.png",
        "epic7_global/knights_growth_rank_live_20261030.png",
    )
    home = home_return_module
    templates = home.build_home_return_templates(TEMPLATES, build_navigation_templates(TEMPLATES))

    def read_all(screen, *, content_pixels=False):
        anchors = {
            name: home._locate(screen, getattr(templates, name), name, content_pixels=content_pixels)
            for name in home._REGIONS
        }
        return (anchors, home._at_lobby(screen, templates, content_pixels=content_pixels),
                home._activity_close_point(screen, templates, content_pixels=content_pixels),
                home._notice_close_point(screen, templates, content_pixels=content_pixels),
                home._visible_quick_menu_button(screen, templates.quick_menu_button,
                                                content_pixels=content_pixels))

    with matching_backend(backend):
        for path in cases:
            capture = np.asarray(Image.open(fixture_root / path).convert("RGB"))
            if capture.shape == (1080, 1920, 3):
                original = read_all(capture, content_pixels=True)
                if path.endswith("giveup_confirm.png"):
                    assert original[0]["giveup_dialog_finish"] is not None
                if path.endswith("shop_clipped_bottom_row_live_20261019.png"):
                    assert original[-1] is None
                continue
            raw = frame_geometry.render_view(capture[:1132, :1982]).copy()
            legacy = legacy_frame_archive.embed_render_frame(raw)
            with monkeypatch.context() as context:
                context.setattr(frame_geometry, "canonical_render_view", lambda _: None)
                expected = read_all(legacy)
            observed = read_all(legacy)
            with monkeypatch.context() as context:
                def forbid(_):
                    pytest.fail("home return bounded recognition must not allocate full padding")

                context.setattr(legacy_frame_archive, "embed_render_frame", forbid)
                original = read_all(raw, content_pixels=True)
            assert observed == expected, path
            assert original[1] == expected[1], path
            for current, archived in zip((*original[0].values(), *original[2:]),
                                         (*expected[0].values(), *expected[2:]), strict=True):
                if archived is None:
                    assert current is None, path
                    continue
                assert current is not None, path
                assert current.center == frame_geometry.to_render_point(archived.center), path
                assert current.score == pytest.approx(archived.score, abs=1e-5), path
            if path.endswith("quick_menu_over_lobby.png"):
                assert original[0]["quick_menu_tavern"] is not None
            if path.endswith("giveup_confirm.png"):
                assert original[0]["giveup_dialog_finish"] is not None
            if path.endswith(("shop_clipped_bottom_row_live_20261019.png", "ticket_purchase_popup_pc_live_20261101.png")):
                assert original[-1] is None

@pytest.mark.parametrize("raw", [False, True])
@pytest.mark.parametrize("destination", ["lobby", "battle", "unknown"])
def test_opening_resume_unknown_clicks_once_and_then_only_observes(raw, destination, monkeypatch):
    """开局无 UI 时探测一次，之后只读取截图直到大厅、接力点或现有时间上限。"""
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.games.epic7.unknown_screen import LobbySpectatorWake

    def read(name):
        frame = np.asarray(Image.open(ROOT / "tests" / "fixtures" / name).convert("RGB"))[:1132, :1982]
        if frame.shape == (1080, 1920, 3):
            return frame.copy() if raw else legacy_frame_archive.embed_render_frame(frame)
        return frame_geometry.render_view(frame).copy() if raw else frame

    unknown = read("epic7_world_boss/battle_skill_anim.png")
    if destination == "lobby":
        target = read("epic7_navigation/lobby.png")
    elif destination == "battle":
        target = read("epic7_arena/battle.png")
    else:
        target = unknown
    frames = iter([unknown] * 4 + [target] * 2)
    clock = _FakeClock()
    clicks, backs, guarded, dismissed, probed = [], [], [], [], []
    runtime = Runtime(
        lambda: next(frames, target),
        clicks.append,
        back=lambda: backs.append(True),
        monotonic=clock,
        raw_landscape_capture=raw,
        landscape_input_is_content=raw,
        emit=lambda _: None,
    )

    def capture_guard(_runtime, screen):
        guarded.append(screen)
        return screen, False

    runtime.set_capture_guard(capture_guard)
    machine = mock.Mock()
    navigator = mock.Mock()

    def probe(_machine, screen, _navigator):
        probed.append(screen)
        if destination != "battle" or screen is not target:
            return None
        return main_module.ResumePoint("战斗中")

    watch = main_module._ResumeWatch(probe, machine, navigator)
    templates = home_return_module.build_home_return_templates(
        TEMPLATES, build_navigation_templates(TEMPLATES)
    )
    # 单独隔离导航控件的识别，确保本用例测试的是探测权限及接力状态边界。
    for reader in ("_locate", "_activity_close_point", "_notice_close_point", "_visible_quick_menu_button"):
        monkeypatch.setattr(home_return_module, reader, lambda *_a, **_k: None)
    monkeypatch.setattr(home_return_module, "_OBSERVATION_SECONDS", 6)
    args = dict(
        templates=templates,
        runtime=runtime,
        observe=lambda frame: "lobby" if destination == "lobby" and frame is target else "unknown",
        dismiss=lambda frame: bool(dismissed.append(frame)),
        stop_probe=watch,
        sleep=clock.advance,
        poll_seconds=0.5,
    )

    if destination == "unknown":
        with pytest.raises(SceneEvidenceUnconfirmed, match="开局接力待确认"):
            home_return_module.return_home_v2(**args)
    else:
        assert home_return_module.return_home_v2(**args) is target
    center = LobbySpectatorWake.CENTER
    assert clicks == [center if raw else frame_geometry.to_legacy_point(center)]
    assert backs == []
    # 中心点击发出前只用到两次普通取图及一次路障判断；
    # 此后禁止全局守卫发送动作，也禁止路径恢复。
    assert len(guarded) == 2
    assert len(dismissed) == 1
    assert not runtime.battle_entry_committed
    assert watch.lobby_confirmed is (destination == "lobby")
    assert (watch.point is not None) is (destination == "battle")
    if destination == "lobby":
        assert all(frame is not target for frame in probed)


@pytest.mark.parametrize("allow_resume", [False, True])
def test_enter_mode_confirmed_lobby_always_navigates_without_probe(allow_resume):
    """走实际 HomeReturn 接线，首任务和后续任务在大厅均从路线入口开始。"""
    navigator = _real_navigator(LOBBY_FRAME)
    runtime = navigator.runtime
    home_return = main_module.HomeReturn(navigator, runtime, mode="arena")
    probe = mock.Mock(side_effect=AssertionError("已确认大厅不得执行探针"))
    spec = mock.Mock(name="arena")
    spec.name = "arena"
    spec.resume_probe = probe
    with mock.patch.object(main_module, "_prepare_navigation_ocr"), mock.patch.object(navigator, "navigate") as navigate:
        main_module._enter_mode(spec, mock.Mock(), navigator, runtime, home_return, allow_resume=allow_resume)
    probe.assert_not_called()
    navigate.assert_called_once_with("arena", lobby_screen=LOBBY_FRAME)
    assert runtime.clicks == []


def test_no_resume_authorization_keeps_normal_return_action(monkeypatch):
    """无接力授权时 unknown 仍走普通回大厅流程，不发送新中心点击。"""
    unknown = np.asarray(
        Image.open(ROOT / "tests" / "fixtures" / "epic7_world_boss" / "battle_skill_anim.png").convert("RGB")
    )
    unknown = legacy_frame_archive.embed_render_frame(unknown)
    clicks, backs = [], []
    runtime, sleep = _sequence_runtime(
        [unknown, unknown, LOBBY_FRAME, LOBBY_FRAME], clicks=clicks, backs=backs
    )
    templates = home_return_module.build_home_return_templates(
        TEMPLATES, build_navigation_templates(TEMPLATES)
    )
    for reader in ("_locate", "_activity_close_point", "_notice_close_point", "_visible_quick_menu_button"):
        monkeypatch.setattr(home_return_module, reader, lambda *_a, **_k: None)
    result = home_return_module.return_home_v2(
        templates=templates,
        runtime=runtime,
        observe=lambda frame: "lobby" if frame is LOBBY_FRAME else "unknown",
        sleep=sleep,
    )
    assert result is LOBBY_FRAME
    assert clicks == []
    assert backs == [1]
