"""月光剧场路线的页面、动作与循环测试（全部用当前客户端的实拍帧）。"""

from __future__ import annotations

import unittest
from collections.abc import Iterable, Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from auto_game_unified.games.epic7 import moonlight_theater as mt
from auto_game_unified.core.frame_geometry import is_content_point, require_render_frame
from auto_game_unified.core.matcher import matching_backend

import numpy as np
import pytest

from auto_game_unified.games.epic7.evidence.moonlight_theater import (
    MAX_SWEEP_LEFT_STEPS,
    STORY_ARROW_EXCLUDE,
    STORY_DARK_FRAME_MIN_DARK_PIXELS,
    THEATER_POSTER_REGION,
)
from auto_game_unified.games.epic7.moonlight_theater import (
    MoonlightAction,
    MoonlightCleared,
    MoonlightRunner,
    MoonlightState,
    REWARD_DOT_MIN_ORANGE_PIXELS,
    REWARD_GRACE_SECONDS,
    MoonlightStateMachine,
    build_moonlight_templates,
)
from auto_game_unified.games.epic7.template_paths import TemplateDir, resolve_template_dir
from auto_game_unified.tests.fixture_images import iter_named_frames

FIXTURES = (
    Path(__file__).resolve().parent / "fixtures" / "epic7_moonlight_theater"
)
TEMPLATES = (
    Path(__file__).resolve().parents[1]
    / "games" / "epic7" / "templates" / "moonlight_theater"
)


def load(name: str) -> np.ndarray:
    import cv2

    path = FIXTURES / f"{name}.png"
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise FileNotFoundError(path)
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


class FakeClock:
    """可控时钟：让「等橙点亮」那 8 秒在测试里一瞬间过去。

    ⚠️ 不注入时钟的话，`_at_episode` 的宽限期会拿**真实单调时钟**去算，
    而单测是毫秒级跑完的 ⇒ 永远「还没等够」⇒ 测出来的全是 `None`。
    """

    def __init__(self, start: float = 0.0) -> None:
        self.value = start

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


def machine(
    state: MoonlightState = MoonlightState.ENTRY,
    *,
    clock: FakeClock | None = None,
) -> MoonlightStateMachine:
    return MoonlightStateMachine(
        build_moonlight_templates(resolve_template_dir(TEMPLATES)),
        initial_state=state,
        clock=clock,
    )


class PageTests(unittest.TestCase):
    """每张夹具必须只认出一个页面 —— 页面判据的排他性。"""

    def test_native_purchase_slider_never_offers_a_gold_purchase(self):
        purchase = load("purchase")
        require_render_frame(purchase)
        for backend in ("emulator", "pc"):
            with self.subTest(backend=backend), matching_backend(backend):
                probe = machine(MoonlightState.EPISODE)
                self.assertIs(probe.observe_page(purchase), MoonlightState.PURCHASE)
                action = probe.next_action(purchase)
                self.assertEqual("cancel-purchase", action.name)
                self.assertTrue(550 < action.point[0] < 850)
                self.assertIs(probe.observe_page(load("ticket")), MoonlightState.USE_TICKET)

    def test_current_purchase_slider_only_offers_cancel(self):
        purchase = load("purchase_slider_pc_live_20261203")
        for backend in ("emulator", "pc"):
            with self.subTest(backend=backend), matching_backend(backend):
                probe = machine(MoonlightState.EPISODE)
                self.assertIs(probe.observe_page(purchase), MoonlightState.PURCHASE)
                action = probe.next_action(purchase)
                self.assertEqual("cancel-purchase", action.name)
                self.assertTrue(550 < action.point[0] < 850)
                self.assertIs(probe.observe_page(load("ticket")), MoonlightState.USE_TICKET)

    def test_each_fixture_maps_to_exactly_one_page(self) -> None:
        expected = {
            "entry_side_story": MoonlightState.ENTRY,
            "list_free": MoonlightState.LIST,
            "list_no_free": MoonlightState.LIST,
            "episode_fresh": MoonlightState.EPISODE,
            "episode_reward": MoonlightState.EPISODE,
            "episode_claimed": MoonlightState.EPISODE,
            # 2026-10-24 15:10 事故现场：这个剧场的分集页左上角是**亮蓝天**，
            # 旧返回键模板（带深黑背景）只有 0.6046。
            "episode_bright": MoonlightState.EPISODE,
            # 2026-11-29 06:48 现场：剧场「没落大地」第 9~15 集全部 ✓ 完成，
            # 没有免费额度也没有门票，程序照样入场点观览、白看了一遍剧情。
            "episode_done": MoonlightState.EPISODE,
            "guide": MoonlightState.GUIDE,
            "story": MoonlightState.STORY,
            "story_b": MoonlightState.STORY,
            # 2026-10-24 真机事故现场：▼ 缩到 85% + 半透明 + 背景被角色手臂压住。
            "story_dim": MoonlightState.STORY,
            "battle": MoonlightState.BATTLE,
            # 2026-10-17 真机事故现场（``timeout_clear``）存下来的那帧 CLEAR。
            "clear": MoonlightState.CLEAR,
            "purchase": MoonlightState.PURCHASE,
            # 2026-10-17 第二次实机卡死现场：这个弹窗原先**根本不在页面表里**。
            "ticket": MoonlightState.USE_TICKET,
            "reward_popup": None,
        }
        probe = machine()
        for name, want in expected.items():
            with self.subTest(fixture=name):
                self.assertIs(probe.observe_page(load(name)), want)

    def test_a_blank_screen_is_unknown_and_produces_no_action(self) -> None:
        blank = np.zeros((1080, 1920, 3), dtype=np.uint8)
        probe = machine()
        self.assertIsNone(probe.observe_page(blank))
        self.assertIsNone(probe.next_action(blank))

    def test_dark_frame_integer_boundary_requires_subtitle_evidence(self) -> None:
        probe = machine()
        # Explicit detector fixture: exactly the required count, plus visible subtitle white pixels.
        screen = np.full((1080,1920,3),255,dtype=np.uint8)
        flat = screen.reshape(-1,3)
        flat[:STORY_DARK_FRAME_MIN_DARK_PIXELS-1] = 0
        self.assertFalse(probe._looks_like_story_dark_frame(screen))
        flat[STORY_DARK_FRAME_MIN_DARK_PIXELS-1] = 0
        self.assertTrue(probe._looks_like_story_dark_frame(screen))
        screen[:] = 0
        self.assertFalse(probe._looks_like_story_dark_frame(screen))

    def test_incompatible_dimensions_are_rejected_before_action(self) -> None:
        probe = machine()
        for shape in ((1132,1982,3),(1080,1919,3),(1920,1080,3)):
            with self.subTest(shape=shape), self.assertRaises(ValueError):
                probe.next_action(np.zeros(shape,dtype=np.uint8))


class EntryTests(unittest.TestCase):
    def test_entry_with_free_badge_opens_the_theater(self) -> None:
        probe = machine()
        action = probe.next_action(load("entry_side_story"))
        self.assertIsInstance(action, MoonlightAction)
        self.assertEqual(action.name, "open-theater")
        self.assertEqual(action.target_pages, ("剧场选择页",))

    def test_entry_without_free_badge_still_enters_to_look_for_tickets(self) -> None:
        """没有 F 角标也照点进去（2026-11-06 用户拍板改的口径）。

        原来这里是「没有 F 就收工」。改口径之后，入口的 F 只说明**免费额度没了**，
        不再等于「没得打」—— 免费打完了还要接着用剧场门票打，而门票够不够只有
        进了剧场、点到「进行观览」才知道。所以这里必须仍然发出 ``open-theater``，
        只把「这一趟没有免费额度」如实记进日志（``has_free`` / ``free_reason``）。
        """
        probe = machine()
        # 把角标模板换成随机噪声 ⇒ 模拟「这一帧没有 F 角标」，但入口卡片仍在。
        # ⚠️ 不能换成全 0 / 纯色：常值模板方差为 0，``TM_CCOEFF_NORMED`` 会退化成
        # 除以 0 的分支，分数反而接近 1（实测第一次就踩了这个坑）。
        probe.templates = _without_free_badge(probe.templates)
        action = probe.next_action(load("entry_side_story"))
        self.assertIsInstance(action, MoonlightAction)
        self.assertEqual(action.name, "open-theater")
        self.assertFalse(probe.has_free)
        self.assertIn("无 F 角标", probe.free_reason)


class TheaterListTests(unittest.TestCase):
    def test_current_theater_with_free_enters(self) -> None:
        probe = machine(MoonlightState.LIST)
        action = probe.next_action(load("list_free"))
        self.assertEqual(action.name, "enter-theater")
        # 出口写全三个：**入场本身也可能弹门票**（用户原话「进行观览和入场都通向花钱」）
        self.assertLessEqual(
            {"分集页", "购买门票弹窗", "使用剧场门票弹窗"},
            set(action.target_pages),
        )

    def test_current_theater_without_free_probes_for_a_ticket(self) -> None:
        """没有 Free 角标 ⇒ 也入场，进去看看手上有没有剧场门票（2026-11-06 用户拍板）。

        这一步是整个改动的入口：原来「没有 Free 就往右」，现在多一次「探券」。
        入场这个动作的三个出口（分集页 / 购买弹窗 / 使用门票弹窗）必须写全 ——
        没券时这一步就会直接弹出 500,000 金币的购买框。
        """
        probe = machine(MoonlightState.LIST)
        action = probe.next_action(load("list_no_free"))
        self.assertEqual(action.name, "enter-theater")
        self.assertLessEqual(
            {"分集页", "购买门票弹窗", "使用剧场门票弹窗"},
            set(action.target_pages),
        )
        self.assertIn("门票", action.reason)

    def test_current_theater_without_free_moves_right_when_tickets_are_gone(self) -> None:
        """券也确认用光了 ⇒ 没有 Free 的剧场不必再进去，直接往右。

        这道标记只拦「无 Free 的剧场」：确认没券之后再一个个进去，只会每个剧场
        都弹一次 500,000 金币的购买框。
        """
        probe = machine(MoonlightState.LIST)
        probe._tickets_exhausted = True
        action = probe.next_action(load("list_no_free"))
        self.assertTrue(action.name.startswith("next-theater"), action.name)
        self.assertEqual(action.point, (1450, 498))

    def test_sweeping_left_keeps_going_while_the_poster_changes(self) -> None:
        """往左归位：海报换了一张就继续推，推不动了**当帧**接着处理当前剧场。

        为什么要先归位：游戏记住的是「上次看的那个剧场」，它左边的剧场一样可能有
        免费额度，只往右扫会把左边的免费整个漏掉（用户 2026-11-06 要求免费优先）。

        ⚠️ 「推不动了就接着处理」不能写成「推不动了返回空帧」——``preview()`` 会把
        ``_sweep_left_done`` 一起回滚，空帧会让归位每帧重复一次、整条路线停在列表页。
        """
        probe = machine()
        probe._sweep_left_done = False
        first = probe.next_action(load("list_no_free"))
        self.assertTrue(first.name.startswith("prev-theater"), first.name)

        # 造一帧「换了一张海报」：把中间那张的区域整块抹掉（真机上换图时这块全变，
        # 实测画面差 64~100；夹具里 ``list_free`` / ``list_no_free`` 是同一个剧场，
        # 只有角标不同 ⇒ 拿它们互比是 0.000，反而验不到「换了」这一侧）。
        moved = load("list_no_free").copy()
        x, y, width, height = THEATER_POSTER_REGION
        moved[y:y + height, x:x + width] = 0
        second = probe.next_action(moved)
        self.assertTrue(second.name.startswith("prev-theater"), second.name)
        self.assertEqual(second.point, (532, 498))
        self.assertFalse(probe._sweep_left_done, "画面变了就说明左边还有，不许提前归位")

        # 同一张再推一次 ⇒ 推不动了 ⇒ 当帧就处理当前剧场（不再空转一帧）
        third = probe.next_action(moved)
        self.assertEqual(third.name, "enter-theater")

    def test_sweeping_left_is_bounded(self) -> None:
        """归位有次数上界：万一「点左边有效、但海报区域判不出变化」来回打转，
        不能一直往左点下去 —— 到上界就直接干活。"""
        probe = machine()
        probe._sweep_left_done = False
        probe._sweep_left_steps = MAX_SWEEP_LEFT_STEPS
        action = probe.next_action(load("list_no_free"))
        self.assertEqual(action.name, "enter-theater")

    def test_the_poster_fingerprint_tells_theaters_apart(self) -> None:
        """动作名带的是「现在这张海报」的指纹 ⇒ 换了一张就得换名字。

        指纹必须进名字：主循环那本「同名动作点了几次」的账靠它判定推进，
        名字不换就会被当成「点了四次都没反应」当场判死。
        """
        left = machine(MoonlightState.LIST)
        right = machine(MoonlightState.LIST)
        # 券已确认用光 ⇒ 两张海报都走「往右」这条路，比的才是指纹本身
        # （否则两边都会先走「探券」的入场动作，名字必然一样）。
        left._tickets_exhausted = True
        right._tickets_exhausted = True
        self.assertNotEqual(
            left.next_action(load("list_no_free")).name,
            right.next_action(load("list_free")).name,
        )

    def test_the_same_frame_twice_means_the_right_edge_was_reached(self) -> None:
        """连点两次右边画面都没变 ⇒ 右边没有海报了 ⇒ 收工（而不是无限点）。"""
        probe = machine(MoonlightState.LIST)
        probe._tickets_exhausted = True
        frame = load("list_no_free")
        probe.next_action(frame)
        with self.assertRaises(MoonlightCleared):
            probe.next_action(frame)
        self.assertIn("本轮巡检结束", probe.finish_reason)
        self.assertNotIn("都处理完了", probe.finish_reason)

    def test_a_new_theater_is_snapshotted_once(self) -> None:
        """遇到没见过的剧场存一张样张，同一张海报只存一次。

        为什么要存：这条路线有 7 个剧场、各有各的美术，而夹具只覆盖 2 个 ——
        2026-10-24 两次事故都是「第一次撞上某个剧场」。存样是补样本的唯一途径。

        ⚠️ 存样只是附带动作：这里同时断言**动作照常发出**，不许因为它而改变决策。
        """
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            probe = machine(MoonlightState.LIST)
            probe.runtime = SimpleNamespace(  # type: ignore[attr-defined]
                diagnostic_dir=Path(tmp), log=lambda _message: None
            )
            frame = load("list_free")
            action = probe.next_action(frame)
            probe.next_action(frame)
            saved = sorted((Path(tmp) / "theater_samples").glob("list_*.png"))
            self.assertEqual(len(saved), 1, "同一张海报不该重复存")
            self.assertEqual(action.name, "enter-theater", "存样不许影响主线决策")

    def test_snapshotting_never_raises_without_a_runtime(self) -> None:
        """状态机在单元测试里是裸构造的（没有 runtime）⇒ 存样必须安静跳过。"""
        probe = machine(MoonlightState.LIST)
        probe._tickets_exhausted = True
        action = probe.next_action(load("list_no_free"))
        self.assertTrue(action.name.startswith("next-theater"), action.name)


class EpisodeTests(unittest.TestCase):
    def test_fresh_episode_watches(self) -> None:
        probe = machine(MoonlightState.EPISODE)
        action = probe.next_action(load("episode_fresh"))
        self.assertEqual(action.name, "watch-episode")

    def test_finished_episode_is_not_replayed(self) -> None:
        """已完成的集可以**免费重看** ⇒ 没额度没门票时点观览会白看一遍剧情。

        2026-11-29 06:48 真机现场（``episode_done.png``）：剧场「没落大地」第 9~15
        集全部 ✓ 完成，本周免费额度与门票都没有，程序照样入场 → 点观览 → 把看过
        的剧情又点了一遍字幕，回分集页还被记成「完成观览 1 幕」。
        判据是**选中框里的绿勾**（完成 838~865、其余 0~11，见 evidence 实测表）。
        """
        probe = machine(MoonlightState.EPISODE)
        probe._current_poster = "poster-done"
        action = probe.next_action(load("episode_done"))
        self.assertEqual(action.name, "skip-finished-episode")
        self.assertEqual(action.target_pages, ("剧场选择页",))
        self.assertEqual(
            probe.completed_cycles, 0, "这一趟什么都没看，不能记成「完成一幕」"
        )
        self.assertIn(
            "poster-done", probe._skip_posters, "回列表后不许再进这个剧场"
        )

    def test_finished_episode_is_stable_across_frames(self) -> None:
        """多帧验证：同一张已完成的分集页问三次，结论必须每次都一样（不许时好时坏）。"""
        probe = machine(MoonlightState.EPISODE)
        frame = load("episode_done")
        names = []
        for _ in range(3):
            action = probe.next_action(frame)
            names.append(action.name)
        self.assertEqual(names, ["skip-finished-episode"] * 3)

    def test_claimable_reward_wins_over_watching(self) -> None:
        probe = machine(MoonlightState.EPISODE)
        action = probe.next_action(load("episode_reward"))
        self.assertEqual(action.name, "claim-reward")
        self.assertTrue(probe.watched_current)

    def test_after_claiming_the_only_allowed_move_is_leaving(self) -> None:
        """「刚入场」和「领完奖励」两种分集页长得一样 ⇒ 靠业务标记走「返回」，
        绝不再点「进行观览」（那会弹购买门票）。

        ⚠️ 2026-11-05 真机改口径：**「看过这一幕」的记账在离开时不清**，只在
        ``_at_list`` 进新剧场时清。原因是离开动作可能被主循环的转场重放吞掉，
        边决定边清账会让机器「忘了自己看过」，自救重决策时对同一集又点
        「进行观览」⇒ 花掉一张剧场门票把同一幕看第二遍（真机 01:01:12 复现）。
        所以这里断言的是**新契约**：离开＝返回选择页＋完成一幕计数，但记账仍在；
        记账只在进新剧场时清（见 ``test_watched_flag_survives_until_next_theater``）。
        """
        clock = FakeClock()
        probe = machine(MoonlightState.EPISODE, clock=clock)
        probe.watched_current = True
        # 刚看完的第一帧**先等**（橙点是脉动的、奖励也可能晚一拍到账），
        # 这一帧不许下「没得领」的结论、更不许撤 —— 撤了就是漏领。
        self.assertIsNone(
            probe.next_action(load("episode_claimed")),
            "刚回到分集页就撤 = 奖励漏领",
        )
        clock.advance(REWARD_GRACE_SECONDS + 0.5)
        action = probe.next_action(load("episode_claimed"))
        self.assertEqual(action.name, "leave-theater")
        self.assertEqual(action.target_pages, ("剧场选择页",))
        self.assertEqual(probe.completed_cycles, 1)
        self.assertTrue(
            probe.watched_current,
            "离开时不许清「看过」的记账：清早了会在离开动作被吞掉时白烧一张门票",
        )
        # 同一个剧场再被问一次，仍然只许「返回」——绝不许回到「进行观览」。
        again = probe.next_action(load("episode_claimed"))
        self.assertEqual(again.name, "leave-theater")
        self.assertEqual(
            probe.completed_cycles, 1, "同一个剧场只记一次「完成一幕」"
        )


class GuideAndStoryTests(unittest.TestCase):
    def test_guide_confirm(self) -> None:
        probe = machine(MoonlightState.GUIDE)
        action = probe.next_action(load("guide"))
        self.assertEqual(action.name, "confirm-guide")

    def test_story_advances_on_the_safe_point(self) -> None:
        """字幕点击点必须避开分集页的「进行观览」按钮（实测 960,1000 会误触）。"""
        probe = machine(MoonlightState.STORY)
        action = probe.next_action(load("story"))
        self.assertTrue(action.name.startswith("advance-story"), action.name)
        self.assertEqual(action.point, (760, 948))

    def test_two_different_story_frames_advance_under_different_names(self) -> None:
        """推进了 ⇒ 指纹变 ⇒ 动作名变 ⇒ 主循环按「新动作」重新记账（不会被判死）。"""
        probe = machine(MoonlightState.STORY)
        first = probe.next_action(load("story"))
        second = probe.next_action(load("story_b"))
        self.assertNotEqual(first.name, second.name)

    def test_the_repeating_arrow_is_kept_out_of_the_progress_fingerprint(self) -> None:
        """▼ 是闪的。把它算进指纹，「每帧都在变」就恒成立，「点了没反应」永远发现不了。

        做法上的验证：把 ▼ 那一块涂成两种不同的颜色，指纹必须**不变**。
        """
        probe = machine(MoonlightState.STORY)
        frame = load("story").copy()
        x, y, w, h = STORY_ARROW_EXCLUDE
        painted = frame.copy()
        painted[y : y + h, x : x + w] = 0
        self.assertEqual(
            probe._story_fingerprint(frame), probe._story_fingerprint(painted)
        )
        # 反过来：字幕框里变一点，指纹**必须**变（同一张背景连着说话时靠它判推进）。
        subtitle = frame.copy()
        subtitle[y - 60 : y - 10, 200:1200] = 0
        self.assertNotEqual(
            probe._story_fingerprint(frame), probe._story_fingerprint(subtitle)
        )

    def test_story_page_never_issues_a_click_without_the_marker(self) -> None:
        probe = machine(MoonlightState.STORY)
        blank = np.zeros((1080, 1920, 3), dtype=np.uint8)
        self.assertIsNone(probe.next_action(blank))

    def test_a_half_faded_arrow_still_counts_as_the_story_page(self) -> None:
        """2026-10-24 事故帧（``story_dim``）：▼ 缩到 85% + 半透明 + 背景被角色手臂压住。

        这一帧上 ▼ 的位置完全正确，旧模板却只有 **0.7022** —— 因为 44×36 的模板里
        八成面积是背景，角色手臂一压过来分数就崩。判据失效的直接后果不是「点错」，
        而是「**一个动作都不发**」：画面停在这一帧不动，满 180 秒绝对超时（退出码 1）。
        模板裁到箭头本体（27×19）后实测 **0.9005**，与上面那条「没有 ▼ 不许点」
        并不冲突 —— 它验的是箭头**完全不在**（全黑帧 0.0）。
        """
        probe = machine(MoonlightState.STORY)
        frame = load("story_dim")
        self.assertIs(probe.observe_page(frame), MoonlightState.STORY)
        action = probe.next_action(frame)
        self.assertIsNotNone(action, "认成剧情页就必须发动作，干等就是 180 秒熔断")
        self.assertTrue(action.name.startswith("advance-story"), action.name)
        self.assertEqual(action.point, (760, 948))


class ClearTests(unittest.TestCase):
    """CLEAR 过场（2026-10-17 真机 ``timeout_clear`` 事故的回归测试）。

    事故的形态不是「点错了」，而是「**一个动作都不发**」：状态机认得 CLEAR，
    却返回 ``None`` 干等，主循环于是在 CLEAR 上烧满 60 秒才报超时。
    所以这里第一条钉的就是「必须发动作」。
    """

    def test_the_real_clear_frame_is_a_true_positive_for_the_reused_template(self) -> None:
        """这一帧是真机 CLEAR（事故现场），`battle_clear` 复用支线故事的模板能认出来。

        证据档案里原先记着「本路线**没有**真 CLEAR 帧，缺口 1」—— 现在补上了：
        这一帧右下角**没有**支线故事那对「»»」继续箭头，模板照样命中（白掩膜口径）。
        """
        probe = machine()
        found = probe._locate(load("clear"), "battle_clear")
        self.assertIsNotNone(found, "真机 CLEAR 帧必须认得出 battle_clear")
        self.assertGreaterEqual(found.score, 0.95)
        self.assertIs(probe.observe_page(load("clear")), MoonlightState.CLEAR)

    def test_clear_issues_a_click_instead_of_waiting(self) -> None:
        probe = machine(MoonlightState.CLEAR)
        action = probe.next_action(load("clear"))
        self.assertIsNotNone(action, "CLEAR 上不发动作 = 干等 60 秒报 timeout_clear")
        self.assertEqual(action.name, "advance-clear")

    def test_clear_goes_on_to_the_story_or_the_episode(self) -> None:
        """CLEAR 之后不是剧情页（接着点字幕）就是分集页（领奖）—— 两者都要认。"""
        probe = machine(MoonlightState.CLEAR)
        action = probe.next_action(load("clear"))
        self.assertLessEqual({"剧情页", "分集页"}, set(action.target_pages))
        self.assertEqual(action.source_page, "CLEAR 过场")

    def test_clear_clicks_the_point_that_is_blank_on_the_episode_page(self) -> None:
        """点的是 ``STORY_CLICK_POINT``：它在分集页是空白区，不会误触「进行观览」。

        （那条教训见 ``STORY_CLICK_POINT`` 的注释：``(960,1000)`` 落在按钮上，
        实测弹出过一次购买门票。）
        """
        probe = machine(MoonlightState.CLEAR)
        self.assertEqual(probe.next_action(load("clear")).point, (760, 948))

    def test_clear_never_fires_on_the_other_pages(self) -> None:
        """页面排他性：CLEAR 认出来的地方不能是别的页，反过来也一样。"""
        probe = machine()
        for name in ("story", "episode_fresh", "episode_claimed", "list_free", "guide"):
            with self.subTest(fixture=name):
                self.assertNotEqual(
                    probe.observe_page(load(name)), MoonlightState.CLEAR, name
                )


class TicketDialogTests(unittest.TestCase):
    """「使用剧场门票」弹窗（2026-10-17 第二次实机卡死的现场）。

    事故形态：这个弹窗**不在页面表里** ⇒ `observe_page` 返回 `None`，
    而底下的分集页元素还在 ⇒ 状态机以为自己在分集页，每 43 秒重试点一次
    「进行观览」，4 次之后本该判死（用户按了 P 才停）。

    ⚠️ 它和「购买剧场门票」是两个**相反**的弹窗：一个花金币（明令禁止，只取消），
    一个花已持有的券（用户 2026-10-17 拍板「花掉」，点确认）。所以这里两头都钉。
    """

    def test_the_dialog_is_recognized_at_all(self) -> None:
        probe = machine()
        self.assertIs(
            probe.observe_page(load("ticket")),
            MoonlightState.USE_TICKET,
            "认不出这个弹窗 = 会拿着分集页的判据继续乱点（卡死现场）",
        )

    def test_the_ticket_gets_spent(self) -> None:
        """用户拍板「花掉」⇒ 点的是**确认**（蓝色那颗，在右半边）。"""
        probe = machine(MoonlightState.USE_TICKET)
        action = probe.next_action(load("ticket"))
        self.assertEqual(action.name, "accept-ticket")
        self.assertGreater(action.point[0], 940, "确认在右半边；点成左边就是取消")
        self.assertIn("观览指南弹窗", action.target_pages)

    def test_the_gold_purchase_popup_is_a_different_thing(self) -> None:
        """花金币那个照旧只取消、点左半边 —— 两个弹窗绝不能串。"""
        probe = machine()
        self.assertIs(probe.observe_page(load("purchase")), MoonlightState.PURCHASE)
        action = probe.next_action(load("purchase"))
        self.assertEqual(action.name, "cancel-purchase")
        self.assertLess(action.point[0], 940, "取消在左半边；点成右边就是买金币票")

    def test_confirm_missing_falls_back_to_cancel_and_abandons(self) -> None:
        """确认按钮定位不到（券用光后按钮变灰）⇒ 取消 + 放弃这个剧场，绝不留在这里。"""
        probe = machine(MoonlightState.USE_TICKET)
        probe.templates = _swap_template(probe.templates, "ticket_confirm")
        action = probe.next_action(load("ticket"))
        self.assertEqual(action.name, "cancel-ticket")
        self.assertTrue(probe.must_leave)
        self.assertLessEqual(
            {"分集页", "剧场选择页"}, set(action.target_pages)
        )

    def test_abandoning_is_never_turned_back_into_spending(self) -> None:
        """已经决定放弃（取消点过但弹窗没关掉）⇒ 下一帧**仍只许取消**。

        否则「放弃」会退化成「花掉」：取消没生效的第二帧回到「确认优先」，
        正好把那张本来不打算花的券花出去 —— 方向反了，而且花的是用户的资产。
        """
        probe = machine(MoonlightState.USE_TICKET)
        probe.templates = _swap_template(probe.templates, "ticket_confirm")
        probe.next_action(load("ticket"))  # 确认定位不到 ⇒ 取消 + must_leave
        self.assertTrue(probe.must_leave)
        probe.templates = machine().templates  # 确认按钮这一帧又能定位到了
        action = probe.next_action(load("ticket"))
        self.assertEqual(
            action.name,
            "cancel-ticket",
            "must_leave 之后即使确认按钮能定位到，也不许花券",
        )
        self.assertLess(action.point[0], 940, "取消在左半边，别点到确认上")


class WatchedBookkeepingTests(unittest.TestCase):
    """「进过剧情」必须当场记账 —— 这是第二次实机连看两遍的根因。"""

    def test_entering_the_story_marks_the_episode_as_watched(self) -> None:
        probe = machine(MoonlightState.STORY)
        self.assertFalse(probe.watched_current)
        probe.next_action(load("story"))
        self.assertTrue(
            probe.watched_current,
            "看到剧情页就说明这一集的额度已经消耗掉，必须当场记账",
        )

    def test_after_the_story_the_episode_is_never_watched_again(self) -> None:
        """剧情走完回分集页，**就算没有橙点**也只许撤，绝不再点进行观览。"""
        clock = FakeClock()
        probe = machine(MoonlightState.STORY, clock=clock)
        probe._current_poster = "poster-x"
        probe.next_action(load("story"))  # 进剧情 ⇒ 记账
        # 走完回分集页、没有橙点：先等宽限期，期间一个动作都不发
        self.assertIsNone(probe.next_action(load("episode_claimed")))
        clock.advance(REWARD_GRACE_SECONDS + 0.5)
        action = probe.next_action(load("episode_claimed"))
        self.assertEqual(action.name, "leave-theater", "再点进行观览会花掉额度/弹出门票")
        self.assertEqual(probe.completed_cycles, 1)


class WatchedFlagLifetimeTests(unittest.TestCase):
    """「看过这一幕」的记账生命周期（2026-11-05 真机：清早了白烧一张门票）。

    真机 01:01:12 复现的链路：
    1. 领奖点击把橙点点没了 ⇒ 机器正确决定「离开剧场」；
    2. 但这一步**被主循环的转场重放吞掉**（claim-reward 还在等那个被守卫吃掉的
       「获得奖励弹窗」），于是机器留在分集页；
    3. 那时的写法是「一决定离开就清账」⇒ 机器已经忘了自己看过这一幕；
    4. 自救重决策落到「这一集还没进去过」⇒ 又点「进行观览」⇒ 弹「使用剧场门票」
       ⇒ 白花一张门票把同一幕看第二遍。

    ⇒ 契约改成：记账活到**进下一个剧场**为止（``_at_list`` 里清）。
    """

    def test_leaving_does_not_forget_the_episode(self) -> None:
        probe = machine(MoonlightState.EPISODE)
        probe._current_poster = "poster-x"
        probe.watched_current = True
        probe.claimed_current = True  # 已经领过 ⇒ 不落进 8 秒宽限
        action = probe.next_action(load("episode_claimed"))
        self.assertEqual(action.name, "leave-theater")
        self.assertTrue(
            probe.watched_current,
            "离开动作还没真的生效就清账；一旦被重放吞掉就会白烧门票",
        )
        # 再被问一次也仍然只许「返回」，绝不许回到「进行观览」
        self.assertEqual(probe.next_action(load("episode_claimed")).name, "leave-theater")
        self.assertEqual(probe.completed_cycles, 1, "同一个剧场只记一次完成")

    def test_entering_the_next_theater_clears_the_bookkeeping(self) -> None:
        probe = machine(MoonlightState.LIST)
        probe._current_poster = "poster-old"
        probe.watched_current = True
        probe.claimed_current = True
        action = probe.next_action(load("list_free"))
        self.assertEqual(action.name, "enter-theater")
        self.assertFalse(probe.watched_current, "换了一集才该重新记账")
        self.assertFalse(probe.claimed_current)


class RewardClaimTransitionTests(unittest.TestCase):
    """领取须由本轮提交、专属奖励弹窗和退出回执共同证明。"""

    def test_claim_reward_requires_the_owned_receipt(self) -> None:
        probe = machine(MoonlightState.EPISODE)
        action = probe.next_action(load("episode_reward"))
        self.assertEqual(action.name, "claim-reward")
        self.assertEqual(
            action.target_pages,
            (mt.state_label(MoonlightState.REWARD),),
            "橙点消失不能单独证明奖励已领取",
        )
        self.assertFalse(action.in_page_evidence)
        self.assertFalse(probe.claimed_current)

    def test_a_still_lit_dot_is_candidate_until_the_claim_is_sent(self) -> None:
        """实际提交前可重读候选；已经提交则不能再次领取。"""
        probe = machine(MoonlightState.EPISODE)
        first = probe.next_action(load("episode_reward"))
        second = probe.next_action(load("episode_reward"))
        self.assertEqual((first.name, second.name), ("claim-reward", "claim-reward"))
        probe._claim_sent_at = probe.clock()
        self.assertIsNone(probe.next_action(load("episode_reward")))
        self.assertFalse(probe.claimed_current)


class TransitionExitTests(unittest.TestCase):
    """每个点击动作的 ``target_pages`` 必须**写得下所有可能落点**。

    主循环的规则（``ModeRunnerBase.run``）：一个带 ``target_pages`` 的动作发出后，
    只要当前页不在目标里，那一帧的动作就会被**整个吞掉**（置 None），而且
    ``last_transition_action`` 不会清 —— 于是这条路线在目标出现之前**一个动作都发不出去**，
    最后报 ``等待动作[…]目标画面[…]超时``。实机表现就是「点了之后干等」。

    所以下面两件事必须同时成立：
    1. **来源页绝不能出现在目标里** —— 那会让「点了个寂寞」被当成「转场完成」；
    2. 所有可能落点都要列进去（这一条由下面的具体断言守着）。
    """

    #: 每个动作「至少」要认得出的落点。写窄了就是实机干等的根因。
    REQUIRED_EXITS = {
        "open-theater": {"剧场选择页"},
        "enter-theater": {"分集页", "购买门票弹窗", "使用剧场门票弹窗"},
        "watch-episode": {
            "观览指南弹窗",
            "使用剧场门票弹窗",
            "购买门票弹窗",
            "战斗中",
            "剧情页",
        },
        "confirm-guide": {"剧情页", "战斗中", "CLEAR 过场", "分集页"},
        "advance-clear": {"剧情页", "分集页", "战斗中"},
        "claim-reward": {mt.state_label(MoonlightState.REWARD)},
        "close-reward": {"分集页", "剧场选择页"},
        "leave-theater": {"剧场选择页"},
        "abandon-theater": {"剧场选择页"},
        "skip-finished-episode": {"剧场选择页"},
        "cancel-purchase": {"分集页", "剧场选择页"},
        "cancel-ticket": {"分集页", "剧场选择页"},
        "accept-ticket": {"观览指南弹窗", "剧情页", "战斗中"},
    }

    def _actions(self):
        """把每个动作在对应夹具上都造出来（一个动作可能有多条分支）。"""
        cases = (
            ("entry_side_story", None),
            ("list_free", None),
            ("list_no_free", None),
            ("episode_fresh", None),
            ("episode_reward", None),
            ("episode_done", None),
            ("guide", None),
            ("story", None),
            ("clear", None),
            ("purchase", None),
            ("ticket", None),
            ("reward_popup", None),
        )
        produced = {}
        for fixture, _ in cases:
            probe = machine()
            probe._current_poster = "poster-x"
            if fixture == "reward_popup":
                probe._claim_sent_at = probe.clock()
            action = probe.next_action(load(fixture))
            if action is not None:
                produced[action.name] = action
        # 分集页「看完就撤」那条分支要单独造：先看剧情、再回一张没有橙点的分集页。
        # ⚠️ 要走完「等橙点」的宽限期才会撤，所以这里得给可控时钟。
        clock = FakeClock()
        probe = machine(MoonlightState.STORY, clock=clock)
        probe._current_poster = "poster-x"
        probe.next_action(load("story"))            # 进剧情 ⇒ 记账
        probe.next_action(load("episode_claimed"))  # 回分集页第一帧：开始等
        clock.advance(REWARD_GRACE_SECONDS + 0.5)   # 等满
        action = probe.next_action(load("episode_claimed"))
        produced[action.name] = action
        # 「确认定位不到 ⇒ 取消」那条分支
        probe = machine(MoonlightState.USE_TICKET)
        probe.templates = _swap_template(probe.templates, "ticket_confirm")
        action = probe.next_action(load("ticket"))
        produced[action.name] = action
        # 「这个剧场要花门票 ⇒ 撤」那条分支（``must_leave`` 已在购买弹窗里置位）
        probe = machine(MoonlightState.EPISODE, clock=FakeClock())
        probe._current_poster = "poster-x"
        probe.must_leave = True
        action = probe.next_action(load("episode_claimed"))
        produced[action.name] = action
        return produced

    def test_every_click_action_declares_all_of_its_landing_pages(self) -> None:
        produced = self._actions()
        missing = set(self.REQUIRED_EXITS) - set(produced)
        self.assertFalse(missing, f"这些动作没造出来，护栏等于没写：{missing}")
        for name, required in self.REQUIRED_EXITS.items():
            action = produced[name]
            declared = set(action.target_pages)
            self.assertLessEqual(
                required,
                declared,
                f"动作 {name} 的出口写窄了，缺 {required - declared}："
                "目标不出现时主循环会把动作整个吞掉，实机表现为干等超时",
            )

    def test_no_action_treats_its_own_source_page_as_a_target(self) -> None:
        """来源页写进目标 = 「点了没反应」也会被判成转场完成（判据自我欺骗）。"""
        for name, action in self._actions().items():
            self.assertNotIn(
                action.source_page,
                action.target_pages,
                f"动作 {name} 把来源页当成了目标页",
            )

    def test_left_to_right_moves_are_in_page_evidence(self) -> None:
        """不换页的动作必须走 `in_page_evidence`，不能有 target_pages。

        「换一张海报」两个方向都算：判它成没成看的是**中间那张海报变没变**，
        不是「换了哪一页」—— 点哪张选哪张，选中的那一张留在同一页上。
        """
        episode = machine()
        episode._current_poster = "poster-x"
        episode._tickets_exhausted = True
        next_theater = episode.next_action(load("list_no_free"))
        # 往左归位那一格：从入口进来时 ``_sweep_left_done`` 是 False（见 ``_at_entry``）
        left_sweep = machine()
        left_sweep._sweep_left_done = False
        prev_theater = left_sweep.next_action(load("list_free"))
        story = machine(MoonlightState.STORY).next_action(load("story"))
        # 领奖单独需要专属回执，不属于同页的海报/字幕推进动作。
        claim = machine(MoonlightState.EPISODE).next_action(load("episode_reward"))
        for action in (next_theater, prev_theater, story):
            self.assertEqual(action.target_pages, (), f"{action.name} 不该有目标页")
            self.assertTrue(action.in_page_evidence, f"{action.name} 缺同页证据")
        self.assertEqual(claim.target_pages, (mt.state_label(MoonlightState.REWARD),))


class RewardClosedLoopTests(unittest.TestCase):
    """**奖励必须真的领到**（用户 2026-10-17：漏领就是没闭环，不许当可接受风险）。

    这里的四条都是「实机漏领」的直接对策：
    1. 橙点晚一两秒才亮 ⇒ 不能拿第一帧就下「没得领」的结论；
    2. 橙点是**脉动**的，模板分会掉到阈值下 ⇒ 判据必须有颜色兜底；
    3. 领完之后别再等（否则每个剧场白等 8 秒）；
    4. 颜色兜底不许被别的页面触发（敌人和背景就是橙色的）。
    """

    def test_a_late_orange_dot_is_still_claimed(self) -> None:
        """剧情刚回来时还没橙点，等一会儿亮了 ⇒ **一定要领**，不许已经撤了。"""
        clock = FakeClock()
        probe = machine(MoonlightState.STORY, clock=clock)
        probe._current_poster = "poster-x"
        probe.next_action(load("story"))  # 进剧情 ⇒ 记账

        # 第一帧：页面回来了、橙点还没亮 ⇒ 只能等，不能撤
        self.assertIsNone(probe.next_action(load("episode_claimed")))
        # 第二帧：橙点亮了（换一帧有橙点的画面）
        action = probe.next_action(load("episode_reward"))
        self.assertEqual(
            action.name,
            "claim-reward",
            "等到了却不领 = 这一集的奖励白看",
        )
        self.assertEqual(action.target_pages, (mt.state_label(MoonlightState.REWARD),))
        self.assertFalse(probe.claimed_current)

    def test_the_dot_is_seen_even_when_the_template_misses(self) -> None:
        """橙点脉动到模板认不出时，**颜色判据**要顶上（否则就是实机那次漏领）。"""
        probe = machine(MoonlightState.EPISODE)  # 没有橙点等着领的常态
        probe.watched_current = True
        probe.templates = _swap_template(probe.templates, "reward_dot")
        action = probe.next_action(load("episode_reward"))
        self.assertIsNotNone(action, "模板瞎了、颜色也没兜住 -> 这一集的奖励白看")
        self.assertEqual(action.name, "claim-reward")

    def test_the_orange_check_only_fires_on_the_claimable_frame(self) -> None:
        """颜色兜底的范围是那个 44×44 的小框 —— 放大到整个区域就会被橙色背景骗。"""
        probe = machine()
        for name in (
            "entry_side_story", "list_free", "list_no_free", "episode_fresh",
            "episode_claimed", "episode_bright", "guide", "story", "story_b",
            "story_dim", "clear", "reward_popup", "purchase", "ticket",
        ):
            self.assertLess(
                probe._orange_pixels(load(name)),
                REWARD_DOT_MIN_ORANGE_PIXELS,
                f"{name} 上不该有橙点像素",
            )
        self.assertGreaterEqual(
            probe._orange_pixels(load("episode_reward")),
            REWARD_DOT_MIN_ORANGE_PIXELS,
            "可领帧必须过",
        )

    def test_the_grace_is_skipped_once_the_reward_is_claimed(self) -> None:
        """领完之后别再无谓地等 8 秒。"""
        clock = FakeClock()
        probe = machine(MoonlightState.EPISODE, clock=clock)
        probe.watched_current = True
        probe.claimed_current = True
        action = probe.next_action(load("episode_claimed"))
        self.assertEqual(action.name, "leave-theater", "领过了就该直接撤")

    def test_the_bright_episode_page_still_locates_the_back_arrow(self) -> None:
        """2026-10-24 15:10 事故（``episode_bright``）：亮蓝天底图上的分集页。

        ``watch_button`` 0.9996 证明它就是分集页，但旧 ``back_button`` 模板是
        110×70 的**深黑背景**、箭头只占左下角一小块 ⇒ 0.6046 ⇒ ``_required`` 抛
        ``UnrecognizedScreen`` ⇒ ``timeout_episode``（退出码 1）。
        重裁成 47×57（只含完整箭头）+ 白掩膜后 1.0000。

        ⚠️ 第二条断言同样重要：``point=back.center`` ⇒ **模板中心就是点击坐标**。
        旧模板的中心落在箭头右上方约 40px（「月光剧场」标题上），只是碰巧也能返回。
        """
        clock = FakeClock()
        probe = machine(MoonlightState.EPISODE, clock=clock)
        probe.watched_current = True
        probe.claimed_current = True
        action = probe.next_action(load("episode_bright"))
        self.assertIsNotNone(
            action, "认得出分集页却定位不到返回键 -> timeout_episode"
        )
        self.assertEqual(action.name, "leave-theater")
        x, y = action.point
        self.assertLess(x, 100, f"点击点偏到右边了：{action.point}")
        self.assertLess(y, 130, f"点击点偏到下面了：{action.point}")

    def test_the_waiting_frames_issue_no_action_at_all(self) -> None:
        """宽限期内**不许点任何东西**（尤其不许点「进行观览」，那会花钱）。"""
        clock = FakeClock()
        probe = machine(MoonlightState.EPISODE, clock=clock)
        probe.watched_current = True
        for _ in range(5):
            self.assertIsNone(probe.next_action(load("episode_claimed")))
            clock.advance(1.0)


class BattleRecognitionTests(unittest.TestCase):
    def test_real_battle_frame_is_recognized_by_the_shared_check(self) -> None:
        frame = load("battle")
        self.assertTrue(mt.battle_scene_visible(frame))
        probe = machine()
        self.assertIs(probe.observe_page(frame), MoonlightState.BATTLE)
        self.assertTrue(probe.observe_battle(frame, None).battle_visible)

    def test_failed_shared_check_does_not_enter_battle_watch(self) -> None:
        probe = machine()
        frame = load("battle")
        with mock.patch.object(mt, "battle_scene_visible", return_value=False):
            self.assertIsNone(probe.observe_page(frame))
            observation = probe.observe_battle(frame, None)
            self.assertFalse(observation.battle_visible)
            self.assertIsNone(observation.auto_point)

    def test_known_story_page_takes_precedence(self) -> None:
        probe = machine()
        with mock.patch.object(mt, "battle_scene_visible", return_value=True):
            self.assertIs(probe.observe_page(load("story")), MoonlightState.STORY)

    def test_nonbattle_fixtures_do_not_enter_battle_watch(self) -> None:
        for name in (
            "entry_side_story", "list_free", "list_no_free", "episode_fresh",
            "episode_reward", "episode_claimed", "episode_bright", "guide",
            "story", "story_b", "story_dim", "clear", "reward_popup",
            "purchase", "ticket",
        ):
            with self.subTest(frame=name):
                self.assertIsNot(machine().observe_page(load(name)), MoonlightState.BATTLE)


class PurchaseSafetyTests(unittest.TestCase):
    def test_purchase_popup_only_ever_cancels(self) -> None:
        """出现购买门票弹窗时，动作必须是「取消」，而且点不在「购买」上。"""
        probe = machine()
        action = probe.next_action(load("purchase"))
        self.assertEqual(probe.state, MoonlightState.PURCHASE)
        self.assertEqual(action.name, "cancel-purchase")
        self.assertLess(action.point[0], 900, "取消按钮在左侧，绝不能落到购买上")
        # 从选择页「入场」弹出来时，取消之后回的是**选择页**，不是分集页
        self.assertLessEqual({"分集页", "剧场选择页"}, set(action.target_pages))

    def test_claim_reward_never_targets_the_watch_button(self) -> None:
        """领奖点必须落在下载图标上，而不是压在旁边的「进行观览」。"""
        probe = machine(MoonlightState.EPISODE)
        action = probe.next_action(load("episode_reward"))
        self.assertEqual(action.name, "claim-reward")
        # 「进行观览」按钮约在 y998..1073；领奖图标在它左边、更靠上。
        self.assertLess(action.point[1], 948, "领奖点不能落到「进行观览」那一行")
        self.assertEqual(action.target_pages, (mt.state_label(MoonlightState.REWARD),))
        self.assertFalse(action.in_page_evidence)


class RewardPopupTests(unittest.TestCase):
    def test_reward_popup_closes_and_returns_to_the_episode(self) -> None:
        probe = machine(MoonlightState.REWARD)
        self.assertIsNone(probe.next_action(load("reward_popup")))
        probe._claim_sent_at = probe.clock()
        action = probe.next_action(load("reward_popup"))
        self.assertEqual(action.name, "close-reward")
        self.assertIn("分集页", action.target_pages)


class PurchaseFallbackTests(unittest.TestCase):
    """购买弹窗之后**不能**再回到「入场 → 又点进行观览」的循环。

    这是真机上会遇到的一条：进程跑到一半退出（或这一集的免费额度早就在上一次
    跑掉了），重来时列表上的 Free 角标还在 ⇒ 入场 ⇒ 点「进行观览」⇒ 弹购买。
    如果取消之后只是退回去重新判，就会「取消 → 又入场 → 又弹购买」死循环；
    而点「进行观览」这一步是**会真花钱**的，所以这条必须钉死。
    """

    def test_the_theater_is_abandoned_and_never_entered_again(self) -> None:
        probe = machine(MoonlightState.LIST)
        self.assertEqual(probe.next_action(load("list_free")).name, "enter-theater")

        cancel = probe.next_action(load("purchase"))
        self.assertEqual(cancel.name, "cancel-purchase")
        self.assertTrue(probe.must_leave)

        leave = probe.next_action(load("episode_fresh"))
        self.assertEqual(leave.name, "abandon-theater", "取消之后绝不能再点进行观览")
        self.assertEqual(leave.target_pages, ("剧场选择页",))
        self.assertEqual(probe.completed_cycles, 0, "没看完的一幕不算完成")
        self.assertFalse(probe.must_leave)

        # 退回列表：这张海报的 Free 角标**还在**，但已经处理过 ⇒ 只许往右。
        again = probe.next_action(load("list_free"))
        self.assertTrue(again.name.startswith("next-theater"), again.name)
        # 右边再点一下画面没变 ⇒ 最右端 ⇒ 收工。
        with self.assertRaises(MoonlightCleared):
            probe.next_action(load("list_free"))

    def test_a_watched_theater_is_not_entered_again_either(self) -> None:
        """看完一幕、领完奖退回列表 ⇒ 同一个剧场不再入场（用户口径：一幕一剧场）。"""
        clock = FakeClock()
        probe = machine(MoonlightState.LIST, clock=clock)
        probe.next_action(load("list_free"))
        probe.watched_current = True
        probe.completed_cycles = 0
        self.assertIsNone(probe.next_action(load("episode_claimed")))  # 等橙点的宽限期
        clock.advance(REWARD_GRACE_SECONDS + 0.5)
        self.assertEqual(probe.next_action(load("episode_claimed")).name, "leave-theater")
        self.assertEqual(probe.completed_cycles, 1)
        again = probe.next_action(load("list_free"))
        self.assertTrue(again.name.startswith("next-theater"), again.name)


class BattleTests(unittest.TestCase):
    def test_battle_hands_control_to_the_supervisor(self) -> None:
        probe = machine()
        self.assertIs(probe.observe_page(load("battle")), MoonlightState.BATTLE)
        self.assertIsNone(probe.next_action(load("battle")))

    def test_battle_observation_marks_the_battle_and_the_result(self) -> None:
        probe = machine()
        battle = load("battle")
        observed = probe.observe_battle(battle, None)
        self.assertTrue(observed.battle_visible)
        self.assertFalse(observed.result_visible)
        episode = load("episode_fresh")
        self.assertTrue(probe.observe_battle(episode, None).result_visible)


class FakeRuntime:
    """按顺序吐真夹具帧的假 Runtime。

    ⚠️ 每抓一帧走 10 秒：主循环对「同名动作」有一条重试窗口，而战斗监督那边
    `no_activity_seconds=180` / `absolute_seconds=900` 的看门狗是按 ``now()`` 走的
    —— 步子太小会走不到结算、步子太大又会撞超时，10 秒/帧是两头都安全的值。
    """

    diagnostic_dir = None
    dry_run = False

    def __init__(self, frames: Iterable[np.ndarray], step: float = 10.0) -> None:
        self._frames = iter(frames)
        self._last_frame: np.ndarray | None = None
        self._step = step
        self.now_value = 0.0
        self.clicks: list[tuple[tuple[int, int], str]] = []
        self.messages: list[str] = []

    def now(self) -> float:
        return self.now_value

    def capture(self) -> np.ndarray:
        self._last_frame = next(self._frames, self._last_frame)
        self.now_value += self._step
        if self._last_frame is None:
            raise IndexError("replay has no frames")
        return self._last_frame

    def capture_unguarded(self) -> np.ndarray:
        return self.capture()

    def last_frame(self) -> np.ndarray | None:
        return self._last_frame

    def click(self, point, name) -> None:
        assert is_content_point(point)
        self.clicks.append((point, name))

    def log(self, message: str) -> None:
        self.messages.append(message)

    def save_diagnostic(self, label, screen):
        from pathlib import Path as _Path

        return _Path(label)


def _script(*fixtures, repeat: int = 2) -> Iterator[np.ndarray]:
    """每一帧重复 ``repeat`` 次：主循环要**两帧稳定**才肯发动作。

    某一项写成 ``("list_free", 3)`` 就是「这条帧给 3 倍时长」。从入口进剧场选择页
    要先做一次「往左归位」（推一次左边 + 判一次到最左，共吃两帧），测试桩里
    「点左边」不会真的换海报，所以归位只花这么点时间 —— 需要额外帧时就靠这个写法，
    不必把同一张图抄两遍。
    """
    steps = (item if isinstance(item, tuple) else (item, 1) for item in fixtures)
    return iter_named_frames(load, ((name, repeat * times) for name, times in steps))


def test_replay_decodes_only_the_frame_it_needs_and_repeats_the_last():
    first = np.zeros((2, 2, 3), dtype=np.uint8)
    last = np.ones_like(first)
    with mock.patch(f"{__name__}.load", side_effect=[first, last]) as decode:
        runtime = FakeRuntime(_script("first", ("last", 2)), step=3.0)
        decode.assert_not_called()

        assert runtime.capture() is first
        assert runtime.capture() is first
        decode.assert_called_once_with("first")
        assert [runtime.capture() is last for _ in range(5)] == [True] * 5
        assert runtime.now() == 21.0
        assert decode.call_args_list == [mock.call("first"), mock.call("last")]


def _runner(
    runtime: FakeRuntime, *, tickets_exhausted: bool = False
) -> MoonlightRunner:
    runner = MoonlightRunner(
        MoonlightStateMachine(machine().templates, initial_state=MoonlightState.ENTRY),
        runtime,
        sleep=lambda _: None,
        poll_seconds=0.0,
    )
    if tickets_exhausted:
        # 「券已经确认用光」是运行期从「购买门票弹窗」学到的事实，测试里直接预置 ——
        # 只想验「免费流程/往右扫」那些用例不必每次都先演一遍探券。
        runner.machine._tickets_exhausted = True
    return runner


def test_runner_walks_a_whole_theater_and_stops_at_the_right_edge():
    """真主循环跑完一整幕，一路往右，最后按「海报没换」收工。

    ⚠️ 只调 ``next_action`` 测不出「判据没接上主循环」这类事故（骑士团捐赠
    2026-09-25 连出两次，都发生在状态机与主循环**之间**）。这里额外守住三件事：
    战斗能交出去又接得回来、「进行观览」只点一次、购买弹窗一次都没出现。
    """
    runtime = FakeRuntime(
        _script(
            "entry_side_story",
            ("list_free", 2),   # 归位吃 2 帧
            "episode_fresh",
            "guide",
            "story",
            "story_b",
            "battle",
            # 战斗监督会吃掉「战斗」剩下的帧 + 两帧「剧情页」来确认结算，
            # 所以这里多留一帧剧情：跑完回来还得能接着点字幕。
            "story",
            "story",
            # 战斗打完（或剧情走完）→ CLEAR 过场。**它不会自己消失**：不发动作就会
            # 在这里干等到 ``_TIMEOUT_SECONDS[CLEAR]``（2026-10-17 真机就是这样死的）。
            "clear",
            "episode_reward",
            "reward_popup",
            ("episode_claimed", 2),  # verify the dismissal, then leave the same visible episode
            "list_no_free",
            # 往右点一下，画面一点没变 ⇒ 右边没有海报了 ⇒ 收工（结论要连续两帧）
            "list_no_free",
            "list_no_free",
            "list_no_free",
        ), step=4.0,
    )

    completed = _runner(runtime, tickets_exhausted=True).run(max_cycles=None)

    names = [name.split("#", 1)[0] for _, name in runtime.clicks]
    assert completed == 1
    assert names == [
        "open-theater",
        # 进列表页先归位：测试桩里「点左边」不会真的换海报 ⇒ 推一次就判到最左
        "prev-theater",
        "enter-theater",
        "watch-episode",
        "confirm-guide",
        "advance-story",
        "advance-story",
        "advance-story",   # 战斗打完回到剧情页，接着点字幕
        "advance-clear",   # CLEAR 过场点一下就过（干等的那版会死在这里）
        "claim-reward",
        "close-reward",
        "leave-theater",
        "next-theater",
    ]
    assert "cancel-purchase" not in names
    assert any("本轮巡检结束" in message for message in runtime.messages)


def test_runner_never_watches_the_same_episode_twice():
    """第二次实机卡死的那个形态：剧情走完回分集页、**没有橙点**。

    旧逻辑在这里判「没看过」⇒ 再点「进行观览」⇒ 白看第二遍、把免费额度烧光
    ⇒ 第三次弹出「使用剧场门票」⇒ 连点 4 次卡死（14:47~14:50 那次）。
    修好之后：这一幕只点**一次**观览，走完直接返回。
    """
    runtime = FakeRuntime(
        _script(
            "entry_side_story",
            "list_free",
            "episode_fresh",
            "guide",
            "story",
            "story_b",
            # 剧情走完回到分集页，橙点没亮。⚠️ 要给**三帧**：回来的第一帧是
            # 「开始等橙点」（不发动作），等满 REWARD_GRACE_SECONDS 之后才允许撤。
            "episode_claimed",
            "episode_claimed",
            "list_no_free",
            "list_no_free",
            "list_no_free",
            "list_no_free",
        )
    )

    completed = _runner(runtime, tickets_exhausted=True).run(max_cycles=None)

    names = [name.split("#", 1)[0] for _, name in runtime.clicks]
    assert names.count("watch-episode") == 1, names
    assert names.count("advance-story") == 2, names
    assert "leave-theater" in names, names
    assert "accept-ticket" not in names
    assert "cancel-ticket" not in names
    assert completed == 1


def test_runner_spends_the_ticket_when_the_free_quota_is_gone():
    """免费额度用光 ⇒ 弹「使用剧场门票」⇒ 按用户拍板点确认花掉，继续观览。"""
    runtime = FakeRuntime(
        _script(
            "entry_side_story",
            "list_free",
            "episode_fresh",
            "ticket",            # 点进行观览之后弹出的是花券确认，不是观览指南
            "guide",
            "story",
            "episode_reward",
            "reward_popup",
            ("episode_claimed", 2),  # receipt is completed before the leave action
            "list_no_free",
            "list_no_free",
            "list_no_free",
            "list_no_free",
        ), step=4.0,
    )

    completed = _runner(runtime, tickets_exhausted=True).run(max_cycles=None)

    names = [name.split("#", 1)[0] for _, name in runtime.clicks]
    assert "accept-ticket" in names, names
    assert names.index("accept-ticket") > names.index("watch-episode")
    assert "cancel-ticket" not in names
    assert "claim-reward" in names
    assert completed == 1


def test_cancelling_a_popup_opened_from_the_list_goes_back_to_the_list():
    """「入场」也会弹购买门票；取消之后回的是**剧场选择页**，不是分集页。

    这是落点写窄最阴的一种：`cancel-purchase` 原来只写了「分集页」，于是取消之后
    主循环认为目标一直没来，把之后每一帧的动作全吞掉 ⇒ 干等 45 秒报
    `等待动作[cancel-purchase]目标画面[分集页]超时`。**真机上看起来就是点了没反应。**
    """
    runtime = FakeRuntime(
        _script(
            "entry_side_story",
            ("list_free", 2),   # 归位吃 2 帧
            "purchase",   # 点「入场」弹出了花金币的购买确认
            "list_free",  # 取消 ⇒ 回到选择页（同一个剧场，已进跳过集）
            "list_no_free",  # 往右换一个
            "list_no_free",
            "list_no_free",
        )
    )

    completed = _runner(runtime, tickets_exhausted=True).run(max_cycles=None)

    names = [name.split("#", 1)[0] for _, name in runtime.clicks]
    # ⚠️ **必须是四步**。只断言前三个「取消」是抓不到这个坑的（实测两种写法都能过）：
    # 落点写窄时，取消之后那一帧的动作被吞掉，路线会**提前**得出「本周已结束」——
    # 少掉的正是这一下 `next-theater`（换下个剧场），也就是后面那些剧场的奖励。
    assert names == [
        "open-theater",
        "prev-theater",   # 进列表页先归位（测试桩里一次点击就判到最左）
        "enter-theater",
        "cancel-purchase",
        "next-theater",
    ], names
    assert "watch-episode" not in names, "取消之后必须换剧场，不许再点观览"
    assert completed == 0, "这一幕根本没看成，不许记成完成一幕"


def test_cancelling_the_ticket_dialog_from_the_list_goes_back_to_the_list():
    """同一个坑的「花券」版：`cancel-ticket` 也要认得出「回到选择页」。

    确认按钮定位不到时才会走取消（否则按用户拍板就花掉了），所以这里把
    ``ticket_confirm`` 换成噪声 —— 正好也是「券用光了按钮变灰」那种真机形态。
    """
    runtime = FakeRuntime(
        _script(
            "entry_side_story",
            ("list_free", 2),   # 归位吃 2 帧
            "ticket",     # 点「入场」弹出了花券确认
            "list_no_free",
            "list_no_free",
            "list_no_free",
        )
    )

    probe = machine()
    probe.templates = _swap_template(probe.templates, "ticket_confirm")
    # 券已确认用光（这条测的是「取消之后能不能回列表」，不是探券流程）
    probe._tickets_exhausted = True
    runner = MoonlightRunner(
        probe, runtime, sleep=lambda _: None, poll_seconds=0.0
    )
    completed = runner.run(max_cycles=None)

    names = [name.split("#", 1)[0] for _, name in runtime.clicks]
    # 同 `cancel-purchase`：少掉末尾的 `next-theater` 就说明取消之后被吞了一帧
    assert names == [
        "open-theater",
        "prev-theater",   # 进列表页先归位（测试桩里一次点击就判到最左）
        "enter-theater",
        "cancel-ticket",
        "next-theater",
    ], names
    assert "accept-ticket" not in names
    assert completed == 0


def test_clear_retry_window_is_short_but_not_a_wild_tap():
    """CLEAR 的同名重试窗口：2.5 秒。

    默认 45 秒太晚（CLEAR 会一直挂着，等 45 秒才补第二下）；0.5 秒太急
    （过场动画还没走完就点满 4 下，反而被当成「点不动」判死）。
    """
    runner = MoonlightRunner(
        MoonlightStateMachine(machine().templates),
        FakeRuntime([]),
        sleep=lambda _: None,
        poll_seconds=0.5,
    )
    assert runner._action_retry_seconds("advance-clear") == 2.5
    assert runner._action_retry_seconds("open-theater") == 45
    assert runner._action_retry_seconds("advance-story#0a1b2c") == 0.5


def test_runner_probes_a_theater_without_free_and_gives_up_when_there_is_no_ticket():
    """入口没有绿 F 也照进去；没免费的剧场进去探一次券，没券就记住、往右、收工。

    老行为是「入口没有 F ⇒ 一个点击都不发、直接收工」。2026-11-06 改口径之后，
    入口的 F 只说明免费额度没了，唯一的分流点在剧场选择页：
    ① 有 Free 打免费；② 没 Free 也入场**探一次券**；③ 弹出 500,000 金币的购买框
    ⇒ 只点取消，并记住「券没了」，之后没有免费的剧场直接跳过（否则每个剧场弹一次）。
    """
    runtime = FakeRuntime(
        _script(
            "entry_side_story",
            ("list_no_free", 2),   # 归位 2 帧 + 探券入场
            "episode_fresh",       # 探券入场后落在分集页
            "purchase",            # 点「进行观览」弹出的是 500,000 金币的购买框
            ("list_no_free", 2),   # 取消回列表 ⇒ 券已确认用光 ⇒ 直接往右 ⇒ 到最右收工
        )
    )
    runner = _runner(runtime)
    runner.machine.templates = _without_free_badge(runner.machine.templates)

    completed = runner.run(max_cycles=None)

    names = [name.split("#", 1)[0] for _, name in runtime.clicks]
    assert completed == 0, "这一幕根本没看成，不许记成完成"
    assert names == [
        "open-theater",
        "prev-theater",     # 进列表页先把选中项推到最左
        "enter-theater",    # 没有 Free ⇒ 也入场，看看有没有门票
        "watch-episode",    # 分集页点观览，出口是购买弹窗
        "cancel-purchase",  # 只点取消，永不花金币
        "next-theater",     # 券已确认用光 ⇒ 后面没有免费的剧场直接跳过
    ], names
    assert "accept-ticket" not in names
    assert "claim-reward" not in names


def _swap_template(templates, field: str):
    """把某一枚模板换成随机噪声，用来模拟「这一帧认不出这个锚点」。

    ⚠️ 不能换成全 0 / 纯色：常值模板方差为 0，``TM_CCOEFF_NORMED`` 会退化成
    除以 0 的分支，分数反而接近 1（2026-10-17 第一次写这条测试就踩了）。
    """
    noise = np.random.default_rng(20261017).integers(
        0, 256, getattr(templates, field).shape, dtype=np.uint8
    )
    return type(templates)(
        **{
            **{
                name: getattr(templates, name)
                for name in templates.__dataclass_fields__
                if name != "evidence"
            },
            field: noise,
            "evidence": templates.evidence,
        }
    )


def _without_free_badge(templates):
    """把入口角标换成随机噪声（常值模板方差为 0，相关系数会退化成接近 1）。"""
    return _swap_template(templates, "entry_free")


class CloseOutStoryTests(unittest.TestCase):
    """收尾前「把剧情推完」—— 剧情页不吃 ESC，不推完就回不了大厅。

    2026-10-24 三次实跑全都栽在这儿：剧情页右上角**没有「跳过」**（观览指南原话
    「月光剧场的故事情无法跳过」），而收尾只会按 ESC ⇒ 连按两次无效 ⇒ 报
    ``return_home_v2_esc_no_effect``。
    """

    @staticmethod
    def _runner_at(state: MoonlightState, runtime: FakeRuntime) -> MoonlightRunner:
        return MoonlightRunner(
            MoonlightStateMachine(machine().templates, initial_state=state),
            runtime,
            sleep=lambda _seconds: None,
            poll_seconds=0.0,
        )

    def test_it_clicks_the_story_until_the_page_stops_being_story(self) -> None:
        runtime = FakeRuntime([load("story"), load("story_b"), load("episode_fresh")])
        self._runner_at(MoonlightState.STORY, runtime)._close_out()

        names = [name for _point, name in runtime.clicks]
        self.assertEqual(len(names), 2, f"离开剧情页就该停，实际点了 {names}")
        self.assertTrue(
            all(name.startswith("advance-story") for name in names),
            f"收尾阶段只许点字幕：{names}",
        )

    def test_it_never_touches_the_screen_when_not_on_the_story_page(self) -> None:
        """正常跑完（停在分集页）时不该多任何一次点击。"""
        runtime = FakeRuntime([load("episode_fresh")])
        self._runner_at(MoonlightState.EPISODE, runtime)._close_out()
        self.assertEqual(runtime.clicks, [])



# ---- PC 分集页（2026-11-04 23:59 真机整链卡死）--------------------------------

PC_FIXTURES = FIXTURES.parent / "epic7_moonlight_theater_pc"


def pc_load(name: str) -> np.ndarray:
    import cv2

    path = PC_FIXTURES / f"{name}.png"
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise FileNotFoundError(path)
    frame = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    require_render_frame(frame)
    return frame


def pc_machine(state: MoonlightState = MoonlightState.ENTRY) -> MoonlightStateMachine:
    """历史 PC 原帧对应的识别画像；仍使用共享模板。"""
    return MoonlightStateMachine(
        build_moonlight_templates(TemplateDir(TEMPLATES, "pc")),
        initial_state=state,
    )


def test_theater_entry_uses_the_same_card_center_on_both_visual_profiles():
    """同一张历史 PC 原图回放两种识别配置，国服仍只读原尺寸。"""
    from auto_game_unified.core.matcher import configure_overseas_text
    from auto_game_unified.core.vision_session import vision_execution

    frame = pc_load("side_story_page_pc_20261104_072717")
    with vision_execution("emulator"):
        assert machine()._locate(frame, "entry_card") is None
    for backend in ("pc", "emulator"):
        with vision_execution(backend):
            configure_overseas_text(backend == "emulator")
            probe = pc_machine() if backend == "pc" else machine()
            assert probe.observe_page(frame) is MoonlightState.ENTRY
            action = probe.next_action(frame)
            assert action.name == "open-theater"
            assert action.point == (1736, 450)


def shared_pc_machine(monkeypatch) -> MoonlightStateMachine:
    root = resolve_template_dir(TEMPLATES, "pc")
    return MoonlightStateMachine(root)


def test_shared_pc_episode_uses_the_visible_watch_button(monkeypatch):
    probe = shared_pc_machine(monkeypatch)
    cases = (
        ("episode_list_pc_20261104", (1210, 987)),
        ("episode_page_pc_20261105", (1255, 987)),
        ("episode_page_pc_20261106", (1262, 998)),
    )
    for fixture, (x, y) in cases:
        frame = pc_load(fixture)
        assert probe.observe_page(frame) is MoonlightState.EPISODE, fixture
        action = probe.next_action(frame)
        assert action is not None and action.name == "watch-episode", fixture
        assert abs(action.point[0] - x) <= 10 and abs(action.point[1] - y) <= 10, fixture


def test_shared_pc_cannot_watch_a_covered_episode(monkeypatch):
    probe = shared_pc_machine(monkeypatch)
    frame = pc_load("use_ticket_pc_20261106").copy()
    # 遮住弹窗标题，保留底层仍能读出的「进行观览」和被遮挡的返回箭头。
    frame[133:273, 770:1150] = 0

    assert probe.observe_page(frame) is not MoonlightState.EPISODE
    assert probe.next_action(frame) is None


def test_shared_pc_confirms_only_an_identified_ticket_use_dialog(monkeypatch):
    probe = shared_pc_machine(monkeypatch)
    gold_purchase = load("purchase")
    ticket = pc_load("use_ticket_pc_20261106")

    assert probe.observe_page(gold_purchase) is MoonlightState.PURCHASE
    cancel_purchase = probe.next_action(gold_purchase)
    assert cancel_purchase is not None and cancel_purchase.name == "cancel-purchase"
    assert cancel_purchase.point[0] < 940

    probe = shared_pc_machine(monkeypatch)
    assert probe.observe_page(ticket) is MoonlightState.USE_TICKET
    use = probe.next_action(ticket)
    assert use is not None and use.name == "accept-ticket"
    assert abs(use.point[0] - 1108) <= 10 and abs(use.point[1] - 787) <= 10
    assert probe.observe_page(pc_load("story_dark_pc_20261106")) is MoonlightState.STORY

    probe.must_leave = True
    cancel_ticket = probe.next_action(ticket)
    assert cancel_ticket is not None and cancel_ticket.name == "cancel-ticket"
    assert cancel_ticket.point[0] < 940


def test_shared_pc_refuses_a_gray_ticket_confirm_button(monkeypatch):
    import cv2

    probe = shared_pc_machine(monkeypatch)
    frame = pc_load("use_ticket_pc_20261106").copy()
    x, y, width, height = probe.templates.evidence.atom("ticket_confirm").region
    button = frame[y:y + height, x:x + width]
    button[:] = cv2.cvtColor(cv2.cvtColor(button, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
    assert probe.observe_page(frame) is MoonlightState.USE_TICKET

    action = probe.next_action(frame)

    assert action is not None and action.name == "cancel-ticket"
    assert action.point[0] < 940


def test_shared_pc_waits_for_ticket_receipt_without_resubmitting(monkeypatch):
    from auto_game_unified.core.runtime import PurchaseReceiptUnclear

    runtime = FakeRuntime([pc_load("use_ticket_pc_20261106")], step=10.0)
    runner = MoonlightRunner(
        shared_pc_machine(monkeypatch), runtime, sleep=lambda _: None, poll_seconds=0,
    )

    with pytest.raises(PurchaseReceiptUnclear, match="门票"):
        runner.run()

    assert [name for _, name in runtime.clicks] == ["accept-ticket"]


@pytest.mark.parametrize("backend", ("emulator", "pc"))
def test_ticket_submission_does_not_cancel_when_confirm_button_turns_gray(backend):
    import cv2

    from auto_game_unified.core.runtime import PurchaseReceiptUnclear

    ticket = load("ticket") if backend == "emulator" else pc_load("use_ticket_pc_20261106")
    disabled = cv2.cvtColor(cv2.cvtColor(ticket, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
    probe = MoonlightStateMachine(resolve_template_dir(TEMPLATES, backend))
    action = probe.next_action(disabled)
    assert action is not None and action.name == "cancel-ticket"
    probe = MoonlightStateMachine(resolve_template_dir(TEMPLATES, backend))
    runtime = FakeRuntime([ticket, ticket, disabled], step=1.0)
    runner = MoonlightRunner(probe, runtime, sleep=lambda _: None, poll_seconds=0)

    with pytest.raises(PurchaseReceiptUnclear, match="门票"):
        runner.run()

    assert [name for _, name in runtime.clicks] == ["accept-ticket"]


def test_shared_pc_runner_releases_ticket_guard_when_story_lands(monkeypatch):
    ticket = pc_load("use_ticket_pc_20261106")
    story = pc_load("story_hud_pc_20261106")
    # 先回放 PC 用票及进入剧情，再用现有领奖样本覆盖原收尾链路。
    def frames():
        yield ticket
        yield ticket
        yield story
        yield story
        yield from _script("episode_reward", "reward_popup", "episode_claimed")

    runtime = FakeRuntime(frames(), step=4.0)
    runner = MoonlightRunner(
        shared_pc_machine(monkeypatch), runtime, sleep=lambda _: None, poll_seconds=0,
    )

    assert runner.run(max_cycles=1) == 1
    assert [name for _, name in runtime.clicks].count("accept-ticket") == 1
    assert any(name.startswith("advance-story") for _, name in runtime.clicks)


@pytest.mark.parametrize("backend", ("emulator", "pc"))
def test_ticket_button_turning_gray_does_not_mark_tickets_exhausted_before_receipt(backend):
    import cv2

    if backend == "pc":
        ticket, story = pc_load("use_ticket_pc_20261106"), pc_load("story_hud_pc_20261106")
    else:
        ticket, story = load("ticket"), load("story")
    disabled = cv2.cvtColor(cv2.cvtColor(ticket, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)

    def frames():
        yield from (ticket, ticket, disabled, disabled, story, story)
        yield from _script("episode_reward", "reward_popup", "episode_claimed")

    probe = MoonlightStateMachine(resolve_template_dir(TEMPLATES, backend))
    runtime = FakeRuntime(frames(), step=1.0)
    runner = MoonlightRunner(probe, runtime, sleep=lambda _: None, poll_seconds=0)

    assert runner.run(max_cycles=1) == 1
    assert [name for _, name in runtime.clicks].count("accept-ticket") == 1
    assert "cancel-ticket" not in [name for _, name in runtime.clicks]
    assert not probe._tickets_exhausted





# ---- PC 分集页左上返回箭头（2026-11-05 00:35 真机 timeout_episode）------------




if __name__ == "__main__":
    unittest.main()


class PcStoryDarkFrameTests(unittest.TestCase):
    """剧情页的**黑屏 / 淡入帧**：整屏黑 + 一句字幕，连 ▼ 都还没出来。

    2026-11-06 23:36 真机：花券确认（`accept-ticket`）之后落的就是这一帧
    （诊断图里只有「菲奥雷托 / 为了不从大姐手上得到爵位。」+ 右上角四颗灰图标）。
    `moonlight.story` 的判据是 ``story_continue``（▼），而字幕还在逐字打、▼ 根本没出来
    ⇒ `observe_page` 返回 None ⇒ `accept-ticket` 的转场 60 秒不成立 ⇒ 整条路线 ✗。

    兜底判据是**两个互相独立的统计量**：整屏暗 ≥ 90% **且** 底部字幕条白字 ≥ 1%。
    实测这一帧 99.4% / 1.33%；观览指南 94.3% / 0.13%、使用门票 95.1% / 0.52%、
    购买门票 86.0% / 0.91%、分集页 46.8% / 7.12% —— 只有它两条同时满足。

    ⚠️ 这条判据是**纯统计量、两端都生效**（模拟器上遇到同一帧也一样），
    因为它修的是「谁都会遇到的剧情黑屏帧」，不是平台差异。
    """

    def test_a_black_story_frame_without_arrow_still_advances(self) -> None:
        page = pc_machine().observe_page(pc_load("story_dark_pc_20261106"))
        action = pc_machine().next_action(pc_load("story_dark_pc_20261106"))

        self.assertIs(MoonlightState.STORY, page)
        self.assertIsNotNone(action)
        self.assertTrue(action.name.startswith("advance-story"), action.name)
        # 没有 ▼ 也知道点哪儿：固定推进点在分集页是空白、在剧情页落在字幕框内
        self.assertEqual((760, 948), action.point)

    def test_a_story_frame_without_arrow_still_reads_via_the_hud(self) -> None:
        """字幕打完了、▼ 正好闪没的那一帧：靠右上角「记录」图标认出来。

        2026-11-06 23:57 真机：字幕完整显示（「我也知道自己没有胜算。从小到大，
        每次对练我都输给了哥哥。」）、右上角四颗图标都在，但**底部没有 ▼**。
        只认 ▼ 就会判成 None ⇒ 一帧动作都不发 ⇒ 180 秒绝对超时。

        实测这一帧：``story_hud`` **0.9979**、``story_continue`` **0.0**（完全没有）。
        hud 的正例地板 0.9859、反例天花板 0.6343，间隔 0.35，比 ▼ 那条厚得多。
        """
        frame = pc_load("story_hud_pc_20261106")

        page = pc_machine().observe_page(frame)
        action = pc_machine().next_action(frame)

        self.assertIs(MoonlightState.STORY, page)
        self.assertIsNotNone(action)
        self.assertTrue(action.name.startswith("advance-story"), action.name)
        self.assertEqual((760, 948), action.point)

    def test_the_hud_anchor_does_not_leak_onto_other_pages(self) -> None:
        """排他：战斗 / CLEAR / 分集页 / 四类弹窗 / 列表页，都不许被 hud 认成剧情页。"""
        probe = machine()
        for name in (
            "battle",
            "clear",
            "episode_fresh",
            "episode_reward",
            "guide",
            "purchase",
            "ticket",
            "reward_popup",
            "list_free",
        ):
            self.assertIsNot(MoonlightState.STORY, probe.observe_page(load(name)), name)

    def test_the_dark_frame_rule_does_not_swallow_other_pages(self) -> None:
        """排他：四类弹窗 + 分集页 + 剧场列表，一个都不许被「黑屏剧情」收走。

        这四类弹窗在 ``_PAGES`` 里本来就排在 story 前面；这里钉的是「即使它们
        进到兜底那一步，两个统计量也不该同时满足」。
        """
        probe = machine()
        for name in (
            "guide",
            "purchase",
            "ticket",
            "reward_popup",
            "episode_fresh",
            "list_free",
            "clear",
        ):
            self.assertIsNot(MoonlightState.STORY, probe.observe_page(load(name)), name)


class UnknownFrameRetryTests(unittest.TestCase):
    """未知帧不许把上一次的确认坐标再点一遍（2026-12-04 补正）。

    现场：观览指南弹出后点「确认」，画面切到转场/未知帧时，主循环仍读到
    上一次确认的页面标签，于是把 `confirm-guide` 的旧坐标再发一次。
    修复后：未知、黑帧、加载、其它前景页都不重发；原页重现时先重新确认当前帧。
    """

    def _frames(self, *items):
        return list(iter_named_frames(load, items))

    def _runner(self, runtime):
        return MoonlightRunner(
            MoonlightStateMachine(
                machine().templates, initial_state=MoonlightState.EPISODE
            ),
            runtime,
            sleep=lambda _: None,
            poll_seconds=0.0,
        )

    def test_unrecognized_frame_does_not_resend_confirm(self):
        black = np.zeros((1080, 1920, 3), dtype=np.uint8)
        frames = self._frames(("episode_fresh", 2), ("guide", 2)) + [black] * 4
        runtime = FakeRuntime(frames, step=5.0)
        runner = self._runner(runtime)

        with self.assertRaises(RuntimeError):
            runner.run(max_cycles=1)

        names = [name.split("#", 1)[0] for _, name in runtime.clicks]
        self.assertEqual(1, names.count("watch-episode"), names)
        self.assertEqual(1, names.count("confirm-guide"), names)

    def test_retry_allowed_again_only_after_the_page_reappears(self):
        """原页重现后按现有重试契约继续；未知帧本身不推进重试。

        用剧情页是因为它的状态超时（1200 秒）长于同名动作的重试窗口（45 秒），
        能观察到「重现 → 重新确认 → 再次点击」这条完整路径。
        """
        black = np.zeros((1080, 1920, 3), dtype=np.uint8)
        frames = (
            self._frames(("story", 2))
            + [black] * 2
            + self._frames(("story", 2))
            + [black] * 4
        )
        runtime = FakeRuntime(frames, step=12.0)
        runner = MoonlightRunner(
            MoonlightStateMachine(machine().templates, initial_state=MoonlightState.STORY),
            runtime,
            sleep=lambda _: None,
            poll_seconds=0.0,
        )

        with self.assertRaises(RuntimeError):
            runner.run(max_cycles=1)

        names = [name.split("#", 1)[0] for _, name in runtime.clicks]
        self.assertEqual(2, names.count("advance-story"), names)


#: 2026-12-03 PC 端真实故障帧。原始游戏截图留在本机诊断目录，不进仓库；
#: 没有这张帧时整组跳过（CI 上必然跳过），本地跑可复现「原样失败 → 文字佐证」。
PC_GUIDE_DIAGNOSTIC = (
    Path.home()
    / "AppData" / "Local" / "ArkyAssistant" / "runtime_diagnostics"
    / "epic7_moonlight_theater" / "20261203_212924_345642_manual_stop.png"
)


@unittest.skipUnless(
    PC_GUIDE_DIAGNOSTIC.is_file(),
    "本机没有 2026-12-03 的 PC 观览指南诊断帧",
)
class GuideTitleLiteralTests(unittest.TestCase):
    """观览指南标题走公共文字佐证：原样 0.6866 不过阈，佐证后给出确认动作。"""

    def _frame(self) -> np.ndarray:
        import cv2

        image = cv2.imdecode(
            np.fromfile(str(PC_GUIDE_DIAGNOSTIC), dtype=np.uint8), cv2.IMREAD_COLOR
        )
        self.assertIsNotNone(image)
        frame = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        require_render_frame(frame)
        return frame

    def test_pc_guide_title_is_read_through_the_literal_candidate(self):
        frame = self._frame()
        probe = pc_machine(MoonlightState.EPISODE)

        self.assertIs(MoonlightState.GUIDE, probe.observe_page(frame))
        action = probe.next_action(frame)
        self.assertIsNotNone(action)
        self.assertEqual("confirm-guide", action.name)
        self.assertEqual((1120, 744), action.point)

    def test_the_literal_candidate_does_not_leak_to_other_pages(self):
        """排他：分集页与使用门票页都不能因为文字佐证被判成观览指南。"""
        probe = pc_machine(MoonlightState.EPISODE)
        probe.observe_page(pc_load("episode_page_pc_20261105"))
        self.assertIs(MoonlightState.EPISODE, probe.observe_page(pc_load("episode_page_pc_20261105")))
        self.assertIs(MoonlightState.USE_TICKET, probe.observe_page(pc_load("use_ticket_pc_20261106")))
