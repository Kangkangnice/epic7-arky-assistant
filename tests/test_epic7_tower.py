"""月塔（欧多马顿塔塔）状态机与战斗适配器的离线护栏。

覆盖范围对齐 ``test_epic7_expedition.py``：判据分离度、状态矩阵、每层的
动作链、计数口径、以及「模板缺席不许静默降级」的白名单钉子。

⚠️ 全部夹具读图必须走 ``cv2.imread`` + ``COLOR_BGR2RGB``（``load_template``
也是 RGB 口径）。用 BGR 直接喂进去，匹配分数会莫名掉到阈值以下 —— 这不是
判据的问题，是色彩口径的问题（见 ``topics/lessons``）。
"""

import dataclasses
import unittest
from pathlib import Path

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.battle_supervisor import AutoBattleState, valid_game_frame
from auto_game_unified.games.epic7.evidence.diagnostics import inspect_profile
from auto_game_unified.core.matcher import find_best_template, load_template, matching_backend
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.evidence.tower import build_tower_evidence
from auto_game_unified.games.epic7.evidence.tower import REFERENCE_SIZE
from auto_game_unified.games.epic7.stamina import StaminaBudget
from auto_game_unified.games.epic7.template_paths import TemplateDir, resolve_template_dir
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen
from auto_game_unified.games.epic7.tower import (
    FloorTooHard,
    FloorsConquered,
    StaminaShortage,
    TowerRunner,
    TowerState,
    TowerStateMachine,
    build_tower_templates,
)


SIZE = (1080, 1920, 3)
ROOT = Path(__file__).resolve().parents[1]
TEMPLATES_DIR = ROOT / "games" / "epic7" / "templates" / "tower"
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_tower"

# 每张夹具**只该**属于哪个状态。改判据前先看这张表 —— 它是「页面唯一性」的
# 真值来源，任何一行多打一个 YES 都是误报。
FIXTURE_STATES: dict[str, TowerState] = {
    "home": TowerState.HOME,
    "home_2": TowerState.HOME,
    "home_alt": TowerState.HOME,
    "floor_list": TowerState.FLOOR_LIST,
    "floor_list_2": TowerState.FLOOR_LIST,
    "floor_list_alt": TowerState.FLOOR_LIST,
    "team": TowerState.TEAM,
    "team_next_floor": TowerState.TEAM,
    # 2026-10-31 第 20 层事故帧：「战斗指南」战力差警告**盖在准备战斗页上**。
    # ⚠️ 它在状态上**仍然是 TEAM**（弹窗半透明，底下的两个锚点照样命中）——
    # 这正是当初连点四次「战斗开始」的原因；区别只在 `next_action` 里
    # 先认弹窗、改成点「确认」。
    "battle_guide": TowerState.TEAM,
    # ⚠️ `hero_restore`（「英雄恢复」页）**不在**这张表里 —— 它和 `battle_guide`
    # 不一样：那一页把底下的准备战斗页压得更暗，`prepare_title` /
    # `team_battle_start` 只剩 **0.78**（不过阈）⇒ `is_in_state(TEAM)` 不成立。
    # 它靠 `hero_restore_title` 单独认，`next_action` 里按 state=TEAM 分派到子页面分支。
    "card": TowerState.CARD,
    "card_unselected": TowerState.CARD,
    "card_selected": TowerState.CARD,
    "result": TowerState.RESULT,
    # 打满 25 层那一次的结算页（右下角按钮是「征服」而不是「下一层」）。
    # ⚠️ 它**仍然是结算页**（`RESULT`），不是终点屏 —— 终点是下面那张征服弹窗。
    "result_conquered_floor": TowerState.RESULT,
    # 打满后的「征服欧多马顿塔」叙述屏 = **整条路线的终点**。
    "conquered": TowerState.CONQUERED,
}

# 判据 -> 该判据「本页」的夹具名。分离度断言用它区分正负样本。
JUDGE_OWNERS: dict[str, tuple[str, ...]] = {
    "season_tower_title": ("season", "season_2"),
    "home_enter": ("home", "home_2", "home_alt"),
    "floor_select_team": ("floor_list", "floor_list_2", "floor_list_alt"),
    "team_battle_start": ("team", "team_next_floor", "battle_guide"),
    # ⚠️ `battle_guide` **也是这两枚的正样本**：那一帧是「战斗指南」战力差警告
    # **盖在准备战斗页上**，弹窗半透明 ⇒ 底下两个锚点照样 0.95+ 命中。
    # 这不是判据退化，正是当初连点四次「战斗开始」的成因（见 next_action 的子页面分支）。
    # ⚠️ 但 `hero_restore` **不是**：那一页压得更暗，这两枚只有 0.78 ⇒ 它是负样本。
    "prepare_title": ("team", "team_next_floor", "battle_guide"),
    "card_decide": ("card", "card_unselected", "card_selected"),
    "card_hint": ("card", "card_unselected", "card_selected"),
    # ⚠️ 两张结算页都算 `result_clear` 的**正样本**：25 层那张只是右下角换了字、
    # 少了体力条，CLEAR 本身与普通层一模一样（实测 0.9327 / 1.0000 都过阈）。
    # 把它当负样本会让「分离度」断言拿「本页自己的另一张」去比自己 —— 那是假红。
    "result_clear": ("result", "result_conquered_floor"),
    # 终点屏的判据。⚠️ 它在 `conquered.png` 上 1.0000、其余最高 0.2810。
    "conquer_title": ("conquered",),
    # 「战斗指南」战力差警告标题（复用 story 的模板）。2026-10-31 实测：
    # 本帧 0.9956，其余帧最高 0.38（底下的准备战斗页并不包含这行标题）。
    "battle_guide_title": ("battle_guide",),
    # 「英雄恢复」页标题（本路线自裁）。2026-10-31 实测：本帧 1.0000，
    # 其余帧最高 0.5668（`conquered.png`）。
    "hero_restore_title": ("hero_restore",),
    # 「FAILED」大字（白掩膜口径）。夹具 = 2026-10-31 第 22 层实跑的诊断帧
    # （当时被报成 `battle_unrecognized` 假故障，2026-11-01 接线成正常业务退出）。
    # 实测：本帧 1.0000；其余夹具帧最高 0.5556（`floor_select_team` 帧上）。
    "battle_failed": ("battle_failed",),
}

# 「同一页的变体」：这些帧**不是另一页**，只是在某一页上又盖了一层/压暗了一层，
# 所以拿它们当负样本算「分离度」会得到必然很小的间隔 —— 那是同页内的变化，不是判据退化。
#
# 目前只有一条：`hero_restore`（「英雄恢复」页）把底下的准备战斗页压暗，
# `prepare_title` / `team_battle_start` 掉到 **0.7778**（不过阈）。
# ⚠️ 别把它加进 `JUDGE_OWNERS` —— 0.7778 < 0.88，会让「本页必须过阈」那条直接失败。
_SAME_PAGE_VARIANTS: dict[str, frozenset[str]] = {
    "team_battle_start": frozenset({"hero_restore"}),
    "prepare_title": frozenset({"hero_restore"}),
}


def pattern(seed: int) -> np.ndarray:
    """随机噪点模板 —— **只能**用于 `screen_with()` 合成的画面。

    ⚠️ 千万别拿它去匹配真机夹具：噪点模板在 1920×1080 的真图上会随缘落在
    region 内的任意位置，命中与否完全看运气（本文件初版就是这么写的，
    36 条用例集体变红）。真机夹具一律走 `real_machine()` / `build_tower_templates()`。
    """
    return np.random.default_rng(seed).integers(0, 256, (24, 48, 3), dtype=np.uint8)


# 合成画面用的假模板（任意形状，只要能「贴上去再认出来」）。
FAKE = {
    "season_tower_title": pattern(1),
    "home_enter": pattern(2),
    "floor_select_team": pattern(3),
    "team_battle_start": pattern(4),
    "prepare_title": pattern(5),
    "card_decide": pattern(6),
    "card_hint": pattern(7),
    "result_clear": pattern(8),
    "auto_off": pattern(9),
}


def screen_with(*items: tuple[np.ndarray, tuple[int, int]]) -> np.ndarray:
    screen = np.zeros(SIZE, dtype=np.uint8)
    for template, (x, y) in items:
        height, width = template.shape[:2]
        screen[y : y + height, x : x + width] = template
    return screen


def _original(frame):
    frame_geometry.require_render_frame(frame)
    return frame


PC_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_tower_pc"


def recorded_screen(name: str) -> np.ndarray:
    path = FIXTURES / f"{name}.png"
    return _original(cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB))


def recorded_pc_screen(name: str) -> np.ndarray:
    path = PC_FIXTURES / f"{name}.png"
    return _original(cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB))


def real_machine(state: TowerState = TowerState.HOME) -> TowerStateMachine:
    """**所有跟真机夹具打交道**的用例都必须用这个 —— 真模板 + 真区域。"""
    return TowerStateMachine(build_tower_templates(TEMPLATES_DIR), initial_state=state)


def pc_machine_at(state: TowerState = TowerState.HOME) -> TowerStateMachine:
    """使用 PC 识别画像装配共享模板，回放真实 PC 原帧。"""
    return TowerStateMachine(
        build_tower_templates(TemplateDir(TEMPLATES_DIR, "pc")),
        initial_state=state,
    )


class TowerStateMachineTests(unittest.TestCase):
    def machine(self, state=TowerState.HOME):
        """真模板起的机器（夹具用例的默认选择）。"""
        return real_machine(state)

    # ---- 判据分离度 ----

    def test_the_reset_confirm_popup_is_answered_with_confirm(self):
        """已征服阶段的重置确认覆盖层优先于主页入场；底页 home_enter 仍为 0.9995，须产生 confirm-reset 而非 enter-tower。"""
        machine = self.machine()
        screen = screen_with((machine.templates.reset_confirm_title, (775, 471)))

        action = machine.next_action(screen)

        self.assertIsNotNone(action)
        self.assertEqual(
            "confirm-reset",
            action.name,
            "弹窗帧上走了别的分支 —— 判定顺序反了？",
        )
        self.assertEqual(
            TowerStateMachine._POINT_RESET_CONFIRM,
            action.point,
            "确认按钮的点击点不对",
        )
        self.assertEqual(
            (TowerState.FLOOR_LIST,),
            action.target_states,
            "确认之后应当等「楼层列表」",
        )

    def test_every_judge_clears_its_threshold_with_a_wide_margin(self):
        """判据必须「本页最低分」与「他页最高分」之间留出余量。

        ⚠️ 断言用的正/负样本名单（``JUDGE_OWNERS``）是**独立写死**的，不遍历
        状态机里的任何常量 —— 否则实现一改断言跟着改，注入违规纹丝不动。
        """
        real = build_tower_templates(TEMPLATES_DIR)
        own_scores: dict[str, list[float]] = {judge: [] for judge in JUDGE_OWNERS}
        other_scores: dict[str, list[float]] = {judge: [] for judge in JUDGE_OWNERS}
        for path in sorted(FIXTURES.glob("*.png")):
            image = cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB)
            for judge, owners in JUDGE_OWNERS.items():
                if path.stem in owners:
                    scores = own_scores[judge]
                elif path.stem not in _SAME_PAGE_VARIANTS.get(judge, ()):
                    scores = other_scores[judge]
                else:
                    continue
                match = find_best_template(
                    image, getattr(real, judge), region=TowerStateMachine._REGIONS[judge],
                    reference_size=(1920, 1080),
                )
                scores.append(match.score)

        for judge, owners in sorted(JUDGE_OWNERS.items()):
            with self.subTest(judge=judge):
                self.assertEqual(len(own_scores[judge]), len(owners))
                own_min = min(own_scores[judge])
                other_max = max(other_scores[judge])
                self.assertGreater(own_min, 0.88)
                self.assertLess(other_max, 0.88)
                # 余量门槛：实测最小 +0.41（floor_select_team / team_battle_start）。
                # 留 0.30 做下限，既拦住「刚好擦线」的漂移，又不至于卡住小改动。
                self.assertGreater(
                    own_min - other_max,
                    0.30,
                    f"{judge} 分离度不足：本页最低 {own_min:.4f} "
                    f"他页最高 {other_max:.4f}",
                )

    # ---- 页面唯一性 ----

    def test_every_fixture_matches_exactly_one_page(self):
        """17 张夹具使用独立期望状态表验证互斥。BATTLE 允许结算页作为交接证据，由单独测试覆盖；不能从枚举自动生成期望。"""
        machine = self.machine()
        pages = [
            TowerState.HOME,
            TowerState.FLOOR_LIST,
            TowerState.TEAM,
            TowerState.CARD,
            TowerState.RESULT,
            TowerState.CONQUERED,
        ]
        for name, expected in sorted(FIXTURE_STATES.items()):
            screen = recorded_screen(name)
            hits = [page.value for page in pages if machine.is_in_state(screen, page)]
            with self.subTest(fixture=name, expected=expected.value):
                self.assertIn(expected.value, hits)
                # 业务页之间必须严格互斥。
                self.assertEqual([expected.value], hits)
        # 反向：结算页**必须**同时被 BATTLE 接受，否则监督接不住最后那一下。
        for name in ("result",):
            with self.subTest(fixture=name, state="battle"):
                self.assertTrue(
                    machine.is_in_state(recorded_screen(name), TowerState.BATTLE)
                )
        # 其余业务页不许被 BATTLE 抢走。
        for name in ("home", "floor_list", "team", "card"):
            with self.subTest(fixture=name, state="battle-negative"):
                self.assertFalse(
                    machine.is_in_state(recorded_screen(name), TowerState.BATTLE)
                )

    def test_result_page_is_also_a_valid_battle_handoff_frame(self):
        """结算页必须同时被 BATTLE 接受 —— 否则监督接不住最后那一下。"""
        machine = self.machine()
        screen = recorded_screen("result")

        self.assertTrue(machine.is_in_state(screen, TowerState.BATTLE))
        self.assertTrue(machine.is_in_state(screen, TowerState.RESULT))

    def test_foreign_page_is_not_recognised_as_any_tower_state(self):
        """赛季页（还没进月塔）不许被认成月塔的任何一页 —— fail-closed。"""
        machine = self.machine()
        screen = recorded_screen("season")

        for state in (
            TowerState.HOME,
            TowerState.FLOOR_LIST,
            TowerState.TEAM,
            TowerState.BATTLE,
            TowerState.CARD,
            TowerState.RESULT,
        ):
            with self.subTest(state=state.value):
                self.assertFalse(machine.is_in_state(screen, state))

    def test_season_page_still_carries_the_tower_card_anchor(self):
        """`season_tower_title` 只在赛季页可见（那是它的**唯一**用途）。

        它不参与任何 `is_in_state`，是给导航/接力用来确认「月塔入口这张卡在」的。
        """
        machine = self.machine()

        self.assertIsNotNone(
            machine._locate(recorded_screen("season"), "season_tower_title")
        )
        self.assertIsNone(
            machine._locate(recorded_screen("home"), "season_tower_title")
        )

    # ---- 动作链 ----

    def test_home_enters_the_tower_without_advancing(self):
        machine = self.machine()

        action = machine.next_action(recorded_screen("home"))

        self.assertEqual("enter-tower", action.name)
        self.assertEqual(TowerState.HOME, machine.state)
        self.assertEqual((TowerState.FLOOR_LIST,), action.target_states)

    def test_floor_list_selects_the_team(self):
        machine = self.machine(TowerState.FLOOR_LIST)

        action = machine.next_action(recorded_screen("floor_list"))

        self.assertEqual("select-team", action.name)
        self.assertEqual(TowerState.FLOOR_LIST, machine.state)



    def test_the_power_warning_interrupts_the_transition_instead_of_retrying(self):
        """覆盖层出现须结束原转场并重新决策，不得在准备页已被遮挡后重复 battle-start。"""
        machine = real_machine(TowerState.TEAM)
        action = machine.next_action(recorded_screen("team"))
        guide = recorded_screen("battle_guide")

        with self.subTest("弹窗在场：来源不在 + 收到 TEAM"):
            self.assertFalse(machine.action_source_visible(guide, action))
            self.assertEqual(TowerState.TEAM, machine.action_target_state(guide, action))

        with self.subTest("正常转场途中：不许判成 TEAM"):
            self.assertIsNone(
                machine.action_target_state(recorded_screen("team"), action),
                "转场途中认 TEAM 会让主循环立刻重发一次 battle-start",
            )

    def test_the_power_warning_confirms_instead_of_re_clicking_battle_start(self):
        """战斗指南半透明警告正例：敌方战力 107 万、我方 80 万，底页 team_battle_start 和 prepare_title 仍命中；优先处理覆盖层，不重复开战。"""
        machine = real_machine(TowerState.TEAM)

        action = machine.next_action(recorded_screen("battle_guide"))

        self.assertEqual("confirm-battle-guide", action.name)
        self.assertEqual((1122, 742), action.point, "必须点弹窗的「确认」，不是「取消」")
        self.assertIn(TowerState.BATTLE, action.target_states)

    def test_the_popup_action_judges_its_source_by_the_popup_itself(self):
        """「来源还在不在」要按**弹窗**判：弹窗一关，底下仍是准备战斗页。

        若按 TEAM 判，关掉弹窗后 `is_in_state(TEAM)` 依然成立 ⇒ 主循环会认为
        「这一下没点动」而反复重试。
        """
        machine = real_machine(TowerState.TEAM)
        action = machine.next_action(recorded_screen("battle_guide"))

        self.assertTrue(
            machine.action_source_visible(recorded_screen("battle_guide"), action)
        )
        self.assertFalse(machine.action_source_visible(recorded_screen("team"), action))

    def test_a_dead_hero_restores_instead_of_looping_on_battle_start(self):
        """队伍有阵亡角色时，开战可能进入英雄恢复页而非战斗。恢复涉及雌蕊圣叶，不在该页重复开战。"""
        machine = real_machine(TowerState.TEAM)

        action = machine.next_action(recorded_screen("hero_restore"))

        self.assertEqual("restore-heroes", action.name)
        self.assertEqual((1130, 836), action.point, "必须点「恢复」，不是「取消」")
        self.assertIn(TowerState.TEAM, action.target_states)

    def test_the_restore_page_must_disappear_before_this_step_counts(self):
        """恢复页还在 = 这一下没点动（比如雌蕊圣叶不够），不能当成转场成功。"""
        machine = real_machine(TowerState.TEAM)
        action = machine.next_action(recorded_screen("hero_restore"))
        restore = recorded_screen("hero_restore")

        self.assertTrue(machine.action_source_visible(restore, action))
        self.assertIsNone(machine.action_target_state(restore, action))

        # 恢复页消失、回到准备战斗页 ⇒ 这一步走完，主循环接着点「战斗开始」
        back_to_team = recorded_screen("team")
        self.assertFalse(machine.action_source_visible(back_to_team, action))
        self.assertEqual(
            TowerState.TEAM, machine.action_target_state(back_to_team, action)
        )

    def test_select_team_source_page_cannot_survive_the_team_page(self):
        """楼层选择队伍与准备战斗必须互斥。转场样本 2~3 秒，按钮落点 (1698,1044)/(1726,1040) 相距约 28px；准备页 floor_select_team 不得过阈，防止重试误开战。独立声明锚点与阈值。"""
        machine = self.machine(TowerState.FLOOR_LIST)
        action = machine.next_action(recorded_screen("floor_list"))

        self.assertEqual("select-team", action.name)
        # 真·楼层列表：源页成立（这时点第二次确实没问题，按钮还是「选择队伍」）。
        self.assertTrue(
            machine.action_source_visible(recorded_screen("floor_list"), action)
        )
        # 准备战斗页：源页**必须不成立** —— 那里同一槽位的按钮已经变成「战斗开始」。
        self.assertFalse(
            machine.action_source_visible(recorded_screen("team"), action)
        )
        self.assertFalse(
            machine.action_source_visible(recorded_screen("team_next_floor"), action)
        )

        # 前提本身也量出来：`floor_select_team` 在准备战斗页上必须远低于阈值。
        atom = build_tower_evidence(TEMPLATES_DIR).atom("floor_select_team")
        template = load_template(str(TEMPLATES_DIR / atom.template_path))
        for fixture in ("team", "team_next_floor"):
            with self.subTest(fixture=fixture):
                match = find_best_template(
                    recorded_screen(fixture),
                    template,
                    region=atom.region,
                    reference_size=REFERENCE_SIZE,
                )
                score = match.score if match is not None else 0.0
                self.assertLess(score, 0.88)

    def test_the_second_click_of_select_team_would_land_on_battle_start(self):
        """把「重按 = 误开战斗」这条**前提**钉住：两个点击点落在同一颗按钮上。

        守的是前提，不是实现：只要这两点还这么近，转场中途补的那一下就等于
        「按下战斗开始」，「画面冻住就不补点」那道闸门就还有存在的理由。
        （若将来某次改版把「战斗开始」挪远了，这条会红，提醒重新评估那道闸门。）

        ⚠️ 这里的 40 是「两点落在同一颗按钮内」的**保守代理**（按钮本体实测宽
        231~242px），**不是**实现里的判据 —— 实现按「画面冻没冻」判，不按距离判。
        拿距离当判据是第二版修法的错误，见 ``docs/maintenance/tower.md``。
        """
        self.assertLessEqual(
            abs(
                TowerStateMachine._POINT_SELECT_TEAM[0]
                - TowerStateMachine._POINT_BATTLE_START[0]
            ),
            40,
        )
        self.assertLessEqual(
            abs(
                TowerStateMachine._POINT_SELECT_TEAM[1]
                - TowerStateMachine._POINT_BATTLE_START[1]
            ),
            40,
        )

    def test_settle_window_outlasts_the_recorded_tower_transitions(self):
        """稳定等待至少覆盖参考转场 3.1 秒（导航样本 2.0/3.1/约3秒）。等待并非安全授权：另有转场超过 5 秒、来源 21 秒才离开，须由运动及画面一致性护栏阻止重复输入。"""
        self.assertIsNotNone(TowerRunner._SETTLE_SECONDS)
        self.assertGreaterEqual(TowerRunner._SETTLE_SECONDS, 3.0)

    def test_other_states_still_report_their_source_page_normally(self):
        """源页判据本身没被顺带改掉：别的动作照样能认出自己的来源页。

        ⚠️ 这条管的是 ``action_source_visible`` 的**正常性**，不是重试策略 ——
        重试策略现在按「画面冻没冻」判（见 ``RetrySuppressionTests``），与动作名无关。
        """
        machine = self.machine(TowerState.HOME)
        enter = machine.next_action(recorded_screen("home"))
        self.assertTrue(machine.action_source_visible(recorded_screen("home"), enter))

        machine.state = TowerState.TEAM
        start = machine.next_action(recorded_screen("team"))
        self.assertTrue(machine.action_source_visible(recorded_screen("team"), start))

    def test_click_points_are_constants_and_never_drift_with_the_match(self):
        """判据与点击点分离：点击点必须是常量，不许跟着 match.center 走。

        对称裁的模板一旦重裁，``match.center`` 就会漂 —— 这几条断言把它钉住。
        """
        machine = self.machine(TowerState.HOME)
        pointed = {}

        for state, fixture in (
            (TowerState.HOME, "home"),
            (TowerState.FLOOR_LIST, "floor_list"),
            (TowerState.TEAM, "team"),
            (TowerState.RESULT, "result"),
        ):
            machine.state = state
            pointed[state] = machine.next_action(recorded_screen(fixture)).point

        self.assertEqual((1640, 1003), pointed[TowerState.HOME])
        self.assertEqual((1698, 992), pointed[TowerState.FLOOR_LIST])
        self.assertEqual((1726, 988), pointed[TowerState.TEAM])
        self.assertEqual((1787, 989), pointed[TowerState.RESULT])

    # ---- 三选一：两态分开 ----

    def test_card_page_picks_the_middle_card_before_deciding(self):
        machine = self.machine(TowerState.CARD)

        pick = machine.next_action(recorded_screen("card_unselected"))

        self.assertEqual("pick-middle-card", pick.name)
        self.assertEqual((958, 448), pick.point)
        self.assertEqual((TowerState.CARD_CONFIRM,), pick.target_states)
        # ⚠️ 点击点不许落到左卡(403)/右卡(1514) 上 —— 用户拍板固定选中间那张。
        self.assertNotIn(pick.point[0], (403, 1514))

    def test_decide_click_only_happens_after_the_card_is_picked(self):
        """未选卡时「决定装置」是暗态（点击无效）⇒ 不许先点按钮。"""
        machine = self.machine(TowerState.CARD)

        action = machine.next_action(recorded_screen("card_unselected"))

        self.assertNotEqual("decide-device", action.name)
        self.assertEqual((1138, 988), self.machine(TowerState.CARD_CONFIRM)
                         .next_action(recorded_screen("card_selected")).point)

    def test_first_floor_is_counted_only_after_next_floor_returns_to_team(self):
        """一层的定义 = 点战斗开始 → 结算页点下一层。计数落在 `next-floor`。"""
        machine = self.machine(TowerState.TEAM)

        def act(screen, target):
            action = machine.next_action(screen)
            machine.commit(action, target)
            return action.name

        self.assertEqual("battle-start", act(
            recorded_screen("team"), TowerState.BATTLE
        ))
        self.assertEqual(0, machine.completed_cycles)
        # ⚠️ BATTLE 是**交给战斗监督**的那一步：状态机在这期间不发动作（`None`）。
        # 监督跑完一局后把状态拨到 CARD（见 `TowerRunner._RESULT_STATE`）。
        self.assertIsNone(machine.next_action(recorded_screen("result")))
        machine.state = TowerState.CARD
        self.assertEqual("pick-middle-card", act(
            recorded_screen("card_unselected"), TowerState.CARD_CONFIRM
        ))
        self.assertEqual(0, machine.completed_cycles)
        self.assertEqual("decide-device", act(
            recorded_screen("card_selected"), TowerState.RESULT
        ))
        self.assertEqual(0, machine.completed_cycles)
        self.assertEqual("next-floor", act(
            recorded_screen("result"), TowerState.TEAM
        ))
        self.assertEqual(1, machine.completed_cycles)
        self.assertEqual(TowerState.TEAM, machine.state)

    def test_next_floor_goes_back_to_team_not_straight_into_battle(self):
        """下一层点击约 7 秒后进入准备战斗；25 层征服按钮进入 CONQUERED。目标列表独立断言两个合法出口且 CONQUERED 优先。"""
        machine = self.machine(TowerState.RESULT)

        action = machine.next_action(recorded_screen("result"))

        self.assertEqual("next-floor", action.name)
        self.assertEqual(
            (TowerState.CONQUERED, TowerState.TEAM), action.target_states
        )

    def test_the_conquer_button_does_not_change_the_click_point(self):
        """⚠️ 打满那一层的结算页，点的是**同一个坐标** —— 不许为「征服」另写一个落点。

        实测两张结算页的按钮绿色本体 **bbox 逐像素一致**（`1483,997 → 1879,1092`），
        只有文字不同（「下一层」/「征服」）。**坐标独立写死**成实测值
        `(1787, 989)`，不从实现里取常量 —— 否则实现一挪，断言跟着挪，等于没守。
        """
        machine = self.machine(TowerState.RESULT)

        normal = machine.next_action(recorded_screen("result"))
        conquered = machine.next_action(recorded_screen("result_conquered_floor"))

        self.assertEqual("next-floor", normal.name)
        self.assertEqual("next-floor", conquered.name)
        self.assertEqual((1787, 989), normal.point)
        self.assertEqual((1787, 989), conquered.point)

    def test_the_conquered_screen_is_the_end_of_the_route(self):
        """征服终点不再发输入，抛 FloorsConquered，通过 ResourceExhausted 正常业务退出通道结束。"""
        machine = self.machine(TowerState.CONQUERED)

        with self.assertRaises(FloorsConquered) as caught:
            machine.next_action(recorded_screen("conquered"))

        self.assertEqual("月塔层数已打满", caught.exception.stop_label)

    def test_the_conquered_screen_is_reachable_from_the_battle_state_too(self):
        """终点屏也要被 ``BATTLE`` 状态接住 —— 否则监督收手时那一帧会报「战斗画面未识别」。

        ⚠️ 这是**成对契约的另一半**：``BATTLE`` 分支里认到终点屏必须走 ``FloorsConquered``，
        掉进 ``UnrecognizedScreen`` 就把「正常打满」报成了故障（超时 + 退出码 1）。
        """
        machine = self.machine(TowerState.BATTLE)

        with self.assertRaises(FloorsConquered):
            machine.next_action(recorded_screen("conquered"))

    def test_the_conquered_screen_does_not_advance_the_floor_counter(self):
        """⚠️ 走到终点**不加层数** —— 打满那一刻不该被记成「又打完一层」。

        ``commit()`` 的计数条件是 ``action.name == "next-floor" and target is TEAM``；
        终点那条边落到 ``CONQUERED``（不是 TEAM）⇒ 天然不计。这条用例把它钉住，
        防止将来有人把计数条件放宽成「只要是 next-floor 就 +1」。
        """
        machine = self.machine(TowerState.RESULT)

        action = machine.next_action(recorded_screen("result_conquered_floor"))
        machine.commit(action, TowerState.CONQUERED)

        self.assertEqual(0, machine.completed_cycles)
        self.assertIs(TowerState.CONQUERED, machine.state)

    def test_the_conquered_screen_wins_the_resume_order(self):
        """接力：认出终点屏时拨到 ``CONQUERED``，且**不给导航入口**。

        给它 ``entry`` 会让导航器白跑一趟月塔主页 —— 而那一趟毫无业务意义
        （终点就该收工），还多一次误点风险。
        """
        from auto_game_unified.games.epic7.tower import detect_resume_point

        machine = self.machine()
        point = detect_resume_point(machine, recorded_screen("conquered"))

        self.assertIsNotNone(point)
        self.assertIs(TowerState.CONQUERED, point.state)
        self.assertIsNone(point.entry)

    # ---- 打不过（FAILED 结算页，2026-11-01 接线）----

    def test_the_failed_screen_is_a_normal_business_stop(self):
        """FAILED 是正常业务限制而非识别故障：监督移交 CARD，状态机抛 FloorTooHard；与征服完成的业务结论区分。"""
        machine = self.machine(TowerState.CARD)

        with self.assertRaises(FloorTooHard) as caught:
            machine.next_action(recorded_screen("battle_failed"))

        self.assertEqual("本层挑战失败", caught.exception.stop_label)

    def test_the_failed_screen_is_reachable_from_the_battle_state_too(self):
        """成对的另一半：``BATTLE`` 状态也要接得住 FAILED 屏（同征服屏那对）。

        否则监督收手时那一帧画面已翻到 FAILED、状态还停在 BATTLE ⇒ 报「战斗画面
        未识别」超时，把「打不过」报成故障。
        """
        machine = self.machine(TowerState.BATTLE)

        with self.assertRaises(FloorTooHard):
            machine.next_action(recorded_screen("battle_failed"))

    def test_the_failed_screen_wins_the_resume_order(self):
        """接力：人停在 FAILED 屏启动月塔 ⇒ 拨到 CARD（那一支先判 FAILED），不给导航入口。

        那一帧上状态循环一个状态都认不出（`battle_scene_visible` False、三选一/
        结算锚点全 miss）⇒ 不在这里显式接，就会「回大厅 → 重进塔 → 重打同一层
        → 再输一遍」。与 ``CONQUERED``「认出终点即收工」同一口径。
        """
        from auto_game_unified.games.epic7.tower import detect_resume_point

        machine = self.machine()
        point = detect_resume_point(machine, recorded_screen("battle_failed"))

        self.assertIsNotNone(point)
        self.assertEqual("战斗失败", point.page)
        self.assertIs(TowerState.CARD, point.state)
        self.assertIsNone(point.entry)

    def test_battle_adapter_hands_control_back_on_the_failed_screen(self):
        """FAILED 帧须被 result_visible 识别为交接证据；battle_scene_visible 和三选一均为假，不能因而空等 battle_unrecognized。"""
        machine = self.machine(TowerState.BATTLE)

        observation = machine.observe_battle(recorded_screen("battle_failed"), None)

        self.assertTrue(observation.result_visible)
        self.assertFalse(observation.battle_visible)

    def test_the_failed_screen_never_fires_on_a_business_page(self):
        """FAILED 判据不许在任何业务页上误响 —— 它的误判代价是「正常层被打断收工」。"""
        machine = self.machine(TowerState.CARD)

        for name in ("card", "card_unselected", "card_selected", "result", "team"):
            with self.subTest(fixture=name):
                self.assertIsNone(
                    machine._locate(recorded_screen(name), "battle_failed")
                )

    def test_card_gate_resets_when_a_new_floor_starts(self):
        """新的一层开始点卡：「本层已选卡」的闸门必须复位，否则第二层永远不点卡。

        ⚠️ 复位必须挂在 `_after_result_state`（监督打完一层、状态被拨到三选一页
        之后）**而不能只放 `commit()`** —— 基类是直接 `machine.state =` 赋值的，
        不走 `commit()`。这条用例走的就是生产路径。
        """
        machine = self.machine(TowerState.BATTLE)
        machine.card_picked = True
        runner = TowerRunner(
            machine,
            Runtime(lambda: np.zeros(SIZE, dtype=np.uint8), lambda _point: None),
        )

        machine.state = TowerRunner._RESULT_STATE
        runner._after_result_state(cycle=1)

        self.assertIs(TowerState.CARD, machine.state)
        self.assertFalse(machine.card_picked)

    def test_landing_on_battle_does_not_touch_the_card_gate(self):
        """反向：走到 BATTLE 时闸门**不动** —— 复位只该发生在「落到三选一页」那一刻。"""
        machine = self.machine(TowerState.TEAM)
        machine.card_picked = True

        machine.commit(machine.next_action(recorded_screen("team")), TowerState.BATTLE)

        self.assertIs(TowerState.BATTLE, machine.state)
        self.assertTrue(machine.card_picked)

    def test_picked_card_is_not_clicked_twice_when_the_transition_was_not_accepted(self):
        """转场没验收过、状态还停在 CARD 时：不再重复点卡，直接进确认态。"""
        machine = self.machine(TowerState.CARD)

        first = machine.next_action(recorded_screen("card_unselected"))
        self.assertEqual("pick-middle-card", first.name)
        machine.card_picked = True  # 模拟：点过了但 commit 没发生

        second = machine.next_action(recorded_screen("card_selected"))

        self.assertEqual("decide-device", second.name)
        self.assertEqual(TowerState.CARD_CONFIRM, machine.state)

    # ---- 攻击/动作合同 ----

    def test_action_target_states_are_declared_for_every_business_edge(self):
        machine = self.machine(TowerState.HOME)

        for state, fixture in (
            (TowerState.HOME, "home"),
            (TowerState.FLOOR_LIST, "floor_list"),
            (TowerState.TEAM, "team"),
            (TowerState.CARD, "card_unselected"),
            (TowerState.RESULT, "result"),
        ):
            machine.state = state
            action = machine.next_action(recorded_screen(fixture))
            with self.subTest(state=state.value):
                self.assertIs(state, action.source_state)
                self.assertTrue(action.target_states)
                self.assertTrue(action.target_pages)

    def test_commit_rejects_a_target_outside_the_contract(self):
        machine = self.machine(TowerState.HOME)
        action = machine.next_action(recorded_screen("home"))

        with self.assertRaisesRegex(RuntimeError, "目标状态不在合同中"):
            machine.commit(action, TowerState.RESULT)

    def test_commit_rejects_an_action_from_another_state(self):
        machine = self.machine(TowerState.HOME)
        machine.state = TowerState.TEAM
        action = self.machine(TowerState.HOME).next_action(recorded_screen("home"))

        with self.assertRaisesRegex(RuntimeError, "来源状态"):
            machine.commit(action, TowerState.FLOOR_LIST)

    def test_preview_does_not_mutate_state_or_count(self):
        machine = self.machine()

        action, outcome = machine.preview(recorded_screen("home"))

        self.assertEqual("enter-tower", action.name)
        self.assertEqual((TowerState.HOME, 0), outcome)
        self.assertEqual(TowerState.HOME, machine.state)
        self.assertEqual(0, machine.completed_cycles)

    def test_preview_does_not_consume_the_card_gate(self):
        machine = self.machine(TowerState.CARD)
        screen = recorded_screen("card_unselected")

        preview, _ = machine.preview(screen)
        action = machine.next_action(screen)

        self.assertEqual("pick-middle-card", preview.name)
        self.assertEqual("pick-middle-card", action.name)

    # ---- 战斗适配器 ----

    def test_battle_adapter_reports_the_three_card_page_as_the_result(self):
        """三选一装置和直接 CLEAR 均为已结束战斗的正向证据。

        监督的收手判据就挂在 `result_visible` 上，落点对到 CARD
        （见 `TowerRunner._RESULT_STATE`）。写成 RESULT 会让状态停在 CARD
        没人驱动 —— 卡不点、装置不决定、这一层永远收不了尾。
        """
        machine = self.machine(TowerState.BATTLE)

        card = machine.observe_battle(recorded_screen("card_unselected"), None)
        clear = machine.observe_battle(recorded_screen("result"), None)

        self.assertTrue(card.result_visible)
        # 准备战斗页那半截锚点恒为 False —— 本函数只在移交监督之后被调用。
        self.assertFalse(card.pre_battle_visible)
        # CLEAR 也能直接结束监督，CARD 分支凭正向结算证据转 RESULT。
        self.assertTrue(clear.result_visible)

    def test_battle_adapter_reports_the_readiness_of_battle_scene_frames(self):
        """局内帧：`battle_visible` 认得出战斗场面，三选一页则不算战斗场。"""
        machine = self.machine(TowerState.BATTLE)

        card = machine.observe_battle(recorded_screen("card_unselected"), None)
        team = machine.observe_battle(recorded_screen("team"), None)

        # 三选一页被明确排除在「战斗场面」之外（否则监督会以为还在打）。
        self.assertFalse(card.battle_visible)
        self.assertFalse(team.battle_visible)

    def test_battle_adapter_never_claims_result_on_a_business_page(self):
        machine = self.machine(TowerState.BATTLE)

        for name in ("home", "floor_list", "team"):
            with self.subTest(fixture=name):
                observation = machine.observe_battle(recorded_screen(name), None)
                self.assertFalse(observation.result_visible)

    def test_battle_adapter_treats_dynamic_valid_frames_as_progress_without_hud(self):
        machine = self.machine(TowerState.BATTLE)
        before = np.random.default_rng(1).integers(0, 256, SIZE, dtype=np.uint8)
        after = np.random.default_rng(2).integers(0, 256, SIZE, dtype=np.uint8)

        observation = machine.observe_battle(after, before)

        self.assertFalse(observation.battle_visible)

        self.assertTrue(observation.business_progress)
        self.assertEqual(AutoBattleState.UNKNOWN, observation.auto_state)

    def test_auto_off_icon_without_layout_does_not_authorize_click(self):
        machine = self.machine(TowerState.BATTLE)
        auto_off = machine.templates.auto_off
        region = TowerStateMachine._REGIONS["auto_off"]
        screen = screen_with((auto_off, (region[0], region[1])))

        with self.assertRaises(UnrecognizedScreen):
            machine.next_action(screen)
        observation = machine.observe_battle(screen, None)
        self.assertFalse(observation.battle_visible)
        self.assertEqual(AutoBattleState.UNKNOWN, observation.auto_state)
        self.assertIsNone(observation.auto_point)

    def test_a_new_confirmed_battle_can_observe_its_current_auto_point(self):
        machine = self.machine(TowerState.TEAM)
        machine.commit(machine.next_action(recorded_screen("team")), TowerState.BATTLE)
        screen = recorded_screen("battle_manual_auto_icon_dead_zone")
        self.assertEqual((1689, 46), machine.observe_battle(screen, None).auto_point)
        self.assertIsNone(machine.next_action(screen))


#: 月塔**非战斗页**的全部夹具名。独立写死，不遍历实现里的任何名单。
NON_BATTLE_FIXTURES = (
    "home",
    "home_2",
    "home_alt",
    "season",
    "season_2",
    "floor_list",
    "floor_list_2",
    "floor_list_alt",
    "team",
    "team_next_floor",
    "card",
    "card_unselected",
    "card_selected",
    "result",
)


class AutoOffJudgeIsBackgroundFreeTests(unittest.TestCase):
    """共享 story/auto_off.png 的 RGB 原样匹配在深色书架样本为 0.7492（阈值 0.80），白像素掩膜为 0.9214；验证形状判据，不放宽阈值。"""

    #: 事故帧的真机夹具。自动化诊断目录里那两张（19:34 / 13:59）原帧与它同分，
    #: 但诊断目录按路线滚动清理，所以钉夹具这一张。
    DEAD_ZONE = "battle_manual_auto_icon_dead_zone"
    #: 新口径下这张帧的实测分 —— 三帧真机素材都是这个数。
    DEAD_ZONE_SCORE = 0.9206427932
    #: 月塔页面上「这个图标本不该出现」时的实测上限（最亮的一张 0.4499）。
    NON_BATTLE_CEILING = 0.60

    def test_the_shared_icon_is_found_on_a_scene_it_was_not_cut_from(self):
        machine = real_machine(TowerState.BATTLE)

        found = machine._locate(recorded_screen(self.DEAD_ZONE), "auto_off")

        self.assertIsNotNone(found)
        # 断言写到「依据」：多高就是多高，不是「只要不是 None 就算过」。
        self.assertAlmostEqual(self.DEAD_ZONE_SCORE, found.score, places=3)
        self.assertGreater(
            found.score,
            machine._THRESHOLDS["auto_off"] + 0.05,
            "余量太薄 —— 擦着阈值过等于下次换个场景又失效",
        )

    def test_the_real_frame_is_reported_as_manual_with_a_click_point(self):
        """**事故的直接复现**：这一帧必须给出「手动 + 有坐标」。

        事故就是这一帧走到了 `auto_point is None` ⇒ 12 秒后 `auto_point_missing`。
        """
        machine = real_machine(TowerState.BATTLE)

        observation = machine.observe_battle(recorded_screen(self.DEAD_ZONE), None)

        self.assertEqual(AutoBattleState.MANUAL, observation.auto_state)
        self.assertIsNotNone(observation.auto_point)

    def test_the_real_frame_drives_the_route_from_the_production_entry(self):
        """从**生产入口**（`next_action`）再验一遍，而不是只看 `_locate`。

        ⚠️ 只验 `_locate` 是不够的 —— 「单测全绿、实跑照旧卡死」正是「判据被人
        抄了第二份、改的那份生产走不到」的典型症状。
        """
        machine = real_machine(TowerState.BATTLE)
        screen = recorded_screen(self.DEAD_ZONE)

        # The production supervisor owns the toggle; next_action may not independently dispatch it.
        self.assertIsNone(machine.next_action(screen))
        observation = machine.observe_battle(screen, None)
        self.assertEqual(AutoBattleState.MANUAL, observation.auto_state)
        self.assertEqual((1689, 46), observation.auto_point)
        self.assertEqual(machine._locate(screen, "auto_off").center, observation.auto_point)

    def test_the_old_ruler_is_what_was_broken_not_the_threshold(self):
        """同一锚点、同一帧，用**原样 RGB** 比必须仍然过不了阈 —— 修的是尺子。

        旧阈值 0.80 写死在这里：它和现在的 0.85 都过不了，所以「把阈值放水」
        解释不了这次修复。谁把 `match_mode` 摘掉，这条立刻变红。
        """
        templates = build_tower_templates(TEMPLATES_DIR)

        raw = find_best_template(
            recorded_screen(self.DEAD_ZONE),
            templates.auto_off,
            region=TowerStateMachine._REGIONS["auto_off"],
            reference_size=(1920, 1080),
            mode="raw",
        )

        self.assertLess(raw.score, 0.80, "原样比居然过阈了：事故前提不成立，先查夹具")

    def test_only_the_shared_icon_changes_ruler(self):
        """口径按锚点声明：共享自动图标与已完成楼层标签走白掩膜。

        ⚠️ 名字列表独立写死（不遍历 `_MATCH_MODES` 自己），否则实现一改断言
        跟着改，注入违规纹丝不动。用**实例**上的那张表，因为它才是 `_locate`
        真正照着走的那一份（构造期由证据画像铺满每个锚点）。
        """
        modes = real_machine(TowerState.BATTLE)._MATCH_MODES

        for name in (
            "season_tower_title",
            "home_enter",
            "floor_select_team",
            "team_battle_start",
            "prepare_title",
            "card_decide",
            "card_hint",
            "result_clear",
        ):
            with self.subTest(judge=name):
                self.assertEqual("raw", modes[name])
        for name in ("auto_off", "floor_completed_edit_label"):
            with self.subTest(judge=name):
                self.assertEqual("white_mask", modes[name])

    def test_the_diagnostics_tool_uses_the_same_ruler_as_the_route(self):
        """诊断包里的分数必须与实跑判定出自**同一把尺子**。

        ⚠️ 这条守的是「判据只能有一份实现」：诊断侧漏掉口径的话，工具会报
        「0.7492 未过阈」而实跑用的是 0.9214 —— 排查时等于骗人。
        """
        screen = recorded_screen(self.DEAD_ZONE)

        report = inspect_profile(
            screen, build_tower_evidence(TEMPLATES_DIR), TEMPLATES_DIR
        )
        route = real_machine(TowerState.BATTLE)._locate(screen, "auto_off")

        self.assertTrue(report.atoms["auto_off"].observed)
        self.assertAlmostEqual(route.score, report.atoms["auto_off"].score, places=6)

    def test_no_tower_page_other_than_a_battle_shows_the_icon(self):
        """月塔自己的页面上，这个图标**一次都不许**被认出来。

        负样本名单独立写死；同时钉住「都不是 None」和「最高分有多低」——
        只看 None 的话，把阈值抬到 0.99 也能全绿，那是拿误判换漏判。
        """
        machine = real_machine(TowerState.BATTLE)
        region = TowerStateMachine._REGIONS["auto_off"]
        scores: dict[str, float] = {}

        for name in NON_BATTLE_FIXTURES:
            screen = recorded_screen(name)
            with self.subTest(fixture=name):
                self.assertIsNone(machine._locate(screen, "auto_off"))
            scores[name] = find_best_template(
                screen,
                machine.templates.auto_off,
                region=region,
                reference_size=(1920, 1080),
                mode="white_mask",
            ).score

        highest = max(scores.values())
        self.assertLess(
            highest,
            self.NON_BATTLE_CEILING,
            f"月塔非战斗页上这个图标的分太高了：{max(scores, key=scores.get)}"
            f"={highest:.4f}",
        )


class OptionalTemplateGuardTests(unittest.TestCase):
    """把「静默降级」钉死在代码门槛上。

    月塔**没有任何可选模板** —— 8 张判据图一张都不许缺席。谁想往白名单里
    塞东西，必须先想清楚「为什么这一页允许少一张图」。
    """

    def test_whitelist_is_empty(self):
        self.assertEqual(frozenset(), TowerStateMachine._OPTIONAL_TEMPLATES)

    def test_locator_refuses_every_missing_template(self):
        """反向喂违规：逐个把模板置 None ⇒ `_locate` 必须报错点名，不许静默塞 None。"""
        real = build_tower_templates(TEMPLATES_DIR)
        names = (
            "season_tower_title",
            "home_enter",
            "floor_select_team",
            "team_battle_start",
            "prepare_title",
            "card_decide",
            "card_hint",
            "result_clear",
        )
        for name in names:
            with self.subTest(anchor=name):
                broken = dataclasses.replace(real, **{name: None})
                machine = TowerStateMachine(broken)
                with self.assertRaisesRegex(RuntimeError, name):
                    machine._locate(np.zeros(SIZE, dtype=np.uint8), name)

    def test_whitelist_matches_the_evidence_profile(self):
        """`_OPTIONAL_TEMPLATES` 必须与证据画像的 `required` 逐字一致。"""
        profile = build_tower_evidence(TEMPLATES_DIR)
        from_evidence = {name for name, atom in profile.atoms.items() if not atom.required}

        self.assertEqual(from_evidence, set(TowerStateMachine._OPTIONAL_TEMPLATES))

    def test_every_declared_template_file_exists(self):
        """反向：8 张图必须都在盘上 —— 缺一张加载期就该炸，不该等到实跑。"""
        templates = build_tower_templates(TEMPLATES_DIR)

        for name in (
            "season_tower_title",
            "home_enter",
            "floor_select_team",
            "team_battle_start",
            "prepare_title",
            "card_decide",
            "card_hint",
            "result_clear",
        ):
            with self.subTest(template=name):
                self.assertIsNotNone(getattr(templates, name))


class FloorStopTests(unittest.TestCase):
    """打满 25 层 = 正常业务停止（资源耗尽通道，退出码 2）。"""

    def test_floors_conquered_is_a_resource_exhaustion_with_its_own_label(self):
        from auto_game_unified.core.runtime import StaminaExhausted

        self.assertTrue(issubclass(FloorsConquered, StaminaExhausted))
        self.assertEqual("月塔层数已打满", FloorsConquered.stop_label)
        # 与远征的先例对齐：每条路线一条自己的 stop_label，日志才读得出来。
        self.assertNotEqual(
            StaminaExhausted.stop_label, FloorsConquered.stop_label
        )


class RetrySuppressionTests(unittest.TestCase):
    """源页仍在时须确认画面冻结才能重试。落点与下一页按钮相距 enter-tower 59px/select-team 28px/next-floor 61px，按钮宽 231~242px；不能按动作名单替代运动护栏。真实 _execute_transition 循环验证点击次数；样本转场 >5 秒、源页 21 秒才离开。"""

    class _FakeRuntime:
        """按给定序列**循环**回帧的假运行时：专门逼出「源页仍在」这条分支。

        ⚠️ 喂一张帧 = 模拟器不重绘（画面冻住）；喂两张不同的帧 = 页面还在动。
        这正是判据要分的两种情况，所以这个假运行时必须能表达「两张」，
        不能像第一版那样恒返回同一张 —— 那样会让「冻结闸门」永远命中，
        「画面在动就该补点」那半条契约测不到。
        """

        diagnostic_dir = None
        dry_run = False

        def __init__(self, screens: tuple[np.ndarray, ...]) -> None:
            self._screens = screens
            self._index = 0
            self.clicks: list[tuple[tuple[int, int], str]] = []
            self.messages: list[str] = []
            self.clock = 0.0

        def now(self) -> float:
            # 每次问时间就前进 1 秒：保证循环真的往下走，不会挂死。
            self.clock += 1.0
            return self.clock

        def capture(self) -> np.ndarray:
            frame = self._screens[self._index % len(self._screens)]
            self._index += 1
            return frame

        def click(self, point, name) -> None:
            assert frame_geometry.is_content_point(point)
            self.clicks.append((point, name))

        def log(self, message: str) -> None:
            self.messages.append(message)

        def save_current_frame(self, screen) -> None:
            del screen

        def save_diagnostic(self, label, screen):
            del screen
            return Path(label)

    def _runner(self, screens: tuple[np.ndarray, ...]):
        machine = real_machine(TowerState.FLOOR_LIST)
        runtime = self._FakeRuntime(screens)
        runner = TowerRunner(
            machine,  # type: ignore[arg-type]
            runtime,  # type: ignore[arg-type]
            sleep=lambda _seconds: None,
            poll_seconds=0.0,
        )
        return runner, runtime

    def test_select_team_accepts_direct_battle_without_reclick(self):
        source = recorded_screen("floor_list")
        battle = recorded_screen("battle_manual_auto_icon_dead_zone")
        runner, runtime = self._runner((source, battle, battle))
        action = runner.machine.next_action(source)
        self.assertFalse(action.starts_battle)
        self.assertFalse(runner.machine.action_source_visible(battle, action))
        runner._execute_transition(action)
        self.assertEqual(TowerState.BATTLE, runner.machine.state)
        self.assertEqual(["select-team"], [name for _, name in runtime.clicks])
        self.assertEqual(0, runner.machine.completed_cycles)

    def _run_select_team(
        self, screens: tuple[np.ndarray, ...]
    ) -> tuple[int, list[str]]:
        """跑一次 ``select-team`` 转场，返回 (点了几次, 日志)。"""
        runner, runtime = self._runner(screens)
        action = runner.machine.next_action(screens[0])
        self.assertIsNotNone(action, "楼层列表帧上应当能给出下一步动作")
        assert action is not None
        self.assertEqual("select-team", action.name)

        try:
            runner._execute_transition(action)
        except RuntimeError:
            # 超时收尾会抛错，那是**预期**的 —— 本例关心的是「点了几次」。
            pass
        clicks = [name for _point, name in runtime.clicks if name == "select-team"]
        return len(clicks), runtime.messages

    def test_a_frozen_screen_is_never_clicked_twice(self):
        """陈旧冻结帧即使源页仍命中也不可重复输入；实测源页保持 11 秒，测试要求只点一次。"""
        count, messages = self._run_select_team((recorded_screen("floor_list"),))

        self.assertEqual(
            1,
            count,
            f"画面冻住时补点会落到下一屏的「战斗开始」上；日志：{messages}",
        )

    def test_the_suppression_is_reported_in_the_log(self):
        """「不动手」也要留证据，否则复盘只看到「一直没重试」。"""
        _count, messages = self._run_select_team((recorded_screen("floor_list"),))

        self.assertTrue(
            any(
                "不重试" in message
                and "select-team" in message
                and "冻结" in message
                for message in messages
            ),
            f"日志里应当有一行说明为什么不动手；实际：{messages}",
        )

    def test_a_live_screen_still_retries(self):
        """⚠️ 与上一条成对：画面还在动 ⇒ 这一下确实没点到，**必须继续补点**。

        两张真机帧都是同一页（楼层列表），是两次不同时刻的实拍 —— 页面在动。
        """
        count, _messages = self._run_select_team(
            (recorded_screen("floor_list"), recorded_screen("floor_list_2"))
        )

        self.assertGreater(
            count,
            1,
            "画面在动时不许把重试机制一起关掉（真没点到就得再点一次）",
        )

    def test_a_single_different_pixel_counts_as_motion(self):
        """判据是**零阈值**的：只差一个字节也算「画面在动」⇒ 允许补点。

        真机待机的抖动正是这个量级：实测两帧之间有 112 万个像素在变，但幅度只有
        ±1~2 级，区域平均差只有 0.095~0.862 —— 用平均值做阈值的判据在这里必然失效
        （``meaningful_change`` 会把待机整个判成「冻住」）。
        """
        base = recorded_screen("floor_list")
        ticking = base.copy()
        ticking[0, 0, 0] = (int(ticking[0, 0, 0]) + 7) % 256

        count, _messages = self._run_select_team((base, ticking))

        self.assertGreater(count, 1, "差一个像素也说明页面还活着，不该拦着重按")

    def test_a_frame_we_cannot_read_is_not_reported_as_frozen(self):
        """全黑帧（窗口被遮挡）**不算**「画面冻住」—— 两件事要分开说。

        ⚠️ 这是**钩子级**用例：全黑帧上源页判据必然不命中，走不到循环里那条分支，
        所以直接调钩子证明分支可达、且两种原因**不是同一句话**（复盘时靠这句话区分
        「游戏在加载」还是「我们看不见」）。
        """
        runner, _runtime = self._runner((recorded_screen("floor_list"),))
        live = recorded_screen("floor_list")
        blank = np.zeros(SIZE, dtype=np.uint8)

        unreadable = runner._retry_block_reason(blank, frozen=True)
        self.assertIsNotNone(unreadable, "取不到画面时不许放行补点")
        assert unreadable is not None
        self.assertIn("取不到", unreadable)
        self.assertNotIn("冻结", unreadable)

        frozen = runner._retry_block_reason(live, frozen=True)
        self.assertIsNotNone(frozen)
        assert frozen is not None
        self.assertIn("冻结", frozen)

        # 成对：画面在动 ⇒ 放行。
        self.assertIsNone(runner._retry_block_reason(live, frozen=False))

    def test_every_recorded_page_is_a_valid_frame(self):
        """⚠️ 另一方向：**正常页面不许被当成「取不到画面」**。

        否则这道闸门会退化成「永远不重试」—— 判据恒真，护栏就成了摆设。
        """
        names = sorted(path.stem for path in FIXTURES.glob("*.png"))
        self.assertGreater(len(names), 8, "夹具目录不对劲，先查路径")

        for name in names:
            with self.subTest(fixture=name):
                self.assertTrue(
                    valid_game_frame(recorded_screen(name)),
                    f"{name} 被「有效帧」判据判成取不到画面",
                )


if __name__ == "__main__":
    unittest.main()


class StaminaShortageTests(unittest.TestCase):
    """行动力不足覆盖层优先于准备战斗底页，按 stamina.py 两段式决策及补充预算处理；禁止补充或额度耗尽时抛 StaminaShortage，正常业务退出。"""

    PC_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_tower_pc"

    def pc_frame(self, name: str) -> np.ndarray:
        path = self.PC_FIXTURES / f"{name}.png"
        return _original(cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB))

    def pc_machine(
        self, state=TowerState.TEAM, *, stamina_enabled=True, stamina_limit=None
    ) -> TowerStateMachine:
        """按**路线选项的参数名**构造（与 Runner 关键字一致，不暴露预算类字段）。"""
        root = TemplateDir(TEMPLATES_DIR.parent, "pc")
        machine = TowerStateMachine(
            build_tower_templates(root / "tower"), initial_state=state
        )
        machine.stamina_budget = StaminaBudget(
            enabled=stamina_enabled, limit=stamina_limit
        )
        return machine

    def test_shortage_is_a_resource_exhaustion_with_its_own_label(self):
        from auto_game_unified.core.runtime import StaminaExhausted

        self.assertTrue(issubclass(StaminaShortage, StaminaExhausted))
        # 文案必须写实情、且**不再暗示「月塔一律不补」**：补不补由路线选项决定，
        # 写死在那句里会随选项过期。
        self.assertEqual("行动力不足", StaminaShortage.stop_label)
        self.assertNotEqual(StaminaExhausted.stop_label, StaminaShortage.stop_label)








    def test_stamina_confirm_source_requires_selected_material_and_current_popup(self):
        # 使用共享体力三件套已有的正样本；PC 月塔历史帧的适配另行实机核验。
        path = ROOT / "tests" / "fixtures" / "epic7_story" / "stamina_popup_live_20260809.png"
        screen = _original(cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB))
        machine = TowerStateMachine(build_tower_templates(TEMPLATES_DIR), initial_state=TowerState.TEAM)
        with matching_backend("emulator"):
            self.assertTrue(machine._stamina_shortage(screen))
            machine._stamina_material_clicked = True
            action = machine.next_action(screen)
            self.assertIsNotNone(action)
            assert action is not None
            self.assertEqual("stamina-confirm", action.name)
            self.assertTrue(machine.action_source_visible(screen, action))
            self.assertIn(action.name, TowerRunner._ORDINARY_TRANSITION_ACTIONS)
            self.assertEqual(0, machine.stamina_budget.used)
            machine._stamina_material_clicked = False
            self.assertFalse(machine.action_source_visible(screen, action))
            machine._stamina_material_clicked = True
            self.assertFalse(machine.action_source_visible(recorded_screen("team"), action))

    def test_shortage_requires_all_three_stamina_atoms(self):
        """证伪：三颗缺一就不认 —— 不许拿「弹窗标题像」当判据。"""
        machine = self.pc_machine()
        screen = self.pc_frame("stamina_shortage_pc_20261104")
        templates = machine.templates

        for name in ("stamina_popup", "stamina_material", "stamina_confirm"):
            with self.subTest(missing=name):
                broken = dataclasses.replace(
                    templates, **{name: templates.stamina_popup if name != "stamina_popup" else templates.stamina_confirm}
                )
                probe = TowerStateMachine(broken, initial_state=TowerState.TEAM)
                self.assertFalse(probe._stamina_shortage(screen))
                self.assertIsNone(probe._overlay_kind(screen))


    def test_another_modal_popup_is_not_a_stamina_shortage(self):
        """跨页反例：战后「给予协助的朋友」弹窗也是模态框，不该被认成体力不足。"""
        machine = self.pc_machine()
        path = ROOT / "tests" / "fixtures" / "epic7_story" / "friend_request_pc_live_20261101.png"
        screen = _original(cv2.cvtColor(cv2.imread(str(path)), cv2.COLOR_BGR2RGB))

        self.assertFalse(machine._stamina_shortage(screen))




class SharedClearPageEndsTheBattleTests(unittest.TestCase):
    """第 25 层可能直接进入 CLEAR 结算，须以 result_clear 作为共享监督交接证据，不按平台分叉。该帧 card_decide 0.31、card_hint 0.27，三选一不成立；须与 FAILED 业务结局区分。"""

    PC_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_tower_pc"
    CLEAR_FRAME = "battle_clear_pc_20261104"

    def frame(self, name: str) -> np.ndarray:
        path = self.PC_FIXTURES / f"{name}.png"
        image = cv2.imread(str(path))
        self.assertIsNotNone(image, path)
        return _original(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))

    def pc_machine(self) -> TowerStateMachine:
        root = TemplateDir(TEMPLATES_DIR.parent, "pc")
        return TowerStateMachine(
            build_tower_templates(root / "tower"), initial_state=TowerState.BATTLE
        )

    def emulator_machine(self) -> TowerStateMachine:
        return TowerStateMachine(
            build_tower_templates(TEMPLATES_DIR), initial_state=TowerState.BATTLE
        )

    def test_pc_clear_page_is_a_finished_battle(self):
        machine = self.pc_machine()
        screen = self.frame(self.CLEAR_FRAME)

        observation = machine.observe_battle(screen, None)

        self.assertTrue(observation.result_visible)
        # 语义要对：这是「打完了」，不是「还在打」。
        self.assertFalse(observation.battle_visible)

    def test_the_clear_page_is_recognised_as_result_and_conquered(self):
        """状态机侧也不能瞎：CLEAR 屏必须能被 RESULT / CONQUERED 接到。"""
        machine = self.pc_machine()
        screen = self.frame(self.CLEAR_FRAME)

        # BATTLE 的判据本来就含 ``result_clear``（「最后一下打完了」）。
        self.assertTrue(machine.is_in_state(screen, TowerState.BATTLE))
        # RESULT 也是 ``result_clear``。
        self.assertTrue(machine.is_in_state(screen, TowerState.RESULT))

    def test_shared_clear_result_is_recognized_on_both_backends(self):
        for machine in (self.pc_machine(), self.emulator_machine()):
            for frame in (self.frame(self.CLEAR_FRAME), recorded_screen("result_conquered_floor")):
                with self.subTest(backend="pc" if machine.templates.render_compensation else "emulator"):
                    observation = machine.observe_battle(frame, None)
                    self.assertTrue(observation.result_visible)
                    self.assertFalse(observation.battle_visible)

    def test_the_runner_landing_on_card_reroutes_to_the_result_page(self):
        """监督的收手落点是写死的 ``_RESULT_STATE = CARD``，PC 最后一层却直接给 CLEAR。

        不补这条出路：``_required(card_decide)`` 在 CLEAR 页上必然失败（实测 0.31），
        「正常通关」会被报成「月塔锚点 card_decide 未识别」—— 和 repair 前一样是 ✗，
        只是错误信息换了一句。所以 ``result_visible`` 与这条出路**必须成对存在**。
        """
        machine = self.pc_machine()
        machine.state = TowerState.CARD
        screen = self.frame(self.CLEAR_FRAME)

        action = machine.next_action(screen)

        self.assertIs(TowerState.RESULT, machine.state)
        self.assertIsNotNone(action)
        self.assertEqual("next-floor", action.name)
        # 打满那一层点的是「征服」⇒ 终点必须在合同里，否则收了手无处可去。
        self.assertIn(TowerState.CONQUERED, action.target_states)

    def test_shared_card_dispatch_uses_positive_clear_not_missing_card(self):
        for machine in (self.pc_machine(), self.emulator_machine()):
            for frame in (self.frame(self.CLEAR_FRAME), recorded_screen("result_conquered_floor")):
                with self.subTest(backend="pc" if machine.templates.render_compensation else "emulator"):
                    machine.state = TowerState.CARD
                    before = machine.completed_cycles
                    action = machine.next_action(frame)
                    self.assertIs(TowerState.RESULT, machine.state)
                    self.assertEqual("next-floor", action.name)
                    self.assertIn(TowerState.CONQUERED, action.target_states)
                    self.assertEqual(before, machine.completed_cycles)
            machine.state = TowerState.CARD
            action = machine.next_action(recorded_screen("card_unselected"))
            self.assertEqual("pick-middle-card", action.name)
            machine.state = TowerState.CARD
            with self.assertRaises(RuntimeError):
                machine.next_action(recorded_screen("team"))


class ConqueredFloorListTests(unittest.TestCase):
    """编队本身不证明终态：同帧必须明确是月塔第25层，已占领且已领奖。"""

    PC_FIXTURES = ROOT / "tests" / "fixtures" / "epic7_tower_pc"
    CONQUERED_FRAME = "floor_list_conquered_pc_20261105"

    def frame(self, name: str) -> np.ndarray:
        path = self.PC_FIXTURES / f"{name}.png"
        image = cv2.imread(str(path))
        self.assertIsNotNone(image, path)
        return _original(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))

    def pc_machine(self, state: TowerState = TowerState.FLOOR_LIST):
        root = TemplateDir(TEMPLATES_DIR.parent, "pc")
        return TowerStateMachine(
            build_tower_templates(root / "tower"), initial_state=state
        )

    def emulator_machine(self, state: TowerState = TowerState.FLOOR_LIST):
        return TowerStateMachine(
            build_tower_templates(TEMPLATES_DIR), initial_state=state
        )



    def test_the_clear_page_is_not_mistaken_for_a_floor_list(self):
        """跨页反例：CLEAR 结算页（右下「征服」）不能被认成楼层列表。"""
        machine = self.pc_machine()

        self.assertFalse(
            machine.is_in_state(self.frame("battle_clear_pc_20261104"), TowerState.FLOOR_LIST)
        )

    def test_final_floor_completion_stops_in_both_shared_profiles(self):
        from auto_game_unified.games.epic7.tower import detect_resume_point
        frame = self.frame(self.CONQUERED_FRAME)
        for backend in ("emulator", "pc"):
            with matching_backend(backend):
                machine = TowerStateMachine(
                    resolve_template_dir(TEMPLATES_DIR, backend), initial_state=TowerState.FLOOR_LIST,
                )
                self.assertTrue(machine.is_in_state(frame, TowerState.FLOOR_LIST))
                resume = detect_resume_point(machine, frame)
                self.assertEqual(TowerState.FLOOR_LIST, resume.state)
                with self.assertRaises(FloorsConquered):
                    machine.next_action(frame)

                # 反例：原图保留「编队」，但遮去不同的终态独立证据。
                for x, y, width, height in ((1510, 350, 400, 150), (1490, 598, 408, 160), (1500, 190, 380, 115)):
                    incomplete = frame.copy()
                    incomplete[y:y + height, x:x + width] = 0
                    self.assertFalse(machine._completed_final_floor(incomplete))
                    with self.assertRaises(UnrecognizedScreen):
                        machine.next_action(incomplete)


class BattleStartLandingPointIsSharedTests(unittest.TestCase):
    """开战固定落点共享，PC 两种准备页须先通过按钮识别，且落点在框内。参考 PC 原样 0.7295（阈 0.88）、文字佐证 0.9397；本组只运行 PC 装配，不等同于同帧双端对照。"""

    POINT = (1726, 988)
    FRAMES = ("prepare_pc_live_20261103", "prepare_pc_live_small_20261104")

    def machine(self, backend: str) -> TowerStateMachine:
        # 与生产同一条装配：PC 后端经 ``resolve_template_dir`` 拿到共享素材，
        # 不另造 ``TemplateDir(..., "pc")`` 那种已退休的 pc/ 覆盖布局。
        return TowerStateMachine(
            resolve_template_dir(TEMPLATES_DIR, backend), initial_state=TowerState.TEAM
        )

    def test_pc_prepare_page_lands_on_the_measured_point(self):
        machine = self.machine("pc")
        for name in self.FRAMES:
            action = machine.next_action(recorded_pc_screen(name))
            self.assertIsNotNone(action, name)
            self.assertEqual("battle-start", action.name, name)
            self.assertEqual(self.POINT, action.point, name)

    def test_the_measured_point_stays_inside_the_recognised_button(self):
        """固定点必须是「框里的哪个位置」，不能飘到按钮外。

        实测（两张 PC 帧）：按钮框 280×76，中心 (1751,1055) / (1737,1046)，
        固定点偏 25/15 px 与 11/6 px —— 都在框内。有人改这个常量或换模板尺寸，
        这里会先红，不用等实跑点空。
        """
        machine = self.machine("pc")
        half_w = machine.templates.team_battle_start.shape[1] / 2
        half_h = machine.templates.team_battle_start.shape[0] / 2
        for name in self.FRAMES:
            hit = machine._locate(recorded_pc_screen(name), "team_battle_start")
            self.assertIsNotNone(hit, name)
            self.assertLessEqual(abs(self.POINT[0] - hit.center[0]), half_w, name)
            self.assertLessEqual(abs(self.POINT[1] - hit.center[1]), half_h, name)

    def test_the_button_must_still_be_visible_before_clicking(self):
        """落点固定 ≠ 可以盲点：按钮认不出时必须仍然拒绝出手。"""
        machine = self.machine("pc")
        blank = np.zeros_like(recorded_pc_screen(self.FRAMES[0]))
        with self.assertRaises(RuntimeError):
            machine.next_action(blank)


class SharedTeamForegroundTests(unittest.TestCase):
    """真实遮挡帧即使弹窗类型识别失败，也不能授权点底页开战或重试。"""

    def test_open_and_covered_team_controls_under_both_profiles(self):
        from unittest.mock import patch

        for backend in ("emulator", "pc"):
            with self.subTest(backend=backend), matching_backend(backend):
                machine = TowerStateMachine(
                    resolve_template_dir(TEMPLATES_DIR, backend), initial_state=TowerState.TEAM,
                )
                action = machine.next_action(recorded_screen("team"))
                self.assertEqual("battle-start", action.name)
                self.assertTrue(machine.action_source_visible(recorded_screen("team"), action))
                covered = recorded_screen("battle_guide")
                self.assertEqual("confirm-battle-guide", machine.next_action(covered).name)
                with patch.object(machine, "_overlay_kind", return_value=None):
                    self.assertFalse(machine.action_source_visible(covered, action))
                    with self.assertRaises(UnrecognizedScreen):
                        machine.next_action(covered)


class SharedFloorTextTests(unittest.TestCase):
    def test_floor_team_text_scope_and_original_geometry(self):
        from unittest.mock import patch
        from auto_game_unified.core.matcher import configure_overseas_text, overseas_text_scope
        from auto_game_unified.games.epic7 import tower as tower_module

        for backend, overseas in (("pc", False), ("emulator", True), ("emulator", False)):
            with self.subTest(backend=backend, overseas=overseas):
                with matching_backend(backend), overseas_text_scope():
                    configure_overseas_text(overseas)
                    machine = TowerStateMachine(
                        build_tower_templates(TEMPLATES_DIR),
                        initial_state=TowerState.FLOOR_LIST,
                    )
                    for name in ("floor_list", "floor_list_2", "floor_list_alt"):
                        screen = recorded_screen(name)
                        with patch.object(tower_module, "locate_with_fallback",
                                          wraps=tower_module.locate_with_fallback) as locate:
                            self.assertTrue(machine.is_in_state(screen, TowerState.FLOOR_LIST))
                            self.assertTrue(locate.call_args.kwargs["text"])
                        self.assertEqual("select-team", machine.next_action(screen).name)
                    for name in ("team", "team_next_floor", "home"):
                        screen = recorded_screen(name)
                        self.assertFalse(machine.is_in_state(screen, TowerState.FLOOR_LIST))
