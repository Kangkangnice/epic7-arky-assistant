"""竞技场「战绩」：每局判出胜负、累计、留证据、并汇报。

背景：用户要「赢了几把、输了几把」。之前只汇报「完成轮数 + 耗时」，胜负没记。

⚠️ **两个判据现在都有实测正例，测试里不能含糊**：

- 「胜」← ``result_victory``（屏幕上的「VICTORY」大字）：``epic7_arena/result.png`` 上
  1.0000，其余 438 张图最高只有 0.2724。``test_the_victory_anchor_actually_fires_on_a_win``
  守它 —— 这条以前是缺的：既有测试只断言「``rating`` **或** ``victory`` 命中其一」，
  所以 VICTORY 模板坏掉也没人知道。
- 「负」← ``result_defeat``（屏幕上的「DEFEAT」大字）：2026-09-25 补上，正例就是那天
  实跑留下的真机输局帧 ``epic7_arena/result_defeat_live_20260925.png``。
  **在这之前「负」是推理判据**（「积分面板在、VICTORY 不在」），而那份推理的兜底锚点
  ``result_rating`` 在真机上只有 0.38 ⇒ 实际效果是**输局全被判成「未知」**
  （当天实跑 5 局：3 胜 2 输，报出来是「胜 3（未知 2）」）。
- 因此下面那个**合成**的输局用例，现在守的是 ``result_rating`` 那条**兜底路径**
  （横幅还在淡入的那几帧），不再是「判负」的主依据。
- 认不出的画面（远征结算页、空白帧）仍然单列 ``UNKNOWN``，**绝不并入「负」**。
"""

import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import numpy as np
import pytest
from PIL import Image

from auto_game_unified import main as main_module
from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.battle_supervisor import BattleOutcome
from auto_game_unified.games.epic7.arena import (
    ArenaOutcome,
    ArenaRunner,
    ArenaState,
    ArenaStateMachine,
    build_templates,
)
from auto_game_unified.games.epic7.evidence.arena import ARENA_RESULT_VICTORY_REGION
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.main import RunResult
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
ARENA_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"
EXPEDITION_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_expedition"
TEMPLATES = ROOT / "games" / "epic7" / "templates"

# 「负」的第一个真帧正例：2026-09-25 实跑时被记成「未知」的那两张输局之一。
DEFEAT_FIXTURE = "result_defeat_live_20260925"

# 擦掉 VICTORY 横幅用的随机种子：固定住，失败时能原样复现。
_ERASE_SEED = 20260925


def _load(directory: Path, name: str) -> np.ndarray:
    """夹具读成 RGB 并裁到基准尺寸（旧基准 3200×2000 的图要裁左上角）。"""
    image = np.asarray(Image.open(directory / f"{name}.png").convert("RGB"))
    return image[:1132, :1982]


def arena_fixture(name: str) -> np.ndarray:
    return _load(ARENA_FIXTURES, name)


def expedition_fixture(name: str) -> np.ndarray:
    return _load(EXPEDITION_FIXTURES, name)


def new_machine() -> ArenaStateMachine:
    return ArenaStateMachine(build_templates(TEMPLATES))


def erase_victory_banner(screen: np.ndarray) -> np.ndarray:
    """合成一个「没有 VICTORY 横幅、只剩积分面板」的结算页。

    ⚠️ 这是**构造**出来的，不是真实输局画面（全库没有）。用途只有一个：验证
    「rating 在 + victory 不在 ⇒ 判负」这条推理判据的代码路径是通的。
    真机上到底长什么样，得靠实跑存下来的图来看。
    """
    screen = screen.copy()
    x, y, width, height = ARENA_RESULT_VICTORY_REGION
    rng = np.random.default_rng(_ERASE_SEED)
    # 用噪声而不是纯色：纯色区域方差为 0，归一化互相关会退化，分数没有意义。
    screen[y : y + height, x : x + width] = rng.integers(
        0, 255, (height, width, 3), dtype=np.uint8
    )
    return screen


class _ReplayLast:
    """按顺序给帧，给完之后一直返回最后一帧（模拟"画面没变"）。"""

    def __init__(self, frames: list[np.ndarray]) -> None:
        self._frames = frames or [np.zeros((1132, 1982, 3), np.uint8)]

    def __call__(self):
        if len(self._frames) > 1:
            return self._frames.pop(0)
        return self._frames[0]


def make_runner(
    frames: list[np.ndarray] | None = None,
) -> tuple[ArenaRunner, mock.MagicMock, ArenaStateMachine]:
    """搭一个「战斗监督直接宣布到结算页」的 Runner。

    ``frames`` 按顺序喂给 ``runtime.capture``：``_record_outcome`` 每局至少读一帧，
    认不出时还会再补两帧（2026-11-16 起），所以候选用完后**一直重放最后一帧**，
    不让 StopIteration 冒充业务结论。
    """
    runtime = mock.MagicMock()
    runtime.capture.side_effect = _ReplayLast(list(frames or []))
    machine = new_machine()
    supervisor = mock.MagicMock()
    supervisor.run.return_value = BattleOutcome.RESULT_REACHED
    runner = ArenaRunner(
        machine,
        runtime,
        sleep=lambda _seconds: None,
        battle_supervisor=supervisor,
    )
    return runner, runtime, machine


class OutcomeDetectionTests(unittest.TestCase):
    """一帧画面 → 赢 / 输 / 认不出。"""

    def setUp(self) -> None:
        self.machine = new_machine()

    def test_the_victory_anchor_actually_fires_on_a_win(self):
        """补上既有测试的缺口：结算页判据是「rating **或** victory」，所以单靠它
        分不出 victory 是好是坏 —— 战绩功能必须单独守住这个锚点。"""
        screen = arena_fixture("result")

        self.assertTrue(self.machine._visible(screen, "result_victory"))
        self.assertTrue(self.machine._visible(screen, "result_rating"))
        self.assertIs(ArenaOutcome.WIN, self.machine.observe_outcome(screen))

    def test_a_real_defeat_frame_reads_as_a_loss(self):
        """真机输局帧 ⇒ 判负。**「负」这一侧的第一个真帧正例**（2026-09-25 补）。

        在这之前「负」只有合成用例守着，而合成用例证明不了锚点在真机上准不准 ——
        事实也正是如此：那天的输局帧全被判成了「未知」。
        """
        screen = arena_fixture(DEFEAT_FIXTURE)

        self.assertTrue(self.machine._visible(screen, "result_defeat"))
        self.assertIs(ArenaOutcome.LOSE, self.machine.observe_outcome(screen))

    def test_the_two_banners_never_cross_fire(self):
        """胜负横幅**占同一块区域**，所以必须互不误命中，否则战绩会整体反向。

        实测间隔（``runtime_logs/_arena_defeat_probe.txt``）：赢帧上 defeat=0.1090~0.1129、
        输帧上 victory=0.1090~0.1164，离 0.80 阈值都很远。
        """
        win = arena_fixture("result")
        lose = arena_fixture(DEFEAT_FIXTURE)

        self.assertTrue(self.machine._visible(win, "result_victory"))
        self.assertFalse(self.machine._visible(win, "result_defeat"))
        self.assertTrue(self.machine._visible(lose, "result_defeat"))
        self.assertFalse(self.machine._visible(lose, "result_victory"))

        self.assertIs(ArenaOutcome.WIN, self.machine.observe_outcome(win))
        self.assertIs(ArenaOutcome.LOSE, self.machine.observe_outcome(lose))

    def test_a_result_page_without_the_victory_banner_reads_as_a_loss(self):
        """合成的「输」——见 ``erase_victory_banner`` 的依据说明。

        它现在守的是 ``result_rating`` 那条**兜底**路径（横幅还在淡入的那几帧），
        「判负」的主依据已经换成 ``result_defeat``。
        """
        screen = erase_victory_banner(arena_fixture("result"))

        self.assertFalse(self.machine._visible(screen, "result_victory"))
        self.assertFalse(self.machine._visible(screen, "result_defeat"))
        self.assertTrue(self.machine._visible(screen, "result_rating"))
        self.assertIs(ArenaOutcome.LOSE, self.machine.observe_outcome(screen))

    def test_an_expedition_result_page_is_unknown_not_a_loss(self):
        """远征结算页上三个竞技场锚点都不在 ⇒ 认不出，**绝不**并入「负」。

        认不出就报「未知」，而不是给一个看起来完整的假比分 —— 这是战绩能不能信的底线。
        """
        screen = expedition_fixture("result")

        self.assertIs(ArenaOutcome.UNKNOWN, self.machine.observe_outcome(screen))
        self.assertFalse(self.machine._visible(screen, "result_defeat"))
        self.assertFalse(self.machine._visible(screen, "result_victory"))

    def test_a_blank_screen_is_unknown(self):
        blank = np.zeros((1132, 1982, 3), np.uint8)

        self.assertIs(ArenaOutcome.UNKNOWN, self.machine.observe_outcome(blank))

    def test_detection_does_not_move_the_state_machine(self):
        """``observe_outcome`` 是纯读：接力确认过的落点不能被它改掉。"""
        self.machine.state = ArenaState.RESULT
        self.machine.observe_outcome(arena_fixture("result"))

        self.assertIs(ArenaState.RESULT, self.machine.state)


class OutcomeRecordingTests(unittest.TestCase):
    """累计与留证。"""

    def test_each_battle_records_exactly_one_outcome(self):
        """一局记一次：两次 ``_run_committed_battle`` 就是两局。"""
        win = arena_fixture("result")
        runner, _runtime, _machine = make_runner([win, win])

        runner._run_committed_battle(cycle=1)
        runner._run_committed_battle(cycle=2)

        self.assertEqual(2, runner.outcome_tally[ArenaOutcome.WIN])
        self.assertEqual(0, runner.outcome_tally[ArenaOutcome.LOSE])
        self.assertEqual(0, runner.outcome_tally[ArenaOutcome.UNKNOWN])

    def test_an_unknown_frame_still_lands_in_its_own_bucket(self):
        runner, _runtime, _machine = make_runner(
            [np.zeros((1132, 1982, 3), np.uint8)]
        )

        runner._run_committed_battle(cycle=1)

        self.assertEqual(0, runner.outcome_tally[ArenaOutcome.WIN])
        self.assertEqual(0, runner.outcome_tally[ArenaOutcome.LOSE])
        self.assertEqual(1, runner.outcome_tally[ArenaOutcome.UNKNOWN])

class UnknownOutcomeEvidenceTests(unittest.TestCase):
    """认不出胜负时必须留证：三个锚点的分数进日志、整帧存成诊断。"""

    def test_unknown_logs_the_three_scores_and_saves_the_frame(self):
        runner, runtime, _machine = make_runner([np.zeros((1132, 1982, 3), np.uint8)])

        runner._run_committed_battle(cycle=3)

        self.assertEqual(1, runner.outcome_tally[ArenaOutcome.UNKNOWN])
        logged = " ".join(str(call.args[0]) for call in runtime.log.call_args_list)
        self.assertIn("胜负未确认 锚点分数", logged)
        self.assertIn("result_victory=", logged)
        self.assertIn("result_defeat=", logged)
        runtime.save_diagnostic.assert_called_once()
        self.assertIn("outcome_unknown_round3", runtime.save_diagnostic.call_args.args[0])

    def test_missing_diagnostic_dir_never_breaks_the_tally(self):
        """没配诊断目录（单测 / 干跑）只跳过留证，不许反过来带崩记账。"""
        runner, runtime, _machine = make_runner([np.zeros((1132, 1982, 3), np.uint8)])
        runtime.save_diagnostic.side_effect = RuntimeError("未配置诊断截图目录")

        runner._run_committed_battle(cycle=4)

        self.assertEqual(1, runner.outcome_tally[ArenaOutcome.UNKNOWN])

    def test_a_fading_banner_is_read_again_before_calling_it_unknown(self):
        """第一帧两个横幅都没画完、第二帧 VICTORY 出现 ⇒ 记成胜，不是未知。"""
        blank = np.zeros((1132, 1982, 3), np.uint8)
        runner, runtime, _machine = make_runner([blank, blank, arena_fixture("result")])

        runner._record_outcome(cycle=5)

        self.assertEqual(1, runner.outcome_tally[ArenaOutcome.WIN])
        runtime.save_diagnostic.assert_not_called()


class OutcomeSummaryTests(unittest.TestCase):
    """给通知/控制台用的那一行文案。"""

    def _runner(self) -> ArenaRunner:
        runner, _runtime, _machine = make_runner()
        return runner

    def test_a_clean_record_reads_plainly(self):
        runner = self._runner()
        runner.outcome_tally[ArenaOutcome.WIN] = 2
        runner.outcome_tally[ArenaOutcome.LOSE] = 1

        self.assertEqual("胜 2 / 负 1", runner.outcome_summary())

    def test_unknown_is_called_out_instead_of_being_dropped(self):
        """认不出的局必须留在数字里，否则「胜+负」会对不上「打了几把」。"""
        runner = self._runner()
        runner.outcome_tally[ArenaOutcome.WIN] = 1
        runner.outcome_tally[ArenaOutcome.UNKNOWN] = 2

        self.assertEqual("胜 1 / 负 0（未知 2）", runner.outcome_summary())

    def test_a_fresh_runner_reports_zeroes_not_nothing(self):
        self.assertEqual("胜 0 / 负 0", self._runner().outcome_summary())

    def test_the_record_names_which_tab_the_battles_came_from(self):
        """来源标注：结果卡与通知里那句「玩家对战 / NPC 对战」由 ``battle_kinds`` 决定。

        用户 2026-11-21 追问「界面里看不到这个区分」—— 界面不加选项（已明确不要
        可选口径），所以这一行是用户唯一能看到来源的地方，必须有护栏。
        """
        cases = (
            ({"player"}, "玩家对战 · 胜 2 / 负 1"),
            ({"npc"}, "NPC 对战 · 胜 2 / 负 1"),
            ({"player", "npc"}, "玩家对战 + NPC 对战 · 胜 2 / 负 1"),
        )
        for kinds, expected in cases:
            with self.subTest(kinds=kinds):
                runner = self._runner()
                runner.outcome_tally[ArenaOutcome.WIN] = 2
                runner.outcome_tally[ArenaOutcome.LOSE] = 1
                runner.machine.battle_kinds.update(kinds)

                self.assertEqual(expected, runner.outcome_summary())


class OutcomeNotificationTests(unittest.TestCase):
    """战绩要真的送到用户眼前：通知 + 控制台。"""

    def test_notification_preserves_arena_record_in_shared_player_format(self):
        outcome = main_module.DailyOutcome(
            "arena", "竞技场", "completed", cycles=3, target_cycles=3,
            outcome_summary="胜 2 / 负 1", elapsed_seconds=120,
        )
        report = main_module.DailyReport(outcomes=[outcome], elapsed_seconds=125)
        with mock.patch.object(main_module, "send_qqbot_c2c") as send:
            main_module._notify_live(live=True, report=report)

        title, content = send.call_args.args
        self.assertEqual("第七史诗：竞技场运行结果", title)
        from contextlib import redirect_stdout
        from auto_game_unified.desktop.run_progress import extract_run_result

        console = io.StringIO()
        with redirect_stdout(console):
            main_module._print_run_report(report)
        _, desktop_lines = extract_run_result(console.getvalue().splitlines())
        header, route = content.split("\n\n")
        self.assertEqual(desktop_lines[0], header)
        self.assertEqual(desktop_lines[1], route.removeprefix("• ").replace("\n", " · ", 1))
        self.assertIn("• 竞技场\n完成", content)
        self.assertIn("2分00秒", content)
        self.assertIn("2 胜 1 负", content)
        self.assertIn("总用时 2分05秒", content)

    def test_single_route_notification_does_not_send_raw_diagnostics(self):
        outcome = main_module.DailyOutcome(
            "story", "主线", "failed",
            detail="RuntimeError: 等待动作[enter_shop]目标画面超时",
        )
        report = main_module.DailyReport(outcomes=[outcome], elapsed_seconds=65)
        with mock.patch.object(main_module, "send_qqbot_c2c") as send:
            main_module._notify_live(live=True, report=report)

        _title, content = send.call_args.args
        self.assertIn("• 主线\n失败 · 操作后未确认进入预期页面", content)
        self.assertNotIn("enter_shop", content)
        self.assertNotIn("诊断目录", content)
        self.assertIn("enter_shop", report.summary_line())

    def test_run_result_defaults_to_no_record(self):
        """别的路线拿不到 outcome_summary，默认必须是 None（通知里不显示）。"""
        self.assertIsNone(RunResult(3).outcome_summary)

    def test_the_final_line_shows_the_record(self):
        buffer = io.StringIO()
        with mock.patch.object(
            main_module,
            "run_mode",
            return_value=RunResult(3, outcome_summary="胜 2 / 负 1"),
        ), mock.patch.object(main_module, "send_qqbot_c2c"), redirect_stdout(buffer):
            exit_code = main_module.main(
                ["--mode", "arena", "--max-cycles", "3"]
            )

        self.assertEqual(0, exit_code)
        self.assertIn(
            "运行结束 模式=arena 轮次=3 战绩=(胜 2 / 负 1)",
            buffer.getvalue().splitlines(),
        )

    def test_the_final_line_omits_the_record_when_not_reported(self):
        buffer = io.StringIO()
        with mock.patch.object(
            main_module, "run_mode", return_value=RunResult(2)
        ), mock.patch.object(main_module, "send_qqbot_c2c"), redirect_stdout(buffer):
            exit_code = main_module.main(["--mode", "story", "--max-cycles", "2"])

        self.assertEqual(0, exit_code)
        self.assertIn("运行结束 模式=story 轮次=2", buffer.getvalue().splitlines())



@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("name", "kind"), [
    ("free_refresh_confirm_live_20260814", "free"),
    ("free_refresh_confirm_pc_live_20261107", "free"),
    ("gold_refresh_confirm_live_20261207", "paid"),
    ("gold_refresh_confirm_pc_live_20261206", "paid"),
    ("list", None),
    ("quick_result_victory_live_20261209", None),
    ("ticket_purchase_popup_pc_live_20261101", None),
])
def test_original_refresh_never_treats_free_as_paid(backend, name, kind, monkeypatch):
    legacy = read_rgb_fixture(ARENA_FIXTURES / f"{name}.png")
    if legacy.shape[:2] == frame_geometry.RENDER_SIZE[::-1]:
        legacy = legacy_frame_archive.embed_render_frame(legacy)
    original = frame_geometry.render_view(legacy)

    def reject(_frame):
        pytest.fail("refresh evidence may not rebuild the whole canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", reject)
    with matching_backend(backend):
        machine = ArenaStateMachine(build_templates(resolve_template_dir(TEMPLATES, backend)))
        for read, current in ((machine.free_refresh_confirm, "free"), (machine.paid_refresh_confirm, "paid")):
            expected = read(legacy)
            assert read(original, content_pixels=True) == expected
            if current != kind:
                assert expected is None
            elif ("_pc_" in name) == (backend == "pc"):
                assert expected is not None
                assert frame_geometry.to_render_point(expected.center) is not None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("name", "quick", "outcome"), [
    ("result_defeat_live_20260925", False, "lose"),
    ("result_victory_pc_live_20261101", False, "win"),
    ("quick_result_defeat_live_20261209", True, "lose"),
    ("quick_result_victory_live_20261209", True, "win"),
    ("quick_wait_live_20261209", True, "unknown"),
])
def test_original_outcome_preserves_banner_priority(backend, name, quick, outcome, monkeypatch):
    frame = read_rgb_fixture(ARENA_FIXTURES / f"{name}.png")
    legacy = legacy_frame_archive.embed_render_frame(frame) if frame.shape[:2] == frame_geometry.RENDER_SIZE[::-1] else frame
    original = frame_geometry.render_view(legacy)

    def reject(_frame):
        pytest.fail("outcome evidence may not rebuild the whole canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", reject)
    with matching_backend(backend):
        machine = ArenaStateMachine(build_templates(resolve_template_dir(TEMPLATES, backend)))
        expected = machine.observe_outcome(legacy, quick=quick)
        assert machine.observe_outcome(original, quick=quick, content_pixels=True) is expected
        if quick or ("_pc_" in name) == (backend == "pc"):
            assert expected.value == outcome
        assert machine.outcome_scores(original, quick=quick, content_pixels=True) == pytest.approx(
            machine.outcome_scores(legacy, quick=quick), abs=1e-6,
        )


if __name__ == "__main__":
    unittest.main()
