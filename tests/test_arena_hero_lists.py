"""竞技场避战名单、优先名单的筛选契约与英雄识别回归。"""

import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from auto_game_unified.games.epic7.arena import (
    ArenaRunner,
    ArenaStateMachine,
    build_templates,
)
from auto_game_unified.games.epic7.hero_match import (
    TIER_NORMAL,
    TIER_OUT,
    TIER_WHITE,
    HeroMatcher,
    OpponentTeam,
    default_library_dir,
    library_names,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_arena"
TEMPLATES = ROOT / "games" / "epic7" / "templates"

HAS_LIBRARY = default_library_dir().is_dir() and bool(
    library_names(default_library_dir())
)
NEEDS_LIBRARY = unittest.skipUnless(
    HAS_LIBRARY, "缺少图鉴库（templates/arena/heroes_pokedex）"
)


def load_frame(name: str) -> np.ndarray:
    image = cv2.imread(str(FIXTURES / f"{name}.png"))
    assert image.shape == (1080, 1920, 3)
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


def team(index: int, heroes: list[str], unknown: int = 0) -> OpponentTeam:
    return OpponentTeam(index=index, heroes=heroes, unknown=unknown)


class JudgeRowTests(unittest.TestCase):
    """口径：这一行进白名单优先组、普通组，还是出局。"""

    def judge(self, heroes, *, black, white, conflict="blacklist"):
        from auto_game_unified.games.epic7.hero_match import judge_row

        return judge_row(
            team(0, heroes),
            blacklist=set(black),
            whitelist=set(white),
            conflict=conflict,
        )

    def test_black_hit_eliminates_the_row(self):
        verdict = self.judge(["A", "B"], black={"A"}, white=set())
        self.assertEqual(TIER_OUT, verdict.tier)
        self.assertIn("命中避战名单", verdict.reason)

    def test_white_hit_puts_the_row_in_the_priority_group(self):
        verdict = self.judge(["A", "B"], black=set(), white={"B"})
        self.assertEqual(TIER_WHITE, verdict.tier)

    def test_no_hit_at_all_falls_back_to_the_normal_group(self):
        """⚠️ 这是本次纠正的核心：白名单没命中 **不是出局**，只是不优先。"""
        verdict = self.judge(["A", "B"], black={"X"}, white={"Y"})
        self.assertEqual(TIER_NORMAL, verdict.tier)
        self.assertTrue(verdict.keep)

    def test_both_lists_hit_follows_setting_not_counts(self):
        """两边都命中时只按设置处置，不再比命中数量。"""
        # 白名单命中更多，默认仍按避战名单跳过。
        skipped = self.judge(["A", "B", "C"], black={"A"}, white={"B", "C"})
        self.assertEqual(TIER_OUT, skipped.tier)
        self.assertIn("两份名单都命中", skipped.reason)
        # 黑名单命中更多，设置为优先名单时仍照打。
        kept = self.judge(
            ["A", "B", "C"], black={"A", "C"}, white={"B"}, conflict="whitelist"
        )
        self.assertEqual(TIER_WHITE, kept.tier)
        self.assertIn("两份名单都命中", kept.reason)

    def test_equal_counts_follow_the_setting(self):
        skipped = self.judge(["A", "B"], black={"A"}, white={"B"})
        self.assertEqual(TIER_OUT, skipped.tier)
        kept = self.judge(["A", "B"], black={"A"}, white={"B"}, conflict="whitelist")
        self.assertEqual(TIER_WHITE, kept.tier)

    def test_unrecognised_team_falls_back_to_the_normal_group(self):
        """四个头像全认不出 = 两边都没命中，进普通组（白名单只是偏好）。"""
        self.assertEqual(TIER_NORMAL, self.judge([], black={"X"}, white={"Y"}).tier)

    def test_no_lists_means_no_filtering(self):
        self.assertEqual(TIER_NORMAL, self.judge(["A"], black=set(), white=set()).tier)


@NEEDS_LIBRARY
class RecognitionTests(unittest.TestCase):
    """识别层：真帧上该认的认出、弱证据不许猜。"""

    # 真实原图 failed_first_opponent 的三个对手阵容。
    TEAMS = (
        ("灵眼的瑟琳", "调香师维波里丝", "迪埃妮", "天秤之主"),
        ("执行官维德瑞", "组长亚露嘉", "天秤之主", "深海之眼芙米尔"),
        ("起源拉斯", "调香师维波里丝", "诺托斯", "战术型可丽"),
    )
    KNOWN = sorted({name for row in TEAMS for name in row})

    def test_recorded_list_page_is_recognised(self):
        matcher = HeroMatcher(default_library_dir(), self.KNOWN)
        self.assertEqual([], matcher.missing_names)
        teams = matcher.identify_screen(load_frame("failed_first_opponent"))
        self.assertEqual(3, len(teams))
        for expected, observed in zip(self.TEAMS, teams, strict=True):
            self.assertEqual(set(expected), set(observed.heroes))
            self.assertEqual(0, observed.unknown)

    def test_empty_slots_are_not_guessed(self):
        """第 1 行除首格外三个空槽位必须全部计入 unknown，禁止猜测英雄身份。"""
        matcher = HeroMatcher(default_library_dir(), self.KNOWN)
        # 人工遮住三个头像，仅用于证伪空槽猜测；不是实机原图覆盖。
        from auto_game_unified.games.epic7.hero_match import OPPONENT_COLUMNS, OPPONENT_RADIUS, OPPONENT_ROWS

        frame = load_frame("failed_first_opponent").copy()
        y = OPPONENT_ROWS[0]
        r = OPPONENT_RADIUS
        for x in OPPONENT_COLUMNS[1:]:
            frame[y-r:y+r, x-r:x+r] = 0
        teams = matcher.identify_screen(frame)
        self.assertEqual(3, teams[0].unknown)
        self.assertEqual({"灵眼的瑟琳"}, set(teams[0].heroes))

    def test_screen_cache_keeps_the_same_verdict_for_the_same_frame(self):
        """同一帧只识别一次：主循环每秒都问，重复识别会拖慢整条路线。"""
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        runtime = _FakeRuntime()
        runner = ArenaRunner(
            machine,
            runtime,  # type: ignore[arg-type]
            hero_blacklist=["天秤之主", "诺托斯"],
        )
        matcher = runner._hero_matcher
        calls: list[np.ndarray] = []
        original = matcher.identify_screen

        def spy(screen: np.ndarray):
            calls.append(screen)
            return original(screen)

        matcher.identify_screen = spy  # type: ignore[method-assign]
        frame = load_frame("failed_first_opponent")
        runner.machine.opponent_filter(frame, [0, 1, 2])
        runner.machine.opponent_filter(frame, [0, 1, 2])
        self.assertEqual(1, len(calls))
        # 实机第一、二行命中天秤之主，第三行命中诺托斯，整页被否掉。
        self.assertEqual([], list(runner.machine.opponent_filter(frame, [0, 1, 2])))


    def test_more_whitelist_hits_beat_fewer_even_with_worse_points(self):
        """白名单组内先比命中数：命中两名的队排在命中一名的队前面，哪怕积分更低。"""
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        runner = ArenaRunner(
            machine,
            _FakeRuntime(),  # type: ignore[arg-type]
            hero_whitelist=["维多丽卡", "蒙茉朗西"],
            opponent_preference="highest",
        )
        # ⚠️ 名单里的名字必须真实存在于图鉴库，否则识别器加载不到模板、
        # 过滤器根本不会挂上（那样就不是在测排序了）。
        teams = [
            OpponentTeam(index=0, heroes=["维多丽卡"]),
            OpponentTeam(index=1, heroes=["维多丽卡", "蒙茉朗西"]),
            OpponentTeam(index=2, heroes=["卡麦萝兹"]),
        ]
        with patch.object(HeroMatcher, "identify_screen", return_value=teams):
            with patch(
                "auto_game_unified.games.epic7.arena.read_opponent_points",
                return_value=(999, 1, 500),
            ):
                frame = load_frame("weekly_reward_claimed_live_20261117")
                kept = list(runner.machine.opponent_filter(frame, [0, 1, 2]))
        # 第 2 行命中两名白名单英雄但积分只有 1；仍排第一。
        self.assertEqual(1, kept[0])
        # 命中一名的那行其次，普通组最后。
        self.assertEqual([1, 0, 2], kept)

    def test_missing_the_whitelist_still_leaves_the_page_playable(self):
        """未命中优先名单时保留普通组，不因此反复刷新。"""
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        runner = ArenaRunner(
            machine,
            _FakeRuntime(),  # type: ignore[arg-type]
            hero_whitelist=["维多丽卡"],
        )
        others = [
            OpponentTeam(index=0, heroes=["甲"]),
            OpponentTeam(index=1, heroes=["乙"]),
            OpponentTeam(index=2, heroes=["丙"]),
        ]
        with patch.object(HeroMatcher, "identify_screen", return_value=others):
            frame = load_frame("weekly_reward_claimed_live_20261117")
            kept = list(runner.machine.opponent_filter(frame, [0, 1, 2]))
        self.assertEqual([0, 1, 2], kept)
        self.assertIn("无优先名单命中", runner.machine.filter_note)

    def test_whitelist_hit_wins_over_the_points_preference(self):
        """白名单是**优先**：命中的行排在最前，积分偏好只在组内起作用。"""
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        runner = ArenaRunner(
            machine,
            _FakeRuntime(),  # type: ignore[arg-type]
            hero_whitelist=["维多丽卡"],
            opponent_preference="highest",
        )
        teams = [
            OpponentTeam(index=0, heroes=["甲"]),
            OpponentTeam(index=1, heroes=["维多丽卡"]),
            OpponentTeam(index=2, heroes=["丙"]),
        ]
        with patch.object(HeroMatcher, "identify_screen", return_value=teams):
            with patch(
                "auto_game_unified.games.epic7.arena.read_opponent_points",
                return_value=(999, 1, 500),
            ):
                frame = load_frame("weekly_reward_claimed_live_20261117")
                kept = list(runner.machine.opponent_filter(frame, [0, 1, 2]))
        # 第 2 行积分最低（1），但它命中白名单 ⇒ 仍然排第一。
        self.assertEqual(1, kept[0])
        # 其余两行按「积分最高」排：第 1 行 999 > 第 3 行 500。
        self.assertEqual([1, 0, 2], kept)

    def test_all_unknown_points_keep_list_group_priority_and_reason(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES), choose_opponent=lambda safe: safe[-1])
        ArenaRunner(
            machine,
            _FakeRuntime(),  # type: ignore[arg-type]
            hero_whitelist=["维多丽卡"],
            opponent_preference="highest",
        )
        teams = [
            OpponentTeam(index=0, heroes=["甲"]),
            OpponentTeam(index=1, heroes=["维多丽卡"]),
            OpponentTeam(index=2, heroes=["丙"]),
        ]
        with (
            patch.object(HeroMatcher, "identify_screen", return_value=teams),
            patch("auto_game_unified.games.epic7.arena.read_opponent_points", return_value=(None, None, None)),
        ):
            action = machine.next_action(load_frame("weekly_reward_claimed_live_20261117"))

        self.assertEqual("select-opponent", action.name)
        self.assertEqual(1, machine._selected_opponent)
        self.assertIn("优先名单组=[1]", action.reason)
        self.assertNotIn("对手偏好未生效", action.reason)


class NpcBattlePreferenceTests(unittest.TestCase):
    """NPC 对战不套用玩家名单与积分偏好（2026-12-09 日志误报回归）。"""

    def test_npc_source_skips_install_and_says_so(self):
        """显式 NPC 对战不加载英雄名单：不挂过滤器，并在启动日志如实说明。"""
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        runtime = _FakeRuntime()
        ArenaRunner(
            machine,
            runtime,  # type: ignore[arg-type]
            opponent_source="npc",
            opponent_preference="lowest",
            hero_blacklist=["维多丽卡"],
            hero_whitelist=["艾丝黛"],
        )
        self.assertIsNone(machine.opponent_filter)
        self.assertFalse(machine._player_preferences_active(load_frame("npc_list")))
        self.assertTrue(
            any("不套用英雄名单" in message for message in runtime.messages)
        )

    def test_npc_list_page_does_not_report_whitelist_sorting(self):
        """玩家页留下的名单说明不得带到 NPC 页，也不得再调用过滤器。"""
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        calls: list[int] = []

        def stub_filter(screen, safe):
            calls.append(1)
            return list(safe)

        machine.opponent_filter = stub_filter
        machine.filter_note = "优先名单组=[1] 普通组=[0]"
        machine.choose_opponent = lambda safe: safe[0]

        action = machine._list_action(load_frame("npc_list"))

        self.assertEqual([], calls)
        self.assertNotIn("已按优先名单", action.reason)
        self.assertIn("NPC 对战不套用", action.reason)

    def test_npc_source_picks_a_challengeable_row_without_preferences(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        machine.opponent_source = "npc"
        machine.choose_opponent = lambda safe: safe[0]
        frame = load_frame("npc_list")

        action = machine._list_action(frame)

        self.assertIn("NPC 对战不套用", action.reason)
        self.assertNotIn("对手偏好未生效", action.reason)
        self.assertEqual(machine._opponent_point(frame, 0), action.point)

    def test_player_list_keeps_the_whitelist_sorting_note(self):
        """玩家页的名单排序说明必须保留，不能被 NPC 修复顺手改掉。"""
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        machine.opponent_filter = lambda screen, safe: list(safe)
        machine.filter_note = "优先名单组=[1] 普通组=[0]"

        action = machine._list_action(load_frame("weekly_reward_claimed_live_20261117"))

        self.assertIn("优先名单组=[1]", action.reason)


class EmptyPageStopTests(unittest.TestCase):
    """整页被否掉时继续刷新，不由名单页数提前收尾。"""

    @NEEDS_LIBRARY
    def test_consecutive_filtered_pages_do_not_end_the_route(self):
        machine = ArenaStateMachine(build_templates(TEMPLATES))
        runtime = _FakeRuntime()
        runner = ArenaRunner(
            machine,
            runtime,  # type: ignore[arg-type]
            hero_blacklist=["维多丽卡"],
        )
        all_black = [
            OpponentTeam(index=0, heroes=["维多丽卡"]),
            OpponentTeam(index=1, heroes=["维多丽卡"]),
            OpponentTeam(index=2, heroes=["维多丽卡"]),
        ]
        with patch.object(HeroMatcher, "identify_screen", return_value=all_black):
            for index in range(5):
                # 各帧彼此不同，绕过「同一帧复用结论」的缓存。
                frame = load_frame("failed_first_opponent").copy()
                frame[0, index] = 255
                self.assertEqual([], runner.machine.opponent_filter(frame, [0, 1, 2]))
        self.assertEqual(5, runner._hero_filter_empty_streak)


class _FakeRuntime:
    dry_run = False
    diagnostic_dir = None

    def __init__(self) -> None:
        self.messages: list[str] = []

    def log(self, message: str) -> None:
        self.messages.append(message)

    def now(self) -> float:
        return 0.0

    def capture(self) -> np.ndarray:
        return np.zeros((1080, 1920, 3), dtype=np.uint8)

    def click(self, point, name) -> None:
        del point, name


if __name__ == "__main__":
    unittest.main()


def test_unmeasured_hero_correlation_not_reported_as_zero(tmp_path):
    from auto_game_unified.core.image_io import imwrite
    from auto_game_unified.core.recognition_trace import recognition_scope, recognition_snapshot

    imwrite(tmp_path / "hero.png", np.zeros((112, 112, 3), dtype=np.uint8))
    match = HeroMatcher(tmp_path, ["hero"])
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    with recognition_scope():
        teams = match.identify_screen(screen)
        records = recognition_snapshot()
    assert all(team.unknown == 4 for team in teams)
    assert len(records) == 12
    assert all(event["score"] is None for event in records)
    assert all(event["details"]["warp_measured"] is False for event in records)
