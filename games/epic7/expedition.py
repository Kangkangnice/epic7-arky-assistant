"""Fail-closed automation for Epic Seven expeditions."""

from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.recognition_trace import trace_reference_window
from auto_game_unified.core.battle_supervisor import (
    AutoBattleState,
    BattleConfig,
    BattleObservation,
    valid_game_frame,
    valid_game_frame_content,
)
from auto_game_unified.core.matcher import (
    Match, find_template, load_template, locate_with_fallback,
)
from auto_game_unified.core.vision_session import read_profile_atom
from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed, StaminaExhausted
from auto_game_unified.core.supervisor import meaningful_change, meaningful_change_content
from auto_game_unified.games.epic7.battle_controls import (
    visible_auto_glyph,
    BattleControls,
    battle_scene_visible,
    battle_scene_visible_content,
    observe_battle_controls,
    observe_battle_controls_content,
    resolve_auto_state,
)
from auto_game_unified.games.epic7.pre_battle import (
    PreBattleMode,
    QuickBattleDetector,
    load_simulator_quick_battle_detector,
    observe_pre_battle,
)
from auto_game_unified.games.epic7.resume_probe import ResumePoint
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.shared_text import (
    button_highlight_visible,
    confirm_text_template,
    find_exact_text,
    find_foreground_white_text,
    foreground_text_is_bright,
)
from auto_game_unified.games.epic7.transactional_runner_base import (
    TransactionalRunnerBase,
)
from auto_game_unified.games.epic7.unknown_screen import UnknownPage, UnrecognizedScreen
from auto_game_unified.games.epic7.evidence.common import EvidenceProfile
from auto_game_unified.games.epic7.template_paths import is_template_root
from auto_game_unified.games.epic7.evidence.expedition import (
    POSTERS_TITLE,
    POSTERS_TITLE_REGION,
    REFERENCE_SIZE as EXPEDITION_REFERENCE_SIZE,
    REGIONS as EXPEDITION_REGIONS,
    THRESHOLDS as EXPEDITION_THRESHOLDS,
    build_expedition_evidence,
)


class ExpeditionState(Enum):
    HOME = "home"
    POSTERS = "posters"
    DIFFICULTY = "difficulty"
    DIFFICULTY_CONFIRM = "difficulty_confirm"
    READY = "ready"
    TEAM = "team"
    BATTLE = "battle"
    RESULT = "result"
    OUTCOME = "outcome"
    RECRUIT_CONFIRM = "recruit_confirm"
    RECRUIT_RETURN = "recruit_return"
    RETURNING = "returning"


# 日志用画面名：state.value -> 中文画面描述
STATE_LABELS = {
    ExpeditionState.HOME: "远征主页",
    ExpeditionState.POSTERS: "通缉传单列表",
    ExpeditionState.DIFFICULTY: "难度选择",
    ExpeditionState.DIFFICULTY_CONFIRM: "难度确认",
    ExpeditionState.READY: "准备战斗",
    ExpeditionState.TEAM: "队伍选择",
    ExpeditionState.BATTLE: "战斗中",
    ExpeditionState.RESULT: "战斗结果",
    ExpeditionState.OUTCOME: "公开招募结果",
    ExpeditionState.RECRUIT_CONFIRM: "招募确认",
    ExpeditionState.RECRUIT_RETURN: "招募后返回",
    ExpeditionState.RETURNING: "返回主页",
}


def state_label(state: ExpeditionState) -> str:
    return STATE_LABELS.get(state, state.value)


class PostersExhausted(StaminaExhausted):
    """No card-level wanted-poster departure action remains.

    ``stop_label`` 要自己给：继承来的是 ``StaminaExhausted`` 的「生命之叶耗尽」，
    但远征缺的是**通缉传单** —— 主循环统一把 ``停止=`` 后面的文案取异常自带的那一个
    （见 ``core.runtime.ResourceExhausted`` 的约定），写错东西会被日志带偏。
    """

    stop_label = "通缉传单耗尽"


@dataclass(frozen=True)
class ExpeditionAction(RouteAction):
    """远征的一个动作。

    公共字段见 ``route_action.RouteAction``；``source_state`` / ``target_states`` 是
    事务型主循环（``TransactionalRunnerBase._execute_transition``）认的那一份契约。
    """

    source_state: ExpeditionState | None = None
    target_states: tuple[ExpeditionState, ...] = ()


# ---- 「选择首领阶段」弹窗 ---------------------------------------------------------
# 弹窗身份要求前景标题与确认按钮同时成立；标题原样未命中时使用限区文字佐证。
# PC 标定：标题原样 0.6595、文字佐证约 0.9960、确认按钮 0.9168（原样阈值 0.88）。
DIFFICULTY_TITLE_LITERAL = "选择首领阶段"
# 三个阶段槽位相对**标题中心**的横向偏移（基准画布）。两个客户端实测：
# 模拟器槽心 806/958/1115，PC 槽心 804/967/1118，标题中心都约 960。
DIFFICULTY_SLOT_OFFSETS = (-155, 0, 155)
DIFFICULTY_SLOT_WIDTH = 110
DIFFICULTY_SLOT_HEIGHT = 82
# 「已选」槽是铺满的白色圆角底；按单通道 ≥200 的像素数认，避免把白字/反光算进来。
DIFFICULTY_SELECTED_WHITE_LEVEL = 200
DIFFICULTY_SELECTED_WHITE_MIN = 2500
# 「可用（已解锁未选中）」= 亮红色爪痕；「锁定」= 同一图标但压暗。
# 标定帧中 PC 锁定槽亮红像素为 0，模拟器可用槽为 360~444。
# ⚠️ 只用**亮红出现**来授权选择；槽位暗 / 背景传单 / 截图颜色都不能单独推出解锁。
DIFFICULTY_AVAILABLE_RED_VALUE = 150
DIFFICULTY_AVAILABLE_RED_MIN = 100
DIFFICULTY_LOCKED_RED_VALUE_RANGE = (40, 120)
DIFFICULTY_LOCKED_RED_MIN = 60
# 「阶段:N」标签：两个客户端的字号/位置相差约 40px，用一个够宽的限定区；冒号两种写法都收。
DIFFICULTY_LABEL_REGION = (700, 715, 600, 205)
DIFFICULTY_LABEL_COLONS = (":", "：")


@dataclass(frozen=True)
class DifficultyPopup:
    """「选择首领阶段」弹窗一帧的只读证据（每帧重取，不跨帧沿用）。"""

    title: Match | None
    confirm: Match | None
    slot_centers: tuple[tuple[int, int], ...]
    # 每个槽位是 "selected" / "available" / "locked" / "unknown"（1~3 阶段顺序）。
    slot_states: tuple[str, ...]
    selected: int | None
    label: int | None
    selection_conflict: bool = False
    confirm_enabled: bool = False

    @property
    def visible(self) -> bool:
        return self.title is not None and self.confirm is not None

    @property
    def label_conflict(self) -> bool:
        return (
            self.selected is not None
            and self.label is not None
            and self.selected != self.label
        )

    @property
    def target_phase(self) -> int | None:
        for phase in range(len(self.slot_states), 0, -1):
            state = self.slot_states[phase - 1]
            if state != "locked":
                return phase if state in {"selected", "available"} else None
        return None

    @property
    def ready_to_confirm(self) -> bool:
        """最高可用阶段已选中，标签相符，且确认按钮启用。"""
        return (
            self.visible
            and self.confirm_enabled
            and not self.selection_conflict
            and self.selected is not None
            and self.selected == self.target_phase == self.label
        )


@dataclass(frozen=True)
class ExpeditionTemplates:
    home: np.ndarray
    poster_embark: np.ndarray
    # 传单空态是正常收工的必需判据，缺失模板必须在加载期报错。
    empty_posters: np.ndarray
    difficulty_title: np.ndarray
    difficulty_3_selected: np.ndarray
    difficulty_confirm: np.ndarray
    prepare_battle: np.ndarray
    battle_start: np.ndarray
    auto_off: np.ndarray
    result_confirm: np.ndarray
    victory_title: np.ndarray
    victory_close: np.ndarray
    public_recruit: np.ndarray
    public_title: np.ndarray
    public_confirm: np.ndarray
    public_recruited: np.ndarray
    campfire_idle: np.ndarray
    expedition_list: np.ndarray
    back: np.ndarray
    quick_battle: QuickBattleDetector | None = None
    evidence: EvidenceProfile | None = None


def build_expedition_templates(template_dir: Path) -> ExpeditionTemplates:
    def load(name: str) -> np.ndarray:
        return load_template(str(template_dir / f"{name}.png"))

    return ExpeditionTemplates(
        home=load("home"),
        poster_embark=load("poster_embark"),
        empty_posters=load("empty_posters"),
        difficulty_title=load("difficulty_title"),
        difficulty_3_selected=load("difficulty_3_selected"),
        difficulty_confirm=load("difficulty_confirm"),
        prepare_battle=load("prepare_battle"),
        battle_start=load("battle_start"),
        auto_off=load_template(str(template_dir.parent / "story" / "auto_off.png")),
        result_confirm=load("result_confirm"),
        victory_title=load("victory_title"),
        victory_close=load("victory_close"),
        public_recruit=load("public_recruit"),
        public_title=load("public_title"),
        public_confirm=load("public_confirm"),
        public_recruited=load("public_recruited"),
        campfire_idle=load("campfire_idle"),
        expedition_list=load("expedition_list"),
        back=load("back"),
        quick_battle=load_simulator_quick_battle_detector(template_dir),
        evidence=build_expedition_evidence(template_dir),
    )


class ExpeditionStateMachine:
    _REFERENCE_SIZE = EXPEDITION_REFERENCE_SIZE
    _THRESHOLD = 0.88
    # 营地待机锚点受动画和色彩影响：标定最低约 0.835，门槛为 0.82。
    # 其余锚点用 0.88；标定帧的出发按钮得分为 1.0。
    _THRESHOLDS = EXPEDITION_THRESHOLDS
    _REGIONS = EXPEDITION_REGIONS

    # 远征必需模板不可缺失；伤害结算统一处理，不设普通战败页。
    # 本集合须与 `evidence/expedition.py` 的 `_OPTIONAL_TEMPLATES` 一致。
    # 回归：`test_whitelist_matches_the_evidence_profile`。
    _OPTIONAL_TEMPLATES: frozenset[str] = frozenset()

    def __init__(
        self,
        templates: ExpeditionTemplates | Path,
        *,
        initial_state: ExpeditionState = ExpeditionState.HOME,
        content_pixels: bool = False,
    ) -> None:
        self._content_pixels = content_pixels
        self.templates = (
            build_expedition_templates(templates)
            if is_template_root(templates)
            else templates
        )
        self.state = initial_state
        self._vision_profile = self.templates.evidence or build_expedition_evidence(
            Path(__file__).with_name("templates") / "expedition"
        )
        if self.templates.evidence is not None:
            self._REGIONS = {
                key: atom.region for key, atom in self.templates.evidence.atoms.items()
            }
            self._THRESHOLDS = {
                key: atom.threshold
                for key, atom in self.templates.evidence.atoms.items()
            }
        self.completed_cycles = 0
        self._confirmed_page = ""
        # 最近一次明确读到并据此发动作的阶段（仅用于日志/证据；每帧重取，不跨帧沿用）。
        self._difficulty_phase: Optional[int] = None
        # 「接力」进来的落点；None = 本轮是正常从远征主页开始的。
        self.resumed_from: Optional[ExpeditionState] = None

    def resume_from(self, state: ExpeditionState) -> None:
        """拨到用户停下的那一步，原样接管进度继续往下跑。

        远征的 ``next_action`` 是**纯状态驱动**的（按 ``self.state`` 分派，不像主线那样
        从锚点自己推页面），所以接力必须把状态拨准，否则第一帧就会走到 ``_required``
        失败或点错按钮。

        拨到 ``BATTLE`` 时不需要额外复位什么：局内没有待补的动作，接上就直接交
        战斗监督（见 ``next_action`` 战斗分支与 ``_SETTLED_BATTLE_STATE``）。
        """
        self.state = state
        self.resumed_from = state
        self._confirmed_page = ""

    def _measure_match(self, screen, region, read):
        if not self._content_pixels:
            return read(screen, region, self._REFERENCE_SIZE)
        x, y, w, h = frame_geometry.visible_reference_region(region)
        with trace_reference_window(screen, screen, region) as pixels:
            match = read(pixels, (0, 0, w, h), (w, h))
        if match is None:
            return None
        center = (match.center[0] + x, match.center[1] + y)
        if frame_geometry.to_render_point(center) is None:
            return None
        return replace(match, center=center)

    def _pixel_window(self, screen, left, top, right, bottom):
        if not self._content_pixels:
            return screen[top:bottom, left:right]
        roi = frame_geometry.render_roi_for_legacy_region(
            screen, (left, top, right - left, bottom - top), clip_reference=True,
        )
        return roi.pixels if roi is not None else screen[:0, :0]

    def _button_color(self, screen, point, read):
        if not self._content_pixels:
            return read(screen, point, self._REFERENCE_SIZE)
        frame_geometry.require_render_frame(screen)
        original = frame_geometry.to_render_point(point)
        return original is not None and read(screen, original, frame_geometry.RENDER_SIZE)

    def _observe_pre_battle(self, screen, normal_start):
        detector = self.templates.quick_battle
        if not self._content_pixels or detector is None:
            return observe_pre_battle(detector, screen, normal_start=normal_start)
        return detector.observe(screen, normal_start=normal_start, content_pixels=True)

    def _battle_visible(self, screen: np.ndarray) -> bool:
        if self._content_pixels:
            return battle_scene_visible_content(screen)
        return battle_scene_visible(screen)

    def original_closeout_page(self, screen: np.ndarray) -> str | None:
        if not self._content_pixels:
            return None
        # After an observed cycle, HOME is the expected terminal. Empty posters
        # are a separate read-only terminal that cannot authorize gameplay input.
        if self.completed_cycles and self.is_in_state(screen, ExpeditionState.HOME):
            return state_label(ExpeditionState.HOME)
        if self._empty_posters_visible(screen):
            return state_label(ExpeditionState.POSTERS)
        if self.state is ExpeditionState.POSTERS and self.is_in_state(screen, ExpeditionState.HOME):
            return state_label(ExpeditionState.HOME)
        return None

    def _locate(self, screen: np.ndarray, name: str) -> Optional[Match]:
        template = getattr(self.templates, name)
        if template is None:
            # 只有白名单里的模板才允许缺席；其余是**配置错误**，必须出声。
            # 静默返回 None 会把「模板没了」伪装成「画面上没这个控件」。
            if name not in self._OPTIONAL_TEMPLATES:
                raise RuntimeError(
                    f"模板 {name} 缺失且未登记为可选：判据会静默失效。"
                    f"要么补上模板文件，要么把它加进 "
                    f"{type(self).__name__}._OPTIONAL_TEMPLATES 并说明理由"
                )
            return None
        atom = self._vision_profile.atoms.get(name)
        if atom is not None and (atom.strict_native or self._vision_profile.strict_native):
            if not self._content_pixels:
                return read_profile_atom(screen, atom, template).candidate
            if name == "auto_off":
                template = visible_auto_glyph(template)
            return self._measure_match(
                screen, atom.region,
                lambda pixels, region, size: read_profile_atom(
                    pixels, replace(atom, region=region, reference_size=size), template,
                ).candidate,
            )
        if name == "public_recruit":
            return self._locate_bright_foreground(screen, template, name)
        # ⚠️ 只对已验证可用文字补偿的锚点调用 ``locate_with_fallback``：
        # 它还会顺带激活 ``core/matcher`` 里按**锚点名**登记的平滑/缩放兜底，
        # 而 `battle_start` 在竞技场名下登记过平滑兜底（PC），远征同名锚点会被
        # 连坐 —— 实测「开战确认」弹窗上平滑分 0.9504，TEAM 在转场中一直成立，
        # 于是多按一次开战。原生锚点保持 ``find_template``，与启用前逐字节一致。
        # 声明了明确文案的控件在其前景页用公共文字佐证补救。
        threshold = self._THRESHOLDS.get(name, self._THRESHOLD)
        return self._measure_match(
            screen, self._REGIONS[name],
            lambda pixels, region, size: find_template(
                pixels, template, threshold, region=region, reference_size=size,
            ) if atom is None or not atom.text_fallback or atom.title_literal
            else locate_with_fallback(
                name, pixels, template, threshold, region=region, reference_size=size, text=True,
            ),
        )

    def _locate_bright_foreground(
        self, screen: np.ndarray, template: np.ndarray, name: str
    ) -> Optional[Match]:
        lower = np.array([0, 0, 145])
        upper = np.array([179, 105, 255])
        template_mask = cv2.inRange(
            cv2.cvtColor(template, cv2.COLOR_RGB2HSV), lower, upper
        )

        def locate(pixels, region, size):
            mask = cv2.inRange(cv2.cvtColor(pixels, cv2.COLOR_RGB2HSV), lower, upper)
            return find_template(mask, template_mask, 0.85, region=region, reference_size=size)

        return self._measure_match(screen, self._REGIONS[name], locate)

    def _required(self, screen: np.ndarray, name: str) -> Match:
        match = self._locate(screen, name)
        if match is None:
            raise UnrecognizedScreen(
                f"远征锚点 {name} 未识别"
            )
        return match

    # ---- 「选择首领阶段」弹窗证据 -----------------------------------------------
    #
    # 一次取证同时服务 is_in_state（弹窗身份 / 可确认态）、next_action（选哪个阶段、
    # 发哪个确认）和接力探测。全部是**当前这一帧**的读取，不跨帧沿用：
    # 换首领或重新打开弹窗后必须重新读。

    def _difficulty_title_match(self, screen: np.ndarray) -> Optional[Match]:
        """标题原样优先；原样不过阈时用限定 ROI 的精确白字佐证（PC 实测 0.6595 那种）。"""
        match = self._locate(screen, "difficulty_title")
        if match is not None:
            return match
        atom = self._vision_profile.atom("difficulty_title")
        return self._measure_match(
            screen, atom.region,
            lambda pixels, region, size: confirm_text_template(
                pixels, self.templates.difficulty_title, region, DIFFICULTY_TITLE_LITERAL,
                size, threshold=atom.threshold,
            ),
        )

    def _read_difficulty_label(self, screen: np.ndarray) -> Optional[int]:
        """读出「阶段:N」里的 N；两种冒号写法都收。"""
        for number in (1, 2, 3):
            for colon in DIFFICULTY_LABEL_COLONS:
                if self._measure_match(
                    screen, DIFFICULTY_LABEL_REGION,
                    lambda pixels, region, size, literal=f"阶段{colon}{number}": find_exact_text(
                        pixels, region, literal, size,
                    ),
                ) is not None:
                    return number
        return None

    @staticmethod
    def _red_mask(patch: np.ndarray) -> np.ndarray:
        hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
        hue = hsv[:, :, 0]
        return (
            ((hue < 12) | (hue > 168))
            & (hsv[:, :, 1] >= 120)
            & (hsv[:, :, 2] >= 40)
        )

    def _difficulty_slot_stats(
        self, screen: np.ndarray, row_y: int, center_x: int, sx: float, sy: float
    ) -> dict:
        half_w = round(DIFFICULTY_SLOT_WIDTH * sx / 2)
        half_h = round(DIFFICULTY_SLOT_HEIGHT * sy / 2)
        patch = self._pixel_window(
            screen, max(0, center_x - half_w), max(0, row_y - half_h),
            center_x + half_w, row_y + half_h,
        )
        if patch.size == 0:
            return {"bright": 0, "dim": 0}
        hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
        hue = hsv[:, :, 0]
        red = ((hue < 12) | (hue > 168)) & (hsv[:, :, 1] >= 120)
        value = hsv[:, :, 2]
        return {
            "bright": int((red & (value >= DIFFICULTY_AVAILABLE_RED_VALUE)).sum()),
            "dim": int(
                (
                    red
                    & (value >= DIFFICULTY_LOCKED_RED_VALUE_RANGE[0])
                    & (value < DIFFICULTY_LOCKED_RED_VALUE_RANGE[1])
                ).sum()
            ),
        }

    def _difficulty_popup(self, screen: np.ndarray) -> DifficultyPopup:
        title = self._difficulty_title_match(screen)
        confirm = self._locate(screen, "difficulty_confirm")
        ref_w, ref_h = self._REFERENCE_SIZE
        width, height = self._REFERENCE_SIZE if self._content_pixels else screen.shape[1::-1]
        sx, sy = width / ref_w, height / ref_h
        if title is None:
            return DifficultyPopup(
                title=None,
                confirm=confirm,
                slot_centers=(),
                slot_states=("unknown", "unknown", "unknown"),
                selected=None,
                label=None,
            )
        cx0, cy0 = title.center
        centers_x = [cx0 + round(offset * sx) for offset in DIFFICULTY_SLOT_OFFSETS]
        left = max(0, cx0 + round((min(DIFFICULTY_SLOT_OFFSETS) - 90) * sx))
        right = min(width, cx0 + round((max(DIFFICULTY_SLOT_OFFSETS) + 90) * sx))
        top = max(0, cy0 + round(300 * sy))
        bottom = min(height, cy0 + round(590 * sy))
        band = self._pixel_window(screen, left, top, right, bottom)

        selected: Optional[int] = None
        row_y: Optional[int] = None
        selected_slots: set[int] = set()
        if band.size:
            white = (band.min(axis=2) >= DIFFICULTY_SELECTED_WHITE_LEVEL).astype(np.uint8)
            count, _, stats, centroids = cv2.connectedComponentsWithStats(white, 8)
            best_center: Optional[tuple[int, int]] = None
            best_dx = None
            for index in range(1, count):
                x, _y, width, height, area = stats[index]
                if not (
                    round(70 * sx) <= width <= round(150 * sx)
                    and round(45 * sy) <= height <= round(110 * sy)
                    and area >= round(DIFFICULTY_SELECTED_WHITE_MIN * sx * sy)
                ):
                    continue
                center_x = int(round(centroids[index][0])) + left
                center_y = int(round(centroids[index][1])) + top
                for slot_index, slot_x in enumerate(centers_x):
                    dx = abs(center_x - slot_x)
                    if dx <= round(70 * sx):
                        selected_slots.add(slot_index + 1)
                        if best_dx is None or dx < best_dx:
                            best_dx, selected, best_center = dx, slot_index + 1, (center_x, center_y)
            if best_center is not None:
                row_y = best_center[1]

        if row_y is None and band.size:
            # 没有已选白底：用亮红爪痕找行高，供「可用」判定和点击落点用。
            red = self._red_mask(band)
            mask = red.astype(np.uint8)
            count, _, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
            row_candidates = []
            for index in range(1, count):
                if stats[index, 4] < round(25 * sx * sy):
                    continue
                center_x = int(round(centroids[index][0])) + left
                center_y = int(round(centroids[index][1])) + top
                if any(abs(center_x - slot_x) <= round(60 * sx) for slot_x in centers_x):
                    row_candidates.append(center_y)
            if row_candidates:
                row_candidates.sort()
                row_y = row_candidates[len(row_candidates) // 2]

        if row_y is None:
            row_y = cy0 + round(455 * sy)

        slot_centers = tuple((slot_x, row_y) for slot_x in centers_x)
        states: list[str] = []
        for slot_index, slot_x in enumerate(centers_x):
            if selected == slot_index + 1:
                states.append("selected")
                continue
            stats = self._difficulty_slot_stats(screen, row_y, slot_x, sx, sy)
            if stats["bright"] >= round(DIFFICULTY_AVAILABLE_RED_MIN * sx * sy):
                states.append("available")
            elif stats["dim"] >= round(DIFFICULTY_LOCKED_RED_MIN * sx * sy):
                states.append("locked")
            else:
                states.append("unknown")

        label = self._read_difficulty_label(screen) if selected is not None else None
        return DifficultyPopup(
            title=title,
            confirm=confirm,
            slot_centers=slot_centers,
            slot_states=tuple(states),
            selected=selected,
            label=label,
            selection_conflict=len(selected_slots) > 1,
            confirm_enabled=confirm is not None and self._button_color(
                screen, confirm.center, button_highlight_visible,
            ),
        )

    def _on_posters_list(self, screen: np.ndarray) -> bool:
        """通缉传单列表已稳定出现。

        接受“出发按钮已就位”或“列表标题与返回键齐备”。
        列表滑入时按钮可能低于阈值，标定帧中标题和返回键仍约为 0.99。
        """
        if self.is_in_state(screen, ExpeditionState.DIFFICULTY):
            return False
        if self.is_in_state(screen, ExpeditionState.POSTERS):
            return True
        return (
            self._locate(screen, "expedition_list") is not None
            and self._locate(screen, "back") is not None
        )

    def _empty_posters_visible(self, screen: np.ndarray) -> bool:
        if self._locate(screen, "empty_posters") is not None:
            return True
        return self._posters_title_visible(screen) and self._measure_match(
            screen, (820, 506, 280, 39),
            lambda pixels, region, size: find_exact_text(pixels, region, "未持有通缉传单。", size),
        ) is not None

    def _posters_title_visible(self, screen: np.ndarray) -> bool:
        return self._measure_match(
            screen, POSTERS_TITLE_REGION,
            lambda pixels, region, size: find_foreground_white_text(pixels, region, POSTERS_TITLE, size),
        ) is not None

    def is_in_state(self, screen: np.ndarray, state: ExpeditionState) -> bool:
        if state == ExpeditionState.HOME:
            return self._locate(screen, "home") is not None
        if state == ExpeditionState.POSTERS:
            return (
                not self.is_in_state(screen, ExpeditionState.DIFFICULTY)
                and (
                    self._locate(screen, "poster_embark") is not None
                    or self._locate(screen, "empty_posters") is not None
                    or self._posters_title_visible(screen)
                )
            )
        if state == ExpeditionState.DIFFICULTY:
            # 弹窗身份 = 前景标题 + 确认控件；只有标题跑命中不算（PC 实帧标题原样 0.6595）。
            return self._difficulty_popup(screen).visible
        if state == ExpeditionState.DIFFICULTY_CONFIRM:
            # 最高可用槽与「阶段:N」相符，确认按钮有亮色底，才允许提交。
            return self._difficulty_popup(screen).ready_to_confirm
        if state == ExpeditionState.READY:
            return self._locate(screen, "prepare_battle") is not None
        if state == ExpeditionState.TEAM:
            if self._locate(screen, "battle_start") is not None:
                return True
            # 快速战斗宽按钮会遮住普通开战锚点；以右侧切换控件确认队伍页。
            # 夹具标定：普通开战最低约 0.13；切换控件正例 0.9883~1.0000，负例最高 0.5577。
            return self.is_quick_battle_team_page(screen)
        if state == ExpeditionState.BATTLE:
            # 局内由共享战斗判据识别；结算确认也属于本状态的允许证据。
            return self._battle_visible(screen) or (
                self._locate(screen, "result_confirm") is not None
            )
        if state == ExpeditionState.RESULT:
            return self._locate(screen, "result_confirm") is not None
        if state == ExpeditionState.OUTCOME:
            return any(
                self._locate(screen, name) is not None
                for name in (
                    "victory_title",
                    "public_recruit",
                    "campfire_idle",
                )
            )
        if state == ExpeditionState.RECRUIT_CONFIRM:
            return (
                self._locate(screen, "public_title") is not None
                and self._locate(screen, "public_confirm") is not None
            )
        if state == ExpeditionState.RECRUIT_RETURN:
            return (
                self._locate(screen, "campfire_idle") is not None
                or (
                    self._locate(screen, "public_recruited") is not None
                    and self._locate(screen, "back") is not None
                )
            )
        if state == ExpeditionState.RETURNING:
            return (
                self._locate(screen, "home") is not None
                or (
                    self._locate(screen, "expedition_list") is not None
                    and self._locate(screen, "back") is not None
                )
            )
        return False

    def is_campfire_idle(self, screen: np.ndarray) -> bool:
        return self._locate(screen, "campfire_idle") is not None

    def is_quick_battle_team_page(self, screen: np.ndarray) -> bool:
        """队伍页是否处于「快速战斗」变体。

        只看切换控件：`normal_start=None` 让共享分类器退化成「切换控件单独成立即判
        QUICK」（见 `evidence/pre_battle.py`），不引入新阈值。探针
        `runtime_logs/_audit_exp_quick.py` 实测：197 张夹具里只有 2 张过阈
        （0.9883 / 1.0000），其余最高 0.5577，零误报。
        """
        observation = self._observe_pre_battle(screen, None)
        return observation.mode is PreBattleMode.QUICK

    def _confirm_page(self, label: str) -> None:
        self._confirmed_page = label

    def _capture_point(self, point: tuple[int, int]) -> tuple[int, int]:
        """把参考坐标动作点收口到当前坐标域；原图模式越界即拒绝下发。"""
        if not self._content_pixels:
            return point
        physical = frame_geometry.to_render_point(point)
        if physical is None:
            raise ValueError("远征动作点落在游戏内容之外")
        return physical

    def _action(
        self,
        name: str,
        point: tuple[int, int],
        *,
        source_page: str,
        target_states: tuple[ExpeditionState, ...],
        reason: str,
        starts_battle: bool = False,
    ) -> ExpeditionAction:
        return ExpeditionAction(
            name,
            self._capture_point(point),
            source_page=source_page,
            target_pages=tuple(state_label(item) for item in target_states),
            reason=reason,
            source_state=self.state,
            target_states=target_states,
            starts_battle=starts_battle,
            content_pixels=self._content_pixels,
        )

    def commit(self, action: ExpeditionAction, target: ExpeditionState) -> None:
        if action.source_state is not self.state:
            raise RuntimeError("远征动作来源状态与当前状态不一致")
        if target not in action.target_states:
            raise RuntimeError("远征动作目标状态不在合同中")
        self.state = target
        if action.name == "return-to-expedition-home" and target is ExpeditionState.HOME:
            self.completed_cycles += 1

    def action_source_visible(self, screen: np.ndarray, action: ExpeditionAction) -> bool:
        if action.name.startswith(("select-difficulty-", "confirm-difficulty-")):
            popup = self._difficulty_popup(screen)
            phase = popup.target_phase
            if phase is None or not popup.visible or popup.selection_conflict or popup.label_conflict:
                return False
            if action.name == f"select-difficulty-{phase}":
                return popup.slot_states[phase - 1] == "available"
            return action.name == f"confirm-difficulty-{phase}" and popup.ready_to_confirm
        if action.name == "wake-campfire-ui":
            return self.is_campfire_idle(screen)
        if action.name == "switch-to-normal-battle":
            # 切换前后都叫「队伍选择」：只有 QUICK 还在才算来源仍在。
            return self._observe_pre_battle(
                screen, self._locate(screen, "battle_start"),
            ).mode is PreBattleMode.QUICK
        return (
            action.source_state is not None
            and self.is_in_state(screen, action.source_state)
        )

    def action_target_state(
        self, screen: np.ndarray, action: ExpeditionAction
    ) -> ExpeditionState | None:
        if action.name.startswith("select-difficulty-"):
            popup = self._difficulty_popup(screen)
            if popup.ready_to_confirm and action.name == f"select-difficulty-{popup.selected}":
                return ExpeditionState.DIFFICULTY_CONFIRM
            return None
        if action.name == "wake-campfire-ui":
            if self.is_campfire_idle(screen):
                return None
            if action.source_state is not None and self.is_in_state(screen, action.source_state):
                return action.source_state
            return None
        if action.name == "switch-to-normal-battle":
            normal_start = self._locate(screen, "battle_start")
            pre_battle = self._observe_pre_battle(screen, normal_start)
            if pre_battle.mode is PreBattleMode.NORMAL and normal_start is not None:
                return ExpeditionState.TEAM
            if self.is_in_state(screen, ExpeditionState.BATTLE):
                return ExpeditionState.BATTLE
            return None
        for target in action.target_states:
            if self.is_in_state(screen, target):
                return target
        return None

    def observe_battle(
        self,
        screen: np.ndarray,
        previous_screen: np.ndarray | None,
    ) -> BattleObservation:
        controls = (
            observe_battle_controls_content(screen) if self._content_pixels
            else observe_battle_controls(screen)
        )
        battle_start = self._locate(screen, "battle_start")
        pre_battle = self._observe_pre_battle(screen, battle_start)
        auto = self._locate(screen, "auto_off")
        auto_score = "无" if auto is None else f"{auto.score:.4f}"
        # 布局（强证据）与图标（弱证据）的合并规则见 `resolve_auto_state` 的 docstring。
        # Only the original-pixel layout can authorize an automatic toggle.
        # An isolated icon on an unrelated or dim frame is not enough.
        resolved = controls if self._content_pixels else resolve_auto_state(controls, auto is not None)
        auto_state = {
            BattleControls.AUTO_CONTROLS: AutoBattleState.AUTO,
            BattleControls.MANUAL_CONTROLS: AutoBattleState.MANUAL,
            BattleControls.TRANSITION: AutoBattleState.UNKNOWN,
        }[resolved]
        auto_evidence = f"布局={controls.value} 自动关图标={auto_score}"
        if resolved is not controls:
            auto_evidence += " 来源=右上角自动关闭图标"
        result = self._locate(screen, "result_confirm")
        if self._content_pixels:
            valid = valid_game_frame_content(screen)
            progressing = valid and meaningful_change_content(previous_screen, screen)
        else:
            valid = valid_game_frame(screen)
            progressing = valid and meaningful_change(previous_screen, screen)
        return BattleObservation(
            pre_battle_visible=pre_battle.mode is not PreBattleMode.UNKNOWN,
            battle_visible=self._battle_visible(screen),
            result_visible=result is not None,
            frame_valid=valid,
            auto_state=auto_state,
            content_pixels=self._content_pixels,
            auto_point=(
                self._capture_point(auto.center)
                if auto is not None and auto_state is AutoBattleState.MANUAL
                and (not self._content_pixels or (result is None and pre_battle.mode is PreBattleMode.UNKNOWN))
                else None
            ),
            business_progress=progressing,
            allowed_action=(
                ("switch-to-normal-battle", self._capture_point(pre_battle.switch_point))
                if pre_battle.mode is PreBattleMode.QUICK
                and pre_battle.switch_point is not None
                else ("battle-start", self._capture_point(battle_start.center))
                if pre_battle.mode is PreBattleMode.NORMAL
                and battle_start is not None
                else None
            ),
            auto_evidence=auto_evidence,
        )

    def _posters_action(self, screen: np.ndarray) -> Optional[ExpeditionAction]:
        if self.is_in_state(screen, ExpeditionState.DIFFICULTY):
            return None
        if self._empty_posters_visible(screen):
            raise PostersExhausted("没有可用的通缉传单")
        match = self._locate(screen, "poster_embark")
        if match is None and self._posters_title_visible(screen):
            atom = self._vision_profile.atom("poster_embark")
            match = self._measure_match(
                screen, atom.region,
                lambda pixels, region, size: confirm_text_template(
                    pixels, self.templates.poster_embark, region, atom.title_literal,
                    size, threshold=atom.threshold, white_text=True,
                    repeated=atom.cardinality == "repeated",
                ),
            )
            if match is not None and not self._button_color(screen, match.center, button_highlight_visible):
                match = None
        if match is not None and self._button_color(screen, match.center, foreground_text_is_bright):
            return self._action(
                "select-first-poster", match.center,
                source_page="通缉传单列表",
                target_states=(ExpeditionState.DIFFICULTY,),
                reason="识别到首个通缉传单，点击出发",
            )
        # 通缉传单列表已稳定出现（列表标题+返回键命中），但“出发”按钮还在滑入
        # 动画中未就位：不报错，返回 None 让主循环重新轮询，等按钮就位后再点。
        if self._on_posters_list(screen):
            return None
        raise RuntimeError("未识别到远征队出发按钮（传单区域）")

    def next_action(self, screen: np.ndarray) -> Optional[ExpeditionAction]:
        if self.state == ExpeditionState.HOME:
            match = self._locate(screen, "home")
            if match is None and self._on_posters_list(screen):
                # 远征主页未识别，但画面已是通缉传单列表（如上一轮返回落点偏差、
                # 或转场动画中状态尚未同步到主页）。直接按 POSTERS 处理，避免被
                # 误判为未知画面而进入唤醒死循环。
                self.state = ExpeditionState.POSTERS
                return self._posters_action(screen)
            if match is None:
                error_type = (UnrecognizedScreen if any(
                    self.is_in_state(screen, page) for page in ExpeditionState
                ) or self._locate(screen, "difficulty_title") is not None else UnknownPage)
                raise error_type("远征主页未识别")
            return self._action(
                "open-my-posters", match.center,
                source_page="远征主页",
                target_states=(ExpeditionState.POSTERS,),
                reason="识别到远征主页，点击我的通缉传单",
            )

        if self.state == ExpeditionState.POSTERS:
            return self._posters_action(screen)

        if self.state in (ExpeditionState.DIFFICULTY, ExpeditionState.DIFFICULTY_CONFIRM):
            popup = self._difficulty_popup(screen)
            if not popup.visible:
                raise UnrecognizedScreen(
                    "「选择首领阶段」弹窗未确认：标题与确认按钮没有同时成立"
                )
            if popup.selection_conflict:
                raise SceneEvidenceUnconfirmed("阶段选择证据冲突：多个槽位同时显示为已选")
            if popup.label_conflict:
                raise SceneEvidenceUnconfirmed(
                    f"阶段选择证据冲突：选中第 {popup.selected} 槽，"
                    f"但标签写着「阶段:{popup.label}」；已安全停止"
                )
            if popup.ready_to_confirm:
                phase = popup.selected
                self._difficulty_phase = phase
                return self._action(
                    f"confirm-difficulty-{phase}",
                    popup.confirm.center,
                    source_page="难度确认",
                    target_states=(ExpeditionState.READY,),
                    reason=(
                        f"第 {phase} 阶段已选中（标签「阶段:{phase}」与选中槽相符），"
                        "确认按钮可见，直接确认"
                    ),
                )
            phase = popup.target_phase
            if phase is not None and popup.slot_states[phase - 1] == "available":
                self._difficulty_phase = phase
                return self._action(
                    f"select-difficulty-{phase}",
                    popup.slot_centers[phase - 1],
                    source_page="难度选择",
                    target_states=(ExpeditionState.DIFFICULTY_CONFIRM,),
                    reason=(
                        f"第 {phase} 阶段有明确解锁证据（亮红槽位），"
                        f"按 3→2→1 顺序选中；槽位状态={popup.slot_states}"
                    ),
                )
            raise SceneEvidenceUnconfirmed(
                "阶段选择弹窗里读不出可确认的阶段："
                f"已选={popup.selected} 标签={popup.label} 槽位={popup.slot_states}；"
                "无法证实最高可用阶段及确认条件，已安全停止并留证"
            )

        if self.state == ExpeditionState.READY:
            match = self._required(screen, "prepare_battle")
            return self._action(
                "prepare-battle", match.center,
                source_page="准备战斗",
                # 已保存队伍时可跳过队伍选择直接进入局内，两种目标均有效。
                target_states=(ExpeditionState.TEAM, ExpeditionState.BATTLE),
                reason="识别到准备战斗，进入队伍选择",
            )

        if self.state == ExpeditionState.TEAM:
            match = self._locate(screen, "battle_start")
            pre_battle = self._observe_pre_battle(screen, match)
            if (
                pre_battle.mode is PreBattleMode.QUICK
                and pre_battle.switch_point is not None
            ):
                return self._action(
                    "switch-to-normal-battle", pre_battle.switch_point,
                    source_page="队伍选择",
                    target_states=(ExpeditionState.TEAM, ExpeditionState.BATTLE),
                    starts_battle=False,
                    reason="快速战斗，先切换到普通战斗，不产生开战授权",
                )
            if pre_battle.mode is not PreBattleMode.NORMAL or match is None:
                raise UnrecognizedScreen("远征队伍页未识别普通或快速战斗入口")
            return self._action(
                "battle-start", match.center,
                source_page="队伍选择",
                # 开战确认弹窗由全局守卫在转场期间处理，目标仍为局内。
                target_states=(ExpeditionState.BATTLE,),
                # 本次开战输入即授予确认权限，不能等到局内才授权。
                starts_battle=True,
                reason="普通战斗，点击开始战斗",
            )

        if self.state in {ExpeditionState.BATTLE, ExpeditionState.RESULT}:
            result = self._locate(screen, "result_confirm")
            if result is not None:
                return self._action(
                    "confirm-result", result.center,
                    source_page="战斗结果",
                    target_states=(ExpeditionState.OUTCOME,),
                    reason="识别到结算确认，点击领取结果",
                )
            # 局内无待办动作时交战斗监督；自动战斗开关及 15 秒确认窗口由监督独占。
            # 见 `docs/TRANSITION_CONTRACTS.md` 的自动战斗开关契约。
            if self.state == ExpeditionState.BATTLE and self._battle_visible(screen):
                return None
            raise UnrecognizedScreen("远征战斗/结算画面未识别")

        if self.state == ExpeditionState.OUTCOME:
            victory_title = self._locate(screen, "victory_title")
            victory_close = self._locate(screen, "victory_close")
            if victory_title is not None and victory_close is not None:
                return self._action(
                    "close-expedition-victory", victory_close.center,
                    source_page="公开招募结果",
                    target_states=(ExpeditionState.RETURNING,),
                    reason="识别到胜利结算，关闭远征胜利",
                )
            if self._locate(screen, "campfire_idle") is not None:
                return self._action(
                    "wake-campfire-ui", (1000, 600),
                    source_page="公开招募结果",
                    target_states=(ExpeditionState.OUTCOME,),
                    reason="营地UI未推进，尝试唤醒",
                )
            recruit = self._required(screen, "public_recruit")
            return self._action(
                "public-recruit", recruit.center,
                source_page="公开招募结果",
                target_states=(ExpeditionState.RECRUIT_CONFIRM,),
                reason="识别到公开招募，点击招募",
            )

        if self.state == ExpeditionState.RECRUIT_CONFIRM:
            self._required(screen, "public_title")
            confirm = self._required(screen, "public_confirm")
            return self._action(
                "confirm-public-recruit", confirm.center,
                source_page="招募确认",
                target_states=(ExpeditionState.RECRUIT_RETURN,),
                reason="确认公开招募",
            )

        if self.state == ExpeditionState.RECRUIT_RETURN:
            if self._locate(screen, "campfire_idle") is not None:
                return self._action(
                    "wake-campfire-ui", (1000, 600),
                    source_page="招募后返回",
                    target_states=(ExpeditionState.RECRUIT_RETURN,),
                    reason="营地UI未推进，尝试唤醒",
                )
            self._required(screen, "public_recruited")
            back = self._required(screen, "back")
            return self._action(
                "return-from-expedition", back.center,
                source_page="招募后返回",
                target_states=(ExpeditionState.RETURNING,),
                reason="识别到招募完成，返回远征",
            )

        if self.state == ExpeditionState.RETURNING:
            self._required(screen, "expedition_list")
            back = self._required(screen, "back")
            return self._action(
                "return-to-expedition-home", back.center,
                source_page="返回主页",
                target_states=(ExpeditionState.HOME,),
                reason="识别到远征列表，返回主页",
            )

        raise RuntimeError(f"远征状态机遇到不支持的状态：{self.state.value}")

    def preview(self, screen: np.ndarray):
        snapshot = (
            self.state,
            self.completed_cycles,
            self._confirmed_page,
            self._difficulty_phase,
        )
        try:
            action = self.next_action(screen)
            return action, (self.state, self.completed_cycles)
        finally:
            (
                self.state,
                self.completed_cycles,
                self._confirmed_page,
                self._difficulty_phase,
            ) = snapshot


# 导航链上可以接力的三页（= `navigation.page_label()` 里的名字）。
# 远征的导航是一条四级链：大厅 → 战斗菜单 → 赛季菜单 → 远征主页。
# 站在其中任何一级都能接着往下走，所以三页都要开放接力，不能只开放终点。
EXPEDITION_BATTLE_MENU_PAGE = "battle_menu"
EXPEDITION_SEASON_PAGE = "season_menu"
EXPEDITION_ENTRY_PAGE = "expedition_home"
EXPEDITION_RESUME_PAGES = frozenset(
    {
        EXPEDITION_BATTLE_MENU_PAGE,
        EXPEDITION_SEASON_PAGE,
        EXPEDITION_ENTRY_PAGE,
    }
)





# 「接力」探测顺序 —— **顺序即优先级**，不能改。远征的 `is_in_state` 判据互相包含得
# 比较厉害（下面每条都有夹具实测撑腰），顺序排错就会拨到错状态：
#
# - **HOME 必须排在 RETURNING 前面**：RETURNING 的判据第一项就是「远征主页可见」，
#   反过来不成立。先判 RETURNING 会把远征主页拨成 RETURNING，而它的动作要求
#   `expedition_list`，在主页上找不到 → 直接抛错。
# - **DIFFICULTY_CONFIRM 排在 DIFFICULTY 前面**：`difficulty_3_selected.png` 两个判据
#   同时成立（标题+第3难度+确认按钮都在），项目里 `test_recorded_current_client_pages_match_their_states`
#   把它登记为 DIFFICULTY_CONFIRM，这里跟着走。
# - **OUTCOME 必须排在 READY 前面**：`outcome_public*.png`（公开招募结果）上
#   `prepare_battle` 竟然也是可见的，所以 READY 判据同样成立。先判 READY 就会去点
#   「准备战斗」，把**还没领取的公开招募白扔掉**。先判 OUTCOME 才会点公开招募。
# - **READY 排在 RECRUIT_RETURN 前面**：`ready.png` 与 `recruited.png` 是同一张营火页
#   （点开图看，两张只差左侧排名面板的内容），锚点集合完全一样
#   （都是 prepare_battle + public_recruited + back），机器**没法区分**这两页。
#   跟着竞技场那条「停在准备战斗就直接打、不退回重选」的口径，统一按 READY 落点：
#   点准备战斗直接进队伍选择开打。认错的代价也只是多打一局，不会丢奖励、不会按错 Back。
# - 其余各项在夹具上互斥，相对顺序不影响结果。
_EXPEDITION_RESUME_ORDER: tuple[ExpeditionState, ...] = (
    ExpeditionState.HOME,
    ExpeditionState.RETURNING,
    ExpeditionState.POSTERS,
    ExpeditionState.DIFFICULTY_CONFIRM,
    ExpeditionState.DIFFICULTY,
    ExpeditionState.OUTCOME,
    ExpeditionState.RECRUIT_CONFIRM,
    ExpeditionState.READY,
    ExpeditionState.RECRUIT_RETURN,
    ExpeditionState.TEAM,
    ExpeditionState.RESULT,
    ExpeditionState.BATTLE,
)


def detect_resume_point(
    machine: "ExpeditionStateMachine",
    screen: np.ndarray,
    *,
    observed_page: Optional[str] = None,
) -> Optional[ResumePoint]:
    """远征开局接力：认出用户停在远征一环里的哪一页。

    识别不到返回 None，调用方回退到「回大厅 → 从战斗菜单重新导航」（失败关闭，
    行为与加这个功能之前一致）。

    ``observed_page`` 传导航器认出来的页面名（``Epic7Navigator.observe().name``）。
    战斗菜单 / 赛季菜单这两页**只有导航器认得出来**（它们不在远征状态机里），
    所以这个参数对这两页是必需的。
    """
    if observed_page in (
        EXPEDITION_BATTLE_MENU_PAGE,
        EXPEDITION_SEASON_PAGE,
    ):
        return ResumePoint(
            "战斗菜单" if observed_page == EXPEDITION_BATTLE_MENU_PAGE else "赛季菜单",
            None,
            observed_page,
        )
    if machine._battle_visible(screen):
        # 已经在打的那一局最先接手。`ExpeditionRunner` 本来就有
        # 「无动作 + 状态是 BATTLE → 交战斗监督」那一支，所以只要把状态拨对就能接上。
        return ResumePoint("战斗中", ExpeditionState.BATTLE)
    for state in _EXPEDITION_RESUME_ORDER:
        if not machine.is_in_state(screen, state):
            continue
        entry = (
            EXPEDITION_ENTRY_PAGE if state is ExpeditionState.HOME else None
        )
        return ResumePoint(state_label(state), state, entry)
    return None


class ExpeditionRunner(TransactionalRunnerBase):
    """远征 Runner：**事务型主循环**（见 ``transactional_runner_base``）。

    公共主循环、转场验收、诊断和战斗监督由 ``TransactionalRunnerBase`` 提供；
    本类声明远征业务规则。

    ⚠️ 收尾回首页使用实例属性 ``finish_home``
    （基类 ``__init__`` 里赋值），由 ``main._install_finish_home`` 注入。
    ⚠️ 它**不是** ``ModeRunnerBase`` 的子类 —— 那是另一套主循环，理由见基类模块
    docstring 与 ``modes.TRANSITION_EXEMPT`` / ``CONCLUSION_GATE_DECLARATION`` 里的表态。
    """

    _MODE_LABEL = "远征"
    _ORDINARY_TRANSITION_ACTIONS = frozenset({"open-my-posters", "prepare-battle"})
    _UNSTABLE_PREVIEW_TIMEOUT_STATES = (ExpeditionState.DIFFICULTY,)
    # 一个 45 秒走天下（不分页面档）。
    _STATE_TIMEOUT_SECONDS = 45
    # 状态 → 状态机里的落点，供基类判「战斗有没有打起来」「有没有打到结算页」。
    _BATTLE_STATE = ExpeditionState.BATTLE
    _RESULT_STATE = ExpeditionState.RESULT
    # 停在局内、状态机又没有别的活要干 ⇒ 直接把这一局交给战斗监督等结算。
    _SETTLED_BATTLE_STATE = ExpeditionState.BATTLE
    # 基类按局内目标移交战斗监督，见 `transactional_runner_base` 的 `_BATTLE_STATE` 契约。

    def _transition_failure_message(self, action, attempts, diagnostic) -> str | None:
        message = super()._transition_failure_message(action, attempts, diagnostic)
        if action.name.startswith("select-difficulty-"):
            raise SceneEvidenceUnconfirmed(
                f"{message}；远征阶段未核对，保留阶段选择现场"
            )
        return message

    def _battle_config(self) -> BattleConfig:
        return BattleConfig(mode="expedition")

    def _state_label(self, state: ExpeditionState) -> str:
        """用远征自己的中文页面名，别退回枚举的 ``value``（日志和诊断都靠它）。"""
        return state_label(state)
