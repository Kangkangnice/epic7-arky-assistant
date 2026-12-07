from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import random
from time import sleep as default_sleep
from typing import Any, Callable, Optional, Sequence

import cv2
import numpy as np

from auto_game_unified.core.battle_supervisor import (
    AutoBattleState,
    BattleConfig,
    BattleObservation,
    BattleSupervisor,
    valid_game_frame,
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
from auto_game_unified.core.safety_reporting import preserve_terminal_error
from auto_game_unified.core.failure_history import freeze_before_retry, retry_recovered
from auto_game_unified.core.runtime import (
    ManualStop,
    PurchaseReceiptUnclear,
    ResourceExhausted,
    Runtime,
)
from auto_game_unified.core.supervisor import (
    ConclusionGate,
    StableObservation,
    meaningful_change,
)
from auto_game_unified.games.epic7.battle_controls import (
    BattleControls,
    battle_scene_visible,
    observe_battle_controls,
    resolve_auto_state,
)
from auto_game_unified.games.epic7.arena_points import read_opponent_points
from auto_game_unified.games.epic7.hero_match import (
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


def _enabled_green_confirm(screen: np.ndarray, point: tuple[int, int]) -> bool:
    """Check the bright green strip just below the matched confirmation text."""
    sx = screen.shape[1] / ARENA_REFERENCE_SIZE[0]
    sy = screen.shape[0] / ARENA_REFERENCE_SIZE[1]
    x, y = point
    strip = screen[
        y + round(17 * sy) : y + round(41 * sy),
        max(0, x - round(45 * sx)) : x + round(45 * sx),
    ]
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
    search_hsv = cv2.cvtColor(screen[y : y + height, x : x + width], cv2.COLOR_RGB2HSV)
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
) -> Optional[Match]:
    """Return Confirm only when the promotion arrow and button are both visible.

    ``close_hint`` 是 PC 专属的「点击关闭 ∨」。给了且命中就用它当点击点：
    PC 的「升级奖励」弹窗**最底部还有一颗半透明「确认」**（属于被弹窗盖住的底层
    页面），``confirm_template`` 会命中它 ⇒ 点在盖住的按钮上纹丝不动 ——
    2026-11-05 22:28 实测就是这么卡满 42 秒转场超时的。
    模拟器没有这张图 ⇒ ``close_hint`` 是 None ⇒ 走原逻辑，行为一字不变。
    """

    def locate(
        template: np.ndarray,
        region: tuple[int, int, int, int],
        lower: np.ndarray,
        upper: np.ndarray,
        mode: str = MATCH_MODE_RAW,
    ) -> Optional[Match]:
        scale_x = screen.shape[1] / _RANK_PROMOTION_REFERENCE_SIZE[0]
        scale_y = screen.shape[0] / _RANK_PROMOTION_REFERENCE_SIZE[1]
        ref_x, ref_y, ref_width, ref_height = region
        x, y, width, height = (
            round(ref_x * scale_x),
            round(ref_y * scale_y),
            round(ref_width * scale_x),
            round(ref_height * scale_y),
        )
        search_hsv = cv2.cvtColor(
            screen[y : y + height, x : x + width], cv2.COLOR_RGB2HSV
        )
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
    if confirm is None or (shared_only and not _enabled_green_confirm(screen, confirm.center)):
        return None
    return Match(confirm.center, min(arrow.score, confirm.score))


def find_free_refresh_confirm(
    screen: np.ndarray,
    title_template: np.ndarray,
    free_template: np.ndarray,
    confirm_template: np.ndarray,
    threshold: float = 0.90,
) -> Optional[Match]:
    """Return Confirm only for the explicit free opponent-refresh offer."""

    white_lower = np.array([0, 0, 140])
    white_upper = np.array([179, 110, 255])
    title = _locate_refresh_anchor(
        screen, title_template, _FREE_REFRESH_TITLE_REGION,
        white_lower, white_upper, threshold,
    )
    free_offer = _locate_refresh_anchor(
        screen, free_template, _FREE_REFRESH_OFFER_REGION,
        np.array([15, 80, 100]), np.array([45, 255, 255]), threshold,
    )
    confirm = _locate_refresh_anchor(
        screen, confirm_template, _FREE_REFRESH_CONFIRM_REGION,
        white_lower, white_upper, threshold,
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
) -> Optional[Match]:
    """Return Confirm only for the paid refresh offer; never read its amount."""

    white_lower = np.array([0, 0, 140])
    white_upper = np.array([179, 110, 255])
    title = title_match if title_match is not None else _locate_refresh_anchor(
        screen, title_template, _FREE_REFRESH_TITLE_REGION,
        white_lower, white_upper, threshold,
    )
    # 与免费刷新共用同一套锚点映射；两端各自的文字兜底只用于排除「免费」。
    free_offer = _locate_refresh_anchor(
        screen, free_template, _FREE_REFRESH_OFFER_REGION,
        np.array([15, 80, 100]), np.array([45, 255, 255]), threshold,
    )
    if free_offer is None:
        free_offer = confirm_text_template(
            screen, free_template, _FREE_REFRESH_OFFER_REGION,
            "免费", ARENA_REFERENCE_SIZE,
        )
    confirm = _locate_refresh_anchor(
        screen, confirm_template, _FREE_REFRESH_CONFIRM_REGION,
        white_lower, white_upper, threshold,
    )
    if confirm is None:
        confirm = confirm_text_template(
            screen, confirm_template, _FREE_REFRESH_CONFIRM_REGION,
            "确认", ARENA_REFERENCE_SIZE,
        )
    if (
        title is None
        or free_offer is not None
        or confirm is None
        or not _enabled_green_confirm(screen, confirm.center)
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


# 日志用画面名：state.value -> 中文画面描述
STATE_LABELS = {
    ArenaState.LIST: "对手列表",
    ArenaState.SELECTED: "对手详情",
    ArenaState.TEAM: "队伍选择",
    ArenaState.BATTLE: "战斗中",
    ArenaState.RESULT: "战斗结果",
    ArenaState.CONFIRMING: "结果确认中",
}


def state_label(state: ArenaState) -> str:
    return STATE_LABELS.get(state, state.value)


class ArenaOutcome(Enum):
    """一局竞技场的结算结果。

    两个判据现在**都有实测正例**（2026-09-25 起）：

    - ``WIN`` ← ``result_victory``（屏幕上的「VICTORY」大字）：真机赢局帧 0.8761~0.8816，
      全库 227 张夹具里除结果页外最高 0.2724。
    - ``LOSE`` ← ``result_defeat``（屏幕上的「DEFEAT」大字）：真机输局帧 0.9871~1.0000，
      **赢局帧只有 0.1090~0.1129**，全库夹具里最高 0.3828。

    ⚠️ 在这之前 ``LOSE`` 是**推理判据**（「积分面板在、VICTORY 不在」），而那份推理的
    兜底锚点 ``result_rating`` 在真机上只有 0.38 ⇒ 实际效果是**输局全被判成 ``UNKNOWN``**
    （2026-09-25 实跑 5 局：3 胜 2 输，报出来是「胜 3（未知 2）」，那两张输局帧现在
    就是新锚点的素材来源）。

    认不出（两个横幅都没有、画面还不是结算页）仍然单列 ``UNKNOWN``，**绝不并入「负」**：
    宁可显示「未知 1」，也不能报一个没把握的比分。
    """

    WIN = "win"
    LOSE = "lose"
    UNKNOWN = "unknown"


OUTCOME_LABELS = {
    ArenaOutcome.WIN: "胜",
    ArenaOutcome.LOSE: "负",
    ArenaOutcome.UNKNOWN: "未知",
}

# 「NPC交战对手」页标题的搜索区与阈值（2026-11-16 实测：NPC 页 1.0000、
# 普通列表 0.3898、队伍选择 0.2141 ⇒ 0.88 两侧余量都厚）。
_NPC_TITLE_REGION = (400, 170, 340, 120)
_NPC_TITLE_THRESHOLD = 0.88
# 右菜单「交战对手」页签的中心（2026-11-16 实测；与「NPC对战」页签同一列）。
_CHALLENGE_TAB_POINT = (1661, 228)
# 右菜单「NPC对战」页签的中心（2026-11-21 从 tests/fixtures/epic7_arena/npc_list.png
# 实测：与「交战对手」同一列，行距 150px ⇒ 228 + 150 = 378）。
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


# 「点下去就花资源」的两颗按钮。这两颗是不可逆动作：只提交一次，回执未明停下对账，
# 见 ``ArenaRunner._retry_block_reason`` 与 ``_transition_failure_message``。
_PURCHASE_ACTIONS = ("purchase-friendship-ticket", "purchase-skystone-ticket")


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
    """竞技场的一个动作。

    ⚠️ 它按**位置**传了 5 个参数（第 3 个是自己的 ``source_state``），而契约里的第 3 个位置
    是 ``source_page`` —— 2026-09-30 实测：直接让这个类继承 ``RouteAction`` 会把一个状态枚举
    静默绑到 ``source_page`` 上，**不报错**。所以同一次改动里把 7 个构造点全改成关键字，
    并加了一条 AST 护栏（``tests/test_route_actions.py``：任何 ``*Action`` 调用超过 2 个位置
    参数就红）。这是本文件本次唯一的改动点，状态机逻辑一字未动。
    """

    source_state: ArenaState | None = None
    target_states: tuple[ArenaState, ...] = ()
    irreversible: bool = False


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
    # 每周对战奖励（2026-11-17）：左侧「每周对战奖励」标题 + 红点。
    # 领取前后宝石图案亮度不同，只有红点能区分，红点判据在 evidence/arena.py。
    weekly_reward_title: np.ndarray
    # VS 段位确认页（PC 独有）：点完「战斗开始」后、真正进战斗前的一道拦截页。
    # 只裁绿色「确认」按钮本身（段位无关，满足"公共部分"要求）；模拟器无此页 → None。
    vs_confirm: "np.ndarray | None" = None
    # 2026-11-05「升级奖励」弹窗：弹窗里真正的关闭点是中间那行「点击关闭 ∨」。
    # PC 上弹窗**最底部还有一颗半透明「确认」**（属于被盖住的底层页面），
    # `rank_confirm` 会命中它 ⇒ 点在盖住的按钮上纹丝不动 ⇒ 42 秒转场超时。
    # 只有 pc/ 有图 ⇒ 模拟器为 None ⇒ 仍走老的 `rank_confirm`，行为一字不变。
    rank_close_hint: "np.ndarray | None" = None
    # 「NPC交战对手」页标题（2026-11-16 采）：用来判断当前停在哪个页签。
    # 可选素材：没采到就当成「不在 NPC 页」，行为与旧版一致。
    npc_title: "np.ndarray | None" = None
    # 历史付费报价素材。金币刷新已改用共享标题、免费报价反例和可用绿键判定，
    # 不再依赖这张图；字段保留只为兼容旧装配，不参与运行判据。
    # ⚠️ 带默认值的字段必须排在所有无默认值字段之后（dataclass 约束）。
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
    """判奖护栏的断网模板：必须含「与服务器的连接已中断」那张变体。

    全局守卫的 loader 把两张文案都当可选/多候选，缺一张仍能启动（它还有别的弹窗要管）。
    判奖护栏不行：11-18 遮罩帧实测只有 ``network_disconnected_message.png`` 命中 0.9992，
    ``network_message.png`` 完全不匹配 —— 少了这张变体，护栏就挡不住那次误判，等于
    判据静默消失。因此这里在装配期强制它存在，缺了直接抛，路线起不来（fail closed）。

    ⚠️ 不改共享 loader：全局守卫的语义是「能认几种认几种」，判奖的语义是
    「少一种就会误判完成」，两者不能共用同一档可选性。
    """
    templates = load_network_reconnect_templates(template_dir / "global")
    if templates.message_alt is None:
        raise FileNotFoundError(
            "竞技场判奖护栏缺少 network_disconnected_message.png："
            "该断网变体是周奖红点误判的唯一排除证据，缺图不得带半套判据启动"
        )
    return templates


def build_templates(template_dir: Path) -> ArenaTemplates:
    """竞技场模板。

    ⚠️ 以前这里有个 ``backend`` 形参，只用来给结果页门槛按平台分叉（PC 0.93 /
    模拟器 0.98）。分叉的原因是拿模拟器的图去认 PC 的按钮；现在阈值只剩共享基线
    一套，平台差异由共享判据（原样 / 低通 / 受限尺度）处理。
    """
    evidence = build_arena_evidence(template_dir)
    # ``arena_vs_confirm.png`` / ``rank_close_hint.png`` 原本只存在于 PC 覆盖目录，
    # 2026-12-01 随 PC 素材清理一并删除 ⇒ 这里取到的是不存在的共享路径，
    # 下面按 ``is_file()`` 判空，两条判据自动跳过。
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
    # 放在类上是为了让「不经过 Runner」的状态机测试也保持改动前的行为。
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

    # 每周对战奖励的点击点相对「每周对战奖励」标题中心的偏移（画布 1982x1132）。
    # 2026-11-18 实测标定：标题中心 (115,701)、亮宝石图案中心 (319,709)。
    # ⚠️ **不能再用模板定位宝石**：11-17 那张 `arena_weekly_reward_icon.png` 裁的是
    # 标题右侧会变的次数文字 `(1/3)`，命中点落在文字上（245,696）在宝石左侧 74 像素，
    # 真机点了一整轮 33 秒毫无反应，红点当然还在（当日唯一一处失败）。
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
    }
    _ACTION_NAME = {
        ArenaState.SELECTED: "challenge",
        ArenaState.TEAM: "battle-start",
        ArenaState.BATTLE: "enable-auto",
        ArenaState.RESULT: "confirm-result",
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
        # 默认 ``player`` 与改动前行为一致（先切回交战对手，切不动就打 NPC）。
        # 选 ``npc`` 时反过来：停在交战对手页就点一次「NPC对战」，之后照常选行。
        self.opponent_source = "player"
        # 本轮打过哪几种：``player`` = 交战对手，``npc`` = NPC 对战。
        # 结算行要写清是哪一种（用户 2026-11-16 要求）；两种都打过就都写。
        self.battle_kinds: set[str] = set()
        # 每周对战奖励：点过一次就置真，防止主循环重试时重复领取。
        self.weekly_reward_checked = False

    def commit(self, action: Action, target: ArenaState) -> None:
        if action.source_state is not self.state:
            raise RuntimeError("竞技场动作来源状态与当前状态不一致")
        if target not in action.target_states:
            raise RuntimeError("竞技场动作目标状态不在合同中")
        if action.name == "confirm-result":
            self._cycle_pending = True
        self.state = target
        if action.name == "challenge" and target is ArenaState.TEAM:
            self._selected_opponent = None
        if (
            target is ArenaState.LIST
            and self._cycle_pending
            and action.name in {"confirm-result", "confirm-rank"}
        ):
            self.completed_cycles += 1
            self._cycle_pending = False
        if target is ArenaState.LIST:
            # 回到对手列表 = 这一页的对手已经换过（打完一轮 / 段位确认后），
            # 上一页的积分读数作废，免得拿旧分数去比新一批对手。
            self._reset_points()

    def resume_from(self, state: ArenaState) -> None:
        """拨到用户停下的那一步，原样接管进度继续往下跑。

        语义是「**保留当前进度**」—— 比如停在对手详情页就继续点挑战，而不是退回列表
        重选对手。（2026-09-26 之前另有一个 ``reset_after_recovery`` 做「退回列表重开
        一轮」，随用户「回家就是结束」的拍板一起删除。）

        落在 RESULT / CONFIRMING 时的计数口径：这两页都已经在「这一局打完」之后
        （RESULT 是结算页、还没点确认；CONFIRMING 是确认之后、段位弹窗那一步）。
        所以 ``_cycle_pending`` 只在 CONFIRMING 置真 —— 用户手动打完并确认过的这一局
        算作已完成的一轮，回到列表时 +1，跟本进程自己打完一局的口径完全一致；
        落在 RESULT 时置假，因为这一次的确认还得由本进程去点，那一轮会照常走完再 +1。
        两种落点都只 +1 一次，不会重复计数（``commit("confirm-result")`` 之后
        CONFIRMING 分支会立刻把 pending 清掉）。

        ``resumed_from`` 记下落点，Runner 用它区分「接力落在局内」和「正常从入口开始」。
        """
        self.state = state
        self.resumed_from = state
        self._selected_opponent = None
        self._reset_points()
        self._cycle_pending = state is ArenaState.CONFIRMING

    def _locate(self, screen: np.ndarray, template_name: str) -> Optional[Match]:
        threshold = self._THRESHOLDS.get(template_name, self.templates.threshold)
        # 与导航层、视觉诊断共用 ``locate_with_fallback``（同一把尺子）：
        # 原样优先，原样不过阈才用低通补一次。2026-11-01：PC 上对手列表页
        # 原样只有 0.841（阈 0.88）⇒ 导航认得出、路线认不出，就是因为少走这一步。
        return locate_with_fallback(
            template_name,
            screen,
            getattr(self.templates, template_name),
            threshold,
            region=self._REGIONS[template_name],
            reference_size=self._REFERENCE_SIZE,
        )

    def _visible(self, screen: np.ndarray, template_name: str) -> bool:
        return self._locate(screen, template_name) is not None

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
        """当前是不是停在「NPC交战对手」页签上（缺图时恒 False，行为同旧版）。"""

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

    def outcome_scores(self, screen: np.ndarray) -> dict[str, float]:
        """三个结果锚点的原始最高分（只给"认不出"时的诊断用，不参与判定）。"""

        scores: dict[str, float] = {}
        for name in ("result_victory", "result_defeat", "result_rating"):
            match = find_best_template(
                screen,
                getattr(self.templates, name),
                self._REGIONS[name],
                reference_size=self._REFERENCE_SIZE,
            )
            scores[name] = 0.0 if match is None else match.score
        return scores

    def observe_outcome(self, screen: np.ndarray) -> ArenaOutcome:
        """读出这一局是赢、输，还是认不出。

        判据**与接力同源**（同一对结果页模板、同一组阈值，见 ``detect_resume_state``），
        不另定一套口径 —— 否则就会长出「接力认得出、跑起来认不出」的第二种说法。

        顺序不能颠倒：先看 ``result_victory``（只有赢才有），再看 ``result_defeat``
        （只有输才有）。``result_rating`` 留在最后兜底 —— 它只在旧基准夹具上有效、
        真机上只有 0.38（见 ``evidence/arena.py``），留着是为了「横幅还在淡入」的那几帧
        还有个依据，不是主判据。三个都不在，说明画面还不是结算页（多半停在结算动画里），
        返回 ``UNKNOWN`` 而不是硬算成输。
        """
        if self._visible(screen, "result_victory"):
            return ArenaOutcome.WIN
        if self._visible(screen, "result_defeat"):
            return ArenaOutcome.LOSE
        if self._visible(screen, "result_rating"):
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

    def opponent_availability(
        self,
        screen: np.ndarray,
    ) -> tuple[bool | None, bool | None, bool | None]:
        availability: list[bool | None] = []
        hsv = cv2.cvtColor(screen, cv2.COLOR_RGB2HSV)
        for region in self._OPPONENT_STATUS_REGIONS:
            x, y, width, height = self._scaled_region(screen, region)
            roi = hsv[y : y + height, x : x + width]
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
        points = read_opponent_points(screen)
        self._points_attempts += 1
        if all(value is not None for value in points) or (
            self._points_attempts >= self._POINTS_MAX_ATTEMPTS
        ):
            self._points = points
        return points

    def _reset_points(self) -> None:
        """列表换了一批（刷新 / 打完回列表）⇒ 旧读数作废。"""
        self._points = None
        self._points_attempts = 0

    def rank_opponents(
        self, screen: np.ndarray, safe: Sequence[int]
    ) -> tuple[list[int], str]:
        """按「对手偏好」给可挑战的行排序，并给出**能写进日志的依据**。

        返回值第一项是排好序的行号（读不出积分的行被排除），第二项是依据文案。

        偏好只做**排序**，不做否决：
        - 三行都读得出 ⇒ 按积分高低排，取第一个；
        - 只读出一部分 ⇒ 在读得出的行里排（读不出的行本轮不参与）；
        - 一个都读不出 ⇒ 返回空列表，调用方退回原来的随机挑选，并在依据里说明。
          「读不出就退回随机」是有意的：偏好是择优，不是安全判据；
          「这一行能不能打」另有三态判据管着，缺一不可。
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

    def free_refresh_confirm(self, screen: np.ndarray) -> Optional[Match]:
        match = find_free_refresh_confirm(
            screen,
            self.templates.refresh_title,
            self.templates.refresh_free,
            self.templates.refresh_confirm,
            self._THRESHOLDS["refresh_confirm"],
        )
        if not self.templates.shared_only:
            return match
        if match is None:
            if self._refresh_popup_title(screen) is None or confirm_text_template(
                screen, self.templates.refresh_free, _FREE_REFRESH_OFFER_REGION,
                "免费", self._REFERENCE_SIZE,
            ) is None:
                return None
            match = confirm_text_template(
                screen, self.templates.refresh_confirm, _FREE_REFRESH_CONFIRM_REGION,
                "确认", self._REFERENCE_SIZE,
            )
        if match is None or not _enabled_green_confirm(screen, match.center):
            return None
        return match

    def _refresh_popup_title(self, screen: np.ndarray) -> Match | None:
        return confirm_text_template(
            screen, self.templates.refresh_title, _FREE_REFRESH_TITLE_REGION,
            "更新交战对手", self._REFERENCE_SIZE,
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

    def paid_refresh_confirm(self, screen: np.ndarray) -> Optional[Match]:
        """金币报价的「更新交战对手」确认；金额变化不影响判据。"""
        return find_gold_refresh_confirm(
            screen,
            self.templates.refresh_title,
            self.templates.refresh_free,
            self.templates.refresh_confirm,
            self._THRESHOLDS["refresh_confirm"],
            title_match=self._refresh_popup_title(screen),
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
        return self._visible(screen, self._STATE_TEMPLATE[state]) and not (
            state == ArenaState.LIST and self._shared_refresh_popup_visible(screen)
        )

    def action_source_visible(self, screen: np.ndarray, action: Action) -> bool:
        if action.name in ("select-skystone-offer", "purchase-skystone-ticket"):
            # 来源仍在 = 旗帜购买弹窗未关闭；此时不可重复执行不可逆的购买。
            return self._ticket_popup_visible(screen)
        if action.name == "purchase-friendship-ticket":
            # ⚠️ 来源仍在 = 购买事务未完成，不是「no_ticket + 报价 + 按钮」三者齐备。
            # 2026-11-26 二次验收：PC 真机帧 `ticket_purchase_popup_pc_live_20261101`
            # 上标题/取消/报价均 1.0，但 no_ticket=None —— 旧判据因此误判来源已退出，
            # `action_target_state` 把弹窗后的队伍页(battle_start=0.9379)当购买回执，
            # 下一轮再次发购买动作，12 帧内点 3 次。改用弹窗双锚点任一命中即挡：
            # 这里只用来自堵「不要重复提交」，方向安全；点「取消」仍走双锚点同时命中的
            # 严判据（见 _purchase_popup_visible），不会因放宽来源而误关别的弹窗。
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
    ) -> tuple[int, int]:
        anchor = self._locate(screen, "list_ready")
        if anchor is None:
            raise RuntimeError("选择对手时对手列表锚点丢失")
        offset = self._OPPONENT_OFFSETS[index]
        return (
            anchor.center[0] + offset[0],
            anchor.center[1] + offset[1],
        )

    def _refresh_point(self, screen: np.ndarray) -> tuple[int, int]:
        anchor = self._locate(screen, "list_ready")
        if anchor is None:
            raise RuntimeError("刷新对手时对手列表锚点丢失")
        return (
            anchor.center[0] + self._REFRESH_OFFSET[0],
            anchor.center[1] + self._REFRESH_OFFSET[1],
        )

    def _claimable_weekly_reward(self, screen: np.ndarray) -> Optional[tuple[int, int]]:
        """每周对战奖励是否可领；可领就返回**该点的点击坐标**。

        判据两维：标题命中（页面定位，三帧都是 1.0000）+ 红点在（唯一能证伪的维度）。
        ⚠️ 宝石图案本身不能当判据 —— 可领时是亮蓝、领完变暗，两态分数差得远；
        而 11-17 拿来顶替的 `(1/3)` 次数文字既是会变的内容、又把点击点带到宝石左侧
        74 像素的空白上（2026-11-18 真机原地点了 33 秒）。所以点击点改由标题锚点 +
        固定偏移给出，偏移见 ``_WEEKLY_REWARD_OFFSET``（标题中心 (115,701) → 宝石中心
        (319,709)，实测点下去 3.5 秒红点清零）。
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
        filtered_out = False
        note = ""
        if self.opponent_filter is not None and safe:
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
            if self.opponent_filter is not None:
                # 顺序已由过滤器定好（优先名单组 → 组内按积分），直接取第一行。
                self._selected_opponent = safe[0]
                why = note or "已按优先名单与积分偏好排序"
            else:
                ranked, why = self.rank_opponents(screen, safe)
                self._selected_opponent = (
                    ranked[0] if ranked else self.choose_opponent(safe)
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
        auto_score = "无" if auto_match is None else f"{auto_match.score:.4f}"
        # 布局（强证据）与图标（弱证据）的合并规则见 `resolve_auto_state` 的 docstring。
        # 本处原先与 tower / expedition 是同一份复制粘贴的旧写法，
        # 2026-10-09 一并收口成共享实现。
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
                ("confirm-vs", vs_confirm.center)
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
            pre_battle_business_visible=ticket_popup_visible,
            auto_evidence=auto_evidence,
        )

    def next_action(self, screen: np.ndarray) -> Action:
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
                    irreversible=True,
                )
            offer = self._locate(screen, "friendship_ticket_offer")
            purchase = self._locate(screen, "ticket_purchase_button")
            if offer is None or purchase is None:
                raise TicketExhausted(
                    "ticket popup did not match the selected "
                    "100 friendship points -> 5 flags offer"
                )
            return Action(
                name="purchase-friendship-ticket",
                point=purchase.center,
                source_state=self.state,
                target_states=(ArenaState.TEAM,),
                reason="资源=友情点 报价=100 获得旗帜=5 选择=左侧已确认 "
                f"报价匹配={offer.score:.3f} 购买按钮匹配={purchase.score:.3f}",
                irreversible=True,
            )

        if self.state == ArenaState.CONFIRMING:
            if self._visible(screen, "list_ready"):
                if self._cycle_pending:
                    self.completed_cycles += 1
                    self._cycle_pending = False
                self.state = ArenaState.LIST
                return self._list_action(screen)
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

        if self.state == ArenaState.TEAM:
            pre_battle = observe_pre_battle(
                self.templates.quick_battle,
                screen,
                normal_start=self._locate(screen, "battle_start"),
            )
            if (
                pre_battle.mode is PreBattleMode.QUICK
                and pre_battle.switch_point is not None
            ):
                return Action(
                    name="switch-to-normal-battle",
                    point=pre_battle.switch_point,
                    source_state=ArenaState.TEAM,
                    target_states=(ArenaState.TEAM, ArenaState.BATTLE),
                    starts_battle=False,
                    reason="快速战斗覆盖普通按钮，先切换到普通战斗，不产生开战授权",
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

        # 「交战对手」与「NPC对战」是同一页的两个页签，后面的选行 / 挑战 / 队伍选择 /
        # 结算完全一样（2026-11-16 实机逐帧核对：选中后两颗判据分数逐位相同）。
        # 所以这里只做一件事：**把页签对齐到用户选的那一个**，一轮只点一次。
        #   * 选玩家对战（默认）：停在 NPC 页就点回交战对手；该页签变灰点不动时
        #     画面仍是 NPC 页 ⇒ 直接按 NPC 页打，即改动前的兜底口径；
        #   * 选 NPC 对战：停在交战对手页就点「NPC对战」切过去。
        # 只在对手列表页对齐页签。队伍选择 / 对手详情页上「不在 NPC 页」恒成立，
        # 不加这层判断会在已经选完对手之后又去点右菜单，把正在走的转场点乱
        # （2026-11-21 实跑：选完对手进队伍选择后仍点「NPC对战」，转场超时）。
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
        return Action(
            name=name,
            point=match.center,
            source_state=self.state,
            target_states=target_states,
            reason=f"来源画面[{state_label(self.state)}]锚点已确认",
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
    """接力专用：把结果页 / 段位弹窗相关锚点的可见性算成布尔 flags。

    段位弹窗那两项用 `find_rank_promotion_confirm` 的整体结论一起置位 ——
    这条判据带 HSV 颜色过滤，不是两个独立模板命中的简单与。
    """
    promotion = _rank_promotion_visible(machine, screen)
    return {
        "confirm": machine._locate(screen, "confirm") is not None,
        "result_rating": machine._locate(screen, "result_rating") is not None,
        "result_victory": machine._locate(screen, "result_victory") is not None,
        "result_defeat": machine._locate(screen, "result_defeat") is not None,
        "rank_promotion_arrow": promotion,
        "rank_confirm": promotion,
    }


def detect_resume_state(
    machine: "ArenaStateMachine",
    screen: np.ndarray,
) -> Optional[tuple[ArenaState, str]]:
    """判断启动前用户把游戏停在了竞技场的哪一步，用于「接着往下跑」。

    返回 `(状态, 中文页面名)`；识别不到返回 None，调用方回退到原来的
    「回大厅 → 按路线导航」（失败关闭，行为与加这个功能之前一致）。

    竞技场一环共六步（列表 → 详情 → 队伍 → 战斗 → 结果 → 确认中），这里认其中五步，
    顺序即优先级：对手详情 → 队伍选择（准备战斗）→ 对手列表 → 战斗结果 → 结果确认中。
    剩下的「战斗中」不在这个函数里认，由 `detect_resume_point` 用
    `battle_scene_visible` 兜住（见下）。

    **故意不认的两种画面**（认错的代价大于收益）：
    - **局内**：实测 4 张局内实时帧只有 1 张能靠 `auto_off` 认出 battle
      （技能动画 `battle_skill_animation_live_20260825`、角色阵亡
      `battle_auto_dead_*_live_20260814`、卡住 `battle_manual_stuck_live_20260814` 三张都认不出）。
      而认错的代价是在战斗里按 Back 回大厅 —— 正是「已承诺战斗」要禁止的事。
      局内交给 `detect_resume_point` 用 `battle_scene_visible` 兜住，不走这里。
    - **买票弹窗压住的队伍页**：`battle_start` 仍然可见（实测 0.9996），会被误判成 team，
      接力过去就直接点到弹窗上，故用 `no_ticket` 显式排除。

    后两步（结果页 / 段位弹窗）**与前三页锚点互斥**，所以追加在循环后面不会互相遮蔽：
    实测结果页上 list_ready=0.2722、challenge=0.2624、battle_start=0.2302（阈值 0.88/0.90），
    段位弹窗上 list_ready=0.6425、challenge=0.6857（同样在阈值下）。
    这两步之间也互斥：结果页 confirm=1.0000 而晋级箭头完全不可见，
    段位弹窗上箭头=0.9993 而 confirm=0.1484。顺序按流程先后排（结果页在前）。
    """
    if machine.templates.shared_only and machine._ticket_popup_visible(screen):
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
    """竞技场开局接力：认出用户停在竞技场一环里的哪一页。

    ``observed_page`` 传导航器的页面名（``Epic7Navigator.observe().name``）。
    竞技场状态机只认对战那几步，**模式选择页只有导航器认得出来**，所以要多带一个信息。

    优先级 = 「还没做任何不可逆动作」在前、「已经在打」在后：
    模式选择 → 对手详情 → 准备战斗 → 对手列表 → 战斗结果 → 结果确认中 → 战斗中。

    **战斗结果 / 结果确认中这两页曾经不可接力，2026-09-16 补齐**：

    - **战斗结果**卡在「没有排他证据」：识别它的 ``confirm`` 锚点是**和远征结果页共用**的
      （实测远征 ``result.png`` 也拿 0.9448，高过 0.90 阈值）。现在加了两个竞技场专有内容
      锚点（``result_rating``=「积分」面板标题，胜负都在；``result_victory``=「VICTORY」横幅），
      在 ``arena.result_arena`` 页里与 ``confirm`` 组成合取判据。
    - **结果确认中**其实是段位提升弹窗，`find_rank_promotion_confirm` 早就认得出
      （双锚点实测 0.9993 / 1.0000），此前只是没接进接力链。

    **局内**用 ``battle_scene_visible`` 认（实测 197 张夹具命中 20 张：19 张是真局内，
    含主线/远征/重复刷图；1 张误报 ``epic7_repeat/replay.png`` —— 战后结算页走兜底分支被判成
    局内。重复刷图已用「重开页先于局内」的判据顺序自行解决，见 `repeat.py`）。注意这个判据分不出
    「这是哪条路线的战斗」—— 停在别的路线战斗里启动竞技场，也会先把这一局监督完
    **再原地接着往下走**（2026-09-26 之前是「监督完再回大厅重新导航」，那条恢复通道
    已随用户「回家就是结束」的拍板整段删除）；这比老流程好：老流程在局内会一直卡在
    「未知画面等待唤醒」直到返回大厅预算耗尽，然后退出码 1。
    """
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


class ArenaRunner(TransactionalRunnerBase):
    """竞技场 Runner。

    ⚠️ 2026-09-26 起它是 ``TransactionalRunnerBase`` 的子类，但**保留自己的
    ``run()``** —— 这是评估后的取舍，不是漏改：

    与远征共享的是**机制**（转场的两帧验收 + 四次重试、失败诊断证据包、
    战斗看护移交、收尾回首页骨架、逐帧存图）。**循环策略不共享**，因为两边
    真的不一样，硬合要把基类变成一张十几个开关的配置表：
    竞技场有「开局接手一局已经在打的战斗」「每轮重置未知画面唤醒器」
    「两个动作走自家验收（开始战斗直接交看护 / 刷新对手等含安全对手的列表）」
    「买票前拦停 + 买完记账」「干跑是真点一下」「票耗尽自成一类异常」这些做法，
    远征一条都没有；反过来远征「每一步都判状态超时」的兜底竞技场也没有。
    ⇒ 在这里，「抽公共基类」的含义是**只抽掉逐字相同的部分**。
    """

    _MODE_LABEL = "竞技场"

    _TIMEOUT_SECONDS = {
        ArenaState.LIST: 40,
        ArenaState.SELECTED: 40,
        ArenaState.TEAM: 60,
        ArenaState.BATTLE: 60,
        ArenaState.RESULT: 120,
        ArenaState.CONFIRMING: 45,
    }

    # Wait this long after a click before polling, to skip the post-click animation
    # frame where the next screen has not rendered yet.
    _SETTLE_SECONDS = 1.5

    # 刷新一批的实测耗时（点刷新 → 确认框 → 新一批翻牌落定 → 判定）。
    # 2026-12-07 23:02 实跑六批各 16 秒（等落定要多两帧，比改前 10 秒/批贵），
    # 这里取 1.25 倍余量留慢帧。⚠️ 旧值 15 秒配 6 批只有 95 秒窗口、实跑用了
    # 96 秒，是侥幸没撞线 —— 别再往下调。
    _REFRESH_BATCH_SECONDS = 20.0
    # 进第一批之前的余量：点击生效 + 首帧取图 + 名单首次识别。
    _REFRESH_LEAD_SECONDS = 5.0
    # 免费模式最多两批：首批免费，第二批冷却未好会弹金币框，那时就收工。
    # 现场截图「剩余时间：7 分」⇒ 一次运行内等不到第二次免费，不需要按次计。
    _FREE_REFRESH_BATCHES = 2

    # 战斗看护的落点，基类 ``_run_committed_battle`` 读这两个。
    _BATTLE_STATE = ArenaState.BATTLE
    _RESULT_STATE = ArenaState.RESULT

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
        # 当前正在执行的动作：``_retry_block_reason`` 靠它识别不可逆购买。
        # 由主循环在 ``_execute_transition`` 前设置，基类不会自己传 action 进来。
        self._current_action: Any = None
        # 可选项：同一份值交给 Runner 与状态机（动作由状态机生成，上限在这里守）。
        # 默认值与 route_options 的声明一致，未开启时所有分支都与改动前相同。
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
        self.machine.gold_refresh_count = 0
        self.machine.skystone_purchase_count = 0
        # 本进程的战绩：胜 / 负 / 认不出。「认不出」单列，不并入负（见 ArenaOutcome）。
        self.outcome_tally = {outcome: 0 for outcome in ArenaOutcome}
        # 名单筛选：两份都空就不挂筛选器，行为与改动前逐字相同。
        self.hero_blacklist = tuple(hero_blacklist or ())
        self.hero_whitelist = tuple(hero_whitelist or ())
        self.hero_list_conflict = hero_list_conflict
        self._hero_filter_empty_streak = 0
        self._hero_matcher = None
        if self.hero_blacklist or self.hero_whitelist:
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
            """把可挑战的行按「优先名单组 → 普通组」排序，组内再按积分偏好。

            ⚠️ **优先名单是偏好，不是门槛**（用户 2026-11-15 纠正）：没有命中优先名单
            的行不是出局，只是排到后面。真正出局的是命中避战名单的行，以及两份名单
            都命中且按避战处理的那些（不比命中数量，见 ``judge_row``）。

            返回的是**有序列表**，行数可能少于入参（被否掉的那些）。
            """
            # 玩家偏好只应用于玩家对战；显式 NPC、自动切换后的 NPC 页和切回玩家
            # 失败的那轮都按原顺序挑人，不把英雄名单套到 NPC 固定阵容上。
            if not self.machine._player_preferences_active(screen):
                return list(safe)
            last = cache["screen"]
            if last is not None and np.array_equal(screen, last):
                return cache["kept"]  # type: ignore[return-value]
            teams = matcher.identify_screen(screen)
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
        """不记：竞技场在自己的主循环里已经每轮记过「轮次/页面/动作候选/依据」。"""
        del action

    def _log_transition_failed(
        self, action: Action, attempts: int, diagnostic: Any
    ) -> None:
        self.runtime.log(
            f"模式=竞技场 状态=转场失败 动作={action.name} "
            f"从={state_label(action.source_state)} "
            f"到={'/'.join(state_label(target) for target in action.target_states)} "
            f"尝试={attempts}/4 诊断={diagnostic}"
        )

    def _retry_block_reason(
        self, screen: np.ndarray, frozen: bool
    ) -> Optional[str]:
        """不可逆购买只提交一次：来源仍在时等待，绝不重发同一坐标。

        基类默认对「来源仍在」补点到 4 次；购票按钮一旦真的扣费，补点可能重复扣。
        这里用 ``action.irreversible`` 拦住补点（只有竞技场购票两处带这个标记），
        其余动作沿用基类口径。返回非 None ⇒ 基类记「不重试」原因并只等。
        """
        action = self._current_action
        if action is not None and getattr(action, "irreversible", False):
            return "不可逆动作已提交一次，回执未明前禁止重发同一坐标"
        return super()._retry_block_reason(screen, frozen)

    def _transition_failure_message(
        self, action: Action, attempts: int, diagnostic: Any
    ) -> Optional[str]:
        if action.name in _PURCHASE_ACTIONS:
            # 弹窗没关只是「回执未明」，不是「游戏明确拒绝」—— 没有拒绝证据就不能
            # 按资源耗尽收尾，更不能点取消抹掉现场。抛专用异常穿透主循环，停下对账。
            # 该异常在主循环里单独捕获后直接 raise，不会被当成「页面超时」继续下一轮。
            pending = PurchaseReceiptUnclear(
                f"购买 {action.name} 已提交一次，但游戏回执未明（弹窗未关闭）；"
                f"未拿到明确拒绝证据，禁止重发或点取消，请对账实际扣费。"
                f"诊断={diagnostic}"
            )
            preserve_terminal_error(
                pending, self.runtime.log,
                f"模式=竞技场 动作={action.name} 结果=购买已提交一次 回执=未明 "
                f"处理=停下对账 现场保留 诊断={diagnostic}",
            )
            raise pending
        del attempts
        return (
            f"点击 {action.name} 后画面未稳定进入"
            f"[{'/'.join(state_label(target) for target in action.target_states)}]；"
            f"已保存诊断 {diagnostic}"
        )

    def _dismiss_purchase_popup(self) -> bool:
        """票耗尽时人停在「购买旗帜」弹窗里 —— 先点「取消」退回对手列表。

        **为什么要这一步**（2026-09-25 定，见 docs/maintenance/route_finish_points.md 注①）：
        路线终点必须落在**非浮层页**上，回家流程才能安全起手（浮层里右上角那颗蓝色
        四格是灰的、点不动，但模板匹配照样认得，回家流程会去点它）。
        实机日志证明票耗尽时画面正是这颗弹窗（现场帧
        ``runtime_diagnostics/epic7_arena/20260925_081722_997139_ticket_exhausted.png``）。

        **判据是双锚点**（``purchase_title`` + ``purchase_cancel``）：
        单靠「取消」两个字会串门 —— 实测迷宫的「购买确认」「放弃确认」都能命中
        （0.9757 / 0.9758），它们**不该**被这里点掉。

        返回 True 表示「确实关掉了」（弹窗在、点了、画面已离开弹窗）；
        False 表示「本来就没弹窗」或「认不出 / 点了没反应」。
        普通失败交给上层记日志；已确认全局弹窗但无关闭点时停止收尾，保留现场。
        """
        try:
            screen = self.runtime.capture()
        except (ManualStop, SharedNoticeCloseUnconfirmed):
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
        self.runtime.click(cancel.center, "dismiss-purchase")
        # 等画面真的离开弹窗（最多 5 秒）：关掉了才算终点已下移。
        # 关不掉也不硬来 —— 返回 False，让上层照旧收尾并把这个事实记进日志。
        for _ in range(10):
            self.sleep(self.poll_seconds)
            try:
                screen = self.runtime.capture()
            except (ManualStop, SharedNoticeCloseUnconfirmed):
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
                self.runtime.log("模式=竞技场 收尾=购买弹窗已关闭 状态=人已退回对手列表")
                return True
        self.runtime.log(
            "模式=竞技场 收尾=购买弹窗未关闭 处理=照旧收尾（终点可能仍在浮层里）"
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
        return _confirmed_purchase_cancel(screen, templates)

    def _close_out(self) -> None:
        """收尾回首页 —— 比基类多一步前置动作（关购买弹窗），其余交给基类。

        ⚠️ 与基类的关系（2026-09-26）：正文（读哪个钩子、什么时候调、失败怎么办）
        **全在** ``TransactionalRunnerBase._close_out`` 里，这里只加前置动作、
        不重写一遍 —— 重写就会有两份，迟早各改各的。
        
        ⚠️ 两类退出**刻意不接**：``ManualStop``（用户喊停）与异常（跑到一半挂了，
        硬按 Back 有丢局风险）—— 两者都在 ``run()`` 里直接 raise，走不到这里。

        ⚠️ **接力开局照样收尾**：人停在半路被接力接管、补完这一局之后，本进程的
        任务已经做完了，按用户 2026-09-25 的诉求就该回首页（后面要串下一个任务）。
        「接力只补一局、不擅自回家」听起来更保守，但那样接力启动会留下**唯一一个
        做完不回首页**的口子，串任务时正好卡在那儿。

        ⚠️ **先把「购买旗帜」弹窗关掉**（``_dismiss_purchase_popup``）：
        票耗尽那条路是停在弹窗里的，不关掉的话终点就落在浮层上，回家流程会撞灰按钮。
        放在这里而不是各个调用点，是为了让**所有**收尾出口都统一经过这一步。
        """
        self._dismiss_purchase_popup()
        super()._close_out()

    def _after_result_state(self, *, cycle: int) -> None:
        """战斗打到结算页、状态已拨到 ``_RESULT_STATE`` 之后 ⇒ 记下这一局的胜负。

        基类 ``_run_committed_battle`` 正常打完时调这里（竞技场口径的落点）。
        """
        self._record_outcome(cycle=cycle)

    def _record_outcome(self, *, cycle: int) -> None:
        """结算页刚确认，就地记下这一局的胜负。

        **每局恰好走一次**：调用点只有 ``_after_result_state``（由基类
        ``_run_committed_battle`` 在正常打到结算页时调，每局一次），
        不像 ``next_action`` 那样每帧都会被问、也不会被 ``preview`` 的空跑回滚。

        判定复用 ``machine.observe_outcome``（与接力同源）。认不出照样入账，进 ``未知``
        那一格，绝不硬塞给「负」—— 战绩要能反映「我不知道」，而不是给个好看的数字。
        """
        screen = self.runtime.capture()
        result = self.machine.observe_outcome(screen)
        # 结算页刚确认的那一拍，VICTORY / DEFEAT 横幅可能还在淡入 —— 两个都认不出时
        # 再看两帧（间隔半秒），别把「还没画完」记成「不知道」。三次都认不出才是真认不出。
        for _ in range(2):
            if result is not ArenaOutcome.UNKNOWN:
                break
            self.sleep(0.5)
            screen = self.runtime.capture()
            result = self.machine.observe_outcome(screen)
        self.outcome_tally[result] += 1
        self.runtime.log(f"模式=竞技场 轮次={cycle} 战绩={OUTCOME_LABELS[result]}")
        if result is ArenaOutcome.UNKNOWN:
            self._save_unknown_outcome(cycle=cycle, screen=screen)

    def _save_unknown_outcome(self, *, cycle: int, screen) -> None:
        """认不出胜负时留证：三个锚点的真实分数 + 当帧（用户 2026-11-16 追问「未知」）。

        以前只记一个「未知」就过去了，事后谁也说不清它当时看到的到底是什么画面。
        现在把分数写进日志、把整帧存成诊断，下一次遇到能直接定性（横幅没淡入 /
        结算页换了皮 / 根本不是结算页）。
        """

        scores = self.machine.outcome_scores(screen)
        detail = " ".join(f"{name}={value:.4f}" for name, value in scores.items())
        self.runtime.log(f"模式=竞技场 轮次={cycle} 战绩认不出 锚点分数 {detail}")
        try:
            self.runtime.save_diagnostic(f"outcome_unknown_round{cycle}", screen)
        except RuntimeError:
            # 没配诊断目录（单测 / 干跑）就不留证 —— 这条不是业务，不许反过来带崩记账。
            pass

    def outcome_summary(self) -> str:
        """给通知与控制台用的一行战绩：``玩家对战 · 胜 2 / 负 1``。

        用户 2026-11-16 要求结算时说明打的是玩家还是 NPC：竞技场两个页签的对手
        来源完全不同（结算日「交战对手」会变灰，那几场只能打 NPC）。不知道就
        **不写**这一段（局内接力进来的那一局不知道是从哪个页签开的），不猜。
        """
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

    # ``_save_failure_diagnostic`` 不再自己实现：基类那份是**本族口径**（收 label、
    # 自己落盘、没配诊断目录就返回 ``"not-configured"``）。刻意没有像
    # ``ModeRunnerBase`` 那一支那样改成「收已存好的路径」—— 两条路线都只需要一个
    # 入口，多一种签名就多一个能把路径当标签用错的口子（2026-09-26 抽取时定的）。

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
        while max_cycles is None or self.machine.completed_cycles < max_cycles:
            state_before = self.machine.state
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
            except PurchaseReceiptUnclear:
                # 购买已提交、回执未明：这是要人工对账的现场，绝不当成「页面超时」
                # 继续下一轮（那会再次生成购票动作、重复提交）。直接穿透，保留弹窗。
                raise
            except SharedNoticeCloseUnconfirmed:
                # 前景尚未安全关闭，停止输入并让编排保留现场。
                raise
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
                    # 认不出这一页、等到超时 ⇒ **结束这一轮**（回家由 main 收尾）。
                    # ⚠️ 2026-09-26：以前这里是「回大厅重新导航、然后接着跑」，
                    # 用户拍板「回家就是结束，不可能再回来」。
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
                self.runtime.click(action.point, action.name)
                try:
                    safe = self._wait_until_safe_list(action)
                except ResourceExhausted as error:
                    # ⚠️ 空态必须在这里收口。NoEligibleOpponent / FreeRefreshCooling
                    # 是 ResourceExhausted 的子类，也就是 RuntimeError 的孙类；放任
                    # 它冒到 main._run_route 会掉进 ``except BaseException`` ⇒ 记失败、
                    # 按「异常收尾」回大厅、退出码 1。2026-12-07 17:28:43 的日志就是
                    # 这样把「今天名单条件下没对手」写成了
                    # ``原异常类型=NoEligibleOpponent`` 的失败。
                    # 基类主循环（runner_base.ModeRunnerBase.run）早就把这一类收成
                    # 正常收工；竞技场自带 run()，必须自己收一次。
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
            self._execute_transition(action)
            if (
                action.name == "switch-to-normal-battle"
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

    # ``_execute_transition`` 与 ``_save_frame`` 不再自己实现 —— 基类那两份就是本族
    # 口径（目标页连续两帧才 commit、源页还在最多重试 4 次、失败诊断落盘、逐帧存图）。
    # 竞技场的差异全部通过钩子注入，注入点见本类上半部分的「基类钩子」一节。
    # 删除前逐条对过：重构后竞技场在转场这一段的行为与 2026-09-26 之前**逐字一致**
    # （含日志文案），只有两处刻意保留的小差异，理由都写在钩子那边。

    def _wait_until_weekly_reward_claimed(self, action: Action) -> bool:
        """等待「每周对战奖励」红点消失（同页状态变化，不是转场）。

        判据只用红点：宝石本体领取后仍以 0.9137 命中，次数文字 `(1/3)→(2/3)`
        也是会变的内容，都不许当固定模板。这里要求「仍在列表页 + 红点像素低于阈值」
        连续两帧成立，避免领取动画中间那一帧误判成功。

        ⚠️ 红点为 0 还可能是**画面被压暗**（2026-11-18 断网遮罩误判未领取为已领）：
        整屏遮罩把红点 HSV 的 V 压到阈值下，红点与「已领完」字面同值，而列表页
        `TM_CCOEFF_NORMED` 对均匀压暗不敏感照样成立。因此加一项页内参考 —— 同一行
        「每周对战奖励」标题的白字像素：正常列表 131/161px，压暗与断网遮罩都是 0px。
        红点读 0 但标题白字不在 ⇒ 判「画面被遮挡」，只等不记已领，不重试点击；
        遮罩由全局守卫清障，清掉后重看红点。不动红点阈值，也不依赖守卫认得出遮罩。

        点击后不重试：这是即时领取，没有确认弹窗；连点第二下可能落到奖励图标
        淡出后的空白区域。超时就保存诊断并安全停止，由人工看帧修判据。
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
            dot = weekly_reward_dot_pixels(screen)
            title_bright = weekly_reward_title_bright_pixels(screen)
            # 标题白字是「画面没被压暗」的正向证据；缺了它，红点 0 无法证伪遮罩。
            page_readable = (
                title_bright >= WEEKLY_REWARD_TITLE_MIN_BRIGHT_PIXELS
            )
            # 局部遮罩（红点被压暗但标题仍在）靠断网文案排除：真机帧 0.9992，
            # 正常列表 / 可领 / 已领帧全部 None（全库 218 张扫描见 global_popups）。
            network_match = (
                find_network_retry(screen, self.machine.templates.network_templates)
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
        """刷新等待器的总窗口：按**批数**推导，不写固定总时限。

        ⚠️ 别再改成 ``min(180, _TIMEOUT_SECONDS[LIST])`` 那种写法：那个 40 秒是
        「列表页认不出」的超时，语义不同（改了会连带把认不出等待从 40 秒拉到
        95 秒）；而「刷新还要再刷几批」是业务量，只能由批数决定。2026-12-07
        22:15:37 那次报错就是窗口只装下 4 批、第 5 批还没开始就到点收手。
        """
        batches = (
            1 + self.max_gold_refreshes
            if self.refresh_mode == "gold"
            else self._FREE_REFRESH_BATCHES
        )
        return self._REFRESH_LEAD_SECONDS + batches * self._REFRESH_BATCH_SECONDS

    def _wait_until_safe_list(self, action: Action | None = None) -> bool:
        """等「含安全对手的对手列表」，批次用尽按业务空态抛出。

        ## 为什么要等画面落定之后再判，而不是每帧都判

        刷新一批的过程是「点刷新 → 金币/免费确认 → 新一批三行对手翻牌落定」。
        翻牌过程中的帧里英雄立绘还没画完，而 ``judge_row`` 的口径是「认不出的
        头像不计入任何一边」⇒ 少认出一个避战英雄，这一行就从「出局」变成
        「普通组」，**名单判据被静默放宽**。2026-12-07 22:15:01、22:15:33 两次
        都是刷新后三秒内的动画帧读出一行「可用」，下一帧又全否。

        所以这里只认画面已经落定的帧（连续两帧没有可辨认的变化），并且
        **每一批只下一个结论**：安全 / 不合格 / 业务空态。这样「安全」与「不合格」
        天然互斥，不会出现同一帧既给成功计数加一、又给失败计数加一。

        `docs/TRANSITION_CONTRACTS.md`「点击后的观测决策」要求「来源已离开、
        目标未稳定 ⇒ 只等待」，落地形态就是下面的 ``settled`` 门槛。

        ## 时间预算按批数推导

        窗口必须装得下「批数 × 单批耗时」。2026-12-07 22:15:37 那次报错就是
        窗口写死 40 秒、只装下 4 批（第 5 批还没开始就到点收手），而现场帧是
        一张完全正常的对手列表。见 ``_REFRESH_BATCH_SECONDS``。
        """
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
        refresh_confirm_clicks = 0
        refresh_attempts = 1 if action is not None else 0
        # 总批次 = 免费首批 + 用户设的金币次数（金币模式）。免费模式不限批次：
        # 免费是冷却制，冷却没好时会弹金币确认框，那时按业务空态收工，绝不花金币。
        max_refresh_attempts = (
            1 + self.max_gold_refreshes if self.refresh_mode == "gold" else None
        )
        while self.now() - started < absolute:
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
                self.sleep(self.poll_seconds)
                continue
            # 前景确认窗否决底层列表：遮罩会压暗红色状态像素，不能把
            # 被遮住的对手行当作可用列表。标题阻断由 is_in_state 共享执行；
            # 有合法报价的确认点也独立阻断，不能替代点击授权。
            refresh_confirm = self.machine.free_refresh_confirm(screen)
            using_paid = False
            if refresh_confirm is None:
                paid_confirm = self.machine.paid_refresh_confirm(screen)
                if paid_confirm is not None:
                    refresh_confirm = paid_confirm
                    using_paid = True
            if refresh_confirm is not None:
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
                        f"金币刷新={self.machine.gold_refresh_count}/"
                        f"{self.max_gold_refreshes} 原因=次数已用尽仍无安全对手"
                    )
                    raise NoEligibleOpponent(
                        f"金币刷新次数已用尽（{self.machine.gold_refresh_count}/"
                        f"{self.max_gold_refreshes}），仍无安全对手"
                    )
                if refresh_confirm_clicks >= 4:
                    # 同一批点四帧框还在：不是「没对手」，是点击没落到按钮上。
                    # 这条路留给故障，不当成业务空态。
                    self.runtime.log(
                        "模式=竞技场 页面=刷新确认 动作=安全停止 "
                        f"连点={refresh_confirm_clicks}/4 原因=确认框点不掉"
                    )
                    return False
                if using_paid:
                    self.machine.gold_refresh_count += 1
                refresh_confirm_clicks += 1
                self.runtime.log(
                    f"模式=竞技场 页面={'金币' if using_paid else '免费'}刷新确认 "
                    f"动作=confirm-free-refresh 尝试={refresh_confirm_clicks}/4 "
                    f"金币刷新={self.machine.gold_refresh_count}/{self.max_gold_refreshes} "
                    f"置信度={refresh_confirm.score:.3f}"
                )
                self.runtime.click(
                    refresh_confirm.center,
                    "confirm-free-refresh",
                )
                settled.reset()
                await_change = True
                self.sleep(self._SETTLE_SECONDS)
                continue
            if await_change:
                # 点完还没看到画面变过：这一帧仍是上一批的列表，不判。
                self.sleep(self.poll_seconds)
                continue
            if not self.machine.is_in_state(screen, ArenaState.LIST):
                # 落定了但不是对手列表（转场中间页、未知页）：不判，继续等。
                # 卡死由上面「画面持续无变化」的看门狗兜住。
                self.sleep(self.poll_seconds)
                continue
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
                    f"金币刷新={self.machine.gold_refresh_count}/"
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
                # 金币已经花满：不再点最后一次去「试探是不是免费」（用户 2026-12-07
                # 拍板）。免费冷却是分钟量级，试探收益约等于零，代价是在金币框上收工。
                self.runtime.log(
                    "模式=竞技场 页面=对手列表 动作=安全停止 "
                    f"金币刷新={self.machine.gold_refresh_count}/"
                    f"{self.max_gold_refreshes} 原因=次数已花满仍无安全对手"
                )
                raise NoEligibleOpponent(
                    f"金币刷新已花满（{self.machine.gold_refresh_count}/"
                    f"{self.max_gold_refreshes}），仍无安全对手"
                )
            # 每开启一批新对手，确认框连点计数清零：4 次保护是「同一批别空点
            # 4 次」，不是「整轮最多点 4 次」。
            refresh_confirm_clicks = 0
            refresh_attempts += 1
            self.runtime.log(
                "模式=竞技场 转场重试 动作=refresh-opponents "
                f"来源=新一批对手仍无安全选项 尝试={refresh_attempts}/"
                f"{max_refresh_attempts or '不限'} 坐标={action.point}"
            )
            self.runtime.click(action.point, action.name)
            settled.reset()
            await_change = True
            self.sleep(self._SETTLE_SECONDS)
            continue
            self.sleep(self.poll_seconds)
        return False
