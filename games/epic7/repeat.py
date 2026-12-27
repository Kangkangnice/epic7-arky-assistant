"""重复刷图：已解锁并可原地重开的关卡，包括狗粮、催化剂、精灵祭坛和讨伐。

从用户停留的辅助队伍、队伍编成、局内、结算或重开页接力，不导航进关。
识别顺序为重开、结算、开战前、局内，避免重开页残留战斗 UI 误判。
快速战斗切换不算开战；实际开战、战斗和结算由公共契约验收。
重开后继续同一副本，最后一轮不重开、不回大厅；须单独运行。
"""

from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from time import sleep as default_sleep
from typing import Callable, Optional

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.battle_supervisor import (
    AutoBattleState,
    BattleConfig,
    BattleObservation,
    BattleOutcome,
    BattleSupervisor,
    valid_game_frame,
    valid_game_frame_content,
)
from auto_game_unified.core.matcher import (
    Match,
    find_template,
    load_template,
    locate_with_fallback,
)
from auto_game_unified.core.recognition_trace import trace_reference_window
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import Runtime, StaminaExhausted
from auto_game_unified.core.supervisor import meaningful_change, meaningful_change_content
from auto_game_unified.games.epic7.battle_controls import (
    probe_partial_battle_ui,
    BattleControls,
    battle_scene_visible,
    battle_scene_visible_content,
    observe_battle_controls,
    observe_battle_controls_content,
)
from auto_game_unified.games.epic7.pre_battle import (
    PreBattleMode,
    QuickBattleDetector,
    load_simulator_quick_battle_detector,
    observe_pre_battle,
)
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.shared_text import confirm_text_template, find_exact_text
from auto_game_unified.games.epic7.stamina import (
    STAMINA_REGIONS,
    StaminaBudget,
    load_stamina_templates,
    next_stamina_decision,
)
from auto_game_unified.games.epic7.unknown_screen import UnknownPage


class RepeatState(Enum):
    TEAM = "team"
    BATTLE = "battle"
    RESULTS = "results"
    REPLAY = "replay"


# 日志用画面名：state.value -> 中文画面描述
STATE_LABELS = {
    RepeatState.TEAM: "开战前",
    RepeatState.BATTLE: "战斗中",
    RepeatState.RESULTS: "结算",
    RepeatState.REPLAY: "重新挑战",
}


def state_label(state: RepeatState) -> str:
    return STATE_LABELS.get(state, state.value)


@dataclass(frozen=True)
class RepeatAction(RouteAction):
    """重复刷图动作；共享出入口字段当前未填充，转场验收缺口见 TRANSITION_EXEMPT。"""
    point: tuple[int, int]


@dataclass(frozen=True)
class RepeatTemplates:
    select_team: np.ndarray
    battle_start: np.ndarray
    clear: np.ndarray
    # 主线关卡的 CLEAR 大字比狗粮那张特写更靠下（画面中部），一张图覆盖不了两种版式。
    # 直接复用 `templates/story/clear.png`，不另采图。
    clear_story: np.ndarray
    results_confirm: np.ndarray
    replay: np.ndarray
    stamina_popup: np.ndarray
    stamina_material: np.ndarray
    stamina_confirm: np.ndarray
    threshold: float = 0.82
    quick_battle: QuickBattleDetector | None = None


def build_repeat_templates(template_dir: Path) -> RepeatTemplates:
    """加载重复刷图用到的图。

    ⚠️ 目录名必须叫 ``repeat``：``pre_battle`` 靠
    ``template_dir.name in {"story", "repeat", "expedition"}`` 决定要不要把父目录
    当模板根去找 ``global/quick_battle_*.png``。改名时两处必须一起动 ——
    只改一边不会报错，快速战斗检测器会静默变成 ``None``，表现成「遇到快速战斗
    不切回普通模式」，要实跑才会发现。
    """
    template_root = template_dir.parent
    story = template_root / "story"
    return RepeatTemplates(
        select_team=load_template(str(template_dir / "select_team.png")),
        battle_start=load_template(str(template_dir / "battle_start.png")),
        clear=load_template(str(template_dir / "clear.png")),
        clear_story=load_template(str(template_root / "story" / "clear.png")),
        results_confirm=load_template(str(template_dir / "results_confirm.png")),
        # 「重新进行」只留四个字加一圈按钮底色：体力标、场景背景和窗口黑边都不进模板。
        # 带「下一个难度」的重开页把同一段文字栅格化在别的亚像素位置，整块按钮或含背景的
        # 模板在这页只有 0.73（阈 0.82），靠文字兜底才能认出来。
        replay=load_template(str(template_dir / "replay.png")),
        **asdict(load_stamina_templates(story)),
        quick_battle=load_simulator_quick_battle_detector(template_dir),
    )


class RepeatStateMachine:
    """纯视觉决策：这一帧停在哪一页，就该点哪一颗。"""

    _REFERENCE_SIZE = (1982, 1132)
    _REGIONS = {
        "select_team": (1380, 990, 520, 120),
        "battle_start": (1380, 990, 520, 120),
        "clear": (770, 420, 390, 130),
        # 主线 CLEAR 的搜索区来自 `evidence/story.py`，与主线自己的一字不差。
        "clear_story": (500, 150, 900, 700),
        "results_confirm": (1610, 990, 280, 120),
        # 与 `side_story` 的 replay 搜索区一致（两张模板都是从这一带取的）。
        "replay": (1600, 960, 382, 172),
        **STAMINA_REGIONS,
    }
    _AUTO_CLICK_POINT = (1690, 96)

    def __init__(
        self,
        templates: RepeatTemplates,
        initial_state: RepeatState = RepeatState.TEAM,
        *,
        content_pixels: bool = False,
    ) -> None:
        self.templates = templates
        self._content_pixels = content_pixels
        self.state = initial_state
        self.completed_cycles = 0
        self._replay_counted = False
        self.stamina_replenished = 0
        # 体力预算由 Runner 按路线选项注入；默认「使用、不限」= 改动前行为。
        self.stamina_budget = StaminaBudget()
        self._stamina_material_clicked = False

    def _capture_point(self, point: tuple[int, int]) -> tuple[int, int]:
        """把参考坐标动作点收口到当前坐标域；原图模式越界即拒绝下发。"""
        if not self._content_pixels:
            return point
        physical = frame_geometry.to_render_point(point)
        if physical is None:
            raise ValueError("重复刷图动作点落在游戏内容之外")
        return physical

    def _action(self, name: str, point: tuple[int, int], **kwargs) -> RepeatAction:
        return RepeatAction(
            name,
            self._capture_point(point),
            content_pixels=self._content_pixels,
            **kwargs,
        )

    @staticmethod
    def _reference_match(match: Match | None, box: tuple[int, int, int, int]) -> Match | None:
        if match is None:
            return None
        point = match.center[0] + box[0], match.center[1] + box[1]
        if frame_geometry.to_render_point(point) is None:
            return None
        return Match(point, match.score, match.scale)

    def _locate_content(self, screen: np.ndarray, name: str, threshold: float | None) -> Match | None:
        box = self._REGIONS[name]
        minimum = threshold or self.templates.threshold
        template = getattr(self.templates, name)
        with trace_reference_window(screen, screen, box) as pixels:
            size = (pixels.shape[1], pixels.shape[0])
            region = (0, 0, *size)
            if name in {"select_team", "battle_start"}:
                lower = np.array([0, 0, 150])
                upper = np.array([179, 90, 255])
                match = find_template(
                    cv2.inRange(cv2.cvtColor(pixels, cv2.COLOR_RGB2HSV), lower, upper),
                    cv2.inRange(cv2.cvtColor(template, cv2.COLOR_RGB2HSV), lower, upper),
                    threshold or 0.70, reference_size=size,
                )
                if match is not None:
                    return self._reference_match(match, box)
                if name == "select_team":
                    label, title, title_box = "选择队伍", "选择辅助英雄", (322, 159, 345, 89)
                else:
                    label, title, title_box = "战斗开始", "准备战斗", (95, 62, 210, 80)
                candidate = confirm_text_template(
                    pixels, template, region, label, size, threshold=minimum, white_text=True,
                )
                if candidate is None:
                    return None
                with trace_reference_window(screen, screen, title_box) as title_pixels:
                    title_size = (title_pixels.shape[1], title_pixels.shape[0])
                    if find_exact_text(
                        title_pixels, (0, 0, *title_size), title, title_size, white_text=True,
                    ) is None:
                        return None
                return self._reference_match(candidate, box)
            if name == "replay":
                match = locate_with_fallback(
                    name, pixels, template, minimum, region=region, reference_size=size, text=True,
                )
            else:
                match = find_template(pixels, template, minimum, region=region, reference_size=size)
                if match is None and name == "stamina_popup" and template is not None:
                    match = confirm_text_template(
                        pixels, template, region, "行动力不足", size, threshold=minimum,
                    )
        return self._reference_match(match, box)

    def _locate(self, screen: np.ndarray, name: str, threshold: float | None = None):
        if self._content_pixels:
            return self._locate_content(screen, name, threshold)
        if name in {"select_team", "battle_start"}:
            ref_x, ref_y, ref_width, ref_height = self._REGIONS[name]
            scale_x = screen.shape[1] / self._REFERENCE_SIZE[0]
            scale_y = screen.shape[0] / self._REFERENCE_SIZE[1]
            x, y, width, height = (
                round(ref_x * scale_x),
                round(ref_y * scale_y),
                round(ref_width * scale_x),
                round(ref_height * scale_y),
            )
            search_hsv = cv2.cvtColor(
                screen[y : y + height, x : x + width], cv2.COLOR_RGB2HSV
            )
            template_hsv = cv2.cvtColor(
                getattr(self.templates, name), cv2.COLOR_RGB2HSV
            )
            lower = np.array([0, 0, 150])
            upper = np.array([179, 90, 255])
            match = find_template(
                cv2.inRange(search_hsv, lower, upper),
                cv2.inRange(template_hsv, lower, upper),
                threshold or 0.70,
                reference_size=(ref_width, ref_height),
            )
            if match is not None:
                return Match((x + match.center[0], y + match.center[1]), match.score)
            if name == "select_team":
                label, title, title_region = "选择队伍", "选择辅助英雄", (322, 159, 345, 89)
            else:
                label, title, title_region = "战斗开始", "准备战斗", (95, 62, 210, 80)
            candidate = confirm_text_template(
                screen, getattr(self.templates, name), self._REGIONS[name], label,
                self._REFERENCE_SIZE, threshold=threshold or self.templates.threshold,
                white_text=True,
            )
            if candidate is not None and find_exact_text(
                screen, title_region, title, self._REFERENCE_SIZE, white_text=True,
            ) is not None:
                return candidate
            return None
        # 重开按钮是文字控件，PC 客户端的栅格化差异走类别级文字兜底（原样优先）。
        if name == "replay":
            return locate_with_fallback(
                "replay",
                screen,
                self.templates.replay,
                threshold or self.templates.threshold,
                region=self._REGIONS[name],
                reference_size=self._REFERENCE_SIZE,
                text=True,
            )
        match = find_template(
            screen,
            getattr(self.templates, name),
            threshold or self.templates.threshold,
            region=self._REGIONS[name],
            reference_size=self._REFERENCE_SIZE,
        )
        if match is None and name == "stamina_popup" and self.templates.stamina_popup is not None:
            return confirm_text_template(
                screen, self.templates.stamina_popup, self._REGIONS[name], "行动力不足",
                self._REFERENCE_SIZE, threshold=threshold or self.templates.threshold,
            )
        return match

    def _scaled_point(
        self, screen: np.ndarray, point: tuple[int, int]
    ) -> tuple[int, int]:
        if self._content_pixels:
            return point
        return (
            round(point[0] * screen.shape[1] / self._REFERENCE_SIZE[0]),
            round(point[1] * screen.shape[0] / self._REFERENCE_SIZE[1]),
        )

    def _handle_stamina(self, screen: np.ndarray) -> Optional[RepeatAction]:
        decision = next_stamina_decision(
            screen, self._locate, material_clicked=self._stamina_material_clicked
        )
        if decision.status == "idle":
            if self._stamina_material_clicked:
                self.stamina_replenished += 1
                self.stamina_budget.consume()
                self._stamina_material_clicked = False
            return None
        if self.stamina_budget.exhausted:
            raise StaminaExhausted(self.stamina_budget.player_usage())
        if decision.status == "material":
            self._stamina_material_clicked = True
            return self._action("stamina_material", decision.point)
        if decision.status == "waiting":
            raise StaminaExhausted("生命之叶购买按钮不可用")
        return self._action("stamina_confirm", decision.point)

    def _battle_visible(self, screen: np.ndarray) -> bool:
        if self._content_pixels:
            return battle_scene_visible_content(screen)
        return battle_scene_visible(screen)

    def _pre_battle(self, screen: np.ndarray, battle_start: Match | None):
        detector = self.templates.quick_battle
        if self._content_pixels and detector is not None:
            return detector.observe(screen, normal_start=battle_start, content_pixels=True)
        return observe_pre_battle(detector, screen, normal_start=battle_start)

    def observe_battle(
        self,
        screen: np.ndarray,
        previous_screen: np.ndarray | None,
    ) -> BattleObservation:
        controls = (
            observe_battle_controls_content(screen)
            if self._content_pixels else observe_battle_controls(screen)
        )
        battle_start = self._locate(screen, "battle_start")
        pre_battle = self._pre_battle(screen, battle_start)
        stamina_popup = self._locate(screen, "stamina_popup")
        auto_state = {
            BattleControls.AUTO_CONTROLS: AutoBattleState.AUTO,
            BattleControls.MANUAL_CONTROLS: AutoBattleState.MANUAL,
            BattleControls.TRANSITION: AutoBattleState.UNKNOWN,
        }[controls]
        result_visible = any(
            self._locate(screen, name) is not None
            for name in ("clear", "clear_story", "results_confirm", "replay")
        )
        allowed_action = None
        if stamina_popup is None:
            if pre_battle.mode is PreBattleMode.QUICK and pre_battle.switch_point is not None:
                allowed_action = ("switch-to-normal-battle", self._capture_point(pre_battle.switch_point))
            elif pre_battle.mode is PreBattleMode.NORMAL and battle_start is not None:
                allowed_action = ("start_battle", self._capture_point(battle_start.center))
        return BattleObservation(
            pre_battle_visible=pre_battle.mode is not PreBattleMode.UNKNOWN,
            battle_visible=self._battle_visible(screen),
            result_visible=result_visible,
            frame_valid=(valid_game_frame_content if self._content_pixels else valid_game_frame)(screen),
            auto_state=auto_state,
            auto_evidence=f"布局={controls.value} 自动关图标=未使用(重复刷图不看图标)",
            content_pixels=self._content_pixels,
            auto_point=(
                self._capture_point(self._scaled_point(screen, self._AUTO_CLICK_POINT))
                if auto_state is AutoBattleState.MANUAL
                else None
            ),
            business_progress=(
                auto_state is AutoBattleState.AUTO
                and (meaningful_change_content if self._content_pixels else meaningful_change)(previous_screen, screen)
            ),
            allowed_action=allowed_action,
            pre_battle_business_visible=stamina_popup is not None,
        )

    def next_action(self, screen: np.ndarray) -> Optional[RepeatAction]:
        stamina = self._handle_stamina(screen)
        if stamina is not None:
            return stamina

        # 重开和结算页可能残留战斗 HUD，必须优先于局内判定。
        replay = self._locate(screen, "replay")
        if replay is not None:
            if not self._replay_counted:
                self.completed_cycles += 1
                self._replay_counted = True
            self.state = RepeatState.TEAM
            # 模板只含四个字，命中中心随版式漂移；统一点搜索区中心，
            # 各版式都落在按钮正中，不吃边界运气。
            region = self._REGIONS["replay"]
            point = self._scaled_point(
                screen,
                (region[0] + region[2] // 2, region[1] + region[3] // 2),
            )
            return self._action("replay", point)

        results = self._locate(screen, "results_confirm")
        if results is not None:
            self.state = RepeatState.REPLAY
            return self._action("confirm_results", results.center)

        # 狗粮/支线那张特写认不出时，再试主线版式：主线关卡的 CLEAR 大字更靠下，
        # 收在同一个搜索区里（见 `_REGIONS["clear_story"]`）。两张图互不误命中
        # （实测主线帧 0.90 / 0.53，狗粮帧 1.00 / 0.40），所以按顺序试不会抢。
        clear = self._locate(screen, "clear")
        if clear is None:
            clear = self._locate(screen, "clear_story")
        if clear is not None:
            self.state = RepeatState.RESULTS
            return self._action("dismiss_clear", clear.center)

        # ── 开战前：先关快速战斗，再点普通开战 ────────────────────────────
        battle_start = self._locate(screen, "battle_start")
        pre_battle = self._pre_battle(screen, battle_start)
        if (
            pre_battle.mode is PreBattleMode.QUICK
            and pre_battle.switch_point is not None
        ):
            # 照竞技场口径：切换控件那一下不是开战，**不换状态**，点完留在这页。
            return self._action(
                "switch-to-normal-battle",
                pre_battle.switch_point,
                reason="快速战斗覆盖普通按钮，先切回普通战斗，不产生开战授权",
            )
        if pre_battle.mode is PreBattleMode.NORMAL and battle_start is not None:
            self.state = RepeatState.BATTLE
            return self._action("start_battle", battle_start.center)

        # 辅助队伍页：右下「选择队伍」，点进去才是队伍编成页。
        select_team = self._locate(screen, "select_team")
        if select_team is not None:
            self.state = RepeatState.TEAM
            return self._action("select_team", select_team.center)

        # 已经在局内：不发动作，由基类交给战斗监督。
        if self._battle_visible(screen):
            self._replay_counted = False
            self.state = RepeatState.BATTLE
            return None

        raise UnknownPage(f"重复刷图画面[{state_label(self.state)}]未识别")

    def preview(self, screen: np.ndarray):
        snapshot = (
            self.state,
            self.completed_cycles,
            self.stamina_replenished,
            self.stamina_budget.used,
            self._replay_counted,
            self._stamina_material_clicked,
        )
        try:
            action = self.next_action(screen)
            return action, (self.state, self.completed_cycles)
        finally:
            (
                self.state,
                self.completed_cycles,
                self.stamina_replenished,
                self.stamina_budget.used,
                self._replay_counted,
                self._stamina_material_clicked,
            ) = snapshot


class RepeatRunner(ModeRunnerBase):
    """两帧确认的重复刷图 Runner（主循环协议见 ModeRunnerBase）。"""

    _MODE_LABEL = "重复刷图"
    _TIMEOUT_SECONDS = {
        RepeatState.TEAM: 45,
        RepeatState.BATTLE: 120,
        RepeatState.RESULTS: 45,
        RepeatState.REPLAY: 45,
    }
    _BATTLE_ENTRY_ACTION = "start_battle"
    _CLICK_BEFORE_BATTLE = False  # 战斗开始由 BattleSupervisor 代点
    _SETTLED_BATTLE_STATE = RepeatState.BATTLE

    def __init__(
        self,
        machine: RepeatStateMachine,
        runtime: Runtime,
        *,
        sleep: Callable[[float], None] = default_sleep,
        poll_seconds: float = 1.0,
        recovery_gate: RecoveryGate | None = None,
        battle_supervisor: BattleSupervisor | None = None,
        stamina_enabled: bool = True,
        stamina_limit: int | None = None,
    ) -> None:
        super().__init__(
            machine,
            runtime,
            sleep=sleep,
            poll_seconds=poll_seconds,
            recovery_gate=recovery_gate,
        )
        machine.stamina_budget = StaminaBudget(
            enabled=stamina_enabled, limit=stamina_limit
        )
        self.battle_supervisor = battle_supervisor or BattleSupervisor(
            runtime,
            self.recovery_gate,
            BattleConfig(
                mode="repeat",
                mode_label="重复刷图",
                battle_start_action_name="start_battle",
            ),
            now=self.now,
            sleep=sleep,
            partial_ui_probe=probe_partial_battle_ui,
        )

    def _state_label(self, state: RepeatState) -> str:
        return state_label(state)

    def _on_battle_entry(
        self,
        action: RepeatAction,
        state_before: RepeatState,
        max_cycles: int | None,
    ) -> None:
        self.runtime.log(
            f"模式=重复刷图 轮次={self.machine.completed_cycles + 1}/"
            f"{max_cycles or '?'} 页面={state_before.value} "
            "动作=start_battle 处理=交由战斗监督"
        )

    def _run_committed_battle(self, *, cycle: int) -> None:
        outcome = self.battle_supervisor.run(
            self.machine.observe_battle,
            cycle=cycle,
        )
        if outcome is BattleOutcome.PRE_BATTLE_BUSINESS:
            self.machine.state = RepeatState.BATTLE
            return
        if outcome is not BattleOutcome.RESULT_REACHED:
            raise RuntimeError(f"重复刷图战斗出现意外结果：{outcome.value}")
        self.machine._replay_counted = False
        self.machine.state = RepeatState.RESULTS

    def _on_action_exhausted(self, action: RepeatAction, screen) -> bool:
        if action.name == "stamina_confirm":
            self.resource_exhausted = True
            self.resource_reason = "多次确认补充体力后，仍未确认体力补充结果"
            self.runtime.log("模式=重复刷图 停止=多次确认补充体力后，仍未确认体力补充结果")
            return True
        return False
