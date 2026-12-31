from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import unittest

import cv2
import numpy as np
import pytest

from auto_game_unified.tests.arena_selected_observation import selected_roi
from auto_game_unified.core import matcher
from auto_game_unified.core.frame_geometry import require_render_frame
from auto_game_unified.core.matcher import find_best_template, find_template
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.evidence.arena import build_arena_evidence
from auto_game_unified.games.epic7.evidence.tower import build_tower_evidence
from auto_game_unified.games.epic7 import story as story_module
from auto_game_unified.games.epic7.global_popups import SharedNoticeCloseUnconfirmed
from auto_game_unified.games.epic7.activity_column import ACTIVITY_SCROLL_STEP
from auto_game_unified.games.epic7.navigation import (
    EXTRA_WHITE_CANDIDATES,
    LEFT_MENU_REGION,
    REFERENCE_SIZE,
    Epic7Navigator,
    _ACTIVITY_ROW_FALLBACKS,
    _WHITE_TEXT_CENTER_FIX,
    build_navigation_templates,
    load_template,
)
from auto_game_unified.games.epic7.navigation_plan import QUICK_MENU_PAGE


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_navigation"
ARENA_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def test_navigation_import_does_not_load_desktop_backends():
    # 测试收集会提前导入桌面后端，用独立进程检查手机端首次加载导航的依赖。
    subprocess.run(
        [sys.executable, "-I", "-c", """
import os
import sys

sys.path.insert(0, os.getcwd())
from auto_game_unified.games.epic7.navigation import Epic7Navigator, MODE_SPECS

assert "achievement" in MODE_SPECS
desktop = {"auto_game_unified.core.window", "auto_game_unified.core.emulator_adb"}
loaded = desktop.intersection(sys.modules)
assert not loaded, loaded
"""],
        cwd=ROOT.parent,
        check=True,
        timeout=30,
    )


def _read_fixture(path: Path):
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def fixture(name: str):
    return _read_fixture(FIXTURES / f"{name}.png")


def expedition_home_fixture():
    return _read_fixture(FIXTURES.parent / "epic7_expedition" / "home.png")


def current_lobby():
    """Independently recorded current lobby for generic navigation orchestration."""
    return fixture("lobby_activity_updated_live_20261105_1909")


def current_story_destination():
    """Recorded battle-ready detail for generic main-story destination checks."""
    return story_fixture("stage_battle_ready_updated")


def capture_replayed_source(navigator, frame):
    """Register the explicitly supplied first frame through the real Runtime.

    Only the test camera callback is temporarily replayed; frame-domain
    admission, stop checks, timing and input guards are not mocked.
    """
    from unittest.mock import patch

    with patch.object(navigator.runtime, "_capture", return_value=frame):
        return navigator.runtime.capture_unguarded()


def arena_fixture(name: str):
    image = cv2.cvtColor(
        cv2.imread(str(ARENA_FIXTURES / f"{name}.png")), cv2.COLOR_BGR2RGB
    )
    return image


def story_fixture(name: str):
    path = ROOT / "tests" / "fixtures" / "epic7_story" / f"{name}.png"
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def fodder_fixture(name: str):
    path = ROOT / "tests" / "fixtures" / "epic7_repeat" / f"{name}.png"
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def tower_fixture(name: str):
    path = ROOT / "tests" / "fixtures" / "epic7_tower" / f"{name}.png"
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def hero_fixture(name: str):
    path = ROOT / "tests" / "fixtures" / "epic7_hero" / f"{name}.png"
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def game_pixels(frame):
    require_render_frame(frame)
    return frame


def labyrinth_fixture(name: str):
    path = ROOT / "tests" / "fixtures" / "epic7_labyrinth_stone" / f"{name}.png"
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def labyrinth_pc_fixture(name: str):
    path = ROOT / "tests" / "fixtures" / "epic7_labyrinth_stone_pc" / f"{name}.png"
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def moonlight_pc_fixture(name: str):
    path = ROOT / "tests" / "fixtures" / "epic7_moonlight_theater_pc" / f"{name}.png"
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def global_fixture(name: str):
    path = ROOT / "tests" / "fixtures" / "epic7_global" / f"{name}.png"
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def shop_fixture(name: str):
    path = ROOT / "tests" / "fixtures" / "epic7_shop_refresh" / f"{name}.png"
    return cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)


def world_boss_fixture(name: str):
    path = ROOT / "tests" / "fixtures" / "epic7_world_boss" / f"{name}.png"
    return game_pixels(cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB))


class NavigationTests(unittest.TestCase):
    def test_classifies_current_secret_shop_page(self):
        navigator = self.navigator([])

        observation = navigator.observe(shop_fixture("shop_top_live"))

        self.assertEqual("shop_refresh", observation.name)

    def test_shop_navigation_retries_only_until_secret_shop_is_confirmed(self):
        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        navigator = self.navigator(
            [shop_fixture("shop_top_live"), shop_fixture("shop_top_live")],
            clicks=clicks,
            logs=logs,
        )

        navigator.navigate(
            "shop_refresh",
            lobby_screen=capture_replayed_source(navigator, shop_fixture("lobby_shop_entry")),
        )

        self.assertEqual(1, len(clicks))
        self.assertTrue(40 <= clicks[0][0] <= 150)
        self.assertTrue(418 <= clicks[0][1] <= 558)
        self.assertTrue(any("模式=刷书签 状态=导航完成" in log for log in logs))

    def test_shop_navigation_accepts_animated_lobby_entry_low_score_frame(self):
        clicks: list[tuple[int, int]] = []
        navigator = self.navigator(
            [shop_fixture("shop_top_live"), shop_fixture("shop_top_live")],
            clicks=clicks,
        )

        navigator.navigate(
            "shop_refresh",
            lobby_screen=capture_replayed_source(navigator, shop_fixture("lobby_shop_entry_low_score_20260831")),
        )

        self.assertEqual(1, len(clicks))
        self.assertTrue(35 <= clicks[0][0] <= 130)
        self.assertTrue(433 <= clicks[0][1] <= 503)

    def test_shop_navigation_accepts_entry_with_unread_badge(self):
        """带红 N 角标仍应在首次定位成功。"""
        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        navigator = self.navigator(
            [shop_fixture("shop_top_live"), shop_fixture("shop_top_live")],
            clicks=clicks,
            logs=logs,
        )

        navigator.navigate(
            "shop_refresh",
            lobby_screen=capture_replayed_source(navigator, shop_fixture("lobby_shop_entry_notified_20260927")),
        )

        self.assertEqual(1, len(clicks))
        self.assertTrue(40 <= clicks[0][0] <= 150)
        self.assertTrue(428 <= clicks[0][1] <= 558)
        self.assertTrue(any("模式=刷书签 状态=导航完成" in log for log in logs))
        self.assertFalse(
            any("重试=重新等待稳定来源页" in log for log in logs),
            "角标不应阻碍定位",
        )

    def test_left_menu_uses_one_icon_and_one_label_per_entry(self):
        templates = build_navigation_templates(TEMPLATES)
        for name in ("sanctuary", "shop_entry", "activity"):
            key = f"lobby_{name}"
            self.assertIsInstance(getattr(templates, key), np.ndarray)
            self.assertEqual(EXTRA_WHITE_CANDIDATES[key], (f"{key}_text_white",))
            self.assertIsInstance(getattr(templates, f"{key}_text_white"), np.ndarray)

    def test_arena_entry_candidate_ignores_the_changing_upper_half(self):
        """竞技场入口上半部随赛季及段位变化，整钮模板困难样本 0.7786（阈值 0.82）。固定底部标题须在新赛季和段位显示两态均过阈且分数接近。"""
        _novice, regular = build_navigation_templates(TEMPLATES).novice_arena
        region = (400, 728, 650, 352)
        threshold = 0.82

        scores = {}
        for name in ("arena_mode_regular_rank_20261005", "arena_mode_regular_20261005"):
            with self.subTest(frame=name):
                image = fixture(name)
                self.assertEqual((1080, 1920, 3), image.shape, f"缺少该季节外观的真实原图：{name}")
                match = find_best_template(
                    image, regular, region=region, reference_size=REFERENCE_SIZE
                )
                self.assertIsNotNone(match)
                self.assertGreaterEqual(match.score, threshold)
                scores[name] = match.score
        if len(scores) == 2:
            self.assertLess(
                abs(scores["arena_mode_regular_20261005"] - scores["arena_mode_regular_rank_20261005"]),
                0.05,
                "模板不该依赖按钮上半截——两种长相上的分数必须基本一致",
            )

    def test_arena_novice_entry_candidate_still_matches_the_novice_look(self):
        """新手期那张候选模板不能因为改版而失效（账号一旦回到新手期还得认）。

        注：新的纯字形候选在新手帧上也会命中（`竞技场` 是 `新手竞技场` 的后缀），
        这**无害** —— 同一颗按钮、同一个点击目标；这里只钉住旧候选本身还成立。
        """
        novice, _regular = build_navigation_templates(TEMPLATES).novice_arena
        image = fixture("arena_mode")
        self.assertEqual((1080, 1920, 3), image.shape, "缺少新手竞技场的真实原图")
        match = find_best_template(
            image, novice,
            region=(400, 728, 650, 352),
            reference_size=REFERENCE_SIZE,
        )
        self.assertIsNotNone(match)
        self.assertGreaterEqual(match.score, 0.82)

    def test_battle_entry_ignores_the_event_badge_hanging_over_another_row(self):
        """战斗入口 EVENT 角标可出现在不同入口。含角标模板（165x87，角标 y=1~24）在 lobby_battle_badge_on_arena_live_20261019 上为 0.6749（阈值 0.82）；固定文字候选在两种角标位置均须过阈且分数接近，模板不得含蓝色角标。"""
        template = build_navigation_templates(TEMPLATES).lobby_battle
        threshold = 0.82

        def best(image) -> float:
            return find_best_template(
                game_pixels(image), template, region=(1650, 378, 270, 220), reference_size=(1920, 1080)
            ).score

        badge_on_arena = best(
            labyrinth_fixture("lobby_battle_badge_on_arena_live_20261019")
        )
        badge_on_battle = best(shop_fixture("current_probe"))

        self.assertGreaterEqual(
            badge_on_arena, threshold, "标挂在「竞技场」上时又认不出「战斗」了"
        )
        self.assertGreaterEqual(
            badge_on_battle, threshold, "标挂在「战斗」上时反而认不出了"
        )
        self.assertLess(
            abs(badge_on_arena - badge_on_battle),
            0.05,
            "两种挂法分数被拉开了，说明模板里又混进了会变的东西",
        )
        blue_over_red = int(
            np.max(template[:, :, 2].astype(int) - template[:, :, 0].astype(int))
        )
        self.assertLess(
            blue_over_red,
            40,
            "模板把那条 EVENT 蓝标裁进去了（它挂在哪个入口上是会变的）",
        )

    def test_the_battle_entry_step_clicks_on_the_frame_that_failed(self):
        """端到端：就那一步（大厅 → 战斗菜单）在 10-19 的现场帧上要真点得下去。

        只断言模板分数不够 —— 生产路径是 `_transition` 里「认页 → 定位锚点 → 点击」，
        锚点定位失败那一层就是 `RuntimeError: 页面[大厅]缺少导航锚点 lobby_battle`。
        """
        clicks: list[tuple[int, int]] = []
        failed = labyrinth_fixture("lobby_battle_badge_on_arena_live_20261019")
        navigator = self.navigator(
            [failed, failed, labyrinth_fixture("battle_menu"), labyrinth_fixture("battle_menu")],
            clicks=clicks,
        )

        navigator._transition(
            "lobby", ("battle_menu",), "lobby_battle", "进入战斗菜单"
        )

        self.assertEqual(1, len(clicks), "这一步该点且只点一下")
        x, y = clicks[0]
        # 「战斗」那一条按钮的底纹实测约 x 1770~1885 / y 512~575：落点必须还在里面，
        # 不能因为换裁剪把点击点带偏到「竞技场」那一条上去。
        self.assertTrue(1770 <= x <= 1885 and 460 <= y <= 523, f"落点跑出按钮：{clicks[0]}")

    def test_arena_hub_anchor_is_present_on_every_hub_tab(self):
        """枢纽锚点是「人还在竞技场里」的正面证据，对战页也有（1.0000）。

        排他不靠这张图本身，而靠 `arena_ready` / `novice_arena` 同时缺席的合取。
        谁把它换成只对某一页签命中的图，这条会红 —— 那样切到别的页签就认不出。
        """
        navigator = self.navigator([])
        template = build_navigation_templates(TEMPLATES).arena_hub_title
        region = navigator._REGIONS["arena_hub_title"]

        def best(image) -> float:
            return find_best_template(
                image, template, region=region, reference_size=REFERENCE_SIZE
            ).score

        for name in (
            "arena_other_tab_live_20261124",
            "weekly_reward_claimed_live_20261117",
            "npc_list",
        ):
            with self.subTest(page=name):
                image = arena_fixture(name)
                self.assertEqual((1080, 1920, 3), image.shape, f"缺少真实原图样本：{name}")
                self.assertGreaterEqual(best(image), 0.90)
        local = selected_roi("hub_title")
        self.assertGreaterEqual(find_best_template(local, template, reference_size=(95, 60)).score, 0.90)

    def test_arena_wrong_tab_detection_excludes_battle_and_popup_pages(self):
        """合取判据排他：只有非对战页签会触发回切，对战页/弹窗一律不点。"""
        clicks = []
        navigator = self.navigator([], clicks=clicks)
        unknown = type("Obs", (), {"name": "unknown", "confidence": 0.0})()
        from auto_game_unified.games.epic7.navigation import _ArenaTabRecoveryAttempts

        self.assertTrue(
            navigator._recover_arena_wrong_tab(
                capture_replayed_source(navigator, arena_fixture("arena_other_tab_live_20261124")),
                unknown,
                ("arena_ready",),
                _ArenaTabRecoveryAttempts(),
            )
        )
        self.assertEqual([(1661, 176)], clicks)
        for name in (
            "weekly_reward_claimed_live_20261117", "npc_list",
            "normal_battle_ready_live_20260826", "weekly_rank_start_popup",
            "gold_refresh_confirm_pc_live_20261206",
            "quick_wait_early_live_20261209", "quick_wait_live_20261209",
        ):
            with self.subTest(page=name):
                attempts = _ArenaTabRecoveryAttempts()
                negative = arena_fixture(name)
                self.assertEqual((1080, 1920, 3), negative.shape, f"缺少真实原图样本：{name}")
                self.assertFalse(
                    navigator._recover_arena_wrong_tab(
                        capture_replayed_source(navigator, negative),
                        unknown, ("arena_ready",), attempts,
                    ),
                    f"{name} 不该被当成站错页签",
                )
                self.assertEqual([(1661, 176)], clicks)

        # The archived detail page still has the real list-ready anchor. Inject
        # that measured local anchor into the decision test, not a full screenshot.
        from unittest.mock import patch
        pixels = selected_roi("bottom")
        ready = find_template(pixels, navigator.templates.arena_ready, .88, reference_size=(520, 229))
        self.assertIsNotNone(ready)
        carrier = arena_fixture("weekly_reward_claimed_live_20261117")
        actual = navigator._locate

        def locate(screen, key, *args, **kwargs):
            if key == "arena_ready":
                return ready
            return actual(screen, key, *args, **kwargs)

        with patch.object(navigator, "_locate", side_effect=locate):
            self.assertFalse(navigator._recover_arena_wrong_tab(
                capture_replayed_source(navigator, carrier), unknown, ("arena_ready",), _ArenaTabRecoveryAttempts(),
            ))
        self.assertEqual([(1661, 176)], clicks)

    def test_arena_navigation_returns_to_the_tab_named_by_opponent_source(self):
        """从「战斗记录」进竞技场：按路线选项切回交战对手 / NPC 对战。

        两个来源都走完整的 ``navigate(arena)`` 两步链。改前会把这一帧判 unknown、
        只等超时；改后第一步点进竞技场、第二步先切页签、再由原 `arena_ready`
        判据验收。两来源落点必须不同，钉住「不能固定回交战对手」这条口径。
        """
        wrong_tab = arena_fixture("arena_other_tab_live_20261124")
        listed = arena_fixture("weekly_reward_claimed_live_20261117")

        for source, expected in (("player", (1661, 176)), ("npc", (1661, 326))):
            with self.subTest(source=source):
                clicks: list[tuple[int, int]] = []
                logs: list[str] = []
                # 第 1 步（大厅 → 竞技场模式选择）先稳定两帧，
                # 第 2 步才落进「战斗记录」这个上次记住的页签。
                images = [
                    fixture("arena_mode"),
                    fixture("arena_mode"),
                    wrong_tab,
                    wrong_tab,
                    listed,
                    listed,
                    listed,
                ]

                def capture(images=images):
                    return images.pop(0) if len(images) > 1 else images[-1]

                runtime = Runtime(
                    capture,
                    clicks.append,
                    back=lambda: None,
                    emit=logs.append,
                )
                navigator = Epic7Navigator(
                    build_navigation_templates(TEMPLATES),
                    runtime,
                    sleep=lambda _: None,
                    transition_frames=20,
                    arena_opponent_source=source,
                )
                navigator.navigate("arena", lobby_screen=capture_replayed_source(navigator, fixture("lobby")))

                self.assertIn(expected, clicks, logs)
                self.assertTrue(
                    any("切回竞技场对手页签" in log for log in logs), logs
                )
                self.assertTrue(
                    any("转场确认" in log for log in logs), logs
                )

    def test_arena_tab_recovery_is_bounded_and_does_not_touch_other_steps(self):
        """站错页签时最多切两次；其它路线的 unknown 原样交还上层。

        改前「认不出就一直等」；这条钉住有界逃生门，以及回切只在
        `arena_ready` 这一步发生（别把主线/远征的加载帧也点掉）。
        """
        wrong_tab = arena_fixture("arena_other_tab_live_20261124")
        mode = fixture("arena_mode")
        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        images = [wrong_tab] * 12

        def capture(images=images):
            return images.pop(0) if images else wrong_tab

        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            Runtime(capture, clicks.append, back=lambda: None, emit=logs.append),
            sleep=lambda _: None,
            transition_frames=12,
        )
        with self.assertRaisesRegex(RuntimeError, "非对战页签.*两次"):
            navigator._transition(
                "arena_mode", ("arena_ready",), "novice_arena", "进入竞技场",
                source_screen=capture_replayed_source(navigator, mode),
            )
        self.assertLessEqual(
            len([point for point in clicks if point in ((1661, 176), (1661, 326))]),
            2,
        )

        # 同样一帧交给别的转场目标：不许触发页签回切。
        other_clicks: list[tuple[int, int]] = []
        other = Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            Runtime(lambda: wrong_tab, other_clicks.append, back=lambda: None),
            sleep=lambda _: None,
            transition_frames=4,
        )
        self.assertFalse(
            other._recover_arena_wrong_tab(
                wrong_tab,
                type("Obs", (), {"name": "unknown", "confidence": 0.0})(),
                ("story_ready",),
                type("A", (), {"clicks": 0})(),
            )
        )
        self.assertEqual([], other_clicks)

    def test_battle_entry_floor_stays_far_from_the_threshold(self):
        """全库地板：真大厅帧上「战斗」锚点最低多少分，和 0.82 的门槛隔多远。

        ⚠️ 这里同时把**唯一那个例外**写在代码里：`lobby_animated_updated`（录屏压过的
        帧，字形被压粗、底纹被压暗）只到 **0.5790**，过不了阈。它不参与地板计算，
        但必须继续被 `observe()` 认成大厅 —— 那一天的身份由 `lobby_arena`（0.8483）
        与 `lobby_story`（0.8646）那两条锚点担着。**谁要是把 `lobby_arena` 再裁窄，
        这一页就会整页认不出**，这条断言会把那件事暴露出来。
        """
        navigator = self.navigator([])
        template = build_navigation_templates(TEMPLATES).lobby_battle

        def best(image) -> float:
            return find_best_template(
                game_pixels(image), template, region=(1650, 378, 270, 220), reference_size=(1920, 1080)
            ).score

        real_frames = [
            fixture("lobby"),
            fixture("lobby_fodder"),
            world_boss_fixture("lobby_with_knights"),
            fixture("lobby_activity_entry_live_20261006"),
            shop_fixture("current_probe"),
            labyrinth_fixture("lobby_battle_badge_on_arena_live_20261019"),
        ]
        floor = min(best(image) for image in real_frames)
        self.assertGreaterEqual(
            floor, 0.95, "真大厅帧的地板掉到 0.95 以下了，离 0.82 的门槛不够远"
        )
        self.assertGreater(
            floor - 0.82, 0.13, "地板与门槛的间隔不足 —— 换句话说门槛卡在分布里"
        )

        recorded = fixture("lobby_animated_updated")
        with self.subTest(case="录屏帧：锚点不过阈，但页面身份不能丢"):
            self.assertLess(best(recorded), 0.82)
            self.assertEqual("lobby", navigator.observe(recorded).name)

    def test_arena_mode_page_is_recognised_in_every_known_entry_look(self):
        """新手期、赛季初、显示段位三种竞技场入口整帧均须由入口和左上标题共同确认 arena_mode。"""
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            Runtime(lambda: None, lambda point: None),
            sleep=lambda _: None,
        )

        for name in (
            "arena_mode",  # 新手期：「新手竞技场」
            "arena_mode_regular_20261005",  # 脱离新手期·赛季刚开始
            "arena_mode_regular_rank_20261005",  # 脱离新手期·显示段位
        ):
            with self.subTest(fixture=name):
                self.assertEqual("arena_mode", navigator.observe(fixture(name)).name)

    def test_shop_navigation_recovers_from_transitional_lobby_frame(self):
        """大厅动画帧可能尚无有效商店入口证据；传入帧未命中时须等稳定大厅并重新定位，不直接猜点。"""
        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        # 过渡帧：大厅本体在，但左侧商店入口区域（evidence.shop_refresh.REGIONS
        # ["lobby_shop_entry"] = (0,430,220,230)）被涂掉，模拟「大厅还在动画、
        # 入口没渲染出来」的瞬间——这种帧上 lobby_shop_entry 锚点会没过阈。
        transitional = current_lobby().copy()
        transitional[378:608, 0:220] = 0
        navigator = self.navigator(
            [
                current_lobby(),
                current_lobby(),
                shop_fixture("shop_top_live"),
                shop_fixture("shop_top_live"),
                shop_fixture("shop_top_live"),
            ],
            clicks=clicks,
            logs=logs,
        )

        navigator.navigate("shop_refresh", lobby_screen=capture_replayed_source(navigator, transitional))

        # 先在过渡帧上没认到锚点 → 重等稳定大厅 → 在稳定大厅帧上点到入口（只点一次）。
        self.assertEqual(1, len(clicks))
        self.assertTrue(
            any("重试=重新等待稳定来源页" in log for log in logs),
            "应当因过渡帧锚点缺失而触发『重等稳定来源页』",
        )
        self.assertTrue(
            any("模式=刷书签 状态=导航完成" in log for log in logs)
        )

    def test_navigator_uses_the_single_emulator_baseline_thresholds(self):
        """导航阈值只剩模拟器基线一套 —— 平台差异改由图片承担。

        以前导航器内部按平台挑两张门槛表（PC 整体放宽一档），那是拿模拟器图
        去认 PC 画面的止痛药。现在没有第二张表可挑，这里钉死「只有一套」。
        """
        runtime = Runtime(lambda: fixture("lobby"), lambda _point: None)
        navigator = Epic7Navigator(build_navigation_templates(TEMPLATES), runtime)

        self.assertEqual(0.65, navigator._story_thresholds["skip"])
        self.assertEqual(0.88, navigator._arena_thresholds["list_ready"])

    def test_classifies_friendship_points_popup(self):
        navigator = self.navigator([])

        observation = navigator.observe(story_fixture("friendship_points_popup"))

        self.assertEqual("friendship_points_popup", observation.name)

    def test_return_home_closes_friendship_points_popup_before_confirming_lobby(self):
        clicks: list[tuple[int, int]] = []
        backs: list[bool] = []
        popup = story_fixture("friendship_points_popup")
        navigator = self.navigator(
            [popup, popup, current_lobby(), current_lobby()],
            clicks=clicks,
            backs=backs,
        )

        navigator.return_home()

        self.assertEqual(1, len(clicks))
        self.assertTrue(870 <= clicks[0][0] <= 1050)
        self.assertTrue(833 <= clicks[0][1] <= 958)
        self.assertEqual([], backs)

    def test_return_home_closes_pc_friendship_points_popup_without_unknown_wake(self):
        clicks: list[tuple[int, int]] = []
        backs: list[bool] = []
        popup = global_fixture("friendship_points_pc_20260830")
        navigator = self.navigator(
            [popup, popup, current_lobby(), current_lobby()],
            clicks=clicks,
            backs=backs,
        )

        navigator.return_home()

        self.assertEqual(1, len(clicks))
        self.assertTrue(900 <= clicks[0][0] <= 1020)
        self.assertTrue(848 <= clicks[0][1] <= 948)
        self.assertEqual([], backs)

    def test_story_transition_closes_friendship_points_popup_before_destination(self):
        clicks: list[tuple[int, int]] = []
        popup = story_fixture("friendship_points_popup")
        navigator = self.navigator(
            [popup, popup, current_story_destination(), current_story_destination()],
            clicks=clicks,
        )

        navigator.navigate("story", lobby_screen=capture_replayed_source(navigator, current_lobby()))

        self.assertEqual(2, len(clicks))
        self.assertEqual((1789, 275), clicks[0])
        self.assertTrue(870 <= clicks[1][0] <= 1050)
        self.assertTrue(833 <= clicks[1][1] <= 958)

    def test_wait_for_lobby_closes_friendship_points_popup(self):
        clicks: list[tuple[int, int]] = []
        popup = story_fixture("friendship_points_popup")
        navigator = self.navigator(
            [
                popup,
                popup,
                current_lobby(),
                current_lobby(),
                current_story_destination(),
                current_story_destination(),
            ],
            clicks=clicks,
        )

        navigator.navigate("story")

        self.assertEqual(2, len(clicks))
        self.assertTrue(870 <= clicks[0][0] <= 1050)
        self.assertTrue(833 <= clicks[0][1] <= 958)
        self.assertEqual((1789, 275), clicks[1])

    def test_classifies_arena_rank_promotion_popup(self):
        navigator = self.navigator([])
        screen = cv2.cvtColor(
            cv2.imread(
                str(
                    ROOT
                    / "tests"
                    / "fixtures"
                    / "epic7_arena"
                    / "rank_promotion_master.png"
                )
            ),
            cv2.COLOR_BGR2RGB,
        )

        self.assertEqual("arena_rank_promotion", navigator.observe(screen).name)

    def test_classifies_arena_rank_reward_popup(self):
        """段位升级奖励覆盖层优先于段位提升页判定；底页确认按钮分数 0.999，但箭头缺失，不能以确认按钮单独判页。"""
        navigator = self.navigator([])

        observation = navigator.observe(
            global_fixture("arena_rank_reward_live_20261020")
        )

        self.assertEqual("arena_rank_reward_popup", observation.name)

    def test_return_home_closes_arena_rank_promotion_before_confirming_lobby(self):
        clicks: list[tuple[int, int]] = []
        backs: list[bool] = []
        rank_popup = cv2.cvtColor(
            cv2.imread(
                str(
                    ROOT
                    / "tests"
                    / "fixtures"
                    / "epic7_arena"
                    / "rank_promotion_master.png"
                )
            ),
            cv2.COLOR_BGR2RGB,
        )
        navigator = self.navigator(
            [rank_popup, rank_popup, current_lobby(), current_lobby()],
            clicks=clicks,
            backs=backs,
        )

        navigator.return_home()

        self.assertEqual(1, len(clicks))
        self.assertTrue(700 <= clicks[0][0] <= 1220)
        self.assertTrue(878 <= clicks[0][1] < 1080)
        self.assertEqual([], backs)

    def test_return_home_stops_at_the_resume_point_without_pressing_back(self):
        """接力钩子命中就当场停住：一张 Back 都不发，把当前这一帧原样交还调用方。"""
        backs: list[bool] = []
        # The hook itself is a stub; the current page only needs a real, stable non-lobby identity.
        screens = [arena_fixture("npc_list"), arena_fixture("npc_list")]
        navigator = self.navigator(screens, backs=backs)
        probed: list[np.ndarray] = []

        def stop_probe(screen):
            probed.append(screen)
            return True

        screen = navigator.return_home(stop_probe=stop_probe)

        self.assertEqual([], backs)
        # 第一帧不算稳定帧，钩子只在第二帧被问过一次；交还的就是第二帧那个对象本身。
        self.assertEqual([screens[1]], probed)
        self.assertIs(screens[1], screen)

    def test_return_home_keeps_returning_while_the_resume_probe_misses(self):
        """没命中就照旧一路返回；每确认一页都会再问一次，直到回到大厅。"""
        backs: list[bool] = []
        navigator = self.navigator(
            [fixture("arena_mode_regular_rank_20261005")] * 2 + [current_lobby()] * 2,
            backs=backs,
        )
        probed: list[np.ndarray] = []

        screen = navigator.return_home(
            stop_probe=lambda image: bool(probed.append(image)) or False
        )

        # 其他稳定页面按原规则接力；确认大厅时立即返回，不再执行探针。
        self.assertGreaterEqual(len(probed), 1)
        self.assertTrue(all(not np.array_equal(current_lobby(), image) for image in probed))
        self.assertTrue(np.array_equal(current_lobby(), screen))

    def navigator(self, screens, clicks=None, backs=None, logs=None):
        # 假截图器：喂完序列后**回放最后一帧**（而不是抛 StopIteration）。
        # 真实环境里 ``capture()`` 每次都是新帧、永远不会「耗尽」——
        # 回家要「连续两帧稳定认出大厅」才返回，序列耗尽就抛是测试模型的偏差，
        # 不是业务 bug。回放最后一帧才符合「画面不动就一直停在那」的真实语义，
        # 也和 ``test_home_return_failure._sequence_runtime`` 同一个口径。
        images = list(screens)
        for image in images:
            require_render_frame(image)
        sent: list = []

        def capture():
            if images:
                sent.append(images.pop(0))
            return sent[-1]

        runtime = Runtime(
            capture,
            (clicks if clicks is not None else []).append,
            back=lambda: (backs if backs is not None else []).append(True),
            emit=(logs if logs is not None else []).append,
        )
        return Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            runtime,
            sleep=lambda _: None,
            transition_frames=12,
        )

    def clocked_navigator(self, capture, clicks=None, backs=None, logs=None):
        """返回大厅要「等满 15 秒转场窗口」才判定一次返回结束，验收相关用例
        必须让时钟真的往前走，否则永远等不到验收那一步。"""
        clock = [0.0]

        def sleep(seconds: float):
            clock[0] += seconds

        runtime = Runtime(
            capture,
            (clicks if clicks is not None else []).append,
            back=lambda: (backs if backs is not None else []).append(True),
            emit=(logs if logs is not None else []).append,
            monotonic=lambda: clock[0],
        )
        return Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            runtime,
            sleep=sleep,
            poll_seconds=0.5,
            transition_frames=48,
        )

    def test_classifies_hero_list_with_grey_imprint_button(self):
        """选中 3S 满级英雄时刻印按钮置灰，英雄列表页仍须被识别。"""
        navigator = self.navigator([])
        hero_fixtures = ROOT / "tests" / "fixtures" / "epic7_hero"

        for name in ("list_grey_3s", "list_grey_3s_reddot", "list_grey_3s_light"):
            with self.subTest(fixture=name):
                screen = cv2.cvtColor(
                    cv2.imread(str(hero_fixtures / f"{name}.png")), cv2.COLOR_BGR2RGB
                )
                self.assertEqual("hero_list", navigator.observe(screen).name)

    def test_live_equipment_subpage_is_not_ready_hero_information(self):
        navigator = self.navigator([])

        observation = navigator.observe(
            hero_fixture("live_equipment_subpage_20260825")
        )

        self.assertEqual("hero_equipment", observation.name)

    def test_equipment_subpage_is_recognized_by_its_own_template(self):
        """装备子页须依靠选中态装备图标识别，不能以近似刻印按钮结构（0.50 门槛）代替必需证据；同时断言判据及页面结论。"""
        self.assertTrue(
            (TEMPLATES / "navigation" / "hero_equipment_tab_active.png").exists(),
            "模拟器侧缺少装备子页模板；模板不存在时该判据会被静默跳过",
        )
        navigator = self.navigator([])

        observation = navigator.observe(
            hero_fixture("live_equipment_subpage_20260825")
        )

        self.assertEqual("hero_equipment", observation.name)
        # 只有走对该模板才会这么高；退化路径（灰按钮结构 0.50）大约 0.6。
        self.assertGreaterEqual(observation.confidence, 0.95)

    def test_live_equipment_subpage_20261003_fixture_is_recognized(self):
        """标注过的用户截图：红圈覆盖模板约 12% 像素，分数 0.976→0.767（阈值 0.85）；经 inpaint 去标注后 0.9759，同场景干净帧 1.0000。此图非原始像素。"""
        navigator = self.navigator([])

        observation = navigator.observe(
            hero_fixture("live_equipment_subpage_20261003")
        )

        self.assertEqual("hero_equipment", observation.name)
        self.assertGreaterEqual(observation.confidence, 0.85)

    def test_anchor_template_missing_fails_at_construction(self):
        """必要锚点缺模板须在构造期失败；None 与空候选元组均不能静默降级为页面不存在。"""
        templates = build_navigation_templates(TEMPLATES)
        # 正向：真实模板根构建出来的锚点都在，构造成功。
        self.navigator([])

        with self.assertRaises(ValueError) as caught:
            Epic7Navigator(
                replace(templates, hero_equipment_tab_active=None),
                Runtime(lambda: None, lambda *_: None),
            )
        self.assertIn("hero_equipment_tab_active", str(caught.exception))

        # 空候选序列同样是「判据不存在」，不能只挡 None。
        with self.assertRaises(ValueError) as caught:
            Epic7Navigator(
                replace(templates, lobby_shop_entry=()),
                Runtime(lambda: None, lambda *_: None),
            )
        self.assertIn("lobby_shop_entry", str(caught.exception))

    # ---- 快捷菜单改道（2026-10-04）------------------------------------------------

    def test_quick_menu_page_is_recognized_and_never_reads_as_lobby(self):
        """快捷菜单开着时，必须报 ``quick_menu``。

        菜单是**盖在底页上的浮层**。在这张夹具上（``quick_menu_over_lobby``，底页是大厅）
        实测大厅锚点被压到 ``lobby_story 0.0343 / lobby_arena 0.3025 / lobby_battle 0.4160``
        —— 这一帧本身也过不了「双锚点」的大厅判据（会掉到 ``unknown``）。
        但**顺序仍必须是 ``quick_menu`` 在前**：迷宫那边记着「菜单展开时大厅右侧那套
        Episode 菜单照样可见」的形态，压暗程度随底页而变，排在后面就有被判成「已在大厅」
        提前收工的风险（那会让导航链直接跳过菜单这一步）。

        这一条同时钉住「页面名 == ``QUICK_MENU_PAGE`` 常量」——
        常量与 ``PAGE_LABELS`` 分了家就会在这里红。
        """
        navigator = self.navigator([])

        for name in ("quick_menu_over_lobby",):
            with self.subTest(fixture=name):
                observation = navigator.observe(fixture(name))
                self.assertEqual(QUICK_MENU_PAGE, observation.name)
                self.assertNotEqual("lobby", observation.name)

    def test_quick_menu_survives_a_holiday_overlay_on_the_menu_area(self):
        """菜单判据必须**扛得住「底页不同 + 节日装饰浮层」**。

        这是判据选型的**唯一依据**：大网格 ``quick_menu_grid_top`` 罩住整片菜单底图，
        在 ``epic7_global/pet_gift_live_20260928`` 这张帧上只有 **0.7987**
        （菜单区上盖着一份节日礼物装饰）—— 掉在 0.82 门槛之下，**那一帧就认不出菜单**。
        改成「两个入口图标同时命中」后，同样三张帧最低 **0.997**。

        这一条同时是**反向验证的靶子**：把判据换回网格的做法，它立刻红在 0.7987。
        """
        navigator = self.navigator([])

        for path in (
            ROOT / "tests" / "fixtures" / "epic7_labyrinth_stone" / "quick_menu.png",
            FIXTURES / "quick_menu_over_lobby.png",
            ROOT / "tests" / "fixtures" / "epic7_global" / "pet_gift_live_20260928.png",
        ):
            with self.subTest(frame=path.name):
                screen = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
                observation = navigator.observe(game_pixels(screen))
                self.assertEqual(QUICK_MENU_PAGE, observation.name)
                self.assertGreaterEqual(observation.confidence, 0.9)

    def test_lobby_quick_menu_button_matches_clean_and_badged_frames(self):
        """开菜单那颗四格方块会挂**橙色未读角标**（角标里还可能带数字）。

        角标是**可变内容**，绝不能裁进模板 ⇒ 模板刻意只取「四格的下 3/4」
        （从角标下方起裁）。这一条证明该裁法**对有无角标都成立**：
        干净帧与带角标帧都要过阈，且落点一致（±2px）。
        """
        navigator = self.navigator([])

        clean = world_boss_fixture("lobby_with_knights")   # 无角标
        dotted = fixture("lobby")                          # 有橙色角标
        centers = []
        for name, screen in (("clean", clean), ("dotted", dotted)):
            with self.subTest(frame=name):
                self.assertEqual((1080, 1920, 3), screen.shape, f"缺少真实原图样本：{name}")
                match = navigator._locate(screen, "lobby_quick_menu_button")
                self.assertIsNotNone(match, f"{name} 帧上四格方块没过阈")
                centers.append(match.center)
                self.assertGreaterEqual(match.score, 0.82)

        if len(centers) == 2:
            self.assertLessEqual(abs(centers[0][0] - centers[1][0]), 2)
            self.assertLessEqual(abs(centers[0][1] - centers[1][1]), 2)

    def test_lobby_quick_menu_button_matches_the_second_account_frame(self):
        """换账号帧 lobby_menu_items_missing_20261121 验证 RGB/BGR 通道：错误通道蓝四格呈橙色，分数 0.4685；正确通道 0.9979，落点仍为图标中心。"""
        navigator = self.navigator([])
        shifted = fixture("lobby_menu_items_missing_20261121")
        match = navigator._locate(shifted, "lobby_quick_menu_button")

        self.assertIsNotNone(match, "第二个账号那帧没过阈")
        self.assertGreaterEqual(match.score, 0.95)
        self.assertLessEqual(abs(match.center[0] - 1862), 3)
        self.assertLessEqual(abs(match.center[1] - 54), 3)

    def test_lobby_entries_fall_back_to_their_text_labels_on_a_new_backdrop(self):
        """合成背景变体仅替换非白像素，保留文字图标。四个入口原样 0.79~0.81（阈值 0.82），白字候选 1.0000；主题变化与通道错误不能混淆。"""
        cases = (
            ("lobby_knights", world_boss_fixture("lobby_with_knights")),
            ("quick_menu_hero", fixture("quick_menu_over_lobby")),
            ("quick_menu_knights", fixture("quick_menu_over_lobby")),
            ("pet_house_entry", fixture("quick_menu_over_lobby")),
        )
        navigator = self.navigator([])
        for anchor, screen in cases:
            with self.subTest(anchor=anchor):
                original = navigator._locate(screen, anchor)
                self.assertIsNotNone(original, f"{anchor}: 原帧就认不出")

                # 把非白像素换成紫黑底色，白字/白图标一字不动。
                swapped = screen.copy()
                kept = (swapped >= 200).all(axis=2)
                swapped[~kept] = (26, 18, 32)

                match = navigator._locate(swapped, anchor)
                self.assertIsNotNone(match, f"{anchor}: 换底色后白字候选没兜住")
                self.assertGreaterEqual(match.score, 0.90)

    def test_lobby_side_story_falls_back_to_white_text_on_new_art(self):
        """支线入口 New Substory 与绿色角标变体：原样 0.7048（阈值 0.82），白字 0.8987，通道互换 0.7040；白字候选须识别真实渲染差异。"""
        from auto_game_unified.games.epic7.navigation import EXTRA_WHITE_CANDIDATES

        self.assertIn("lobby_side_story", EXTRA_WHITE_CANDIDATES)
        self.assertEqual(
            EXTRA_WHITE_CANDIDATES["lobby_side_story"],
            ("lobby_side_story_text_white",),
        )
        navigator = self.navigator([])
        self.assertIsNotNone(navigator.templates.lobby_side_story_text_white)

    def test_quick_menu_entries_do_not_fire_on_a_plain_lobby(self):
        """快捷菜单三格只认菜单展开态的坐标，大厅页上必须一颗都不命中。"""
        navigator = self.navigator([])
        plain = current_lobby()
        for anchor in ("quick_menu_hero", "quick_menu_knights", "pet_house_entry"):
            with self.subTest(anchor=anchor):
                self.assertIsNone(navigator._locate(plain, anchor))

    def test_quick_menu_entry_templates_do_not_collide_with_the_bottom_bar(self):
        """菜单里的「英雄」/「骑士团」与大厅底部那条横排的图**不是同一张**。

        这是本次改道的**前提**：如果两者能互相匹配，就没必要新裁模板了。
        实测旧模板在菜单帧上只有 0.63 / 0.67（不过阈）。这一条把它钉死 ——
        哪天游戏把两处画成一样了，这里会红，提示「可以合并模板」；
        反过来若有人误把菜单锚点接到大厅底部模板上，也会红。
        """
        navigator = self.navigator([])
        templates = navigator.templates
        menu = fixture("quick_menu_over_lobby")

        for label, old_template, region in (
            ("英雄", templates.lobby_hero, (1400, 928, 180, 130)),
            ("骑士团", templates.lobby_knights, (1150, 908, 420, 150)),
        ):
            with self.subTest(entry=label):
                match = find_template(
                    menu,
                    old_template,
                    0.0,
                    region=region,
                    reference_size=(1920, 1080),
                )
                self.assertIsNotNone(match)
                self.assertLess(match.score, 0.82)

    def test_quick_menu_page_name_matches_the_page_labels_table(self):
        """``QUICK_MENU_PAGE`` 与 ``navigation.PAGE_LABELS`` 的键必须一致。

        两者分家会出现「认得出页面、日志却印英文名」这种**不报错的退化**
        （``page_label`` 有默认值兜底），所以用测试挡。
        """
        from auto_game_unified.games.epic7.navigation import PAGE_LABELS
        from auto_game_unified.games.epic7.navigation_plan import QUICK_MENU_PAGE

        self.assertIn(QUICK_MENU_PAGE, PAGE_LABELS)

    def test_quick_menu_identity_requires_both_entry_icons(self):
        """缺任一入口图标时，常规判页和原图拦截都不能判成快捷菜单。"""
        from unittest.mock import patch

        # 实际截图上双锚都存在；在定位结果处独立屏蔽每个锚，模拟单锚可见。
        screen = fixture("quick_menu_over_lobby")
        render = game_pixels(screen)
        navigator = self.navigator([])
        locate = navigator._locate

        for observer, frame in (
            (navigator.observe, screen),
            (navigator.observe_navigation_blocker_content, render),
        ):
            for missing in (None, "quick_menu_hero", "quick_menu_knights"):
                with self.subTest(observer=observer.__name__, missing=missing):
                    def locate_with_missing(frame, name, *args, _missing=missing, **kwargs):
                        if name == _missing:
                            return None
                        return locate(frame, name, *args, **kwargs)

                    with patch.object(navigator, "_locate", side_effect=locate_with_missing):
                        observation = observer(frame)

                    page = observation.name if observation is not None else None
                    self.assertEqual(missing is None, page == QUICK_MENU_PAGE)

    def test_hero_navigation_retries_when_equipment_tab_does_not_exit(self):
        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        clock = [0.0]
        menu = fixture("quick_menu_over_lobby")
        equipment = hero_fixture("live_equipment_subpage_20260825")
        information = hero_fixture("list_unfiltered")

        def capture():
            # 2026-10-04 起英雄合成走「大厅点右上蓝四格 → 快捷菜单 → 点菜单里的英雄」，
            # 所以导航期间会有两下点击：第 1 下开菜单、第 2 下进英雄列表。
            # `clicks` 到 1 时菜单已展开 ⇒ 先给菜单帧，让第 2 步点得下去。
            if len(clicks) < 1:
                return fixture("lobby_animated_updated")
            if len(clicks) < 2:
                return menu
            # 之后进入英雄列表：第一次切换标签后仍返回装备页，模拟点击被吞；
            # 第二次点击后才返回英雄信息页。
            return equipment if len(clicks) < 4 else information

        def sleep(seconds: float):
            clock[0] += seconds

        runtime = Runtime(
            capture,
            clicks.append,
            emit=logs.append,
            monotonic=lambda: clock[0],
        )
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            runtime,
            sleep=sleep,
            poll_seconds=0.5,
            transition_frames=24,
        )

        navigator.navigate(
            "hero_synthesis", lobby_screen=capture_replayed_source(navigator, fixture("lobby_animated_updated"))
        )

        # 第 0 下是「打开快捷菜单」，第 1 下才是「进入英雄列表」；
        # 之后两下是英雄信息/装备标签来回切。
        self.assertEqual([(65, 148), (65, 148)], clicks[2:])
        expected = [
            "进入标志=英雄装备已确认",
            "动作=切换英雄信息 尝试=1/4",
            "离开标志=未满足 当前子页=英雄装备",
            "动作=切换英雄信息 尝试=2/4",
            "离开标志=英雄装备已离开",
            "进入标志=英雄信息已到达",
            "模式=英雄合成 状态=导航完成 前提=英雄信息页已就绪",
        ]
        positions = [
            next(index for index, log in enumerate(logs) if text in log)
            for text in expected
        ]
        self.assertEqual(sorted(positions), positions)
        self.assertTrue(
            any("信息蓝=" in log and "装备蓝=" in log for log in logs)
        )

    def test_hero_navigation_stops_after_four_information_tab_clicks(self):
        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        clock = [0.0]
        menu = fixture("quick_menu_over_lobby")
        equipment = hero_fixture("live_equipment_subpage_20260825")

        def capture():
            # 与上一条同理：第 1 下开菜单 ⇒ 给菜单帧；之后恒为装备子页。
            if len(clicks) < 1:
                return fixture("lobby_animated_updated")
            if len(clicks) < 2:
                return menu
            return equipment

        def sleep(seconds: float):
            clock[0] += seconds

        runtime = Runtime(
            capture,
            clicks.append,
            emit=logs.append,
            monotonic=lambda: clock[0],
        )
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            runtime,
            sleep=sleep,
            poll_seconds=0.5,
            transition_frames=48,
        )

        with self.assertRaisesRegex(RuntimeError, "点击4次后仍未离开"):
            navigator.navigate(
                "hero_synthesis", lobby_screen=capture_replayed_source(navigator, fixture("lobby_animated_updated"))
            )

        # 第 0 下开菜单、第 1 下进英雄列表，之后 4 下是英雄信息/装备标签来回切。
        self.assertEqual([(65, 148)] * 4, clicks[2:])
        self.assertTrue(any("尝试=4/4" in log for log in logs))
        self.assertFalse(any("状态=导航完成" in log for log in logs))

    def test_classifies_recorded_pages_with_required_anchors(self):
        navigator = self.navigator([])

        for name, page in (
            ("lobby", "lobby"),
            ("lobby_animated_updated", "lobby"),
            ("exit_dialog", "exit_dialog"),
            ("exit_dialog_updated", "exit_dialog"),
            ("story_stage", "story_ready"),
            ("arena_mode", "arena_mode"),
            ("arena_list", "arena_ready"),
            ("expedition_battle_menu", "battle_menu"),
            ("expedition_season_menu", "season_menu"),
        ):
            with self.subTest(frame=name):
                frame = fixture(name)
                self.assertEqual((1080, 1920, 3), frame.shape, f"缺少真实原图样本：{name}")
                self.assertEqual(page, navigator.observe(frame).name)
        with self.subTest(frame="epic7_expedition/home"):
            frame = expedition_home_fixture()
            self.assertEqual((1080, 1920, 3), frame.shape)
            self.assertEqual("expedition_home", navigator.observe(frame).name)

    # ---- 社区签到路线：横屏段四个锚点（2026-10-06）----
    #
    # ⚠️ 这组用例的重点**不是**「四个页面认对了」，而是**判据的依据成立**：
    # ① 每个锚点在**自己那帧**上过阈，② 在**另外三帧**上都不许过阈（互斥）。
    # 只断言页面名抓不住「锚点退化成大厅常驻控件」这类降级 —— 那时四个页面
    # 会被同一个锚点全判成一种，页面名仍然「有个结果」，日志上看不出异常。

    def test_classifies_community_activity_pages(self):
        navigator = self.navigator([])

        cases = [
            ("lobby_activity_entry_live_20261006", "lobby"),
            ("activity_menu_live_20261006", "activity_menu"),
            # 2026-10-07 真机：同一个活动页，但左列表**顶部多了两行**（「助继承者
            # 重启冒险」×2，一个回归活动），把「更多精彩活动」从 y=460 挤到 y=686。
            # 那天社区路线就死在这一步（模板还在 0.9145，框空了 ⇒ 整页 unknown）。
            ("activity_menu_shifted_live_20261007", "activity_menu"),
            # 2026-10-18 真机：同一个活动页，这次是**往上漂** —— 列表顶部换成了
            # 「网页活动入口」分组标题，且它前面没有别的活动排着 ⇒「更多精彩活动」
            # 落到 **y=258**，比当时定的上界 300 还高 42px ⇒ 模板 0.9959 却判
            # unknown ⇒ 社区签到重试 4 次全失败。这条夹具是「上界必须罩住整列、
            # 不只是往下罩」的唯一证据，`test_the_raised_row_is_invisible_to_the_old_band`
            # 专门钉住它为什么进不来。
            ("activity_menu_raised_live_20261018", "activity_menu"),
            ("activity_web_promo_live_20261006", "activity_web_promo"),
            # 2026-10-07 真机：列表更长 ⇒ 「更多精彩活动」选中态那一行落在 y=726
            # （10-06 那张是 y=443，**相差 283px**）。这张是「新判据跨天复验」的
            # 唯一证据 —— 没有它，改完判据只在自己裁模板的那天成立。
            ("activity_web_promo_shifted_live_20261007", "activity_web_promo"),
            # 2026-10-07 10:50:52：**转场动画中**那一帧（「前往活动页」的光球滑到
            # 别的位置、整颗按钮掉到 0.7282）。这一帧当年正是把整页判成 unknown 的
            # 元凶。留着它当夹具，是为了让「光球滑动」这件事**有图可查**，
            # 而不是只活在注释里。
            ("activity_web_promo_glow_moved_live_20261007", "activity_web_promo"),
            # 2026-11-23 真机：活动页第三次换版后的**蓝底选中态**。那一帧上
            # 「前往活动页」已经出现，但旧米黄底模板原样只剩 0.6189 ⇒ 导航把
            # 已选中当成没找到，连点 4 次把它取消，社区签到进不去。
            ("activity_web_promo_blue_selected_live_20261123", "activity_web_promo"),
            ("web_activity_list_live_20261006", "web_activity_list"),
        ]
        for name, expected in cases:
            with self.subTest(fixture=name):
                observation = navigator.observe(fixture(name))
                self.assertEqual(expected, observation.name)
                self.assertGreater(observation.confidence, 0.82)

    def test_community_activity_anchors_are_mutually_exclusive(self):
        """活动入口与页面身份分离：220 张同尺寸夹具中 lobby_activity 的 12 张命中均为大厅帧。web_activity_gate 仅定位点击，动画使同位置分数 1.0000→0.7282；选中态由 activity_more_selected 确认。"""
        navigator = self.navigator([])
        anchors = (
            "lobby_activity",
            "activity_more",
            "activity_more_selected",
            "web_community",
        )
        expected_owner = {
            "lobby_activity_entry_live_20261006": "lobby_activity",
            # 2026-11-05 真机：入口挂了 N 角标、整列上移，改由第二张候选认出。
            # 这两帧仍是**大厅**，活动页那三颗锚点照样不许命中。
            "lobby_activity_updated_live_20261105_1909": "lobby_activity",
            "lobby_activity_updated_live_20261105_1942": "lobby_activity",
            "activity_menu_live_20261006": "activity_more",
            "activity_menu_shifted_live_20261007": "activity_more",
            # 2026-10-18：这一行往上漂到 y=258 的那一帧，判页仍必须归 ``activity_more``。
            "activity_menu_raised_live_20261018": "activity_more",
            "activity_web_promo_live_20261006": "activity_more_selected",
            "activity_web_promo_shifted_live_20261007": "activity_more_selected",
            "activity_web_promo_blue_selected_live_20261123": "activity_more_selected",
            "web_activity_list_live_20261006": "web_community",
        }

        for name, owner in expected_owner.items():
            screen = fixture(name)
            for anchor in anchors:
                match = navigator._locate(screen, anchor)
                if anchor == owner:
                    self.assertIsNotNone(
                        match, f"{name} 上本该命中 {anchor} 却没过阈"
                    )
                else:
                    self.assertIsNone(
                        match,
                        f"{name} 上 {anchor} 不该命中（页面会互相串味）",
                    )

    def test_activity_icon_follows_the_button_across_layouts(self):
        navigator = self.navigator([])
        for name, y in (
            ("lobby_activity_updated_live_20261105_1909", 744),
            ("lobby_activity_updated_live_20261105_1942", 744),
            ("lobby_activity_entry_live_20261006", 768),
            ("lobby_activity_badge_live_20261208_205934", 651),
        ):
            with self.subTest(frame=name):
                match = navigator._locate(fixture(name), "lobby_activity")
                self.assertIsNotNone(match)
                self.assertGreaterEqual(match.score, 0.90)
                self.assertLess(abs(match.center[0] - 85), 6)
                self.assertLess(abs(match.center[1] - y), 6)

    def test_badged_activity_entry_is_rescued_by_white_text_candidate(self):
        screen = fixture("lobby_activity_badge_live_20261208_205934")
        screen[583:648, :150] = 0
        match = self.navigator([])._locate(screen, "lobby_activity")
        self.assertIsNotNone(match)
        self.assertGreaterEqual(match.score, 0.90)
        self.assertEqual(match.center, (93, 670))

    def test_the_raised_row_is_invisible_to_the_old_band(self):
        """独立 OpenCV 对照：y=248~1080 的窄区域须低于阈值，现行区域须过阈；不调用被测定位函数自证。"""
        navigator = self.navigator([])
        screen = fixture("activity_menu_raised_live_20261018")
        template = cv2.imread(
            str(
                Path(__file__).resolve().parents[1]
                / "games"
                / "epic7"
                / "templates"
                / "navigation"
                / "activity_more.png"
            )
        )
        self.assertIsNotNone(template, "activity_more 模板缺失")
        template = cv2.cvtColor(template, cv2.COLOR_BGR2RGB)

        def score(region: tuple[int, int, int, int]) -> tuple[float, int]:
            x, y, w, h = region
            roi = screen[y : y + h, x : x + w]
            result = cv2.matchTemplate(roi, template, cv2.TM_CCOEFF_NORMED)
            _, best, _, location = cv2.minMaxLoc(result)
            return float(best), y + location[1]

        old_score, _ = score((0, 248, 420, 832))
        new_score, new_y = score((0, 98, 420, 982))

        # ① 窄区域（上界 248）**够不着**这一行 —— 这就是 12:17 那次判 unknown 的原因。
        self.assertLess(
            old_score,
            0.80,
            f"旧区域居然还能命中（{old_score:.4f}）：夹具或区域有一个已经不是当年的样子了",
        )
        # ② 现区域既能命中、分数也远高于阈值。
        self.assertGreater(new_score, 0.95)
        # ③ 命中位置确实在旧上界**上方** —— 把「往上漂」这个事实钉成数字。
        self.assertLess(new_y, 248, f"这一行应该落在窄区域上界上方，实测 y={new_y}")
        # ④ 实现里那块区域的上界**也必须罩得住**这个命中点。
        # ⚠️ 少了这一条，「有人把区域改回 248」时本用例仍然会绿 —— 因为上面三处
        # 断言用的都是**测试自己写死的坐标**，跟实现没关系。这一条是把测试和实现
        # 拴在一起的那颗钉子：区域上界一旦高于命中位置，这里立刻红。
        band = type(navigator)._REGIONS["activity_more"]
        self.assertLessEqual(
            band[1],
            new_y,
            f"实现的 activity_more 区域上界 y={band[1]} 罩不住这一行（命中在 y={new_y}）",
        )

    def test_selected_state_judgement_survives_the_sliding_glow_orb(self):
        """活动页选中态不得依赖光球动画 web_activity_gate；同位置 (1690,968) 分数 1.0000/0.7282。两个真实变体均须由 activity_more_selected 判页。"""
        navigator = self.navigator([])

        # ⓪ 结构性守卫：**判页函数里不许出现这颗按钮的锚点名**。
        # ⚠️ 为什么要用 AST 而不是「跑一遍看结果」：跑一遍只能证明「今天这几帧
        # 判对了」，而**证明不了「它没参与判页」** —— 某天它在别的帧上恰好与
        # 正确判据同分，测试照样绿，人却已经把它当判据用着了。
        # 这正是记忆里那条教训：「护栏测试要防跑不到的分支，结构性规矩改用 AST 静守」。
        import ast
        import inspect

        import auto_game_unified.games.epic7.navigation as nav_module

        tree = ast.parse(inspect.getsource(nav_module))
        forbidden = "web_activity_gate"
        for node in ast.walk(tree):
            # 只看「函数体」（判页发生在函数里），跳过类属性与注释
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name != "observe":
                continue
            literals = [
                child.value
                for child in ast.walk(node)
                if isinstance(child, ast.Constant) and isinstance(child.value, str)
            ]
            self.assertNotIn(
                forbidden,
                literals,
                f"observe() 里又出现了 {forbidden} —— 它只能当点击目标，"
                "光球会滑动、当判据必炸（2026-10-07 实跑事故）",
            )

        # ① 光球不再决定页面身份
        for name, expected in (
            ("activity_web_promo_live_20261006", "activity_web_promo"),
            ("activity_web_promo_shifted_live_20261007", "activity_web_promo"),
            ("activity_menu_live_20261006", "activity_menu"),
            ("activity_menu_shifted_live_20261007", "activity_menu"),
        ):
            with self.subTest(fixture=name):
                self.assertEqual(expected, navigator.observe(fixture(name)).name)

        # ② 光球那块本身在**同一位置**跨帧分数不一致（这就是它不能当判据的证据）。
        #    三张帧都是「更多精彩活动已选中」的同一页，只有光球位置不同：
        #      10-06 稳定态          → 1.0000
        #      10-07 稳定态          → 0.9716
        #      10-07 光球滑到别处   → **0.7282**（过不了 0.82 ⇒ 当判据必炸）
        #    留着这条断言是为了哪天有人想把它捡回判页时，测试立刻响。
        scores = {}
        for name in (
            "activity_web_promo_live_20261006",
            "activity_web_promo_shifted_live_20261007",
            "activity_web_promo_glow_moved_live_20261007",
        ):
            match = navigator._locate(fixture(name), "web_activity_gate")
            # 光球滑开那帧会返回 None（过不了阈）—— 那正是它不能当判据的原因，
            # 记成 0.0 好让下面的极差断言有个数。
            scores[name] = 0.0 if match is None else match.score
        self.assertGreater(
            max(scores.values()) - min(scores.values()),
            0.20,
            f"「前往活动页」按钮的分数在几帧间几乎没差 {scores} —— "
            "若真如此，说明光球那天恰好没滑动，这条用例的依据需要重新采集",
        )
        # 最关键的一条：光球滑开那一帧**真的过不了阈**。
        self.assertIsNone(
            navigator._locate(
                fixture("activity_web_promo_glow_moved_live_20261007"),
                "web_activity_gate",
            ),
            "光球滑开那帧上 web_activity_gate 竟然过了阈 —— "
            "说明这颗光球已经不再滑动，web_activity_gate 可以捡回判页（"
            "那时请把本测试与 observe() 里的注释一起更新）",
        )

        # 新判据在**三张**选中态帧上都过阈（含转场动画中那帧），未选中帧绝不过阈。
        for name in (
            "activity_web_promo_live_20261006",
            "activity_web_promo_shifted_live_20261007",
            "activity_web_promo_glow_moved_live_20261007",
        ):
            match = navigator._locate(fixture(name), "activity_more_selected")
            self.assertIsNotNone(match, f"{name} 上选中态判据没过阈")
            self.assertGreater(match.score, 0.82)
        for name in (
            "activity_menu_live_20261006",
            "activity_menu_shifted_live_20261007",
        ):
            self.assertIsNone(
                navigator._locate(fixture(name), "activity_more_selected"),
                f"{name} 是未选中态，不该命中选中态判据",
            )

    def test_the_community_plan_goes_through_the_more_activities_row(self):
        """导航计划须先选中更多精彩活动，再点击前往活动页。旧入口图困难反例 0.4024，固定坐标可能落在 D-18 锁卡；activity_more_text_white 正例 1.0000，未选中变体由 _ACTIVITY_ROW_FALLBACKS 处理。"""
        from auto_game_unified.games.epic7.modes import MODE_SPECS

        steps = MODE_SPECS["community"].navigation_plan.steps
        anchors = [step.anchor for step in steps]
        self.assertIn("activity_more", anchors, "「选中更多精彩活动」这一步不见了")

        more = steps[anchors.index("activity_more")]
        self.assertEqual(("activity_web_promo",), more.targets)
        self.assertEqual("activity_column", more.scroll_before_retry)
        self.assertIn(
            "activity_web_promo",
            more.skip_if_observed or (),
            "已经是推广态时必须跳过 —— 再点一下会把选中取消掉",
        )

        # 顺序必须是「先选中那一行，再点右侧按钮」。
        self.assertLess(
            anchors.index("activity_more"),
            anchors.index("web_activity_gate"),
            "「前往活动页」排到了选中那一行前面",
        )
        gate = steps[anchors.index("web_activity_gate")]
        self.assertEqual((1722, 933), gate.fixed_point)
        self.assertIn("web_activity_list", gate.targets)
        self.assertIsNone(
            gate.scroll_before_retry,
            "点按钮那一步不需要滚动兜底（右侧按钮本来就在画面里）",
        )

    def test_the_gate_step_declares_a_fixed_point_instead_of_hunting_the_glow(self):
        """导航第 3 步必须用**固定坐标**点「前往活动页」，不许再靠模板定位。

        那颗按钮上有一团**会滑动的光球**：10-06 罩住「活动」二字 ⇒ 1.0000；
        10-07 滑到右边 ⇒ 同一位置掉到 0.7282 ⇒ 过不了 0.82 ⇒ 抛「缺少导航锚点」
        ⇒ **连点都没点**，整条社区路线进不去（13:37 / 14:55 两次实跑）。
        钉的是 ``NavigationPlan`` 里的**声明**（数据）：声明一没，就地失守。
        """
        from auto_game_unified.games.epic7.modes import MODE_SPECS

        steps = MODE_SPECS["community"].navigation_plan.steps
        gate = next(step for step in steps if step.anchor == "web_activity_gate")
        self.assertIsNotNone(
            gate.fixed_point,
            "光球会滑，模板定位跨天必挂；这一步必须声明固定坐标",
        )

    def test_a_fixed_point_step_clicks_it_without_the_template(self):
        """给了固定坐标 ⇒ 光球滑到哪都点得下去，且点的就是声明的那个点。

        断言两件事，**都是「依据」而不是「结果」**：
        ① 光球滑走那一帧上**不给**固定坐标会抛「缺少导航锚点」（复现真机事故）；
        ② 给了固定坐标就点得下去，且落点 == 声明值（``_click_offset`` 对非
           ``lobby_story`` 的锚点返回 (0,0)，所以落点就是声明的那一对数）。
        """
        from auto_game_unified.games.epic7.modes import MODE_SPECS

        gate = next(
            step
            for step in MODE_SPECS["community"].navigation_plan.steps
            if step.anchor == "web_activity_gate"
        )
        slid = fixture("activity_web_promo_glow_moved_live_20261007")

        with self.subTest(case="没有固定坐标 ⇒ 在这次真机事故帧上模板定位必挂"):
            navigator = self.navigator([slid])
            with self.assertRaisesRegex(RuntimeError, "web_activity_gate"):
                navigator._transition(
                    "activity_web_promo",
                    ("web_activity_list",),
                    "web_activity_gate",
                    "打开网页活动列表",
                    source_screen=capture_replayed_source(navigator, slid),
                )

        with self.subTest(case="给了固定坐标 ⇒ 点得下去，落点就是声明值"):
            clicks: list[tuple[int, int]] = []
            navigator = self.navigator(
                [fixture("web_activity_list_live_20261006")] * 4, clicks=clicks
            )
            navigator._transition(
                "activity_web_promo",
                ("web_activity_list",),
                "web_activity_gate",
                "打开网页活动列表",
                source_screen=capture_replayed_source(navigator, slid),
                fixed_point=gate.fixed_point,
            )
            self.assertEqual([(1722, 933)], clicks)

    def test_activity_menu_row_is_tracked_wherever_the_menu_grows(self):
        """左列入口随活动数量漂移：两张真实帧从 y=460 到 686（+226px），窄区 y=400~580 无法覆盖，模板分数 0.9145。两帧均须识别活动页且定位随行移动。"""
        navigator = self.navigator([])
        region = navigator._REGIONS["activity_more"]

        old = navigator._locate(fixture("activity_menu_live_20261006"), "activity_more")
        new = navigator._locate(
            fixture("activity_menu_shifted_live_20261007"), "activity_more"
        )
        self.assertIsNotNone(old)
        self.assertIsNotNone(new)
        # 区域必须同时罩住两个落点（上沿 ≤ 460、下沿 ≥ 686+48）。
        _, ry, _, rh = region
        self.assertLessEqual(ry, 460, "区域上沿太高，罩不住 10-06 那一行的位置")
        self.assertGreaterEqual(ry + rh, 686 + 48, "区域下沿太低，罩不住 10-07 那一行")
        # 点击点跟着行走（不是被区域固定住）。
        self.assertNotEqual(old.center[1], new.center[1])
        self.assertGreater(new.center[1] - old.center[1], 150)

    def test_the_declared_scan_hook_actually_exists_on_the_navigator(self):
        """每个 scroll_before_retry 声明均须对应 _scan_<名字> 搜索器，逐屏重新识别；构造期核对声明与方法。"""
        from auto_game_unified.games.epic7.modes import MODE_SPECS

        for mode, spec in MODE_SPECS.items():
            plan = spec.navigation_plan
            if plan is None:
                continue
            for step in plan.steps:
                if step.scroll_before_retry is None:
                    continue
                with self.subTest(mode=mode, anchor=step.anchor):
                    self.assertTrue(
                        hasattr(Epic7Navigator, f"_scan_{step.scroll_before_retry}"),
                        f"路线 {mode} 的 [{step.anchor}] 步声明了 "
                        f"scroll_before_retry={step.scroll_before_retry!r}，"
                        f"但 Epic7Navigator 上没有 _scan_{step.scroll_before_retry}",
                    )

    # ---- 活动页左列：页内扫描（2026-10-18 重写）----
    #
    # 这四条用例原来是「滚一屏能不能把那一行拉回来」。那个前提在 2026-10-18 被
    # 用户推翻了：「这个活动我点进去，它可能在任何位置都有可能……可能还要上滑下滑」。
    # 位置**没有上界**，所以判据不能再是位置，只能是扫描。用例也跟着换：
    # 现在钉的是「扫得完、扫得有界、扫不到不瞎点、页面在行不在时还认得出」。

    def _list_with_row_scrolled_away(self, offset: int = 520):
        """合成一帧「列表滚到下面、那一行跑到屏幕上方之外」。

        ⚠️ **只滚列表区**（``ACTIVITY_COLUMN_Y0``~``Y1``），**不滚顶栏**。
        如果把整条左列（包含顶部栏）一起 ``np.roll``，那等于把「‹ 活动」横幅
        也一起滚了 —— 真机上列表滚动时顶栏一动不动，那种画面**不存在**。
        而新的页面判据（``activity_page_shell``）就在顶栏里，所以这一条细节
        决定了用例到底在测真机还是测幻觉。
        """
        from auto_game_unified.games.epic7.activity_column import (
            ACTIVITY_COLUMN_Y0,
            ACTIVITY_COLUMN_Y1,
        )

        frame = game_pixels(fixture("activity_menu_raised_live_20261018")).copy()
        band = frame[ACTIVITY_COLUMN_Y0:ACTIVITY_COLUMN_Y1, 0:430].copy()
        # ⚠️ **不能用 ``np.roll``**（原来那两条用例就是栽在这儿的）：``roll`` 会把
        # 顶上被推出画面的那些行**从底部卷回来**，于是「已经滚走的行」在合成帧上
        # 又出现在 y≈702 ⇒ 用例自以为复现了事故，其实那一行一直在画面里，
        # 断言就变成了一句空话。这里改成「整体上移 + 底部补最后一行」。
        shifted = np.empty_like(band)
        shifted[:-offset] = band[offset:]
        shifted[-offset:] = band[-1]
        frame[ACTIVITY_COLUMN_Y0:ACTIVITY_COLUMN_Y1, 0:430] = shifted
        return frame

    def _scan_navigator(self, screens, swipes, clicks, logs, backs=None):
        """回放序列及滑动、点击记录；序列耗尽重复末帧。可选 backs 记录返回动作，不传时为空操作。"""
        images = list(screens)
        sent: list = []

        def capture():
            if images:
                sent.append(images.pop(0))
            return sent[-1]

        runtime = Runtime(
            capture,
            clicks.append,
            emit=logs.append,
            back=(lambda: backs.append(1)) if backs is not None else (lambda: None),
            swipe=lambda *args, **kwargs: swipes.append((args, kwargs)),
        )
        return Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            runtime,
            sleep=lambda _: None,
            transition_frames=6,
        )

    def test_the_row_off_the_top_is_still_the_activity_page(self):
        """活动入口移出画面时仍由页面骨架识别 activity_menu。独立匹配证明 activity_more 未命中、observe 判页正确且骨架分数有余量。"""
        frame = self._list_with_row_scrolled_away()
        navigator = self.navigator([])

        row = navigator._locate(frame, "activity_more")
        self.assertIsNone(
            row, "这一帧上居然还找得到那一行 —— 用例没复现出事故场景"
        )

        observation = navigator.observe(frame)
        self.assertEqual(
            "activity_menu",
            observation.name,
            "那一行滚出视野后整页判成了别的 —— 页内扫描在生产上永远走不到",
        )
        self.assertGreaterEqual(
            observation.confidence,
            0.90,
            f"骨架分数只到 {observation.confidence:.4f}，贴着阈值过的不算稳",
        )

    def test_the_shell_anchor_tells_the_activity_page_apart(self):
        """骨架锚点必须**只在**活动页过阈 —— 它是判页的唯一依据，不能含糊。

        正样本：三张活动页（含 10-18 漂移帧、10-07 下移帧）；
        负样本：大厅 / 赛季页 / 竞技场 / 战斗第三页 —— 这些页面上都有左上角
        返回箭头，所以**箭头本身不能当判据**（全库实测那里全是 1.0000）。
        """
        navigator = self.navigator([])
        positive = {
            "activity_menu_live_20261006": 0.90,
            "activity_menu_shifted_live_20261007": 0.90,
            "activity_menu_raised_live_20261018": 0.90,
        }
        for name, threshold in positive.items():
            frame = fixture(name)
            with self.subTest(case=f"活动页 {name}"):
                match = navigator._locate(frame, "activity_page_shell", threshold)
                self.assertIsNotNone(match, f"{name} 上骨架没过阈")
                self.assertEqual(
                    "activity_menu",
                    navigator.observe(frame).name,
                    f"{name} 没被判成活动页",
                )

        for name in ("lobby", "expedition_season_menu", "arena_mode",
                     "battle_menu_third_tab_20261012"):
            frame = fixture(name)
            with self.subTest(case=f"其它页 {name}"):
                match = navigator._locate(frame, "activity_page_shell", 0.90)
                self.assertIsNone(
                    match,
                    f"{name} 上骨架也过了阈，会把别的页面判成活动页",
                )

    def test_the_blue_ui_activity_page_is_recognized_too(self):
        """活动页换成蓝底面板之后**仍然认得出** —— 靠的是第二个候选，不是运气。

        现场（``epic7_community.log``）：10-29 19:18 与 10-30 08:23 两次社区签到 ✗。
        点进活动页后判「画面已静止但仍认不出是哪一页」，干等 2 分钟、重试一次仍认不出，
        最后报「导航开始前应处于[大厅]」—— 它压根还停在活动页里。**每次都必然发生。**

        根因：旧骨架取的是米黄横幅那一条，新版页面根本没有那块 ⇒ 实测 0.6063（阈 0.90）。

        ⚠️ 前提断言（少了它这条会变成假绿）：旧模板在这张帧上**确实**不过阈。
        否则「加第二个候选」就是没必要的冗余，这张帧也证明不了那次事故。
        """
        frame = fixture("activity_menu_blue_ui_live_20261030")
        navigator = self.navigator([])

        self.assertIsNone(
            find_template(
                frame,
                navigator.templates.activity_page_shell[0],
                0.90,
                region=navigator._REGIONS["activity_page_shell"],
                reference_size=REFERENCE_SIZE,
            ),
            "前提变了：旧骨架在新版活动页上已经过阈，这条测试证明不了「必须加候选」",
        )

        observation = navigator.observe(frame)
        # 2026-11-22：这一帧上「更多精彩活动」是**选中态**（蓝底白字）⇒ 正确的身份
        # 是推广态（右侧已经有「前往活动页」）。此前认不出那一行（旧模板 0.6242），
        # 才退化成 ``activity_menu``；白字候选上线后判得更准。
        # 这条测试要的「新版活动页不再 unknown」不变，两个身份都算认出来。
        self.assertIn(
            observation.name,
            ("activity_menu", "activity_web_promo"),
            f"新版活动页没被判成活动页（判成了 {observation.name}）",
        )
        self.assertGreaterEqual(
            observation.confidence,
            0.90,
            f"新版骨架分数只到 {observation.confidence:.4f}，贴着阈值过的不算稳",
        )

    def test_the_page_scan_is_bounded_and_never_guesses(self):
        """上下扫满预算仍然找不到 ⇒ **报错收手**：不许无限扫，更不许蒙着点。

        断言的是**依据**：① 滑动次数正好等于声明预算（每方向
        ``ACTIVITY_SCROLL_LIMIT_PER_DIRECTION``，反方向双倍）；
        ② 一下都没点；③ 抛出的文案里点名了扫过几屏。
        """
        from auto_game_unified.games.epic7.activity_column import (
            ACTIVITY_SCROLL_LIMIT_PER_DIRECTION,
        )

        logs: list[str] = []
        swipes: list[tuple] = []
        clicks: list[tuple] = []
        backs: list[int] = []
        # 每一帧都是「那一行在画面之上」⇒ 扫多少次都不会出现。
        stuck = self._list_with_row_scrolled_away()
        navigator = self._scan_navigator(
            [stuck] * 60, swipes, clicks, logs, backs
        )
        budget = ACTIVITY_SCROLL_LIMIT_PER_DIRECTION * 3

        with self.assertRaisesRegex(RuntimeError, "缺少导航锚点") as ctx:
            # ⚠️ **不传 source_screen** —— 生产路径就是这样调的。
            navigator._transition(
                "activity_menu",
                ("activity_web_promo",),
                "activity_more",
                "选中「更多精彩活动」",
                scroll_before_retry="activity_column",
            )

        self.assertEqual(
            [], clicks, "扫不到的时候居然还点下去了 —— 这是最危险的一种「成功」"
        )
        self.assertEqual(
            budget,
            len(swipes),
            f"滑动次数不是声明的预算 {budget}（两个方向各计入）",
        )
        self.assertEqual(
            1,
            len(backs),
            f"扫完仍找不到时应当**只**退一层，实际按了 {len(backs)} 次返回",
        )
        self.assertIn(
            f"{budget} 屏",
            str(ctx.exception),
            f"报错文案没说扫过几屏，事后查不到底：{ctx.exception}",
        )

    def test_a_detail_page_backs_off_once_and_names_where_it_landed(self):
        """活动详情子列表无更多精彩活动时，有界扫描后只退一层并重新判页；若落到其他页须报告页面身份，且不得猜测点击。"""
        detail = fixture("activity_menu_detail_live_20261030")
        lobby = current_lobby()
        # 前 12 帧是详情页（扫描期间画面不会动），退完之后变成大厅。
        swipes: list[tuple] = []
        clicks: list[tuple] = []
        logs: list[str] = []
        backs: list[int] = []
        navigator = self._scan_navigator(
            [detail] * 12 + [lobby] * 12, swipes, clicks, logs, backs
        )

        with self.assertRaises(RuntimeError) as caught:
            navigator._transition(
                "activity_menu",
                ("activity_web_promo",),
                "activity_more",
                "选中「更多精彩活动」",
                source_screen=capture_replayed_source(navigator, detail),
                scroll_before_retry="activity_column",
            )

        self.assertEqual(1, len(backs), f"应当只退一层，实际按了 {len(backs)} 次返回")
        self.assertEqual([], clicks, "退一层之前不该点任何地方")
        self.assertIn(
            "识别到[大厅]",
            str(caught.exception),
            f"报错没点名退到了哪一页，事后查不到底：{caught.exception}",
        )

    def test_the_scan_finds_the_row_after_one_scroll(self):
        """扫描**真的有用**：那一行不在画面里时，滑一屏就能把它找回来。

        构造：先给 8 帧「那一行在画面之上」的合成帧 —— 前 4 帧会被两次
        ``_wait_for_page``（各要「连续 2 帧稳定」）吃掉，剩下的才是扫描的取景；
        之后一直给**原始**那帧（= 滚回列表头之后它又出现在画面里）。

        断言的都是**依据**：① 确实滑过；② 点击落点**在原始帧那一行上**
        （期望值用裸 matcher 独立算，不调被测函数）。
        不断言「转场成功」：假帧不会因为点了一下就真换页。
        """
        logs: list[str] = []
        swipes: list[tuple] = []
        clicks: list[tuple] = []
        away = self._list_with_row_scrolled_away()
        revealed = game_pixels(fixture("activity_menu_raised_live_20261018"))
        navigator = self._scan_navigator(
            [away] * 8 + [revealed] * 60, swipes, clicks, logs,
        )

        try:
            navigator._transition(
                "activity_menu",
                ("activity_web_promo",),
                "activity_more",
                "选中「更多精彩活动」",
                scroll_before_retry="activity_column",
            )
        except RuntimeError:
            pass  # 假帧不换页 ⇒ 最终失败是模型偏差，扫描该做的已经做完了

        self.assertGreaterEqual(len(swipes), 1, "压根没滑：扫描没接到线上")
        self.assertTrue(
            any("上下扫" in line for line in logs),
            f"日志里没有扫描的记账行；实际：{logs}",
        )
        self.assertGreaterEqual(len(clicks), 1, "扫完之后没有再去找：扫描没把路接上")

        expected = find_template(
            revealed,
            load_template(str(TEMPLATES / "navigation" / "activity_more.png")),
            0.82,
            region=(0, 98, 420, 982),
        )
        self.assertIsNotNone(expected, "恢复帧本身就没过阈，用例前提不成立")
        self.assertEqual(
            expected.center,
            clicks[0],
            f"点歪了：落点 {clicks[0]} 不在恢复后那一行 {expected.center} 上",
        )

    def test_the_scan_skips_the_click_when_the_row_is_already_selected(self):
        """扫描看到的是**选中态**那一行 ⇒ 目标态已经达成 ⇒ **绝不点**。

        ⚠️ 这一条是**新判据带来的新风险**的护栏：页面骨架分不出「未选中 / 选中」
        两个态（同一块横幅），而列表滚走时行模板也看不见 ⇒ 唯一能分辨的机会
        就在扫描里。如果扫描只会找 ``activity_more``，那「已经是选中态」会被
        判成「找不到」⇒ 整条路线失败；如果收手时不加判断就点，**点一下会把选中
        取消掉** —— 两种都错，所以这里把「认出选中态 ⇒ 跳过点击」钉死。
        """
        logs: list[str] = []
        swipes: list[tuple] = []
        clicks: list[tuple] = []
        # 10-06 的选中态帧：那一行是橙底白字 ⇒ ``activity_more`` 只有 0.25~0.34。
        selected = fixture("activity_web_promo_live_20261006")
        navigator = self._scan_navigator(
            [selected] * 30, swipes, clicks, logs
        )

        screen, match, reached = navigator._scan_activity_column(
            "activity_more", ("activity_web_promo",), "activity_menu", "选中"
        )
        self.assertTrue(reached, "认出选中态时没报「目标态已达成」")
        self.assertIsNone(match)
        self.assertIsNotNone(screen)

        # 同样的画面，但这一趟要去的不是那一态 ⇒ 不许谎报「已达成」。
        from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed

        with self.assertRaisesRegex(SceneEvidenceUnconfirmed, "活动页扫描期间页面身份变化"):
            navigator._scan_activity_column(
                "activity_more", ("web_activity_list",), "activity_menu", "选中"
            )
        self.assertEqual([], clicks)
        self.assertEqual([], swipes)

    def test_blue_selected_row_is_recognized_and_never_clicked_again(self):
        """蓝底选中态已显示前往活动页；米黄底原样 0.6189、单白字候选 0.8631，均未过阈。须识别 activity_web_promo，独立验证原样不过阈、白掩膜候选命中，扫描确认目标已达成且不发点击。"""
        frame = fixture("activity_web_promo_blue_selected_live_20261123")
        navigator = self.navigator([frame] * 30)

        self.assertEqual("activity_web_promo", navigator.observe(frame).name)
        match = navigator._locate(frame, "activity_more_selected")
        self.assertIsNotNone(match, "新版蓝底选中态仍认不出")
        self.assertGreater(match.score, 0.90)

        raw = matcher.locate_with_fallback(
            "activity_more_selected",
            frame,
            navigator.templates.activity_more_selected,
            0.0,
            region=navigator._REGIONS["activity_more_selected"],
            reference_size=REFERENCE_SIZE,
            mode=matcher.MATCH_MODE_RAW,
        )
        self.assertIsNotNone(raw)
        self.assertLess(
            raw.score, 0.82, "原样本来就能过阈 —— 本用例没证明白掩膜候选的价值"
        )

        logs: list[str] = []
        swipes: list[tuple] = []
        clicks: list[tuple] = []
        scan = self._scan_navigator([frame] * 30, swipes, clicks, logs)
        _screen, found, reached = scan._scan_activity_column(
            "activity_more", ("activity_web_promo",), "activity_menu", "选中"
        )
        self.assertTrue(reached, "已选中却没报「目标态已达成」")
        self.assertIsNone(found, "已达成就别再给点击目标")
        self.assertEqual([], clicks, "对已选中的行又点了一下，会把选中取消")

    def test_the_activity_scroll_gestures_stay_inside_the_column(self):
        """两个方向的滑动都必须落在**左列文字**上、且在列表可见区内。

        ⚠️ 与竖屏信息流那条护栏（``SCROLL_GUTTER_X``）取向**不同**：左列**没有**
        一条干净的白边可躲 —— 实测 x=15/30/60/90/120 的彩色占比都是 0.17~0.24，
        整列橙底加装饰。所以这里的选择不是「躲到干净的地方」，而是**退化成点击时
        点到什么**：落在活动名那行文字上只会切换选中项（无害可恢复），落在右侧
        就会打开别的东西。

        断言：① x 在左列内、贴住文字列（30~200）；② 两个方向的 y 都在列表可见区
        （``ACTIVITY_COLUMN_Y0``~``Y1``）里 —— 滑到顶栏或屏幕边缘外会让手势落空；
        ③ 两个方向**相反**（同向等于只扫了一半，另一半永远到不了）。
        """
        from auto_game_unified.games.epic7.activity_column import (
            ACTIVITY_COLUMN_X1,
            ACTIVITY_COLUMN_Y0,
            ACTIVITY_COLUMN_Y1,
            ACTIVITY_SCROLL_END_Y,
            ACTIVITY_SCROLL_START_Y,
            ACTIVITY_SCROLL_TAIL_END_Y,
            ACTIVITY_SCROLL_TAIL_START_Y,
            ACTIVITY_SCROLL_X,
        )

        self.assertGreaterEqual(ACTIVITY_SCROLL_X, 30, "起点跑到最左边那条装饰带上了")
        self.assertLessEqual(
            ACTIVITY_SCROLL_X,
            200,
            "起点跑到左列外面了 —— 退化成点击时会点到右侧内容",
        )
        self.assertLess(ACTIVITY_SCROLL_X, ACTIVITY_COLUMN_X1, "起点没落在左列范围里")

        for label, start_y, end_y in (
            ("回列表头", ACTIVITY_SCROLL_START_Y, ACTIVITY_SCROLL_END_Y),
            ("往列表尾部", ACTIVITY_SCROLL_TAIL_START_Y, ACTIVITY_SCROLL_TAIL_END_Y),
        ):
            with self.subTest(direction=label):
                for y in (start_y, end_y):
                    self.assertGreaterEqual(
                        y, ACTIVITY_COLUMN_Y0, f"{label} 的 y={y} 滑到顶栏上去了"
                    )
                    self.assertLessEqual(
                        y, ACTIVITY_COLUMN_Y1, f"{label} 的 y={y} 滑出屏幕了"
                    )
                self.assertNotEqual(
                    start_y, end_y, f"{label} 的起终点相同，这一下什么都不做"
                )

        self.assertLess(
            ACTIVITY_SCROLL_START_Y,
            ACTIVITY_SCROLL_END_Y,
            "回列表头那一下的方向应该是「手指往下拖」（内容下移，露出上面的行）",
        )
        self.assertGreater(
            ACTIVITY_SCROLL_TAIL_START_Y,
            ACTIVITY_SCROLL_TAIL_END_Y,
            "两个方向必须相反，否则等于只扫了一半",
        )

        # ⚠️ 这套扫描**唯一**的硬几何约束：步长必须**小于**搜索带高度。
        # 否则会造出「漏行」—— 某一行正好从带子上沿被滑过去，前后两次取景都没罩住它，
        # 而在真机上「漏行」的表现和「入口不见了」一模一样，查起来极难。
        # 现在 940 的带高配 400 的步长，相邻两次取景重叠 540px，怎么滑都漏不掉。
        self.assertLess(
            ACTIVITY_SCROLL_STEP,
            ACTIVITY_COLUMN_Y1 - ACTIVITY_COLUMN_Y0,
            "步长不能大于等于搜索带高度，否则会漏行：某一行正好从带上沿滑过去，两次取景都没看见",
        )


    def test_missing_community_anchor_fails_closed(self):
        """必要锚点及相对状态素材缺失时，构造期必须报错并点名。"""
        from dataclasses import replace

        for anchor in (
            "lobby_activity",
            "activity_more",
            "activity_more_selected",
            "activity_more_row_label",
            "activity_more_selected_arrow",
            "activity_web_entry_label",
            "activity_web_entry_fold_arrow",
            "activity_web_entry_expanded_arrow",
            "web_activity_gate",
            "web_community",
        ):
            with self.subTest(anchor=anchor):
                broken = replace(
                    build_navigation_templates(TEMPLATES), **{anchor: None}
                )
                runtime = Runtime(lambda: fixture("lobby"), lambda _: None)
                with self.assertRaisesRegex(ValueError, anchor):
                    Epic7Navigator(broken, runtime, sleep=lambda _: None)

    def test_classifies_a_story_only_stage_as_story_ready(self):
        navigator = self.navigator([])
        screen = cv2.cvtColor(
            cv2.imread(
                str(
                    ROOT
                    / "tests"
                    / "fixtures"
                    / "epic7_story"
                    / "story_watch_ready_live_20260810.png"
                )
            ),
            cv2.COLOR_BGR2RGB,
        )

        self.assertEqual("story_ready", navigator.observe(screen).name)

    def test_classifies_latest_episode4_story_page_as_story_ready(self):
        navigator = self.navigator([])

        observation = navigator.observe(fixture("story_watch_ep4"))

        self.assertEqual("story_ready", observation.name)

    def test_classifies_live_story_playback_during_startup_recovery(self):
        navigator = self.navigator([])

        observation = navigator.observe(fixture("story_playing_live_20260813"))

        self.assertEqual("story_playing", observation.name)

    def test_classifies_live_story_skip_confirmation_as_story_not_exit(self):
        navigator = self.navigator([])

        observation = navigator.observe(
            story_fixture("skip_confirm_persisted_live_20260813")
        )

        self.assertEqual("story_skip_confirm", observation.name)

    def test_shop_refresh_confirmation_never_offers_a_story_skip_during_recovery(self):
        confirm_path = (
            Path(__file__).parent / "fixtures" / "epic7_shop_refresh" / "refresh_confirm_live.png"
        )
        screen = load_template(str(confirm_path))

        for backend in ("emulator", "pc"):
            with self.subTest(backend=backend), matcher.matching_backend(backend):
                navigator = self.navigator([])
                self.assertNotEqual("story_skip_confirm", navigator.observe(screen).name)

    def test_return_home_finishes_story_skip_before_using_game_back(self):
        clicks: list[tuple[int, int]] = []
        backs: list[bool] = []
        playing = fixture("story_playing_live_20260813")
        confirm = story_fixture("skip_confirm_persisted_live_20260813")
        navigator = self.navigator(
            [
                playing,
                playing,
                confirm,
                confirm,
                current_story_destination(),
                current_story_destination(),
                current_lobby(),
                current_lobby(),
            ],
            clicks=clicks,
            backs=backs,
        )

        navigator.return_home()

        # 前两下是「跳过剧情」（跳过按钮 + 跳过确认）；**之后不许点页内返回箭头** ——
        # 一律按 ESC 是用户 2026-09-25 定的口径。
        self.assertGreaterEqual(len(clicks), 2)
        self.assertGreater(clicks[0][0], 1700)
        self.assertGreater(clicks[1][0], 850)
        self.assertFalse(
            any(x <= 120 and y <= 160 for x, y in clicks),
            f"跳完剧情又去点页内返回箭头了：{clicks}",
        )

    def test_story_navigation_confirms_latest_episode4_destination(self):
        clicks: list[tuple[int, int]] = []
        navigator = self.navigator(
            [fixture("story_watch_ep4")] * 12,
            clicks=clicks,
        )

        navigator.navigate("story", lobby_screen=capture_replayed_source(navigator, current_lobby()))

        self.assertEqual([(1789, 275)], clicks)

    def test_navigation_uses_the_shared_story_watch_score(self):
        navigator = self.navigator([])
        screen = fixture("story_watch_ep4")

        shared = story_module.find_watch_story_button(
            screen, navigator.templates.story_watch
        )
        observation = navigator.observe(screen)

        self.assertIsNotNone(shared)
        self.assertAlmostEqual(shared.score, observation.confidence, places=6)

    def test_classifies_the_updated_battle_stage_as_story_ready(self):
        navigator = self.navigator([])
        screen = cv2.cvtColor(
            cv2.imread(
                str(
                    ROOT
                    / "tests"
                    / "fixtures"
                    / "epic7_story"
                    / "stage_battle_ready_updated.png"
                )
            ),
            cv2.COLOR_BGR2RGB,
        )

        self.assertEqual("story_ready", navigator.observe(screen).name)

    def test_classifies_episode5_prepare_battle_without_background(self):
        navigator = self.navigator([])
        screen = cv2.cvtColor(
            cv2.imread(
                str(
                    ROOT
                    / "tests"
                    / "fixtures"
                    / "epic7_story"
                    / "stage_prepare_battle_ep5.png"
                )
            ),
            cv2.COLOR_BGR2RGB,
        )

        self.assertEqual("story_ready", navigator.observe(screen).name)

    def test_lobby_classification_does_not_depend_on_dynamic_profile_progress(self):
        navigator = self.navigator([])
        lobby = current_lobby().copy()
        lobby[0:148, 0:500] = 0

        self.assertEqual("lobby", navigator.observe(lobby).name)

    def test_return_home_cancels_visible_exit_dialog_after_two_frames(self):
        clicks: list[tuple[int, int]] = []
        navigator = self.navigator(
            [fixture("exit_dialog"), fixture("exit_dialog"), fixture("lobby"), fixture("lobby")],
            clicks=clicks,
        )

        navigator.return_home()

        self.assertEqual([(799, 689)], clicks)

    def test_return_home_cancels_updated_exit_dialog_after_two_frames(self):
        clicks: list[tuple[int, int]] = []
        navigator = self.navigator(
            [
                fixture("exit_dialog_updated"),
                fixture("exit_dialog_updated"),
                current_lobby(),
                current_lobby(),
            ],
            clicks=clicks,
        )

        navigator.return_home()

        self.assertEqual([(798, 689)], clicks)

    def test_cancelled_exit_dialog_waits_for_lobby_without_another_back(self):
        backs: list[bool] = []
        unknown = story_fixture("stage_battle_ready_updated").copy()
        unknown[878:1080, 1450:1920] = 0
        navigator = self.navigator(
            [
                fixture("exit_dialog_updated"),
                fixture("exit_dialog_updated"),
                unknown,
                unknown,
                current_lobby(),
                current_lobby(),
            ],
            backs=backs,
        )

        navigator.return_home()

        self.assertEqual([], backs)

    def test_unknown_page_never_clicks_the_screen_centre(self):
        """回大厅遇未知页面仅按契约进行 ESC 兜底，不猜测中央点击。"""
        clicks: list[tuple[int, int]] = []
        backs: list[bool] = []
        unknown = story_fixture("stage_battle_ready_updated").copy()
        # Remove the known stage button so this remains a valid but unknown game frame.
        unknown[878:1080, 1450:1920] = 0
        navigator = self.navigator(
            [unknown] * 11 + [current_lobby(), current_lobby()],
            clicks=clicks,
            backs=backs,
        )

        navigator.return_home()

        self.assertFalse(
            any(900 <= x <= 1100 and 448 <= y <= 598 for x, y in clicks),
            f"认不出的页面上点了屏幕中央：{clicks}",
        )

    def test_story_ready_does_not_click_the_in_page_back_arrow(self):
        """关卡页回大厅使用 ESC，不以固定坐标点击页内返回箭头。"""
        clicks: list[tuple[int, int]] = []
        backs: list[bool] = []
        navigator = self.navigator(
            [
                current_story_destination(), current_story_destination(),
                current_lobby(), current_lobby(),
            ],
            clicks=clicks,
            backs=backs,
        )

        navigator.return_home()

        self.assertFalse(
            any(x <= 120 and y <= 160 for x, y in clicks),
            f"关卡页上点了页内返回箭头：{clicks}",
        )

    def test_a_stuck_page_stops_instead_of_pressing_esc_forever(self):
        """怎么退都退不动 ⇒ **报错收场**，不许把 ESC 按满预算还继续磨。

        这是老流程「返回无效就停」那条规矩的 v2 版本：老流程是「没有页内箭头就
        报错」，v2 一律按 ESC，所以判据变成「按了也没用 ⇒ 报错」。
        守的是同一件事 —— **别把一个没用的动作重复到上限**。
        """
        clicks: list[tuple[int, int]] = []
        backs: list[bool] = []
        logs: list[str] = []
        stuck = fixture("expedition_battle_menu")
        navigator = self.clocked_navigator(
            lambda: stuck, clicks=clicks, backs=backs, logs=logs
        )

        with self.assertRaisesRegex(RuntimeError, "返回首页失败"):
            navigator.return_home()

        # 「按满 8 次」是上限，不是目标：这里必须**远小于** 8 就认输。
        self.assertLess(len(backs), 8, f"卡住的页面上把 ESC 按满了：{len(backs)} 次")

    def test_ineffective_navigation_click_is_retried_after_the_verify_window(self):
        """导航输入未生效时按点击验收窗口重试，而非等待完整转场预算；反例坐标 (82,521)，重复等待曾达 92 秒。测试序列 48 帧约 24 秒。"""
        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        click_times: list[float] = []
        clock = [0.0]

        def sleep(seconds: float):
            clock[0] += seconds

        def click(point):
            clicks.append(point)
            click_times.append(clock[0])

        lobby = fixture("lobby")
        arena_mode = fixture("arena_mode")
        arena_list = fixture("arena_list")

        def capture():
            if len(clicks) <= 1:
                return lobby  # 第一次点击之后：页面没动
            if len(clicks) == 2:
                return arena_mode  # 第二次点击才真的换了页
            return arena_list

        runtime = Runtime(
            capture,
            click,
            back=lambda: None,
            emit=logs.append,
            monotonic=lambda: clock[0],
        )
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            runtime,
            sleep=sleep,
            poll_seconds=0.5,
            transition_frames=48,
        )

        navigator.navigate("arena", lobby_screen=capture_replayed_source(navigator, lobby))

        self.assertEqual(3, len(clicks))
        self.assertTrue(any("点击验收=无效" in log for log in logs))
        self.assertTrue(any("点击验收=生效" in log for log in logs))
        gap = click_times[1] - click_times[0]
        self.assertGreaterEqual(gap, 5.0)
        self.assertLess(gap, 6.0)

    def test_repeated_ineffective_clicks_probe_the_input_channel_once(self):
        """连续两次无效输入后补一次模拟器输入通道自检，仅在第二次重试触发，以区分通道故障与游戏未响应。"""
        clicks: list[tuple[int, int]] = []
        probes: list[int] = []
        logs: list[str] = []
        clock = [0.0]

        def sleep(seconds: float):
            clock[0] += seconds

        lobby = current_lobby()
        runtime = Runtime(
            lambda: lobby,  # 画面永远不动：怎么点都停在原页
            clicks.append,
            back=lambda: None,
            emit=logs.append,
            monotonic=lambda: clock[0],
            input_channel_probe=lambda: probes.append(1),
        )
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            runtime,
            sleep=sleep,
            poll_seconds=0.5,
            transition_frames=48,
        )

        with self.assertRaisesRegex(RuntimeError, "导航转场"):
            navigator.navigate("arena", lobby_screen=capture_replayed_source(navigator, lobby))

        self.assertTrue(any("点击验收=无效" in log for log in logs))
        self.assertEqual(1, len(probes), f"通道自检应只补一次，实际 {len(probes)} 次")

    def test_navigation_does_not_reclick_when_input_probe_finishes_on_target(self):
        clock = [0.0]
        clicks = []
        probes = []
        lobby, target = current_lobby(), current_story_destination()

        def probe():
            probes.append(clock[0])
            clock[0] += 3.0

        runtime = Runtime(
            lambda: target if probes else lobby,
            clicks.append, emit=lambda _: None, monotonic=lambda: clock[0],
            input_channel_probe=probe,
        )
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES), runtime,
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
            poll_seconds=0.5,
        )
        reached = navigator._transition(
            "lobby", "story_ready", "lobby_story", "open-story", source_screen=capture_replayed_source(navigator, lobby)
        )
        self.assertIs(reached, target)
        self.assertEqual(2, len(clicks))
        self.assertEqual(1, len(probes))

    def test_navigation_four_click_budget_and_last_observation_window(self):
        clock = [0.0]
        times = []
        lobby = current_lobby()
        runtime = Runtime(
            lambda: lobby,
            lambda point: times.append(clock[0]),
            emit=lambda _: None,
            monotonic=lambda: clock[0],
        )
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES), runtime,
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
            poll_seconds=0.5,
        )
        with self.assertRaisesRegex(RuntimeError, "导航转场"):
            navigator._transition("lobby", "story_ready", "lobby_story", "open-story", source_screen=capture_replayed_source(navigator, lobby))
        self.assertEqual([0.0, 5.0, 10.5, 15.5], times)
        self.assertEqual(60.5, clock[0])

    def test_navigation_accepts_late_target_after_last_click(self):
        clock = [0.0]
        times = []
        lobby = current_lobby()
        target = current_story_destination()
        runtime = Runtime(
            lambda: target if clock[0] >= 35.0 else lobby,
            lambda point: times.append(clock[0]),
            emit=lambda _: None,
            monotonic=lambda: clock[0],
        )
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES), runtime,
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
            poll_seconds=0.5,
        )
        navigator._transition(
            "lobby", "story_ready", "lobby_story", "open-story", source_screen=capture_replayed_source(navigator, lobby)
        )
        self.assertEqual([0.0, 5.0, 10.5, 15.5], times)
        self.assertEqual(35.5, clock[0])

    def test_navigation_does_not_replay_cached_source_after_exit(self):
        clock = [0.0]
        clicks = []
        lobby = current_lobby()
        other = fixture("arena_mode_regular_rank_20261005")
        frames = iter([lobby, other, other] + [lobby] * 70)
        runtime = Runtime(
            lambda: next(frames, lobby), clicks.append, emit=lambda _: None,
            monotonic=lambda: clock[0],
        )
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES), runtime,
            sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
            poll_seconds=0.5,
        )
        with self.assertRaisesRegex(RuntimeError, "导航转场"):
            navigator._transition("lobby", "story_ready", "lobby_story", "open-story", source_screen=capture_replayed_source(navigator, lobby))
        self.assertEqual(1, len(clicks))
        self.assertEqual(45.0, clock[0])

    def test_absent_input_channel_probe_is_silently_skipped(self):
        """没装配探针时（干跑 / 测试替身）自检静默跳过，不抛错、不改变行为。"""
        screen = fixture("lobby")
        runtime = Runtime(
            lambda: screen,
            lambda point: None,
            dry_run=True,
        )

        runtime.ensure_input_channel()  # 不抛异常即通过

    def test_story_navigation_confirms_destination_before_returning(self):
        clicks: list[tuple[int, int]] = []
        navigator = self.navigator(
            [current_lobby(), current_lobby(), current_story_destination(), current_story_destination()],
            clicks=clicks,
        )

        navigator.navigate("story")

        self.assertEqual([(1789, 275)], clicks)

    def test_navigation_transition_never_clicks_a_static_unknown_screen(self):
        """转场遇静止未知页面只等待有效证据，不猜测中央坐标。"""
        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        unknown = story_fixture("stage_battle_ready_updated").copy()
        unknown[878:1080, 1450:1920] = 0
        navigator = self.navigator(
            [unknown] * 7 + [current_story_destination(), current_story_destination()],
            clicks=clicks,
            logs=logs,
        )

        navigator.navigate("story", lobby_screen=capture_replayed_source(navigator, current_lobby()))

        self.assertEqual([(1789, 275)], clicks)
        self.assertTrue(any("不点任何地方" in log for log in logs))

    def test_story_navigation_accepts_the_animated_updated_lobby_anchor(self):
        clicks: list[tuple[int, int]] = []
        navigator = self.navigator(
            [current_story_destination(), current_story_destination()],
            clicks=clicks,
        )

        navigator.navigate("story", lobby_screen=capture_replayed_source(navigator, fixture("lobby_animated_updated")))

        self.assertEqual(1, len(clicks))

    def test_dark_portrait_lobby_is_recognized_by_the_white_text_candidate(self):
        """大厅背景变体：原样 lobby_story 0.93→0.84（阈 0.80）；紧白字 Episode 在紫黑、木桌及动画三帧上为 1.00/1.00/0.93。标定全库 18 张超过 0.90 的帧均为大厅；同时验证非大厅排他。"""
        navigator = self.navigator([])
        for lobby_fixture in (
            "lobby_dark_portrait_live_20261121",
            "lobby",
            "lobby_animated_updated",
        ):
            self.assertEqual(
                "lobby", navigator.observe(fixture(lobby_fixture)).name
            )
        for other in ("arena_mode", "story_stage"):
            self.assertNotEqual("lobby", navigator.observe(fixture(other)).name)

    def test_lobby_story_click_anchor_falls_back_to_white_text(self):
        """无 New Story 角标真实帧 20261122_114740：含角标的 310x60 模板得分 0.7630（阈 0.80）。白字候选须支持导航定位，落点在 Episode 按钮内，并保持原样夹具路径及观赏模式行为。"""
        navigator = self.navigator([])

        failed = fixture("lobby_no_newstory_badge_live_20261122")
        match = navigator._locate(failed, "lobby_story")
        self.assertIsNotNone(match)
        self.assertGreaterEqual(match.score, 0.90)
        offset = navigator._click_offset("lobby_story")
        click = (match.center[0] + offset[0], match.center[1] + offset[1])
        # 落点必须仍落在白字判据框内（ Episode 按钮），不能因为兜底点偏。
        self.assertTrue(1684 <= click[0] <= 1854 and 259 <= click[1] <= 319, click)

        # 老路径不变：原样能认出来的帧仍走原样，分数与落点和从前一致。
        recorded = fixture("lobby")
        original_match = navigator._locate(recorded, "lobby_story")
        self.assertIsNotNone(original_match)
        self.assertGreaterEqual(original_match.score, 0.99)
        self.assertEqual((1744, 289), original_match.center)

        # 观赏模式整屏无 UI，不该被这个锚点认出来（那一步由观赏模式唤醒器处理）。
        spectator = fixture("lobby_spectator_live_20261122")
        self.assertIsNone(navigator._locate(spectator, "lobby_story"))

    def test_the_smooth_fallback_stays_an_audited_allowlist(self):
        """本测试锁定 SMOOTH_FALLBACK_ANCHORS 的显式名单及已登记搜索区域，不代表所有类别级文字兜底仅依赖该名单。新增名单须有正反例依据；lobby_battle 的退出确认反例低通可达 0.843。"""
        self.assertEqual(
            frozenset(
                {
                    "lobby_arena",
                    "arena_ready",
                    "list_ready",
                    "challenge",
                    "battle_start",
                    "confirm",
                    "tower_home",
                    "home_enter",
                }
            ),
            matcher.SMOOTH_FALLBACK_ANCHORS,
        )
        for anchor in matcher.SMOOTH_FALLBACK_ANCHORS:
            if anchor in Epic7Navigator._REGIONS:
                continue
            # 其余名称归属于路线证据画像，不另建平台逻辑。
            route_atoms = (
                set(build_arena_evidence(TEMPLATES).atoms)
                | set(build_tower_evidence(TEMPLATES / "tower").atoms)
            )
            self.assertIn(anchor, route_atoms)

    def test_the_smooth_fallback_never_rescues_a_page_where_the_button_is_absent(self):
        """兜底是「换把尺子」，不是「放宽判定」：按钮不在的页面照样认不出来。"""
        navigator = self.navigator([])

        self.assertIsNotNone(
            navigator._locate(fixture("lobby"), "lobby_arena"),
            "模拟器大厅：原样就认得出，兜底不该改变这个结论",
        )
        self.assertIsNotNone(
            navigator._locate(fixture("arena_list"), "arena_ready"),
            "模拟器对手列表：原样就认得出，兜底不该改变这个结论",
        )
        self.assertIsNone(
            navigator._locate(fixture("arena_list"), "lobby_arena"),
            "大厅那颗按钮不在对手列表页上 —— 兜底把它救回来就是放进冒牌货",
        )

    def test_arena_navigation_uses_mode_selection_page(self):
        clicks: list[tuple[int, int]] = []
        navigator = self.navigator(
            [
                fixture("lobby"), fixture("lobby"),
                fixture("arena_mode"), fixture("arena_mode"),
                fixture("arena_list"), fixture("arena_list"),
            ],
            clicks=clicks,
        )

        navigator.navigate("arena")

        self.assertEqual([(1794, 584), (706, 1006)], clicks)

    def test_community_navigation_goes_through_the_more_activities_row(self):
        """社区导航从大厅进入未选中活动页，选中更多精彩活动后再点击前往活动页，须按三步执行。"""
        clicks: list[tuple[int, int]] = []
        navigator = self.navigator(
            [
                current_lobby(), current_lobby(),
                fixture("activity_menu_shifted_live_20261007"),
                fixture("activity_menu_shifted_live_20261007"),
                fixture("activity_web_promo_live_20261006"),
                fixture("activity_web_promo_live_20261006"),
                fixture("web_activity_list_live_20261006"),
                fixture("web_activity_list_live_20261006"),
            ],
            clicks=clicks,
        )

        navigator.navigate("community", lobby_screen=capture_replayed_source(navigator, current_lobby()))

        self.assertEqual(
            3,
            len(clicks),
            f"应当点三下（进入活动 + 选中更多精彩活动 + 前往活动页），实际点了 {clicks}",
        )
        # 第二下必须落在左列那一行上，而不是右下角那颗按钮的位置。
        self.assertLess(
            clicks[1][1],
            848,
            f"第二下应该点在活动页左列那一行：{clicks}",
        )


    def test_new_blue_activity_page_selected_state_and_group_title_fallback(self):
        """活动页蓝底白字选中态由文字判定，浅底灰字未选中态可按网页活动入口分组定位第一行；未选中时右下可能是 D-18 锁卡，禁止固定坐标直接进入网页。"""
        selected = load_template(str(FIXTURES / "activity_menu_blue_ui_live_20261030.png"))
        scrolled = load_template(str(FIXTURES / "activity_menu_scrolled_live_20261122.png"))
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            Runtime(lambda: selected, lambda _point: None),
        )

        # ① 新版选中态：目标态已经是推广态 ⇒ 必须报「已达成」，且一个点都不许点。
        _screen, match, reached = navigator._scan_activity_column(
            "activity_more", ("activity_web_promo",), "activity_menu", "选中更多精彩活动"
        )
        assert match is None, f"选中态上不该返回可点击的 match：{match}"
        assert reached is True

        # ② 分组标题：10-30 列表页上必须认得出，位置就是那一组的分组头。
        entry = navigator._locate(selected, "activity_web_entry")
        assert entry is not None, "「网页活动入口」分组标题认不出"
        assert entry.center[1] == 120, entry.center

        # ③ 兜底点必须落在那一行上（标题 y=120 + 108 = 那一行白字中心 y=228）。
        _anchor, (offset_x, offset_y) = _ACTIVITY_ROW_FALLBACKS["activity_more"]
        assert entry.center[1] + offset_y == 228

        # ④ 反证：列表滚到下面（网页活动那一组不在画面里）时，标题**不许**命中 ——
        #    否则兜底会在别的活动页上乱点。
        assert navigator._locate(scrolled, "activity_web_entry") is None

    def test_community_navigation_works_when_the_row_is_already_selected(self):
        """活动入口可能直接进入已选中推广态；第一步须接受两种合法目标页，已选中时跳过选中动作，总共两次点击。"""
        clicks: list[tuple[int, int]] = []
        navigator = self.navigator(
            [
                current_lobby(), current_lobby(),
                # 进来就已经是选中态 —— 「更多精彩活动」那一行是橙的。
                fixture("activity_web_promo_shifted_live_20261007"),
                fixture("activity_web_promo_shifted_live_20261007"),
                fixture("web_activity_list_live_20261006"),
                fixture("web_activity_list_live_20261006"),
            ],
            clicks=clicks,
        )

        navigator.navigate("community", lobby_screen=capture_replayed_source(navigator, current_lobby()))

        self.assertEqual(
            2,
            len(clicks),
            f"已是选中态时只该点「进入活动」+「打开网页活动列表」两下，实际 {clicks}",
        )

    def test_community_first_step_accepts_both_states_as_its_exit(self):
        """钉住**声明**本身：第一步的出口必须是两个态。

        ⚠️ 为什么要钉数据而不是只靠上面那两条端到端用例：端到端用例走的是
        「帧序刚好对」的路径；有人把 ``targets`` 改回单态、同时把某张夹具
        换成能蒙对的样子，用例仍可能绿。这里直接断言链条声明。
        """
        from auto_game_unified.games.epic7.modes import MODE_SPECS

        steps = MODE_SPECS["community"].navigation_plan.steps
        self.assertEqual(
            ("activity_menu", "activity_web_promo"),
            tuple(steps[0].targets),
            "导航第一步的出口必须同时包含选中/未选中两态 —— "
            "游戏记得上次选没选，进页面可能就是选中态（2026-10-07 实跑事故）",
        )

    def test_expedition_navigation_uses_verified_three_step_route(self):
        clicks: list[tuple[int, int]] = []
        navigator = self.navigator(
            [
                current_lobby(), current_lobby(),
                fixture("expedition_battle_menu"), fixture("expedition_battle_menu"),
                fixture("expedition_season_menu"), fixture("expedition_season_menu"),
                expedition_home_fixture(), expedition_home_fixture(),
            ],
            clicks=clicks,
        )

        navigator.navigate("expedition")

        self.assertEqual([(1818, 486), (495, 168), (1080, 305)], clicks)

    def test_expedition_navigation_accepts_remembered_season_tab(self):
        clicks: list[tuple[int, int]] = []

        def capture():
            if len(clicks) == 1:
                return fixture("expedition_season_menu")
            return expedition_home_fixture()

        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            Runtime(capture, clicks.append),
            sleep=lambda _: None,
            transition_frames=12,
        )

        error = None
        try:
            navigator.navigate("expedition", lobby_screen=capture_replayed_source(navigator, current_lobby()))
        except RuntimeError as caught:
            error = caught

        self.assertIsNone(error)
        self.assertEqual([(1818, 486), (1080, 305)], clicks)

    def test_labyrinth_navigation_switches_back_from_the_remembered_season_tab(self):
        """战斗页可能记住赛季标签；迷宫导航须从 season_menu 切回一般页。真实夹具 season_menu_general_tab_20261004 来源 runtime_diagnostics/epic7_labyrinth_stone/20261004_081751。"""
        clicks: list[tuple[int, int]] = []
        stuck_frame = fixture("season_menu_general_tab_20261004")
        navigator = self.navigator(
            [
                current_lobby(),
                current_lobby(),
                stuck_frame,
                stuck_frame,
                labyrinth_fixture("battle_menu"),
                labyrinth_fixture("battle_menu"),
            ],
            clicks=clicks,
        )

        navigator.navigate("labyrinth_stone")

        # 第二下点的是「一般」标签条的中心 —— 它必须有，否则赛季页出不去。
        self.assertEqual([(1818, 486), (225, 168)], clicks)

    def test_labyrinth_navigation_leaves_the_general_tab_alone_when_already_on_it(self):
        """已经站在「一般」页就别再点那一栏（点了没坏处，但会拖慢、也徒增点击）。"""
        clicks: list[tuple[int, int]] = []
        navigator = self.navigator(
            [
                current_lobby(),
                current_lobby(),
                labyrinth_fixture("battle_menu"),
                labyrinth_fixture("battle_menu"),
            ],
            clicks=clicks,
        )

        navigator.navigate("labyrinth_stone")

        self.assertEqual([(1818, 486)], clicks)

    def test_general_tab_candidates_cover_both_source_pages(self):
        """一般标签在赛季页与第三页背景不同。246 张样本标定：赛季图两页 0.8668/0.8185，第三页图 0.7154/1.0000（阈 0.82）；区域 (100,165,250,105) 约束落点在 (225±5,222±3)，不得猜固定坐标。第三页正例 battle_menu_third_tab_20261012.png。"""
        navigator = self.navigator([])
        season_page = fixture("season_menu_general_tab_20261004")
        third_page = fixture("battle_menu_third_tab_20261012")
        general_page = labyrinth_fixture("battle_menu")

        on_season = navigator._locate(season_page, "battle_general_tab")
        on_third = navigator._locate(third_page, "battle_general_tab")

        # 两个来源页都必须定位得到。
        self.assertIsNotNone(on_season)
        self.assertIsNotNone(on_third)
        # 落点都在「一般」标签这一格里（区域只比模板大 10x15，中心不可能跑远）。
        for match in (on_season, on_third):
            self.assertLessEqual(abs(match.center[0] - 225), 5)
            self.assertLessEqual(abs(match.center[1] - 168), 3)
        # 一般页上它不该乱命中（这一步在一般页本来就该被 skip_if_observed 跳过）。
        self.assertIsNone(self.navigator([general_page])._locate(general_page, "battle_general_tab"))

    def test_pc_battle_general_tab_locates_on_pc_season_menu_and_rejects_selected_tab(self):
        """旧 PC 赛季页的灰色「一般」标签仍能切回，已选中的标签不可点。"""
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            Runtime(lambda: None, lambda *_: None, back=lambda: None, emit=lambda *_: None),
            sleep=lambda _: None,
        )
        pc_season = labyrinth_pc_fixture("season_menu_pc_20261104")
        general_selected = labyrinth_fixture("battle_menu")
        for backend in ("emulator", "pc"):
            with self.subTest(backend=backend), matcher.matching_backend(backend):
                self.assertEqual("season_menu", navigator.observe(pc_season).name)
                match = navigator._locate(pc_season, "battle_general_tab")
                self.assertIsNotNone(match)
                self.assertTrue(190 <= match.center[0] <= 224 and 175 <= match.center[1] <= 196)
                self.assertIsNone(navigator._locate(general_selected, "battle_general_tab"))
                self.assertIsNone(navigator._locate(game_pixels(fixture("exit_dialog")), "battle_general_tab"))

    def test_pc_fodder_side_story_is_recognized_on_pc_side_story_page(self):
        """PC 支线真实帧须判 fodder_side_story。历史几何反例：385×110 模板与 (1520,900,385,110) 区域等大，中心 (1712,955) 偏离真实 (1694,946)，分数 0.7176→0.1781（阈 0.82）；196×68 文字裁剪标定 1.0000，476 帧中仅两张支线正例命中。运行素材按共享路径解析。"""
        from auto_game_unified.games.epic7.template_paths import TemplateDir

        navigator = Epic7Navigator(
            build_navigation_templates(TemplateDir(TEMPLATES, "pc")),
            Runtime(lambda: None, lambda *_: None, back=lambda: None, emit=lambda *_: None),
            sleep=lambda _: None,
        )
        pc_side_story = moonlight_pc_fixture("side_story_page_pc_20261104_072717")

        observation = navigator.observe(pc_side_story)
        self.assertEqual("fodder_side_story", observation.name)

    def test_pc_side_story_special_book_covers_both_renderings(self):
        """两种 PC 支线故事整帧均须判 fodder_side_story；渲染互比分数 0.7720（阈 0.82），517 帧扫描的非支线最高 0.6024。"""
        from auto_game_unified.games.epic7.template_paths import TemplateDir

        navigator = Epic7Navigator(
            build_navigation_templates(TemplateDir(TEMPLATES, "pc")),
            Runtime(lambda: None, lambda *_: None, back=lambda: None, emit=lambda *_: None),
            sleep=lambda _: None,
        )
        for name in (
            "side_story_page_pc_20261104_072717",
            "side_story_page_pc_20261104_141910",
        ):
            with self.subTest(frame=name):
                observation = navigator.observe(moonlight_pc_fixture(name))
                self.assertEqual("fodder_side_story", observation.name)

    def test_pc_story_ready_covers_both_button_renderings(self):
        """PC 主线关卡详情不同渲染帧须判 story_ready；白掩膜参考分数 0.7378/0.8515（阈 0.90），另一变体 1.0000；以共享运行判据验证。"""
        from auto_game_unified.games.epic7.template_paths import TemplateDir

        navigator = Epic7Navigator(
            build_navigation_templates(TemplateDir(TEMPLATES, "pc")),
            Runtime(lambda: None, lambda *_: None, back=lambda: None, emit=lambda *_: None),
            sleep=lambda _: None,
        )
        for name in (
            "story_ready_pc_20261104_015956",
            "story_ready_pc_20261104_142538",
            # 14:53 主线「等待通关」超时那一帧：点掉完成弹窗后回到关卡详情页，
            # 导航层必须同样认出 story_ready（实测 1.0000），否则回家/衔接会歪。
            "wait_complete_after_close_pc_20261104",
        ):
            path = ROOT / "tests" / "fixtures" / "epic7_story_pc" / f"{name}.png"
            frame = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
            with self.subTest(frame=name):
                self.assertEqual("story_ready", navigator.observe(frame).name)

    def test_pc_moonlight_theater_home_is_not_fodder_side_story(self):
        """月光剧场主页不含特别的时间之书，不得识别为 fodder_side_story；全库标定该主页未过 side_story_special_book 阈值。"""
        from auto_game_unified.games.epic7.template_paths import TemplateDir

        navigator = Epic7Navigator(
            build_navigation_templates(TemplateDir(TEMPLATES, "pc")),
            Runtime(lambda: None, lambda *_: None, back=lambda: None, emit=lambda *_: None),
            sleep=lambda _: None,
        )
        theater_home = moonlight_pc_fixture("theater_home_pc_20261104_073014")

        observation = navigator.observe(theater_home)
        self.assertNotEqual("fodder_side_story", observation.name)

    def test_pc_moonlight_theater_home_is_not_tower_home(self):
        """月光剧场同款绿色入场按钮在 home_enter 区域命中 0.9266、中心 (1693,1008)；月塔须同时有专属标题 tower_home_title，月光剧场不得判 tower_home。"""
        from auto_game_unified.games.epic7.template_paths import TemplateDir

        navigator = Epic7Navigator(
            build_navigation_templates(TemplateDir(TEMPLATES, "pc")),
            Runtime(lambda: None, lambda *_: None, back=lambda: None, emit=lambda *_: None),
            sleep=lambda _: None,
        )
        theater_home = moonlight_pc_fixture("theater_home_pc_20261104_073014")

        observation = navigator.observe(theater_home)
        self.assertNotEqual("tower_home", observation.name)

    def test_pc_tower_home_requires_both_enter_and_title_on_real_tower_home(self):
        """对称回归：真实月塔主页帧，``home_enter`` + ``tower_home_title`` 两维都过阈，
        ``observe()`` 必须是 ``"tower_home"`` —— 证明这枚证伪第二维没有把真月塔主页一起误杀
        （修复 tower_home 冒牌时最容易犯的错就是「调阈值把真月塔页也弄丢」）。
        """
        from auto_game_unified.games.epic7.template_paths import TemplateDir

        navigator = Epic7Navigator(
            build_navigation_templates(TemplateDir(TEMPLATES, "pc")),
            Runtime(lambda: None, lambda *_: None, back=lambda: None, emit=lambda *_: None),
            sleep=lambda _: None,
        )
        tower_home = tower_fixture("home")

        observation = navigator.observe(tower_home)
        self.assertEqual("tower_home", observation.name)

    def test_content_route_home_keeps_visible_pixels_at_right_edge(self):
        from auto_game_unified.core.frame_geometry import RENDER_SIZE
        from auto_game_unified.games.epic7.template_paths import TemplateDir

        width, height = RENDER_SIZE
        for backend in ("pc", "emulator"):
            navigator = Epic7Navigator(
                build_navigation_templates(TemplateDir(TEMPLATES, backend)),
                Runtime(lambda: None, lambda *_: None),
                sleep=lambda _: None,
            )
            with matcher.matching_backend(backend):
                for name in ("tower_home", "expedition_home"):
                    template = getattr(navigator.templates, name)
                    template_height, template_width = template.shape[:2]
                    for clipped in (1, 62):
                        with self.subTest(backend=backend, anchor=name, clipped=clipped):
                            render = np.random.default_rng(42).integers(
                                0, 55, size=(height, width, 3), dtype=np.uint8,
                            )
                            x, y = width - template_width + clipped, 916
                            render[y:y + template_height, x:] = template[:, :template_width - clipped]
                            visible = navigator._locate(render, name)
                            if clipped == 1:
                                self.assertIsNotNone(visible)
                                self.assertGreaterEqual(visible.score, 0.82)
                                self.assertEqual(visible.center, (width - template_width + template_width // 2,
                                                                  y + template_height // 2))
                            else:
                                # An occluded target must not gain evidence outside the game.
                                self.assertIsNone(visible)

    def test_battle_menu_identity_is_decided_by_which_tab_is_selected(self):
        """五张真实战斗页帧按实际选中标签分别识别三页；仅赛季未选中不能区分一般页与第三页。"""
        navigator = self.navigator([])
        cases = (
            (labyrinth_fixture("battle_menu"), "battle_menu"),
            (fixture("expedition_battle_menu"), "battle_menu"),
            (fixture("season_menu_general_tab_20261004"), "season_menu"),
            (fixture("expedition_season_menu_live_20260917"), "season_menu"),
            (fixture("battle_menu_third_tab_20261012"), "battle_other_menu"),
        )

        for frame, expected in cases:
            with self.subTest(expected=expected):
                observation = navigator.observe(game_pixels(frame))
                self.assertEqual(expected, observation.name)
                self.assertGreaterEqual(observation.confidence, 0.95)

    def test_the_old_season_tab_judgement_would_have_mistaken_the_third_page(self):
        """第三页的赛季未选中证据可过阈，而一般选中证据不过阈；第三页判据须排在 battle_menu 之后，防止抢占一般页。"""
        navigator = self.navigator([])
        third_page = fixture("battle_menu_third_tab_20261012")
        general_page = labyrinth_fixture("battle_menu")

        def season_tab_score(screen):
            return find_best_template(
                screen,
                navigator.templates.expedition_season_tab,
                reference_size=REFERENCE_SIZE,
            ).score

        # 旧口径在第三页上是「成立」的 —— 这就是当年误判成一般页的机制。
        self.assertGreaterEqual(season_tab_score(third_page), 0.82)
        # 同样在一般页上也过阈 ⇒ 第三页那一条只能排在 battle_menu 后面。
        self.assertGreaterEqual(season_tab_score(general_page), 0.82)
        # 新口径真正区分一般页的那枚锚点，在第三页上必须不过阈。
        self.assertLess(
            find_best_template(
                third_page,
                navigator.templates.battle_general_active,
                region=navigator._REGIONS["battle_general_active"],
                reference_size=REFERENCE_SIZE,
            ).score,
            0.82,
        )

    def test_season_tab_anchor_matches_when_the_glow_dot_sits_on_the_battle_menu(self):
        """赛季页签锚点必须在提示点带光晕的一般页上定位成功。

        模板只覆盖页签文字一侧、不含提示点：提示点带光晕压在模板左缘时，
        含它的整张模板原样只有 0.7905 < 0.82，远征与月塔都会停在「缺少导航锚点」。
        """
        navigator = self.navigator([])
        frame = fixture("battle_menu_season_tab_glow_live_20261210")

        self.assertIsNotNone(navigator._locate(frame, "expedition_season_tab"))
        self.assertEqual("battle_menu", navigator.observe(frame).name)

    def test_labyrinth_navigation_switches_back_from_the_remembered_third_tab(self):
        """迷宫导航须从第三标签页切回一般页；真实反例来源 runtime_diagnostics/epic7_labyrinth_stone/20261012_230202_433099。"""
        clicks: list[tuple[int, int]] = []
        third_frame = fixture("battle_menu_third_tab_20261012")
        navigator = self.navigator(
            [
                current_lobby(),
                current_lobby(),
                third_frame,
                third_frame,
                labyrinth_fixture("battle_menu"),
                labyrinth_fixture("battle_menu"),
            ],
            clicks=clicks,
        )

        navigator.navigate("labyrinth_stone")

        # 第二下点的还是「一般」标签条的中心 —— 第三页上必须点得下去。
        self.assertEqual([(1818, 486), (225, 168)], clicks)

    def test_classifies_season_menu_after_the_expedition_card_moved_to_the_right(self):
        """赛季轮换卡片布局变化时仍须识别赛季页；真实帧 runtime_diagnostics/epic7_expedition/20260917_185800 的远征队位于最右侧。"""
        navigator = self.navigator([])

        observation = navigator.observe(
            fixture("expedition_season_menu_live_20260917")
        )

        self.assertEqual("season_menu", observation.name)
        self.assertGreaterEqual(observation.confidence, 0.82)

    def test_season_menu_page_judgement_does_not_depend_on_the_expedition_card(self):
        """赛季页判据**不许**掺卡片内容：卡片换季也不能让整页认不出来（10-08）。

        实机背景：跑月塔时点完「战斗」落在赛季页，导航器却报 ``unknown`` ⇒ 干等
        20 秒、重试 2 轮 ⇒ ``RuntimeError: 导航开始前应处于[大厅]``。根因是页面判据
        里塞了 ``expedition_entry``（「远征队」三字），而当季卡片换成了「暗影情报
        商人委托」，该模板只有 0.4734。

        这条护栏的判据是**两件事同时成立**：① 卡片锚点在帧上确实认不出来；
        ② 整页**仍然**认得出。只看 ② 是抓不住回归的 —— 把卡片重新绑回判据时，
        只要那一帧恰好卡片没换季也照样过。
        """
        navigator = self.navigator([])
        screen = fixture("expedition_season_menu_live_20260917")

        # ① 卡片锚点在**本帧**认得出（本帧卡片没换季）——先证明锚点本身是好的。
        card = find_best_template(
            screen,
            navigator.templates.expedition_entry,
            region=(400, 188, 1520, 260),
            reference_size=REFERENCE_SIZE,
        )
        self.assertIsNotNone(card)
        self.assertGreaterEqual(card.score, 0.90)

        observation = navigator.observe(screen)
        self.assertEqual("season_menu", observation.name)
        self.assertGreaterEqual(observation.confidence, 0.95)

    def test_season_menu_is_still_recognised_when_the_expedition_card_looks_nothing_alike(self):
        """真机现场的赛季页：当期远征卡片已换成「暗影情报商人委托」。

        夹具取自月塔那次的实机帧（``tests/fixtures/epic7_tower/season.png`` /
        ``season_2.png``，与 ``runtime_diagnostics/epic7_tower/20261008_2259*`` 同批）。
        这两张帧的硬依据：

        * ``expedition_entry``（「远征队」三字）→ **0.4734**，认不出来；
        * 月塔自己的 ``season_tower_title`` → **1.0000**（它没坏，是导航器拦住了它）；
        * 现在 ``observe()`` 必须报 ``season_menu`` 且分数 ≥ 0.95。

        这三条断言把「页面判据与卡片内容解耦」钉死：谁把 ``expedition_entry`` 重新
        塞回 ``observe()`` 的 ``season_menu`` 分支，这两张帧立刻回到 ``unknown``。
        """
        navigator = self.navigator([])

        for name in ("season", "season_2"):
            with self.subTest(fixture=name):
                screen = tower_fixture(name)

                # ① 卡片锚点认不出来 —— 这是本帧的客观事实，不是我们造出来的。
                card = find_best_template(
                    screen,
                    navigator.templates.expedition_entry,
                    region=(400, 188, 1520, 260),
                    reference_size=(1920, 1080),
                )
                card_score = card.score if card is not None else 0.0
                self.assertLess(card_score, 0.60)

                # ② 整页仍然认得出。
                observation = navigator.observe(screen)
                self.assertEqual("season_menu", observation.name)
                self.assertGreaterEqual(observation.confidence, 0.95)

    def test_season_menu_page_anchors_survive_the_card_row_being_erased(self):
        """页面判据用的两个锚点必须落在**卡片行之外**：整排卡片涂掉也照样满分。

        锚点名与区域**独立写死**（不遍历 ``_TEMPLATE_NAMES``、不从被测模块导入），
        所以把卡片内容混进判据时会红。
        """
        navigator = self.navigator([])
        screen = fixture("expedition_season_menu_live_20260917").copy()
        # 只涂**卡片主体**（y 293 起）——标签条区域跨到 y 288，涂低了会误伤「赛季」高亮。
        screen[293:508, 400:1920] = 0

        title = find_best_template(
            screen,
            navigator.templates.expedition_battle_title,
            region=(0, 0, 350, 163),
            reference_size=REFERENCE_SIZE,
        )
        season_active = find_best_template(
            screen,
            navigator.templates.expedition_season_active,
            region=(250, 88, 500, 200),
            reference_size=REFERENCE_SIZE,
        )

        self.assertIsNotNone(title)
        self.assertIsNotNone(season_active)
        self.assertGreaterEqual(title.score, 0.95)
        self.assertGreaterEqual(season_active.score, 0.95)

    def test_expedition_entry_still_exists_as_a_click_target(self):
        """``expedition_entry`` 只是**降级**，不是删除：点击链必须还在。

        它现在的唯一使用方是 ``modes.py`` 里 ``NavigationStep(anchor="expedition_entry")``
        —— 那一跳靠模板定位出卡片中心再点。模板与区域都必须在，否则远征进不去。
        """
        navigator = self.navigator([])

        self.assertIsNotNone(navigator.templates.expedition_entry)
        self.assertIn("expedition_entry", navigator._REGIONS)

    def test_expedition_navigation_follows_the_card_after_season_rotation(self):
        """点「远征队」跟着名字走：上赛季在中间点 (1080,305)，这赛季在最右点 (1540,305)。"""
        clicks: list[tuple[int, int]] = []
        navigator = self.navigator(
            [
                current_lobby(), current_lobby(),
                fixture("expedition_battle_menu"), fixture("expedition_battle_menu"),
                fixture("expedition_season_menu_live_20260917"),
                fixture("expedition_season_menu_live_20260917"),
                expedition_home_fixture(), expedition_home_fixture(),
            ],
            clicks=clicks,
        )

        navigator.navigate("expedition")

        self.assertEqual([(1818, 486), (495, 168), (1540, 305)], clicks)

    def test_season_menu_entry_anchor_only_matches_the_expedition_card(self):
        """区域放宽到整行后，匹配不能被旁边两张卡抢走。

        两个区域都是按新赛季实机帧量出来的卡片标题横带（1920×1080 游戏原图）；
        夹具是冻结的，所以这些边界不会随着以后换赛季而失效。
        """
        navigator = self.navigator([])
        template = navigator.templates.expedition_entry
        screen = fixture("expedition_season_menu_live_20260917")

        own_card = find_best_template(
            screen,
            template,
            region=(1430, 248, 470, 115),  # 远征队（最右）
            reference_size=REFERENCE_SIZE,
        )
        other_cards = find_best_template(
            screen,
            template,
            region=(450, 248, 960, 115),  # 战术档案 + 星座考验
            reference_size=REFERENCE_SIZE,
        )

        self.assertIsNotNone(own_card)
        self.assertIsNotNone(other_cards)
        self.assertGreaterEqual(own_card.score, 0.90)
        self.assertLess(other_cards.score, 0.60)

    def test_classifies_recorded_fodder_navigation_pages(self):
        navigator = self.navigator([])

        self.assertEqual("lobby", navigator.observe(fixture("lobby_fodder")).name)
        self.assertEqual(
            "fodder_side_story", navigator.observe(fodder_fixture("side_story")).name
        )
        self.assertEqual(
            "fodder_special_book", navigator.observe(fodder_fixture("special_book")).name
        )
        self.assertEqual(
            "fodder_episode_detail",
            navigator.observe(fodder_fixture("episode_detail")).name,
        )
        self.assertEqual(
            "fodder_stage", navigator.observe(fodder_fixture("stage_3_7")).name
        )

    def test_fodder_stage_requires_both_3_7_title_and_prepare_button(self):
        navigator = self.navigator([])
        without_title = fodder_fixture("stage_3_7").copy()
        without_title[708:798, 850:1075] = 0

        self.assertNotEqual("fodder_stage", navigator.observe(without_title).name)

    def test_black_frames_never_trigger_click_or_back(self):
        import numpy as np

        clicks: list[tuple[int, int]] = []
        backs: list[bool] = []
        navigator = self.navigator([np.zeros((1080, 1920, 3), dtype=np.uint8)] * 12, clicks, backs)

        with self.assertRaisesRegex(RuntimeError, "画面持续黑屏或非游戏帧"):
            navigator.return_home()

        self.assertEqual([], clicks)
        self.assertEqual([], backs)


if __name__ == "__main__":
    unittest.main()


class WorldBossNavigationTests(unittest.TestCase):
    """骑士团 → 世界首领战 导航链。

    这两页最容易出的错是「判成大厅」或「判成未知画面」：它们顶部保留了同一根
    「世界首领战」标题栏，底部又没有大厅那排图标，所以必须靠排他锚点单独认。
    """

    def navigator(self, screens, clicks=None):
        images = iter(screens)
        runtime = Runtime(lambda: next(images), (clicks if clicks is not None else []).append)
        return Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            runtime,
            sleep=lambda _: None,
            transition_frames=12,
        )

    def test_knights_home_and_world_boss_home_are_told_apart(self):
        navigator = self.navigator([])

        knights = navigator.observe(world_boss_fixture("knights_home"))
        home = navigator.observe(world_boss_fixture("worldboss_home"))
        exhausted = navigator.observe(world_boss_fixture("worldboss_home_exhausted"))

        self.assertEqual("knights_home", knights.name)
        self.assertEqual("worldboss_home", home.name)
        # 次数打完只是按钮变灰，页面本身还是同一页，导航链要照样能认出来。
        self.assertEqual("worldboss_home", exhausted.name)

    def test_world_boss_home_manage_support_team_variant_is_recognized(self):
        """世界首领未开放或次数用尽时显示管理辅助队伍，仍须识别主页；选择队伍原样反例 0.5107（阈 0.82）。"""
        navigator = self.navigator([])
        frame = world_boss_fixture("worldboss_home_manage_support_team")
        old = matcher.load_template(
            str(TEMPLATES / "world_boss" / "select_team_button.png")
        )
        old_match = find_template(
            frame,
            old,
            0.0,
            region=(1450, 938, 470, 130),
            reference_size=(1920, 1080),
        )
        assert old_match is not None and old_match.score < 0.82

        self.assertEqual("worldboss_home", navigator.observe(frame).name)

    def test_lobby_with_knights_icon_is_still_the_lobby(self):
        """底部那枚骑士团盾牌图标是大厅常驻控件，不能拿它判「在骑士团页」。"""
        navigator = self.navigator([])

        observation = navigator.observe(world_boss_fixture("lobby_with_knights"))

        self.assertEqual("lobby", observation.name)

    def test_world_boss_pages_are_never_confused_with_lobby(self):
        navigator = self.navigator([])

        for name in ("knights_home", "worldboss_home", "worldboss_home_exhausted"):
            with self.subTest(fixture=name):
                self.assertNotEqual("lobby", navigator.observe(world_boss_fixture(name)).name)

    def test_knights_signin_popup_is_reported_instead_of_unknown(self):
        """每天第一次进骑士团会先弹签到达成度奖励弹窗。

        这个弹窗盖在骑士团主页上，实测把底页的 ``worldboss_entry`` 从 0.9890
        压到 **0.4477**（低于 0.85 门槛）—— 也就是说**弹窗期间认不出底页**。
        所以 observe 必须先报出「这是签到弹窗」，交给全局弹窗守卫点掉它；
        否则就会掉到「未知画面」，被拿去点屏幕中央（可能误点弹窗后面的东西）。
        """
        navigator = self.navigator([])

        popup = navigator.observe(world_boss_fixture("knights_signin_popup"))

        self.assertEqual("knights_signin_popup", popup.name)
        self.assertNotEqual("unknown", popup.name)

    def test_gift_support_popup_is_reported_instead_of_unknown(self):
        """领取支援物品覆盖层压暗骑士团底页；observe 须报告覆盖层身份，交由全局守卫处理。"""
        navigator = self.navigator([])

        popup = navigator.observe(world_boss_fixture("gift_support_popup"))

        self.assertEqual("gift_support_popup", popup.name)
        self.assertNotEqual("unknown", popup.name)

    def test_knights_weekly_reward_popup_is_reported_instead_of_unknown(self):
        """每周骑士团点数奖励覆盖层优先于底页识别，由全局守卫处理。"""
        navigator = self.navigator([])

        popup = navigator.observe(world_boss_fixture("knights_weekly_reward_popup"))

        self.assertEqual("knights_weekly_reward_popup", popup.name)
        self.assertNotEqual("unknown", popup.name)

    def test_worldboss_support_reward_popup_is_reported_instead_of_unknown(self):
        """辅助队伍奖励覆盖层遮挡世界首领入口时，observe 须报告独立弹窗身份，交由 capture 守卫处理，不误判未知页面。"""
        navigator = self.navigator([])

        popup = navigator.observe(world_boss_fixture("worldboss_support_reward_live_20261019"))

        self.assertEqual("worldboss_support_reward_popup", popup.name)
        self.assertNotEqual("unknown", popup.name)

    def test_worldboss_home_is_reached_after_the_support_reward_popup_is_closed(self):
        """端到端：那一步转场（骑士团主页 → 世界首领战主页）带着弹窗也要走得通。

        这条钉的是**整条链**：守卫在 `runtime.capture` 里点掉弹窗 → 下一帧
        `observe()` 认出 `worldboss_home` == 本步 ``targets`` → 转场确认。
        只钉判据分数是不够的 —— 生产路径是「转场循环等目标页」。
        """
        from auto_game_unified.games.epic7.global_popups import (
            Epic7GlobalPopupGuard,
            load_network_reconnect_templates,
            load_worldboss_support_reward_templates,
        )

        popup = world_boss_fixture("worldboss_support_reward_live_20261019")
        home = world_boss_fixture("worldboss_home_chest_claimable")
        knights = world_boss_fixture("knights_home")
        pending = [popup, popup, popup, home, home, home]
        last = [home]

        def capture():
            if pending:
                last[0] = pending.pop(0)
            return last[0]

        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        runtime = Runtime(capture, clicks.append, emit=logs.append)
        runtime.set_capture_guard(
            Epic7GlobalPopupGuard(
                load_network_reconnect_templates(
                    ROOT / "games" / "epic7" / "templates" / "global"
                ),
                worldboss_support_reward_templates=(
                    load_worldboss_support_reward_templates(
                        ROOT / "games" / "epic7" / "templates" / "navigation"
                    )
                ),
                sleep=lambda _: None,
                now=lambda: 0.0,
            )
        )
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            runtime,
            sleep=lambda _: None,
            transition_frames=12,
        )

        final = navigator._transition(
            "knights_home",
            ("worldboss_home",),
            "worldboss_entry",
            "进入世界首领战",
            source_screen=capture_replayed_source(navigator, knights),
        )

        self.assertEqual("worldboss_home", navigator.observe(final).name)
        self.assertTrue(
            any("close-worldboss-support-reward" in line for line in logs),
            "弹窗没被点掉（那一步又会等到超时）",
        )
        self.assertTrue(
            any("页面=世界首领战主页" in line and "转场确认" in line for line in logs),
            "转场没确认到目标页",
        )

    def test_knights_home_is_recognized_again_once_the_signin_popup_is_closed(self):
        """弹窗点掉之后必须能正常认出骑士团主页（别把「压暗」当永久状态）。"""
        navigator = self.navigator([])

        after = navigator.observe(world_boss_fixture("knights_home_after_popup"))

        self.assertEqual("knights_home", after.name)

    def test_navigation_walks_lobby_then_knights_then_world_boss(self):
        """世界首领导航经大厅右上快捷菜单、骑士团入口、世界首领入口；不依赖账号自定义底栏。"""
        clicks: list[tuple[int, int]] = []
        navigator = self.navigator(
            [
                fixture("quick_menu_over_lobby"),
                fixture("quick_menu_over_lobby"),
                world_boss_fixture("knights_home"),
                world_boss_fixture("knights_home"),
                world_boss_fixture("worldboss_home"),
                world_boss_fixture("worldboss_home"),
            ],
            clicks=clicks,
        )

        navigator.navigate("world_boss", lobby_screen=capture_replayed_source(navigator, world_boss_fixture("lobby_with_knights")))

        self.assertEqual(3, len(clicks))
        # ① 大厅右上蓝四格（避开橙角标那张模板）命中中心；
        # ② 快捷菜单里「骑士团」命中中心；③ 骑士团主页「世界首领战」入口命中中心。
        self.assertEqual((1862, 54), clicks[0])
        self.assertEqual((1617, 559), clicks[1])
        self.assertEqual((449, 641), clicks[2])

    def test_resume_from_knights_home_skips_only_the_first_hop(self):
        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        images = iter(
            [world_boss_fixture("worldboss_home"), world_boss_fixture("worldboss_home")]
        )
        runtime = Runtime(lambda: next(images), clicks.append, emit=logs.append)
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            runtime,
            sleep=lambda _: None,
            transition_frames=12,
        )

        navigator.navigate(
            "world_boss",
            already_at="knights_home",
            lobby_screen=capture_replayed_source(navigator, world_boss_fixture("knights_home")),
        )

        self.assertEqual(1, len(clicks))
        self.assertEqual((449, 641), clicks[0])
        self.assertTrue(any("跳过回大厅与进入骑士团" in line for line in logs))

    def test_resume_from_world_boss_home_needs_no_navigation_at_all(self):
        clicks: list[tuple[int, int]] = []
        logs: list[str] = []
        runtime = Runtime(lambda: world_boss_fixture("worldboss_home"), clicks.append, emit=logs.append)
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES),
            runtime,
            sleep=lambda _: None,
            transition_frames=12,
        )

        navigator.navigate("world_boss", already_at="worldboss_home")

        self.assertEqual([], clicks)
        self.assertTrue(any("已在世界首领战主页" in line for line in logs))

    def test_resume_at_an_unlisted_page_is_rejected(self):
        navigator = self.navigator([])

        with self.assertRaisesRegex(ValueError, "导航不支持从页面"):
            navigator.navigate("world_boss", already_at="battle_menu")

    def test_other_routes_cannot_resume_into_world_boss_pages(self):
        navigator = self.navigator([])

        with self.assertRaisesRegex(ValueError, "导航不支持从页面"):
            navigator.navigate("story", already_at="worldboss_home")


def test_left_menu_entries_survive_a_missing_milestone_item():
    """缺少光辉里程碑账号左菜单上移约 93px；窄区 shop 430~660、sanctuary 270~400、activity 700~900 的参考分数 0.2755/0.7415/0.2467（阈 0.82）。整列搜索须覆盖两种布局，落点随画面变化。"""
    shifted = fixture("lobby_menu_items_missing_20261121")
    original = shop_fixture("lobby_shop_entry")
    navigator = Epic7Navigator(
        build_navigation_templates(TEMPLATES),
        Runtime(lambda: shifted, lambda _point: None),
    )

    for anchor in ("lobby_shop_entry", "lobby_sanctuary", "lobby_activity"):
        shifted_match = navigator._locate(shifted, anchor, 0.82)
        original_match = navigator._locate(original, anchor, 0.82)
        assert shifted_match is not None, f"{anchor}: 新账号布局认不出"
        assert original_match is not None, f"{anchor}: 旧账号布局回归"
        assert LEFT_MENU_REGION[1] <= shifted_match.center[1] <= LEFT_MENU_REGION[1] + LEFT_MENU_REGION[3]

    # 新账号整列上移：秘密商店入口必须落在旧位置之上，不能靠放大阈值蒙混过关。
    shop = navigator._locate(shifted, "lobby_shop_entry", 0.82)
    assert shop is not None
    assert shop.center[1] < 468
    assert shop.score >= 0.90


def test_white_text_candidates_click_the_text_center_not_the_template_middle():
    """白字候选须使用文字中心而非模板中心。lobby_sanctuary_text_white 105×35，文字占 y=0~18，底部空 16 行；几何中心偏低约 8px。样本文字 y=301~321、中心 311，原样中心 (84,312) 但分数 0.7396；(82,320) 为边缘反例。"""
    templates = build_navigation_templates(TEMPLATES)

    # ① 校正表与模板必须对得上：模板被重裁后这条会红，提示重算
    #    （重裁后偏差应为 0，届时整张表删掉）。
    for name, fix in _WHITE_TEXT_CENTER_FIX.items():
        template = getattr(templates, name)
        height, width = template.shape[:2]
        gray = cv2.cvtColor(template, cv2.COLOR_RGB2GRAY)
        ys, xs = np.nonzero(gray > 200)
        assert len(ys), f"{name}: 模板里一个白像素都没有"
        text_center = ((xs.min() + xs.max()) // 2, (ys.min() + ys.max()) // 2)
        assert (
            width // 2 + fix[0] == text_center[0]
            and height // 2 + fix[1] == text_center[1]
        ), f"{name}: 校正值 {fix} 与模板 {width}x{height} 的偏差对不上（模板重裁过？）"

    shifted = fixture("lobby_menu_items_missing_20261121")
    shifted[228:296, :150] = 0
    navigator = Epic7Navigator(
        build_navigation_templates(TEMPLATES),
        Runtime(lambda: shifted, lambda _point: None),
    )
    sanctuary = navigator._locate(shifted, "lobby_sanctuary", 0.82)
    assert sanctuary is not None
    assert sanctuary.center[1] == 312, sanctuary.center


def test_shared_backend_lobby_entry_points_agree_on_existing_layouts():
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    anchors = ("lobby_side_story", "lobby_battle", "lobby_sanctuary")
    for backend in ("emulator", "pc"):
        root = resolve_template_dir(TEMPLATES, backend)
        navigator = Epic7Navigator(
            build_navigation_templates(root),
            Runtime(lambda: fixture("lobby"), lambda point: None),
            template_root=root,
        )
        for name, centers in (
            ("lobby", ((1808, 388), (1819, 485), (85, 287))),
            ("lobby_menu_items_missing_20261121", ((1807, 388), (1818, 486), (83, 312))),
        ):
            screen = fixture(name)
            assert navigator.observe(screen).name == "lobby"
            for anchor, expected in zip(anchors, centers, strict=True):
                match = navigator._locate(screen, anchor)
                assert match is not None, (backend, name, anchor)
                assert all(abs(actual - target) <= 6 for actual, target in
                           zip(match.center, expected, strict=True)), (backend, name, anchor)

        locked = fixture("lobby_no_newstory_badge_live_20261122")
        assert navigator.observe(locked).name == "lobby"
        assert navigator._locate(locked, "lobby_side_story") is None
        assert navigator._locate(locked, "lobby_battle") is not None

        covered = fixture("quick_menu_over_lobby")
        assert navigator.observe(covered).name == "quick_menu"
        assert navigator._locate(covered, "lobby_side_story") is None
        assert navigator._locate(covered, "lobby_battle") is None


def test_season_transition_closes_current_commission_notice_once():
    clicks: list[tuple[int, int]] = []
    source = fixture("expedition_battle_menu")
    notice = fixture("season_commission_notice_pc_live_20261203")
    season = fixture("expedition_season_menu")
    frames = iter([notice, notice, season, season])
    navigator = Epic7Navigator(
        build_navigation_templates(TEMPLATES),
        Runtime(lambda: next(frames), clicks.append, emit=lambda _: None),
        sleep=lambda _: None,
    )

    navigator._transition(
        "battle_menu", "season_menu", "expedition_season_tab", "打开赛季", source_screen=capture_replayed_source(navigator, source),
    )

    assert len(clicks) == 2
    assert 810 <= clicks[1][0] <= 1110 and 818 <= clicks[1][1] <= 918


def test_season_transition_stops_when_the_commission_notice_does_not_close():
    clicks: list[tuple[int, int]] = []
    notice = fixture("season_commission_notice_pc_live_20261203")
    clock = iter(range(100))
    navigator = Epic7Navigator(
        build_navigation_templates(TEMPLATES),
        Runtime(lambda: notice, clicks.append, emit=lambda _: None, monotonic=lambda: next(clock)),
        sleep=lambda _: None,
    )

    with pytest.raises(SharedNoticeCloseUnconfirmed, match="点击关闭后仍在"):
        navigator._transition(
            "battle_menu", "season_menu", "expedition_season_tab", "打开赛季",
            source_screen=capture_replayed_source(navigator, fixture("expedition_battle_menu")),
        )
    assert len(clicks) == 2


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_current_event_badge_lobby_battle_anchor_excludes_non_lobby_pages(backend):
    lobby = fixture("lobby_battle_event_badge_pc_live_20261203")
    navigator = Epic7Navigator(build_navigation_templates(TEMPLATES), Runtime(lambda: lobby, lambda _: None))

    with matcher.matching_backend(backend):
        match = navigator._locate(lobby, "lobby_battle")
        assert match is not None and abs(match.center[0] - 1818) <= 5
        assert navigator.observe(lobby).name == "lobby"
        without_badge = lobby.copy()
        without_badge[413:465, 1750:1880] = 0
        assert navigator._locate(without_badge, "lobby_battle") is None
        for negative in ("exit_dialog", "exit_dialog_updated", "quick_menu_over_lobby"):
            assert navigator.observe(fixture(negative)).name != "lobby"


def test_pc_lobby_activity_entry_survives_wood_floor_background():
    """PC 木地板背景上命中活动，其他页面不能命中。"""
    lobby = fixture("lobby_sanctuary_pc_live_20261203_noon")
    navigator = Epic7Navigator(build_navigation_templates(TEMPLATES), Runtime(lambda: lobby, lambda _: None))
    with matcher.matching_backend("pc"):
        match = navigator._locate(lobby, "lobby_activity")
        assert match is not None
        assert abs(match.center[0] - 86) <= 6
        assert abs(match.center[1] - 743) <= 6
        for negative in (
            "activity_menu_live_20261006",
            "arena_mode",
            "story_stage",
        ):
            assert navigator._locate(fixture(negative), "lobby_activity") is None


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_current_side_story_lobby_entry_and_hub_are_recognized(backend):
    lobby = fixture("lobby_side_story_current_pc_live_20261203")
    hub = fixture("side_story_hub_current_pc_live_20261203")
    navigator = Epic7Navigator(build_navigation_templates(TEMPLATES), Runtime(lambda: lobby, lambda _: None))

    with matcher.matching_backend(backend):
        assert navigator.observe(lobby).name == "lobby"
        assert navigator._locate(lobby, "lobby_side_story") is not None
        assert navigator.observe(hub).name == "fodder_side_story"


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_noon_lobby_sanctuary_icon_survives_obscured_label(backend):
    lobby = fixture("lobby_sanctuary_pc_live_20261203_noon")
    navigator = Epic7Navigator(build_navigation_templates(TEMPLATES), Runtime(lambda: lobby, lambda _: None))
    with matcher.matching_backend(backend):
        assert navigator.observe(lobby).name == "lobby"
        match = navigator._locate(lobby, "lobby_sanctuary")
        assert match is not None and match.center == (84, 288)
        covered_label = lobby.copy()
        covered_label[270:311, 55:113] = 0
        assert navigator._locate(covered_label, "lobby_sanctuary") == match
        covered_label[203:270, :150] = 0
        assert navigator._locate(covered_label, "lobby_sanctuary") is None


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize(
    ("anchor", "targets", "label", "group", "name", "expected_center"),
    [
        (
            "lobby_side_story",
            ("fodder_side_story",),
            "进入支线故事",
            "epic7_repeat",
            "side_story",
            (1808, 388),
        ),
        (
            "lobby_battle",
            ("battle_menu", "season_menu", "battle_other_menu"),
            "进入战斗菜单",
            "epic7_navigation",
            "battle_menu_third_tab_20261012",
            (1819, 485),
        ),
        (
            "lobby_sanctuary",
            ("sanctuary_home",),
            "进入圣域",
            "epic7_sanctuary",
            "home",
            (85, 287),
        ),
    ],
)
def test_shared_lobby_entries_emit_the_verified_click_and_confirm_target(
    backend, anchor, targets, label, group, name, expected_center
):
    """大厅三入口按实际发出的点击和目标页验收，不只是锚点分数。"""
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    def load(group_name: str, fixture_name: str):
        path = ROOT / "tests" / "fixtures" / group_name / f"{fixture_name}.png"
        image = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
        return image

    lobby = current_lobby()
    target_frame = load(group, name)
    images = iter([target_frame] * 12)
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    root = resolve_template_dir(TEMPLATES, backend)
    navigator = Epic7Navigator(
        build_navigation_templates(root),
        Runtime(lambda: next(images, target_frame), clicks.append, emit=logs.append),
        sleep=lambda _: None,
        transition_frames=12,
        template_root=root,
    )

    result = navigator._transition(
        "lobby", targets, anchor, label, source_screen=capture_replayed_source(navigator, lobby)
    )

    assert len(clicks) == 1, clicks
    assert all(abs(actual - expected) <= 8 for actual, expected in
               zip(clicks[0], expected_center, strict=True)), (backend, anchor, clicks)
    assert navigator.observe(result).name in targets
    assert any("状态=转场确认" in line for line in logs), logs


@pytest.mark.parametrize(("backend", "mode", "target", "expected"), [
    ("emulator", "sanctuary", "sanctuary_home", (84, 288)),
    ("pc", "sanctuary", "sanctuary_home", (84, 288)),
    ("emulator", "shop_refresh", "shop_refresh", (82, 469)),
    ("pc", "shop_refresh", "shop_refresh", (82, 469)),
    ("emulator", "community", "activity_menu", (85, 744)),
])
def test_bright_lobby_route_click_and_arrival(backend, mode, target, expected):
    from auto_game_unified.core.image_io import imread
    from auto_game_unified.games.epic7.modes import get_mode
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    lobby = fixture("lobby_bright_20261212")
    if mode == "sanctuary":
        arrival = cv2.cvtColor(imread(FIXTURES.parent / "epic7_sanctuary/home.png"), cv2.COLOR_BGR2RGB)
    elif mode == "shop_refresh":
        arrival = shop_fixture("shop_top_live")
    else:
        arrival = fixture("activity_menu_live_20261006")
    plan = get_mode(mode).navigation_plan
    step = plan.steps[0]
    clicks = []
    root = resolve_template_dir(TEMPLATES, backend)
    with matcher.matching_backend(backend):
        navigator = Epic7Navigator(
            build_navigation_templates(root),
            Runtime(lambda: arrival, clicks.append),
            sleep=lambda _: None,
            template_root=root,
        )
        assert navigator.observe(lobby).name == step.source
        result = navigator._transition(
            step.source, plan.transition_target(step), step.anchor, step.label, source_screen=capture_replayed_source(navigator, lobby)
        )
        assert clicks == [expected]
        assert navigator.observe(result).name == target


@pytest.mark.parametrize(("anchor", "expected_center"), [
    ("lobby_arena", (1793, 596)),
    ("lobby_battle", (1818, 486)),
    ("lobby_side_story", (1805, 389)),
])
def test_bright_illustration_lobby_text_evidence_needs_explicit_lobby_context(
    anchor, expected_center
):
    """7310 现场帧：右栏三个入口旧候选全缺席；只有显式大厅语境才走文字候选。"""
    lobby = fixture("lobby_bright_illustration_live_20261215")
    navigator = Epic7Navigator(
        build_navigation_templates(TEMPLATES),
        Runtime(lambda: lobby, lambda _: None),
        sleep=lambda _: None,
        template_root=TEMPLATES,
    )
    with matcher.matching_backend("emulator"):
        assert navigator._locate(lobby, anchor) is None
        match = navigator._locate(lobby, anchor, lobby_text_fallback=True)
    assert match is not None
    assert abs(match.center[0] - expected_center[0]) <= 2, match
    assert abs(match.center[1] - expected_center[1]) <= 2, match


def test_bright_illustration_lobby_is_recognized_and_negatives_stay_out():
    lobby = fixture("lobby_bright_illustration_live_20261215")
    navigator = Epic7Navigator(
        build_navigation_templates(TEMPLATES),
        Runtime(lambda: lobby, lambda _: None),
        sleep=lambda _: None,
        template_root=TEMPLATES,
    )
    with matcher.matching_backend("emulator"):
        assert navigator.observe(lobby).name == "lobby"
        for negative in (
            "lobby_spectator_live_20261122",
            "quick_menu_over_lobby",
            "arena_mode",
            "story_stage",
            "exit_dialog",
        ):
            assert navigator.observe(fixture(negative)).name != "lobby", negative


@pytest.mark.parametrize(("anchor", "targets", "arrival", "label", "expected_click"), [
    ("lobby_arena", ("arena_mode",), "arena_mode_regular_rank_20261005", "进入竞技场", (1793, 584)),
    (
        "lobby_battle",
        ("battle_menu", "season_menu", "battle_other_menu"),
        "battle_menu_third_tab_20261012",
        "进入战斗菜单",
        (1818, 486),
    ),
    (
        "lobby_side_story",
        ("fodder_side_story",),
        "side_story_hub_current_pc_live_20261203",
        "进入支线故事",
        (1805, 389),
    ),
])
def test_bright_illustration_lobby_right_entries_click_and_arrive(
    anchor, targets, arrival, label, expected_click
):
    lobby = fixture("lobby_bright_illustration_live_20261215")
    target_frame = fixture(arrival)
    images = iter([target_frame] * 12)
    clicks: list[tuple[int, int]] = []
    logs: list[str] = []
    navigator = Epic7Navigator(
        build_navigation_templates(TEMPLATES),
        Runtime(lambda: next(images, target_frame), clicks.append, emit=logs.append),
        sleep=lambda _: None,
        transition_frames=12,
        template_root=TEMPLATES,
    )
    with matcher.matching_backend("emulator"):
        result = navigator._transition(
            "lobby", targets, anchor, label, source_screen=capture_replayed_source(navigator, lobby)
        )
        assert clicks == [expected_click]
        assert navigator.observe(result).name in targets


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_left_menu_bright_lobby_without_labels(backend):
    screen = fixture("lobby_bright_20261212")
    navigator = Epic7Navigator(build_navigation_templates(TEMPLATES), Runtime(lambda: screen, lambda _: None))
    with matcher.matching_backend(backend):
        assert navigator._locate(screen, "lobby_sanctuary").center == (84, 288)
        for y in (288, 522, 756):
            screen[y-14:y+14, :150] = 0
        for name, y in (("sanctuary", 288), ("shop_entry", 468), ("activity", 743)):
            match = navigator._locate(screen, "lobby_" + name)
            assert match is not None, name
            assert abs(match.center[0] - 85) <= 8 and abs(match.center[1] - y) <= 6, match


@pytest.mark.parametrize("backend", ["emulator", "pc"])
@pytest.mark.parametrize(("frame", "expected"), [
    ("lobby_menu_items_missing_20261121", (312, 376, 651)),
    ("lobby_no_newstory_badge_live_20261122", (312, None, 651)),
    ("lobby_animated_updated", (312, None, 651)),
    ("lobby_activity_badge_live_20261208_205934", (312, 493, 651)),
    ("lobby_spectator_live_20261122", (None,) * 3),
    ("arena_mode", (None,) * 3),
    ("activity_menu_live_20261006", (None,) * 3),
])
def test_left_menu_identifies_each_label_independently(backend, frame, expected):
    """逐帧按中文名称标注，缺失项不能借用相邻按钮。"""
    screen = fixture(frame)
    navigator = Epic7Navigator(build_navigation_templates(TEMPLATES), Runtime(lambda: screen, lambda _: None))
    names = ("sanctuary", "shop_entry", "activity")
    with matcher.matching_backend(backend):
        for name, y in zip(names, expected, strict=True):
            match = navigator._locate(screen, "lobby_" + name)
            if y is None:
                assert match is None, name
            else:
                assert match is not None and abs(match.center[1] - y) <= 6, name


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_left_menu_label_fallback_when_icons_are_hidden(backend):
    screen = fixture("lobby")
    navigator = Epic7Navigator(build_navigation_templates(TEMPLATES), Runtime(lambda: screen, lambda _: None))
    for y in (243, 474):
        screen[y-35:y+35, :150] = 0
    with matcher.matching_backend(backend):
        for name, y in (("sanctuary", 287), ("shop_entry", 520)):
            match = navigator._locate(screen, "lobby_" + name)
            assert match is not None and abs(match.center[1] - y) <= 6, name


def test_common_matcher_crop_preserves_original_navigation_observations(monkeypatch):
    from contextlib import contextmanager
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7 import navigation as module
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    cases = (
        ("emulator", "lobby", "lobby"),
        ("emulator", "lobby_activity_updated_live_20261105_1909", "lobby"),
        ("emulator", "battle_menu_season_tab_glow_live_20261210", "battle_menu"),
        ("emulator", "quick_menu_over_lobby", "quick_menu"),
        ("pc", "lobby_bright_illustration_live_20261215", "lobby"),
        ("pc", "lobby_battle_event_badge_pc_live_20261203", "lobby"),
        ("pc", "lobby_side_story_current_pc_live_20261203", "lobby"),
    )
    original = module.trace_content_search
    calls = []

    @contextmanager
    def content(screen, box):
        require_render_frame(screen)
        x, y, w, h = box.rect
        with original(screen, box) as pixels:
            assert np.shares_memory(pixels, screen)
            np.testing.assert_array_equal(pixels, screen[y:y+h, x:x+w])
            calls.append((x, y, w, h))
            yield pixels

    monkeypatch.setattr(module, "trace_content_search", content)

    for backend, name, page in cases:
        screen = game_pixels(fixture(name))
        calls.clear()

        def no_input(*_):
            raise AssertionError("navigation observation must not issue inputs")

        runtime = Runtime(lambda screen=screen: screen, no_input, back=no_input)
        templates = build_navigation_templates(resolve_template_dir(TEMPLATES, backend))
        with matching_backend(backend):
            navigator = Epic7Navigator(templates, runtime)
            assert navigator.observe(screen).name == page
        assert calls, name


@pytest.mark.parametrize(("backend", "source", "target"), [
    ("emulator", "season", "general"),
    ("emulator", "general", "season"),
    ("emulator", "activity", "general"),
    ("emulator", "activity", "season"),
    ("pc", "pc-season", "general"),
])
def test_battle_tab_switch_uses_target_state_when_old_locator_misses(backend, source, target, monkeypatch):

    frames = {
        "general": labyrinth_fixture("battle_menu"),
        "season": fixture("expedition_season_menu"),
        "activity": fixture("battle_menu_third_tab_20261012"),
        "pc-season": labyrinth_pc_fixture("season_menu_pc_20261104"),
    }
    current, destination = frames[source], frames[target]
    current, destination = map(game_pixels, (current, destination))
    desired, anchor = (
        ("battle_menu", "battle_general_tab") if target == "general"
        else ("season_menu", "expedition_season_tab")
    )
    clicks = []
    landed = iter([current, destination, destination])
    rt = Runtime(lambda: next(landed), clicks.append, emit=lambda _: None,
                 )
    current = rt.capture()
    nav = Epic7Navigator(build_navigation_templates(TEMPLATES), rt, sleep=lambda _: None)
    original = nav._locate
    fail_once = source == "activity" and target == "general"
    wait_for = []

    def locate(screen, name, *args, **kwargs):
        if name == anchor:
            return None
        return original(screen, name, *args, **kwargs)

    rescue = nav._locate_battle_switch

    def delayed(screen, name):
        nonlocal fail_once
        if fail_once:
            fail_once = False
            return None
        return rescue(screen, name)

    def wait(expected):
        wait_for.append(expected)
        assert expected == "battle_other_menu"
        return current

    monkeypatch.setattr(nav, "_locate", locate)
    monkeypatch.setattr(nav, "_locate_battle_switch", delayed)
    monkeypatch.setattr(nav, "_wait_for_page", wait)
    with matcher.matching_backend(backend):
        nominal_source = "season_menu" if source != "general" else "battle_menu"
        assert np.array_equal(nav._transition(
            nominal_source, desired, anchor, "切换战斗页签", source_screen=current,
        ), destination)
        # An already selected target is not clicked a second time.
        assert nav._transition(
            nominal_source, desired, anchor, "切换战斗页签", source_screen=destination,
        ) is destination
    assert len(clicks) == 1
    x, y = clicks[0]
    assert (150 <= x <= 230 if target == "general" else 420 <= x <= 520)
    assert 156 <= y <= 198
    assert wait_for == (["battle_other_menu"] if source == "activity" and target == "general" else [])


def test_missing_glow_is_not_positive_unselected_evidence():
    from auto_game_unified.games.epic7.battle_tabs import inspect_battle_tab

    image = labyrinth_fixture("battle_menu").copy()
    nav = Epic7Navigator(
        build_navigation_templates(TEMPLATES), Runtime(lambda: None, lambda _: None, emit=lambda _: None),
    )
    title = nav._locate(image, "expedition_battle_title")
    assert title is not None
    assets = (nav.templates.battle_general_tab[0], nav.templates.battle_general_active)
    assert inspect_battle_tab(image, title, "general", assets).state == "selected"
    image[195:218, 145:221] = (35, 53, 57)
    insufficient = inspect_battle_tab(image, title, "general", assets)
    assert insufficient.state == "unknown" and insufficient.target is None
    assert nav._locate_battle_switch(image, "battle_general_tab") is None
    assert nav._locate_battle_switch(game_pixels(fixture("exit_dialog")), "battle_general_tab") is None


@pytest.mark.parametrize(("backend", "source", "states"), [
    ("emulator", "general", ("selected", "unselected")),
    ("emulator", "season", ("unselected", "selected")),
    ("emulator", "activity", ("unselected", "unselected")),
    ("pc", "pc-season", ("unselected", "selected")),
])
def test_battle_tab_own_state_replays_on_original_pixels(backend, source, states, monkeypatch):
    from auto_game_unified.games.epic7.battle_tabs import (
        has_optional_tab_selected,
        inspect_battle_tab,
    )
    from auto_game_unified.games.epic7 import navigation as navigation_module

    frames = {
        "general": lambda: labyrinth_fixture("battle_menu"),
        "season": lambda: fixture("expedition_season_menu"),
        "activity": lambda: fixture("battle_menu_third_tab_20261012"),
        "pc-season": lambda: labyrinth_pc_fixture("season_menu_pc_20261104"),
    }
    frame = frames[source]()
    original = game_pixels(frame)

    def forbid(*_):
        pytest.fail("original observation must not issue input")
    nav = Epic7Navigator(
        build_navigation_templates(TEMPLATES), Runtime(lambda: None, forbid, emit=lambda _: None),
    )
    with matcher.matching_backend(backend):
        title = nav._locate(original, "expedition_battle_title")
        assert title is not None
        original_title = title
        calls = []

        def record_domain(rgb, found_title, name, assets):
            require_render_frame(rgb)
            calls.append((rgb.shape, name))
            return inspect_battle_tab(rgb, found_title, name, assets)

        monkeypatch.setattr(navigation_module, "inspect_battle_tab", record_domain)
        for name, assets, state in [
            ("general", (nav.templates.battle_general_tab[0], nav.templates.battle_general_active), states[0]),
            ("season", (nav.templates.expedition_season_tab, nav.templates.expedition_season_active), states[1]),
        ]:
            raw = inspect_battle_tab(original, original_title, name, assets)
            assert raw.state == state
            assert raw.target is not None
            assert inspect_battle_tab(original[:-1], original_title, name, assets).state == "unknown"
            anchor = "battle_general_tab" if name == "general" else "expedition_season_tab"
            actual = nav._locate_battle_switch(original, anchor)
            assert actual == (raw.target if state == "unselected" else None)
            assert calls[-1] == (original.shape, name)

        assert has_optional_tab_selected(
            original, original_title, raw.target,
        ) == (source == "activity")

        if source == "activity":
            locate = nav._locate

            def simulate_missing_season_template(screen, anchor, *args, **kwargs):
                if anchor == "expedition_season_tab":
                    return None
                return locate(screen, anchor, *args, **kwargs)

            monkeypatch.setattr(nav, "_locate", simulate_missing_season_template)
            assert nav.observe_battle_menu_anchors_content(original).name == nav.observe(original).name == "battle_other_menu"


@pytest.mark.parametrize(("backend", "directory", "name", "expected"), [
    ("emulator", "epic7_achievement", "page_sim_live_20261109", "achievement"),
    ("emulator", "epic7_craft_equipment", "home", "craft_home"),
    ("emulator", "epic7_pet_adoption", "house", "pet_house"),
    ("pc", "epic7_pet_adoption", "house_pc_live_20261203", "pet_house"),
    ("emulator", "epic7_shop_refresh", "shop_top_live", "shop_refresh"),
    ("pc", "epic7_shop_refresh_pc", "secret_shop_page_pc_20261104_072013", "shop_refresh"),
    ("emulator", "epic7_sanctuary", "home", "sanctuary_home"),
    ("pc", "epic7_achievement_pc", "page_grey_pc_live_20261108", "achievement"),
    ("emulator", "epic7_world_boss", "knights_home", "knights_home"),
    ("pc", "epic7_world_boss", "knights_home_pc_live_20261103", "knights_home"),
    ("emulator", "epic7_world_boss", "worldboss_home", "worldboss_home"),
    ("pc", "epic7_world_boss", "worldboss_home_pc_live_20261103", "worldboss_home"),
    ("emulator", "epic7_navigation", "lobby", None),
    ("pc", "epic7_navigation", "lobby_bright_illustration_live_20261215", None),
])
def test_original_lobby_guard_distinguishes_competing_pages(backend, directory, name, expected, monkeypatch):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    render = read_rgb_fixture(Path(__file__).parent / "fixtures" / directory / (name + ".png"))
    frame_geometry.require_render_frame(render)

    def forbid(*_):
        pytest.fail("original navigation veto must not issue input")

    nav = Epic7Navigator(
        build_navigation_templates(TEMPLATES), Runtime(lambda: None, forbid, emit=lambda _: None),
    )
    with matcher.matching_backend(backend):
        baseline = nav.observe(render)
        if name == "worldboss_home_pc_live_20261103":
            assert nav._locate(render, "lobby_worldboss_select_team") is None
        original = nav.observe_navigation_blocker_content(render)
    if expected is None:
        assert baseline.name == "lobby" and original is None
    else:
        assert original is not None
        assert baseline.name == original.name == expected
        assert original.confidence == pytest.approx(baseline.confidence, abs=1e-4)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_original_season_switch_requires_confirmed_unselected_target(backend):
    source = fixture("expedition_battle_menu")
    clicks = []
    current = source.copy()
    runtime = Runtime(lambda: current.copy(), clicks.append, emit=lambda _: None)
    nav = Epic7Navigator(build_navigation_templates(TEMPLATES), runtime, sleep=lambda _: None)
    with matcher.matching_backend(backend):
        label = "expedition_season_tab"
        unselected = nav._locate_battle_switch(source, label)
        assert unselected is not None
        point = unselected.center
        assert point is not None
        x, y = point
        current[y+15:y+30, x-28:x+29] = (40, 72, 100)
        # The label locates normally; only the selection evidence became unclear.
        assert nav._locate(current, label) is not None
        assert nav._locate_battle_switch(current, label) is None
        with pytest.raises(RuntimeError, match="缺少导航锚点"):
            nav._transition("battle_menu", "season_menu", label, "打开赛季", source_screen=current)
    assert clicks == []


@pytest.mark.parametrize("arrival", ["lobby", "lobby_activity_updated_live_20261105_1909"])
@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("source", [
    "expedition_battle_menu", "expedition_season_menu", "battle_menu_third_tab_20261012",
])
def test_battle_tabs_return_home_via_quick_menu_not_escape(arrival, backend, source):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    # Independent historical screenshots, not a continuous capture from one client.
    frames = tuple(read_rgb_fixture(
        FIXTURES / f"{name}.png",
    ) for name in (source, "quick_menu_over_arena_live_20261030", arrival))
    for frame in frames:
        frame_geometry.require_render_frame(frame)
    route = (((1858, 51), "open-quick-menu"), ((1689, 893), "go-tavern"))
    attempts = []
    captures = [0, 0, 0]

    def capture():
        stage = len(attempts)
        captures[stage] += 1
        return frames[stage]

    class ReplayRuntime(Runtime):
        def click(self, point, action):
            assert frame_geometry.is_content_point(point)
            assert len(attempts) < len(route)
            assert (point, action) == route[len(attempts)]
            attempts.append((point, action))

        def back(self, _action):
            pytest.fail("The battle menu return contract must not send Esc")

    runtime = ReplayRuntime(
        capture=capture, click=lambda _: pytest.fail("Unexpected input"),
    )
    with matcher.matching_backend(backend):
        navigator = Epic7Navigator(
            build_navigation_templates(TEMPLATES), runtime, template_root=TEMPLATES, sleep=lambda _: None,
        )
        assert navigator.return_home() is frames[2]
    assert tuple(attempts) == route
    assert all(count >= 2 for count in captures)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_original_navigation_waits_for_a_known_page_without_input(monkeypatch, tmp_path, backend):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    unknown = fixture("lobby_spectator_live_20261122")
    known = game_pixels(fixture("arena_mode_regular_rank_20261005"))
    # Archive frames represent the two possible observations, not a continuous recording.
    captures = iter((unknown, unknown, unknown, known, known))
    clicks = []

    runtime = Runtime(
        lambda: next(captures).copy(), clicks.append,
        diagnostic_dir=tmp_path, emit=lambda _: None,
    )
    with matcher.matching_backend(backend):
        navigation = Epic7Navigator(
            build_navigation_templates(resolve_template_dir(TEMPLATES, backend)),
            runtime, sleep=lambda _: None, transition_frames=5,
        )
        np.testing.assert_array_equal(navigation._wait_for_page("arena_mode"), known)
    assert not clicks
    assert len(list(tmp_path.glob("*unknown_screen_unresolved.png"))) == 1

# #207 retains only the reported screen's public UI label strip in the fixture.
# The rest of the viewport in this regression is the existing archived hub.
@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_original_arena_entry_label_completes_both_navigation_hops(backend):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    lobby = game_pixels(fixture("lobby_activity_updated_live_20261105_1909"))
    mode = fixture("arena_mode_regular_rank_20261005").copy()
    strip = fixture("arena_entry_spring_label_20261221")
    mode[971:1048, 505:905] = strip
    ready = game_pixels(arena_fixture("npc_list"))
    clicks = []

    def capture():
        return (lobby if not clicks else mode if len(clicks) == 1 else ready).copy()

    runtime = Runtime(capture, clicks.append, emit=lambda _: None)
    templates = resolve_template_dir(TEMPLATES, backend)
    with matcher.matching_backend(backend):
        nav = Epic7Navigator(build_navigation_templates(templates), runtime,
                             template_root=templates, sleep=lambda _: None, transition_frames=8)
        nav.navigate("arena", lobby_screen=runtime.capture())
        assert nav.observe(ready).name == "arena_ready"
    assert len(clicks) == 2
    x, y = clicks[1]
    assert 685 <= x <= 725 and 978 <= y <= 1023


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_original_arena_label_rejects_other_modes_and_preserves_old_labels(backend):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    def raw(name):
        return game_pixels(fixture(name))

    mode = raw("arena_mode_regular_rank_20261005").copy()
    retry_slot = mode[975:1043, 505:901]
    retry_slot[:] = mode[975:1043, 1010:1406]
    clicks = []
    runtime = Runtime(lambda: mode, clicks.append, emit=lambda _: None)
    templates = resolve_template_dir(TEMPLATES, backend)
    with matcher.matching_backend(backend):
        nav = Epic7Navigator(build_navigation_templates(templates), runtime, template_root=templates)
        for name in ("arena_mode", "arena_mode_regular_20261005", "arena_mode_regular_rank_20261005"):
            screen = raw(name)
            assert nav.observe(screen).name == "arena_mode", name
            assert nav._locate(screen, "novice_arena") is not None, name
        for screen in (mode, raw("lobby"), game_pixels(arena_fixture("weekly_rank_start_popup"))):
            assert nav.observe(screen).name != "arena_mode"
            assert nav._locate(screen, "novice_arena") is None
    assert not clicks


@pytest.mark.parametrize(("backend", "overseas"), [("pc", False), ("emulator", True), ("emulator", False)])
def test_weekly_reward_short_label_keeps_wrong_tab_guard(backend, overseas):
    from auto_game_unified.games.epic7.navigation import _ArenaTabRecoveryAttempts

    with matcher.matching_backend(backend), matcher.overseas_text_scope():
        matcher.configure_overseas_text(overseas)
        nav = NavigationTests().navigator([])
        unknown = type("Obs", (), {"name": "unknown", "confidence": 0.0})()
        assert nav._locate(arena_fixture("arena_other_tab_live_20261124"), "arena_hub_title", 0.9)
        for name in ("gold_refresh_confirm_pc_live_20261206", "quick_wait_early_live_20261209",
                     "quick_wait_live_20261209"):
            screen = arena_fixture(name)
            assert not nav._recover_arena_wrong_tab(
                screen, unknown, ("arena_ready",), _ArenaTabRecoveryAttempts()
            )


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("transition", ["initial_wrong_page", "after_swipe_wrong_page",
                                        "after_swipe_exit_dialog", "already_selected",
                                        "after_swipe_selected", "after_swipe_row_visible"])
def test_original_activity_scan_rechecks_page_before_every_swipe(backend, transition):
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
    from auto_game_unified.games.epic7.activity_column import (
        ACTIVITY_SCROLL_X, ACTIVITY_SCROLL_START_Y, ACTIVITY_SCROLL_END_Y, ACTIVITY_SCROLL_MS,
    )
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    def native(name):
        return game_pixels(fixture(name)).copy()

    detail = native("activity_menu_detail_live_20261030")
    lobby = native("lobby_activity_updated_live_20261105_1909")
    dialog = native("exit_dialog_updated")
    selected = native("activity_web_promo_blue_selected_live_20261123")
    visible = native("activity_menu_raised_live_20261018")
    first, second, expected_page = {
        "initial_wrong_page": (lobby, lobby, "lobby"),
        "after_swipe_wrong_page": (detail, lobby, "lobby"),
        "after_swipe_exit_dialog": (detail, dialog, "exit_dialog"),
        "already_selected": (selected, selected, "activity_web_promo"),
        "after_swipe_selected": (detail, selected, "activity_web_promo"),
        "after_swipe_row_visible": (detail, visible, "activity_menu"),
    }[transition]
    swipes, clicks, backs = [], [], []
    runtime = Runtime(
        lambda: (second if swipes else first).copy(), clicks.append,
        swipe=lambda *args: swipes.append(args), back=lambda: backs.append(1),
    )
    root = resolve_template_dir(TEMPLATES, backend)
    with matcher.matching_backend(backend):
        nav = Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)
        assert nav.observe(second).name == expected_page
        if first is detail:
            assert nav.observe(detail).name == "activity_menu"
            assert nav._locate(detail, "activity_more") is None
            assert nav._locate(detail, "activity_more_selected") is None
            assert nav._locate(detail, "activity_web_entry") is None

        def scan():
            return nav._scan_activity_column(
                "activity_more", ("activity_web_promo",), "activity_menu",
                "选中更多精彩活动",
            )

        if transition in ("initial_wrong_page", "after_swipe_wrong_page",
                          "after_swipe_exit_dialog"):
            with pytest.raises(SceneEvidenceUnconfirmed, match="活动页扫描期间页面身份变化"):
                scan()
        else:
            result, found, reached = scan()
            assert np.array_equal(result, second)
            if transition == "after_swipe_row_visible":
                assert not reached and found is not None
                assert found == nav._locate(visible, "activity_more")
            else:
                assert reached and found is None

    assert not clicks and not backs
    if transition in ("initial_wrong_page", "already_selected"):
        assert swipes == []
    else:
        assert (ACTIVITY_SCROLL_START_Y, ACTIVITY_SCROLL_END_Y) == (448, 848)
        assert swipes == [(
            (ACTIVITY_SCROLL_X, ACTIVITY_SCROLL_START_Y),
            (ACTIVITY_SCROLL_X, ACTIVITY_SCROLL_END_Y),
            ACTIVITY_SCROLL_MS,
        )]


@pytest.mark.parametrize(
    ("name", "center"),
    [
        ("activity_web_promo_arrow_top_live_20261230", (137, 258)),
        ("activity_web_promo_arrow_scrolled_live_20261230", (137, 128)),
    ],
)
def test_new_arrow_activity_promo(name, center):
    frame = fixture(name)
    nav = Epic7Navigator(build_navigation_templates(TEMPLATES), Runtime(lambda: frame, lambda _: None))
    assert nav.observe(frame).name == "activity_web_promo"
    row = nav._locate(frame, "activity_more_selected")
    assert row is not None
    assert abs(row.center[0] - center[0]) <= 3 and abs(row.center[1] - center[1]) <= 3
    assert nav._locate(frame, "activity_more") is None
    gate = nav._locate(frame, "web_activity_gate")
    assert gate is not None and gate.center == (1722, 933)
    _, match, reached = nav._scan_activity_column(
        "activity_more", ("activity_web_promo",), "activity_menu", "select"
    )
    assert match is None and reached


def test_arrow_promo_uses_current_gate_location():
    # Controlled displacement of the real gate pixels: not a new live sample.
    frame = fixture("activity_web_promo_arrow_top_live_20261230").copy()
    frame[868:1008, 1500:1880] = frame[868:1008, 1540:1920].copy()
    frame[868:1008, 1880:1920] = 0
    clicks = []
    nav = NavigationTests().navigator([fixture("web_activity_list_live_20261006")] * 4, clicks=clicks)
    assert nav.observe(frame).name == "activity_web_promo"
    expected = nav._locate(frame, "web_activity_gate")
    assert expected is not None and expected.center == (1682, 933)
    nav._transition(
        "activity_web_promo", "web_activity_list", "web_activity_gate", "open",
        source_screen=capture_replayed_source(nav, frame), fixed_point=(1722, 933),
    )
    assert clicks == [(1682, 933)]


def test_arrow_promo_does_not_click_historical_gate_point_if_missing():
    frame = fixture("activity_web_promo_arrow_top_live_20261230").copy()
    frame[868:1008, 1500:1920] = 0
    clicks = []
    nav = NavigationTests().navigator([frame] * 20, clicks=clicks)
    assert nav.observe(frame).name == "activity_web_promo"
    assert nav._locate(frame, "web_activity_gate") is None
    with pytest.raises(RuntimeError, match="web_activity_gate"):
        nav._transition(
            "activity_web_promo", "web_activity_list", "web_activity_gate", "open",
            source_screen=capture_replayed_source(nav, frame), fixed_point=(1722, 933),
        )
    assert clicks == []


@pytest.mark.parametrize("name", [
    "activity_menu_live_20261006",
    "activity_menu_shifted_live_20261007",
    "activity_menu_detail_live_20261030",
    "activity_menu_scrolled_live_20261122",
    "lobby_activity_updated_live_20261105_1909",
    "web_activity_list_live_20261006",
])
def test_arrow_activity_selected_template_rejects_other_pages(name):
    frame = fixture(name)
    nav = Epic7Navigator(build_navigation_templates(TEMPLATES), Runtime(lambda: frame, lambda _: None))
    assert nav._locate(frame, "activity_more_selected_arrow") is None


@pytest.mark.parametrize("name", [
    "activity_menu_arrow_unselected_winter_live_20261231",
    "activity_menu_arrow_unselected_dragon_live_20261231",
])
def test_current_activity_row_gray_without_arrow_is_unselected(name):
    frame = fixture(name)
    nav = Epic7Navigator(build_navigation_templates(TEMPLATES), Runtime(lambda: frame, lambda _: None))
    assert nav.observe(frame).name == "activity_menu"
    assert nav._locate(frame, "activity_more_selected") is None
    match = nav._locate(frame, "activity_more")
    assert match is not None and abs(match.center[0] - 137) <= 3 and abs(match.center[1] - 258) <= 3


@pytest.mark.parametrize(
    ("collapsed", "expanded", "selected"),
    [
        ("activity_menu_web_group_collapsed_live_20261231", "activity_menu_arrow_unselected_winter_live_20261231", False),
        ("activity_promo_web_group_collapsed_live_20261231", "activity_web_promo_arrow_top_live_20261230", True),
    ],
)
def test_current_activity_expands_only_web_group_before_selecting(collapsed, expanded, selected):
    before = fixture(collapsed)
    after = fixture(expanded)
    clicks = []
    nav = NavigationTests().navigator([before, after], clicks=clicks)
    group = nav._locate(before, "activity_web_entry_label")
    assert group is not None
    assert nav._activity_fold_marker(before, group) is not None
    assert nav._locate(before, "activity_more") is None
    out, match, reached = nav._scan_activity_column(
        "activity_more", ("activity_web_promo",), "activity_menu", "select"
    )
    assert len(clicks) == 1 and abs(clicks[0][0] - 315) <= 3 and abs(clicks[0][1] - 164) <= 3
    assert np.array_equal(out, after)
    assert reached is selected
    if selected:
        assert match is None
    else:
        assert match is not None and abs(match.center[0] - 137) <= 3


def test_current_activity_failed_expand_does_not_repeat_or_swipe():
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed

    before = fixture("activity_menu_web_group_collapsed_live_20261231")
    clicks = []
    nav = NavigationTests().navigator([before] * 12, clicks=clicks)
    with pytest.raises(SceneEvidenceUnconfirmed, match="展开"):
        nav._scan_activity_column("activity_more", ("activity_web_promo",), "activity_menu", "select")
    assert len(clicks) == 1


def test_current_activity_web_list_still_uses_existing_community_anchor():
    frame = fixture("web_activity_list_live_20261231")
    nav = Epic7Navigator(build_navigation_templates(TEMPLATES), Runtime(lambda: frame, lambda _: None))
    assert nav.observe(frame).name == "web_activity_list"
    match = nav._locate(frame, "web_community")
    assert match is not None and 1600 <= match.center[0] <= 1760 and 160 <= match.center[1] <= 255


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_current_activity_shared_layout_reuses_existing_regions_and_state(backend):
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    unselected = fixture("activity_menu_arrow_unselected_dragon_live_20261231")
    selected = fixture("activity_web_promo_arrow_top_live_20261230")
    folded = fixture("activity_promo_web_group_collapsed_live_20261231")
    nav = Epic7Navigator(
        build_navigation_templates(resolve_template_dir(TEMPLATES, backend)),
        Runtime(lambda: unselected, lambda _: pytest.fail("observe must not click")),
    )
    assert nav.observe(unselected).name == "activity_menu"
    assert nav.observe(selected).name == "activity_web_promo"
    assert nav.observe(folded).name == "activity_menu"
    group = nav._locate(folded, "activity_web_entry_label")
    assert group is not None and nav._activity_fold_marker(folded, group) is not None
    # Real matched gray/white text state must not be inferred from correlation alone.
    for frame_, expected in ((selected, "activity_more_selected"), (unselected, "activity_more")):
        assert nav._locate(frame_, expected) is not None
        assert nav._locate(frame_, "activity_more" if expected == "activity_more_selected" else "activity_more_selected") is None


def test_current_activity_conflicting_arrow_and_text_brightness_do_not_authorize():
    gray = fixture("activity_menu_arrow_unselected_dragon_live_20261231")
    white = fixture("activity_web_promo_arrow_top_live_20261230")
    nav = Epic7Navigator(build_navigation_templates(TEMPLATES), Runtime(lambda: gray, lambda _: None))
    # Controlled contradictory-state cases derived from real pixels, not live fixtures.
    gray_arrow = gray.copy()
    gray_arrow[239:278, 8:46] = white[239:278, 8:46]
    white_without_arrow = white.copy()
    white_without_arrow[239:278, 8:46] = gray[239:278, 8:46]
    for frame_ in (gray_arrow, white_without_arrow):
        assert nav._locate(frame_, "activity_more_row_label") is not None
        assert nav._locate(frame_, "activity_more") is None
        assert nav._locate(frame_, "activity_more_selected") is None
