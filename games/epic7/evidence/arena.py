"""Arena visual evidence profile.

This module is intentionally limited to assets, regions and page evidence. Arena
business decisions remain in ``games.epic7.arena``.
"""

from pathlib import Path
from typing import Mapping

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry

from auto_game_unified.core.visual_evidence import VisualKind
from .common import (
    AtomEvidence,
    AtomObservation,
    EvidenceProfile,
    EvidenceState,
    PageEvidence,
)
from .pre_battle import (
    QUICK_BUTTON_THRESHOLD,
    QUICK_SWITCH_THRESHOLD,
    REGION as PRE_BATTLE_REGION,
    classify_pre_battle_evidence,
    PreBattleEvidenceState,
)


REFERENCE_SIZE = (1982, 1132)
RANK_PROMOTION_ARROW_REGION = (850, 760, 280, 170)
RANK_PROMOTION_CONFIRM_REGION = (700, 930, 520, 202)
FREE_REFRESH_TITLE_REGION = (700, 300, 550, 160)
FREE_REFRESH_OFFER_REGION = (850, 700, 350, 180)
FREE_REFRESH_CONFIRM_REGION = (1050, 700, 400, 180)

# 通用结算确认条不排他（竞技场 1.0000、远征 0.9448），须联合竞技场内容锚点。
# 积分标题在基准夹具可用，但五张实机结果帧原样仅 0.3815~0.3899（阈 0.80）。
# 胜负横幅共享搜索区；任一内容锚点过阈是当前页面组合的一部分。
# 标定（runtime_logs/_arena_defeat_probe.txt）：胜局 0.8761~0.8816，227 张非结果
# 夹具最高 0.2724；败局 0.9871~1.0000，胜局反例 0.1090~0.1129，
# 全库反例最高 0.3828（远征结算）。两横幅门槛均为 0.80。
# 固定回归帧：tests/fixtures/epic7_arena/result.png、result_defeat_live_20260925.png；
# 轮换诊断目录不是回归依赖。
ARENA_RESULT_RATING_REGION = (922, 657, 73, 41)
ARENA_RESULT_BANNER_REGION = (683, 378, 558, 83)
ARENA_RESULT_VICTORY_REGION = ARENA_RESULT_BANNER_REGION
ARENA_RESULT_DEFEAT_REGION = ARENA_RESULT_BANNER_REGION

# 快速战斗的页面判据：
#   * 等待页使用上边框和火焰的组合判据，不登记模板。
#     背景是压暗的对手列表，因此必须先于 LIST 判断。
#   * 结算页：绿色「确认」键区域在粒子/稳定/胜/负四种帧上逐像素一致 ⇒ 页面判据，
#     胜/负横幅只做战绩；棕色「战斗结果」键永不点击。
#   * 次数用尽购买弹窗：标题专有（全库反例 ≤0.3067）；「取消」是通用文字
#     （宠物领养/商店刷新/迷宫都能 1.0000）⇒ 必须与标题组成双锚点。
ARENA_QUICK_RESULT_CONFIRM_REGION = (900, 930, 450, 160)
ARENA_QUICK_RESULT_VICTORY_REGION = (500, 180, 960, 240)
ARENA_QUICK_RESULT_DEFEAT_REGION = (700, 220, 520, 170)
ARENA_QUICK_COUNT_TITLE_REGION = (700, 230, 520, 110)
ARENA_QUICK_COUNT_CANCEL_REGION = (500, 740, 450, 150)
# 右侧闪电入口与「+」角标共用同一搜索区。正常队伍页（次数可用）暗闪电 1.0000、
# 带「+」0.7149；次数用尽页正好反过来（0.7236 / 1.0000）⇒ 阈值 0.90 双向可分。
ARENA_QUICK_SWITCH_REGION = (1330, 960, 200, 150)

# 等待页内是持续动画，不以物体形状定位；以下两项必须同时成立：
#   A 上边框：一条亮线（实测只有 ~185 灰度，不是纯白），所在行覆盖率 >= 0.90，
#     且亮线上下 8~26 像素必须是暗的（<40）——这是「黑色过场框的亮边」，大厅、
#     剧情、商店等画面虽然也有亮行，但上下邻域是亮的（>=75），据此排除。
#   B 火焰：框中下部橙黄占比 >= 0.35（两帧正例 0.66/0.75，全库反例 <= 0.03）。
# 单用火焰不行：全库 557 张帧扫描里，大厅/剧情观看/教学跳过等画面底部也有
# 0.38~0.45 的橙黄面积，单判据会在这些页面上误判成等待页。
# 跨端依据：两端画布同为 1982×1132 补边口径；PC 渲染的 UI 可能整体偏大 1%~3%、
# 并带重采样模糊，故横带取 170 像素高（±3% 位移约 ±10 像素）、亮线门槛取 100。
# 跨端标定（离线缩放 0.97~1.03、模糊 σ≤2）：正例三项为
# 覆盖率 >= 0.97 / 邻域 <= 18 / 火焰 >= 0.66；全库仅两张等待页原图通过。
ARENA_QUICK_WAIT_EDGE_BAND = (190, 150, 1545, 170)  # x, y, w, h
ARENA_QUICK_WAIT_EDGE_BRIGHT = 100
ARENA_QUICK_WAIT_EDGE_MIN_COVERAGE = 0.90
ARENA_QUICK_WAIT_EDGE_SURROUND_MAX = 40
ARENA_QUICK_WAIT_EDGE_SURROUND_GAP = 8
ARENA_QUICK_WAIT_EDGE_SURROUND_SPAN = 26
ARENA_QUICK_WAIT_FIRE_BOX = (250, 780, 1400, 175)  # x, y, w, h
ARENA_QUICK_WAIT_FIRE_MIN_RATIO = 0.35
ARENA_QUICK_WAIT_FIRE_HSV = ((5, 120, 120), (35, 255, 255))

# 「每周」短文字的共享识别区；回执亮度仍读取完整标题区域。
WEEKLY_REWARD_TITLE_REGION = (22, 670, 95, 60)
WEEKLY_REWARD_READABLE_REGION = (10, 670, 220, 60)

REGIONS = {
    "list_ready": (700, 900, 520, 250),
    "challenge": (700, 930, 520, 202),
    "battle_start": (900, 930, 550, 202),
    "auto_off": (1550, 0, 300, 220),
    "confirm": (1500, 930, 420, 202),
    "no_ticket": (700, 150, 700, 300),
    "friendship_ticket_offer": (540, 470, 440, 230),
    "ticket_purchase_button": (900, 760, 500, 260),
    # 「购买旗帜」弹窗的**双锚点**：票耗尽时路线要先把这颗弹窗关掉再回家
    # （终点必须在非浮层页上，口径见 docs/maintenance/route_finish_points.md）。
    #
    # ⚠️ 为什么非要两个锚点：单靠「取消」两个字**会串门** —— 实测
    # 迷宫「购买确认」0.9757 / 迷宫「放弃确认」0.9758 都会命中（「取消」是通用文字）。
    # 加上标题后，那两张分别掉到 0.8044 / 0.4981，**只有票耗尽这张双过线**。
    "purchase_title": (830, 255, 350, 90),
    "purchase_cancel": (695, 845, 215, 100),
    "rank_promotion_arrow": RANK_PROMOTION_ARROW_REGION,
    "rank_confirm": RANK_PROMOTION_CONFIRM_REGION,
    "refresh_title": FREE_REFRESH_TITLE_REGION,
    "refresh_free": FREE_REFRESH_OFFER_REGION,
    "refresh_confirm": FREE_REFRESH_CONFIRM_REGION,
    "quick_battle_button": PRE_BATTLE_REGION,
    "quick_battle_switch": PRE_BATTLE_REGION,
    "result_rating": ARENA_RESULT_RATING_REGION,
    "result_victory": ARENA_RESULT_VICTORY_REGION,
    "result_defeat": ARENA_RESULT_DEFEAT_REGION,
    # 每周对战奖励：左侧「配置防御队」上方的「每周对战奖励」标题。
    # 宝石会随可领状态变色，次数文字也会变化，且二者并非标题点击位。
    # 所以只有标题做页面定位，能不能领全靠红点像素（evidence 里 WEEKLY_REWARD_DOT_*）。
    "weekly_reward_title": WEEKLY_REWARD_TITLE_REGION,
    # 快速战斗：结算页 / 次数用尽购买弹窗 / 右侧闪电入口与「+」角标。
    # 等待页不走模板（判据见 ARENA_QUICK_WAIT_* 与 quick_wait_frame_scores）。
    "quick_result_confirm": ARENA_QUICK_RESULT_CONFIRM_REGION,
    "quick_result_victory": ARENA_QUICK_RESULT_VICTORY_REGION,
    "quick_result_defeat": ARENA_QUICK_RESULT_DEFEAT_REGION,
    "quick_count_title": ARENA_QUICK_COUNT_TITLE_REGION,
    "quick_count_cancel": ARENA_QUICK_COUNT_CANCEL_REGION,
    "quick_switch_off": ARENA_QUICK_SWITCH_REGION,
    "quick_exhausted_badge": ARENA_QUICK_SWITCH_REGION,
}

THRESHOLDS = {
    "list_ready": 0.88,
    "challenge": 0.90,
    "battle_start": 0.90,
    "auto_off": 0.85,
    "confirm": 0.90,
    "no_ticket": 0.90,
    "friendship_ticket_offer": 0.92,
    "ticket_purchase_button": 0.92,
    # 双锚点都取 0.90：本尊两处实测都是 1.0000，空间充足；
    # 而最近的干扰项（迷宫购买确认的标题）只有 0.8044，留了 0.096 的余量。
    "purchase_title": 0.90,
    "purchase_cancel": 0.90,
    "quick_battle_button": QUICK_BUTTON_THRESHOLD,
    "quick_battle_switch": QUICK_SWITCH_THRESHOLD,
    # 文字贴在半透明结算面板上，跟 story/竞技场其它动态页一个量级看待。
    "result_rating": 0.80,
    "result_victory": 0.80,
    "result_defeat": 0.80,
    "weekly_reward_title": 0.90,
    # 结算确认键四类帧逐像素一致（1.0000，全库最高反例 0.6099），0.90 留足两成余量。
    "quick_result_confirm": 0.90,
    # 胜/负横幅有粒子淡入，按结算文字类锚点取 0.80（正例 1.0000/0.9713，
    # 全库最高反例 0.5779/0.3764 —— 与 result_victory/defeat 同档）。
    "quick_result_victory": 0.80,
    "quick_result_defeat": 0.80,
    # 弹窗标题专有（全库反例 ≤0.3067）；「取消」必须与标题同时成立。
    "quick_count_title": 0.90,
    "quick_count_cancel": 0.90,
    # 闪电入口与「+」角标：正例 1.0000，最近反例 0.7149/0.7244。
    "quick_switch_off": 0.90,
    "quick_exhausted_badge": 0.90,
}

DEFAULT_THRESHOLD = 0.90

_TEMPLATE_PATHS = {
    "rank_promotion_arrow": "global/arena_rank_promotion_arrow.png",
    "list_ready": "list_ready.png",
    "challenge": "challenge.png",
    "battle_start": "battle_start.png",
    "auto_off": "auto_off.png",
    "confirm": "confirm.png",
    "rank_confirm": "rank_confirm.png",
    "no_ticket": "no_ticket.png",
    "friendship_ticket_offer": "friendship_ticket_offer.png",
    "ticket_purchase_button": "ticket_purchase_button.png",
    "purchase_title": "arena_purchase_title.png",
    "purchase_cancel": "arena_purchase_cancel.png",
    "refresh_title": "arena_refresh_title.png",
    "refresh_free": "arena_refresh_free.png",
    "refresh_confirm": "arena_refresh_confirm.png",
    "quick_battle_button": "global/quick_battle_button.png",
    "quick_battle_switch": "global/quick_battle_switch.png",
    "result_rating": "arena_result_rating.png",
    "result_victory": "arena_result_victory.png",
    "result_defeat": "arena_result_defeat.png",
    "weekly_reward_title": "arena_weekly_reward_title.png",
    "quick_result_confirm": "arena_quick_result_confirm.png",
    "quick_result_victory": "arena_quick_result_victory.png",
    "quick_result_defeat": "arena_quick_result_defeat.png",
    "quick_count_title": "arena_quick_count_title.png",
    "quick_count_cancel": "arena_quick_count_cancel.png",
    "quick_switch_off": "arena_quick_switch_off.png",
    "quick_exhausted_badge": "arena_quick_exhausted_badge.png",
}

_VISUAL_KINDS = {
    "rank_promotion_arrow": VisualKind.ICON,
    "list_ready": VisualKind.STATE,
    "challenge": VisualKind.STATE,
    "battle_start": VisualKind.TEXT,
    "auto_off": VisualKind.WHITE_GLYPH,
    "confirm": VisualKind.TEXT,
    "rank_confirm": VisualKind.TEXT,
    "no_ticket": VisualKind.TEXT,
    "friendship_ticket_offer": VisualKind.COMPOSITE,
    "ticket_purchase_button": VisualKind.TEXT,
    "purchase_title": VisualKind.TEXT,
    "purchase_cancel": VisualKind.TEXT,
    "refresh_title": VisualKind.TEXT,
    "refresh_free": VisualKind.TEXT,
    "refresh_confirm": VisualKind.TEXT,
    "quick_battle_button": VisualKind.TEXT,
    "quick_battle_switch": VisualKind.ICON,
    "result_rating": VisualKind.TEXT,
    "result_victory": VisualKind.TEXT,
    "result_defeat": VisualKind.TEXT,
    "weekly_reward_title": VisualKind.TEXT,
    "quick_result_confirm": VisualKind.TEXT,
    "quick_result_victory": VisualKind.TEXT,
    "quick_result_defeat": VisualKind.TEXT,
    "quick_count_title": VisualKind.TEXT,
    "quick_count_cancel": VisualKind.TEXT,
    "quick_switch_off": VisualKind.ICON,
    "quick_exhausted_badge": VisualKind.ICON,
}

_TEXT_FALLBACK_ATOMS = frozenset({
    "battle_start", "challenge", "confirm", "purchase_title", "purchase_cancel",
    "refresh_title", "refresh_free", "refresh_confirm", "weekly_reward_title",
    # 段位、结算、友情点购票、快速战斗按钮与快速战斗流程的文字类候选。
    "rank_confirm", "no_ticket", "ticket_purchase_button", "quick_battle_button",
    "result_rating", "result_victory", "result_defeat",
    # 快速战斗：按同类型映射登记（与上面的文字锚点一致走类别级文字兜底）。
    # 模拟器正反例已标定，PC 独立帧尚未留出，阈值不放宽；PC 帧到位后按
    # 实测证据复核是否保留。
    "quick_result_confirm", "quick_result_victory", "quick_result_defeat",
    "quick_count_title", "quick_count_cancel",
})


def classify_arena_selected_scores(
    challenge_score: float | None,
    list_ready_score: float | None,
) -> EvidenceState:
    if challenge_score is None:
        return EvidenceState.UNKNOWN
    if list_ready_score is None or challenge_score >= list_ready_score:
        return EvidenceState.SAFE
    return EvidenceState.UNKNOWN


def evaluate_arena_pages(
    observations: Mapping[str, AtomObservation],
) -> Mapping[str, EvidenceState]:
    flags = {key: item.observed for key, item in observations.items()}

    def score(key: str) -> float | None:
        item = observations.get(key)
        return item.score if item is not None and item.observed else None

    states = {
        page.key: page.evaluate(flags)
        for page in _PAGES
    }
    states["arena.selected"] = classify_arena_selected_scores(
        score("challenge"), score("list_ready")
    )
    pre_battle = classify_pre_battle_evidence(
        normal_observed=flags.get("battle_start", False),
        quick_observed=flags.get("quick_battle_button", False),
        switch_observed=flags.get("quick_battle_switch", False),
    )
    states["arena.team"] = (
        EvidenceState.UNSAFE
        if flags.get("no_ticket", False)
        or (
            # 次数用尽购买弹窗压住队伍页时，「战斗开始」会透过遮罩命中 0.9993，
            # 不许再把底页当成可点队伍页。
            flags.get("quick_count_title", False)
            and flags.get("quick_count_cancel", False)
        )
        else EvidenceState.SAFE
        if pre_battle is not PreBattleEvidenceState.UNKNOWN
        else EvidenceState.UNKNOWN
    )
    return states


_PAGES = (
    PageEvidence("arena.list", required=("list_ready",)),
    PageEvidence("arena.selected", required=("challenge",)),
    PageEvidence(
        "arena.team",
        any_of=(("battle_start", "quick_battle_button"),),
        forbidden=("no_ticket",),
    ),
    PageEvidence("arena.battle", required=("auto_off",)),
    # ``arena.result`` 是**运行期**用的松判据：此时进程已经确定自己在竞技场里，
    # 只要 ``confirm`` 在就说明结算页出来了。远征结算页也会命中这一条，但这不影响运行。
    PageEvidence("arena.result", required=("confirm",)),
    # ``arena.result_arena`` 是**接力期**用的紧判据：开局时屏幕上可能是任何路线，
    # 必须同时拿到竞技场专有的内容锚点才敢认，否则停在远征结算页会被误当竞技场结算。
    #
    # ⚠️ ``result_defeat`` 必须在这里：``result_rating`` 在真机帧上只有 0.38（见上方说明），
    # 少了它，接力落在**输局**结算页时会认不出来，退回去走「回大厅 → 重新导航」。
    # 而 ``result_defeat`` 在真机输局帧上是 0.9871~1.0000，在全库其它图上最高只有 0.3828。
    PageEvidence(
        "arena.result_arena",
        required=("confirm",),
        any_of=(("result_rating", "result_victory", "result_defeat"),),
    ),
    # 结果确认中（= 段位提升弹窗）复用已有的 ``arena.rank_promotion``：判据完全一样
    # （arrow + rank_confirm 双锚点），就不再另立一个页面键了。
    PageEvidence(
        "arena.rank_promotion",
        required=("rank_promotion_arrow", "rank_confirm"),
    ),
    PageEvidence(
        "arena.friendship_ticket_offer",
        required=("friendship_ticket_offer", "ticket_purchase_button"),
    ),
    PageEvidence(
        "arena.refresh_confirmation",
        required=("refresh_title", "refresh_free", "refresh_confirm"),
    ),
    # 等待页没有页面条目：它没有模板锚点，运行判据是「上边框 + 火焰」双判据
    # （``_quick_wait_visible``）；接力识别先于对手列表检查等待页。
    # 快速结算页：绿色「确认」键区域在粒子/稳定/胜/负帧上逐像素一致。
    PageEvidence("arena.quick_result", required=("quick_result_confirm",)),
    # 快速对战次数用尽购买弹窗：标题专有 + 「取消」（通用文字）双锚点。
    # 认出即 fail-closed 停止或只关弹窗，**绝不点「购买」**。
    PageEvidence(
        "arena.quick_count_purchase",
        required=("quick_count_title", "quick_count_cancel"),
    ),
)


def build_arena_evidence(template_dir: Path) -> EvidenceProfile:
    """构建竞技场证据画像；两端共用阈值，平台外观差异由共享判据处理。"""
    thresholds = THRESHOLDS
    default_threshold = DEFAULT_THRESHOLD
    atoms = {
        key: AtomEvidence(
            key=key,
            template_path=relative_path,
            region=REGIONS[key],
            threshold=thresholds.get(key, default_threshold),
            reference_size=REFERENCE_SIZE,
            visual_kind=_VISUAL_KINDS[key],
            text_fallback=key in _TEXT_FALLBACK_ATOMS,
        )
        for key, relative_path in _TEMPLATE_PATHS.items()
    }
    return EvidenceProfile(
        atoms=atoms,
        pages=_PAGES,
        page_evaluator=evaluate_arena_pages,
        config_path=str(Path(__file__).resolve()),
        template_root=template_dir,
    )


# 每周奖励角标标定 bbox (275,654)-(291,670)，正常正/反帧像素数 241/0。
# 搜索区须覆盖整枚角标并留位移余量。
WEEKLY_REWARD_DOT_REGION = (265, 644, 45, 40)
WEEKLY_REWARD_DOT_MIN_PIXELS = 60
_WEEKLY_REWARD_DOT_HSV = ((0, 140, 140), (25, 255, 255))


def weekly_reward_dot_pixels(
    screen: np.ndarray,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    content_pixels: bool = False,
) -> int:
    """左侧每周对战奖励图标上的橙红像素数；0 = 已领完。"""
    if content_pixels:
        if reference_size != frame_geometry.REFERENCE_SIZE:
            raise ValueError("original Arena reward ROI requires the declared reference geometry")
        frame_geometry.require_render_frame(screen)
        region = frame_geometry.clip_legacy_region_to_render(WEEKLY_REWARD_DOT_REGION)
        if region is None:
            return 0
        reference_size = frame_geometry.RENDER_SIZE
    else:
        region = WEEKLY_REWARD_DOT_REGION
    scale_x = screen.shape[1] / reference_size[0]
    scale_y = screen.shape[0] / reference_size[1]
    x, y, width, height = region
    patch = screen[
        round(y * scale_y) : round((y + height) * scale_y),
        round(x * scale_x) : round((x + width) * scale_x),
    ]
    if patch.size == 0:
        return 0
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    low, high = _WEEKLY_REWARD_DOT_HSV
    mask = cv2.inRange(hsv, np.array(low), np.array(high))
    return int(mask.sum()) // 255


# 同行白字证明页面未被压暗，避免把遮罩下角标消失当作领取完成。
# 正常标题 131/161px，压暗及断网遮罩 0px；白字门槛不改变红点判据。
WEEKLY_REWARD_TITLE_MIN_BRIGHT_PIXELS = 60
_WEEKLY_REWARD_TITLE_BRIGHT_HSV = ((0, 0, 180), (180, 60, 255))


def weekly_reward_title_bright_pixels(
    screen: np.ndarray,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    content_pixels: bool = False,
) -> int:
    """「每周对战奖励」标题里的白字像素数；整屏压暗 / 断网遮罩时为 0。"""
    region = WEEKLY_REWARD_READABLE_REGION
    if content_pixels:
        if reference_size != frame_geometry.REFERENCE_SIZE:
            raise ValueError("original Arena reward ROI requires declared reference geometry")
        frame_geometry.require_render_frame(screen)
        region = frame_geometry.clip_legacy_region_to_render(region)
        if region is None:
            return 0
        reference_size = frame_geometry.RENDER_SIZE
    scale_x = screen.shape[1] / reference_size[0]
    scale_y = screen.shape[0] / reference_size[1]
    x, y, width, height = region
    patch = screen[
        round(y * scale_y) : round((y + height) * scale_y),
        round(x * scale_x) : round((x + width) * scale_x),
    ]
    if patch.size == 0:
        return 0
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    low, high = _WEEKLY_REWARD_TITLE_BRIGHT_HSV
    mask = cv2.inRange(hsv, np.array(low), np.array(high))
    return int(mask.sum()) // 255


def quick_wait_frame_scores(
    screen: np.ndarray,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    content_pixels: bool = False,
) -> tuple[float, float, float]:
    """快速战斗等待页判据得分：``(上边框亮线覆盖率, 亮线邻域亮度, 框底橙黄占比)``。

    三个值都要过 ``ARENA_QUICK_WAIT_*`` 门槛才算等待页；与其它像素判据一样，
    按参考尺寸等比换算，模拟器与 PC 共用同一份口径。
    """
    if content_pixels:
        if reference_size != frame_geometry.REFERENCE_SIZE:
            raise ValueError("original Arena waiting ROI requires the declared reference geometry")
        frame_geometry.require_render_frame(screen)
    scale_x = 1.0 if content_pixels else screen.shape[1] / reference_size[0]
    scale_y = 1.0 if content_pixels else screen.shape[0] / reference_size[1]
    top = frame_geometry.LEGACY_TOP if content_pixels else 0

    def patch(region: tuple[int, int, int, int]) -> np.ndarray:
        x, y, width, height = region
        return screen[
            round(y * scale_y) - top : round((y + height) * scale_y) - top,
            round(x * scale_x) : round((x + width) * scale_x),
        ]

    gray = cv2.cvtColor(screen, cv2.COLOR_RGB2GRAY)
    x, y, width, height = ARENA_QUICK_WAIT_EDGE_BAND
    x0 = round(x * scale_x)
    x1 = round((x + width) * scale_x)
    band = gray[round(y * scale_y) - top : round((y + height) * scale_y) - top, x0:x1]
    edge_cover = 0.0
    surround = 255.0
    if band.size:
        rows = (band > ARENA_QUICK_WAIT_EDGE_BRIGHT).mean(axis=1)
        best = int(rows.argmax())
        edge_cover = float(rows[best])
        line_y = round(y * scale_y) - top + best
        gap = max(1, round(ARENA_QUICK_WAIT_EDGE_SURROUND_GAP * scale_y))
        span = max(1, round(ARENA_QUICK_WAIT_EDGE_SURROUND_SPAN * scale_y))
        above = gray[max(0, line_y - gap - span) : max(0, line_y - gap), x0:x1]
        below = gray[line_y + gap : min(gray.shape[0], line_y + gap + span), x0:x1]
        neighbours = [part.mean() for part in (above, below) if part.size]
        surround = float(max(neighbours)) if neighbours else 255.0

    fire = patch(ARENA_QUICK_WAIT_FIRE_BOX)
    if fire.size and fire.ndim == 3:
        low, high = ARENA_QUICK_WAIT_FIRE_HSV
        mask = cv2.inRange(
            cv2.cvtColor(fire, cv2.COLOR_RGB2HSV),
            np.array(low, dtype=np.uint8),
            np.array(high, dtype=np.uint8),
        )
        fire_ratio = float(np.count_nonzero(mask)) / mask.size
    else:
        fire_ratio = 0.0

    return edge_cover, surround, fire_ratio
