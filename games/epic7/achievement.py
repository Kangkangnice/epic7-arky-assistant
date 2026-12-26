# -*- coding: utf-8 -*-
"""成就领取：逐个巡检前四个分类，领取可领成就及持续效果升级。

- 每个分类领取优先，处理效果升级及其剧情后继续巡检。
- 红点只决定访问顺序；四个分类均实际访问并处理后结束。
- 弹窗优先于底页（覆盖时底页标题/按钮标定 0.9999/0.9987）。
- 全部领取亮灰形状交叉匹配 0.96~1.00，须以绿色占比区分（亮 0.2643、灰 0）。
- 升级剧情复用主线 skip / skip_confirm（标定 0.7464/0.9200）。
- 双端共享模板，文字兜底按现有兼容路径执行；平台验收以 STATUS/TODO 为准。

业务手册见 docs/maintenance/achievement.md。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import Match, find_template, load_template
from auto_game_unified.core.recognition_trace import trace_content_search
from auto_game_unified.games.epic7.evidence.achievement import (
    CLASS_COUNT,
    CLASS_ICON_POINTS,
    CONTENT_CLASS_POINTS,
    CONTENT_REGIONS,
    CLAIM_ALL_GREEN_MIN,
    REGIONS,
    SHARED_TEXT_ANCHORS,
    THRESHOLDS,
    build_achievement_evidence,
    claim_all_green_ratio,
    class_dots,
    selected_class_index,
)
from auto_game_unified.games.epic7.evidence.common import EvidenceProfile
from auto_game_unified.games.epic7.resume_probe import ResumePoint, observe_page_probe
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.shared_text import confirm_text_template, find_exact_text
from auto_game_unified.games.epic7.story import (
    find_story_skip_button,
    find_story_skip_confirm,
)
from auto_game_unified.games.epic7.template_paths import is_pc
from auto_game_unified.games.epic7.unknown_screen import UnknownPage, UnrecognizedScreen

REFERENCE_SIZE = frame_geometry.REFERENCE_SIZE


class AchievementState(Enum):
    PAGE = "page"
    REWARD_POPUP = "reward_popup"
    EFFECT_POPUP = "effect_popup"
    STORY = "story"
    STORY_CONFIRM = "story_confirm"
    DONE = "done"


STATE_LABELS = {
    AchievementState.PAGE: "成就页",
    AchievementState.REWARD_POPUP: "获得成就奖励",
    AchievementState.EFFECT_POPUP: "效果升级",
    AchievementState.STORY: "剧情播放",
    AchievementState.STORY_CONFIRM: "跳过剧情确认",
    AchievementState.DONE: "已全部领完",
}


@dataclass(frozen=True)
class AchievementTemplates:
    page_title: np.ndarray
    claim_all: np.ndarray
    effect_upgrade: np.ndarray
    reward_title: np.ndarray
    popup_close_reward: np.ndarray
    popup_close_effect: np.ndarray
    # 剧情跳过复用主线的两张图（同一控件只维护一份）。
    story_skip: np.ndarray
    story_skip_confirm: np.ndarray
    evidence: EvidenceProfile
    pc: bool = False
    shared_only: bool = False


def build_achievement_templates(template_root: Path) -> AchievementTemplates:
    """载入全部模板。缺一张就直接抛错（判据型模板缺了会静默失效）。"""
    achievement = template_root / "achievement"
    evidence = build_achievement_evidence(achievement)
    story = template_root / "story"

    def one(key: str) -> np.ndarray:
        return load_template(str(achievement / f"{key}.png"))

    return AchievementTemplates(
        page_title=one("page_title"),
        claim_all=one("claim_all"),
        effect_upgrade=one("effect_upgrade"),
        reward_title=one("reward_title"),
        popup_close_reward=one("popup_close_reward"),
        popup_close_effect=one("popup_close_effect"),
        story_skip=load_template(str(story / "skip.png")),
        story_skip_confirm=load_template(str(story / "skip_confirm.png")),
        evidence=evidence,
        pc=is_pc(template_root),
        shared_only=bool(getattr(template_root, "shared_only", False)),
    )


class AchievementStateMachine:
    """纯视觉决策：给一帧，回答「下一步点哪里」或「已经做完了」。"""

    _REGIONS = REGIONS
    _THRESHOLDS = THRESHOLDS

    def __init__(
        self,
        templates: AchievementTemplates,
        initial_state: AchievementState = AchievementState.PAGE,
        *,
        content_pixels: bool = False,
    ) -> None:
        self.templates = templates
        self.content_pixels = content_pixels
        self.state = initial_state
        # 业务进度：只在「4 个分类全都没有角标」那一刻 +1，且只加一次
        # （主循环每帧都会再问一次 next_action，不加锁会重复计数）。
        self.completed_cycles = 0
        self._finished = False
        # 「视觉确认我现在站在哪一页」，供主循环对账转场契约。
        # 只在 next_action 开头按 observe_page 的结果写，不在动作构造里写。
        self._confirmed_page = ""
        self._last_class: Optional[int] = None
        self._switches = 0
        self._claims = 0
        self._effects = 0
        # 四个分类必须逐一确认实际访问；红点不排除可领奖励（见 page_alive_pc_live_20261108）。
        # 动画会改变帧指纹；同帧幂等不足以证明切换成功。
        # 只在实际点击发出且目标分类高亮后登记访问，重复预览不得推进进度。
        self._last_frame_key = ""
        self._last_action: Optional[RouteAction] = None
        self._visited: set[int] = set()
        # 当前停在哪个分类。进成就页默认选中的是第 1 个（左列第 1 格高亮）。
        self._current_class = 0
        # 已经发出去、还没收到执行回执的 switch-class：(目标分类下标, 那条动作)。
        # 没兑现之前 `next_action` 原样再给同一条，不推进任何计数。
        self._pending_switch: Optional[tuple[int, RouteAction]] = None
        self._switch_sent = False

    # -- 判据 ---------------------------------------------------------------
    def _locate(self, screen: np.ndarray, name: str) -> Optional[Match]:
        atom = self.templates.evidence.atom(name)
        template = getattr(self.templates, name)
        if self.content_pixels:
            region = frame_geometry.ContentSearchRegion(CONTENT_REGIONS[name])
            with trace_content_search(screen, region) as local:
                size = (local.shape[1], local.shape[0])
                match = self._locate_window(local, name, template, atom.threshold, (0, 0, *size), size)
            if match is None:
                return None
            x, y = region.rect[:2]
            point = (x + match.center[0], y + match.center[1])
            if not frame_geometry.is_content_point(point):
                return None
            return Match(point, match.score, match.scale)
        return self._locate_window(screen, name, template, atom.threshold, atom.region, atom.reference_size)

    @staticmethod
    def _locate_window(
        screen: np.ndarray, name: str, template: np.ndarray, threshold: float,
        region: tuple[int, int, int, int], reference_size: tuple[int, int],
    ) -> Match | None:
        match = find_template(screen, template, threshold, region=region, reference_size=reference_size)
        if match is not None:
            return match
        text = SHARED_TEXT_ANCHORS.get(name)
        if text is None:
            return None
        match = confirm_text_template(screen, template, region, text, reference_size)
        if name == "popup_close_reward" and match is not None:
            return find_exact_text(screen, region, text, reference_size)
        return match

    def _story_skip(self, screen: np.ndarray, *, confirm: bool) -> Match | None:
        reader = find_story_skip_confirm if confirm else find_story_skip_button
        template = self.templates.story_skip_confirm if confirm else self.templates.story_skip
        if self.content_pixels:
            return reader(screen, template, content_render=screen)
        return reader(screen, template)

    def observe_page(self, screen: np.ndarray) -> Optional[AchievementState]:
        """弹窗优先于整页 —— 半透明遮罩下整页元素照样能命中高分。"""
        if self._locate(screen, "reward_title") is not None:
            return AchievementState.REWARD_POPUP
        if self._locate(screen, "popup_close_effect") is not None:
            return AchievementState.EFFECT_POPUP
        if self._story_skip(screen, confirm=False) is not None:
            return AchievementState.STORY
        if self._story_skip(screen, confirm=True) is not None:
            return AchievementState.STORY_CONFIRM
        if self._locate(screen, "page_title") is not None:
            return AchievementState.PAGE
        return None

    # -- 决策 ---------------------------------------------------------------
    def preview(self, screen: np.ndarray):
        """稳定确认用的「试算」入口：算完把业务进度**原样还回去**。

        主循环每帧都会先调 ``preview`` 做两帧稳定确认；``next_action`` 会推进
        ``completed_cycles`` 和几个计数器，不还原就会把「一次点击」记成两次、
        甚至提前一帧宣布收工。
        """
        snapshot = (
            self.state,
            self.completed_cycles,
            self._finished,
            self._confirmed_page,
            self._last_class,
            self._switches,
            self._claims,
            self._effects,
            set(self._visited),
            self._current_class,
            self._last_frame_key,
            self._last_action,
            self._pending_switch,
            self._switch_sent,
        )
        try:
            action = self.next_action(screen)
            return action, (self.state, self.completed_cycles)
        finally:
            (
                self.state,
                self.completed_cycles,
                self._finished,
                self._confirmed_page,
                self._last_class,
                self._switches,
                self._claims,
                self._effects,
                self._visited,
                self._current_class,
                self._last_frame_key,
                self._last_action,
                self._pending_switch,
                self._switch_sent,
            ) = snapshot

    def _frame_key(self, screen: np.ndarray) -> str:
        """画面指纹：只用来回答「这一帧和上一帧是不是同一帧」。

        下采样 8 倍再算，6.7 MB 的全屏降到 105 KB，几毫秒完成 ——
        它不参与任何判据，只服务于「同一帧重复问决策」这条去重。
        """
        return hashlib.md5(screen[::8, ::8].tobytes()).hexdigest()

    def next_action(self, screen: np.ndarray) -> Optional[RouteAction]:
        key = self._frame_key(screen)
        if key == self._last_frame_key:
            return self._last_action
        page = self.observe_page(screen)
        if page is None:
            raise UnknownPage(
                "成就画面未识别（既不是成就页，也不是奖励/升级弹窗，更不是剧情）"
            )
        self.state = page
        self._confirmed_page = STATE_LABELS[page]
        action = self._decide(screen, page)
        self._last_frame_key = key
        self._last_action = action
        return action

    def _decide(
        self, screen: np.ndarray, page: "AchievementState"
    ) -> Optional[RouteAction]:
        if page is AchievementState.REWARD_POPUP:
            match = self._locate(screen, "popup_close_reward")
            if match is None:  # pragma: no cover - observe_page 已经保证命中
                raise UnrecognizedScreen("已识别到奖励弹窗，未识别到关闭按钮")
            return RouteAction(
                "close-reward-popup",
                match.center,
                content_pixels=self.content_pixels,
                source_page="获得成就奖励",
                target_pages=("成就页", "效果升级"),
                reason="关掉成就奖励弹窗",
            )

        if page is AchievementState.EFFECT_POPUP:
            match = self._locate(screen, "popup_close_effect")
            if match is None:  # pragma: no cover
                raise UnrecognizedScreen("已识别到升级弹窗，未识别到关闭按钮")
            return RouteAction(
                "close-effect-popup",
                match.center,
                content_pixels=self.content_pixels,
                source_page="效果升级",
                target_pages=("成就页", "剧情播放"),
                reason="关掉效果升级弹窗",
            )

        if page is AchievementState.STORY:
            match = self._story_skip(screen, confirm=False)
            if match is None:  # pragma: no cover
                raise UnrecognizedScreen("已识别到剧情页面，未识别到跳过按钮")
            return RouteAction(
                "skip-story",
                match.center,
                content_pixels=self.content_pixels,
                source_page="剧情播放",
                target_pages=("跳过剧情确认", "效果升级"),
                reason="跳过效果升级的剧情",
            )

        if page is AchievementState.STORY_CONFIRM:
            match = self._story_skip(screen, confirm=True)
            if match is None:  # pragma: no cover
                raise UnrecognizedScreen("已识别到跳过确认弹窗，未识别到确认按钮")
            return RouteAction(
                "confirm-skip-story",
                match.center,
                content_pixels=self.content_pixels,
                source_page="跳过剧情确认",
                target_pages=("效果升级", "成就页"),
                reason="确认跳过剧情",
            )

        return self._page_action(screen)

    def _page_action(self, screen: np.ndarray) -> Optional[RouteAction]:
        selected = selected_class_index(screen, content_pixels=True) if self.content_pixels else selected_class_index(screen)
        if selected is None:
            return None
        pending = self._pending_switch
        if pending is not None:
            if not self._switch_sent or selected != pending[0]:
                return pending[1] if selected == self._current_class else None
            self._last_class = selected
            self._switches += 1
            self._pending_switch = None
            self._switch_sent = False
        self._current_class = selected
        self._visited.add(selected)

        # ① 领取优先（用户口径：先把所有红点领完，再看效果升级）
        green = claim_all_green_ratio(screen, content_pixels=True) if self.content_pixels else claim_all_green_ratio(screen)
        if green is None:
            raise UnrecognizedScreen("成就页「全部领取」颜色判据未知，不能跳过当前分类")
        if green >= CLAIM_ALL_GREEN_MIN or self.templates.shared_only:
            match = self._locate(screen, "claim_all")
            if match is None and self.templates.shared_only:
                raise RuntimeError("成就页「全部领取」未能定位，等待可领或灰态证据")
            if green >= CLAIM_ALL_GREEN_MIN and match is not None:
                self._claims += 1
                return RouteAction(
                    "claim-all",
                    match.center,
                    content_pixels=self.content_pixels,
                    source_page="成就页",
                    target_pages=("获得成就奖励", "成就页"),
                    in_page_evidence=f"全部领取可点（绿色占比 {green:.3f}）",
                    reason=f"当前分类还有成就可领（绿色占比 {green:.3f}）",
                )

        # ② 效果升级：按钮出现就说明有档位没领
        effect = self._locate(screen, "effect_upgrade")
        if effect is not None:
            self._effects += 1
            return RouteAction(
                "claim-effect-upgrade",
                effect.center,
                content_pixels=self.content_pixels,
                source_page="成就页",
                target_pages=("剧情播放", "效果升级", "成就页"),
                in_page_evidence=f"持续效果上升可点（{effect.score:.3f}）",
                reason="成就点数跨档，有一个效果升级没领",
            )

        # ⑤ 4 个分类都进去过才收工（不再看角标）。
        #    收敛是结构性的：只挑没进去过的分类，每次兑现恰好 +1 个分类，最多 3 次。
        if len(self._visited) >= CLASS_COUNT:
            self.state = AchievementState.DONE
            if not self._finished:
                self._finished = True
                self.completed_cycles += 1
            return None

        # 切换至另一个未访问分类；重复点击当前分类不能提供切换证据。
        dots = class_dots(screen, content_pixels=True) if self.content_pixels else class_dots(screen)
        index = self._pick_class(dots)
        action = RouteAction(
            "switch-class",
            (CONTENT_CLASS_POINTS if self.content_pixels else CLASS_ICON_POINTS)[index],
            content_pixels=self.content_pixels,
            source_page="成就页",
            in_page_evidence=(
                f"第 {index + 1} 个分类待进入（角标 {sorted(dots)} / "
                f"已进入 {sorted(self._visited)}）"
            ),
            reason=(
                f"切到第 {index + 1} 个分类（已进入 {sorted(self._visited)}，"
                f"还有 {CLASS_COUNT - len(self._visited)} 个没进去）"
            ),
        )
        # 发出点击后，还要等目标分类实际高亮。
        self._pending_switch = (index, action)
        return action

    def note_action_executed(self, action: Optional[RouteAction]) -> None:
        """Record dispatch separately from confirmation of the selected category."""
        pending = self._pending_switch
        if pending is None or action is None:
            return
        _, planned = pending
        # 只认那一条：换动作 / 换落点都不是「我发出去的那一下」。
        if action.name != planned.name or action.point != planned.point:
            return
        self._switch_sent = True
        self._last_action = None
        self._last_frame_key = ""

    def _pick_class(self, dots: dict[int, tuple[int, int]]) -> int:
        """从未访问分类中优先选择有角标且非上次访问的分类。

        角标仅影响顺序，不决定是否访问。
        """
        pending = [
            index for index in range(CLASS_COUNT) if index not in self._visited
        ]
        if not pending:  # pragma: no cover - 调用方已经先判过 len(_visited)
            return self._current_class
        flagged = [
            index for index in pending if index in dots and index != self._last_class
        ]
        if flagged:
            return flagged[0]
        others = [index for index in pending if index != self._last_class]
        if others:
            return others[0]
        return pending[0]


def state_label(state: AchievementState) -> str:
    return STATE_LABELS.get(state, str(state))


# 开局接力允许停靠的画面：成就页与三个弹窗/剧情都会接着往下跑；
# ``DONE`` 是「已经领完了」的记号，不是画面，所以不在名单里。
_RESUMABLE_STATES = frozenset(
    {
        AchievementState.PAGE,
        AchievementState.REWARD_POPUP,
        AchievementState.EFFECT_POPUP,
        AchievementState.STORY,
        AchievementState.STORY_CONFIRM,
    }
)

# 成就页在导航链上（大厅 → 快捷菜单 → 成就页），停在它上面时把 ``entry``
# 交还给导航，能省掉「回大厅 → 再走一遍快捷菜单」那一趟。
ACHIEVEMENT_PAGE = "achievement"


def detect_achievement_resume_point(
    machine: "AchievementStateMachine",
    screen: np.ndarray,
) -> Optional[ResumePoint]:
    """成就领取开局接力：停在成就页或任一弹窗上都就地接管。

    **判据与运行期同源** —— 直接调状态机自己的 ``observe_page``，不另定阈值、
    不加新锚点（项目硬要求，见 ``docs/TRANSITION_CONTRACTS.md`` 接力契约）。

    **不拨状态**：本状态机每帧都从画面重判页面，拨了下一帧就被覆盖，
    留着只会制造「日志说拨到了 A、实际画面是 B」的假象。
    """
    return observe_page_probe(
        machine,
        screen,
        resumable=_RESUMABLE_STATES,
        label=state_label,
        entry_page=AchievementState.PAGE,
        entry=ACHIEVEMENT_PAGE,
    )


class AchievementRunner(ModeRunnerBase):
    """成就领取 Runner。主循环协议见 ``ModeRunnerBase``。"""

    _MODE_LABEL = "成就领取"
    _REQUIRE_TRANSITION_CONTRACT = True
    _TIMEOUT_SECONDS = {
        AchievementState.PAGE: 45,
        AchievementState.REWARD_POPUP: 45,
        AchievementState.EFFECT_POPUP: 45,
        AchievementState.STORY: 60,
        AchievementState.STORY_CONFIRM: 45,
        AchievementState.DONE: 45,
    }
    # 这条路线不打架。
    _BATTLE_ENTRY_ACTION = None
    _SETTLED_BATTLE_STATE = None
    # 同页领取、弹窗关闭及分类切换使用短重试窗口；分类切换仍需高亮回执。
    _SHORT_RETRY_ACTIONS = frozenset(
        {
            "claim-all",
            "close-reward-popup",
            "close-effect-popup",
            "skip-story",
            "confirm-skip-story",
            "switch-class",
        }
    )
    _SHORT_RETRY_SECONDS = 8.0

    def route_note(self) -> str:
        """汇总已记账的领取与升级决策次数，不代表实际到账。"""
        if self.runtime.dry_run:
            return ""
        claims = self.machine._claims
        effects = self.machine._effects
        if not claims and not effects:
            return "本轮未记录成就领取或持续效果升级决策"
        text = f"成就领取决策 {claims} 次"
        if effects:
            text += f"；持续效果升级决策 {effects} 次"
        return text

    def _after_action_click(self, action: Any) -> None:
        """Record the click so the machine can wait for the destination highlight."""
        self.machine.note_action_executed(action)

    def _state_label(self, state: AchievementState) -> str:
        """日志/诊断里的页面名用中文（基类默认会输出 ``state.value`` 那种英文）。"""
        return STATE_LABELS.get(state, str(state))

    def _action_retry_seconds(self, action_name: str) -> float:
        """按动作类型返回短重试窗口或公共默认窗口。"""
        if action_name in self._SHORT_RETRY_ACTIONS:
            return self._SHORT_RETRY_SECONDS
        return super()._action_retry_seconds(action_name)
