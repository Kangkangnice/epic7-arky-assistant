from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
import random
from time import sleep as default_sleep
from typing import Any, Callable, Optional, Sequence

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.recognition_trace import trace_reference_window
from auto_game_unified.core.battle_supervisor import (
    AutoBattleState,
    BattleConfig,
    BattleObservation,
    BattleSupervisor,
    valid_game_frame,
    valid_game_frame_content,
)
from auto_game_unified.core.matcher import (
    MATCH_MODE_RAW,
    MATCH_MODE_SMOOTH,
    Match,
    find_best_template,
    find_template,
    load_template,
    locate_with_fallback,
)
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.failure_history import freeze_before_retry, operation_basis, retry_recovered
from auto_game_unified.core.runtime import (
    ManualStop,
    ResourceExhausted,
    SceneEvidenceUnconfirmed,
    Runtime,
)
from auto_game_unified.core.supervisor import (
    DEFAULT_ACTION_RETRY_SECONDS,
    ConclusionGate,
    SourceRetryGate,
    StableObservation,
    meaningful_change,
    meaningful_change_content,
)
from auto_game_unified.games.epic7.battle_controls import (
    BattleControls,
    battle_scene_visible,
    battle_scene_visible_content,
    observe_battle_controls_content,
    observe_battle_controls,
    resolve_auto_state,
)
from auto_game_unified.games.epic7.arena_points import read_opponent_points
from auto_game_unified.games.epic7.hero_match import (
    OPPONENT_COLUMNS,
    OPPONENT_RADIUS,
    OPPONENT_ROWS,
    TIER_NORMAL,
    TIER_WHITE,
    HeroMatcher,
    default_library_dir,
    judge_row,
)
from auto_game_unified.games.epic7.pre_battle import (
    PreBattleMode,
    QuickBattleDetector,
    load_simulator_quick_battle_detector,
    observe_pre_battle,
)
from auto_game_unified.games.epic7.resume_probe import ResumePoint
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.shared_text import confirm_text_template, find_exact_text
from auto_game_unified.games.epic7.transactional_runner_base import (
    TransactionalRunnerBase,
)
from auto_game_unified.games.epic7.unknown_screen import (
    UnrecognizedScreen,
    UnknownWakeResult,
)
from auto_game_unified.games.epic7.template_paths import is_pc
from auto_game_unified.games.epic7.global_popups import (
    NetworkReconnectTemplates,
    SharedNoticeCloseUnconfirmed,
    find_network_retry,
    load_network_reconnect_templates,
)
from auto_game_unified.games.epic7.evidence.arena import (
    ARENA_QUICK_WAIT_EDGE_MIN_COVERAGE,
    ARENA_QUICK_WAIT_EDGE_SURROUND_MAX,
    ARENA_QUICK_WAIT_FIRE_MIN_RATIO,
    FREE_REFRESH_CONFIRM_REGION,
    FREE_REFRESH_OFFER_REGION,
    FREE_REFRESH_TITLE_REGION,
    RANK_PROMOTION_ARROW_REGION,
    RANK_PROMOTION_CONFIRM_REGION,
    REFERENCE_SIZE as ARENA_REFERENCE_SIZE,
    REGIONS as ARENA_REGIONS,
    THRESHOLDS as ARENA_THRESHOLDS,
    WEEKLY_REWARD_DOT_MIN_PIXELS,
    WEEKLY_REWARD_TITLE_MIN_BRIGHT_PIXELS,
    build_arena_evidence,
    classify_arena_selected_scores,
    quick_wait_frame_scores,
    weekly_reward_dot_pixels,
    weekly_reward_title_bright_pixels,
)
from auto_game_unified.games.epic7.evidence.common import EvidenceProfile, EvidenceState


_RANK_PROMOTION_REFERENCE_SIZE = ARENA_REFERENCE_SIZE
_RANK_PROMOTION_ARROW_REGION = RANK_PROMOTION_ARROW_REGION
_RANK_PROMOTION_CONFIRM_REGION = RANK_PROMOTION_CONFIRM_REGION
# PC「升级奖励」弹窗里「点击关闭 ∨」的搜索区：真机帧实测 bbox (903,819) 114x27。
_RANK_CLOSE_HINT_REGION = (850, 770, 320, 150)
_FREE_REFRESH_TITLE_REGION = FREE_REFRESH_TITLE_REGION
_FREE_REFRESH_OFFER_REGION = FREE_REFRESH_OFFER_REGION
_FREE_REFRESH_CONFIRM_REGION = FREE_REFRESH_CONFIRM_REGION


def _enabled_green_confirm(
    screen: np.ndarray, point: tuple[int, int], *, content_render: np.ndarray | None = None,
) -> bool:
    """Check the bright green strip just below the matched confirmation text."""
    x, y = point
    if content_render is None:
        sx = screen.shape[1] / ARENA_REFERENCE_SIZE[0]
        sy = screen.shape[0] / ARENA_REFERENCE_SIZE[1]
        strip = screen[
            y + round(17 * sy) : y + round(41 * sy),
            max(0, x - round(45 * sx)) : x + round(45 * sx),
        ]
    else:
        left = max(0, x - 45)
        roi = frame_geometry.render_roi_for_legacy_region(
            content_render, (left, y + 17, x + 45 - left, 24), clip_reference=True,
        )
        if roi is None:
            return False
        strip = roi.pixels
    if not strip.size:
        return False
    green = cv2.inRange(cv2.cvtColor(strip, cv2.COLOR_RGB2HSV), (35, 70, 100), (100, 255, 255))
    # 真 VS、段位与免费确认都在 0.46 以上；变灰和奖励遮挡时为零。
    return cv2.countNonZero(green) / green.size >= 0.25


def _locate_refresh_anchor(
    screen: np.ndarray,
    template: np.ndarray,
    region: tuple[int, int, int, int],
    lower: np.ndarray,
    upper: np.ndarray,
    threshold: float,
    *,
    content_pixels: bool = False,
) -> Optional[Match]:
    """刷新弹窗各锚点共用的限区遮蔽匹配；免费与金币报价走同一条口径。"""
    scale_x = screen.shape[1] / _RANK_PROMOTION_REFERENCE_SIZE[0]
    scale_y = screen.shape[0] / _RANK_PROMOTION_REFERENCE_SIZE[1]
    ref_x, ref_y, ref_width, ref_height = region
    x, y, width, height = (
        round(ref_x * scale_x),
        round(ref_y * scale_y),
        round(ref_width * scale_x),
        round(ref_height * scale_y),
    )
    if content_pixels:
        x, y = ref_x, ref_y
        roi = frame_geometry.render_roi_for_legacy_region(screen, region)
        if roi is None:
            return None
        pixels = roi.pixels
    else:
        pixels = screen[y : y + height, x : x + width]
    search_hsv = cv2.cvtColor(pixels, cv2.COLOR_RGB2HSV)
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


def find_rank_promotion_confirm(
    screen: np.ndarray,
    arrow_template: np.ndarray,
    confirm_template: np.ndarray,
    threshold: float = 0.90,
    close_hint: "np.ndarray | None" = None,
    *,
    shared_only: bool = False,
    content_render: np.ndarray | None = None,
) -> Optional[Match]:
    """Locate promotion confirmation using the arrow and confirmation evidence.
    If supplied and matched, close_hint locates the overlay close control rather than
    the underlying confirmation button; absent hints use the regular confirmation path.
    """

    def locate(
        template: np.ndarray,
        region: tuple[int, int, int, int],
        lower: np.ndarray,
        upper: np.ndarray,
        mode: str = MATCH_MODE_RAW,
    ) -> Optional[Match]:
        ref_x, ref_y, ref_width, ref_height = region
        if content_render is None:
            scale_x = screen.shape[1] / _RANK_PROMOTION_REFERENCE_SIZE[0]
            scale_y = screen.shape[0] / _RANK_PROMOTION_REFERENCE_SIZE[1]
            x, y, width, height = (
                round(ref_x * scale_x),
                round(ref_y * scale_y),
                round(ref_width * scale_x),
                round(ref_height * scale_y),
            )
            search = screen[y : y + height, x : x + width]
        else:
            x, y = ref_x, ref_y
            roi = frame_geometry.render_roi_for_legacy_region(content_render, region, clip_reference=True)
            if roi is None:
                return None
            search = roi.pixels
        search_hsv = cv2.cvtColor(search, cv2.COLOR_RGB2HSV)
        template_hsv = cv2.cvtColor(template, cv2.COLOR_RGB2HSV)
        match = find_template(
            cv2.inRange(search_hsv, lower, upper),
            cv2.inRange(template_hsv, lower, upper),
            threshold,
            reference_size=(ref_width, ref_height),
            mode=mode,
        )
        if match is None:
            return None
        return Match((x + match.center[0], y + match.center[1]), match.score)

    if close_hint is not None:
        hint = locate(
            close_hint,
            _RANK_CLOSE_HINT_REGION,
            np.array([0, 0, 170]),
            np.array([179, 80, 255]),
        )
        if hint is not None:
            return Match(hint.center, hint.score)

    arrow = locate(
        arrow_template,
        _RANK_PROMOTION_ARROW_REGION,
        np.array([35, 80, 70]),
        np.array([100, 255, 255]),
    )
    if arrow is None:
        return None
    white_lower = np.array([0, 0, 140])
    white_upper = np.array([179, 110, 255])
    confirm = locate(
        confirm_template,
        _RANK_PROMOTION_CONFIRM_REGION,
        white_lower,
        white_upper,
    )
    # 共用 HSV 掩膜低通使两张真实 PC 确认帧从 0.72/0.75 恢复到 0.94/0.96。
    if confirm is None and shared_only:
        confirm = locate(
            confirm_template, _RANK_PROMOTION_CONFIRM_REGION,
            white_lower, white_upper, MATCH_MODE_SMOOTH,
        )
    if confirm is None or (shared_only and not _enabled_green_confirm(screen, confirm.center, content_render=content_render)):
        return None
    return Match(confirm.center, min(arrow.score, confirm.score))


def _refresh_confirm_text(
    screen: np.ndarray, template: np.ndarray, region: tuple[int, int, int, int],
    literal: str, reference_size: tuple[int, int], *, content_pixels: bool,
) -> Match | None:
    if not content_pixels:
        return confirm_text_template(screen, template, region, literal, reference_size)
    if reference_size != frame_geometry.REFERENCE_SIZE:
        raise ValueError("original refresh text requires Arena reference geometry")
    x, y, w, h = region
    with trace_reference_window(screen, screen, region) as pixels:
        match = confirm_text_template(pixels, template, (0, 0, w, h), literal, (w, h))
    if match is None:
        return None
    point = (x + match.center[0], y + match.center[1])
    if frame_geometry.to_render_point(point) is None:
        return None
    return replace(match, center=point)


def find_free_refresh_confirm(
    screen: np.ndarray,
    title_template: np.ndarray,
    free_template: np.ndarray,
    confirm_template: np.ndarray,
    threshold: float = 0.90,
    *,
    content_pixels: bool = False,
) -> Optional[Match]:
    """Return Confirm only for the explicit free opponent-refresh offer."""

    white_lower = np.array([0, 0, 140])
    white_upper = np.array([179, 110, 255])
    title = _locate_refresh_anchor(
        screen, title_template, _FREE_REFRESH_TITLE_REGION,
        white_lower, white_upper, threshold, content_pixels=content_pixels,
    )
    free_offer = _locate_refresh_anchor(
        screen, free_template, _FREE_REFRESH_OFFER_REGION,
        np.array([15, 80, 100]), np.array([45, 255, 255]), threshold,
        content_pixels=content_pixels,
    )
    confirm = _locate_refresh_anchor(
        screen, confirm_template, _FREE_REFRESH_CONFIRM_REGION,
        white_lower, white_upper, threshold, content_pixels=content_pixels,
    )
    if title is None or free_offer is None or confirm is None:
        return None
    return Match(
        confirm.center,
        min(title.score, free_offer.score, confirm.score),
    )


def find_gold_refresh_confirm(
    screen: np.ndarray,
    title_template: np.ndarray,
    free_template: np.ndarray,
    confirm_template: np.ndarray,
    threshold: float = 0.90,
    *,
    title_match: Optional[Match] = None,
    content_pixels: bool = False,
) -> Optional[Match]:
    """Return Confirm only for the paid refresh offer; never read its amount."""

    white_lower = np.array([0, 0, 140])
    white_upper = np.array([179, 110, 255])
    title = title_match if title_match is not None else _locate_refresh_anchor(
        screen, title_template, _FREE_REFRESH_TITLE_REGION,
        white_lower, white_upper, threshold, content_pixels=content_pixels,
    )
    # 与免费刷新共用同一套锚点映射；两端各自的文字兜底只用于排除「免费」。
    free_offer = _locate_refresh_anchor(
        screen, free_template, _FREE_REFRESH_OFFER_REGION,
        np.array([15, 80, 100]), np.array([45, 255, 255]), threshold,
        content_pixels=content_pixels,
    )
    if free_offer is None:
        free_offer = _refresh_confirm_text(
            screen, free_template, _FREE_REFRESH_OFFER_REGION,
            "免费", ARENA_REFERENCE_SIZE, content_pixels=content_pixels,
        )
    confirm = _locate_refresh_anchor(
        screen, confirm_template, _FREE_REFRESH_CONFIRM_REGION,
        white_lower, white_upper, threshold, content_pixels=content_pixels,
    )
    if confirm is None:
        confirm = _refresh_confirm_text(
            screen, confirm_template, _FREE_REFRESH_CONFIRM_REGION,
            "确认", ARENA_REFERENCE_SIZE, content_pixels=content_pixels,
        )
    if (
        title is None
        or free_offer is not None
        or confirm is None
        or not _enabled_green_confirm(
            screen, confirm.center, content_render=screen if content_pixels else None,
        )
    ):
        return None
    return Match(confirm.center, min(title.score, confirm.score))


_SKYSTONE_OFFER_REGION = (1000, 470, 440, 230)


def find_skystone_offer(
    screen: np.ndarray,
    template: Optional[np.ndarray],
    threshold: float = 0.92,
) -> Optional[Match]:
    """「购买旗帜」右侧天空石报价的区域匹配；缺图时返回 None。

    这两张报价图是按需采集的可选素材，**不登记进证据画像**：诊断工具会遍历画像里的
    每个模板，缺图会让整条路线的证据检查一起失败。搜索区域与缩放沿用免费刷新的口径。
    """
    if template is None:
        return None
    scale_x = screen.shape[1] / _RANK_PROMOTION_REFERENCE_SIZE[0]
    scale_y = screen.shape[0] / _RANK_PROMOTION_REFERENCE_SIZE[1]
    ref_x, ref_y, ref_width, ref_height = _SKYSTONE_OFFER_REGION
    x = round(ref_x * scale_x)
    y = round(ref_y * scale_y)
    width = round(ref_width * scale_x)
    height = round(ref_height * scale_y)
    search = screen[y : y + height, x : x + width]
    match = find_template(
        search,
        template,
        threshold,
        reference_size=(ref_width, ref_height),
    )
    if match is None:
        return None
    return Match((x + match.center[0], y + match.center[1]), match.score)


class ArenaState(Enum):
    LIST = "list"
    SELECTED = "selected"
    TEAM = "team"
    BATTLE = "battle"
    RESULT = "result"
    CONFIRMING = "confirming"
    # 快速战斗点击后的只读等待段：过场动画一直在动、页面没有任何按钮。
    QUICK_WAIT = "quick_wait"
    # 快速结算页：布局与普通结算不同，确认键在正中偏左。
    QUICK_RESULT = "quick_result"


# 日志用画面名：state.value -> 中文画面描述
STATE_LABELS = {
    ArenaState.LIST: "对手列表",
    ArenaState.SELECTED: "对手详情",
    ArenaState.TEAM: "队伍选择",
    ArenaState.BATTLE: "战斗中",
    ArenaState.RESULT: "战斗结果",
    ArenaState.CONFIRMING: "结果确认中",
    ArenaState.QUICK_WAIT: "快速战斗等待中",
    ArenaState.QUICK_RESULT: "快速战斗结算",
}


def state_label(state: ArenaState) -> str:
    return STATE_LABELS.get(state, state.value)


class ArenaOutcome(Enum):
    """一局竞技场的胜负证据，无法识别单列 UNKNOWN，不计作负。
    VICTORY 正例0.8761~0.8816，227张夹具非结果页最高0.2724；
    DEFEAT 正例0.9871~1.0000，赢局0.1090~0.1129，夹具反例最高0.3828。
    """

    WIN = "win"
    LOSE = "lose"
    UNKNOWN = "unknown"


OUTCOME_LABELS = {
    ArenaOutcome.WIN: "胜",
    ArenaOutcome.LOSE: "负",
    ArenaOutcome.UNKNOWN: "未知",
}

# NPC页标题标定1.0000，普通列表0.3898、队伍选择0.2141；门槛0.88。
_NPC_TITLE_REGION = (400, 170, 340, 120)
_NPC_TITLE_THRESHOLD = 0.88
# 右菜单交战对手页签中心。
_CHALLENGE_TAB_POINT = (1661, 228)
# NPC页签与交战对手同列，中心 y378，行距150px；见 npc_list.png。
_NPC_TAB_POINT = (1661, 378)


def arena_tab_point(opponent_source: str) -> tuple[int, int]:
    """按对手来源给出右菜单要切回的页签中心（画布坐标）。

    ``player`` → 「交战对手」，``npc`` → 「NPC对战」。导航层在「进竞技场」
    那一步发现站错页签时也调它 —— 坐标只有这一份定义，避免两处漂移。
    """
    return _NPC_TAB_POINT if opponent_source == "npc" else _CHALLENGE_TAB_POINT


# VS 段位确认页（PC 独有）的搜索区与阈值。
# 区取底部居中（x[700,1480] y[930,1132]），与结算页右下角的「确认」(x[1500,1920]) 不重叠；
# 只裁绿色「确认」按钮本身，段位（铜牌/银牌…）文字一律不进模板，保证普适。
_VS_CONFIRM_REGION = (700, 930, 780, 202)
_VS_CONFIRM_THRESHOLD = 0.90


class TicketExhausted(RuntimeError):
    """The game presented its ticket-purchase popup instead of entering battle."""


class QuickCountExhausted(ResourceExhausted):
    """快速对战次数用尽，游戏弹出「购买快速对战次数」钻石弹窗 —— 绝不购买。

    与 ``TicketExhausted`` 分开：后者是旗帜购买弹窗（可确认报价后购买），
    这个弹窗**没有**任何合法选项（不允许用钻石），认出后只关掉弹窗收工。
    ``screen`` 带着判定那一帧，run() 直接用它存诊断，不必再截一张。
    """

    stop_label = "快速对战次数用尽（不花钻石）"

    def __init__(self, message: str, *, screen: "np.ndarray | None" = None) -> None:
        super().__init__(message)
        self.screen = screen


# 「点下去就花资源」的两颗按钮。购买回执不看队伍页是否出现（弹窗还在时后面那层
# 队伍页也能被 battle_start 命中），只认弹窗真正关闭，见 ``action_target_state``。
_PURCHASE_ACTIONS = ("purchase-friendship-ticket", "purchase-skystone-ticket")

# 快速战斗的两个入口：点击可能被客户端卡顿吞掉，来源页仍成立时按基类口径补点到 4 次；
# 只在「次数购买弹窗 / 次数用尽角标」出现时停手，避免落到购买入口。
_QUICK_ENTRY_ACTIONS = frozenset({"start-quick-battle", "switch-to-quick-battle"})


class NoEligibleOpponent(ResourceExhausted):
    """金币刷新次数用尽后仍没有可安全挑战的对手 —— 正常业务退出。

    为什么不「忽略名单随便打一个」：那等于用户设的名单被悄悄作废，
    与「判据不许静默降级」同一条纪律。也不把它算失败：名单与刷新次数都是用户设的，
    今天这批对手不合条件属于正常结果，退出码 2、汇总里能看出缺的是什么。
    """

    stop_label = "名单条件下无对手"


class FreeRefreshCooling(ResourceExhausted):
    """免费刷新还在冷却、游戏弹出金币确认框 —— 免费模式不花金币，正常业务退出。

    与 ``NoEligibleOpponent`` 分开，是因为日志``停止=``后面要能一眼看出缺的是
    「没有对手」还是「免费的这次还没好」；``ResourceExhausted`` 的约定明确反对
    用笼统默认值顶替。两者都是退出码 2，都不留失败诊断。
    """

    stop_label = "免费刷新冷却中"


@dataclass(frozen=True)
class Action(RouteAction):
    """竞技场事务动作；source_state/target_states 声明状态出入口。
    RouteAction 继承字段与本类状态字段必须按关键字传递；
    test_route_actions 约束动作构造的位置参数数量。
    """

    source_state: ArenaState | None = None
    target_states: tuple[ArenaState, ...] = ()


@dataclass(frozen=True)
class ArenaTemplates:
    rank_promotion_arrow: np.ndarray
    list_ready: np.ndarray
    challenge: np.ndarray
    battle_start: np.ndarray
    auto_off: np.ndarray
    confirm: np.ndarray
    rank_confirm: np.ndarray
    no_ticket: np.ndarray
    friendship_ticket_offer: np.ndarray
    ticket_purchase_button: np.ndarray
    # 「购买旗帜」弹窗的双锚点。票耗尽时人**停在浮层里**，必须先点「取消」
    # 退回对手列表，再从那里回家（终点必须在非浮层页上，见
    # docs/maintenance/route_finish_points.md 注①）。
    purchase_title: np.ndarray
    purchase_cancel: np.ndarray
    refresh_title: np.ndarray
    refresh_free: np.ndarray
    refresh_confirm: np.ndarray
    # 结果页的**竞技场专有**内容锚点（见 evidence/arena.py 里的说明）。
    result_rating: np.ndarray
    result_victory: np.ndarray
    result_defeat: np.ndarray
    # 每周对战奖励使用标题及红点；宝石图案亮度随领取状态变化。
    weekly_reward_title: np.ndarray
    # 快速战斗：结算确认键、胜/负横幅、次数用尽弹窗双锚点、
    # 右侧闪电入口（次数可用）与橙色「+」角标（次数用尽）。
    # 等待页没有模板：以「上边框 + 火焰」双判据识别（见 _quick_wait_visible）。
    quick_result_confirm: np.ndarray
    quick_result_victory: np.ndarray
    quick_result_defeat: np.ndarray
    quick_count_title: np.ndarray
    quick_count_cancel: np.ndarray
    quick_switch_off: np.ndarray
    quick_exhausted_badge: np.ndarray
    # VS 段位确认页（PC 独有）：点完「战斗开始」后、真正进战斗前的一道拦截页。
    # 只裁绿色「确认」按钮本身（段位无关，满足"公共部分"要求）；模拟器无此页 → None。
    vs_confirm: "np.ndarray | None" = None
    # 可选关闭提示用于定位升级奖励上层控件，避免点到底层确认按钮。
    rank_close_hint: "np.ndarray | None" = None
    # NPC 页标题可选；缺图时不确认 NPC 页身份。
    npc_title: "np.ndarray | None" = None
    # 付费报价字段仅作装配兼容，不参与当前金币刷新判据。
    # 当前判据使用共享标题、免费报价反例与可用绿键。
    refresh_gold: "np.ndarray | None" = None
    skystone_ticket_offer: "np.ndarray | None" = None
    threshold: float = 0.98
    quick_battle: QuickBattleDetector | None = None
    evidence: EvidenceProfile | None = None
    pc: bool = False
    # 全局断网文案模板：判奖等待器用它排除「遮罩压暗红点」的误判。
    # 与全局守卫共用同一份 loader / 同一套模板根，PC 下自动挑 pc/ 字形图。
    network_templates: "NetworkReconnectTemplates | None" = None
    shared_only: bool = False


def _required_network_templates_for_weekly_reward(
    template_dir: Path,
) -> NetworkReconnectTemplates:
    """周奖护栏要求「与服务器的连接已中断」变体，缺失时禁止启动路线。

    遮罩标定帧上 ``network_disconnected_message.png`` 得分 0.9992，
    而 ``network_message.png`` 未命中。共享守卫允许缺少文案变体，
    周奖护栏须在装配时单独校验。
    """
    templates = load_network_reconnect_templates(template_dir / "global")
    if templates.message_alt is None:
        raise FileNotFoundError(
            "竞技场判奖护栏缺少 network_disconnected_message.png："
            "该断网变体是周奖红点误判的唯一排除证据，缺图不得带半套判据启动"
        )
    return templates


def build_templates(template_dir: Path) -> ArenaTemplates:
    """装配竞技场共享视觉证据；两端采用同一阈值与受控匹配策略。"""
    evidence = build_arena_evidence(template_dir)
    # 两项可选模板缺失时为 None；对应分支按可用证据处理。
    vs_confirm_path = template_dir / "arena_vs_confirm.png"
    rank_close_hint_path = template_dir / "rank_close_hint.png"
    return ArenaTemplates(
        rank_close_hint=(
            load_template(str(rank_close_hint_path))
            if rank_close_hint_path.is_file()
            else None
        ),
        rank_promotion_arrow=load_template(
            str(template_dir / "global" / "arena_rank_promotion_arrow.png")
        ),
        npc_title=(
            load_template(str(template_dir / "arena_npc_title.png"))
            if (template_dir / "arena_npc_title.png").is_file()
            else None
        ),
        list_ready=load_template(str(template_dir / "list_ready.png")),
        challenge=load_template(str(template_dir / "challenge.png")),
        battle_start=load_template(str(template_dir / "battle_start.png")),
        auto_off=load_template(str(template_dir / "auto_off.png")),
        confirm=load_template(str(template_dir / "confirm.png")),
        rank_confirm=load_template(str(template_dir / "rank_confirm.png")),
        no_ticket=load_template(str(template_dir / "no_ticket.png")),
        friendship_ticket_offer=load_template(str(template_dir / "friendship_ticket_offer.png")),
        ticket_purchase_button=load_template(str(template_dir / "ticket_purchase_button.png")),
        purchase_title=load_template(str(template_dir / "arena_purchase_title.png")),
        purchase_cancel=load_template(str(template_dir / "arena_purchase_cancel.png")),
        refresh_title=load_template(str(template_dir / "arena_refresh_title.png")),
        refresh_free=load_template(str(template_dir / "arena_refresh_free.png")),
        refresh_confirm=load_template(str(template_dir / "arena_refresh_confirm.png")),
        # 两张新报价图是**可选素材**：没采到就不加载，对应付费动作直接不执行。
        # 这样默认路径一字不变，也不会出现「认不出还硬点」的情况。
        refresh_gold=(
            load_template(str(template_dir / "arena_refresh_gold.png"))
            if (template_dir / "arena_refresh_gold.png").is_file()
            else None
        ),
        skystone_ticket_offer=(
            load_template(str(template_dir / "skystone_ticket_offer.png"))
            if (template_dir / "skystone_ticket_offer.png").is_file()
            else None
        ),
        result_rating=load_template(str(template_dir / "arena_result_rating.png")),
        result_victory=load_template(str(template_dir / "arena_result_victory.png")),
        result_defeat=load_template(str(template_dir / "arena_result_defeat.png")),
        weekly_reward_title=load_template(
            str(template_dir / "arena_weekly_reward_title.png")
        ),
        quick_result_confirm=load_template(
            str(template_dir / "arena_quick_result_confirm.png")
        ),
        quick_result_victory=load_template(
            str(template_dir / "arena_quick_result_victory.png")
        ),
        quick_result_defeat=load_template(
            str(template_dir / "arena_quick_result_defeat.png")
        ),
        quick_count_title=load_template(
            str(template_dir / "arena_quick_count_title.png")
        ),
        quick_count_cancel=load_template(
            str(template_dir / "arena_quick_count_cancel.png")
        ),
        quick_switch_off=load_template(
            str(template_dir / "arena_quick_switch_off.png")
        ),
        quick_exhausted_badge=load_template(
            str(template_dir / "arena_quick_exhausted_badge.png")
        ),
        # VS 段位确认页：PC 独有。``template_dir`` 已按平台挑图（pc/ 优先），
        # 模拟器回落共享目录本就没有这张图 → 加载成 None，业务上整段跳过，零影响。
        vs_confirm=(
            load_template(str(vs_confirm_path))
            if vs_confirm_path.is_file()
            else None
        ),
        quick_battle=load_simulator_quick_battle_detector(template_dir),
        threshold=0.98,
        evidence=evidence,
        pc=is_pc(template_dir),
        network_templates=_required_network_templates_for_weekly_reward(template_dir),
        shared_only=bool(getattr(template_dir, "shared_only", False)),
    )


def _shared_purchase_cancel(screen: np.ndarray, template: np.ndarray) -> Match | None:
    # 限定区域内，两个 PC 变体的共享取消键低通得分均 >= 0.95；
    # 迷宫和书签购买框同区得分均 < 0.06。宽区域标题低通会串页。
    return find_template(
        screen,
        template,
        ARENA_THRESHOLDS["purchase_cancel"],
        region=ARENA_REGIONS["purchase_cancel"],
        reference_size=ARENA_REFERENCE_SIZE,
        mode=MATCH_MODE_SMOOTH,
    )


def _confirmed_purchase_cancel(screen: np.ndarray, templates: ArenaTemplates) -> Match | None:
    cancel = find_template(
        screen,
        templates.purchase_cancel,
        ARENA_THRESHOLDS["purchase_cancel"],
        region=ARENA_REGIONS["purchase_cancel"],
        reference_size=ARENA_REFERENCE_SIZE,
    )
    if cancel is None and templates.shared_only:
        cancel = _shared_purchase_cancel(screen, templates.purchase_cancel)
    if cancel is None:
        return None
    title = find_template(
        screen,
        templates.purchase_title,
        ARENA_THRESHOLDS["purchase_title"],
        region=ARENA_REGIONS["purchase_title"],
        reference_size=ARENA_REFERENCE_SIZE,
    )
    if title is None and templates.shared_only:
        title = find_exact_text(
            screen, ARENA_REGIONS["purchase_title"], "购买旗帜", ARENA_REFERENCE_SIZE
        )
    return cancel if title is not None else None


class ArenaStateMachine:
    """Arena cycle in the game window's local coordinate space.

    Only the first-opponent row lacks its own template; its click point is derived as a
    fixed pixel offset from the live ``list_ready`` anchor (stable at unchanged resolution),
    which preserves location independence without a new asset.
    """

    # Per-template match thresholds. The shared default (templates.threshold) is 0.98;
    # arena UI animates/drifts like story, so the dynamic screens are relaxed here.
    _THRESHOLDS = ARENA_THRESHOLDS

    _REFERENCE_SIZE = (1982, 1132)
    _AUTO_CLICK_POINT = (1690, 96)
    _OPPONENT_STATUS_REGIONS = (
        (600, 320, 220, 135),
        (600, 510, 220, 140),
        (600, 705, 220, 140),
    )
    _FAILED_RED_MIN_RATIO = 0.50
    _AVAILABLE_RED_MAX_RATIO = 0.05
    _REGIONS = ARENA_REGIONS

    # 路线可选项由 Runner 装配后注入；默认值与 ``route_options`` 的声明一致。
    # 类属性提供未由 Runner 注入选项时的缺省值。
    refresh_mode = "free"
    max_gold_refreshes = 0
    ticket_mode = "friendship"
    max_skystone_purchases = 0
    gold_refresh_count = 0
    skystone_purchase_count = 0
    # 对手偏好：``none`` / ``highest`` / ``lowest``。改的是「挑哪一行」，
    # 不改「这一行能不能打」（后者仍是 ``opponent_availability`` 的三态判据）。
    opponent_preference = "none"
    # 名单过滤器返回有序行时，顺手把「为什么是这一行」写在这里，供动作依据引用。
    filter_note = ""
    # 用户选项：开启后队伍页遇到快速战斗直接使用快速战斗；关闭时维持
    # 「先切回普通战斗」；默认关闭。
    quick_battle_enabled = False

    # 积分读数最多尝试几帧。第一次读往往撞上列表还在渲染（数字未出），
    # 只读一次会把「暂时没画出来」误当「读不出」；读满了还缺就按缺的处理。
    _POINTS_MAX_ATTEMPTS = 3

    # 「购买旗帜」右侧天空石报价的点击位置（画布 1982x1132 内）。
    _SKYSTONE_OFFER_POINT = (1200, 610)

    _OPPONENT_OFFSETS = (
        (-210, -639),
        (-210, -448),
        (-210, -256),
    )
    _REFRESH_OFFSET = (383, -823)

    # 1982×1132 画布标定：标题中心(115,701)，宝石中心(319,709)。
    # 依据固定偏移定位，不用可变次数文字或亮度随领取改变的宝石作模板。
    _WEEKLY_REWARD_OFFSET = (204, 8)

    _NEXT_STATE = {
        ArenaState.LIST: ArenaState.SELECTED,
        ArenaState.SELECTED: ArenaState.TEAM,
        ArenaState.TEAM: ArenaState.BATTLE,
        ArenaState.BATTLE: ArenaState.RESULT,
    }
    _STATE_TEMPLATE = {
        ArenaState.LIST: "list_ready",
        ArenaState.SELECTED: "challenge",
        ArenaState.TEAM: "battle_start",
        ArenaState.BATTLE: "auto_off",
        ArenaState.RESULT: "confirm",
        ArenaState.QUICK_RESULT: "quick_result_confirm",
    }
    _ACTION_NAME = {
        ArenaState.SELECTED: "challenge",
        ArenaState.TEAM: "battle-start",
        ArenaState.BATTLE: "enable-auto",
        ArenaState.RESULT: "confirm-result",
        # 等待段（QUICK_WAIT）没有动作：只读观察，由 Runner 的专用等待器推进。
        ArenaState.QUICK_RESULT: "quick-confirm-result",
    }

    def __init__(
        self,
        templates: ArenaTemplates,
        *,
        initial_state: ArenaState = ArenaState.LIST,
        choose_opponent: Callable[[Sequence[int]], int] = random.choice,
        opponent_filter: Optional[
            Callable[[np.ndarray, Sequence[int]], Sequence[int]]
        ] = None,
    ) -> None:
        self.templates = templates
        self.state = initial_state
        self.completed_cycles = 0
        self.choose_opponent = choose_opponent
        # 名单筛选：给 (当前帧, 可挑战行号) 返回其中**通过名单**的行号。
        # None = 未启用，行为与从前逐字相同。由 ``ArenaRunner`` 在拿到用户参数后注入
        # （机器工厂不接参数，这条通道是 ``ModeSpec.runner_options`` 设计好的落点）。
        # ⚠️ 过滤器只许**收窄**集合：返回入参之外的行号等于越过安全分类点人。
        self.opponent_filter = opponent_filter
        if templates.evidence is not None:
            self._REGIONS = {
                key: atom.region for key, atom in templates.evidence.atoms.items()
            }
            self._THRESHOLDS = {
                key: atom.threshold for key, atom in templates.evidence.atoms.items()
            }
        self._selected_opponent: int | None = None
        # 最近一帧等待页判据得分（上边框覆盖率, 亮线邻域亮度, 火焰占比），供失败归因。
        self._quick_wait_last_scores: tuple[float, float, float] | None = None
        # 本页三行积分的读数缓存（OCR 一次约 0.4 秒，不能每帧都跑）。
        # ``None`` = 还没读；``_points_attempts`` 记已试过几帧，避免「一直在读」。
        self._points: tuple[Optional[int], Optional[int], Optional[int]] | None = None
        self._points_attempts = 0
        self._cycle_pending = initial_state == ArenaState.CONFIRMING
        # 「接力」进来的落点；None = 本轮是正常从入口开始的。Runner 靠它判断
        # 「局内接力」要不要跳过状态机直接把这一局交给战斗监督。
        self.resumed_from: Optional[ArenaState] = None
        # 「停在 NPC 页签时先试着切回交战对手」这件事一轮只做一次。切不过去
        # （结算日该页签变灰点不动）就直接按 NPC 页打 —— 两者后面的流程完全一样。
        self._npc_tab_checked = False
        # 玩家对战页签曾试图从 NPC 页切回：结算日可能切不过去而继续打 NPC，
        # 这一轮此后不再应用玩家偏好（积分与英雄名单），避免把偏好误用到 NPC。
        self._npc_fallback = False
        # 用户选定的对手来源：``player`` = 交战对手页签，``npc`` = NPC 对战页签。
        # 默认 ``player``：先切回交战对手，切不动就打 NPC。
        # 选 ``npc`` 时反过来：停在交战对手页就点一次「NPC对战」，之后照常选行。
        self.opponent_source = "player"
        # 记录本轮已识别的对手来源，汇总区分玩家与 NPC。
        self.battle_kinds: set[str] = set()
        # 每周对战奖励：点过一次就置真，防止主循环重试时重复领取。
        self.weekly_reward_checked = False

    def commit(self, action: Action, target: ArenaState) -> None:
        if action.source_state is not self.state:
            raise RuntimeError("竞技场动作来源状态与当前状态不一致")
        if target not in action.target_states:
            raise RuntimeError("竞技场动作目标状态不在合同中")
        if action.name in ("confirm-result", "quick-confirm-result"):
            self._cycle_pending = True
        self.state = target
        if action.name == "challenge" and target is ArenaState.TEAM:
            self._selected_opponent = None
        if (
            target is ArenaState.LIST
            and self._cycle_pending
            and action.name in {"confirm-result", "confirm-rank", "quick-confirm-result"}
        ):
            self.completed_cycles += 1
            self._cycle_pending = False
        if target is ArenaState.LIST:
            # 回到对手列表 = 这一页的对手已经换过（打完一轮 / 段位确认后），
            # 上一页的积分读数作废，免得拿旧分数去比新一批对手。
            self._reset_points()

    def resume_from(self, state: ArenaState) -> None:
        """从已识别状态接力，保留当前业务进度。
        CONFIRMING 已经过结果确认，置 _cycle_pending；RESULT 尚未确认，
        由后续确认动作登记。回列表时只计一次。
        resumed_from 供 Runner 判断是否接管已承诺战斗。
        """
        self.state = state
        self.resumed_from = state
        self._selected_opponent = None
        self._reset_points()
        self._cycle_pending = state is ArenaState.CONFIRMING

    #: PC 后端下按同类型映射补低通的锚点：快速结算的绿色确认键与「取消」按钮，
    #: 与 ``confirm`` / ``purchase_cancel`` 同一类（PC 原样约 0.87 / 0.78，低通 ≥0.95）。
    #: 只在本类所辖的 PC 后端生效，模拟器与反例判定口径不变。
    _PC_SHARED_SMOOTH = frozenset({"quick_result_confirm", "quick_count_cancel"})

    def _locate(
        self, screen: np.ndarray, template_name: str, *, content_pixels: bool = False,
    ) -> Optional[Match]:
        region = self._REGIONS[template_name]
        if not content_pixels:
            return self._locate_window(screen, template_name, region, self._REFERENCE_SIZE)
        if self._REFERENCE_SIZE != frame_geometry.REFERENCE_SIZE:
            raise ValueError("original Arena anchors require the declared reference geometry")
        x, y, w, h = region
        size = min(w, self._REFERENCE_SIZE[0] - x), min(h, self._REFERENCE_SIZE[1] - y)
        with trace_reference_window(screen, screen, (x, y, *size)) as pixels:
            match = self._locate_window(pixels, template_name, (0, 0, *size), size)
        if match is None:
            return None
        return replace(match, center=(x + match.center[0], y + match.center[1]))

    def _locate_window(self, screen, template_name, region, reference_size) -> Match | None:
        threshold = self._THRESHOLDS.get(template_name, self.templates.threshold)
        template = getattr(self.templates, template_name)
        match = locate_with_fallback(
            template_name, screen, template, threshold, region=region, reference_size=reference_size,
        )
        if (
            match is None
            and self.templates.shared_only
            and template_name in self._PC_SHARED_SMOOTH
        ):
            match = find_template(
                screen, template, threshold, region=region,
                reference_size=reference_size, mode=MATCH_MODE_SMOOTH,
            )
        return match

    def _visible(self, screen: np.ndarray, template_name: str) -> bool:
        return self._locate(screen, template_name) is not None

    def _quick_wait_frame_scores(
        self, screen: np.ndarray, *, content_pixels: bool = False,
    ) -> tuple[float, float, float]:
        """快速战斗等待页判据得分：``(上边框覆盖率, 亮线邻域亮度, 火焰占比)``。

        判据本身（区域、HSV、门槛依据）在证据层 ``evidence/arena.py``，模拟器与
        PC 共用同一份口径；这里只负责按本机参考尺寸换算。
        """
        if content_pixels:
            return quick_wait_frame_scores(screen, reference_size=self._REFERENCE_SIZE, content_pixels=True)
        return quick_wait_frame_scores(screen, reference_size=self._REFERENCE_SIZE)

    def _quick_wait_visible(self, screen: np.ndarray) -> bool:
        """快速战斗等待页：黑框亮边落在暗底上 + 框底火焰，两半都成立才算。

        判定必须先于对手列表：等待页背景是压暗的列表（``list_ready`` 0.9263 仍在
        阈上）。亮边判据还要求上下邻域是暗的——大厅/剧情等画面也有亮行，但邻域
        是亮的；单看火焰也不行，那些画面底部同样有橙黄面积。
        """
        edge_cover, surround, fire_ratio = self._quick_wait_frame_scores(screen)
        # 缓存最近一帧得分，供转场失败日志归因（每帧覆盖，失败时即最后一帧）。
        self._quick_wait_last_scores = (edge_cover, surround, fire_ratio)
        return (
            edge_cover >= ARENA_QUICK_WAIT_EDGE_MIN_COVERAGE
            and surround <= ARENA_QUICK_WAIT_EDGE_SURROUND_MAX
            and fire_ratio >= ARENA_QUICK_WAIT_FIRE_MIN_RATIO
        )

    def _quick_result_visible(self, screen: np.ndarray) -> bool:
        """快速结算页（绿色「确认」键在正中偏左，普通 ``confirm`` 认不到）。"""
        return self._visible(screen, "quick_result_confirm")

    def _quick_overlay_visible(self, screen: np.ndarray) -> bool:
        return self._quick_wait_visible(screen) or self._quick_result_visible(screen)

    def _quick_count_title_visible(self, screen: np.ndarray) -> bool:
        """弹窗标题：模板匹配不过阈时，PC 后端按同类型映射退回精确文字。

        与 ``purchase_title`` 一样，PC 文案渲染原样约 0.73，模板过不了 0.90；
        标题是这张弹窗的专有判据，必须认得出，否则只能落到未知画面停止。
        """
        if self._visible(screen, "quick_count_title"):
            return True
        if not self.templates.shared_only:
            return False
        return (
            find_exact_text(
                screen,
                ARENA_REGIONS["quick_count_title"],
                "购买快速对战次数",
                ARENA_REFERENCE_SIZE,
            )
            is not None
        )

    def _quick_count_popup_visible(self, screen: np.ndarray) -> bool:
        """「购买快速对战次数」弹窗 —— 「取消」+ 标题双锚点。

        ⚠️ 单靠「取消」会串门（宠物领养 / 商店刷新 / 迷宫都能 1.0000），
        标题是专有判据（全库反例 ≤0.3067）。认出来也**绝不点「购买」**。
        先量「取消」再量标题：PC 标题要在认不出时退回 OCR（约 1.3 秒），
        用按钮先做便宜的预筛，别让每帧队伍页都去读字。
        """
        if not self._visible(screen, "quick_count_cancel"):
            return False
        return self._quick_count_title_visible(screen)

    def _quick_counts_exhausted(self, screen: np.ndarray) -> bool:
        """右侧闪电入口带橙色「+」= 快速对战次数用尽（点了会弹钻石购买框）。

        正常队伍页是暗闪电（``quick_switch_off``），与「+」角标互斥：
        实测正例 1.0000、最近反例 0.7149/0.7244，阈值 0.90 双向可分。
        """
        return self._visible(screen, "quick_exhausted_badge")

    def _ticket_popup_visible(self, screen: np.ndarray) -> bool:
        if self._visible(screen, "no_ticket"):
            return True
        if not self.templates.pc:
            return False
        return self._visible(screen, "purchase_cancel") or (
            self.templates.shared_only
            and _shared_purchase_cancel(screen, self.templates.purchase_cancel) is not None
        )

    def _on_npc_page(self, screen: np.ndarray) -> bool:
        """确认 NPC 交战对手页签；缺少对应模板时返回 False。"""

        template = self.templates.npc_title
        if template is None:
            return False
        match = find_template(
            screen,
            template,
            _NPC_TITLE_THRESHOLD,
            region=_NPC_TITLE_REGION,
            reference_size=self._REFERENCE_SIZE,
        )
        return match is not None or (
            find_exact_text(screen, _NPC_TITLE_REGION, "NPC交战对手", self._REFERENCE_SIZE) is not None
            and find_exact_text(screen, (1480, 335, 350, 86), "NPC对战", self._REFERENCE_SIZE) is not None
        )

    def _player_preferences_active(self, screen: np.ndarray) -> bool:
        """当前这一页是否允许应用玩家对战偏好。

        积分与英雄名单只服务于「交战对手」页签。显式 NPC 对战、自动切换后的 NPC 页，
        以及尝试切回玩家页却失败的那轮，都按原顺序挑人，不把玩家偏好套到 NPC 对手上。
        """
        return (
            self.opponent_source == "player"
            and not self._npc_fallback
            and not self._on_npc_page(screen)
        )

    def _preferences_skipped_reason(self, screen: np.ndarray) -> str:
        """不套用玩家偏好时的动作依据：NPC 页不得冒充「已按名单排序」。"""
        if self.opponent_source == "npc" or self._on_npc_page(screen):
            return "NPC 对战不套用避战/优先名单与积分偏好，按可挑战行直接挑选"
        return "已尝试切换对手页签，本轮不套用玩家偏好，按可挑战行直接挑选"

    def outcome_scores(
        self, screen: np.ndarray, *, quick: bool = False, content_pixels: bool = False,
    ) -> dict[str, float]:
        """结果锚点的原始最高分（只给"认不出"时的诊断用，不参与判定）。

        ``quick=True`` 读快速结算页的胜负横幅；页面判据（绿色确认键）与此无关。
        """

        names = (
            ("quick_result_victory", "quick_result_defeat")
            if quick
            else ("result_victory", "result_defeat", "result_rating")
        )
        scores: dict[str, float] = {}
        for name in names:
            region = self._REGIONS[name]
            template = getattr(self.templates, name)
            if content_pixels:
                x, y, width, height = region
                ref_w, ref_h = frame_geometry.REFERENCE_SIZE
                size = (min(width, ref_w - x), min(height, ref_h - y))
                with trace_reference_window(screen, screen, (x, y, *size)) as pixels:
                    match = find_best_template(pixels, template, reference_size=size)
            else:
                match = find_best_template(
                    screen, template, region, reference_size=self._REFERENCE_SIZE,
                )
            scores[name] = 0.0 if match is None else match.score
        return scores

    def observe_outcome(
        self, screen: np.ndarray, *, quick: bool = False, content_pixels: bool = False,
    ) -> ArenaOutcome:
        """读出这一局是赢、输，还是认不出。

        判据**与接力同源**（同一对结果页模板、同一组阈值，见 ``detect_resume_state``），
        不另定一套口径 —— 否则就会长出「接力认得出、跑起来认不出」的第二种说法。

        顺序不能颠倒：先看 ``result_victory``（只有赢才有），再看 ``result_defeat``
        （只有输才有）。``result_rating`` 留在最后兜底 —— 它只在旧基准夹具上有效、
        真机上只有 0.38（见 ``evidence/arena.py``），留着是为了「横幅还在淡入」的那几帧
        作为辅助判据。三个判据均未命中时返回 ``UNKNOWN``。

        快速结算页（``quick=True``）布局不同：只认专有的胜/负横幅，不用普通结算的
        ``result_rating``（快速页没有积分大数字）。认不出同样返回 ``UNKNOWN``。
        """
        def visible(name: str) -> bool:
            if not content_pixels:
                return self._visible(screen, name)
            return self._locate(screen, name, content_pixels=True) is not None

        if quick:
            if visible("quick_result_victory"):
                return ArenaOutcome.WIN
            if visible("quick_result_defeat"):
                return ArenaOutcome.LOSE
            return ArenaOutcome.UNKNOWN
        if visible("result_victory"):
            return ArenaOutcome.WIN
        if visible("result_defeat"):
            return ArenaOutcome.LOSE
        if visible("result_rating"):
            return ArenaOutcome.LOSE
        return ArenaOutcome.UNKNOWN

    @classmethod
    def _scaled_region(
        cls,
        screen: np.ndarray,
        region: tuple[int, int, int, int],
    ) -> tuple[int, int, int, int]:
        scale_x = screen.shape[1] / cls._REFERENCE_SIZE[0]
        scale_y = screen.shape[0] / cls._REFERENCE_SIZE[1]
        x, y, width, height = region
        return (
            round(x * scale_x),
            round(y * scale_y),
            round(width * scale_x),
            round(height * scale_y),
        )

    @classmethod
    def _opponent_region(
        cls, screen: np.ndarray, region: tuple[int, int, int, int], *, content_pixels: bool,
    ) -> np.ndarray | None:
        if content_pixels:
            if cls._REFERENCE_SIZE != frame_geometry.REFERENCE_SIZE:
                raise ValueError("original Arena opponent regions require the declared reference geometry")
            frame_geometry.require_render_frame(screen)
            clipped = frame_geometry.clip_legacy_region_to_render(region)
            if clipped is None or clipped[2:] != region[2:]:
                return None
            x, y, width, height = clipped
        else:
            x, y, width, height = cls._scaled_region(screen, region)
        if width < 3 or height < 3:
            return None
        return screen[y:y + height, x:x + width]

    @classmethod
    def _opponent_roster_changed(
        cls, before: np.ndarray, after: np.ndarray, *, content_pixels: bool = False,
    ) -> bool:
        if before.shape != after.shape:
            return False
        for cy in OPPONENT_ROWS:
            for cx in OPPONENT_COLUMNS:
                region = (cx - OPPONENT_RADIUS, cy - OPPONENT_RADIUS,
                          2 * OPPONENT_RADIUS, 2 * OPPONENT_RADIUS)
                previous = cls._opponent_region(before, region, content_pixels=content_pixels)
                current = cls._opponent_region(after, region, content_pixels=content_pixels)
                if previous is not None and current is not None and meaningful_change(previous, current):
                    return True
        return False

    def opponent_availability(
        self,
        screen: np.ndarray,
        *,
        content_pixels: bool = False,
    ) -> tuple[bool | None, bool | None, bool | None]:
        availability: list[bool | None] = []
        for region in self._OPPONENT_STATUS_REGIONS:
            sample = self._opponent_region(screen, region, content_pixels=content_pixels)
            if sample is None or sample.size == 0:
                availability.append(None)
                continue
            roi = cv2.cvtColor(sample, cv2.COLOR_RGB2HSV)
            red = (
                ((roi[:, :, 0] <= 10) | (roi[:, :, 0] >= 170))
                & (roi[:, :, 1] >= 60)
                & (roi[:, :, 2] >= 35)
            )
            ratio = float(np.mean(red))
            availability.append(
                False
                if ratio >= self._FAILED_RED_MIN_RATIO
                else True
                if ratio <= self._AVAILABLE_RED_MAX_RATIO
                else None
            )
        return tuple(availability)

    def has_safe_opponent(self, screen: np.ndarray) -> bool:
        # 「安全」的口径与 ``_list_action`` 完全一致：可挑战**且**（若启用筛选）
        # 不被名单否掉 —— 否则刷新确认循环会把「可挑战但全被名单否掉」的列表
        # 当成到位，与 ``_list_action`` 的判定来回打架（乒乓刷新）。
        safe = [
            index
            for index, value in enumerate(self.opponent_availability(screen))
            if value is True
        ]
        if self.opponent_filter is not None and safe:
            safe = list(self.opponent_filter(screen, safe))
        return bool(safe)

    def opponent_points(
        self, screen: np.ndarray
    ) -> tuple[Optional[int], Optional[int], Optional[int]]:
        """本页三行积分（带缓存）。读数的区域与口径见 ``games/epic7/arena_points``。

        ⚠️ 缓存是**派生数据**，不参与 ``preview()`` 的快照还原：空跑那一趟读过一次，
        真实循环就该直接用，不必再 OCR 一遍（一次约 0.4 秒，每帧跑会拖慢整条路线）。

        只读「还算干净」的次数：列表刚刷出来那一两帧数字还没画，读到全 None 不等于
        「这一页没有积分」。读满 ``_POINTS_MAX_ATTEMPTS`` 帧仍缺就按缺的处理，
        不再无休止地读下去。
        """
        if (
            self.opponent_preference == "none"
            or not self._player_preferences_active(screen)
        ):
            return (None, None, None)
        if self._points is not None:
            return self._points
        points = self._read_opponent_points(screen)
        self._points_attempts += 1
        if all(value is not None for value in points) or (
            self._points_attempts >= self._POINTS_MAX_ATTEMPTS
        ):
            self._points = points
        return points

    def _read_opponent_points(self, screen: np.ndarray):
        return read_opponent_points(screen)

    def _reset_points(self) -> None:
        """列表换了一批（刷新 / 打完回列表）⇒ 旧读数作废。"""
        self._points = None
        self._points_attempts = 0

    def rank_opponents(
        self, screen: np.ndarray, safe: Sequence[int]
    ) -> tuple[list[int], str]:
        """按积分偏好排序可挑战行，并返回可记录的依据。
        有读数时仅排序可读行；全无读数返回空列表，调用方随机挑选。
        偏好不是安全判据，候选仍须满足挑战资格。
        """
        if (
            self.opponent_preference == "none"
            or not self._player_preferences_active(screen)
        ):
            return [], "未指定对手偏好"
        points = self.opponent_points(screen)
        known = [(points[index], index) for index in safe if points[index] is not None]
        if not known:
            missing = "/".join(str(index + 1) for index in safe)
            return [], f"对手偏好未生效：第{missing}行积分读不出，本页按原顺序挑选"
        highest = self.opponent_preference == "highest"
        known.sort(key=lambda item: (item[0], item[1]), reverse=highest)
        ranked = [index for _value, index in known]
        shown = "、".join(f"第{index + 1}行 {points[index]}" for index in ranked)
        label = "积分最高" if highest else "积分最低"
        skipped = len(safe) - len(known)
        suffix = f"（另有{skipped}行积分读不出，未参与）" if skipped else ""
        return ranked, f"对手偏好={label}：{shown}{suffix}"

    def order_by_preference(
        self, screen: np.ndarray, rows: Sequence[int]
    ) -> list[int]:
        """按积分偏好给**给定的几行**排序；读不出积分的行排到最后。

        ⚠️ 与 ``rank_opponents`` 的分工：那个是「没有名单时，从可挑战行里挑一行」，
        会连带生成日志文案；这个是给「已经按优先名单分好组」的调用方用的纯排序，
        只负责组内先后。读不出积分的行不丢弃 —— 它们仍然能打，只是排后面。
        """
        ordered = list(rows)
        if (
            self.opponent_preference == "none"
            or len(ordered) < 2
            or not self._player_preferences_active(screen)
        ):
            return ordered
        points = self.opponent_points(screen)
        known = [(points[index], index) for index in ordered if points[index] is not None]
        unknown = [index for index in ordered if points[index] is None]
        highest = self.opponent_preference == "highest"
        known.sort(key=lambda item: (item[0], item[1]), reverse=highest)
        return [index for _value, index in known] + unknown

    def free_refresh_confirm(
        self, screen: np.ndarray, *, content_pixels: bool = False,
    ) -> Optional[Match]:
        match = find_free_refresh_confirm(
            screen,
            self.templates.refresh_title,
            self.templates.refresh_free,
            self.templates.refresh_confirm,
            self._THRESHOLDS["refresh_confirm"],
            content_pixels=content_pixels,
        )
        if not self.templates.shared_only:
            return match
        if match is None:
            if self._refresh_popup_title(screen, content_pixels=content_pixels) is None or _refresh_confirm_text(
                screen, self.templates.refresh_free, _FREE_REFRESH_OFFER_REGION,
                "免费", self._REFERENCE_SIZE, content_pixels=content_pixels,
            ) is None:
                return None
            match = _refresh_confirm_text(
                screen, self.templates.refresh_confirm, _FREE_REFRESH_CONFIRM_REGION,
                "确认", self._REFERENCE_SIZE, content_pixels=content_pixels,
            )
        if match is None or not _enabled_green_confirm(
            screen, match.center, content_render=screen if content_pixels else None,
        ):
            return None
        return match

    def _refresh_popup_title(
        self, screen: np.ndarray, *, content_pixels: bool = False,
    ) -> Match | None:
        return _refresh_confirm_text(
            screen, self.templates.refresh_title, _FREE_REFRESH_TITLE_REGION,
            "更新交战对手", self._REFERENCE_SIZE, content_pixels=content_pixels,
        )

    def _shared_refresh_popup_visible(self, screen: np.ndarray) -> bool:
        # 单标题相似度只能阻断背景输入，确认免费刷新仍须用文字和按钮证据。
        return find_template(
            screen, self.templates.refresh_title, 0.80,
            region=_FREE_REFRESH_TITLE_REGION, reference_size=self._REFERENCE_SIZE,
            mode=MATCH_MODE_SMOOTH,
        ) is not None

    def _rank_promotion_match(self, screen: np.ndarray, *, close_hint: bool = False) -> Match | None:
        return find_rank_promotion_confirm(
            screen,
            self.templates.rank_promotion_arrow,
            self.templates.rank_confirm,
            self._THRESHOLDS["rank_promotion_arrow"],
            close_hint=self.templates.rank_close_hint if close_hint else None,
            shared_only=self.templates.shared_only,
        )

    def paid_refresh_confirm(
        self, screen: np.ndarray, *, content_pixels: bool = False,
    ) -> Optional[Match]:
        """金币报价的「更新交战对手」确认；金额变化不影响判据。"""
        return find_gold_refresh_confirm(
            screen,
            self.templates.refresh_title,
            self.templates.refresh_free,
            self.templates.refresh_confirm,
            self._THRESHOLDS["refresh_confirm"],
            content_pixels=content_pixels,
            title_match=self._refresh_popup_title(screen, content_pixels=content_pixels),
        )

    def skystone_offer_selected(self, screen: np.ndarray) -> Optional[Match]:
        """「购买旗帜」右侧天空石报价已选中。缺图时不作数。"""
        return find_skystone_offer(screen, self.templates.skystone_ticket_offer)

    def is_in_state(self, screen: np.ndarray, state: "ArenaState") -> bool:
        """True when the screen has actually settled into ``state``.

        SELECTED is special: the ``challenge`` button is visible in both LIST and
        SELECTED, but only becomes the dominant (active) button after an opponent is
        selected. We treat SELECTED as reached once ``challenge`` out-scores
        ``list_ready``, which is the reliable signal that the selection registered.
        """
        if state == ArenaState.SELECTED:
            challenge = self._locate(screen, "challenge")
            list_ready = self._locate(screen, "list_ready")
            selected = classify_arena_selected_scores(
                challenge.score if challenge is not None else None,
                list_ready.score if list_ready is not None else None,
            ) is EvidenceState.SAFE
            return selected and not self._shared_refresh_popup_visible(screen)
        if state == ArenaState.TEAM:
            normal_start = self._locate(screen, "battle_start")
            return observe_pre_battle(
                self.templates.quick_battle,
                screen,
                normal_start=normal_start,
            ).mode is not PreBattleMode.UNKNOWN
        if state == ArenaState.QUICK_WAIT:
            # 等待页判据是「上边框 + 火焰」双判据，不走通用的单模板分支，
            # 否则转场循环仍会用那块小边框模板、与 _quick_wait_visible 判据不一致。
            return self._quick_wait_visible(screen)
        return self._visible(screen, self._STATE_TEMPLATE[state]) and not (
            state == ArenaState.LIST
            and (
                self._shared_refresh_popup_visible(screen)
                # 快速等待页背景是压暗的对手列表（list_ready 实测 0.9263）；
                # 快速结算页同理。两者在场时都不许把这一帧当成可点列表。
                or self._quick_overlay_visible(screen)
            )
        )

    def action_source_visible(self, screen: np.ndarray, action: Action) -> bool:
        if action.name in ("select-skystone-offer", "purchase-skystone-ticket"):
            # 来源仍在 = 旗帜购买弹窗未关闭 ⇒ 这一下没生效，按公共口径补点。
            return self._ticket_popup_visible(screen)
        if action.name == "purchase-friendship-ticket":
            # 购买提交后，标题或取消任一仍在即保留来源（弹窗还在 = 这一下没生效）。
            # PC 样本标题/取消/报价均1.0、no_ticket缺失，底层开战分0.9379。
            # 关闭弹窗仍使用专有双锚点，不以此宽来源判据授权取消。
            popup_evidence = self._visible(screen, "purchase_title") or self._visible(
                screen, "purchase_cancel"
            )
            return popup_evidence or (
                self.templates.shared_only and self._ticket_popup_visible(screen)
            ) or (
                self._visible(screen, "no_ticket")
                and self._visible(screen, "friendship_ticket_offer")
                and self._visible(screen, "ticket_purchase_button")
            )
        if action.name == "switch-to-normal-battle":
            # 切换前后都还是「队伍页」，不能拿页名当回执：只有 QUICK 消失、
            # 普通「战斗开始」可见才算这一下真的生效，否则原地重复点切换控件。
            normal_start = self._locate(screen, "battle_start")
            return observe_pre_battle(
                self.templates.quick_battle,
                screen,
                normal_start=normal_start,
            ).mode is PreBattleMode.QUICK
        if action.name == "start-quick-battle":
            # 只有「快速页仍在、且按钮还能定位」才算来源未离开。来源仍在时
            # Runner 会按基类口径补点（最多 4 次）；一旦出现次数购买弹窗或
            # 用尽角标，_retry_block_reason 会拦住补点，避免落到购买入口。
            normal_start = self._locate(screen, "battle_start")
            pre_battle = observe_pre_battle(
                self.templates.quick_battle,
                screen,
                normal_start=normal_start,
            )
            return (
                pre_battle.mode is PreBattleMode.QUICK
                and pre_battle.quick_point is not None
            )
        if action.name == "switch-to-quick-battle":
            # 来源仍在 = 还是普通战斗队伍页、闪电入口可见且没有「+」角标。
            # 有「+」（次数用尽）时同位置会弹钻石购买框：_retry_block_reason
            # 会拦住补点，只等不点。
            normal_start = self._locate(screen, "battle_start")
            pre_battle = observe_pre_battle(
                self.templates.quick_battle,
                screen,
                normal_start=normal_start,
            )
            return (
                pre_battle.mode is PreBattleMode.NORMAL
                and self._visible(screen, "quick_switch_off")
            )
        if action.name == "quick-confirm-result":
            # 快速结算的确认键在正中偏左，普通 ``confirm``（右下角）不命中。
            return self._quick_result_visible(screen)
        if action.name == "refresh-opponents":
            return self.is_in_state(screen, ArenaState.LIST) and all(
                value is False for value in self.opponent_availability(screen)
            )
        if action.name == "claim-weekly-reward":
            # 红点仍在 = 领取动作还没生效；它消失且仍在列表页 = 已达目标。
            # 不把「图标变灰」当目标：实测领取后图标仍以 0.9137 命中。
            return self._claimable_weekly_reward(screen) is not None
        if action.name == "confirm-result":
            return self._visible(screen, "confirm")
        if action.name == "confirm-rank":
            return self._rank_promotion_match(screen) is not None
        if action.source_state is None:
            return False
        return self.is_in_state(screen, action.source_state)

    def action_target_state(
        self,
        screen: np.ndarray,
        action: Action,
    ) -> ArenaState | None:
        if action.name in _PURCHASE_ACTIONS:
            # 购买回执不是「队伍页出现」：弹窗还在时，后面那层队伍页照样能被
            # battle_start 命中（PC 真机帧 0.9379），把它当回执就会再次提交购买。
            # 两道独立判据：来源仍在，或弹窗标题/取消任一有正向证据 —— 任一成立
            # 就返回 None（目标未达成），等回执明确或超时停下对账。
            if self.action_source_visible(screen, action) or self._visible(
                screen, "purchase_title"
            ) or self._visible(screen, "purchase_cancel"):
                return None
        if action.name == "switch-to-normal-battle":
            normal_start = self._locate(screen, "battle_start")
            pre_battle = observe_pre_battle(
                self.templates.quick_battle,
                screen,
                normal_start=normal_start,
            )
            if pre_battle.mode is PreBattleMode.NORMAL and normal_start is not None:
                return ArenaState.TEAM
            # 切换控件偶尔直接把这一局带进战斗；照常监督，但授权保持关闭。
            if self.is_in_state(screen, ArenaState.BATTLE):
                return ArenaState.BATTLE
            return None
        if action.name == "start-quick-battle":
            # 快速战斗先进入只读等待页（过场），也可能直接进战斗或直接到结算页。
            # 四种落点都算这一下已经生效；其余画面（含无法识别的次数弹窗）
            # 一律不确认，只等待超时留证。
            # 先确认胜负结算：等待页可能在两次采样之间结束。
            if self.is_in_state(screen, ArenaState.QUICK_RESULT):
                return ArenaState.QUICK_RESULT
            if self.is_in_state(screen, ArenaState.QUICK_WAIT):
                return ArenaState.QUICK_WAIT
            if self.is_in_state(screen, ArenaState.BATTLE):
                return ArenaState.BATTLE
            if self.is_in_state(screen, ArenaState.RESULT):
                return ArenaState.RESULT
            # 旗帜用完时客户端**不切页**，只在队伍页上弹「购买旗帜」浮层 —— 这一下
            # 已被拒绝，不是「等待页还没渲染」。当场确认落点、交回决策，由
            # ``next_action`` 顶部那套「买 / 不买 / 体面停」按用户选项收尾。
            # 留在这里只会按「来源仍在」补点到超时：2026-12-12 模拟器实跑连点 4 次、
            # 47 秒后报转场失败，而画面一直是压着购买浮层的队伍页。
            if self._ticket_popup_visible(screen):
                return ArenaState.TEAM
            return None
        if action.name == "switch-to-quick-battle":
            # 切换生效 = 队伍页变成快速战斗版（宽按钮 + 白色切换控件）。
            # 只认 QUICK：普通页仍在（含被弹窗遮住、battle_start 透过遮罩命中）
            # 都不算生效，避免把钻石购买弹窗误当成功。
            normal_start = self._locate(screen, "battle_start")
            pre_battle = observe_pre_battle(
                self.templates.quick_battle,
                screen,
                normal_start=normal_start,
            )
            if pre_battle.mode is PreBattleMode.QUICK:
                return ArenaState.TEAM
            # 与切回普通对称：偶尔直接把这一局带进战斗，照常监督但不给开战授权。
            if self.is_in_state(screen, ArenaState.BATTLE):
                return ArenaState.BATTLE
            return None
        if action.name == "quick-confirm-result":
            if self.is_in_state(screen, ArenaState.LIST):
                return ArenaState.LIST
            # 段位变化弹窗是全局机制（胜场升段、负场掉段），目标含 CONFIRMING，
            # 复用现成的列表 / 段位弹窗处理。
            if self._rank_promotion_match(screen) is not None:
                return ArenaState.CONFIRMING
            return None
        if action.name == "claim-weekly-reward":
            return (
                ArenaState.LIST
                if self.is_in_state(screen, ArenaState.LIST)
                and self._claimable_weekly_reward(screen) is None
                else None
            )
        if action.name == "confirm-result":
            if self.is_in_state(screen, ArenaState.LIST):
                return ArenaState.LIST
            if self._rank_promotion_match(screen) is not None:
                return ArenaState.CONFIRMING
            return None
        if action.name == "confirm-rank":
            return (
                ArenaState.LIST
                if self.is_in_state(screen, ArenaState.LIST)
                else None
            )
        for target in action.target_states:
            if self.is_in_state(screen, target):
                return target
        return None

    def _opponent_point(
        self,
        screen: np.ndarray,
        index: int,
        *,
        content_pixels: bool = False,
    ) -> tuple[int, int]:
        anchor = (
            self._locate(screen, "list_ready", content_pixels=True)
            if content_pixels else self._locate(screen, "list_ready")
        )
        if anchor is None:
            raise RuntimeError("选择对手时对手列表锚点丢失")
        offset = self._OPPONENT_OFFSETS[index]
        return (
            anchor.center[0] + offset[0],
            anchor.center[1] + offset[1],
        )

    def _refresh_point(self, screen: np.ndarray, *, content_pixels: bool = False) -> tuple[int, int]:
        anchor = (
            self._locate(screen, "list_ready", content_pixels=True)
            if content_pixels else self._locate(screen, "list_ready")
        )
        if anchor is None:
            raise RuntimeError("刷新对手时对手列表锚点丢失")
        return (
            anchor.center[0] + self._REFRESH_OFFSET[0],
            anchor.center[1] + self._REFRESH_OFFSET[1],
        )

    def _claimable_weekly_reward(self, screen: np.ndarray) -> Optional[tuple[int, int]]:
        """标题与红点均成立时返回奖励点击位置。
        三帧标题均1.0000；标题中心(115,701)加偏移至宝石中心(319,709)。
        标定点击后3.5秒红点清零；不可用可变次数文字定位。
        """
        if self.weekly_reward_checked:
            return None
        title = self._locate(screen, "weekly_reward_title")
        if title is None:
            return None
        if weekly_reward_dot_pixels(screen) < WEEKLY_REWARD_DOT_MIN_PIXELS:
            return None
        return (
            title.center[0] + self._WEEKLY_REWARD_OFFSET[0],
            title.center[1] + self._WEEKLY_REWARD_OFFSET[1],
        )

    def _list_action(self, screen: np.ndarray) -> Action:
        availability = self.opponent_availability(screen)
        safe = [index for index, value in enumerate(availability) if value is True]
        preferences = self._player_preferences_active(screen)
        filtered_out = False
        note = ""
        if preferences and self.opponent_filter is not None and safe:
            # 过滤器返回的是**排好序**的行：优先名单组在前，普通组在后。
            filtered = list(self.opponent_filter(screen, safe))
            filtered_out = len(filtered) < len(safe)
            safe = filtered
            note = self.filter_note
        if safe:
            if self._selected_opponent in safe:
                # 已经选定了行（重试 / 转场未确认）：原样返回，不再读一次积分。
                return Action(
                    name="select-opponent",
                    point=self._opponent_point(screen, self._selected_opponent),
                    source_state=ArenaState.LIST,
                    target_states=(ArenaState.SELECTED,),
                    reason="已选定对手行，等待对手详情页",
                )
            if preferences and self.opponent_filter is not None:
                # 顺序已由过滤器定好（优先名单组 → 组内按积分），直接取第一行。
                self._selected_opponent = safe[0]
                why = note or "已按优先名单与积分偏好排序"
            elif preferences:
                ranked, why = self.rank_opponents(screen, safe)
                self._selected_opponent = (
                    ranked[0] if ranked else self.choose_opponent(safe)
                )
            else:
                # NPC 页 / 显式 NPC / 切页签失败后：名单与积分偏好都不适用，
                # 动作依据必须如实说明，不能借用「已按优先名单排序」的说法。
                why = self._preferences_skipped_reason(screen)
                self._selected_opponent = (
                    safe[0]
                    if self.opponent_filter is not None
                    else self.choose_opponent(safe)
                )
            # 记下这一局是从哪个页签选的：结算行要能说清打的是玩家还是 NPC。
            self.battle_kinds.add("npc" if self._on_npc_page(screen) else "player")
            return Action(
                name="select-opponent",
                point=self._opponent_point(screen, self._selected_opponent),
                source_state=ArenaState.LIST,
                target_states=(ArenaState.SELECTED,),
                reason=f"{why}；安全对手行已确认，等待对手详情页",
            )
        if all(value is False for value in availability):
            self._selected_opponent = None
            # 刷新之后列表整批换掉，上一页的积分读数必须作废。
            self._reset_points()
            return Action(
                name="refresh-opponents",
                point=self._refresh_point(screen),
                source_state=ArenaState.LIST,
                target_states=(ArenaState.LIST,),
                reason="三名对手均不可挑战，等待刷新后的安全列表",
            )
        if filtered_out:
            # 与「均不可挑战」同一个出口：整页没有一行是「可挑战且通过名单」的。
            # 免费与金币确认弹窗分别由各自判据授权；金币只在次数上限内点击，
            # 次数用尽仍无可用行时由 Runner 安全收尾。
            self._selected_opponent = None
            self._reset_points()
            return Action(
                name="refresh-opponents",
                point=self._refresh_point(screen),
                source_state=ArenaState.LIST,
                target_states=(ArenaState.LIST,),
                reason="可挑战的对手均被避战名单否掉，等待刷新出新一批",
            )
        raise RuntimeError("竞技场对手行无法安全分类")

    def observe_battle(
        self,
        screen: np.ndarray,
        previous_screen: np.ndarray | None,
    ) -> BattleObservation:
        ticket_popup_visible = self._ticket_popup_visible(screen)
        if self.templates.shared_only and not ticket_popup_visible:
            rank_confirm = self._rank_promotion_match(screen)
            if rank_confirm is not None:
                return BattleObservation(
                    pre_battle_visible=False,
                    battle_visible=False,
                    result_visible=False,
                    frame_valid=valid_game_frame(screen),
                    auto_state=AutoBattleState.UNKNOWN,
                    allowed_action=("confirm-vs", rank_confirm.center),
                    auto_evidence="前景=段位确认（晋级箭头与可用确认键）",
                )
        start = self._locate(screen, "battle_start")
        pre_battle = observe_pre_battle(
            self.templates.quick_battle,
            screen,
            normal_start=start,
        )
        controls = observe_battle_controls(screen)
        auto_match = self._locate(screen, "auto_off")
        # 次数用尽购买弹窗若压在前景：监督只观察、不代点任何东西（底下可能是队伍页）。
        quick_count_popup = self._quick_count_popup_visible(screen)
        auto_score = "无" if auto_match is None else f"{auto_match.score:.4f}"
        # 共享 resolve_auto_state 合并布局强证据与图标弱证据。
        resolved = resolve_auto_state(controls, auto_match is not None)
        auto_state = {
            BattleControls.AUTO_CONTROLS: AutoBattleState.AUTO,
            BattleControls.MANUAL_CONTROLS: AutoBattleState.MANUAL,
            BattleControls.TRANSITION: AutoBattleState.UNKNOWN,
        }[resolved]
        auto_evidence = f"布局={controls.value} 自动关图标={auto_score}"
        if resolved is not controls:
            auto_evidence += " 来源=右上角自动关闭图标"
        result = self._locate(screen, "confirm")
        # VS 段位确认页（PC 独有）：点完「战斗开始」后、真正进战斗前的一道拦截页。
        # 与购买弹窗同类，都是"战前拦截"，交给监督点掉即可；模拟器无此模板 → 整段跳过。
        vs_confirm = None
        if self.templates.vs_confirm is not None:
            vs_confirm = find_template(
                screen,
                self.templates.vs_confirm,
                _VS_CONFIRM_THRESHOLD,
                region=_VS_CONFIRM_REGION,
                reference_size=self._REFERENCE_SIZE,
            )
        progressing = (
            auto_state is AutoBattleState.AUTO
            and valid_game_frame(screen)
            and meaningful_change(previous_screen, screen)
        )
        return BattleObservation(
            pre_battle_visible=pre_battle.mode is not PreBattleMode.UNKNOWN,
            battle_visible=battle_scene_visible(screen),
            result_visible=result is not None,
            frame_valid=valid_game_frame(screen),
            auto_state=auto_state,
            auto_point=(
                auto_match.center
                if auto_match is not None
                else (
                    round(
                        self._AUTO_CLICK_POINT[0]
                        * screen.shape[1]
                        / self._REFERENCE_SIZE[0]
                    ),
                    round(
                        self._AUTO_CLICK_POINT[1]
                        * screen.shape[0]
                        / self._REFERENCE_SIZE[1]
                    ),
                )
                if auto_state is AutoBattleState.MANUAL
                else None
            ),
            business_progress=progressing,
            allowed_action=(
                None
                if quick_count_popup
                else ("confirm-vs", vs_confirm.center)
                if vs_confirm is not None
                else None
                if ticket_popup_visible
                else ("switch-to-normal-battle", pre_battle.switch_point)
                if pre_battle.mode is PreBattleMode.QUICK
                and pre_battle.switch_point is not None
                else ("battle-start", start.center)
                if pre_battle.mode is PreBattleMode.NORMAL and start is not None
                else None
            ),
            pre_battle_business_visible=ticket_popup_visible or quick_count_popup,
            auto_evidence=auto_evidence,
        )

    def next_action(self, screen: np.ndarray) -> Action:
        # 「购买快速对战次数」弹窗（次数用尽）：压住队伍页时 battle_start 仍会透过
        # 遮罩命中 0.9993，继续按队伍页分派就会点到被遮住的按钮上。它是**没有任何
        # 合法选项**的弹窗（不允许用钻石），认出即 fail-closed 停、只关不买。
        # ⚠️ 必须先于旗帜购买弹窗判定：ticket_purchase_button 在这张弹窗上只差
        # 0.008 过阈（0.9123 / 0.92，区域正好盖住它的「购买」键）。
        if self.state in (
            ArenaState.TEAM,
            ArenaState.BATTLE,
            ArenaState.QUICK_WAIT,
        ) and self._quick_count_popup_visible(screen):
            raise QuickCountExhausted(
                "竞技场出现「购买快速对战次数」弹窗：次数已用尽，不使用钻石购买",
                screen=screen,
            )
        if self.state in (ArenaState.LIST, ArenaState.SELECTED) and self._shared_refresh_popup_visible(screen):
            raise RuntimeError("「更新交战对手」确认窗仍在，等待当前刷新流程处理")
        # 购买旗帜弹窗：旗帜耗尽时由游戏弹出，压在「队伍选择」(TEAM) 或战斗前 (BATTLE)
        # 之上。必须优先于状态分派处理，否则会去点被弹窗遮住、变灰不可用的「战斗开始」
        # 而卡死。弹窗在场 = 标题(no_ticket) 或「取消」按钮(purchase_cancel) 任一命中
        # （PC 多版渲染下后者更稳）。能确认廉价（友情点/绿叶）报价才买；否则按资源耗尽
        # 优雅停止（落到 _close_out 用「取消」关掉弹窗再回家），避免误扣钻石。
        ticket_popup = self.state in (ArenaState.TEAM, ArenaState.BATTLE) and (
            self._ticket_popup_visible(screen)
        )
        if ticket_popup:
            if self.templates.shared_only and _confirmed_purchase_cancel(screen, self.templates) is None:
                raise TicketExhausted("旗帜购买弹窗前景证据不足，停止购旗")
            if self.ticket_mode == "skystone":
                # 右侧报价必须带选中框的独立证据；缺图、超上限、证据不全一律收工，
                # 不退回友情点分支把资源花在没授权的选项上。
                if self.templates.skystone_ticket_offer is None:
                    raise TicketExhausted("已开启天空石购旗，但缺少右侧报价的画面证据")
                if self.skystone_purchase_count >= self.max_skystone_purchases:
                    raise TicketExhausted("天空石购旗次数已达上限")
                selected = self.skystone_offer_selected(screen)
                if selected is None:
                    return Action(
                        name="select-skystone-offer",
                        point=self._SKYSTONE_OFFER_POINT,
                        source_state=self.state,
                        target_states=(ArenaState.TEAM, ArenaState.BATTLE),
                        reason="切换至天空石报价；尚未执行购买",
                    )
                purchase = self._locate(screen, "ticket_purchase_button")
                if purchase is None:
                    raise TicketExhausted("天空石报价已选中，但购买入口证据不完整")
                self.skystone_purchase_count += 1
                return Action(
                    name="purchase-skystone-ticket",
                    point=purchase.center,
                    source_state=self.state,
                    target_states=(ArenaState.TEAM,),
                    reason=(
                        "资源=天空石 报价=30 获得旗帜=5 选择=右侧已确认 "
                        f"次数={self.skystone_purchase_count}/{self.max_skystone_purchases} "
                        f"报价匹配={selected.score:.3f}"
                    ),
                )
            offer = self._locate(screen, "friendship_ticket_offer")
            purchase = self._locate(screen, "ticket_purchase_button")
            if offer is None or purchase is None:
                if offer is not None:
                    detail = "友情点报价已确认，但购买键认不出"
                elif purchase is not None:
                    detail = (
                        "未识别到可购买的友情点报价"
                        "（应为 100 友情点换 5 旗帜；今日已购买时会显示冷却倒计时）"
                    )
                else:
                    detail = "友情点报价与购买键都认不出（应为 100 友情点换 5 旗帜）"
                raise TicketExhausted(f"旗帜已用尽：{detail}；未做任何购买")
            return Action(
                name="purchase-friendship-ticket",
                point=purchase.center,
                source_state=self.state,
                target_states=(ArenaState.TEAM,),
                reason="资源=友情点 报价=100 获得旗帜=5 选择=左侧已确认 "
                f"报价匹配={offer.score:.3f} 购买按钮匹配={purchase.score:.3f}",
            )

        if self.state == ArenaState.CONFIRMING:
            if self._visible(screen, "list_ready"):
                if self._cycle_pending:
                    self.completed_cycles += 1
                    self._cycle_pending = False
                self.state = ArenaState.LIST
                return self._list_action(screen)
            quick_confirm = self._locate(screen, "quick_result_confirm")
            if quick_confirm is not None:
                # 快速结算页仍在（确认那一下没点生效）：用快速专用锚点续点，
                # 普通 ``confirm`` 在右下角不会命中这一页。
                return Action(
                    name="quick-confirm-result",
                    point=quick_confirm.center,
                    source_state=ArenaState.CONFIRMING,
                    target_states=(ArenaState.CONFIRMING, ArenaState.LIST),
                    reason="快速结算确认按钮仍在，等待列表或段位弹窗",
                )
            if self._visible(screen, "confirm"):
                return Action(
                    name="confirm-result",
                    point=self._locate(screen, "confirm").center,
                    source_state=ArenaState.CONFIRMING,
                    target_states=(ArenaState.CONFIRMING, ArenaState.LIST),
                    reason="结果确认按钮仍在，等待列表或段位弹窗",
                )
            rank_confirm = self._rank_promotion_match(screen, close_hint=True)
            if rank_confirm is not None:
                return Action(
                    name="confirm-rank",
                    point=rank_confirm.center,
                    source_state=ArenaState.CONFIRMING,
                    target_states=(ArenaState.LIST,),
                    reason="段位提升弹窗证据完整，等待返回列表",
                )
            raise RuntimeError("结果确认后应回到对手列表")

        quick_fallback = False
        if self.state == ArenaState.TEAM:
            pre_battle = observe_pre_battle(
                self.templates.quick_battle,
                screen,
                normal_start=self._locate(screen, "battle_start"),
            )
            if self.quick_battle_enabled:
                # 选项优先于队伍页现状（用户口径）：开启 ⇒ 必须是快速战斗；
                # 次数用尽 ⇒ 自动转普通战斗，不停下来；都不成立才继续往下走普通开战。
                if pre_battle.mode is PreBattleMode.QUICK:
                    if pre_battle.quick_point is None:
                        # 认不出快速按钮时不猜坐标，也不静默降级成普通战斗。
                        raise UnrecognizedScreen(
                            "已开启快速战斗，但快速战斗按钮无法定位；"
                            "不使用钻石购买次数，也不盲点"
                        )
                    return Action(
                        name="start-quick-battle",
                        point=pre_battle.quick_point,
                        source_state=ArenaState.TEAM,
                        # 先进入只读等待页；也可能直接进战斗或直接到结算页。
                        # 等待页在 PC 上只亮 1~3 秒，错过时屏幕已在**快速**结算页；
                        # 胜/负都算这一下已生效，交给结算确认补记战绩。
                        target_states=(
                            ArenaState.QUICK_WAIT,
                            ArenaState.BATTLE,
                            ArenaState.QUICK_RESULT,
                            ArenaState.RESULT,
                            # 旗帜用完时开战被拒：客户端留在队伍页并弹购买浮层，
                            # 这一档同样是「点击已生效」，只是结局回到队伍页，
                            # 由下一轮决策按选项买 / 不买，不在转场里空等。
                            ArenaState.TEAM,
                        ),
                        reason=(
                            "已开启快速战斗，点击快速战斗按钮进入战斗；"
                            "不使用钻石购买次数"
                        ),
                    )
                if pre_battle.mode is PreBattleMode.NORMAL:
                    if self._quick_counts_exhausted(screen):
                        # 次数用尽：同一颗入口会弹钻石购买框 ⇒ 只打普通战斗。
                        # 这里**不是错误**，直接落到下面的普通开战分派；记下原因，
                        # 让动作依据能说明「为什么这一局没走快速战斗」。
                        quick_fallback = True
                    else:
                        switch = self._locate(screen, "quick_switch_off")
                        if switch is None:
                            raise UnrecognizedScreen(
                                "已开启快速战斗，但队伍页既没有快速按钮也认不出切换入口"
                            )
                        return Action(
                            name="switch-to-quick-battle",
                            point=switch.center,
                            source_state=ArenaState.TEAM,
                            target_states=(ArenaState.TEAM, ArenaState.BATTLE),
                            starts_battle=False,
                            reason="已开启快速战斗；先把队伍页切换到快速战斗，不产生开战授权",
                        )
            elif pre_battle.mode is PreBattleMode.QUICK:
                if pre_battle.switch_point is not None:
                    return Action(
                        name="switch-to-normal-battle",
                        point=pre_battle.switch_point,
                        source_state=ArenaState.TEAM,
                        target_states=(ArenaState.TEAM, ArenaState.BATTLE),
                        starts_battle=False,
                        reason="快速战斗覆盖普通按钮，先切换到普通战斗，不产生开战授权",
                    )

        if self.state is ArenaState.QUICK_WAIT:
            # 只读等待段由 Runner 的专用等待器推进；走到这里说明有人绕过了它，
            # 宁可如实报「未识别」，也不在这里发明点击。
            raise UnrecognizedScreen("竞技场画面[快速战斗等待中]只读，不产生点击")

        if self.state is ArenaState.QUICK_RESULT:
            match = self._locate(screen, "quick_result_confirm")
            if match is None:
                raise UnrecognizedScreen("竞技场画面[快速战斗结算]未识别")
            return Action(
                name="quick-confirm-result",
                point=match.center,
                source_state=ArenaState.QUICK_RESULT,
                # 段位变化弹窗是全局机制（升段/掉段），目标含 CONFIRMING 复用现成处理。
                target_states=(ArenaState.CONFIRMING, ArenaState.LIST),
                reason="快速结算确认按钮已确认，等待对手列表或段位弹窗",
            )

        if (
            self.state == ArenaState.SELECTED
            and not self.is_in_state(screen, ArenaState.SELECTED)
            and self.is_in_state(screen, ArenaState.LIST)
        ):
            self.state = ArenaState.LIST
            # 回到列表后重新走一遍列表分派：红点周奖励 / NPC 页签回切都要先于选对手。
            # 直接 return _list_action(screen) 会绕过这两步。
            return self.next_action(screen)

        # 每周对战奖励：位于对手列表左侧、「配置防御队」上方。可领时宝石上有红点；
        # 领取是即时的（无确认弹窗），完成后红点消失、次数 +1。必须先领再选对手：
        # 动作本身不换页，领取成功只把红点清掉，所以由 Runner 的专门等待器确认。
        if self.state is ArenaState.LIST:
            weekly_reward = (
                self._claimable_weekly_reward(screen)
                if self.is_in_state(screen, ArenaState.LIST)
                else None
            )
            if weekly_reward is not None:
                return Action(
                    name="claim-weekly-reward",
                    point=weekly_reward,
                    source_state=ArenaState.LIST,
                    target_states=(ArenaState.LIST,),
                    reason="每周对战奖励红点仍在，先领取再选对手",
                )

        # 仅在列表状态对齐页签，每轮尝试一次。
        # 切回玩家页若仍停 NPC，则按 NPC 兜底；不在详情或队伍页切页签。
        if self.state is ArenaState.LIST:
            wants_npc = self.opponent_source == "npc"
            on_npc = self._on_npc_page(screen)
            if not self._npc_tab_checked and on_npc != wants_npc:
                self._npc_tab_checked = True
                # 只要发生过页签切换，就不把玩家偏好当成对 NPC 页也生效：
                # 显式切到 NPC 时助手本身就在 NPC 页；尝试切回玩家页时，
                # 结算日可能点不动而留在 NPC 页，保守起见这一轮都按原顺序挑。
                self._npc_fallback = True
                if wants_npc:
                    return Action(
                        name="switch-to-npc-tab",
                        point=_NPC_TAB_POINT,
                        source_state=ArenaState.LIST,
                        target_states=(ArenaState.LIST,),
                        reason=(
                            "已选择 NPC 对战；当前停在交战对手页签，"
                            "先点右菜单「NPC对战」切过去"
                        ),
                    )
                return Action(
                    name="switch-to-challenge-tab",
                    point=_CHALLENGE_TAB_POINT,
                    # 转场契约要求来源/目标都写清：来源是列表（NPC 页也是列表），
                    # 目标是同一个列表 —— 这一下本来就不换页，只换页签。
                    source_state=ArenaState.LIST,
                    # 目标仍写「对手列表」：NPC 页本身也满足这条判据，所以点不动时
                    # 转场照样算成立，不会因为"点不动"而报超时 —— 这正是要的语义。
                    target_states=(ArenaState.LIST,),
                    reason=(
                        "当前停在「NPC交战对手」页签；先点右菜单「交战对手」切回玩家对战"
                        "（结算日该页签会变灰点不动，那就直接打 NPC）"
                    ),
                )

        if not self.is_in_state(screen, self.state):
            raise UnrecognizedScreen(
                f"竞技场画面[{state_label(self.state)}]未识别"
            )

        template_name = self._STATE_TEMPLATE[self.state]
        match = self._locate(screen, template_name)
        if match is None:
            raise UnrecognizedScreen(
                f"竞技场画面[{state_label(self.state)}]未识别"
            )

        if self.state == ArenaState.LIST:
            return self._list_action(screen)

        name = self._ACTION_NAME[self.state]
        target = (
            ArenaState.CONFIRMING
            if self.state == ArenaState.RESULT
            else self._NEXT_STATE[self.state]
        )
        target_states = (
            (ArenaState.CONFIRMING, ArenaState.LIST)
            if name == "confirm-result"
            else (target,)
        )
        reason = f"来源画面[{state_label(self.state)}]锚点已确认"
        if quick_fallback:
            reason = (
                "快速战斗次数已用尽（入口带 + 角标），本轮改用普通战斗；" + reason
            )
        return Action(
            name=name,
            point=match.center,
            source_state=self.state,
            target_states=target_states,
            reason=reason,
        )

    def preview(self, screen: np.ndarray):
        snapshot = (
            self.state,
            self.completed_cycles,
            self._selected_opponent,
            self._cycle_pending,
            # 试算那一趟会把「已看过页签」记上，不还回去的话真跑时就不再切页签了。
            self._npc_tab_checked,
            self._npc_fallback,
            self.weekly_reward_checked,
            self.skystone_purchase_count,
            set(self.battle_kinds),
        )
        try:
            action = self.next_action(screen)
            return action, (self.state, self.completed_cycles)
        finally:
            (
                self.state,
                self.completed_cycles,
                self._selected_opponent,
                self._cycle_pending,
                self._npc_tab_checked,
                self._npc_fallback,
                self.weekly_reward_checked,
                self.skystone_purchase_count,
                self.battle_kinds,
            ) = snapshot


# 「接力」探测顺序 —— **顺序即优先级**，不能改。
# SELECTED 必须排在 LIST 前面：选中对手时 list_ready 仍然可见（实测 selected.png 上
# list_ready=0.9553 而 challenge=1.0000），只有 challenge 反超才能区分出「已选中」。
# 若先判 LIST 就会把「已选好对手、停在详情页」误当列表，退回去重点一次对手。
_ARENA_RESUME_ORDER = (ArenaState.SELECTED, ArenaState.TEAM, ArenaState.LIST)

# 「结果确认中」的判据页：段位提升弹窗（arrow + rank_confirm 双锚点，HSV 过滤）。
_ARENA_RESULT_CONFIRMING_PAGE = "arena.rank_promotion"

# 「战斗结果」的排他判据页：confirm + 竞技场专有内容锚点。
_ARENA_RESULT_PAGE = "arena.result_arena"


def _rank_promotion_visible(
    machine: "ArenaStateMachine",
    screen: np.ndarray,
) -> bool:
    """接力专用：段位提升弹窗是否成立（走 HSV 双锚点那条既有判据）。

    两个锚点必须**同时**命中才算，单看任一锚点会被别处的高分骗到
    （`rank_confirm` 按钮本身在 `selected.png` 上就有 0.7048）。
    """
    return machine._rank_promotion_match(screen) is not None


def _resume_evidence_flags(
    machine: "ArenaStateMachine",
    screen: np.ndarray,
) -> dict[str, bool]:
    """接力专用：把结果页 / 段位弹窗 / 快速战斗相关锚点的可见性算成布尔 flags。

    段位弹窗那两项用 `find_rank_promotion_confirm` 的整体结论一起置位 ——
    这条判据带 HSV 颜色过滤，不是两个独立模板命中的简单与。
    """
    promotion = _rank_promotion_visible(machine, screen)
    quick_count_cancel = machine._locate(screen, "quick_count_cancel") is not None
    return {
        "confirm": machine._locate(screen, "confirm") is not None,
        "result_rating": machine._locate(screen, "result_rating") is not None,
        "result_victory": machine._locate(screen, "result_victory") is not None,
        "result_defeat": machine._locate(screen, "result_defeat") is not None,
        "rank_promotion_arrow": promotion,
        "rank_confirm": promotion,
        "quick_result_confirm": machine._quick_result_visible(screen),
        # 证据页要求标题与「取消」同时命中，先看便宜的按钮再读字，PC 上别每帧 OCR。
        "quick_count_title": (
            machine._quick_count_title_visible(screen) if quick_count_cancel else False
        ),
        "quick_count_cancel": quick_count_cancel,
    }


def detect_resume_state(
    machine: "ArenaStateMachine",
    screen: np.ndarray,
) -> Optional[tuple[ArenaState, str]]:
    """识别竞技场可接力业务页，返回状态及中文页名，未知返回 None。
    排除买票弹窗覆盖的队伍页（底层开战模板仍可达0.9996）。
    结果页须有竞技场专有证据，确认中须有段位箭头及确认锚点。
    标定结果页 list/challenge/start 为0.2722/0.2624/0.2302；
    段位页 list/challenge 为0.6425/0.6857。局内由 detect_resume_point 另判。
    快速战斗排在列表前面：等待页背景是压暗的列表（list_ready 0.9263），
    次序颠倒会把过场页接力成「可点列表」。
    """
    if machine.templates.shared_only and machine._ticket_popup_visible(screen):
        return None
    if machine._quick_result_visible(screen):
        return ArenaState.QUICK_RESULT, state_label(ArenaState.QUICK_RESULT)
    if machine._quick_wait_visible(screen):
        return ArenaState.QUICK_WAIT, state_label(ArenaState.QUICK_WAIT)
    if machine._quick_count_popup_visible(screen):
        # 次数用尽的钻石购买弹窗：不接力、不给任何点击授权（绝不点购买）。
        return None
    for state in _ARENA_RESUME_ORDER:
        if not machine.is_in_state(screen, state):
            continue
        if state is ArenaState.TEAM and machine._visible(screen, "no_ticket"):
            continue
        return state, state_label(state)

    profile = machine.templates.evidence
    flags = _resume_evidence_flags(machine, screen)

    if profile is not None:
        if (
            profile.page(_ARENA_RESULT_PAGE).evaluate(flags)
            is EvidenceState.SAFE
        ):
            return ArenaState.RESULT, state_label(ArenaState.RESULT)
        if (
            profile.page(_ARENA_RESULT_CONFIRMING_PAGE).evaluate(flags)
            is EvidenceState.SAFE
        ):
            return ArenaState.CONFIRMING, state_label(ArenaState.CONFIRMING)
        return None

    # 没有证据档案时的兜底（只在手工拼 ArenaTemplates 的测试里出现）：
    # 判据与上面两个页面保持一致，避免两处语义漂移。
    if flags["confirm"] and (
        flags["result_rating"] or flags["result_victory"] or flags["result_defeat"]
    ):
        return ArenaState.RESULT, state_label(ArenaState.RESULT)
    if flags["rank_promotion_arrow"] and flags["rank_confirm"]:
        return ArenaState.CONFIRMING, state_label(ArenaState.CONFIRMING)
    return None


# 导航页面名「竞技场模式选择」（= `navigation.page_label("arena_mode")`）。
# 站在这一页上说明已经在竞技场支线里了，只差「进新手竞技场」一步。
ARENA_ENTRY_PAGE = "arena_mode"





def detect_resume_point(
    machine: "ArenaStateMachine",
    screen: np.ndarray,
    *,
    observed_page: Optional[str] = None,
) -> Optional[ResumePoint]:
    """开局接力按模式选择、已识别业务页、通用战斗布局的顺序判断。
    模式选择使用导航页面名。竞技场结果须有专有证据，远征共用 confirm
    可达0.9448，不能单独作为接力依据。
    通用战斗布局无法区分路线：197张标定帧中20张命中（19张局内、
    1张重复刷图重开页）；接管后由战斗监督处理，不重新导航。
    """
    if isinstance(machine, ArenaOriginalSettlementMachine):
        return machine.original_resume_point(screen)
    if machine.templates.shared_only and machine._ticket_popup_visible(screen):
        return None
    if observed_page == ARENA_ENTRY_PAGE:
        return ResumePoint("竞技场模式选择", None, ARENA_ENTRY_PAGE)
    found = detect_resume_state(machine, screen)
    if found is not None:
        state, label = found
        return ResumePoint(label, state)
    if battle_scene_visible(screen):
        return ResumePoint("战斗中", ArenaState.BATTLE)
    return None


class ArenaOriginalSettlementMachine(ArenaStateMachine):
    """Opt-in raw Arena slice; no shopping, refresh or tab/mode switching."""

    allow_original_opponent_list = False
    hero_filter_requested = False
    allow_original_ticket_actions = False
    allow_original_refresh = False
    allow_original_tabs = False
    allow_original_mode_switch = False

    def _raw_match(self, screen: np.ndarray, name: str) -> Match | None:
        return self._locate(screen, name, content_pixels=True)

    def _has_overlay(self, screen: np.ndarray) -> bool:
        if any(self._raw_match(screen, name) is not None for name in (
            "no_ticket", "purchase_cancel", "purchase_title", "quick_count_cancel", "refresh_title",
        )):
            return True
        if not self.templates.shared_only:
            return False
        # The ordinary Arena runner also vetoes a shared PC cancel hit
        # detected via smooth matching, even if the team button shines through.
        x, y, w, h = ARENA_REGIONS["purchase_cancel"]
        with trace_reference_window(screen, screen, (x, y, w, h)) as pixels:
            return find_template(
                pixels, self.templates.purchase_cancel, ARENA_THRESHOLDS["purchase_cancel"],
                reference_size=(w, h), mode=MATCH_MODE_SMOOTH,
            ) is not None

    def _confirmed_opponent_tab(self, screen: np.ndarray) -> str | None:
        """Require a positive active-tab strip; ambiguous paired strips cannot authorize input."""
        width, height = frame_geometry.RENDER_SIZE
        if screen.shape != (height, width, 3) or screen.dtype != np.uint8:
            return None

        def highlighted_rows(region):
            box = frame_geometry.clip_legacy_region_to_render(region)
            if box is None:
                return 0
            x, y, width, height = box
            rgb = screen[y:y + height, x:x + width].astype(np.int16)
            red, green, blue = (rgb[..., c] for c in range(3))
            mask = (blue >= 130) & (blue - red >= 65) & (green - red >= 22)
            return int(np.count_nonzero(np.any(mask, axis=1)))

        # Archived LIST/SELECTED: player stripe 115 rows, NPC stripe 0;
        # archived NPC lists reverse the result. Require both bands to agree.
        player = highlighted_rows((1501, 170, 14, 115))
        npc = highlighted_rows((1501, 320, 14, 115))
        if player >= 90 and npc < 12:
            return "player"
        if npc >= 90 and player < 12:
            return "npc"
        return None

    def _player_tab_confirmed(self, screen: np.ndarray) -> bool:
        return self._confirmed_opponent_tab(screen) == "player"

    def _player_preferences_active(self, screen: np.ndarray) -> bool:
        return self.opponent_source == "player" and not self._npc_fallback and self._player_tab_confirmed(screen)

    def _read_opponent_points(self, screen: np.ndarray):
        return read_opponent_points(screen, content_pixels=True)

    def _tab_action(self, screen: np.ndarray) -> Action | None:
        current = self._confirmed_opponent_tab(screen)
        wanted = self.opponent_source
        if (not self.allow_original_tabs or self._npc_tab_checked or current is None or current == wanted
                or wanted not in {"player", "npc"} or not self.is_in_state(screen, ArenaState.LIST)):
            return None
        point = arena_tab_point(wanted)
        if frame_geometry.to_render_point(point) is None:
            return None
        self._npc_tab_checked = True
        self._npc_fallback = True
        return Action(
            name="switch-to-npc-tab" if wanted == "npc" else "switch-to-challenge-tab",
            point=point, source_state=ArenaState.LIST,
            target_states=(ArenaState.LIST,), reason="已确认当前对手页签，尝试切换到所选页签",
        )

    def has_safe_opponent(self, screen: np.ndarray) -> bool:
        safe = [row for row, available in enumerate(self.opponent_availability(screen, content_pixels=True))
                if available is True]
        if self.opponent_filter is not None and safe and self._player_preferences_active(screen):
            safe = list(self.opponent_filter(screen, safe))
        return bool(safe)

    def _native_refresh_has_new_roster(self, before: np.ndarray, after: np.ndarray) -> bool:
        if before.shape != after.shape:
            return False
        changed_rows = 0
        for cy in OPPONENT_ROWS:
            changed_portraits = 0
            for cx in OPPONENT_COLUMNS:
                r = OPPONENT_RADIUS
                region = (cx - r, cy - r, 2 * r, 2 * r)
                first = self._opponent_region(before, region, content_pixels=True)
                second = self._opponent_region(after, region, content_pixels=True)
                if first is None or second is None:
                    return False
                changed_portraits += int(meaningful_change(first, second))
            changed_rows += int(changed_portraits >= 2)
        return changed_rows >= 2

    def _selected_challenge(self, screen: np.ndarray) -> Match | None:
        challenge = self._raw_match(screen, "challenge")
        ready = self._raw_match(screen, "list_ready")
        if challenge is not None and ready is not None and (
            classify_arena_selected_scores(challenge.score, ready.score) is EvidenceState.SAFE
        ):
            return challenge
        return None

    def _opponent_list_allowed(self, screen: np.ndarray) -> bool:
        if self.allow_original_tabs:
            return self.allow_original_opponent_list and self._confirmed_opponent_tab(screen) is not None
        return (
            self.allow_original_opponent_list
            and self.opponent_source == "player"
            and self.opponent_preference == "none"
            and not self.hero_filter_requested
            and self.opponent_filter is None
            and self._player_tab_confirmed(screen)
        )

    def _raw_ticket_cancel(self, screen: np.ndarray) -> Match | None:
        """Two foreground signals; returns the Runtime's reference-coordinate point."""
        cancel = self._raw_match(screen, "purchase_cancel")
        if cancel is None and self.templates.shared_only:
            region = ARENA_REGIONS["purchase_cancel"]
            x, y, w, h = region
            with trace_reference_window(screen, screen, region) as pixels:
                local = find_template(
                    pixels, self.templates.purchase_cancel, ARENA_THRESHOLDS["purchase_cancel"],
                    reference_size=(w, h), mode=MATCH_MODE_SMOOTH,
                )
            if local is not None:
                cancel = replace(local, center=(x + local.center[0], y + local.center[1]))
        if cancel is None or frame_geometry.to_render_point(cancel.center) is None:
            return None
        title = self._raw_match(screen, "purchase_title")
        if title is None and self.templates.shared_only:
            title = _refresh_confirm_text(
                screen, self.templates.purchase_title, ARENA_REGIONS["purchase_title"],
                "购买旗帜", self._REFERENCE_SIZE, content_pixels=True,
            )
        return cancel if title is not None else None

    def _ticket_popup_visible(self, screen: np.ndarray) -> bool:
        return self._raw_match(screen, "no_ticket") is not None or self._raw_ticket_cancel(screen) is not None

    def _original_ticket_action(self, screen: np.ndarray) -> Action:
        if self._raw_ticket_cancel(screen) is None or self._quick_count_popup_visible(screen):
            raise TicketExhausted("旗帜购买弹窗前景未确认，未购买")
        purchase = self._raw_match(screen, "ticket_purchase_button")
        if self.ticket_mode == "skystone":
            if self.templates.skystone_ticket_offer is None:
                raise TicketExhausted("已开启天空石购旗，但缺少右侧报价的画面证据")
            if self.skystone_purchase_count >= self.max_skystone_purchases:
                raise TicketExhausted("天空石购旗次数已达上限")
            region = _SKYSTONE_OFFER_REGION
            x, y, w, h = region
            with trace_reference_window(screen, screen, region) as pixels:
                selected = find_template(
                    pixels, self.templates.skystone_ticket_offer, 0.92, reference_size=(w, h),
                )
            if selected is None:
                return Action(
                    name="select-skystone-offer", point=self._SKYSTONE_OFFER_POINT,
                    source_state=self.state, target_states=(ArenaState.TEAM, ArenaState.BATTLE),
                    reason="切换至天空石报价；尚未提交购买",
                )
            if purchase is None or frame_geometry.to_render_point(purchase.center) is None:
                raise TicketExhausted("天空石报价已选中，但购买入口证据不完整")
            self.skystone_purchase_count += 1
            name, reason = "purchase-skystone-ticket", "已确认右侧天空石报价、选中框和购买入口"
        else:
            offer = self._raw_match(screen, "friendship_ticket_offer")
            if offer is None or purchase is None or frame_geometry.to_render_point(purchase.center) is None:
                raise TicketExhausted("旗帜已用尽：未同时确认友情点报价和购买键，未购买")
            name, reason = "purchase-friendship-ticket", "已确认左侧友情点报价、选中框和购买入口"
        return Action(
            name=name, point=purchase.center, source_state=self.state,
            target_states=(ArenaState.TEAM,), reason=reason,
        )

    def _original_rank_confirmation(self, screen: np.ndarray) -> Match | None:
        if not self.allow_original_tabs or self._has_overlay(screen):
            return None
        return find_rank_promotion_confirm(
            screen, self.templates.rank_promotion_arrow, self.templates.rank_confirm,
            self._THRESHOLDS["rank_promotion_arrow"],
            shared_only=self.templates.shared_only, content_render=screen,
        )

    def _result_match(self, screen: np.ndarray, state: ArenaState) -> Match | None:
        if self._has_overlay(screen):
            return None
        quick = state is ArenaState.QUICK_RESULT
        control = self._raw_match(screen, "quick_result_confirm" if quick else "confirm")
        if control is None:
            return None
        names = ("quick_result_victory", "quick_result_defeat") if quick else (
            "result_victory", "result_defeat", "result_rating",
        )
        return control if any(self._raw_match(screen, name) is not None for name in names) else None

    def _original_prebattle(self, screen: np.ndarray):
        if self._has_overlay(screen):
            return None
        detector = self.templates.quick_battle
        if detector is None:
            return None
        return detector.observe(
            screen, normal_start=self._raw_match(screen, "battle_start"), content_pixels=True,
        )

    def _team_entry_action(self, screen: np.ndarray) -> Action | None:
        observation = self._original_prebattle(screen)
        if observation is None:
            return None
        if observation.mode is PreBattleMode.QUICK and getattr(self, "quick_battle_enabled", False):
            if observation.quick_point is not None and not self._quick_counts_exhausted(screen):
                return Action(
                    name="start-quick-battle", point=observation.quick_point,
                    source_state=ArenaState.TEAM,
                    target_states=(
                        ArenaState.QUICK_WAIT, ArenaState.QUICK_RESULT, ArenaState.BATTLE,
                        ArenaState.RESULT,
                        # 旗帜用完时开战被拒：客户端留在队伍页并弹购买浮层，
                        # 这一档同样算点击已生效，由下一轮决策购旗或安全停止。
                        ArenaState.TEAM,
                    ),
                    reason="已确认原图快速开战，不购买次数",
                )
        elif observation.mode is PreBattleMode.NORMAL and (
            not self.quick_battle_enabled or (self.allow_original_mode_switch and self._quick_counts_exhausted(screen))
        ):
            start = self._raw_match(screen, "battle_start")
            if start is not None:
                return Action(
                    name="battle-start", point=start.center, source_state=ArenaState.TEAM,
                    target_states=(ArenaState.BATTLE, ArenaState.RESULT), reason="已确认原图普通开战",
                )
        if self.allow_original_mode_switch:
            if observation.mode is PreBattleMode.NORMAL and self.quick_battle_enabled:
                switch = self._raw_match(screen, "quick_switch_off")
                if switch is not None and not self._quick_counts_exhausted(screen):
                    return Action(
                        name="switch-to-quick-battle", point=switch.center, source_state=ArenaState.TEAM,
                        target_states=(ArenaState.TEAM, ArenaState.BATTLE), starts_battle=False,
                        reason="已确认快速战斗切换，不授权开战",
                    )
            if observation.mode is PreBattleMode.QUICK and not self.quick_battle_enabled and observation.switch_point is not None:
                return Action(
                    name="switch-to-normal-battle", point=observation.switch_point, source_state=ArenaState.TEAM,
                    target_states=(ArenaState.TEAM, ArenaState.BATTLE), starts_battle=False,
                    reason="已确认普通战斗切换，不授权开战",
                )
        return None

    def _quick_counts_exhausted(self, screen: np.ndarray) -> bool:
        return self._raw_match(screen, "quick_exhausted_badge") is not None

    def _quick_count_popup_visible(self, screen: np.ndarray) -> bool:
        if self._raw_match(screen, "quick_count_cancel") is None:
            return False
        return self._raw_match(screen, "quick_count_title") is not None or (
            self.templates.shared_only and _refresh_confirm_text(
                screen, self.templates.quick_count_title, ARENA_REGIONS["quick_count_title"],
                "购买快速对战次数", self._REFERENCE_SIZE, content_pixels=True,
            ) is not None
        )

    def is_in_state(self, screen: np.ndarray, state: ArenaState) -> bool:
        if self._has_overlay(screen):
            return False
        if state in {ArenaState.RESULT, ArenaState.QUICK_RESULT}:
            return self._result_match(screen, state) is not None
        if state is ArenaState.QUICK_WAIT:
            return self._quick_wait_visible(screen)
        if state is ArenaState.BATTLE:
            return battle_scene_visible_content(screen)
        if state is ArenaState.TEAM:
            observation = self._original_prebattle(screen)
            return observation is not None and observation.mode is not PreBattleMode.UNKNOWN
        if state in {ArenaState.LIST, ArenaState.SELECTED}:
            if self._quick_wait_visible(screen) or self._raw_match(screen, "quick_result_confirm") is not None:
                return False
            if not self.allow_original_opponent_list:
                return state is ArenaState.LIST and self._raw_match(screen, "list_ready") is not None
            selected = self._selected_challenge(screen) is not None
            if state is ArenaState.SELECTED:
                return selected and (
                    self._confirmed_opponent_tab(screen) is not None
                    if self.allow_original_tabs else self._player_tab_confirmed(screen)
                )
            return not selected and self._raw_match(screen, "list_ready") is not None
        return False

    def original_resume_point(self, screen: np.ndarray) -> ResumePoint | None:
        if self._has_overlay(screen):
            return None
        for state in (ArenaState.QUICK_RESULT, ArenaState.RESULT):
            if self._result_match(screen, state) is not None:
                return ResumePoint(state_label(state), state)
        if self.allow_original_tabs and self._quick_wait_visible(screen):
            return ResumePoint(state_label(ArenaState.QUICK_WAIT), ArenaState.QUICK_WAIT)
        if self._original_rank_confirmation(screen) is not None:
            return ResumePoint(state_label(ArenaState.CONFIRMING), ArenaState.CONFIRMING)
        if self._raw_match(screen, "battle_start") is None and battle_scene_visible_content(screen):
            return ResumePoint("战斗中", ArenaState.BATTLE)
        if self.is_in_state(screen, ArenaState.TEAM):
            return ResumePoint(state_label(ArenaState.TEAM), ArenaState.TEAM)
        if self._opponent_list_allowed(screen) and self.is_in_state(screen, ArenaState.LIST):
            return ResumePoint(state_label(ArenaState.LIST), ArenaState.LIST)
        return None

    def observe_battle(self, screen: np.ndarray, previous_screen: np.ndarray | None) -> BattleObservation:
        # This experimental entry can wait for an existing battle but is not
        # authorized to toggle controls, confirm entry, or consume resources.
        blocked = self._has_overlay(screen)
        controls = observe_battle_controls_content(screen)
        return BattleObservation(
            pre_battle_visible=self._raw_match(screen, "battle_start") is not None,
            pre_battle_business_visible=self.allow_original_ticket_actions and blocked and (
                self._ticket_popup_visible(screen) or self._quick_count_popup_visible(screen)
            ),
            battle_visible=not blocked and battle_scene_visible_content(screen),
            result_visible=self._result_match(screen, ArenaState.RESULT) is not None,
            frame_valid=valid_game_frame_content(screen),
            auto_state=AutoBattleState.AUTO if controls is BattleControls.AUTO_CONTROLS else AutoBattleState.UNKNOWN,
            business_progress=not blocked and meaningful_change_content(previous_screen, screen),
        )

    def observe_outcome(self, screen: np.ndarray, *, quick: bool = False, content_pixels: bool = True) -> ArenaOutcome:
        return super().observe_outcome(screen, quick=quick, content_pixels=content_pixels)

    def outcome_scores(self, screen: np.ndarray, *, quick: bool = False, content_pixels: bool = True) -> dict[str, float]:
        return super().outcome_scores(screen, quick=quick, content_pixels=content_pixels)

    def next_action(self, screen: np.ndarray) -> Action:
        if self.allow_original_ticket_actions and self.state in {ArenaState.TEAM, ArenaState.BATTLE}:
            if self._quick_count_popup_visible(screen):
                raise QuickCountExhausted("快速战斗次数用尽，不使用钻石购买", screen=screen)
            if self._ticket_popup_visible(screen):
                return self._original_ticket_action(screen)
        if self.state in {ArenaState.LIST, ArenaState.SELECTED} and self.allow_original_opponent_list:
            if not self._opponent_list_allowed(screen) or not self.is_in_state(screen, self.state):
                raise SceneEvidenceUnconfirmed("原图竞技场未确认玩家对手列表，未发送输入")
            if self.state is ArenaState.LIST:
                reward_title = self._raw_match(screen, "weekly_reward_title")
                if (not self.weekly_reward_checked and reward_title is not None
                        and weekly_reward_dot_pixels(screen, content_pixels=True) >= WEEKLY_REWARD_DOT_MIN_PIXELS):
                    if not self.allow_original_tabs:
                        raise SceneEvidenceUnconfirmed("原图竞技场仍有每周对战奖励，未选择对手")
                    dx, dy = self._WEEKLY_REWARD_OFFSET
                    point = reward_title.center[0] + dx, reward_title.center[1] + dy
                    if frame_geometry.to_render_point(point) is None:
                        raise SceneEvidenceUnconfirmed("原图竞技场每周奖励位置未确认")
                    return Action(
                        name="claim-weekly-reward", point=point, source_state=ArenaState.LIST,
                        target_states=(ArenaState.LIST,), reason="已确认每周奖励红点，先领取再选对手",
                    )
                switch = self._tab_action(screen)
                if switch is not None:
                    return switch
                availability = self.opponent_availability(screen, content_pixels=True)
                safe = [row for row, available in enumerate(availability) if available is True]
                using_preferences = self._player_preferences_active(screen)
                filtered = using_preferences and self.opponent_filter is not None and bool(safe)
                if filtered:
                    safe = list(self.opponent_filter(screen, safe))
                if self.allow_original_refresh and (
                    all(available is False for available in availability) or (filtered and not safe)
                ):
                    point = self._refresh_point(screen, content_pixels=True)
                    if frame_geometry.to_render_point(point) is None:
                        raise SceneEvidenceUnconfirmed("原图刷新入口超出画面")
                    return Action(
                        name="refresh-opponents", point=point, source_state=ArenaState.LIST,
                        target_states=(ArenaState.LIST,), reason="原图已确认三行均不可挑战",
                    )
                if not safe:
                    raise SceneEvidenceUnconfirmed("原图竞技场没有确认可挑战的对手，不刷新")
                why = "已确认可挑战的对手行"
                if self._selected_opponent in safe:
                    row = self._selected_opponent
                elif filtered:
                    row, why = safe[0], self.filter_note or why
                elif using_preferences:
                    ranked, note = self.rank_opponents(screen, safe)
                    row, why = (ranked[0] if ranked else self.choose_opponent(safe)), note
                else:
                    row = safe[0] if self.opponent_filter is not None else self.choose_opponent(safe)
                if row not in safe:
                    raise SceneEvidenceUnconfirmed("原图竞技场选中的对手行不可确认")
                point = self._opponent_point(screen, row, content_pixels=True)
                if frame_geometry.to_render_point(point) is None:
                    raise SceneEvidenceUnconfirmed("原图竞技场对手行超出游戏画面")
                self._selected_opponent = row
                tab = self._confirmed_opponent_tab(screen)
                if tab not in {"npc", "player"}:
                    raise SceneEvidenceUnconfirmed("原图竞技场无法确认对手类型")
                self.battle_kinds.add(tab)
                return Action(
                    name="select-opponent", point=point, source_state=self.state,
                    target_states=(ArenaState.SELECTED,), reason=why,
                )
            challenge = self._selected_challenge(screen)
            if self._selected_opponent is None or challenge is None:
                raise SceneEvidenceUnconfirmed("原图竞技场未确认是本次选中的对手，未挑战")
            return Action(
                name="challenge", point=challenge.center, source_state=self.state,
                target_states=(ArenaState.TEAM,), reason="已确认已选对手的挑战入口",
            )
        if self.state is ArenaState.TEAM:
            action = self._team_entry_action(screen)
            if action is not None:
                return action
            raise SceneEvidenceUnconfirmed("原图竞技场未确认所选开战模式，未发送输入")
        if self.state is ArenaState.CONFIRMING:
            rank = self._original_rank_confirmation(screen)
            if rank is None:
                raise SceneEvidenceUnconfirmed("原图竞技场未确认段位结算")
            return Action(
                name="confirm-rank", point=rank.center, source_state=self.state,
                target_states=(ArenaState.LIST,), reason="已确认段位结算和确认按钮",
            )
        if self.state not in {ArenaState.RESULT, ArenaState.QUICK_RESULT}:
            raise SceneEvidenceUnconfirmed("原图竞技场试验入口仅处理已确认的结算")
        match = self._result_match(screen, self.state)
        if match is None:
            raise SceneEvidenceUnconfirmed("原图竞技场未确认当前胜负结算")
        return Action(
            name="quick-confirm-result" if self.state is ArenaState.QUICK_RESULT else "confirm-result",
            point=match.center,
            source_state=self.state,
            target_states=((ArenaState.CONFIRMING, ArenaState.LIST) if self.allow_original_tabs else (ArenaState.LIST,)),
            reason="已确认竞技场结算前景，等待对手列表或段位结算",
        )

    def action_source_visible(self, screen: np.ndarray, action: Action) -> bool:
        if action.name in {"battle-start", "start-quick-battle", "select-opponent", "challenge"}:
            return False  # Do not repeat irreversible entry in the experimental path.
        return action.source_state in (ArenaState.RESULT, ArenaState.QUICK_RESULT) and (
            self._result_match(screen, action.source_state) is not None
        )

    def action_target_state(self, screen: np.ndarray, action: Action) -> ArenaState | None:
        if action.name in {"switch-to-npc-tab", "switch-to-challenge-tab"}:
            return ArenaState.LIST if (
                self._confirmed_opponent_tab(screen) is not None and self.is_in_state(screen, ArenaState.LIST)
            ) else None
        if action.name in {"switch-to-quick-battle", "switch-to-normal-battle"}:
            observation = self._original_prebattle(screen)
            target = PreBattleMode.QUICK if action.name == "switch-to-quick-battle" else PreBattleMode.NORMAL
            if observation is not None and observation.mode is target:
                return ArenaState.TEAM
            return ArenaState.BATTLE if self.is_in_state(screen, ArenaState.BATTLE) else None
        if action.name in _PURCHASE_ACTIONS:
            return ArenaState.TEAM if self.is_in_state(screen, ArenaState.TEAM) and not self._ticket_popup_visible(screen) else None
        if action.name == "select-skystone-offer":
            if self._raw_ticket_cancel(screen) is None:
                return None
            region = _SKYSTONE_OFFER_REGION
            with trace_reference_window(screen, screen, region) as pixels:
                selected = find_template(pixels, self.templates.skystone_ticket_offer, 0.92, reference_size=region[2:]) if self.templates.skystone_ticket_offer is not None else None
            return ArenaState.TEAM if selected is not None else None
        if action.name == "start-quick-battle" and self.allow_original_ticket_actions and self._ticket_popup_visible(screen):
            return ArenaState.TEAM
        if action.name in {"battle-start", "start-quick-battle", "select-opponent", "challenge"}:
            targets = action.target_states
            if action.name == "start-quick-battle":
                # TEAM 只认上面已确认的购买浮层；普通队伍页不算快速开战生效，
                # 否则点击后画面尚未切走会被误判为已回到队伍页。
                targets = tuple(state for state in targets if state is not ArenaState.TEAM)
            return next((state for state in reversed(targets) if self.is_in_state(screen, state)), None)
        if action.name in {"confirm-result", "quick-confirm-result"} and self._original_rank_confirmation(screen) is not None:
            return ArenaState.CONFIRMING
        if (
            action.name in {"confirm-result", "quick-confirm-result", "confirm-rank"}
            and not self._has_overlay(screen)
            and self._raw_match(screen, "confirm") is None
            and self._raw_match(screen, "quick_result_confirm") is None
            and not self._quick_wait_visible(screen)
            and self._raw_match(screen, "list_ready") is not None
        ):
            return ArenaState.LIST
        return None

    def _quick_wait_frame_scores(
        self, screen: np.ndarray, *, content_pixels: bool = True,
    ) -> tuple[float, float, float]:
        return super()._quick_wait_frame_scores(screen, content_pixels=content_pixels)


class ArenaRunner(TransactionalRunnerBase):
    """竞技场执行器，共享事务转场、诊断、战斗监督和收尾机制。
    自有 run 负责接力、逐轮唤醒、刷新对手、买票账本及自然终点。
    """

    _MODE_LABEL = "竞技场"
    _ORDINARY_TRANSITION_ACTIONS = frozenset({
        "challenge", "confirm-result", "purchase-friendship-ticket",
    })

    _TIMEOUT_SECONDS = {
        ArenaState.LIST: 40,
        ArenaState.SELECTED: 40,
        ArenaState.TEAM: 60,
        ArenaState.BATTLE: 60,
        ArenaState.RESULT: 120,
        ArenaState.CONFIRMING: 45,
        # 快速等待段只读，过场动画持续变化不能替代业务进展。
        ArenaState.QUICK_WAIT: 120,
        ArenaState.QUICK_RESULT: 120,
    }

    # Wait this long after a click before polling, to skip the post-click animation
    # frame where the next screen has not rendered yet.
    _SETTLE_SECONDS = 1.5

    # 等待页可能只显示数秒；每两秒记录一次探测，避免每帧写日志。
    _QUICK_WAIT_PROBE_SECONDS = 2.0

    # 单批覆盖确认框、翻牌稳定及名单判定；另有整轮有界预算。
    _REFRESH_BATCH_SECONDS = 30.0
    # 进第一批之前的余量：点击生效 + 首帧取图 + 名单首次识别。
    _REFRESH_LEAD_SECONDS = 5.0
    # 免费模式最多两批：首批免费，第二批冷却未好会弹金币框，那时就收工。
    # 现场截图「剩余时间：7 分」⇒ 一次运行内等不到第二次免费，不需要按次计。
    _FREE_REFRESH_BATCHES = 2

    # 战斗看护的落点，基类 ``_run_committed_battle`` 读这两个。
    _BATTLE_STATE = ArenaState.BATTLE
    _RESULT_STATE = ArenaState.RESULT

    # 购旗点下去就花友情点/天空石：提交后读回执时取图超时，按「已提交」停下对账。
    _RECEIPT_PENDING_ACTIONS = frozenset(_PURCHASE_ACTIONS)

    def _retry_point(self, action: Action, screen: np.ndarray) -> Optional[tuple[int, int]]:
        """购旗报价或按钮未确认时，本帧不给出补点坐标。"""
        try:
            return super()._retry_point(action, screen)
        except TicketExhausted:
            return None

    def __init__(
        self,
        machine: ArenaStateMachine,
        runtime: Runtime,
        *,
        sleep: Callable[[float], None] = default_sleep,
        poll_seconds: float = 1.0,
        recovery_gate: RecoveryGate | None = None,
        battle_supervisor: BattleSupervisor | None = None,
        refresh_mode: str = "free",
        max_gold_refreshes: int = 0,
        ticket_mode: str = "friendship",
        max_skystone_purchases: int = 0,
        opponent_source: str = "player",
        opponent_preference: str = "none",
        quick_battle: bool = False,
        hero_blacklist: Sequence[str] | None = None,
        hero_whitelist: Sequence[str] | None = None,
        hero_list_conflict: str = "blacklist",
        hero_library_dir: Path | None = None,
    ) -> None:
        # ⚠️ ``now`` / ``recovery_gate`` / ``unknown_screen_wake`` /
        # ``battle_supervisor`` / ``resource_exhausted`` / ``finish_home`` 全部由基类
        # 建好，这里一个都不重复（重复就会有两份、迟早各改各的）。
        super().__init__(
            machine,
            runtime,
            sleep=sleep,
            poll_seconds=poll_seconds,
            recovery_gate=recovery_gate,
            battle_supervisor=battle_supervisor,
        )
        # 当前正在执行的动作：``_retry_block_reason`` 靠它识别快速战斗入口。
        # 由主循环在 ``_execute_transition`` 前设置，基类不会自己传 action 进来。
        self._current_action: Any = None
        # 等待页探测打点：本段转场起算时间、上次打点时间、现场帧是否已存。
        self._quick_wait_probe_started: float | None = None
        self._quick_wait_probe_at: float | None = None
        self._quick_wait_probe_frame_saved = False
        # 可选项：同一份值交给 Runner 与状态机（动作由状态机生成，上限在这里守）。
        # 默认值与 route_options 的声明一致。
        self.refresh_mode = refresh_mode
        self.max_gold_refreshes = max_gold_refreshes
        self.ticket_mode = ticket_mode
        self.max_skystone_purchases = max_skystone_purchases
        # 对手偏好只写状态机：排序发生在「挑哪一行」，而点击与判据都在状态机里。
        self.opponent_source = opponent_source
        self.opponent_preference = opponent_preference
        self.machine.opponent_source = opponent_source
        self.machine.refresh_mode = refresh_mode
        self.machine.max_gold_refreshes = max_gold_refreshes
        self.machine.ticket_mode = ticket_mode
        self.machine.max_skystone_purchases = max_skystone_purchases
        self.machine.opponent_preference = opponent_preference
        self.machine.quick_battle_enabled = quick_battle
        self.machine.gold_refresh_count = 0
        self.machine.skystone_purchase_count = 0
        # 本进程的战绩：胜 / 负 / 认不出。「认不出」单列，不并入负（见 ArenaOutcome）。
        self.outcome_tally = {outcome: 0 for outcome in ArenaOutcome}
        # 黑名单和白名单均为空时不挂筛选器。
        self.hero_blacklist = tuple(hero_blacklist or ())
        self.hero_whitelist = tuple(hero_whitelist or ())
        if isinstance(self.machine, ArenaOriginalSettlementMachine):
            self.machine.hero_filter_requested = bool(self.hero_blacklist or self.hero_whitelist)
        self.hero_list_conflict = hero_list_conflict
        self._hero_filter_empty_streak = 0
        self._hero_matcher = None
        if self.opponent_source == "npc":
            # 显式 NPC 对战：阵容由游戏生成，不参与玩家名单匹配，也不读积分偏好。
            if self.hero_blacklist or self.hero_whitelist:
                self.runtime.log(
                    "模式=竞技场 对手类型=NPC 对战 不套用英雄名单与积分偏好"
                    "（避战/优先仅用于玩家对战）"
                )
        elif self.hero_blacklist or self.hero_whitelist:
            self._install_opponent_filter(hero_library_dir)

    def _install_opponent_filter(self, library_dir: Path | None) -> None:
        """按名单建识别器并注入 ``machine.opponent_filter``。

        缺图**不静默跳过**：点名了却认不出的英雄会打进日志 —— 否则用户以为受保护，
        实际那个英雄根本没在认。全部缺失时同样如实记录（名单未生效、选敌回到原逻辑），
        而不是让路线起不来：名单是偏好，不是安全闸门。

        ⚠️ 识别一页 = 12 个头像 × N 个模板的 ORB 比对（实测 6.5 秒 / 354 模板）。
        主循环每秒都问一次「下一步点哪」，所以必须**按帧缓存**：画面一个像素没变就
        直接复用上一次的结论。
        """
        names = list(dict.fromkeys([*self.hero_blacklist, *self.hero_whitelist]))
        matcher = HeroMatcher(library_dir or default_library_dir(), names)
        self._hero_matcher = matcher
        if matcher.missing_names:
            self.runtime.log(
                "模式=竞技场 英雄名单 图鉴缺图（认不出，未生效）="
                + "、".join(matcher.missing_names)
            )
        if matcher.loaded_count == 0:
            self.runtime.log("模式=竞技场 英雄名单 全部缺图，选敌回退原逻辑")
            return
        blacklist = set(self.hero_blacklist) & set(matcher.loaded_names)
        whitelist = set(self.hero_whitelist) & set(matcher.loaded_names)
        self.runtime.log(
            f"模式=竞技场 英雄名单 已生效 避战名单={sorted(blacklist)} "
            f"优先名单={sorted(whitelist)} 冲突时={self.hero_list_conflict}"
        )
        if not blacklist and not whitelist:
            self.runtime.log("模式=竞技场 英雄名单 加载成功但两份名单都为空，不启用")
            return
        cache: dict[str, object] = {
            "screen": None,
            "kept": None,
            "signature": None,
        }

        def filter_opponents(
            screen: np.ndarray, safe: Sequence[int]
        ) -> Sequence[int]:
            """排除避战候选后，优先名单组在前，普通组在后，组内按积分偏好。
            优先名单不是准入门槛；两名单同时命中按避战处理。
            """
            # 玩家偏好只应用于玩家对战；显式 NPC、自动切换后的 NPC 页和切回玩家
            # 失败的那轮都按原顺序挑人，不把英雄名单套到 NPC 固定阵容上。
            if not self.machine._player_preferences_active(screen):
                return list(safe)
            last = cache["screen"]
            if last is not None and np.array_equal(screen, last):
                return cache["kept"]  # type: ignore[return-value]
            geometry = {"content_pixels": True} if isinstance(self.machine, ArenaOriginalSettlementMachine) else {}
            teams = matcher.identify_screen(screen, **geometry)
            white_hits: list[tuple[int, int]] = []
            normal_rows: list[int] = []
            reasons: list[str] = []
            for index in safe:
                verdict = judge_row(
                    teams[index],
                    blacklist=blacklist,
                    whitelist=whitelist,
                    conflict=self.hero_list_conflict,
                )
                if verdict.tier == TIER_WHITE:
                    white_hits.append((index, verdict.white_hits))
                elif verdict.tier == TIER_NORMAL:
                    normal_rows.append(index)
                else:
                    reasons.append(f"第{index + 1}行{verdict.reason}")
            white_rows = [
                index for index, _hits in sorted(
                    white_hits, key=lambda item: (-item[1], item[0])
                )
            ]
            # 优先名单组内**先比命中数**（命中两名英雄的队比命中一名的更想打），
            # 命中数相同的再按积分偏好；普通组只有积分这一维。
            ordered: list[int] = []
            for hits in sorted({hit for _index, hit in white_hits}, reverse=True):
                same = [index for index, hit in white_hits if hit == hits]
                ordered.extend(self.machine.order_by_preference(screen, same))
            ordered.extend(self.machine.order_by_preference(screen, normal_rows))
            signature = tuple(tuple(sorted(team.heroes)) for team in teams)
            if signature != cache["signature"]:
                cache["signature"] = signature
                tier = (
                    f"优先名单组={white_rows}"
                    f"（命中数={'/'.join(str(hit) for _index, hit in sorted(white_hits, key=lambda item: (-item[1], item[0])))}）"
                    if white_rows
                    else "无优先名单命中"
                )
                self.runtime.log(
                    f"模式=竞技场 英雄名单 {tier} 普通组={normal_rows} 选中={ordered[:1]}"
                    + (f" 出局={'；'.join(reasons)}" if reasons else "")
                )
            self.machine.filter_note = (
                f"优先名单组={white_rows} 普通组={normal_rows}"
                if white_rows
                else "无优先名单命中，按常规挑选"
            )
            if not ordered and safe:
                self._hero_filter_empty_streak += 1
            else:
                self._hero_filter_empty_streak = 0
            cache["screen"] = screen.copy()
            cache["kept"] = ordered
            return ordered

        self.machine.opponent_filter = filter_opponents

    # ---- 基类钩子：竞技场口径 ----

    def _battle_config(self) -> BattleConfig:
        return BattleConfig(mode="arena", mode_label="竞技场")

    def _state_label(self, state: Optional[ArenaState]) -> str:
        return state_label(state)

    def _transition_budget(self, action: Action) -> tuple[float, float]:
        """转场验收的两条时限 —— 竞技场按**目标页面的**超时算，不是当前页面。

        取目标里最宽的那一档、再夹到 180 秒；「画面多久没动」固定夹到 45 秒。
        ⚠️ 与远征的差别（那边是「当前状态超时」两档相等、45 秒一刀切）是**真差别**，
        抽取时原样保留：远征的路线节拍与竞技场不是一回事。
        """
        absolute = min(
            180,
            max(self._TIMEOUT_SECONDS[target] for target in action.target_states),
        )
        return absolute, min(45, absolute)

    def _transition_diagnostic_label(self, action: Action) -> str:
        """按**页面**命名诊断图（``no_transition_<来源>_to_<目标…>``）。

        ⚠️ 与远征的 ``no_transition_<动作名>`` 不同是**刻意保留**的：
        仓库里现存的竞技场现场诊断图就是按这个格式命名的，改名会让
        「照着日志去找那张图」的操作失效。
        """
        return (
            f"no_transition_{action.source_state.value}_to_"
            f"{'_or_'.join(target.value for target in action.target_states)}"
        )

    def _log_transition_start(self, action: Action) -> None:
        """不记：竞技场在自己的主循环里已经每轮记过「轮次/页面/动作候选/依据」。

        只顺手给开战转场起动等待页探测时钟（打点在 ``_on_transition_poll``）。
        """
        if action.name == "start-quick-battle":
            now = self.now()
            self._quick_wait_probe_started = now
            self._quick_wait_probe_at = now
            self._quick_wait_probe_frame_saved = False

    def _on_transition_poll(
        self, action: Action, screen: np.ndarray, source_left: bool
    ) -> None:
        """开战转场期间每 2 秒记一行等待页得分，并留存一张等待页现场帧。

        等待页判据包含上边框、邻域和火焰三项；首个探测点只留一帧作为现场证据。
        """
        if action.name != "start-quick-battle" or not source_left:
            return
        now = self.now()
        if (
            self._quick_wait_probe_at is not None
            and now - self._quick_wait_probe_at < self._QUICK_WAIT_PROBE_SECONDS
        ):
            return
        self._quick_wait_probe_at = now
        elapsed = 0.0
        if self._quick_wait_probe_started is not None:
            elapsed = now - self._quick_wait_probe_started
        saved = ""
        if not self._quick_wait_probe_frame_saved:
            self._quick_wait_probe_frame_saved = True
            if self.runtime.diagnostic_dir is not None:
                saved = f" 现场={self.runtime.save_diagnostic('quick_wait_probe', screen)}"
        self.runtime.log(
            f"模式=竞技场 等待页探测 动作=start-quick-battle "
            f"已等待={elapsed:.0f}秒 {self._quick_wait_evidence()}{saved}"
        )

    def _quick_wait_evidence(self) -> str:
        scores = getattr(self.machine, "_quick_wait_last_scores", None)
        if scores is None:
            return "等待页=未取得测量"
        edge_cover, surround, fire_ratio = scores
        return (
            f"等待页最近测量=上边框{edge_cover:.3f}(需{ARENA_QUICK_WAIT_EDGE_MIN_COVERAGE:.2f})"
            f"/邻域{surround:.0f}(需<={ARENA_QUICK_WAIT_EDGE_SURROUND_MAX})"
            f"/火焰{fire_ratio:.3f}(需{ARENA_QUICK_WAIT_FIRE_MIN_RATIO:.2f})"
        )

    def _log_transition_failed(
        self, action: Action, attempts: int, diagnostic: Any
    ) -> None:
        extra = f" {self._quick_wait_evidence()}" if action.name == "start-quick-battle" else ""
        self.runtime.log(
            f"模式=竞技场 状态=转场失败 动作={action.name} "
            f"从={state_label(action.source_state)} "
            f"到={'/'.join(state_label(target) for target in action.target_states)} "
            f"尝试={attempts}/4 诊断={diagnostic}{extra}"
        )

    def _retry_block_reason(
        self, screen: np.ndarray, frozen: bool
    ) -> Optional[str]:
        """只拦「重按会落到购买入口」的动作，其余动作沿用基类口径补点。

        所有动作（含购旗两颗）来源页仍在时都按公共口径补点，最多 4 次。

        快速战斗的两个入口（切换 / 开战）**允许补点**：点击可能被客户端卡顿吞掉，
        来源页仍成立就该像其他动作一样重试，最多 4 次。唯一的例外是画面已经出现
        「购买快速对战次数」弹窗或次数用尽角标 —— 那时同一片区域下有购买入口，
        只等不点，由状态机走弹窗的「取消」收尾，绝不买次数。

        返回非 None ⇒ 基类记「不重试」原因并只等。
        """
        action = self._current_action
        if action is not None and action.name in _QUICK_ENTRY_ACTIONS:
            if self.machine._quick_count_popup_visible(
                screen
            ) or self.machine._quick_counts_exhausted(screen):
                return "画面已出现次数购买弹窗或用尽角标，禁止补点（只取消，不购买）"
        return super()._retry_block_reason(screen, frozen)

    def _transition_failure_message(
        self, action: Action, attempts: int, diagnostic: Any
    ) -> Optional[str]:
        del attempts
        return (
            f"点击 {action.name} 后画面未稳定进入"
            f"[{'/'.join(state_label(target) for target in action.target_states)}]；"
            f"已保存诊断 {diagnostic}"
        )

    def _quick_count_cancel(self, screen: np.ndarray) -> Match | None:
        """「购买快速对战次数」弹窗的「取消」——**双锚点**，不经过 ``machine._visible``。

        与 ``_purchase_popup_cancel`` 同一套写法：收尾路径会被测试用
        ``MagicMock()`` 当状态机跑，自己量更稳；量不出来一律当「不在弹窗上」。
        ⚠️ 只返回「取消」，**永远不碰「购买」**。
        """
        try:
            templates = self.machine.templates
            title = templates.quick_count_title
            cancel = templates.quick_count_cancel
            shared_only = bool(getattr(templates, "shared_only", False))
        except AttributeError:
            return None
        if not isinstance(screen, np.ndarray):
            return None
        if not isinstance(title, np.ndarray) or not isinstance(cancel, np.ndarray):
            return None
        content_pixels = isinstance(self.machine, ArenaOriginalSettlementMachine)
        reference_size = ARENA_REFERENCE_SIZE
        title_region = ARENA_REGIONS["quick_count_title"]
        cancel_region = ARENA_REGIONS["quick_count_cancel"]
        if content_pixels:
            width, height = frame_geometry.RENDER_SIZE
            if screen.shape != (height, width, 3) or screen.dtype != np.uint8:
                return None
            title_region = frame_geometry.clip_legacy_region_to_render(title_region)
            cancel_region = frame_geometry.clip_legacy_region_to_render(cancel_region)
            if title_region is None or cancel_region is None:
                return None
            reference_size = frame_geometry.RENDER_SIZE
        cancel_match = find_template(
            screen,
            cancel,
            ARENA_THRESHOLDS["quick_count_cancel"],
            region=cancel_region,
            reference_size=reference_size,
        )
        if cancel_match is None and shared_only:
            # 与 _shared_purchase_cancel 同类型映射：PC「取消」原样约 0.78，低通再量。
            cancel_match = find_template(
                screen,
                cancel,
                ARENA_THRESHOLDS["quick_count_cancel"],
                region=cancel_region,
                reference_size=reference_size,
                mode=MATCH_MODE_SMOOTH,
            )
        if cancel_match is None:
            return None
        title_match = find_template(
            screen,
            title,
            ARENA_THRESHOLDS["quick_count_title"],
            region=title_region,
            reference_size=reference_size,
        )
        if title_match is None and shared_only:
            # 与 purchase_title 同类型映射：PC 文案原样过不了阈，退回精确文字。
            title_match = find_exact_text(
                screen,
                title_region,
                "购买快速对战次数",
                reference_size,
            )
        if title_match is None:
            return None
        if content_pixels:
            point = frame_geometry.to_legacy_point(cancel_match.center)
            return replace(cancel_match, center=point) if point is not None else None
        return cancel_match

    def _dismiss_quick_count_popup(self) -> bool:
        """次数用尽时只点「取消」关掉钻石购买弹窗，避免在浮层上回大厅。

        True = 确认已关闭；False = 不在弹窗上或未确认关闭。关不掉也不硬来。
        """
        try:
            screen = self.runtime.capture()
        except SharedNoticeCloseUnconfirmed:
            raise
        except Exception:  # noqa: BLE001 —— 收尾阶段不因读不到画面而中断
            return False
        cancel = self._quick_count_cancel(screen)
        if cancel is None:
            return False
        self.runtime.log(
            "模式=竞技场 收尾=关闭快速次数购买弹窗 动作=dismiss-quick-count "
            f"坐标={cancel.center} 目标页面=队伍选择（不购买）"
        )
        with operation_basis(self.runtime, screen):
            self.runtime.click(cancel.center, "dismiss-quick-count")
        for _ in range(10):
            self.sleep(self.poll_seconds)
            try:
                screen = self.runtime.capture()
            except SharedNoticeCloseUnconfirmed:
                raise
            except Exception:  # noqa: BLE001
                return False
            if self._quick_count_cancel(screen) is None:
                self.runtime.log("模式=竞技场 收尾=快速次数购买弹窗未再识别到")
                return True
        self.runtime.log(
            "模式=竞技场 收尾=快速次数购买弹窗关闭未确认"
        )
        return False

    def _dismiss_purchase_popup(self) -> bool:
        """票耗尽时确认购买弹窗并尝试取消，避免在浮层上启动回大厅。
        标题与取消必须同时命中；迷宫其他取消按钮可达0.9757/0.9758。
        True 表示确认已关闭；False 表示不存在或未确认关闭。
        已确认全局弹窗但缺关闭点时停止收尾并保留现场。
        """
        try:
            screen = self.runtime.capture()
        except SharedNoticeCloseUnconfirmed:
            raise
        except Exception:  # noqa: BLE001 —— 收尾阶段不因读不到画面而中断
            return False
        cancel = self._purchase_popup_cancel(screen)
        if cancel is None:
            return False
        self.runtime.log(
            f"模式=竞技场 收尾=关闭购买弹窗 动作=dismiss-purchase "
            f"坐标={cancel.center} 目标页面=对手列表"
        )
        with operation_basis(self.runtime, screen):
            self.runtime.click(cancel.center, "dismiss-purchase")
        # 等画面真的离开弹窗（最多 5 秒）：关掉了才算终点已下移。
        # 关不掉也不硬来 —— 返回 False，让上层照旧收尾并把这个事实记进日志。
        for _ in range(10):
            self.sleep(self.poll_seconds)
            try:
                screen = self.runtime.capture()
            except SharedNoticeCloseUnconfirmed:
                raise
            except Exception:  # noqa: BLE001
                return False
            still_visible = (
                self.machine._ticket_popup_visible(screen)
                if isinstance(self.machine.templates, ArenaTemplates)
                and self.machine.templates.shared_only
                else self._purchase_popup_cancel(screen) is not None
            )
            if not still_visible:
                self.runtime.log("模式=竞技场 收尾=购买弹窗未再识别到")
                return True
        self.runtime.log(
            "模式=竞技场 收尾=购买弹窗关闭未确认"
        )
        return False

    def _purchase_popup_cancel(self, screen: np.ndarray) -> Match | None:
        """「购买旗帜」弹窗在不在 —— **双锚点**，且**不经过状态机的 ``_visible``**。

        ⚠️ 为什么自己调 matcher 而不走 ``machine._visible``：收尾路径会被各种测试
        用 ``MagicMock()`` 当状态机跑（``test_arena_runner`` 里有好几个），
        那时 ``machine._visible`` 返回的是 MagicMock 对象、**真值为真** ⇒
        会凭空多出一次「取消」点击，把那些测试全打红。
        这里要的是「这一帧上有没有这两样东西」，与状态机状态无关，自己量更准。

        ⚠️ 任何取不到模板 / 量不出来的情况一律**当成「不在弹窗上」**（fail-closed）：
        这是收尾阶段的加分动作，判不出来就老老实实什么都不做。
        """
        try:
            templates = self.machine.templates
            title = templates.purchase_title
            cancel = templates.purchase_cancel
        except AttributeError:
            return None
        # ⚠️ 三个输入都必须是真数组才能量：测试里常把 runtime / machine 打成
        # ``MagicMock``，那时 ``capture()`` 返回的也是 MagicMock，直接喂给
        # ``find_template`` 会在 ``abs(scale_x - scale_y)`` 上抛 TypeError。
        # 收尾是加分动作，量不出来就当「不在弹窗上」，绝不能让它把收尾整个炸掉。
        if not isinstance(screen, np.ndarray):
            return None
        if not isinstance(title, np.ndarray) or not isinstance(cancel, np.ndarray):
            return None
        if isinstance(self.machine, ArenaOriginalSettlementMachine):
            return self.machine._raw_ticket_cancel(screen)
        return _confirmed_purchase_cancel(screen, templates)

    def _close_out(self) -> None:
        """正常收尾先取消仍在的购买弹窗，再委托基类回大厅。
        接力结束同样执行；手动停止及异常不走此正常出口。
        """
        # 快速次数购买弹窗先于旗帜弹窗：两者不会同时出现，但顺序固定便于复盘。
        self._dismiss_quick_count_popup()
        self._dismiss_purchase_popup()
        super()._close_out()

    def _after_result_state(self, *, cycle: int) -> None:
        """战斗打到结算页、状态已拨到 ``_RESULT_STATE`` 之后 ⇒ 记下这一局的胜负。

        基类 ``_run_committed_battle`` 正常打完时调这里（竞技场口径的落点）。
        """
        self._record_outcome(cycle=cycle)

    def _record_outcome(self, *, cycle: int, quick: bool = False) -> None:
        """结算页刚确认，就地记下这一局的胜负。

        **每局恰好走一次**：调用点分别是 ``_after_result_state``（基类
        ``_run_committed_battle`` 正常打到普通结算页时）、快速战斗直接落到普通
        结算页时 ``run`` 循环里的一次补记（与接手战斗的分支互斥），以及
        ``_enter_quick_result``（快速结算页）、等待段直接落到普通结算页。
        各落点互斥，不会记两笔。

        判定复用 ``machine.observe_outcome``（与接力同源）。认不出照样入账，进 ``未知``
        那一格，绝不硬塞给「负」—— 战绩要能反映「我不知道」，而不是给个好看的数字。
        """
        screen = self.runtime.capture()
        result = self.machine.observe_outcome(screen, quick=quick)
        # 结算页刚确认的那一拍，VICTORY / DEFEAT 横幅可能还在淡入 —— 两个都认不出时
        # 再看两帧（间隔半秒），别把「还没画完」记成「不知道」。三次都认不出才是真认不出。
        for _ in range(2):
            if result is not ArenaOutcome.UNKNOWN:
                break
            self.sleep(0.5)
            screen = self.runtime.capture()
            result = self.machine.observe_outcome(screen, quick=quick)
        self.outcome_tally[result] += 1
        self.runtime.log(
            f"模式=竞技场 轮次={cycle} 战绩={OUTCOME_LABELS[result]}"
            + (" 战斗=快速" if quick else "")
        )
        if result is ArenaOutcome.UNKNOWN:
            self._save_unknown_outcome(cycle=cycle, screen=screen, quick=quick)

    def _save_unknown_outcome(self, *, cycle: int, screen, quick: bool = False) -> None:
        """胜负未知时记录锚点实测分数及诊断帧。"""

        scores = self.machine.outcome_scores(screen, quick=quick)
        detail = " ".join(f"{name}={value:.4f}" for name, value in scores.items())
        self.runtime.log(f"模式=竞技场 轮次={cycle} 战绩认不出 锚点分数 {detail}")
        try:
            self.runtime.save_diagnostic(f"outcome_unknown_round{cycle}", screen)
        except RuntimeError:
            # 没配诊断目录（单测 / 干跑）就不留证 —— 这条不是业务，不许反过来带崩记账。
            pass

    def _enter_quick_result(self) -> None:
        """落进快速结算页：拨状态并**就地记一次**战绩（每局只走一次）。"""
        self.machine.state = ArenaState.QUICK_RESULT
        self._record_outcome(cycle=self.machine.completed_cycles + 1, quick=True)

    def _await_quick_result(self) -> None:
        """快速战斗只读等待段：只看不点，等结算页连续两帧成立。

        等待段判据：

        - 在：等待页边框仍成立。内部过场动画一直在动 ⇒ ``meaningful_change`` 恒成立，
          ``no_progress`` 预算不会触发 ⇒ **只靠本方法的独立绝对上限**兜底。
        - 出①：快速结算页成立 ⇒ 进 ``QUICK_RESULT`` 并记战绩；
          普通结算或普通局内同样是开战契约的合法后续落点，分别记账或移交监督。
        - 出②：等待页未命中、已知安全页（列表 / 队伍页）通过验收，
          按转场失败停止，**不重发同一坐标**（次数用尽时那里就是购买入口）。
        - 出③：等待页消失、认不出任何已知页 ⇒ 不自行判死，和其他路线一样等：
          网络异常提示由全局守卫按公共点击预算处理，
          守卫撑不住会自己抛错；其余未知形态等到本段公共绝对上限才停并留证。
          次数用尽购买弹窗单独识别，只走「取消」收尾，**绝不点购买**。

        未知必须连续两帧才成立：等待页与结算页之间可能夹着过渡帧。
        """
        started = self.now()
        result_stable = StableObservation(required=2)
        landed_stable = StableObservation(required=2)
        screen: np.ndarray | None = None
        while self.now() - started < self._TIMEOUT_SECONDS[ArenaState.QUICK_WAIT]:
            screen = self.runtime.capture()
            self._save_frame(screen)
            if self.machine._quick_count_popup_visible(screen):
                raise QuickCountExhausted(
                    "快速战斗点击后出现「购买快速对战次数」弹窗：次数已用尽，"
                    "不使用钻石购买",
                    screen=screen,
                )
            if self.machine.is_in_state(screen, ArenaState.QUICK_RESULT):
                landed_stable.reset()
                if result_stable.update("quick-result"):
                    self.runtime.log(
                        "模式=竞技场 转场确认 动作=quick-wait 目标=快速战斗结算 目标连续=2"
                    )
                    self._enter_quick_result()
                    return
            elif self.machine.is_in_state(screen, ArenaState.QUICK_WAIT):
                result_stable.reset()
                landed_stable.reset()
            elif self.machine.is_in_state(screen, ArenaState.RESULT):
                landed_stable.reset()
                if result_stable.update("normal-result"):
                    self.machine.state = ArenaState.RESULT
                    self.runtime.log(
                        "模式=竞技场 转场确认 动作=quick-wait 目标=普通战斗结算 目标连续=2"
                    )
                    self._record_outcome(cycle=self.machine.completed_cycles + 1)
                    return
            elif self.machine.is_in_state(screen, ArenaState.BATTLE):
                landed_stable.reset()
                if result_stable.update("normal-battle"):
                    self.machine.state = ArenaState.BATTLE
                    self.runtime.log(
                        "模式=竞技场 转场确认 动作=quick-wait 目标=普通战斗 目标连续=2"
                    )
                    self._run_committed_battle(cycle=self.machine.completed_cycles + 1)
                    return
            else:
                result_stable.reset()
                landed = self.machine.is_in_state(
                    screen, ArenaState.LIST
                ) or self.machine.is_in_state(screen, ArenaState.TEAM)
                if landed:
                    if landed_stable.update("known"):
                        self._stop_quick_wait_unexpected(screen)
                else:
                    # 暂时认不出：断网弹窗由守卫按公共预算点重试，压暗等形态也可能
                    # 随后恢复。和其他路线一样不自行判死，等到本段绝对上限。
                    landed_stable.reset()
            self.sleep(self.poll_seconds)
        diagnostic = self._save_failure_diagnostic(
            "quick_wait_timeout",
            screen,
            conclusion="快速战斗等待页超过绝对上限仍未出现结算页",
        )
        self.runtime.log(
            "模式=竞技场 页面=快速战斗等待中 停止=等待超时 "
            f"上限={self._TIMEOUT_SECONDS[ArenaState.QUICK_WAIT]}秒 现场={diagnostic}"
        )
        raise RuntimeError(
            f"快速战斗等待页超时（{self._TIMEOUT_SECONDS[ArenaState.QUICK_WAIT]} 秒）；"
            f"已安全停止并保存诊断 {diagnostic}"
        )

    def _stop_quick_wait_unexpected(self, screen: np.ndarray) -> None:
        """等待页消失却落回已知页面：未确认预期结算，按转场失败安全停止。"""
        diagnostic = self._save_failure_diagnostic(
            "quick_wait_ended_known",
            screen,
            conclusion="快速战斗等待页消失后落回已知页面",
        )
        self.runtime.log(
            f"模式=竞技场 页面=快速战斗等待中 停止=等待页消失（落回已知页面） "
            f"处理=不重发同一坐标 现场={diagnostic}"
        )
        raise RuntimeError(
            f"快速战斗等待页消失后落回已知页面；已安全停止并保存诊断 {diagnostic}"
        )

    def _stop_quick_count_exhausted(
        self, error: QuickCountExhausted, screen: np.ndarray | None
    ) -> int:
        """次数用尽弹窗：存证、按资源类正常收尾（只用「取消」关弹窗，绝不购买）。"""
        evidence = error.screen if error.screen is not None else screen
        diagnostic = None
        if self.runtime.diagnostic_dir is not None and evidence is not None:
            diagnostic = self.runtime.save_diagnostic(
                "quick_count_purchase_popup", evidence
            )
        self.resource_exhausted = True
        self.natural_end = False
        self.resource_reason = str(error) or error.stop_label
        self.runtime.log(
            f"模式=竞技场 停止={error.stop_label} 已完成={self.machine.completed_cycles} "
            f"详情={error} 处理=只关弹窗不购买 现场={diagnostic}"
        )
        self._close_out()
        return self.machine.completed_cycles

    def outcome_summary(self) -> str:
        """汇总已确认对手来源及胜负；接力来源未知时不猜测。"""
        parts = [
            f"{OUTCOME_LABELS[outcome]} {self.outcome_tally[outcome]}"
            for outcome in (ArenaOutcome.WIN, ArenaOutcome.LOSE)
        ]
        unknown = self.outcome_tally[ArenaOutcome.UNKNOWN]
        text = " / ".join(parts)
        if unknown:
            text += f"（未知 {unknown}）"
        kinds = getattr(self.machine, "battle_kinds", set())
        if kinds:
            if kinds == {"npc"}:
                label = "NPC 对战"
            elif kinds == {"player"}:
                label = "玩家对战"
            else:
                label = "玩家对战 + NPC 对战"
            text = f"{label} · {text}"
        return text

    # 诊断保存沿用事务基类的 label 参数及未配置返回值。

    def _resume_into_committed_battle(self) -> None:
        """接力直接落在局内：这一局不是本进程点开的，但已经打起来了。

        不能走 ``next_action(BATTLE)`` —— 那条路靠 ``auto_off`` 图标定位，而**自动战斗开着
        时这个图标根本不可见** → 抛未识别 → 60 秒后安全停止，
        等于在已经承诺的战斗里按 Back。这里直接交给战斗监督等结算：
        它自己会在明确 ``MANUAL`` 时点自动，并用心跳和多重超时兜底。
        """
        self.runtime.log(
            "模式=竞技场 开局=接力 页面=战斗中 "
            "动作=交由战斗监督等待结算 说明=本局非本进程开启"
        )
        # 本局不是本进程点开的 ⇒ 只监督，不给开战确认授权。
        self._run_committed_battle(cycle=self.machine.completed_cycles + 1)

    def run(self, max_cycles: int | None = None) -> int:
        state_started = self.now()
        stable = StableObservation(required=2)
        conclusion_gate = ConclusionGate()
        if self.machine.resumed_from is ArenaState.BATTLE:
            # 先把这一局监督完，再把 state_started 拨到「当前」，否则后面判结果页超时
            # 会拿一个陈旧的起点，一进 RESULT 就直接判超时。
            self._resume_into_committed_battle()
            state_started = self.now()
        if self.machine.resumed_from is ArenaState.QUICK_RESULT:
            # 接力落在快速结算页：这一局已经打完，补记一次战绩后交给确认动作。
            self._enter_quick_result()
            state_started = self.now()
        while max_cycles is None or self.machine.completed_cycles < max_cycles:
            state_before = self.machine.state
            if self.machine.state is ArenaState.QUICK_WAIT:
                # 只读等待段：本段没有任何可点控件，拒绝走转场/点击那条路。
                try:
                    self._await_quick_result()
                except QuickCountExhausted as error:
                    return self._stop_quick_count_exhausted(error, None)
                state_started = self.now()
                stable.reset()
                conclusion_gate.reset()
                continue
            try:
                screen = self.runtime.capture()
                if self.runtime.diagnostic_dir is not None:
                    self.runtime.save_current_frame(screen)
                try:
                    preview_action, _ = self.machine.preview(screen)
                except RuntimeError as error:
                    # 结论也要两帧：单帧就宣布「票没了 / 认不出画面」会提前结束整轮。
                    if not conclusion_gate.admit(error):
                        self.runtime.log(
                            f"模式=竞技场 结论待确认={type(error).__name__} "
                            f"依据=需连续两帧一致才采信 详情={error}"
                        )
                        self.sleep(self.poll_seconds)
                        continue
                    raise
                if not stable.update(preview_action.name):
                    self.sleep(self.poll_seconds)
                    continue
                action = self.machine.next_action(screen)
                stable.reset()
                conclusion_gate.reset()
            except SharedNoticeCloseUnconfirmed:
                # 前景尚未安全关闭，停止输入并让编排保留现场。
                raise
            except QuickCountExhausted as error:
                # 次数用尽购买弹窗：正常业务收尾（只点「取消」），绝不购买。
                return self._stop_quick_count_exhausted(error, screen)
            except TicketExhausted as error:
                diagnostic = None
                if self.runtime.diagnostic_dir is not None:
                    diagnostic = self.runtime.save_diagnostic("ticket_exhausted", screen)
                self.resource_exhausted = True
                self.natural_end = bool(getattr(error, "natural_end", False))
                self.resource_reason = str(error) or getattr(error, "stop_label", "") or None
                self.runtime.log(
                    f"模式=竞技场 停止=旗帜资源不可安全购买 详情={error} "
                    f"已完成={self.machine.completed_cycles} 现场={diagnostic}"
                )
                self._close_out()
                return self.machine.completed_cycles
            except ManualStop:
                # ⚠️ 必须排在 `except RuntimeError` 前面。`ManualStop` 是 `RuntimeError`
                # 的子类，掉进下面那条分支会被当成「页面没认出来」：sleep 一轮再
                # continue，主循环回头 `capture()` 又抛一次 —— 一次停止会变成按轮询
                # 频率刷屏 + 每秒一张全屏诊断图，直到该状态超时（列表页 40 秒）才做
                # 恢复，用户看到的就是「按了停止它却一直在存图片」。
                raise
            except RuntimeError as error:
                freeze_before_retry(self.runtime, "页面识别异常", f"页面识别异常：{error}")
                if isinstance(error, UnrecognizedScreen):
                    wake_result = self.unknown_screen_wake.handle(
                        screen,
                        context=f"竞技场:{state_label(self.machine.state)}",
                    )
                    if wake_result is UnknownWakeResult.WAITING:
                        self.sleep(self.poll_seconds)
                        continue
                timeout = self._TIMEOUT_SECONDS[self.machine.state]
                if self.now() - state_started >= timeout:
                    # 未知画面超时结束本轮；异常收尾交主入口处理。
                    diagnostic = self._save_failure_diagnostic(
                        f"timeout_{self.machine.state.value}",
                        screen,
                        action=None,
                        attempt=1,
                        conclusion=f"页面识别超时：{error}",
                    )
                    self.runtime.log(
                        f"模式=竞技场 页面={state_label(self.machine.state)} "
                        f"状态=超时无进展 诊断={diagnostic}"
                    )
                    raise RuntimeError(
                        f"页面无进展：{error}；已安全停止并保存诊断 {diagnostic}"
                    ) from error
                self.sleep(self.poll_seconds)
                continue

            retry_recovered(self.runtime, "页面识别异常")
            self.unknown_screen_wake.reset()
            if max_cycles is not None and self.machine.completed_cycles >= max_cycles:
                self.runtime.log(
                    f"模式=竞技场 轮次={self.machine.completed_cycles} "
                    "业务完成=结算返回对手列表 目标连续=2"
                )
                self._close_out()
                return self.machine.completed_cycles
            self.runtime.log(
                f"模式=竞技场 轮次={self.machine.completed_cycles + 1}/{max_cycles or '?'} "
                f"页面={state_label(state_before)} 动作候选={action.name} "
                f"依据={action.reason or '测试动作'}"
            )
            cycles_before = self.machine.completed_cycles
            if self.runtime.dry_run:
                self.runtime.click(action.point, action.name)
                return self.machine.completed_cycles

            if action.name == "battle-start":
                # 真正的普通开战输入：点之前开窗，转场（含确认弹窗）和整场监督
                # 都由这一份授权覆盖；切换控件走下面的 `_execute_transition`。
                self._note_battle_window(True)
                try:
                    with operation_basis(self.runtime, screen):
                        self.runtime.click(action.point, action.name)
                    self._run_committed_battle(
                        cycle=self.machine.completed_cycles + 1,
                    )
                finally:
                    self._note_battle_window(False)
                state_started = self.now()
                stable.reset()
                conclusion_gate.reset()
                continue

            if action.name == "refresh-opponents":
                raw_refresh = isinstance(self.machine, ArenaOriginalSettlementMachine)
                source_list = screen.copy() if raw_refresh or self.refresh_mode == "gold" else None
                with operation_basis(self.runtime, screen):
                    self.runtime.click(action.point, action.name)
                try:
                    safe = self._wait_until_safe_list(action, source_list=source_list)
                except ResourceExhausted as error:
                    # 无合适对手或免费刷新冷却属于资源/自然终点，
                    # 自有循环须登记结论并走正常收尾，不冒充运行异常。
                    self.resource_exhausted = True
                    self.natural_end = bool(getattr(error, "natural_end", False))
                    self.resource_reason = str(error) or getattr(error, "stop_label", "")
                    self.runtime.log(
                        f"模式=竞技场 停止={error.stop_label} "
                        f"已完成={self.machine.completed_cycles} 详情={error}"
                    )
                    self._close_out()
                    return self.machine.completed_cycles
                if not safe:
                    failure_screen = self.runtime.capture()
                    diagnostic = self._save_failure_diagnostic(
                        "refresh_opponents_failed",
                        failure_screen,
                        action=action,
                        attempt=1,
                        conclusion="刷新后未出现可安全挑战的对手列表",
                    )
                    self.runtime.log(
                        "模式=竞技场 页面=对手列表 动作=刷新对手 "
                        f"停止=刷新后没有安全对手 现场={diagnostic}"
                    )
                    raise RuntimeError(
                        f"刷新对手后未出现安全对手列表；已保存诊断 {diagnostic}"
                    )
                self.machine.state = ArenaState.LIST
                state_started = self.now()
                stable.reset()
                conclusion_gate.reset()
                continue

            if action.name == "claim-weekly-reward":
                with operation_basis(self.runtime, screen):
                    self.runtime.click(action.point, action.name)
                if not self._wait_until_weekly_reward_claimed(action):
                    failure_screen = self.runtime.capture()
                    diagnostic = self._save_failure_diagnostic(
                        "claim_weekly_reward_failed",
                        failure_screen,
                        action=action,
                        attempt=1,
                        conclusion="点击每周对战奖励后红点未消失",
                    )
                    self.runtime.log(
                        "模式=竞技场 页面=对手列表 动作=领取每周对战奖励 "
                        f"停止=红点未消失 现场={diagnostic}"
                    )
                    raise RuntimeError(
                        f"领取每周对战奖励后红点未消失；已保存诊断 {diagnostic}"
                    )
                self.machine.weekly_reward_checked = True
                state_started = self.now()
                stable.reset()
                conclusion_gate.reset()
                continue

            self._current_action = action
            with operation_basis(self.runtime, screen):
                self._execute_transition(action)
            if (
                action.name == "start-quick-battle"
                and self.machine.state is ArenaState.RESULT
            ):
                # 快速战斗可能跳过战斗画面直接到**普通**结算页：没有监督进程可记账，
                # 在这里补记一次；随后照常走结果确认。落到 QUICK_WAIT 的那条路由
                # 等待器在结算页记战绩，两处互斥（if/elif），不会记两笔。
                self._record_outcome(cycle=self.machine.completed_cycles + 1)
            elif (
                action.name == "start-quick-battle"
                and self.machine.state is ArenaState.QUICK_RESULT
            ):
                # 等待页只亮 1~3 秒，错过时已停在**快速**结算页（胜/负都认）：
                # 这一下视为已开战并打完，就地补记一次战绩；落 QUICK_WAIT 的那条路
                # 由等待器自己记账，两处互斥，不会记两笔。
                self._record_outcome(
                    cycle=self.machine.completed_cycles + 1, quick=True
                )
            elif (
                action.name
                in {
                    "switch-to-normal-battle",
                    "switch-to-quick-battle",
                    "start-quick-battle",
                }
                and self.machine.state is ArenaState.BATTLE
            ):
                self._run_committed_battle(cycle=self.machine.completed_cycles + 1)
            if self.machine.completed_cycles > cycles_before:
                self.runtime.log(
                    f"模式=竞技场 轮次={self.machine.completed_cycles} "
                    "业务完成=结算返回对手列表 目标连续=2"
                )

            if self.machine.state != state_before:
                state_started = self.now()
            self.sleep(self.poll_seconds)

        self._close_out()
        return self.machine.completed_cycles

    # 转场与逐帧保存沿用事务基类；竞技场特有机制通过钩子实现。

    def _wait_until_weekly_reward_claimed(self, action: Action) -> bool:
        """等待每周对战奖励标记消失且页面可读，连续两帧成立才确认。
        宝石领取后仍可达0.9137；红点为零可能是遮罩压暗。
        标题白字正常131/161px，压暗为0px；同时排除断网遮罩。
        画面不可读只等待，点击后不重发；超时留证停止。
        """
        self.sleep(self._SETTLE_SECONDS)
        started = self.now()
        stable = StableObservation(required=2)
        absolute = min(30, self._TIMEOUT_SECONDS[ArenaState.LIST])
        while self.now() - started < absolute:
            screen = self.runtime.capture()
            if self.runtime.diagnostic_dir is not None:
                self.runtime.save_current_frame(screen)
            in_list = self.machine.is_in_state(screen, ArenaState.LIST)
            raw = isinstance(self.machine, ArenaOriginalSettlementMachine)
            geometry = {"content_pixels": True} if raw else {}
            dot = weekly_reward_dot_pixels(screen, **geometry)
            title_bright = weekly_reward_title_bright_pixels(screen, **geometry)
            # 标题白字是「画面没被压暗」的正向证据；缺了它，红点 0 无法证伪遮罩。
            page_readable = (
                title_bright >= WEEKLY_REWARD_TITLE_MIN_BRIGHT_PIXELS
            )
            # 局部遮罩（红点被压暗但标题仍在）靠断网文案排除：真机帧 0.9992，
            # 正常列表 / 可领 / 已领帧全部 None（全库 218 张扫描见 global_popups）。
            network_match = (
                find_network_retry(screen, self.machine.templates.network_templates,
                                   **({"content_render": screen} if raw else {}))
                if self.machine.templates.network_templates is not None
                else None
            )
            overlay_visible = network_match is not None
            claimed = (
                in_list
                and dot < WEEKLY_REWARD_DOT_MIN_PIXELS
                and page_readable
                and not overlay_visible
            )
            if not in_list or not page_readable or overlay_visible:
                self.runtime.log(
                    "模式=竞技场 动作=claim-weekly-reward 结论待确认=画面不可读 "
                    f"列表={in_list} 标题白像素={title_bright} 红点={dot} "
                    f"断网遮罩={overlay_visible} 只等不记已领"
                )
            if stable.update("claimed" if claimed else "other") and claimed:
                self.runtime.log(
                    "模式=竞技场 转场确认 动作=claim-weekly-reward "
                    "目标=每周奖励红点消失 目标连续=2 "
                    f"红点={dot} 标题白像素={title_bright}"
                )
                return True
            self.sleep(self.poll_seconds)
        return False

    def _refresh_window_seconds(self) -> float:
        """按刷新批数计算总时间预算，与列表页无进展超时独立。"""
        batches = (
            1 + self.max_gold_refreshes
            if self.refresh_mode == "gold"
            else self._FREE_REFRESH_BATCHES
        )
        return self._REFRESH_LEAD_SECONDS + batches * self._REFRESH_BATCH_SECONDS

    def _wait_until_safe_list(
        self, action: Action | None = None, *, source_list: np.ndarray | None = None,
    ) -> bool:
        """等待稳定的新批次，直到有安全对手或批次预算用尽。

        翻牌动画未结束时头像不完整，可能遗漏避战英雄，因此只在画面
        连续两帧稳定后判断，每批仅记录一次互斥的业务结论。
        每批独立验收期限，确认框补点不新开一批；总窗口和无进展超时独立。
        """
        raw = isinstance(self.machine, ArenaOriginalSettlementMachine)
        if raw and (
            not self.machine.allow_original_refresh or action is None or source_list is None
            or not self.machine._opponent_list_allowed(source_list)
        ):
            return False
        native_confirm_sent = native_receipt = False
        batch_started = self.now()
        self.sleep(self._SETTLE_SECONDS)
        started = self.now()
        last_progress = started
        previous: Optional[np.ndarray] = None
        absolute = self._refresh_window_seconds()
        no_progress = min(45, self._TIMEOUT_SECONDS[ArenaState.LIST])
        settled = StableObservation(required=2)
        # 点完刷新/确认之后，必须先看到画面真的变过，才允许拿这几帧去判：
        # 确认框关掉、翻牌还没开始之间有一段静止画面，那还是上一批的列表。
        await_change = False
        confirm_retry: SourceRetryGate | None = None
        confirmed_paid: bool | None = None
        pending_gold_refresh = False
        refresh_attempts = 1 if action is not None else 0
        # 总批次 = 免费首批 + 用户设的金币次数（金币模式）。免费模式不限批次：
        # 免费是冷却制，冷却没好时会弹金币确认框，那时按业务空态收工，绝不花金币。
        max_refresh_attempts = (
            1 + self.max_gold_refreshes if self.refresh_mode == "gold" else None
        )
        while self.now() - started < absolute:
            if self.now() - batch_started >= self._REFRESH_BATCH_SECONDS:
                self.runtime.log(
                    "模式=竞技场 页面=对手列表 动作=安全停止 "
                    f"原因=本批刷新验收超时 {self._REFRESH_BATCH_SECONDS:.0f}秒"
                )
                return False
            screen = self.runtime.capture()
            if self.runtime.diagnostic_dir is not None:
                self.runtime.save_current_frame(screen)
            have_previous = previous is not None
            # 画幅变了也算「变了」：``meaningful_change`` 对尺寸不同的两帧直接返回
            # False（它默认同一次运行画幅固定），拿它当唯一判据会把「窗口被改过
            # 尺寸」误当成「画面没动」。
            changed = have_previous and (
                previous.shape != screen.shape
                or meaningful_change(previous, screen)
            )
            previous = screen
            if changed:
                last_progress = self.now()
                await_change = False
            if self.now() - last_progress >= no_progress:
                # 画面这么久一点没变：不是「还在转场」，是卡住了 —— 留现场给人工看帧。
                self.runtime.log(
                    "模式=竞技场 页面=对手列表 动作=安全停止 "
                    f"原因=刷新等待期间画面持续无变化 {no_progress:.0f}秒"
                )
                return False
            if not have_previous:
                # 首帧没有可比的前一帧，不算「落定」的证据（也不能当「在动」）。
                self.sleep(self.poll_seconds)
                continue
            # 只认落定的帧：连续两帧没有可辨认的变化，才允许下结论。
            still = not changed
            if not (settled.update("still" if still else "moving") and still):
                if confirm_retry is not None:
                    confirm_retry.observe(None)
                self.sleep(self.poll_seconds)
                continue
            # 前景确认窗否决底层列表：遮罩会压暗红色状态像素，不能把
            # 被遮住的对手行当作可用列表。标题阻断由 is_in_state 共享执行；
            # 有合法报价的确认点也独立阻断，不能替代点击授权。
            geometry = {"content_pixels": True} if raw else {}
            refresh_confirm = self.machine.free_refresh_confirm(screen, **geometry)
            using_paid = False
            if refresh_confirm is None:
                paid_confirm = self.machine.paid_refresh_confirm(screen, **geometry)
                if paid_confirm is not None:
                    refresh_confirm = paid_confirm
                    using_paid = True
            if refresh_confirm is not None:
                if raw and native_confirm_sent:
                    self.sleep(self.poll_seconds)
                    continue
                if confirm_retry is not None:
                    # 同一批只能重试原报价类型；不因弹窗变更而授权另一种刷新。
                    confirm_retry.observe(using_paid == confirmed_paid)
                    if not confirm_retry.can_retry:
                        self.sleep(self.poll_seconds)
                        continue
                if using_paid and self.refresh_mode == "free":
                    # 免费是冷却制：弹金币框说明免费还没好。免费模式不花金币，
                    # 按业务空态收工，不点这个框，也不在那干等冷却。
                    self.runtime.log(
                        "模式=竞技场 页面=金币刷新确认 动作=安全停止 "
                        "免费冷却未到、免费模式不花金币 原因=没有免费刷新机会"
                    )
                    raise FreeRefreshCooling(
                        "免费刷新冷却中，免费模式不花金币，本轮无免费机会"
                    )
                if (
                    using_paid
                    and self.machine.gold_refresh_count >= self.max_gold_refreshes
                ):
                    self.runtime.log(
                        "模式=竞技场 页面=金币刷新确认 动作=安全停止 "
                        f"金币刷新已落定批次={self.machine.gold_refresh_count}/"
                        f"{self.max_gold_refreshes} 原因=次数已用尽仍无安全对手"
                    )
                    raise NoEligibleOpponent(
                        f"金币刷新已落定批次达上限（{self.machine.gold_refresh_count}/"
                        f"{self.max_gold_refreshes}），仍无安全对手"
                    )
                if confirm_retry is None:
                    confirm_retry = SourceRetryGate(
                        retry_seconds=DEFAULT_ACTION_RETRY_SECONDS, now=self.now,
                    )
                    confirmed_paid = using_paid
                else:
                    confirm_retry.record_retry()
                self.runtime.log(
                    f"模式=竞技场 页面={'金币' if using_paid else '免费'}刷新确认 "
                    f"动作=confirm-free-refresh 尝试={confirm_retry.attempts}/{confirm_retry.max_attempts} "
                    f"金币刷新已落定批次={self.machine.gold_refresh_count}/{self.max_gold_refreshes} "
                    f"置信度={refresh_confirm.score:.3f}"
                )
                if raw:
                    if frame_geometry.to_render_point(refresh_confirm.center) is None:
                        return False
                    native_confirm_sent = True
                with operation_basis(self.runtime, screen):
                    self.runtime.click(
                        refresh_confirm.center,
                        "confirm-free-refresh",
                    )
                pending_gold_refresh = using_paid
                settled.reset()
                await_change = True
                self.sleep(self._SETTLE_SECONDS)
                continue
            if confirm_retry is not None:
                # 明确落到列表即结束原确认框的补点授权；未知帧只清稳定计数。
                confirm_retry.observe(
                    False if self.machine.is_in_state(screen, ArenaState.LIST) else None
                )
            if await_change:
                # 点完还没看到画面变过：这一帧仍是上一批的列表，不判。
                self.sleep(self.poll_seconds)
                continue
            if not self.machine.is_in_state(screen, ArenaState.LIST):
                # 落定了但不是对手列表（转场中间页、未知页）：不判，继续等。
                # 卡死由上面「画面持续无变化」的看门狗兜住。
                self.sleep(self.poll_seconds)
                continue
            if raw and not native_receipt:
                if (
                    not native_confirm_sent or not self.machine._opponent_list_allowed(screen)
                    or not self.machine._native_refresh_has_new_roster(source_list, screen)
                ):
                    self.sleep(self.poll_seconds)
                    continue
                native_receipt = True
            if pending_gold_refresh:
                # 弹窗消失是转场进展，不证明原对手已替换。
                if not raw and source_list is not None and not ArenaStateMachine._opponent_roster_changed(
                    source_list, screen,
                ):
                    self.sleep(self.poll_seconds)
                    continue
                self.machine.gold_refresh_count += 1
                pending_gold_refresh = False
                self.runtime.log(
                    "模式=竞技场 动作=refresh-opponents 目标=金币刷新新批次已落定 "
                    f"金币刷新已落定批次={self.machine.gold_refresh_count}/{self.max_gold_refreshes}"
                )
            if self.machine.has_safe_opponent(screen):
                if action is not None:
                    self.machine.commit(action, ArenaState.LIST)
                self.runtime.log(
                    "模式=竞技场 转场确认 动作=refresh-opponents "
                    "目标=含安全对手的列表 目标连续=2"
                )
                return True
            if action is None:
                # 调用方没点过刷新、也没给刷新授权：只能等，不能替它刷。
                self.sleep(self.poll_seconds)
                continue
            # 这一批已落定、且全不合格：刷一批查一批，直到次数用尽。
            if (
                max_refresh_attempts is not None
                and refresh_attempts >= max_refresh_attempts
            ):
                # 批次用尽是「名单条件下今天没对手」的正常业务空态，按资源类结束；
                # 不走到超时故障那条路，也不「忽略名单随便打一个」。
                self.runtime.log(
                    "模式=竞技场 页面=对手列表 动作=安全停止 "
                    f"刷新批次={refresh_attempts}/{max_refresh_attempts} "
                    f"金币刷新已落定批次={self.machine.gold_refresh_count}/"
                    f"{self.max_gold_refreshes} 原因=次数用尽仍无安全对手"
                )
                raise NoEligibleOpponent(
                    f"刷新批次已用尽（{refresh_attempts}/"
                    f"{max_refresh_attempts}），仍无安全对手"
                )
            if (
                self.refresh_mode == "gold"
                and self.machine.gold_refresh_count >= self.max_gold_refreshes
            ):
                # 金币刷新额度耗尽即停止，不额外试探免费刷新。
                self.runtime.log(
                    "模式=竞技场 页面=对手列表 动作=安全停止 "
                    f"金币刷新已落定批次={self.machine.gold_refresh_count}/"
                    f"{self.max_gold_refreshes} 原因=已落定批次达上限且未识别到符合条件的对手"
                )
                raise NoEligibleOpponent(
                    f"金币刷新已落定批次达上限（{self.machine.gold_refresh_count}/"
                    f"{self.max_gold_refreshes}），仍无安全对手"
                )
            # 只有开启新批次，才能建立新的确认输入预算。
            confirm_retry = None
            confirmed_paid = None
            refresh_attempts += 1
            if raw:
                native_confirm_sent = native_receipt = False
                source_list = screen.copy()
                point = self.machine._refresh_point(screen, content_pixels=True)
                if frame_geometry.to_render_point(point) is None:
                    return False
                action = replace(action, point=point)
            else:
                source_list = screen.copy() if self.refresh_mode == "gold" else None
            self.runtime.log(
                "模式=竞技场 转场重试 动作=refresh-opponents "
                f"来源=新一批对手仍无安全选项 尝试={refresh_attempts}/"
                f"{max_refresh_attempts or '不限'} 坐标={action.point}"
            )
            batch_started = self.now()
            with operation_basis(self.runtime, screen):
                self.runtime.click(action.point, action.name)
            settled.reset()
            await_change = True
            self.sleep(self._SETTLE_SECONDS)
        return False
