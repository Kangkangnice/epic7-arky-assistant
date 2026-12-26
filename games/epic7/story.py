from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from enum import Enum
import hashlib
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
    MATCH_MODE_SMOOTH,
    MATCH_MODE_WHITE_MASK,
    Match,
    find_all_templates,
    find_best_template,
    find_template,
    load_template,
    locate_with_fallback,
)
from auto_game_unified.core.vision_session import read_profile_atom
from auto_game_unified.core.recognition_trace import trace_reference_window
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import Runtime, StaminaExhausted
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
# 友情点数弹窗识别由全局守卫负责；保留公共函数再导出（test_epic7_story.py 使用）。
from auto_game_unified.games.epic7.global_popups import (  # noqa: F401
    find_friendship_points_popup_close,
)
from auto_game_unified.games.epic7.stamina import (
    StaminaBudget,
    load_stamina_templates,
    next_stamina_decision,
)
from auto_game_unified.games.epic7.resume_probe import ResumePoint
from auto_game_unified.games.epic7.route_action import RouteAction, coordinate_kwargs
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.shared_text import (
    confirm_text_template,
    corroborate_text_candidate,
    find_exact_text,
)
from auto_game_unified.games.epic7.unknown_screen import UnknownPage, UnrecognizedScreen
from auto_game_unified.games.epic7.evidence.common import EvidenceProfile
from auto_game_unified.games.epic7.evidence.story import (
    BATTLE_GUIDE_DONT_SHOW_REGION,
    BATTLE_GUIDE_TITLE_REGION,
    REFERENCE_SIZE as STORY_REFERENCE_SIZE,
    REGIONS as STORY_REGIONS,
    TEAM_RING_MIN_RATIO,
    TEAM_RING_REGION,
    THRESHOLDS as STORY_THRESHOLDS,
    STORY_SKIP_CONFIRM_REGION,
    STORY_SKIP_REGION,
    WATCH_STORY_REGION,
    build_story_evidence,
)


_WATCH_STORY_REFERENCE_SIZE = STORY_REFERENCE_SIZE
_WATCH_STORY_REGION = WATCH_STORY_REGION
_STORY_SKIP_REGION = STORY_SKIP_REGION
_SKIP_CONTENT = frame_geometry.ContentSearchRegion((1700, 0, 220, 148))
_STORY_SKIP_CONFIRM_REGION = STORY_SKIP_CONFIRM_REGION
_STORY_SKIP_PROMPT_REGION = (595, 465, 815, 135)
_BATTLE_GUIDE_TITLE_REGION = BATTLE_GUIDE_TITLE_REGION
_BATTLE_GUIDE_DONT_SHOW_REGION = BATTLE_GUIDE_DONT_SHOW_REGION
# 战斗指南标题：PC 标定原样 0.7374（阈值 0.85）；未过阈时限区精确文字佐证。
_BATTLE_GUIDE_TITLE_LITERAL = "战斗指南"

# 战斗控制布局至自动战斗状态的共享映射。
_AUTO_STATE_BY_CONTROLS = {
    BattleControls.AUTO_CONTROLS: AutoBattleState.AUTO,
    BattleControls.MANUAL_CONTROLS: AutoBattleState.MANUAL,
    BattleControls.TRANSITION: AutoBattleState.UNKNOWN,
}


def find_battle_guide_dont_show(
    screen: np.ndarray,
    title_template: np.ndarray,
    dont_show_template: np.ndarray,
    threshold: float = 0.85,
    *,
    content_pixels: bool = False,
) -> Optional[Match]:
    """Return Don't Show only when both battle-guide anchors exist."""
    lower = np.array([0, 0, 150])
    upper = np.array([179, 100, 255])

    def locate(template: np.ndarray, region: tuple[int, int, int, int]):
        ref_x, ref_y, ref_width, ref_height = region
        if content_pixels:
            x, y = ref_x, ref_y
            roi = frame_geometry.render_roi_for_legacy_region(screen, region, clip_reference=True)
            if roi is None:
                return None
            search = roi.pixels
        else:
            scale_x = screen.shape[1] / _WATCH_STORY_REFERENCE_SIZE[0]
            scale_y = screen.shape[0] / _WATCH_STORY_REFERENCE_SIZE[1]
            x, y, width, height = (
                round(ref_x * scale_x),
                round(ref_y * scale_y),
                round(ref_width * scale_x),
                round(ref_height * scale_y),
            )
            search = screen[y : y + height, x : x + width]
        search_hsv = cv2.cvtColor(search, cv2.COLOR_RGB2HSV)
        template_hsv = cv2.cvtColor(template, cv2.COLOR_RGB2HSV)
        match = find_template(
            cv2.inRange(search_hsv, lower, upper),
            cv2.inRange(template_hsv, lower, upper),
            threshold,
            reference_size=(ref_width, ref_height),
        )
        if match is None:
            return None
        return Match((x + match.center[0], y + match.center[1]), match.score)

    title = locate(title_template, _BATTLE_GUIDE_TITLE_REGION)
    if title is None:
        # 标题佐证：只在原样（蓝色前景掩膜）没过阈时追加，沿用本函数自己的阈值。
        # 「不再显示」按钮仍走下面的原检查，不被这条候选放宽。
        if content_pixels:
            with trace_reference_window(screen, screen, _BATTLE_GUIDE_TITLE_REGION) as pixels:
                size = (pixels.shape[1], pixels.shape[0])
                title = confirm_text_template(
                    pixels, title_template, (0, 0, *size),
                    _BATTLE_GUIDE_TITLE_LITERAL, size, threshold=threshold,
                )
        else:
            title = confirm_text_template(
                screen, title_template, _BATTLE_GUIDE_TITLE_REGION,
                _BATTLE_GUIDE_TITLE_LITERAL, _WATCH_STORY_REFERENCE_SIZE,
                threshold=threshold,
            )
    dont_show = locate(dont_show_template, _BATTLE_GUIDE_DONT_SHOW_REGION)
    if title is None or dont_show is None:
        return None
    return Match(dont_show.center, min(title.score, dont_show.score))


@contextmanager
def _story_button_window(screen: np.ndarray, render: np.ndarray | None):
    if render is None:
        yield screen, _WATCH_STORY_REGION, _WATCH_STORY_REFERENCE_SIZE, (0, 0)
        return
    with trace_reference_window(screen, render, _WATCH_STORY_REGION) as patch:
        size = patch.shape[1], patch.shape[0]
        yield patch, (0, 0, *size), size, _WATCH_STORY_REGION[:2]


def _watch_story_screen_region(screen, region, reference_size):
    sx = screen.shape[1] / reference_size[0]
    sy = screen.shape[0] / reference_size[1]
    x, y, w, h = region
    return round(x * sx), round(y * sy), round(w * sx), round(h * sy)


def _story_button_point(match: Match | None, origin: tuple[int, int]) -> Match | None:
    if match is None or origin == (0, 0):
        return match
    return Match((origin[0] + match.center[0], origin[1] + match.center[1]), match.score, match.scale)


def find_watch_story_button(
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float = 0.72,
    *,
    content_render: np.ndarray | None = None,
) -> Optional[Match]:
    """Find the white watch-story glyph without depending on stage artwork."""
    with _story_button_window(screen, content_render) as (pixels, region, reference_size, origin):
        match = _watch_story_button(pixels, region, reference_size, template, threshold)
        return _story_button_point(match, origin)


def _watch_story_button(screen, region, reference_size, template, threshold) -> Optional[Match]:
    x, y, width, height = _watch_story_screen_region(screen, region, reference_size)
    search_hsv = cv2.cvtColor(screen[y : y + height, x : x + width], cv2.COLOR_RGB2HSV)
    template_hsv = cv2.cvtColor(template, cv2.COLOR_RGB2HSV)
    lower = np.array([0, 0, 150])
    upper = np.array([179, 90, 255])
    match = find_template(
        cv2.inRange(search_hsv, lower, upper),
        cv2.inRange(template_hsv, lower, upper),
        threshold,
        reference_size=region[2:],
    )
    if match is None:
        return None
    return Match((x + match.center[0], y + match.center[1]), match.score)


def find_prepare_battle_button(
    screen: np.ndarray,
    primary_template: np.ndarray,
    updated_template: np.ndarray | tuple[np.ndarray, ...],
    threshold: float = 0.90,
    *,
    content_render: np.ndarray | None = None,
) -> Optional[Match]:
    """识别按钮白字；多个外观候选取最高有效分。

    PC 两套准备战斗外观交叉标定 1.0000 / 0.8515；各候选使用相同阈值。
    """
    with _story_button_window(screen, content_render) as (pixels, region, reference_size, origin):
        match = _prepare_battle_button(
            pixels, region, reference_size, primary_template, updated_template, threshold,
        )
        return _story_button_point(match, origin)


def _prepare_battle_button(
    screen, region, reference_size, primary_template, updated_template, threshold,
) -> Optional[Match]:
    x, y, width, height = _watch_story_screen_region(screen, region, reference_size)
    search_hsv = cv2.cvtColor(screen[y : y + height, x : x + width], cv2.COLOR_RGB2HSV)
    lower = np.array([0, 0, 150])
    upper = np.array([179, 90, 255])
    search_mask = cv2.inRange(search_hsv, lower, upper)
    updated = (
        (updated_template,)
        if isinstance(updated_template, np.ndarray)
        else tuple(updated_template)
    )
    matches = []
    for template in (primary_template, *updated):
        template_hsv = cv2.cvtColor(template, cv2.COLOR_RGB2HSV)
        match = find_template(
            search_mask,
            cv2.inRange(template_hsv, lower, upper),
            threshold,
            reference_size=region[2:],
        )
        if match is not None:
            matches.append(match)
    if matches:
        best = max(matches, key=lambda candidate: candidate.score)
        return Match((x + best.center[0], y + best.center[1]), best.score)
    # 平滑可能显出被覆盖按钮；要求同中心白描边 >=0.80 且平滑 >=0.95。
    for template in updated:
        foreground = find_best_template(
            screen, template, region, reference_size,
            mode=MATCH_MODE_WHITE_MASK,
        )
        if foreground is None or foreground.score < 0.80:
            continue
        candidate = find_template(
            screen, template, 0.95, region, reference_size,
            mode=MATCH_MODE_SMOOTH,
        )
        if candidate is not None and candidate.center == foreground.center:
            return candidate
    return None


def find_start_mission_button(
    screen: np.ndarray,
    primary_template: np.ndarray,
    updated_template: np.ndarray,
    threshold: float,
    region: tuple[int, int, int, int],
    reference_size: tuple[int, int],
    *,
    team_template: np.ndarray,
) -> Optional[Match]:
    """开战按钮支持橙底进行任务、绿底战斗开始及编队绿底进行任务。

    原样候选共用阈值，未过阈才使用限区精确文字及白掩膜。
    白掩膜阈值 0.85；橙底/编队/满员标定 0.919/0.897/0.898，关卡入口 0.523。

    ``team_template`` 是编队绿底进行任务那一档长相（共享素材，取自模拟器帧）：
    模拟器原样 1.0000、PC 原样 0.7920 不过阈但限区文字佐证 0.9601，
    全库 871 帧里只有队伍准备页过阈，故只进原样与文字佐证两级。
    """
    matches = []
    for template in (primary_template, updated_template, team_template):
        match = find_template(
            screen, template, threshold, region=region, reference_size=reference_size
        )
        if match is not None:
            matches.append(match)
    if matches:
        return max(matches, key=lambda candidate: candidate.score)
    # 原样未通过后限区精确文字佐证，再使用白掩膜。
    # 禁止在此 ROI 整片低通：准备战斗与进行任务形状相同，可能误认关卡入口。
    for template, literal in (
        (primary_template, "进行任务"),
        (updated_template, "战斗开始"),
        (team_template, "进行任务"),
    ):
        match = confirm_text_template(
            screen, template, region, literal, reference_size, threshold=threshold,
        )
        if match is not None:
            matches.append(match)
    if matches:
        return max(matches, key=lambda candidate: candidate.score)
    for template in (primary_template, updated_template):
        match = find_template(
            screen,
            template,
            0.85,
            region=region,
            reference_size=reference_size,
            mode=MATCH_MODE_WHITE_MASK,
        )
        if match is not None:
            matches.append(match)
    if matches:
        return max(matches, key=lambda candidate: candidate.score)
    # Fixed story teams can display the same green control with a different price badge.
    candidate = find_best_template(screen, updated_template, region, reference_size)
    if candidate is not None and candidate.score >= threshold - 0.02:
        return corroborate_text_candidate(screen, updated_template, region, "战斗开始", reference_size, candidate)
    return None


def find_story_skip_button(
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float = 0.65,
    *,
    content_render: np.ndarray | None = None,
) -> Optional[Match]:
    """Find the bright skip glyph without depending on story artwork."""
    ref_x, ref_y, ref_width, ref_height = _STORY_SKIP_REGION
    if content_render is None:
        scale_x = screen.shape[1] / _WATCH_STORY_REFERENCE_SIZE[0]
        scale_y = screen.shape[0] / _WATCH_STORY_REFERENCE_SIZE[1]
        x, y, width, height = (
            round(ref_x * scale_x),
            round(ref_y * scale_y),
            round(ref_width * scale_x),
            round(ref_height * scale_y),
        )
        search = screen[y : y + height, x : x + width]
    else:
        roi = frame_geometry.read_content_roi(content_render, _SKIP_CONTENT)
        search = roi.pixels
        x, y = roi.origin
        ref_width, ref_height = _SKIP_CONTENT.rect[2:]
        # The 160×115 capture surrounds the glyph with blank margins. At the
        # measured y=43 its full box starts above the screen. Keep the same
        # centre and all foreground pixels (rows 52–88) on both clients.
        if template.shape[:2] == (115, 160):
            template = template[16:-16]
    search_hsv = cv2.cvtColor(search, cv2.COLOR_RGB2HSV)
    template_hsv = cv2.cvtColor(template, cv2.COLOR_RGB2HSV)
    lower = np.array([0, 0, 120])
    upper = np.array([179, 70, 255])
    match = find_template(
        cv2.inRange(search_hsv, lower, upper),
        cv2.inRange(template_hsv, lower, upper),
        threshold,
        reference_size=(ref_width, ref_height),
    )
    if match is None:
        return None
    return Match((x + match.center[0], y + match.center[1]), match.score)


def find_story_skip_confirm(
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float = 0.80,
    *,
    content_render: np.ndarray | None = None,
) -> Optional[Match]:
    """Find the explicit story-skip confirmation button."""
    button_frame = screen
    button_region = _STORY_SKIP_CONFIRM_REGION
    button_reference = _WATCH_STORY_REFERENCE_SIZE
    if content_render is not None:
        button_frame = content_render
        button_reference = frame_geometry.RENDER_SIZE
        button_region = (850, 548, 600, 300)
    button = find_template(
        button_frame,
        template,
        threshold,
        region=button_region,
        reference_size=button_reference,
    )
    if button is None:
        return None
    # The same blue button is also used for paid shop refresh confirmations.
    prompt_frame = screen
    prompt_region = _STORY_SKIP_PROMPT_REGION
    prompt_reference = _WATCH_STORY_REFERENCE_SIZE
    if content_render is not None:
        prompt_frame = content_render
        prompt_reference = frame_geometry.RENDER_SIZE
        prompt_region = (595, 413, 815, 135)
    if any(
        find_exact_text(prompt_frame, prompt_region, prompt, prompt_reference)
        for prompt in ("确定要跳过故事吗？", "确定要跳过故事吗?")
    ):
        return button
    return None


class StoryState(Enum):
    STAGE = "stage"
    TEAM = "team"
    WAIT_SKIP_CONFIRM = "wait_skip_confirm"
    STORY_CUTSCENE = "story_cutscene"
    WAIT_BATTLE = "wait_battle"
    ACTIVE = "active"
    WAIT_RESULTS = "wait_results"
    WAIT_COMPLETE = "wait_complete"
    WAIT_NEXT_STAGE = "wait_next_stage"


class StageTooHard(StaminaExhausted):
    """FAILED 结算页代表正常业务停止；不重打，按公共收尾处理。"""

    stop_label = "本关挑战失败"


# 日志用画面名：state.value -> 中文画面描述
STATE_LABELS = {
    StoryState.STAGE: "关卡入口",
    StoryState.TEAM: "队伍选择",
    StoryState.WAIT_SKIP_CONFIRM: "跳过确认",
    StoryState.STORY_CUTSCENE: "剧情过场",
    StoryState.WAIT_BATTLE: "等待战斗",
    StoryState.ACTIVE: "战斗进行中",
    StoryState.WAIT_RESULTS: "等待结算",
    StoryState.WAIT_COMPLETE: "等待通关",
    StoryState.WAIT_NEXT_STAGE: "等待下一关",
}


def state_label(state: StoryState) -> str:
    return STATE_LABELS.get(state, state.value)


@dataclass(frozen=True)
class StoryAction(RouteAction):
    """主线动作；共享字段来自 RouteAction，常规构造由 _action 统一声明来源和目标。"""

    source_state: StoryState | None = None
    target_states: tuple[StoryState, ...] = ()


@dataclass(frozen=True)
class StoryTemplates:
    battle_guide_title: np.ndarray
    battle_guide_dont_show: np.ndarray
    watch_story: np.ndarray
    prepare_battle: np.ndarray
    # 两套准备战斗外观候选共用阈值；首张双端必需，PC 可追加第二张。
    prepare_battle_updated: tuple[np.ndarray, ...]
    select_team: np.ndarray
    start_mission: np.ndarray
    # 开战按钮另一外观，与进行任务模板使用同一阈值。
    start_mission_updated: np.ndarray
    # 编队绿底进行任务（固定队伍编成时的第三种长相），与上面两张同阈值。
    start_mission_team: np.ndarray
    # 不满员队伍：黄圈确认空位；管理队伍进入编队，列表加号激活放置，紫加号实际放人。
    # 紫加号优先于黄圈；每放一人需换英雄，不按次数盲点。
    team_manage: np.ndarray
    team_list_plus: np.ndarray
    team_slot_plus: np.ndarray
    skip: np.ndarray
    skip_confirm: np.ndarray
    auto_off: np.ndarray
    auto_on: np.ndarray
    reward: np.ndarray
    clear: np.ndarray
    results_confirm: np.ndarray
    complete: np.ndarray
    bonus_reward: np.ndarray
    next_stage: np.ndarray
    # 弹窗关闭标签仅定位，不承担页面判据；共享素材缺失时使用原匹配中心。
    complete_close: Optional[np.ndarray] = None
    # 战斗 FAILED 结算页判据。**PC-only，且复用月塔那张图**（同一套战败 UI，
    # 不另存第二份）。模拟器为 None ⇒ 整条 FAILED 分支不启用，行为零改动。
    # 只用于「打不过就正常收工」，不参与任何点击点。
    battle_failed: Optional[np.ndarray] = None
    threshold: float = 0.80
    stamina_popup: Optional[np.ndarray] = None
    stamina_material: Optional[np.ndarray] = None
    stamina_confirm: Optional[np.ndarray] = None
    quick_battle: QuickBattleDetector | None = None
    evidence: EvidenceProfile | None = None


def _load_prepare_battle_updated(template_dir) -> tuple[np.ndarray, ...]:
    """「准备战斗」按钮：主图必载，PC 的第二套渲染图存在才追加为候选。

    放在 ``pc/`` 子目录里，模拟器解析到的是共享路径下不存在的同名文件，
    ``is_file()`` 为假时只使用主图。
    """
    primary = load_template(str(template_dir / "prepare_battle_updated.png"))
    alt = template_dir / "prepare_battle_updated_alt.png"
    if not Path(alt).is_file():
        return (primary,)
    return (primary, load_template(str(alt)))


def _load_complete_close(template_dir) -> Optional[np.ndarray]:
    """「点击关闭」标签：文件存在才载入，否则返回 ``None``。

    图在共享层，两端共用；文件缺失时 ``complete`` 动作的点击点回落 ``match.center``。
    ``template_dir`` 可能是 ``TemplateDir``，``.is_file()`` 两种都适用。
    """
    candidate = template_dir / "complete_close.png"
    if not Path(candidate).is_file():
        return None
    return load_template(str(candidate))


def _load_battle_failed(template_dir) -> Optional[np.ndarray]:
    """双端复用月塔 FAILED 模板；同一失败页面只授权停止，不授权重打。

    白掩膜标定：主线正例 0.9811，386 张夹具反例最高 0.2748，
    38 张主线战斗/诊断反例最高 0.1888。保留独立构造器的缺图兼容。
    """
    candidate = template_dir.parent / "tower" / "battle_failed.png"
    if not Path(candidate).is_file():
        return None
    return load_template(str(candidate))


def build_story_templates(template_dir: Path) -> StoryTemplates:
    """主线模板。阈值只有模拟器基线一套；平台差异收敛到图片。"""
    evidence = build_story_evidence(template_dir)
    return StoryTemplates(
        battle_guide_title=load_template(str(template_dir / "battle_guide_title.png")),
        battle_guide_dont_show=load_template(
            str(template_dir / "battle_guide_dont_show.png")
        ),
        watch_story=load_template(str(template_dir / "watch_story.png")),
        prepare_battle=load_template(str(template_dir / "prepare_battle.png")),
        prepare_battle_updated=_load_prepare_battle_updated(template_dir),
        select_team=load_template(str(template_dir / "select_team.png")),
        start_mission=load_template(str(template_dir / "start_mission.png")),
        start_mission_updated=load_template(
            str(template_dir / "start_mission_updated.png")
        ),
        start_mission_team=load_template(
            str(template_dir / "start_mission_team.png")
        ),
        team_manage=load_template(str(template_dir / "team_manage.png")),
        team_list_plus=load_template(str(template_dir / "team_list_plus.png")),
        team_slot_plus=load_template(str(template_dir / "team_slot_plus.png")),
        skip=load_template(str(template_dir / "skip.png")),
        skip_confirm=load_template(str(template_dir / "skip_confirm.png")),
        auto_off=load_template(str(template_dir / "auto_off.png")),
        auto_on=load_template(str(template_dir / "auto_on.png")),
        reward=load_template(str(template_dir / "reward.png")),
        clear=load_template(str(template_dir / "clear.png")),
        results_confirm=load_template(str(template_dir / "results_confirm.png")),
        complete=load_template(str(template_dir / "complete.png")),
        bonus_reward=load_template(str(template_dir / "bonus_reward.png")),
        next_stage=load_template(str(template_dir / "next_stage.png")),
        # 「点击关闭」标签：文件存在才载入，否则 ``None``；两端共用同一张共享图。
        complete_close=_load_complete_close(template_dir),
        # 战败结算页：PC 复用月塔的 FAILED 图；模拟器为 None，整条分支不启用。
        battle_failed=_load_battle_failed(template_dir),
        **asdict(load_stamina_templates(template_dir)),
        quick_battle=load_simulator_quick_battle_detector(template_dir),
        threshold=evidence.atom("start_mission").threshold,
        evidence=evidence,
    )


class StoryStateMachine:
    """Story workflow in the game window's local coordinate space."""

    _THRESHOLDS = STORY_THRESHOLDS
    _REFERENCE_SIZE = STORY_REFERENCE_SIZE
    _REGIONS = STORY_REGIONS
    _BONUS_REWARD_CLOSE_OFFSET = (0, 312)
    _AUTO_CLICK_POINT = (1690, 96)
    # PC「完成故事」弹窗底部「点击关闭」标签的搜索区。模板 150×50，区域留足
    # 余量让它在 (965,770) 附近滑到真中心；实测该帧 1.0000 @ (965,770)。
    _COMPLETE_CLOSE_REGION = (820, 700, 270, 140)
    # 战斗 FAILED 结算页：居中的「FAILED」大字 + 上下装饰线，与月塔是同一套 UI。
    # region / 阈值 / 白掩膜口径三项必须与 evidence/tower.py::battle_failed 一致，
    # 否则「同一张图在两条路线上两个结论」。
    _BATTLE_FAILED_REGION = (950, 180, 700, 220)
    _BATTLE_FAILED_THRESHOLD = 0.88

    def __init__(
        self,
        templates: StoryTemplates,
        initial_state: StoryState = StoryState.STAGE,
        *,
        # Existing callers may still pass this keyword. Team configuration is shared.
        pc_rules: bool = False,
        story_cutscene: bool = False,
        content_pixels: bool = False,
    ) -> None:
        self.templates = templates
        self._content_pixels = content_pixels
        self.state = initial_state
        # 主线专属：点完跳过确认之后、战斗出现之前的那段纯演出没有任何可点锚点，
        # 认不出就停在 WAIT_SKIP_CONFIRM 干等到超时。开启后由 next_action 兜底拨到
        # STORY_CUTSCENE，交给主循环的状态超时表接管。默认 False ⇒ 其余复用主线的
        # 路线（补星 / 活动 / 支线）行为逐字节不变。
        self.story_cutscene = story_cutscene
        self._vision_profile = templates.evidence or build_story_evidence(
            Path(__file__).with_name("templates") / "story"
        )
        if templates.evidence is not None:
            self._REGIONS = {
                key: atom.region for key, atom in templates.evidence.atoms.items()
            }
            self._THRESHOLDS = {
                key: atom.threshold for key, atom in templates.evidence.atoms.items()
            }
        # 「点击关闭」是**纯点击目标**，不是证据原子（不参与判据），所以不能从
        # evidence 里取它的搜索区，要单独登记。
        # 只有载入 PC 专用模板才复制并追加这个搜索区；模拟器保留共享搜索区。
        if templates.complete_close is not None:
            self._REGIONS = dict(self._REGIONS)
            self._REGIONS["complete_close"] = self._COMPLETE_CLOSE_REGION
        self.auto_enabled = False
        self.auto_click_attempted = False
        self.battle_controls = BattleControls.TRANSITION
        self.completed_cycles = 0
        self.stamina_replenished = 0
        self.stamina_replenish_max: int | None = None
        # 体力预算由 Runner 按路线选项注入；默认「使用、不限」。
        self.stamina_budget = StaminaBudget()
        self._stamina_material_clicked = False
        self._stamina_purchase_pending = False
        self._confirmed_page = ""
        # 「接力」进来的落点；None = 本轮是正常从关卡入口开始的。Runner 靠它判断
        # 「局内接力」要不要跳过状态机直接把这一局交给战斗监督。
        self.resumed_from: Optional[StoryState] = None
        # 配队只在实际放置回执（紫加号消失）后增加计数。
        self._team_placements = 0
        # 点过几次列表顶端加号（= 向游戏问过几次「还有没有空位」）。
        self._team_asked = 0
        # 连续几次「问了却没有紫加号」。换过英雄后仍是 0 出 ⇒ 判定满员。
        self._team_empty_asks = 0
        # 放行「进行任务」的依据。**必须写进日志**，不许静默放行。
        self._team_release_reason = ""
        # 滑动前记下的英雄列表指纹；滑完拿它确认列表到底动没动（照搬英雄合成口径）。
        self._team_list_fp: Optional[str] = None
        # 上一个真正发出去的动作名，用来判断"刚放完一个人，该换英雄了"。
        self._team_last_action = ""
        # 同名配队动作连续发了几次；连续 2 次说明这一支在这页上行不通，放弃配队。
        self._team_same_count = 0

    def resume_from(self, state: StoryState) -> None:
        """接力保留当前业务进度，并重置战斗相关观测及自动开关账本。

        接力不是本轮新开战；从当前状态继续而非回大厅重打。
        """
        self.state = state
        self.resumed_from = state
        self.auto_enabled = False
        self.auto_click_attempted = False
        self.battle_controls = BattleControls.TRANSITION
        self._confirmed_page = ""

    def _confirm_page(self, page: str) -> None:
        self._confirmed_page = page

    # 这几个动作的落点已直接按原图物理像素给出，其余动作仍是旧参考画布坐标。
    _CONTENT_SOURCE_ACTIONS = frozenset({"skip", "skip_confirm", "team_scroll"})

    @property
    def _action_content_pixels(self) -> bool:
        return self._content_pixels

    def _capture_point(self, name: str, point: tuple[int, int]) -> tuple[int, int]:
        """把参考坐标动作点收口到当前坐标域；原图模式越界即拒绝下发。"""
        if not self._content_pixels or name in self._CONTENT_SOURCE_ACTIONS:
            return point
        physical = frame_geometry.to_render_point(point)
        if physical is None:
            raise UnrecognizedScreen("主线动作点落在游戏内容之外")
        return physical

    def _action(
        self,
        name: str,
        point: tuple[int, int],
        *,
        source_page: str,
        target_pages: tuple[str, ...],
        reason: str,
        target_states: tuple[StoryState, ...] = (),
        advance_any: bool = False,
    ) -> StoryAction:
        self._confirm_page(source_page)
        return StoryAction(
            name=name,
            point=self._capture_point(name, point),
            content_pixels=self._action_content_pixels,
            source_page=source_page,
            target_pages=target_pages,
            advance_any=advance_any,
            reason=reason,
            source_state=self.state,
            target_states=target_states,
        )

    def commit(self, action: StoryAction, target: StoryState) -> None:
        """Commit a declared target only after the runner has observed it stable."""
        if action.source_state is not None and action.source_state is not self.state:
            raise RuntimeError("主线转场来源状态已变化，拒绝提交旧动作")
        if target not in action.target_states:
            raise RuntimeError("主线转场目标不在动作契约中")
        self.state = target

    def action_clicked(self, action: StoryAction) -> None:
        """Record click-side effects that must not happen during action preview."""
        if action.name == "stamina_material":
            self._stamina_material_clicked = True
        elif action.name == "stamina_confirm":
            self._stamina_material_clicked = False
            self._stamina_purchase_pending = True
        elif action.name.startswith("team_"):
            # 配队是**多步点击**，每一步都要看上一脚踩在哪：同名连续出现说明
            # 这一支在这页上行不通（加号点了不冒紫加号 / 管理队伍点了不进编队）。
            if action.name == self._team_last_action:
                self._team_same_count += 1
            else:
                self._team_same_count = 0
            self._team_last_action = action.name

    @contextmanager
    def _search_window(self, screen: np.ndarray, box: tuple[int, int, int, int]):
        if not self._content_pixels:
            yield screen, box, self._REFERENCE_SIZE, (0, 0)
            return
        clipped = frame_geometry.visible_reference_region(box)
        with trace_reference_window(screen, screen, clipped) as pixels:
            size = (pixels.shape[1], pixels.shape[0])
            yield pixels, (0, 0, *size), size, clipped[:2]

    def _reference_match(self, match: Match | None, origin: tuple[int, int]) -> Match | None:
        result = _story_button_point(match, origin)
        if (
            self._content_pixels and result is not None
            and frame_geometry.to_render_point(result.center) is None
        ):
            return None
        return result

    def _locate(self, screen: np.ndarray, name: str):
        """Match only the expected local UI region; never the desktop."""
        geometry = {"content_render": screen} if self._content_pixels else {}
        if name == "watch_story":
            return find_watch_story_button(
                screen,
                self.templates.watch_story,
                self._THRESHOLDS["watch_story"],
                **geometry,
            )
        if name == "prepare_battle":
            return find_prepare_battle_button(
                screen,
                self.templates.prepare_battle,
                self.templates.prepare_battle_updated,
                self._THRESHOLDS["prepare_battle"],
                **geometry,
            )
        if name == "start_mission":
            with self._search_window(screen, self._REGIONS[name]) as (pixels, region, size, origin):
                match = find_start_mission_button(
                    pixels, self.templates.start_mission, self.templates.start_mission_updated,
                    self._THRESHOLDS.get(name, self.templates.threshold), region, size,
                    team_template=self.templates.start_mission_team,
                )
            match = self._reference_match(match, origin)
            # 战斗指南覆盖层优先；底层开战按钮不得用作开战或接力证据。
            if match is not None and self._locate(screen, "battle_guide_title") is not None:
                return None
            return match
        if name == "skip":
            return find_story_skip_button(
                screen,
                self.templates.skip,
                self._THRESHOLDS["skip"],
                **geometry,
            )
        if name == "skip_confirm":
            return find_story_skip_confirm(
                screen,
                self.templates.skip_confirm,
                self._THRESHOLDS["skip_confirm"],
                **geometry,
            )
        atom = self._vision_profile.atoms.get(name)
        template = getattr(self.templates, name)
        if self._content_pixels and name in ("auto_off", "auto_on"):
            template = visible_auto_glyph(template)
        threshold = self._THRESHOLDS.get(name, self.templates.threshold)
        with self._search_window(screen, self._REGIONS[name]) as (pixels, region, size, origin):
            if atom is not None and (atom.strict_native or self._vision_profile.strict_native):
                local_atom = (
                    replace(atom, region=region, reference_size=size, prefer_content_view=False)
                    if self._content_pixels else atom
                )
                match = read_profile_atom(pixels, local_atom, template).candidate
            else:
                match = locate_with_fallback(
                    name, pixels, template, threshold, region=region, reference_size=size,
                )
                if match is None and atom is not None and atom.title_literal:
                    match = confirm_text_template(
                        pixels, template, region, atom.title_literal, size, threshold=threshold,
                    )
        return self._reference_match(match, origin)

    def _scaled_region(self, screen: np.ndarray, name: str) -> tuple[int, int, int, int]:
        scale_x = screen.shape[1] / self._REFERENCE_SIZE[0]
        scale_y = screen.shape[0] / self._REFERENCE_SIZE[1]
        x, y, width, height = self._REGIONS[name]
        return (
            round(x * scale_x), round(y * scale_y),
            round(width * scale_x), round(height * scale_y),
        )

    def _scaled_point(
        self, screen: np.ndarray, point: tuple[int, int]
    ) -> tuple[int, int]:
        if self._content_pixels:
            return point
        return (
            round(point[0] * screen.shape[1] / self._REFERENCE_SIZE[0]),
            round(point[1] * screen.shape[0] / self._REFERENCE_SIZE[1]),
        )

    # 黄圈为队伍空位的可见证据；不满员时先处理编队。
    _TEAM_MAX_PLACEMENTS = 4
    _TEAM_SCROLL_POINT = (1550, 588)
    # 英雄列表指纹区（参考画布坐标）。取列表主体，避开顶部滚动公告与底部按钮。
    _TEAM_LIST_FP_ZONE = (1420, 220, 430, 560)
    # 「问了没紫加号」连续几次就判定满员。第一次允许是判据抖动（加号点了画面还没刷），
    # 换过英雄（滚动一格）之后再一次仍没有，才算真的没位置。
    _TEAM_EMPTY_ASKS_TO_STOP = 2

    def _read_reference_crop(self, screen: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
        if self._content_pixels:
            roi = frame_geometry.render_roi_for_legacy_region(screen, box, clip_reference=True)
            return roi.pixels if roi is not None else screen[:0, :0]
        x, y, width, height = _watch_story_screen_region(screen, box, self._REFERENCE_SIZE)
        return screen[y:y + height, x:x + width]

    def _team_ring_ratio(self, screen: np.ndarray) -> float:
        """阵型区「黄色高亮」像素占比。

        实测（1982×1132）：3 个空位 3.35% / 2 个 2.66% / 1 个 1.37% /
        满员全蓝圈 0.18%。阈值 0.8% 卡在满员与最稀疏空位之间。
        """
        area = self._read_reference_crop(screen, TEAM_RING_REGION)
        if area.size == 0:
            return 0.0
        r = area[:, :, 0].astype(np.int16)
        g = area[:, :, 1].astype(np.int16)
        b = area[:, :, 2].astype(np.int16)
        mask = (r > 190) & (g > 160) & (b < 150) & (r - b > 70)
        return float(mask.mean())

    def _team_slot_point(self, screen: np.ndarray) -> Optional[tuple[int, int]]:
        """空位上最早（最靠上）的那颗紫加号。用户口径：从上到下依次放人。"""
        with self._search_window(screen, self._REGIONS["team_slot_plus"]) as (pixels, region, size, origin):
            matches = find_all_templates(
                pixels, self.templates.team_slot_plus,
                self._THRESHOLDS.get("team_slot_plus", self.templates.threshold),
                region=region, reference_size=size, min_gap=80,
            )
        if not matches:
            return None
        top = self._reference_match(min(matches, key=lambda m: m.center[1]), origin)
        return top.center if top is not None else None

    def _team_guard_blocked(self, name: str) -> bool:
        """同一个配队动作连续第 3 次被要求发出 ⇒ 这一支在这页上行不通。

        同一配队动作连续达到请求上限时，退出补人分支，进入任务流程。
        """
        if name != self._team_last_action:
            return False
        return self._team_same_count >= 2

    def _team_action(
        self, name: str, point: tuple[int, int], reason: str
    ) -> Optional[StoryAction]:
        """配队动作统一走这里：不换页，出口仍是「队伍准备」。"""
        if self._team_guard_blocked(name):
            return None
        return self._action(
            name,
            point,
            source_page="队伍准备",
            target_pages=("队伍准备",),
            reason=reason,
        )

    def _team_list_fingerprint(self, screen: np.ndarray) -> str:
        """英雄列表的灰度指纹：滑动之后用它确认列表**真的动了**。

        高斯模糊降低立绘和粒子噪声，随后量化缩略图并取 SHA-1 前 8 位。
        只有指纹变化才确认滑动生效，不把滚到列表边界后的输入当成列表移动。
        """
        zone = self._read_reference_crop(screen, self._TEAM_LIST_FP_ZONE)
        if zone.size == 0:
            return ""
        gray = cv2.cvtColor(zone, cv2.COLOR_RGB2GRAY)
        gray = cv2.GaussianBlur(gray, (11, 11), 0)
        small = cv2.resize(gray, (8, 12), interpolation=cv2.INTER_AREA)
        return hashlib.sha1((small // 32).astype(np.uint8).tobytes()).hexdigest()[:8]

    def _team_ready(self, reason: str) -> None:
        """判定这一队可以开打：记下依据并清账，供下一关重新从零问起。"""
        self._team_release_reason = reason
        self._team_placements = 0
        self._team_asked = 0
        self._team_empty_asks = 0
        self._team_last_action = ""
        self._team_list_fp = None

    def _team_scroll_action(
        self, screen: np.ndarray, reason: str
    ) -> Optional[StoryAction]:
        """发一次「换下一个英雄」：动作发出前先记下列表指纹，滑完用它验收。"""
        start = self._TEAM_SCROLL_POINT
        if not self._content_pixels:
            start = (start[0], start[1] + frame_geometry.LEGACY_TOP)
        action = self._team_action("team_scroll", start, reason)
        if action is not None:
            self._team_list_fp = self._team_list_fingerprint(screen)
        return action

    def _configure_team(self, screen: np.ndarray) -> Optional[StoryAction]:
        """按空位、英雄列表及放置回执补充队伍。

        紫加号优先于黄圈；黄圈闪烁占比标定 1.3%~5.3%。
        每放一人换英雄；满员判断和有界放行理由由当前分支给出。
        返回 None 时调用方可继续进行任务，理由见 _team_release_reason。
        """
        self._team_release_reason = ""

        # ① 紫加号在：一定有位置，先放人（这一条压过黄圈占比）
        slot = self._team_slot_point(screen)
        if slot is not None:
            self._team_empty_asks = 0
            self._team_list_fp = None
            ratio = self._team_ring_ratio(screen)
            return self._team_action(
                "team_slot_plus",
                slot,
                f"空位紫加号已出现（黄圈占比 {ratio:.2%}），放第 "
                f"{self._team_placements + 1} 个英雄",
            )

        # 黄圈消失时放行，不受先前询问次数限制；满员实测占比 0.17%。
        ratio = self._team_ring_ratio(screen)
        if ratio < TEAM_RING_MIN_RATIO:
            if self._team_asked == 0:
                self._team_ready(f"进场时阵型区没有黄圈（占比 {ratio:.2%}）")
            else:
                self._team_ready(
                    f"补完 {self._team_placements} 人后黄圈已全部消失"
                    f"（占比 {ratio:.2%}）"
                )
            return None

        # ①.5 刚跑完一次滑动：先确认列表**真的动了**（口径同英雄合成的翻卡确认）。
        # 指纹没变 = 滚不动/已到底，换不出新英雄，再点加号也只是原地打转。
        if self._team_list_fp is not None:
            if self._team_list_fingerprint(screen) == self._team_list_fp:
                raise RuntimeError(
                    "滑动后未确认列表移动，阵型区仍显示待调整标记；未开始战斗"
                )
            self._team_list_fp = None

        # ② 刚点完顶端加号却没有紫加号 ⇒ 这个英雄已经在队伍里，换人再问
        if self._team_last_action == "team_list_plus":
            self._team_empty_asks += 1
            if self._team_empty_asks >= self._TEAM_EMPTY_ASKS_TO_STOP:
                self._team_ready(
                    f"换过英雄后顶端加号仍不出紫加号（连续 "
                    f"{self._team_empty_asks} 次），判定没有空位"
                )
                return None
            return self._team_scroll_action(
                screen,
                f"第 {self._team_empty_asks} 次问询没有紫加号，下移一格换下一个英雄",
            )

        # ③ 刚放上去一个：先换英雄，否则同一颗加号不会再出紫加号
        if self._team_last_action == "team_slot_plus":
            self._team_placements += 1
            return self._team_scroll_action(
                screen,
                f"已补 {self._team_placements} 人，下移一格换下一个英雄",
            )

        if self._team_placements >= self._TEAM_MAX_PLACEMENTS:
            self._team_ready(f"已补 {self._team_placements} 人，达到硬上限")
            return None

        plus = self._locate(screen, "team_list_plus")
        if plus is not None:
            self._team_asked += 1
            return self._team_action(
                "team_list_plus",
                plus.center,
                f"第 {self._team_asked} 次点顶端加号（黄圈占比 {ratio:.2%}），"
                "确认还有没有空位",
            )

        manage = self._locate(screen, "team_manage")
        if manage is not None:
            return self._team_action(
                "team_manage",
                manage.center,
                "左下角「管理队伍」已识别，进入编队",
            )

        self._team_ready("队伍页未识别到可用的管理队伍或顶端加号入口")
        return None

    def _dark_manual_corroborated(self, screen: np.ndarray) -> bool:
        # This is called only after detecting every manual skill ring. A real
        # auto-off glyph on the same frame is necessary, but cannot override a
        # settled outcome, business modal, or foreground story screen.
        if self._locate(screen, "auto_off") is None:
            return False
        return self._battle_failed(screen) is None and not any(
            self._locate(screen, name) is not None
            for name in (
                "clear", "reward", "results_confirm", "complete", "bonus_reward",
                "battle_guide_title", "stamina_popup", "skip_confirm", "skip",
                "prepare_battle", "start_mission",
            )
        )

    def observe_battle_controls(self, screen: np.ndarray) -> BattleControls:
        if self._content_pixels:
            return observe_battle_controls_content(
                screen, dark_manual_corroboration=lambda: self._dark_manual_corroborated(screen),
            )
        return observe_battle_controls(screen)

    def _battle_visible(self, screen: np.ndarray) -> bool:
        if self._content_pixels:
            return (
                self.observe_battle_controls(screen) is not BattleControls.TRANSITION
                or battle_scene_visible_content(screen)
            )
        return battle_scene_visible(screen)

    def _pre_battle(self, screen: np.ndarray, start: Match | None):
        detector = self.templates.quick_battle
        if self._content_pixels and detector is not None:
            return detector.observe(screen, normal_start=start, content_pixels=True)
        return observe_pre_battle(detector, screen, normal_start=start)

    def _battle_failed(self, screen: np.ndarray) -> Optional[Match]:
        """战败结算页判据。**只有一份实现**，监督 / 状态机 / 接力三处共用。

        两端正常装配共享同一模板。独立构造的旧测试对象允许不带该模板；
        """
        template = self.templates.battle_failed
        if template is None:
            return None
        with self._search_window(screen, self._BATTLE_FAILED_REGION) as (pixels, region, size, origin):
            match = locate_with_fallback(
                "battle_failed", pixels, template, self._BATTLE_FAILED_THRESHOLD,
                region=region, reference_size=size, mode=MATCH_MODE_WHITE_MASK,
            )
        return self._reference_match(match, origin)

    def observe_battle(
        self,
        screen: np.ndarray,
        previous_screen: np.ndarray | None,
    ) -> BattleObservation:
        controls = self.observe_battle_controls(screen)
        auto_match = self._locate(screen, "auto_off")
        auto_score = "无" if auto_match is None else f"{auto_match.score:.4f}"
        resolved = (
            controls if self._content_pixels else resolve_auto_state(controls, auto_match is not None)
        )
        auto_state = _AUTO_STATE_BY_CONTROLS[resolved]
        auto_evidence = f"布局={controls.value} 自动关图标={auto_score}"
        # 布局是强证据，图标只在布局未知时补证；两端采用同一优先级。
        if resolved is not controls:
            auto_evidence += " 来源=右上角自动关闭图标"
        stamina_popup = (
            self._locate(screen, "stamina_popup")
            if self.templates.stamina_popup is not None
            else None
        )
        start = self._locate(screen, "start_mission")
        pre_battle = self._pre_battle(screen, start)
        battle_guide = find_battle_guide_dont_show(
            screen,
            self.templates.battle_guide_title,
            self.templates.battle_guide_dont_show,
            self._THRESHOLDS["battle_guide_title"],
            **({"content_pixels": True} if self._content_pixels else {}),
        )
        allowed_action = (
            ("dismiss-battle-guide-warning", battle_guide.center)
            if battle_guide is not None
            else None
        )
        if allowed_action is None:
            for action_name in ("skip_confirm", "skip", "watch_story"):
                match = self._locate(screen, action_name)
                if match is not None:
                    allowed_action = (action_name, match.center)
                    break
        if allowed_action is None:
            if (
                pre_battle.mode is PreBattleMode.QUICK
                and pre_battle.switch_point is not None
            ):
                allowed_action = (
                    "switch-to-normal-battle",
                    pre_battle.switch_point,
                )
            elif (
                pre_battle.mode is PreBattleMode.NORMAL
                and start is not None
                and stamina_popup is None
            ):
                # 体力不足弹窗压在上面时零开战：此时「开始战斗」要么被弹窗吞掉，
                # 要么（PC 半透明遮罩）直接按在弹窗后面的按钮上。体力补给由上层处理。
                allowed_action = ("start_mission", start.center)
        if allowed_action is not None:
            name, point = allowed_action
            allowed_action = (name, self._capture_point(name, point))
        progressing = (
            auto_state is AutoBattleState.AUTO
            and (meaningful_change_content if self._content_pixels else meaningful_change)(previous_screen, screen)
        )
        battle_visible = (
            controls is not BattleControls.TRANSITION or battle_scene_visible_content(screen)
            if self._content_pixels else self._battle_visible(screen)
        )
        result_visible = any(
            self._locate(screen, name) is not None
            for name in ("reward", "clear", "results_confirm")
        )
        if not result_visible and not battle_visible:
            # 无其他结果或战斗证据时补判 FAILED；真实战斗帧不重复匹配。
            result_visible = self._battle_failed(screen) is not None
        # 只有手动状态才允许提供开关坐标，AUTO/UNKNOWN 均不授权点击。
        auto_point = (
            (auto_match.center if auto_match is not None
             else self._scaled_point(screen, self._AUTO_CLICK_POINT))
            if auto_state is AutoBattleState.MANUAL else None
        )
        return BattleObservation(
            pre_battle_visible=pre_battle.mode is not PreBattleMode.UNKNOWN,
            battle_visible=battle_visible,
            result_visible=result_visible,
            frame_valid=(valid_game_frame_content if self._content_pixels else valid_game_frame)(screen),
            auto_state=auto_state,
            auto_point=None if auto_point is None else self._capture_point("enable_auto", auto_point),
            content_pixels=self._action_content_pixels,
            business_progress=progressing,
            allowed_action=allowed_action,
            pre_battle_business_visible=stamina_popup is not None,
            auto_evidence=auto_evidence,
        )

    def _action_point(self, screen: np.ndarray, name: str, match: Match) -> tuple[int, int]:
        # 通关提示判据不变；关闭标签存在时优先取其位置，否则回落原匹配中心。
        if name == "complete" and self.templates.complete_close is not None:
            close = self._locate(screen, "complete_close")
            if close is not None:
                return close.center
        if name != "bonus_reward":
            return match.center
        scale_y = 1.0 if self._content_pixels else screen.shape[0] / self._REFERENCE_SIZE[1]
        return match.center[0], match.center[1] + round(self._BONUS_REWARD_CLOSE_OFFSET[1] * scale_y)

    def _handle_stamina(self, screen: np.ndarray) -> Optional[StoryAction]:
        """体力不足时用生命之叶补充；达到上限后抛 StaminaExhausted 干净收尾。

        与狗粮共用两段式决策（stamina.py），主线独有：
        补充次数上限、确认按钮未渲染时等待（返回 None）而非报错。
        """
        if self.templates.stamina_popup is None:
            return None
        if self._locate(screen, "stamina_popup") is None:
            self._stamina_material_clicked = False
            if self._stamina_purchase_pending:
                self.stamina_replenished += 1
                self.stamina_budget.consume()
                self._stamina_purchase_pending = False
            return None
        if self.stamina_budget.exhausted:
            raise StaminaExhausted(self.stamina_budget.player_usage())
        if (
            self.templates.stamina_material is None
            or self.templates.stamina_confirm is None
        ):
            raise RuntimeError("体力弹窗已出现但缺少生命之叶补充模板")
        decision = next_stamina_decision(
            screen, self._locate, material_clicked=self._stamina_material_clicked
        )
        if decision.status == "material":
            return self._action(
                "stamina_material",
                decision.point,
                source_page="体力弹窗",
                target_pages=("体力弹窗（生命之叶已选中）",),
                reason="体力弹窗与生命之叶选项已识别",
            )
        if decision.status == "waiting":
            return None
        return self._action(
            "stamina_confirm",
            decision.point,
            source_page="体力弹窗（生命之叶已选中）",
            target_pages=("队伍准备", "快速战斗", "战斗中"),
            reason="生命之叶选中且购买确认按钮已识别",
        )

    def next_action(self, screen: np.ndarray) -> Optional[StoryAction]:
        # 战败优先于状态分派；正常退出，不重打，由公共安全收尾处理。
        if self._battle_failed(screen) is not None:
            raise StageTooHard("本关挑战失败（识别到战败结算）")
        stamina_action = self._handle_stamina(screen)
        if stamina_action is not None:
            return stamina_action

        if self.state is StoryState.TEAM:
            pre_battle = self._pre_battle(screen, self._locate(screen, "start_mission"))
            if (
                pre_battle.mode is PreBattleMode.QUICK
                and pre_battle.switch_point is not None
            ):
                return self._action(
                    "switch_to_normal_battle",
                    pre_battle.switch_point,
                    source_page="快速战斗",
                    target_pages=("队伍准备",),
                    reason="快速战斗按钮与切换按钮同时成立",
                    target_states=(StoryState.TEAM,),
                )

        checks = [
            (
                "reward",
                "奖励结算",
                # 战后可能继续播放剧情，属于有效结算出口。
                ("剧情播放", "通关结算", "结算确认"),
                StoryState.WAIT_RESULTS,
                (StoryState.WAIT_RESULTS, StoryState.ACTIVE),
                "奖励按钮位于结算页",
            ),
            (
                "clear",
                "通关结算",
                ("剧情播放", "结算确认", "通关提示"),
                StoryState.WAIT_RESULTS,
                (StoryState.WAIT_RESULTS, StoryState.WAIT_COMPLETE, StoryState.ACTIVE),
                "通关结算主体已识别",
            ),
            (
                "results_confirm",
                "结算确认",
                ("剧情播放", "通关提示", "额外奖励", "下一关入口", "剧情关卡入口"),
                StoryState.WAIT_RESULTS,
                (StoryState.WAIT_COMPLETE, StoryState.WAIT_NEXT_STAGE, StoryState.ACTIVE, StoryState.STAGE),
                "结算确认按钮位于底部确认区",
            ),
            (
                "complete",
                "通关提示",
                ("额外奖励", "下一关入口", "关卡入口", "剧情关卡入口"),
                StoryState.WAIT_COMPLETE,
                (StoryState.WAIT_NEXT_STAGE, StoryState.STAGE),
                "通关提示主体已识别",
            ),
            (
                "bonus_reward",
                "额外奖励",
                ("下一关入口", "关卡入口", "剧情关卡入口"),
                StoryState.WAIT_NEXT_STAGE,
                (StoryState.WAIT_NEXT_STAGE, StoryState.STAGE),
                "额外奖励弹窗已识别",
            ),
            # 跳过确认可直接进入通关提示、通关结算或结算确认；按实际目标验收。
            (
                "skip_confirm",
                "跳过确认",
                (
                    "剧情播放",
                    "战斗中",
                    "关卡入口",
                    "剧情关卡入口",
                    "通关提示",
                    "通关结算",
                    "结算确认",
                ),
                StoryState.WAIT_SKIP_CONFIRM,
                (
                    StoryState.ACTIVE,
                    StoryState.STAGE,
                    StoryState.WAIT_COMPLETE,
                    StoryState.WAIT_RESULTS,
                ),
                "跳过确认按钮已识别",
            ),
            (
                "skip",
                "剧情播放",
                ("跳过确认", "战斗中", "关卡入口", "剧情关卡入口"),
                StoryState.ACTIVE,
                (StoryState.WAIT_SKIP_CONFIRM, StoryState.ACTIVE, StoryState.STAGE),
                "剧情右上角跳过按钮已识别",
            ),
            (
                "watch_story",
                "剧情关卡入口",
                ("剧情播放", "跳过确认", "关卡入口", "战斗中"),
                StoryState.STAGE,
                (StoryState.WAIT_SKIP_CONFIRM, StoryState.ACTIVE, StoryState.STAGE),
                "关卡入口的观看剧情按钮已识别",
            ),
            (
                "select_team",
                "助手选择",
                ("队伍准备", "快速战斗"),
                StoryState.TEAM,
                (StoryState.TEAM,),
                "助手选择页的确认按钮已识别",
            ),
            (
                "start_mission",
                "队伍准备",
                ("战斗中", "体力弹窗"),
                StoryState.TEAM,
                (StoryState.WAIT_BATTLE,),
                "普通战斗开始按钮已识别",
            ),
        ]
        for name, source_page, targets, source_state, target_states, reason in checks:
            match = self._locate(screen, name)
            if match is not None:
                previous_state = self.state
                if (
                    name == "watch_story"
                    and previous_state
                    in (StoryState.WAIT_COMPLETE, StoryState.WAIT_NEXT_STAGE)
                ):
                    self.completed_cycles += 1
                self.state = source_state
                if name in ("select_team", "start_mission", "watch_story"):
                    self.auto_enabled = False
                if name == "start_mission":
                    self.auto_click_attempted = False
                    self.battle_controls = BattleControls.TRANSITION
                    # 进「进行任务」之前先确认队伍有没有空位：故事关卡会给一支
                    # 不满员的预设队伍，空位上是会闪的黄色光圈；这种页面上直接点
                    # 「进行任务」游戏不给反应（实测连点 4 次画面不动）。
                    team_action = self._configure_team(screen)
                    if team_action is not None:
                        return team_action
                    if self._team_release_reason:
                        # 放行必须留痕：凭什么认定这一队可以开打，写进同一行日志。
                        reason = (
                            f"{reason}；队伍放行依据={self._team_release_reason}"
                        )
                return self._action(
                    name,
                    self._action_point(screen, name, match),
                    source_page=source_page,
                    target_pages=targets,
                    reason=reason,
                    target_states=target_states,
                )
        match = self._locate(screen, "prepare_battle")
        if match is not None:
            if self.state in (StoryState.WAIT_COMPLETE, StoryState.WAIT_NEXT_STAGE):
                self._confirm_page("关卡入口")
                self.completed_cycles += 1
                self.state = StoryState.STAGE
                return None
            self.state = StoryState.STAGE
            self.auto_enabled = False
            self.auto_click_attempted = False
            self.battle_controls = BattleControls.TRANSITION
            return self._action(
                "prepare_battle",
                match.center,
                source_page="关卡入口",
                target_pages=("助手选择", "队伍准备", "快速战斗", "剧情播放", "战斗中"),
                reason="关卡入口的准备战斗按钮已识别",
                target_states=(StoryState.TEAM,),
            )
        if self.state in (
            StoryState.WAIT_SKIP_CONFIRM,
            StoryState.WAIT_BATTLE,
            StoryState.ACTIVE,
        ):
            self.battle_controls = self.observe_battle_controls(screen)
            if self.battle_controls == BattleControls.AUTO_CONTROLS:
                self.state = StoryState.ACTIVE
                self.auto_enabled = True
                self._confirm_page("战斗中")
                return None
            if self.battle_controls == BattleControls.MANUAL_CONTROLS:
                self.state = StoryState.WAIT_BATTLE
                self.auto_enabled = False
                match = self._locate(screen, "auto_off")
                point = (
                    match.center
                    if match is not None
                    else self._scaled_point(screen, self._AUTO_CLICK_POINT)
                )
                return self._action(
                    "enable_auto",
                    point,
                    # 页面身份必须与前一动作目标一致，自动状态另写 reason。
                    source_page="战斗中",
                    target_pages=("战斗中",),
                    reason="战斗头像布局与自动关闭图标已识别",
                    target_states=(StoryState.ACTIVE,),
                )
        if self.state == StoryState.WAIT_NEXT_STAGE:
            match = self._locate(screen, "bonus_reward")
            if match is not None:
                return self._action(
                    "bonus_reward",
                    self._action_point(screen, "bonus_reward", match),
                    source_page="额外奖励",
                    target_pages=("下一关入口", "关卡入口", "剧情关卡入口"),
                    reason="额外奖励弹窗已识别",
                    target_states=(StoryState.WAIT_NEXT_STAGE, StoryState.STAGE),
                )
            match = self._locate(screen, "next_stage")
            if match is not None:
                self._confirm_page("下一关入口")
                self.completed_cycles += 1
                self.state = StoryState.STAGE
                return None

        if self.state == StoryState.WAIT_COMPLETE:
            # Recovery: the screen may have already advanced to the map or is
            # showing a bonus popup. Try forward templates instead of dead-
            # ending on the (possibly stale) complete button.
            match = self._locate(screen, "bonus_reward")
            if match is not None:
                self.state = StoryState.WAIT_NEXT_STAGE
                return self._action(
                    "bonus_reward",
                    self._action_point(screen, "bonus_reward", match),
                    source_page="额外奖励",
                    target_pages=("下一关入口", "关卡入口", "剧情关卡入口"),
                    reason="通关后的额外奖励弹窗已识别",
                    target_states=(StoryState.WAIT_NEXT_STAGE, StoryState.STAGE),
                )
            match = self._locate(screen, "next_stage")
            if match is not None:
                self._confirm_page("下一关入口")
                self.completed_cycles += 1
                self.state = StoryState.STAGE
                return None
            match = self._locate(screen, "prepare_battle")
            if match is not None:
                self._confirm_page("关卡入口")
                self.state = StoryState.TEAM
                self.auto_enabled = False
                return self._action(
                    "prepare_battle",
                    match.center,
                    source_page="关卡入口",
                    target_pages=("助手选择", "队伍准备", "快速战斗", "剧情播放", "战斗中"),
                    reason="通关后已回到下一关入口",
                    target_states=(StoryState.TEAM,),
                )

        self._confirmed_page = ""
        if self.story_cutscene and self.state in (
            StoryState.WAIT_SKIP_CONFIRM,
            StoryState.STORY_CUTSCENE,
        ):
            self.state = StoryState.STORY_CUTSCENE
            return None
        # The stamina dialog may be recognized while its next action is not
        # available. It is not an unknown page eligible for a generic close.
        failure = (UnrecognizedScreen if self.templates.stamina_popup is not None
                   and self._locate(screen, "stamina_popup") is not None else UnknownPage)
        raise failure(f"主线画面[{state_label(self.state)}]未识别")

    def preview(self, screen: np.ndarray):
        """Observe a frame without committing optimistic state changes."""

        snapshot = (
            self.state,
            self.auto_enabled,
            self.auto_click_attempted,
            self.battle_controls,
            self.completed_cycles,
            self.stamina_replenished,
            self.stamina_budget.used,
            self._stamina_material_clicked,
            self._stamina_purchase_pending,
            self._confirmed_page,
            # 预览必须完整恢复配队账本及动作状态，不能泄漏试算副作用。
            self._team_placements,
            self._team_asked,
            self._team_empty_asks,
            self._team_last_action,
            self._team_same_count,
            self._team_release_reason,
            self._team_list_fp,
        )
        try:
            action = self.next_action(screen)
            outcome = (self.state, self.completed_cycles)
            return action, outcome
        finally:
            (
                self.state,
                self.auto_enabled,
                self.auto_click_attempted,
                self.battle_controls,
                self.completed_cycles,
                self.stamina_replenished,
                self.stamina_budget.used,
                self._stamina_material_clicked,
                self._stamina_purchase_pending,
                self._confirmed_page,
                self._team_placements,
                self._team_asked,
                self._team_empty_asks,
                self._team_last_action,
                self._team_same_count,
                self._team_release_reason,
                self._team_list_fp,
            ) = snapshot


# 导航页面名「主线入口」（= `navigation.page_label("story_ready")`）。
# 站在这一页上说明已经在主线里了，只差「准备战斗」一步，不用再回大厅重进。
STORY_ENTRY_PAGE = "story_ready"





# 「接力」探测顺序 —— **顺序即优先级**，不能改。每项是（锚点名, 落点状态, 中文页面名）。
#
# 三条铁律都是夹具实测逼出来的：
#
# 1. **局内排第一**（它不走锚点，看 `battle_scene_visible`）：已经在打的那一局必须最先
#    接手。战斗画面里 `auto_off` 能到 0.9857（`battle_variant`）、结算类锚点也会零星命中，
#    先认锚点就可能把「已经在打」错认成某个结算页。反过来万一某个结算帧被认成局内也不亏：
#    战斗监督进循环第一件事就是连续两帧判 `result_visible`，认出来直接以 RESULT_REACHED
#    收尾，奖励不会丢。
# 2. **关卡入口（`prepare_battle` / `watch_story`）排在 `next_stage` 前面**：
#    两者会**同时出现在关卡入口页**上（实测 `next_stage.png` 上 prepare_battle=0.9793、
#    `stage.png` 上 next_stage=0.9352）。若先判 next_stage，关卡入口会被拨成
#    「等待下一关」—— 而 `next_action` 在 WAIT_NEXT_STAGE 下碰到 `prepare_battle`
#    只记轮次、**不点击**（见 next_action 里那段 recovery 分支），结果是原地干等到
#    45 秒超时再触发回大厅。先判关卡入口就落成 STAGE，正常点准备战斗。
# 3. **`complete` 排在 `next_stage` 前面**：通关提示页上两者同时可见
#    （实测 complete=1.0000、next_stage=0.9780），先判 complete 才会拨成 WAIT_COMPLETE。
#
# 其余各项在夹具上互斥，相对顺序不影响结果；按「流程先后」排只是方便读。
_STORY_RESUME_ORDER: tuple[tuple[str, StoryState, str], ...] = (
    ("prepare_battle", StoryState.STAGE, "关卡入口"),
    ("watch_story", StoryState.STAGE, "剧情关卡入口"),
    ("start_mission", StoryState.TEAM, "队伍准备"),
    ("select_team", StoryState.TEAM, "助手选择"),
    ("skip_confirm", StoryState.WAIT_SKIP_CONFIRM, "跳过确认"),
    ("skip", StoryState.ACTIVE, "剧情播放"),
    ("complete", StoryState.WAIT_COMPLETE, "通关提示"),
    ("bonus_reward", StoryState.WAIT_NEXT_STAGE, "额外奖励"),
    ("results_confirm", StoryState.WAIT_RESULTS, "结算确认"),
    ("clear", StoryState.WAIT_RESULTS, "通关结算"),
    ("reward", StoryState.WAIT_RESULTS, "奖励结算"),
    ("next_stage", StoryState.WAIT_NEXT_STAGE, "下一关入口"),
)


def detect_resume_point(
    machine: "StoryStateMachine",
    screen: np.ndarray,
    *,
    observed_page: Optional[str] = None,
) -> Optional[ResumePoint]:
    """主线开局接力：认出用户停在主线一环里的哪一页。

    识别不到返回 None，调用方回退到「回大厅 → 从主线入口重新导航」（失败关闭，
    行为与加这个功能之前一致）。

    ``observed_page`` 传导航器认出来的页面名（``Epic7Navigator.observe().name``）。
    主线里只有 ``story_ready`` 这一个导航链上的页面需要它，其余页面状态机自己认，
    所以这个参数可以省略（导航器拿不到观察结果时传 None）。

    **落点状态是必需的，不是顺手记的**：主线 ``next_action`` 虽然能从锚点自己推出
    页面（``reward``→WAIT_RESULTS 之类），但有两条支路**依赖进来时的状态**才肯点击 ——
    ``prepare_battle`` 在 WAIT_COMPLETE/WAIT_NEXT_STAGE 下只记轮次不点击，
    ``observe_battle_controls`` 那一支只在 WAIT_SKIP_CONFIRM/WAIT_BATTLE/ACTIVE 下才跑。
    所以接力必须先把状态拨对，不能指望第一帧自己纠正。
    """
    if machine._battle_visible(screen):
        return ResumePoint("战斗中", StoryState.WAIT_BATTLE)
    # FAILED 单独识别并接力至 WAIT_RESULTS，避免回大厅重打同一关。
    if machine._battle_failed(screen) is not None:
        return ResumePoint("战斗失败结算", StoryState.WAIT_RESULTS)
    if observed_page is not None and observed_page == STORY_ENTRY_PAGE:
        # 导航器认出来就直接落 STAGE + 导航接力点，不再重复跑锚点。
        return ResumePoint("关卡入口", StoryState.STAGE, STORY_ENTRY_PAGE)
    for name, state, label in _STORY_RESUME_ORDER:
        if machine._locate(screen, name) is None:
            continue
        entry = STORY_ENTRY_PAGE if name in ("prepare_battle", "watch_story") else None
        return ResumePoint(label, state, entry)
    return None


class StoryRunner(ModeRunnerBase):
    """主线短轮询、失败即停 Runner（主循环协议见 ModeRunnerBase）。"""

    _MODE_LABEL = "主线"
    _ORDINARY_TRANSITION_ACTIONS = frozenset({"prepare_battle", "select_team"})
    _TIMEOUT_SECONDS = {
        StoryState.STAGE: 45,
        StoryState.TEAM: 45,
        StoryState.WAIT_SKIP_CONFIRM: 45,
        StoryState.STORY_CUTSCENE: 180,
        StoryState.WAIT_BATTLE: 60,
        StoryState.ACTIVE: 120,
        StoryState.WAIT_RESULTS: 45,
        StoryState.WAIT_COMPLETE: 45,
        StoryState.WAIT_NEXT_STAGE: 45,
    }
    _BATTLE_ENTRY_ACTION = "start_mission"
    _ALLOW_UNKNOWN_SCREEN_WAKE = False

    def __init__(
        self,
        machine: StoryStateMachine,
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
        # 将路线选项注入状态机的体力预算。
        machine.stamina_budget = StaminaBudget(
            enabled=stamina_enabled, limit=stamina_limit
        )
        self.battle_supervisor = battle_supervisor or BattleSupervisor(
            runtime,
            self.recovery_gate,
            BattleConfig(
                mode="story",
                mode_label="主线",
                # 剧情过场（演出在播、无 HUD、无战前按钮、无可点动作）不许再被
                # 当成「战斗画面无法识别」误杀。启用后：认不出但画面在动就继续等，
                # 连续 180 秒一直在动仍认不出才报 scene_unrecognized。
                # ⚠️ 只有带剧情演出的路线开（主线、支线）；其余路线保持 0
                # （= 45 秒硬判，行为不变）。
                unrecognized_motion_grace_seconds=180,
                # 监督器在战前业务回退时也会重新点确切的 `start_mission`；
                # 切换、跳过、战斗指南仍按原契约，不借开战授权。
                battle_start_action_name="start_mission",
            ),
            now=self.now,
            sleep=sleep,
        )

    def run(self, max_cycles: int | None = None) -> int:
        # 接力落在局内：先把这一局监督完再进主循环。空跑不碰战斗监督（干跑只观察）。
        # 用 getattr 而不是直接取属性：主循环协议里的状态机是鸭子类型
        # （测试里的 FakeMachine 只实现 preview/next_action），缺这个标记时按「没接力」处理。
        if (
            not self.runtime.dry_run
            and getattr(self.machine, "resumed_from", None) is StoryState.WAIT_BATTLE
        ):
            self._resume_into_committed_battle()
        return super().run(max_cycles=max_cycles)

    def _resume_into_committed_battle(self) -> None:
        """接力直接落在局内：这一局不是本进程点开的，但已经打起来了。

        不能走 ``next_action`` 那条路：战斗分支只在
        WAIT_SKIP_CONFIRM/WAIT_BATTLE/ACTIVE 下才跑，而且它靠 ``auto_off`` 图标定位，
        而**自动战斗开着时这个图标根本不可见**；就算认出来也要等主循环那一套状态超时。
        更关键的是开局落在局内时**绝不能按 Back 回大厅** —— 那是「已承诺战斗」的禁区，
        会把这一局白打。所以直接交给战斗监督等结算，跟点完 start_mission 之后一样。

        代价：这个判据分不出「这是哪条路线的战斗」，停在别的路线战斗里启动主线也会
        先把这一局监督完再回大厅重新导航。这仍比老流程好：老流程在局内会一直卡在
        「未知画面等待唤醒」直到返回大厅预算耗尽，然后退出码 1。
        """
        self.runtime.log(
            "模式=主线 开局=接力 页面=战斗中 "
            "动作=交由战斗监督等待结算 状态=不按Back不重新导航"
        )
        self._commit_battle(cycle=self.machine.completed_cycles + 1)

    def _state_label(self, state: StoryState) -> str:
        return state_label(state)

    def _perform_action(self, action: StoryAction) -> None:
        """配队要「上滑换英雄」，这是主循环唯一的非点击动作。"""
        if action.name == "team_scroll":
            start = action.point
            self.runtime.swipe(
                start, (start[0], start[1] - 120), 400, action.name, **coordinate_kwargs(action)
            )
            return
        super()._perform_action(action)

    def _action_retry_seconds(self, action_name: str) -> float:
        """配队页内动作采用 1.5 秒；已审查的普通转场采用公共间隔。"""
        if action_name.startswith("team_"):
            return 1.5
        return super()._action_retry_seconds(action_name)

    def _after_action_click(self, action: StoryAction) -> None:
        record_click = getattr(self.machine, "action_clicked", None)
        if record_click is not None:
            record_click(action)

    def _transition_completed(
        self, previous_action: StoryAction, current_action: StoryAction | None, confirmed_page: str
    ) -> bool:
        completed = super()._transition_completed(previous_action, current_action, confirmed_page)
        if completed and previous_action.name == "results_confirm" and confirmed_page == "剧情关卡入口":
            # PC 实机结算可直接落到下一节剧情入口，略过通关与额外奖励页面。
            self.machine.completed_cycles += 1
        return completed

    def _transition_success_detail(
        self, previous_action: StoryAction, current_action: StoryAction | None
    ) -> str:
        return (
            f"从={previous_action.source_page} "
            f"依据={previous_action.reason} 目标连续=2"
        )

    def _transition_retry_reason(
        self, previous_action: StoryAction, current_action: StoryAction | None
    ) -> str:
        """补点理由记录上一次动作、等待时长及落点；不把旧来源标签当成本帧证据。"""
        if current_action is None:
            return super()._transition_retry_reason(previous_action, current_action)
        wait_seconds = self._action_retry_seconds(current_action.name)
        return (
            f"点击后已等待至少 {wait_seconds:g} 秒，"
            f"当前「{current_action.source_page}」仍确认同一操作可执行，"
            f"按本帧决策坐标补点（{current_action.point}）"
        )

    def _run_committed_battle(self, *, cycle: int) -> None:
        outcome = self.battle_supervisor.run(
            self.machine.observe_battle,
            cycle=cycle,
        )
        if outcome is BattleOutcome.PRE_BATTLE_BUSINESS:
            self.machine.state = StoryState.WAIT_BATTLE
            return
        if outcome is not BattleOutcome.RESULT_REACHED:
            raise RuntimeError(f"主线未确认战斗结算：{outcome.value}")
        self.machine.state = StoryState.WAIT_RESULTS

    def _log_cycle_completed(self) -> None:
        self.runtime.log(
            f"模式=主线 状态=完成一轮 累计完成={self.machine.completed_cycles}轮"
        )

    def _log_state_timeout(self, state: StoryState, elapsed: float, diagnostic) -> None:
        self.runtime.log(
            f"模式=主线 页面={state_label(state)} "
            f"状态=超时无进展 已耗时={elapsed:.1f}秒 诊断={diagnostic}"
        )

    def _log_settled_timeout(self, state: StoryState, diagnostic) -> None:
        self.runtime.log(
            f"模式=主线 页面={state_label(state)} "
            f"状态=等待超时无进展 诊断={diagnostic}"
        )

