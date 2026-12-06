"""Arena visual evidence profile.

This module is intentionally limited to assets, regions and page evidence. Arena
business decisions remain in ``games.epic7.arena``.
"""

from pathlib import Path
from typing import Mapping

import cv2
import numpy as np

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

# 「战斗结果」页底部那条「战斗结果 / 确认」是**竞技场和远征共用**的通用结算条
# （实测竞技场 result.png 上 confirm=1.0000，远征 result.png 上也有 0.9448 > 阈值），
# 光靠它分不出这是哪条路线的结算页。下面两个是竞技场结果页专有的内容锚点：
#
# - ``result_rating``：「积分」= 评分面板标题。**胜负都会出现**，原本当主判据用。
#   ⚠️ 2026-09-25 拿真机结算帧复测：它只在**旧基准夹具**上有效，真机 5 张全部只有
#   0.3815~0.3899（阈值 0.80）⇒ **真机上早就失效了**。没有立刻换掉它，是因为它同时
#   被接力页判据引用、换模板会牵动多条测试；实际在干活的是下面两个横幅锚点。
# - ``result_victory`` / ``result_defeat``：「VICTORY」/「DEFEAT」横幅，一局只会出现一个。
#
# 两个横幅**占的是同一块区域**（``ARENA_RESULT_BANNER_REGION``）：2026-09-25 真机帧实测，
# 它们都落在这一带；共用搜索区，两个锚点才是同一把尺子。
#
# 阈值 0.80 的依据（2026-09-25 复测，数字来自 ``runtime_logs/_arena_defeat_probe.txt``）：
# - ``result_victory``：真机赢局帧 0.8761~0.8816；全库 227 张夹具里除结果页外最高 0.2724。
# - ``result_defeat``：真机输局帧 0.9871~1.0000；**赢局帧只有 0.1090~0.1129**；
#   全库 227 张夹具里最高 **0.3828**（远征 result.png）—— 离 0.80 还差一倍。
# - ``result_victory`` 模板是 2026-09-16 从 ``tests/fixtures/epic7_arena/result.png`` 实裁的；
#   ``result_defeat`` 是 2026-09-25 从真机输局帧实裁的 —— 那天有两张帧被记成「未知」，
#   其实都是输局。源帧出自 ``docs/manual_review/arena/..._unknown_r4.png``，
#   但那个目录**只留最近 10 张、会被轮转删掉**，所以别把它当依赖；回归用的是
#   ``tests/fixtures/epic7_arena/result_defeat_live_20260925.png``（原 r1，**另一张**）。
ARENA_RESULT_RATING_REGION = (922, 657, 73, 41)
ARENA_RESULT_BANNER_REGION = (683, 378, 558, 83)
ARENA_RESULT_VICTORY_REGION = ARENA_RESULT_BANNER_REGION
ARENA_RESULT_DEFEAT_REGION = ARENA_RESULT_BANNER_REGION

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
    # ⚠️ 宝石图案不是锚点：可领是亮蓝、领完变暗，两态分数差得远；11-17 用过的
    # `(1/3)` 次数文字更糟（会变，还把点击点带到宝石左侧 74 像素的空白上）。
    # 所以只有标题做页面定位，能不能领全靠红点像素（evidence 里 WEEKLY_REWARD_DOT_*）。
    "weekly_reward_title": (10, 670, 220, 60),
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
}

_TEXT_FALLBACK_ATOMS = frozenset({
    "battle_start", "challenge", "confirm", "purchase_title", "purchase_cancel",
    "refresh_title", "refresh_free", "refresh_confirm", "weekly_reward_title",
    # 2026-12-06 补齐：以下同属文字类锚点，迁移时漏登记，导致 PC 上只剩原样判据。
    # 段位与结算三颗（rank_confirm / result_rating / result_victory / result_defeat）
    # 与友情点购票（no_ticket / ticket_purchase_button）、快速战斗按钮属同一类文字。
    "rank_confirm", "no_ticket", "ticket_purchase_button", "quick_battle_button",
    "result_rating", "result_victory", "result_defeat",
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
)


def build_arena_evidence(template_dir: Path) -> EvidenceProfile:
    """竞技场证据画像。

    ⚠️ 阈值只有模拟器基线一套。以前的 `PC_THRESHOLD_OVERRIDES` 是「拿模拟器的图
    去认 PC 的按钮」导致的补丁（队伍页「战斗开始」PC 实测只有 0.711，所以才降到
    0.70）；现在阈值不分平台，平台差异由共享判据处理。
    """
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


# 每周对战奖励红点：宝石图标左上角的小橙点。
# 2026-11-18 订正区域：红点实测 bbox (275,654)-(291,670)，旧区域 (245,645,40,50)
# 只盖到它的左半边（146 / 完整 241 像素），红点圆心离右边界只剩 1 像素，
# 界面横向位移几像素就整颗漏掉。现在四边各留余量，真机三帧实测 241 / 0。
WEEKLY_REWARD_DOT_REGION = (265, 644, 45, 40)
WEEKLY_REWARD_DOT_MIN_PIXELS = 60
_WEEKLY_REWARD_DOT_HSV = ((0, 140, 140), (25, 255, 255))


def weekly_reward_dot_pixels(
    screen: np.ndarray,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
) -> int:
    """左侧每周对战奖励图标上的橙红像素数；0 = 已领完。"""
    scale_x = screen.shape[1] / reference_size[0]
    scale_y = screen.shape[0] / reference_size[1]
    x, y, width, height = WEEKLY_REWARD_DOT_REGION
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


# 判奖等待器的「画面未被压暗」护栏。红点靠 HSV 的 V≥140 才能读到，整屏遮罩会把它
# 一起压掉，于是「读不到红点」和「已领完」字面同值。这里读同一行「每周对战奖励」
# 标题的白字（低饱和、V≥180）做页内参考：正常列表 131/161px，压暗帧与断网遮罩
# 都是 0px，两个口径的分数不相交。判据取自标题区本身，不依赖断网弹窗模板，也不
# 改红点阈值 —— 2026-11-18 那次误判时守卫未必认得出遮罩，只有画面本身可靠。
WEEKLY_REWARD_TITLE_MIN_BRIGHT_PIXELS = 60
_WEEKLY_REWARD_TITLE_BRIGHT_HSV = ((0, 0, 180), (180, 60, 255))


def weekly_reward_title_bright_pixels(
    screen: np.ndarray,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
) -> int:
    """「每周对战奖励」标题里的白字像素数；整屏压暗 / 断网遮罩时为 0。"""
    scale_x = screen.shape[1] / reference_size[0]
    scale_y = screen.shape[0] / reference_size[1]
    x, y, width, height = REGIONS["weekly_reward_title"]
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
