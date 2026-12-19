"""骑士团捐赠路线：请求支援、资源支援与每周任务，具体游戏逻辑见
``docs/maintenance/knights_donation.md``。

- 进入骑士团活动不依赖大厅红点；请求支援每天一次，按相对亮度判断可用性，
  先确认花格选中。曾见灰按钮仍以 0.9846 命中形状，故不能只用模板分数判可用。
- 支援按钮在材料不足、达到上限时仍可能保持绿色；数字读数见 ``knights_support_digits``。
  只对明确读出「持有≥需求」的行提交；读不出就跳过（不 fail-open）。本人行缺少需求文字。
  上限读「已用 N/200」，N>170 收工；读不出也跳过整个支援环节。模拟器与 PC 统一走 OCR。
- 支援列表会重排，点击点取当前画面匹配中心。支援可以直接弹奖励或先进入确认框，
  两种路径均需等待业务回执。列表返回不等于提交失败；回执不明时禁止新支援、滚动、切页，
  只在收到支援奖励时入账，待确认状态不得被每周任务奖励污染。
- 材料不足提示一闪而过，不能把没有捕获到提示当作成功证据。同行跳过记录与已提交记录
  职责不同；具体执行及超时见状态机和 Runner，正反例见对应测试。
- 每周任务领取同样依赖当前画面，不能沿用列表变动前的坐标。
"""

from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
import re
from time import sleep as default_sleep
from typing import Callable, Optional

import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import (
    MATCH_MODE_SMOOTH,
    Match,
    scan_repeated_templates,
    find_template,
    load_template,
    locate_with_fallback,
)
from auto_game_unified.core.visual_geometry import relative_value_ratio
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.evidence.common import EvidenceState
from auto_game_unified.games.epic7.evidence.knights_donation import (
    DOT_ZONES,
    REFERENCE_SIZE,
    REQUEST_SUPPORT_TEXT,
    build_knights_donation_evidence,
    find_dot,
    milestone_claim_point,
)
from auto_game_unified.games.epic7.knights_support_digits import (
    OCR_MIN_CONFIDENCE,
    OCR_SCALES,
    SIZE_TOLERANCE,
    RowNumbers,
    load_digit_glyphs,
    read_row_numbers_ocr,
)
from auto_game_unified.games.epic7.resume_probe import ResumePoint, observe_page_probe
from auto_game_unified.games.epic7.shared_text import (
    _read_region,
    confirm_text_template,
    find_exact_text,
    scan_repeated_by_literal,
)
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen
from auto_game_unified.games.epic7.template_paths import is_pc, is_template_root


class KnightsDonationState(Enum):
    GUILD_HOME = "guild_home"
    ACTIVITY_PANEL = "activity_panel"
    RESOURCE_SUPPORT = "resource_support"
    REQUEST_POPUP = "request_popup"
    SUPPORT_CONFIRM = "support_confirm"
    REWARD_POPUP = "reward_popup"
    WEEKLY_TASKS = "weekly_tasks"
    FINISHED = "finished"


# 日志用画面名
STATE_LABELS = {
    KnightsDonationState.GUILD_HOME: "骑士团主页",
    KnightsDonationState.ACTIVITY_PANEL: "骑士团活动（页签未识别）",
    KnightsDonationState.RESOURCE_SUPPORT: "骑士团活动·资源支援",
    KnightsDonationState.REQUEST_POPUP: "请求支援弹窗",
    KnightsDonationState.SUPPORT_CONFIRM: "支援资源确认框",
    KnightsDonationState.REWARD_POPUP: "获得奖励弹窗",
    KnightsDonationState.WEEKLY_TASKS: "骑士团活动·每周任务",
    KnightsDonationState.FINISHED: "本轮已结束",
}

# evidence 页面键 -> 状态。判定顺序就是这个元组的顺序（弹窗优先）。
_PAGE_STATES = (
    ("knights_donation.reward_popup", KnightsDonationState.REWARD_POPUP),
    ("knights_donation.request_popup", KnightsDonationState.REQUEST_POPUP),
    # 确认框盖在资源支援列表上 ⇒ 必须排在 resource_support 之前，否则会被当成列表页。
    ("knights_donation.support_confirm", KnightsDonationState.SUPPORT_CONFIRM),
    ("knights_donation.resource_support", KnightsDonationState.RESOURCE_SUPPORT),
    ("knights_donation.weekly_tasks", KnightsDonationState.WEEKLY_TASKS),
    ("knights_donation.activity_panel", KnightsDonationState.ACTIVITY_PANEL),
    ("knights_donation.guild_home", KnightsDonationState.GUILD_HOME),
)

# 骑士团主页在**导航链**上的页面名（= `Epic7Navigator.observe().name`）。
# 站在这一页说明已经在骑士团里了，只差「点骑士团活动」一步 —— 从这里接着导航
# 可以省掉一次「进入骑士团」的点击。
KNIGHTS_GUILD_HOME_PAGE = "knights_home"

# 接力排除请求/支援确认框（不可逆）；奖励标题不排他（226 张扫描中英雄与主线奖励均命中）。
# 活动兜底页无独立正例，也不接力；弹窗可由公共返回流程关闭后在底页接管。
_RESUMABLE_STATES = (
    KnightsDonationState.GUILD_HOME,
    KnightsDonationState.RESOURCE_SUPPORT,
    KnightsDonationState.WEEKLY_TASKS,
)

# 支援列表「一屏放不下」时的下滑手势（实机验证过会产生位移）。
SUPPORT_SWIPE_START = (1036, 900)
SUPPORT_SWIPE_END = (1036, 600)
SUPPORT_SWIPE_DURATION_MS = 400
# 下滑次数上限。列表把「还能支援的人」排在前面（实测：被支援过的人会往下沉），
# 所以正常一次都不用滑；留 2 次只为了兜「一屏真的放不下」。
MAX_SUPPORT_SCROLLS = 2

# 每周任务里「可领档位」的点击点已经由 evidence 模块的实测偏移给出，
# 这里只放关闭「获得奖励」弹窗时的纵向偏移（弹窗任意位置都能关，取标题下方一点）。
REWARD_DISMISS_DY = 120

# 支援列表一屏可能有多个「支援1个」：找全部匹配时的非极大值抑制半径。
# 实测行距约 195、按钮自身 266×70 ⇒ 60 既不会把同一按钮报两次，也不会把相邻行并成一个。
SUPPORT_PEAK_MIN_GAP = 60
# 「已经被判定吃不下的行」的纵向匹配容差：新挑到的按钮中心离它这么近就视为同一行。
SUPPORT_ROW_SKIP_TOLERANCE = 40

# 支援列表行数可变，行身份由文字判定，像素负责定位候选。
# 公共入口：``shared_text.scan_repeated_by_literal``。
#   ① 像素按低门槛（0.55）找「可能有按钮」的位置 —— 这一步容忍尺寸/渲染差异；
#   ② 对每个位置读出按钮上的字：读出「支援N个」就是可支援行（即使像素没过 0.80
#      也照样点）；读出别的东西（「本人」、持有数）就不是这一行，静默跳过；
#      读不出 ⇒ 身份未知，不点，写进日志与动作理由供人工核对。
# 标定（同帧同行）：把按钮缩到 0.90 时像素分从 0.928 掉到 0.569
# （连近失带都出局），而文字仍读出「支援1个」；模糊 σ=2.0 时像素 0.803、文字正常。
# 文字标定门槛为 0.62（``find_exact_text`` 同值）。
SUPPORT_CANDIDATE_PROBE = 0.55
# ⚠️ 需求个数是**会变的**：``support_page_short_material`` 实测读出「支援2个」「支援4个」。
# 支援行身份匹配任意有效需求个数。
SUPPORT_ROW_LABEL = re.compile(r"支援\d+个")
SUPPORT_LABEL_MIN_SCORE = 0.62
# 明确的「不是支援行」：本人行写「本人」，已满行旁边写「持有：N」。
# ⚠️ 只有**读成这几种已知非支援标签**才静默跳过；读成别的字（如「支覆1个」这类
# 误读）一律算身份未确认 —— 否则一次误读就会把真按钮静默漏掉，正是要修的这个病。
SUPPORT_NON_ROW_LABELS = ("本人", "持有", "已满")

# 请求额度用完时按钮灰化，形状匹配仍可达 0.9846；不能用模板分数判断可用。
# 相对亮度 = 按钮区域 V 的 99.9 分位 / 全画面 V 均值，避免整体淡入影响。
# 标定：`runtime_logs/_probe_request_fade.py`，9 张真帧及 0.3~1.0 亮度缩放。
# 可点 2.321~2.347，灰态 1.195~1.215，阈值 1.70；改阈值前须复测。
REQUEST_BUTTON_ALIVE_RATIO = 1.70


def request_button_relative_v(
    screen: np.ndarray, region: tuple[int, int, int, int]
) -> float | None:
    """量「请求支援」按钮**相对整幅画面**的亮度：能点时 ≈2.3（亮白字）、已灰时 ≈1.2。

    用比值而不是绝对亮度：整幅画面被压暗（页面淡入）时两边一起降、比值不变 ——
    与 ``world_boss.weekly_chest_brightness_ratio`` 同一个思路。

    取 V 的 **99.9 分位**而不是均值或最大值：
    - 区域**均值**分不开（已灰那几张的底板反而更亮：0.597 vs 0.524，方向是反的）；
    - **最大值**是单像素，容易被一个噪点顶起来；
    - 99.9 分位落在「亮白文字」那一小撮上（约 30 个像素），既稳又有信号。

    V 直接用 ``max(R,G,B)`` 算（HSV 的定义，实测与 ``cv2.cvtColor(..., HSV)[:, :, 2]``
    **逐像素相同**）：这里只要亮度，不值得为它把整幅画面转一遍三通道 HSV。
    """
    return relative_value_ratio(screen, region, REFERENCE_SIZE, percentile=99.9)


# 满额整串模板供回归使用；主流程以 `read_support_limit_used` 的已用点数判定。
# 模板正例：`runtime_diagnostics/epic7_knights_donation/20260925_213803_468044_knights_support-one_stuck.png`。
# 字形裁框标定：画布 x 1244..1350、y 199..221。
SUPPORT_LIMIT_BOX = (1242, 197, 110, 27)
# 搜索区：套住右上角那一整行、不越到别的区域（左侧的进度图标留在框外，
# 图标在不同帧里会变颜色，把它包进来只会平白多一个变量）。
SUPPORT_LIMIT_REGION = (1150, 175, 280, 70)
#
# 阈值 0.90 由**全库实测**定（``runtime_logs/_kd_limit_build_assets.py``，
# 257 张基准尺寸夹具）：
# - 正例（``support_limit_full``，200/200）：**1.0000**
# - 最高干扰：**0.8167** —— ``support_page_short_material``（同页但是 **90/200**）；
#   同页 30/200 的四张 0.7792~0.7895（整串与「200/200」共享 ``0/200`` 尾巴，
#   所以同页干扰天然就高，这也是不能把阈值往 0.85 以下放的原因）
# - 其它路线最高只有 **0.2720**（英雄页的转送按钮）
# ⇒ 阈值 0.90：对「没满」余量 0.083、对正例余量 0.10。**改它之前重跑那个探针。**
SUPPORT_LIMIT_FULL_THRESHOLD = 0.90

# 读取已用 N/200；9 张夹具 OCR 置信度 0.74~0.86（见回归）。
# N > 170 时结束支援；170 再支援一次 +30 恰好达上限。
SUPPORT_LIMIT_TOTAL = 200
SUPPORT_LIMIT_STOP_AT = 170
SUPPORT_LIMIT_PATTERN = re.compile(rf"([0-9]{{1,3}})/{SUPPORT_LIMIT_TOTAL}")


def read_support_limit_used(
    screen: np.ndarray,
    *,
    region: tuple[int, int, int, int] = SUPPORT_LIMIT_REGION,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
) -> Optional[int]:
    """读取右上角已用支援点数 N（N/200）；读数无效返回 None。

    调用方遇到 None 必须跳过支援环节。
    """
    if screen.ndim != 3 or screen.shape[2] != 3:
        return None
    if abs(screen.shape[1] / reference_size[0] - 1) > SIZE_TOLERANCE or abs(
        screen.shape[0] / reference_size[1] - 1
    ) > SIZE_TOLERANCE:
        return None
    x, y, width, height = region
    patch = screen[y : y + height, x : x + width]
    if patch.size == 0:
        return None
    best: Optional[tuple[float, int]] = None
    for scale in OCR_SCALES:
        try:
            lines = _read_region(patch.tobytes(), patch.shape, scale)
        except Exception:  # noqa: BLE001 - OCR 失败 ⇒ 这一档没有读数
            continue
        for text, confidence, _center in lines:
            if confidence < OCR_MIN_CONFIDENCE:
                continue
            match = SUPPORT_LIMIT_PATTERN.fullmatch(text)
            if match is None:
                continue
            value = int(match[1])
            if value > SUPPORT_LIMIT_TOTAL:
                continue
            if best is None or confidence > best[0]:
                best = (confidence, value)
    return None if best is None else best[1]


def support_limit_full(
    screen: np.ndarray,
    template: np.ndarray,
    *,
    region: tuple[int, int, int, int] = SUPPORT_LIMIT_REGION,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
) -> Optional[Match]:
    """右上角「今日支援上限」是不是已经满了（整串 ``200/200`` 命中）。命中返回 Match。

    认不出/读不到（框被弹窗盖住、页面淡入到看不见字、分辨率不符）⇒ 返回 ``None``
    = **当作没满**，照旧去点支援按钮。这个方向是刻意选的：判成「已满」会跳过整个
    支援环节，而这一天的支援机会不可能补回来；判成「没满」最坏也就是退回今天的行为
    （点不动 ⇒ 4 次之后 ``support_closed`` 兜底）。
    """
    return find_template(
        screen,
        template,
        SUPPORT_LIMIT_FULL_THRESHOLD,
        region=region,
        reference_size=reference_size,
    )


def state_label(state: KnightsDonationState) -> str:
    return STATE_LABELS.get(state, state.value)

@dataclass(frozen=True)
class KnightsDonationAction(RouteAction):
    """一个动作，**必须声明出处与出口验收**（新路线准入，见模块 docstring 对账表）。

    ``target_pages``（换页动作）与 ``in_page_evidence``（同页动作）**至少填一个**，
    两个都空会被 ``ModeRunnerBase._require_transition_contract`` 直接拒发。
    字段表本身在 ``route_action.RouteAction``（全项目唯一一份，别再抄）。
    """
    reason: str = ""


@dataclass(frozen=True)
class KnightsDonationTemplates:
    activity_entry: np.ndarray
    panel_title: np.ndarray
    tab_resource_support: np.ndarray
    tab_weekly_tasks: np.ndarray
    request_support_button: np.ndarray
    request_owner: np.ndarray
    support_one_button: np.ndarray
    points_label: np.ndarray
    claim_button: np.ndarray
    popup_title: np.ndarray
    flower_cell: np.ndarray
    flower_cell_selected: np.ndarray
    popup_confirm: np.ndarray
    reward_title: np.ndarray
    support_confirm_title: np.ndarray
    support_confirm_button: np.ndarray
    # 满额整串外观供回归；主流程使用 `read_support_limit_used`。
    support_limit_full: np.ndarray
    # 数字字模（0~5），前置判据「材料不足就跳过」用；见 ``knights_support_digits.py``。
    # ⚠️ 刻意**不给默认值**：字模是判据的一部分，漏了就失去支援授权所需的证据，
    # 属本项目最怕的「判据没接上」那类。要动它就得显式改这里。
    digit_glyphs: dict[int, np.ndarray]
    evidence: object = None
    pc: bool = False


def build_knights_donation_templates(template_dir: Path) -> KnightsDonationTemplates:
    def load(name: str) -> np.ndarray:
        return load_template(str(template_dir / f"{name}.png"))

    return KnightsDonationTemplates(
        activity_entry=load("activity_entry"),
        panel_title=load("panel_title"),
        tab_resource_support=load("tab_resource_support"),
        tab_weekly_tasks=load("tab_weekly_tasks"),
        request_support_button=load("request_support_button"),
        request_owner=load("request_owner"),
        support_one_button=load("support_one_button"),
        points_label=load("points_label"),
        claim_button=load("claim_button"),
        popup_title=load("popup_title"),
        flower_cell=load("flower_cell"),
        flower_cell_selected=load("flower_cell_selected"),
        popup_confirm=load("popup_confirm"),
        reward_title=load("reward_title"),
        support_confirm_title=load("support_confirm_title"),
        support_confirm_button=load("support_confirm_button"),
        support_limit_full=load("support_limit_full"),
        # 缺任何一个数字字模都会在这里直接抛错 —— 宁可加载不动，也不要安静地
        # 退回「点完没反应就重试」那条老路。
        digit_glyphs=load_digit_glyphs(template_dir),
        evidence=build_knights_donation_evidence(template_dir),
        pc=is_pc(template_dir),
    )


class KnightsDonationStateMachine:
    """骑士团捐赠一轮的纯视觉决策。

    与 world_boss 同构：页面识别统一走 ``evidence/knights_donation.py`` 的页面组合，
    状态机不自己写「靠上下文猜这是哪一页」的判据。**每一帧都重新判页面**，
    所以状态不会「拨错之后卡到超时」—— 唯一的例外是 ``_request_done`` /
    ``_support_scrolls`` 两个业务进度标志，它们表达的是「这一次进程里做过什么」，
    画面里看不出来。
    """

    _REFERENCE_SIZE = REFERENCE_SIZE

    def __init__(
        self,
        templates: KnightsDonationTemplates | Path,
        *,
        initial_state: KnightsDonationState = KnightsDonationState.RESOURCE_SUPPORT,
        content_pixels: bool = False,
    ) -> None:
        self._content_pixels = content_pixels
        self.templates = (
            build_knights_donation_templates(templates)
            if is_template_root(templates)
            else templates
        )
        self.state = initial_state
        self.completed_cycles = 0
        # 每天只能请求一次。发出后等待业务回执，再记为已完成。
        self.request_done = False
        self.request_pending = False
        # 支援列表下滑次数账本（每支援成功一次清零）。
        self.support_scrolls = 0
        # 跳过表记录材料不足或回到列表但尚无奖励回执的行。
        # 键为按钮中心绝对 y，仅在列表未移动时有效；支援成功重排或下滑时清空。
        # 已提交记录独立管理，不因下滑而清除。
        self.skipped_rows: set[int] = set()
        # 按钮上那行字的读数缓存（键是行的绝对 y；空串表示「读不出」）。
        # 同一行会被逐帧重判，读字很贵，读过就记住；列表一滚动/一重排就清空。
        self._support_label_cache: dict[int, str] = {}
        # 本次判帧里「像支援按钮但读不出身份」的位置，供动作理由报出去。
        self._support_unlabelled: list[Match] = []
        # 本轮**累计**出现过「读不出身份」的位置（按行去重）：逐帧判据会覆盖上一帧，
        # 收尾要按这一张报出去 —— 只写进动作理由的话，不看日志的人永远不知道漏了行。
        self._support_unlabelled_seen: list[Match] = []
        # 本次判帧里「像素没过阈、但文字确认是「支援1个」」被救回来的行。
        self._support_rescued: list[Match] = []
        # 本轮已经点下去、还在等结果的支援（按钮中心的 y）。它表达的是
        # 「这一下到底生效没有」的待结算状态，画面里看不出来。
        self.pending_support_y: Optional[int] = None
        # 已经提交、还没等到「获得奖励」的支援（跨页保留：退回列表也不清）。
        # 入账只看它 —— 点过不算、退回列表不算、迟到回执仍然只算一次。
        self.support_receipt_pending = False
        # 已经**提交过支援**的行（按按钮中心 y）。与 ``skipped_rows`` 分开：
        # 跳过表在下滑时整张清掉（y 会指到别人头上），这张**不随下滑清** ——
        # 否则「点一行 → 跳过 → 下滑 → 又点回同一行」会重复提交（每一下都扣材料）。
        # 只有收到回执（列表重排）才清空。
        self.submitted_rows: set[int] = set()
        # 真正**收到「获得奖励」回执**的支援笔数（业务入账口径）。
        # 只有回执才入账：点过不算、退回列表不算。
        self.supported_count = 0
        # 支援动作耗尽后由 Runner 置位，停止支援并转每周任务。
        # 不以绿按钮颜色判断上限；正常前置判据为已用点数 OCR。
        self.support_closed = False
        # 收工理由（写进运行日志的「结论=」，认页面时不出来，只在 _finish 里写）。
        self.finish_reason = ""
        self._confirmed_page = ""

    # ---- 视觉判据 ----

    def _visual_region(
        self, screen: np.ndarray, region: tuple[int, int, int, int],
    ) -> tuple[tuple[int, int, int, int], tuple[int, int]]:
        if not self._content_pixels:
            return region, REFERENCE_SIZE
        frame_geometry.require_render_frame(screen)
        content = frame_geometry.clip_legacy_region_to_render(region)
        if content is None or content[2:] != region[2:]:
            raise UnrecognizedScreen("骑士团捐赠识别区超出原图")
        return content, frame_geometry.RENDER_SIZE

    def _reference_match(self, match: Match | None) -> Match | None:
        if match is None or not self._content_pixels:
            return match
        point = frame_geometry.to_legacy_point(match.center)
        return replace(match, center=point) if point is not None else None

    def _exact_text(
        self, screen: np.ndarray, region: tuple[int, int, int, int], literal: str,
    ) -> Match | None:
        box, size = self._visual_region(screen, region)
        return find_exact_text(screen, box, literal, size)

    def _locate(self, screen: np.ndarray, name: str) -> Optional[Match]:
        return self._reference_match(self._locate_visual(screen, name))

    def _locate_visual(self, screen: np.ndarray, name: str) -> Optional[Match]:
        atom = self.templates.evidence.atom(name)
        region, size = self._visual_region(screen, atom.region)
        template = getattr(self.templates, name)
        match = locate_with_fallback(
            name,
            screen,
            template,
            atom.threshold,
            region=region,
            reference_size=size,
            mode=atom.match_mode,
            text=atom.text_fallback,
        )
        # 双端共用精确文字佐证。
        if match is None and name in ("request_support_button", "popup_title"):
            return confirm_text_template(
                screen, template, region, REQUEST_SUPPORT_TEXT, size
            )
        if match is None and name == "reward_title" and self._exact_text(
            screen, (735, 373, 465, 45), "成功支援，已获得下列的奖励。",
        ) is not None:
            return confirm_text_template(
                screen, template, region, "获得奖励", size,
                threshold=atom.threshold,
            )
        # 每周任务奖励标题兜底须有精确正文；同款奖励标题不单独走低通，避免跨路线误认。
        if match is None and name == "reward_title" and self._exact_text(
            screen, (300, 340, 1400, 200), "完成骑士团每周任务，已发送下列奖励。",
        ) is not None:
            return confirm_text_template(
                screen, template, region, "获得奖励", size,
                threshold=atom.threshold,
            )
        return match

    def _required(self, screen: np.ndarray, name: str) -> Match:
        """拿不到就失败关闭：**绝不猜坐标**。"""
        match = self._locate(screen, name)
        if match is None and name in ("tab_resource_support", "tab_weekly_tasks"):
            atom = self.templates.evidence.atom(name)
            text = "资源支援" if name == "tab_resource_support" else "每周任务"
            match = self._reference_match(self._exact_text(screen, atom.region, text))
        if match is None:
            raise UnrecognizedScreen(
                f"骑士团捐赠画面[{state_label(self.state)}]里找不到锚点 {name}；"
                "为避免点到不知名的位置，已安全停止"
            )
        return match

    def observe_page(self, screen: np.ndarray) -> Optional[KnightsDonationState]:
        """按 evidence 页面组合认出当前是哪一页；认不出返回 None。

        判定顺序即 ``_PAGE_STATES``（弹窗在前）。互斥性实测表见
        ``evidence/knights_donation.py`` 的模块 docstring。
        """
        profile = self.templates.evidence
        flags = {key: self._locate(screen, key) is not None for key in profile.atoms}
        for page_key, state in _PAGE_STATES:
            if profile.page(page_key).evaluate(flags) is EvidenceState.SAFE:
                return state
        return None

    # ---- 动作构造 ----

    def _confirm_page(self, page: str) -> None:
        """登记「视觉确认我现在站在哪一页」，供主循环对账转场契约。

        ⚠️ **只在 ``next_action`` 开头、按 ``observe_page`` 的结果写**，
        不在 ``_action`` 里写。区别在「本帧没有动作」的分支上（例：每周任务
        已经没得领了 → 直接收工）。那种分支不会调用 ``_action``，如果靠
        ``_action`` 来写，页面标识就会**停在上一个动作的来源页**，主循环于是
        认为「上一个转场没成功」，把同一个动作再点一遍。
        """
        self._confirmed_page = page

    def _action(
        self,
        name: str,
        *,
        point: tuple[int, int],
        source_page: str,
        reason: str,
        target_pages: tuple[str, ...] = (),
        in_page_evidence: str = "",
    ) -> KnightsDonationAction:
        return KnightsDonationAction(
            name=name,
            point=point,
            source_page=source_page,
            target_pages=target_pages,
            in_page_evidence=in_page_evidence,
            reason=reason,
        )

    # ---- 各页决策 ----

    def _at_guild_home(self, screen: np.ndarray):
        # 骑士团活动入口不依赖红点；即使无可做事项也按各环节证据正常结束。
        entry = self._required(screen, "activity_entry")
        return self._action(
            "open-activity",
            point=entry.center,
            source_page=state_label(KnightsDonationState.GUILD_HOME),
            # 三个落点都是合法的：活动界面上次停在哪一页，这次就还停在哪一页。
            target_pages=(
                state_label(KnightsDonationState.RESOURCE_SUPPORT),
                state_label(KnightsDonationState.WEEKLY_TASKS),
                state_label(KnightsDonationState.ACTIVITY_PANEL),
            ),
            reason=f"骑士团主页「骑士团活动」图标（中心={entry.center}），有没有红点都进去",
        )

    def _at_activity_panel(self, screen: np.ndarray):
        tab = self._required(screen, "tab_resource_support")
        return self._action(
            "open-resource-tab",
            point=tab.center,
            source_page=state_label(KnightsDonationState.ACTIVITY_PANEL),
            target_pages=(state_label(KnightsDonationState.RESOURCE_SUPPORT),),
            reason="在骑士团活动界面但页签没认出来，先切到「资源支援」",
        )

    def _support_candidates(self, screen: np.ndarray) -> list[Match]:
        """整列里**所有**绿色「支援N个」按钮，按分数从高到低。

        为什么不能只取最高分那个：一屏可能有多个一模一样的按钮，而业务要逐个点过去。

        分两段取证，缺一不可：

        * **像素给位置**：先按锚点阈值找（这一段的判定与从前一字不差）；不够时再按
          低门槛找候选，容忍尺寸与渲染差异。
        * **文字给身份**：低门槛捞出来的位置必须读出「支援N个」才算这一行。读成别的
          （「本人」、持有数）⇒ 静默跳过；读不出 ⇒ 身份未知，不点，留给
          ``_support_unlabelled_note`` 报出去。这样「漏行」要么被救回、要么被看见。
        """
        atom = self.templates.evidence.atom("support_one_button")
        region, size = self._visual_region(screen, atom.region)
        scan = scan_repeated_templates(
            screen,
            self.templates.support_one_button,
            atom.threshold,
            region=region,
            reference_size=size,
            min_gap=SUPPORT_PEAK_MIN_GAP, prefer_content_view=True,
        )
        if scan.rejection is not None:
            raise UnrecognizedScreen(f"骑士团支援行判据未知：{scan.rejection}")
        if not scan.matches:
            # PC 字形/底板的原图分数可能刚低于门槛。重用同一形状和同一门槛测平滑图。
            scan = scan_repeated_templates(
                screen,
                self.templates.support_one_button,
                atom.threshold,
                region=region,
                reference_size=size,
                min_gap=SUPPORT_PEAK_MIN_GAP,
                mode=MATCH_MODE_SMOOTH, prefer_content_view=True,
            )
            if scan.rejection is not None:
                raise UnrecognizedScreen(f"骑士团支援行判据未知：{scan.rejection}")

        rows = scan_repeated_by_literal(
            screen,
            self.templates.support_one_button,
            region=region,
            reference_size=size,
            passed=scan.matches,
            probe_threshold=SUPPORT_CANDIDATE_PROBE,
            min_gap=SUPPORT_PEAK_MIN_GAP,
            accept=SUPPORT_ROW_LABEL,
            reject_prefixes=SUPPORT_NON_ROW_LABELS,
            label_min_score=SUPPORT_LABEL_MIN_SCORE,
            label_cache=self._support_label_cache,
            prefer_content_view=True,
        )
        if rows.rejection is not None:
            raise UnrecognizedScreen(f"骑士团支援行判据未知：{rows.rejection}")
        if self._content_pixels:
            def reference_matches(matches: tuple[Match, ...]) -> tuple[Match, ...]:
                return tuple(
                    reference for match in matches
                    if (reference := self._reference_match(match)) is not None
                )

            rows = replace(
                rows,
                candidates=reference_matches(rows.candidates),
                rescued=reference_matches(rows.rescued),
                unconfirmed=reference_matches(rows.unconfirmed),
            )
        self._support_unlabelled = list(rows.unconfirmed)
        self._support_rescued = list(rows.rescued)
        for match in rows.unconfirmed:
            if not any(
                abs(match.center[1] - seen.center[1]) <= SUPPORT_ROW_SKIP_TOLERANCE
                for seen in self._support_unlabelled_seen
            ):
                self._support_unlabelled_seen.append(match)
        return list(rows.candidates)

    def _support_unlabelled_note(self) -> str:
        """身份读不出的候选：报出去，别让它静默变成「这行没得支援」。"""
        unlabelled = self._support_unlabelled
        if not unlabelled:
            return ""
        where = "、".join(f"{match.center} 分 {match.score:.2f}" for match in unlabelled[:3])
        return (
            f"；另有 {len(unlabelled)} 处像「支援1个」但读不出按钮文字（{where}），未点击，"
            "需人工看帧"
        )

    def _is_skipped(self, y: int) -> bool:
        if any(
            abs(y - skipped) <= SUPPORT_ROW_SKIP_TOLERANCE for skipped in self.skipped_rows
        ):
            return True
        return any(
            abs(y - submitted) <= SUPPORT_ROW_SKIP_TOLERANCE
            for submitted in self.submitted_rows
        )

    def _request_button_still_alive(self, screen: np.ndarray) -> bool:
        """右上「请求支援」现在还是亮的（= 今天还没请求过）吗？

        仅完整测量可判断亮/灰；无效区域或全黑画面不授权请求，也不记作已请求。
        保持既有真实亮态、灰态和淡入比例门槛。
        """
        region = self.templates.evidence.atom("request_support_button").region
        if self._content_pixels:
            box, size = self._visual_region(screen, region)
            ratio = relative_value_ratio(screen, box, size, percentile=99.9)
            # Match the reference threshold denominator without allocating blank margins.
            if ratio is not None:
                ratio *= (REFERENCE_SIZE[0] * REFERENCE_SIZE[1]) / (size[0] * size[1])
        else:
            ratio = request_button_relative_v(screen, region)
        if ratio is None:
            raise UnrecognizedScreen("骑士团请求支援亮度未知，不能判可点或已请求")
        return ratio >= REQUEST_BUTTON_ALIVE_RATIO

    def _open_weekly_tab(self, screen: np.ndarray, evidence: str):
        """支援这一节收工：不再点任何支援按钮，切到「每周任务」。

        三条来路共用（支援上限满了 / 连点四次推不动 / 提交过但没等到回执），
        只有 ``evidence`` 不同 —— 日志里要能分清是哪一种。
        """
        tab = self._required(screen, "tab_weekly_tasks")
        return self._action(
            "open-weekly-tab",
            point=tab.center,
            source_page=state_label(KnightsDonationState.RESOURCE_SUPPORT),
            target_pages=(state_label(KnightsDonationState.WEEKLY_TASKS),),
            reason=(
                f"支援这一节收工：{evidence} -> 不再点任何支援按钮，直接去做每周任务"
            ),
        )

    def _at_resource_support(self, screen: np.ndarray):
        # 提交过支援、但列表里已找不到那一行的绿按钮（成功变灰/重排）⇒ 回执未明，
        # 只等：不下滑、不新支援、不切每周任务，避免把别的奖励混进这笔回执。
        # 支援关闭且无待确认事务时直接转每周任务。
        if self.support_receipt_pending and self.pending_support_y is None:
            return None
        # 提交过支援又回到列表：同一行如果还是绿色可用按钮，说明这一下被吞了，
        # 按公共口径补点（最多 4 次）；按钮已不在（成功变灰/重排）才记账等回执。
        if self.pending_support_y is not None:
            pending_y = self.pending_support_y
            for candidate in self._support_candidates(screen):
                if abs(candidate.center[1] - pending_y) > SUPPORT_ROW_SKIP_TOLERANCE:
                    continue
                numbers = self._row_numbers(screen, candidate.center)
                if numbers.verdict is not False:
                    # True = 材料不足、None = 读不出：都不能点。
                    continue
                self.pending_support_y = candidate.center[1]
                return self._action(
                    "support-one",
                    point=candidate.center,
                    source_page=state_label(KnightsDonationState.RESOURCE_SUPPORT),
                    target_pages=(
                        state_label(KnightsDonationState.SUPPORT_CONFIRM),
                        state_label(KnightsDonationState.REWARD_POPUP),
                    ),
                    reason=(
                        f"上一笔支援点击被吞（同一行绿色按钮仍在@{candidate.center}），"
                        f"按公共口径补点；{numbers.describe()}"
                    ),
                )
            # 返回列表不等于提交失败；只有支援奖励回执可入账。
            # 已提交行同时记入 submitted_rows，下滑不清；宁可漏支援也不重复提交。
            self.skipped_rows.add(pending_y)
            self.submitted_rows.add(pending_y)
            self.pending_support_y = None
            # 这一笔的回执还没到 ⇒ 回到列表也**只等**：不下滑、不新支援。
            # 真滑动过的行已经不在原来的 y 上，继续按 y 挑只会把同一笔再提交一次。
            return None
        # 待确认事务结算后读取 N/200；超过 170 或无法读取均结束支援环节。
        if self._content_pixels:
            box, size = self._visual_region(screen, SUPPORT_LIMIT_REGION)
            used = read_support_limit_used(screen, region=box, reference_size=size)
        else:
            used = read_support_limit_used(screen)
        if self.support_closed or used is None or used > SUPPORT_LIMIT_STOP_AT:
            if used is None:
                evidence = (
                    "右上角「今日支援上限」读不出已用点数（OCR 无达标读数），"
                    "不点任何支援按钮，直接去做每周任务"
                )
            elif used > SUPPORT_LIMIT_STOP_AT:
                evidence = (
                    f"右上角「今日支援上限」已用 {used}/{SUPPORT_LIMIT_TOTAL}，"
                    f"超过临界值 {SUPPORT_LIMIT_STOP_AT}（再支援一次 +30 会溢出），"
                    "不点任何支援按钮，直接去做每周任务"
                )
            else:
                evidence = "本轮的支援按钮连点 4 次都没推进过（当时没读到上限点数）"
            return self._open_weekly_tab(screen, evidence)
        # 每日请求一次；相对亮度确认可用性，灰态不得点击。
        # 请求额度用完不影响支援其他成员。
        request_note = ""
        if not self.request_done:
            button = self._locate(screen, "request_support_button")
            if button is not None:
                if self._request_button_still_alive(screen):
                    return self._action(
                        "request-support",
                        point=button.center,
                        source_page=state_label(KnightsDonationState.RESOURCE_SUPPORT),
                        target_pages=(state_label(KnightsDonationState.REQUEST_POPUP),),
                        reason="资源支援页右上角「请求支援」，每天只能发一次",
                    )
                # 灰态不发请求；仅登记该环节不再执行。
                self.request_done = True
                request_note = "；右上「请求支援」按钮为灰态，跳过本轮请求"
        # 按当前列表重新定位候选，跳过已标记行。
        # 双端统一 OCR；只有明确读出持有 >= 需求才允许支援。
        # 材料不足、读数缺失及本人行均跳过。
        short_rows: list[str] = []
        candidates = self._support_candidates(screen)
        # 候选算完才知道哪些位置读不出身份；救回的行与读不出的行都在这一步定下。
        near_miss_note = self._support_unlabelled_note()
        for candidate in candidates:
            if self._is_skipped(candidate.center[1]):
                continue
            numbers = self._row_numbers(screen, candidate.center)
            if numbers.verdict is not False:
                # True = 明确不足；None = 读不出 —— 两者都不点。
                self.skipped_rows.add(candidate.center[1])
                short_rows.append(numbers.describe())
                continue
            self.pending_support_y = candidate.center[1]
            # 这一下**就是**这笔支援的提交：有的行点完直接发奖（不再弹确认框），
            # 回执记在同一个记号上；弹确认框的行由 ``_at_support_confirm`` 续上。
            self.support_receipt_pending = True
            return self._action(
                "support-one",
                point=candidate.center,
                source_page=state_label(KnightsDonationState.RESOURCE_SUPPORT),
                # 两种落点都合法：有的行直接弹「获得奖励」，有的行先弹确认框。
                target_pages=(
                    state_label(KnightsDonationState.SUPPORT_CONFIRM),
                    state_label(KnightsDonationState.REWARD_POPUP),
                ),
                reason=(
                    f"列表里有可支援的成员（绿色按钮@{candidate.center}，"
                    f"{numbers.describe()}）{self._skipped_note(short_rows)}{request_note}{near_miss_note}"
                ),
            )
        # 当前视口没有通过支援条件的候选时，有界下滑。
        if self.support_scrolls < MAX_SUPPORT_SCROLLS:
            self.support_scrolls += 1
            # 滑动手势会让整列位移 ⇒ 跳过表里的 y 键失效，必须清空（否则会误跳过
            # 刚滑上来的那几行）。
            self.skipped_rows.clear()
            self._support_label_cache.clear()
            tab = self._required(screen, "tab_resource_support")
            return self._action(
                "scroll-support",
                # ⚠️ 这个坐标是**空点**：主循环只认「点击」，滑动由 Runner 的
                # `_after_action_click` 补发。点在「当前已选中的资源支援页签」上，
                # 是这一页里唯一一个点下去一定没有副作用的落点。
                point=tab.center,
                source_page=state_label(KnightsDonationState.RESOURCE_SUPPORT),
                in_page_evidence="列表整体上移（按钮行的 y 坐标变小 / 出现此前不可见的新行）",
                reason=(
                    f"当前视口无通过支援条件的候选，下滑第 {self.support_scrolls}/{MAX_SUPPORT_SCROLLS} 次"
                    f"{self._skipped_note(short_rows)}{request_note}{near_miss_note}"
                ),
            )
        # 4) 支援收尾 ⇒ 去做每周任务。
        tab = self._required(screen, "tab_weekly_tasks")
        return self._action(
            "open-weekly-tab",
            point=tab.center,
            source_page=state_label(KnightsDonationState.RESOURCE_SUPPORT),
            target_pages=(state_label(KnightsDonationState.WEEKLY_TASKS),),
            reason=f"支援扫描次数达到上限，当前无通过条件的候选，切到「每周任务」{self._skipped_note(short_rows)}{request_note}{near_miss_note}",
        )

    def _row_numbers(self, screen: np.ndarray, button_center: tuple[int, int]) -> RowNumbers:
        """双端共用 OCR 读取同行持有量与需求。
        无法读取的字段为 None；digit_glyphs 仅供回归。
        """
        if self._content_pixels:
            frame_geometry.require_render_frame(screen)
            point = frame_geometry.to_render_point(button_center)
            if point is None:
                return RowNumbers(None, None)
            return read_row_numbers_ocr(screen, point, reference_size=frame_geometry.RENDER_SIZE)
        return read_row_numbers_ocr(screen, button_center, reference_size=REFERENCE_SIZE)

    @staticmethod
    def _skipped_note(short_rows: list[str]) -> str:
        """把「这一帧跳过了哪几格」写进动作理由，日志里看得见。"""
        if not short_rows:
            return ""
        return f"；已跳过 {len(short_rows)} 格材料不足或读数不明（{'、'.join(short_rows)}），没点它们"

    def _at_support_confirm(self, screen: np.ndarray):
        """「支援资源 / 确定要支援以下的资源吗?」确认框：点它里面的「支援1个」。

        ⚠️ 这里**不做「按钮是不是灰的」判断**（没有可靠判据）：确认之后到底生效没有，
        靠「获得奖励」回执入账。确认框仍在只说明这一下没生效 —— 与其余动作一样
        由主循环按公共口径重新核对当前动作并补点（5秒间隔、最多4次）；回执到了就换页。
        ``target_pages`` 声明两种可见落点，列表落点本身不证明业务成功或失败。
        材料不足提示转瞬即逝，不用作回执。前置数字判据只是部分覆盖，
        进入确认框不代表数字一定未知。
        """
        button = self._required(screen, "support_confirm_button")
        self.support_receipt_pending = True
        return self._action(
            "confirm-support",
            point=button.center,
            source_page=state_label(KnightsDonationState.SUPPORT_CONFIRM),
            target_pages=(
                state_label(KnightsDonationState.REWARD_POPUP),
                state_label(KnightsDonationState.RESOURCE_SUPPORT),
            ),
            reason="「支援资源」确认框里的「支援1个」，点完才算真的支援",
        )

    def _at_request_popup(self, screen: np.ndarray):
        if self.request_done:
            return None
        if self._locate(screen, "flower_cell_selected") is None:
            flower = self._required(screen, "flower_cell")
            return self._action(
                "select-flower",
                point=flower.center,
                source_page=state_label(KnightsDonationState.REQUEST_POPUP),
                in_page_evidence="该格变成金色选中框（flower_cell_selected 由不命中变命中）",
                reason="在弹窗中选择下级精灵之花",
            )
        confirm = self._required(screen, "popup_confirm")
        self.request_pending = True
        return self._action(
            "confirm-request",
            point=confirm.center,
            source_page=state_label(KnightsDonationState.REQUEST_POPUP),
            target_pages=(state_label(KnightsDonationState.RESOURCE_SUPPORT),),
            reason="提交下级精灵之花请求，等待请求按钮灰态与本人请求行回执",
        )

    def _at_reward_popup(self, screen: np.ndarray):
        title = self._required(screen, "reward_title")
        # 支援链路完成一次 ⇒ 下滑次数账本清零（下一段还能重新往下找）。
        self.support_scrolls = 0
        if self.support_receipt_pending:
            # **收到回执才入账**：这一笔真的支援出去了，笔数 +1、待回执状态清掉。
            self.supported_count += 1
            self.support_receipt_pending = False
        # 看到「获得奖励」就说明刚才那一下**真的生效了** ⇒ 待结算的支援作数，
        # 不要把它记进跳过表（第 0 步只在「回到列表且没弹奖励」时才会记）。
        self.pending_support_y = None
        # 支持成功 ⇒ 这个团员在列表里变成灰勾、整列**重排**（实测）⇒ 跳过表里
        # 那些按 y 记的键全都指到别人头上了，必须清空，否则会误跳过能支援的人。
        self.skipped_rows.clear()
        # 支援成功 ⇒ 列表重排，已提交/已跳过的 y 全部失效。
        self.submitted_rows.clear()
        # 行 y 全变，按钮文字的读数缓存也一起作废。
        self._support_label_cache.clear()
        return self._action(
            "dismiss-reward",
            point=(title.center[0], title.center[1] + REWARD_DISMISS_DY),
            source_page=state_label(KnightsDonationState.REWARD_POPUP),
            target_pages=(
                state_label(KnightsDonationState.RESOURCE_SUPPORT),
                state_label(KnightsDonationState.WEEKLY_TASKS),
            ),
            reason="「获得奖励」弹窗（实机确认点弹窗内任意位置都能关）",
        )

    def _at_weekly_tasks(self, screen: np.ndarray):
        if self._content_pixels:
            box, size = self._visual_region(screen, DOT_ZONES["milestone"])
            raw_dot = find_dot(screen, "milestone", reference_size=size, region=box)
            dot = frame_geometry.to_legacy_point(raw_dot) if raw_dot is not None else None
        else:
            dot = find_dot(screen, "milestone", reference_size=self._REFERENCE_SIZE)
        if dot is not None:
            point = milestone_claim_point(dot)
            return self._action(
                "claim-milestone",
                point=point,
                source_page=state_label(KnightsDonationState.WEEKLY_TASKS),
                in_page_evidence="该档位的角标消失（图标原地变成绿勾，弹窗不出现）",
                reason=f"骑士团点数有可领档位（角标中心={dot}，图标中心={point}）",
            )
        claim = self._locate(screen, "claim_button")
        if claim is not None:
            return self._action(
                "claim-task",
                point=claim.center,
                source_page=state_label(KnightsDonationState.WEEKLY_TASKS),
                target_pages=(state_label(KnightsDonationState.REWARD_POPUP),),
                reason=f"有已完成的每周任务可领（绿色「领取」@{claim.center}）",
            )
        self._finish("每周任务未识别到可领档位角标或领取按钮")
        return None

    def original_closeout_page(self, screen: np.ndarray) -> str | None:
        if (
            self._content_pixels and self.completed_cycles
            and self.observe_page(screen) is KnightsDonationState.WEEKLY_TASKS
        ):
            return state_label(KnightsDonationState.WEEKLY_TASKS)
        return None

    def _finish(self, reason: str) -> None:
        """一轮走完：轮次 +1，主循环据此在 ``max_cycles`` 满足时收工。"""
        self.state = KnightsDonationState.FINISHED
        self.completed_cycles += 1
        self.finish_reason = reason

    # ---- 主循环接口 ----

    def next_action(self, screen: np.ndarray) -> Optional[KnightsDonationAction]:
        page = self.observe_page(screen)
        if page is None:
            # 认不出就不点：把「已确认页面」作废，免得主循环拿过期页面去对账转场契约。
            self._confirmed_page = ""
            raise UnrecognizedScreen(
                f"骑士团捐赠画面[{state_label(self.state)}]未识别"
            )
        if self.request_pending and page == KnightsDonationState.RESOURCE_SUPPORT:
            if (
                self._request_button_still_alive(screen)
                or self._locate(screen, "request_owner") is None
            ):
                self._confirmed_page = ""
                return None
            self.request_pending = False
            self.request_done = True
        self.state = page
        # 「视觉确认我现在站在哪一页」——每帧重写一次（理由见 _confirm_page 的 docstring）。
        self._confirm_page(state_label(page))
        handler = {
            KnightsDonationState.GUILD_HOME: self._at_guild_home,
            KnightsDonationState.ACTIVITY_PANEL: self._at_activity_panel,
            KnightsDonationState.RESOURCE_SUPPORT: self._at_resource_support,
            KnightsDonationState.REQUEST_POPUP: self._at_request_popup,
            KnightsDonationState.SUPPORT_CONFIRM: self._at_support_confirm,
            KnightsDonationState.REWARD_POPUP: self._at_reward_popup,
            KnightsDonationState.WEEKLY_TASKS: self._at_weekly_tasks,
        }[page]
        return handler(screen)

    def preview(self, screen: np.ndarray):
        """稳定确认用的「试算」入口：算完把业务进度**原样还回去**。

        ``next_action`` 会推进 ``request_done`` / ``support_scrolls`` / ``completed_cycles``，
        主循环每帧都会先调 preview 做两帧稳定确认，不还原就会把「一次点击」记成两次。
        """
        snapshot = (
            self.state,
            self.completed_cycles,
            self.request_done,
            self.request_pending,
            self.support_scrolls,
            self.finish_reason,
            self._confirmed_page,
            set(self.skipped_rows),
            set(self.submitted_rows),
            self.pending_support_y,
            self.support_receipt_pending,
            self.supported_count,
            list(self._support_unlabelled_seen),
        )
        try:
            action = self.next_action(screen)
            return action, (self.state, self.completed_cycles)
        finally:
            (
                self.state,
                self.completed_cycles,
                self.request_done,
                self.request_pending,
                self.support_scrolls,
                self.finish_reason,
                self._confirmed_page,
                self.skipped_rows,
                self.submitted_rows,
                self.pending_support_y,
                self.support_receipt_pending,
                self.supported_count,
                self._support_unlabelled_seen,
            ) = snapshot


class KnightsDonationRunner(ModeRunnerBase):
    """骑士团捐赠一次性 Runner（主循环协议见 ``ModeRunnerBase``）。

    ⚠️ 本路线是**第一条**打开 ``_REQUIRE_TRANSITION_CONTRACT`` 的路线：每个动作
    都必须在发出前通过「source_page + 出口验收」的机器校验。
    """

    _MODE_LABEL = "骑士团捐赠"
    # 新路线准入：动作缺声明直接拒发（含空跑）。
    _REQUIRE_TRANSITION_CONTRACT = True
    _TIMEOUT_SECONDS = {
        KnightsDonationState.GUILD_HOME: 45,
        KnightsDonationState.ACTIVITY_PANEL: 45,
        KnightsDonationState.RESOURCE_SUPPORT: 60,
        KnightsDonationState.REQUEST_POPUP: 45,
        KnightsDonationState.SUPPORT_CONFIRM: 45,
        KnightsDonationState.REWARD_POPUP: 45,
        KnightsDonationState.WEEKLY_TASKS: 60,
        KnightsDonationState.FINISHED: 45,
    }
    # 这条路线不打架，没有「已承诺战斗」环节。
    _BATTLE_ENTRY_ACTION = None
    _SETTLED_BATTLE_STATE = None
    # 普通转场按统一重试间隔；同页多档奖励、选中与下滑保留原有节奏。
    _ORDINARY_TRANSITION_ACTIONS = frozenset({
        "open-activity", "open-resource-tab", "open-weekly-tab",
        "request-support", "support-one", "confirm-support", "confirm-request",
        "dismiss-reward", "claim-task",
    })
    _SHORT_RETRY_ACTIONS = frozenset({"select-flower", "claim-milestone", "scroll-support"})
    _SHORT_RETRY_SECONDS = 8.0

    def route_note(self) -> str:
        """汇总巡检结束状态；request_done 可来自开局灰态或本轮请求回执。"""
        if self.runtime.dry_run or self.machine.completed_cycles < 1:
            return ""
        note = (
            "请求支援环节已结束（含开局灰态）；支援与每周任务巡检结束"
            if self.machine.request_done
            else "支援与每周任务巡检结束"
        )
        unseen = getattr(self.machine, "_support_unlabelled_seen", ())
        if unseen:
            where = "、".join(f"{match.center} 分 {match.score:.2f}" for match in unseen[:3])
            note += f"；另有 {len(unseen)} 处像支援按钮但读不出文字（{where}），未点击"
        return note

    def __init__(
        self,
        machine: KnightsDonationStateMachine,
        runtime: Runtime,
        *,
        sleep: Callable[[float], None] = default_sleep,
        poll_seconds: float = 1.0,
        recovery_gate: RecoveryGate | None = None,
    ) -> None:
        super().__init__(
            machine,
            runtime,
            sleep=sleep,
            poll_seconds=poll_seconds,
            recovery_gate=recovery_gate,
        )

    def _state_label(self, state: KnightsDonationState) -> str:
        return state_label(state)

    def _action_retry_seconds(self, action_name: str) -> float:
        if action_name in self._SHORT_RETRY_ACTIONS:
            return self._SHORT_RETRY_SECONDS
        return super()._action_retry_seconds(action_name)

    def _after_action_click(self, action: KnightsDonationAction) -> None:
        """``scroll-support`` 的点击是**空点**，真正的下滑在这里补发。

        为什么不让状态机直接滑：主循环的动作通道只有 ``runtime.click``，
        状态机里做 I/O 又会被 ``preview()`` 每帧重放一遍（滑动会连发几十次）。
        所以走「动作带一个没有副作用的落点 + 这里补手势」。
        """
        if action.name != "scroll-support":
            return
        self.runtime.swipe(
            SUPPORT_SWIPE_START,
            SUPPORT_SWIPE_END,
            SUPPORT_SWIPE_DURATION_MS,
            "knights-support-scroll",
        )

    def _on_action_exhausted(self, action: KnightsDonationAction, screen) -> bool:
        """动作耗尽后的处理：支援环节关闭，其他动作保存诊断并收尾。

        support-one 耗尽时返回 False，允许基类原地重新决策一次；
        无待确认事务时转每周任务，不返回大厅重新进入。
        若仍是同一动作，基类 _self_heal_used 禁止再次耗尽重试额度。
        """
        if action.name == "support-one":
            self.machine.support_closed = True
            self.runtime.log(
                f"模式={self._MODE_LABEL} 支援=连点 4 次没能推进"
                " -> 结束支援这一节，接下来直接去做每周任务（不再点任何支援按钮）"
            )
            return False
        diagnostic = self.runtime.save_diagnostic(f"knights_{action.name}_stuck", screen)
        self._save_failure_diagnostic(
            diagnostic,
            screen,
            action=action,
            attempt=4,
            conclusion=f"动作 {action.name} 连续 4 次未能看到出口证据",
        )
        self.runtime.log(
            f"模式={self._MODE_LABEL} 停止=动作[{action.name}]连续 4 次未观察到出口证据 "
            f"现场={diagnostic}"
        )
        return True

    def _log_cycle_completed(self) -> None:
        reason = getattr(self.machine, "finish_reason", "")
        self.runtime.log(
            f"模式={self._MODE_LABEL} 状态=完成一遍 "
            f"cycles={self.machine.completed_cycles} 结论={reason or '已走完出口'}"
        )

    def _decision_hint(self, action_name: str, state: KnightsDonationState) -> str:
        return ""


# ---- 开局接力 ----
# 契约与三道卡点见 docs/TRANSITION_CONTRACTS.md「接力契约」那一节。



def detect_resume_point(
    machine: "KnightsDonationStateMachine",
    screen: np.ndarray,
) -> Optional[ResumePoint]:
    """骑士团捐赠开局接力：认出人停在哪一页就就地接管。

    **判据与运行期同源** —— 直接调状态机自己的 ``observe_page``，不另定一套阈值、
    不加新锚点。这条路线的页面识别是**纯锚点**（`evidence` 页面组合，不依赖状态机
    上下文），所以开局只有一帧也判得出来；这正是它比 `hero_synthesis` 好做的地方
    （后者要靠 `transmit_phase` 这类上下文分页，而接力只有一帧）。

    **不拨状态**（``state`` 恒为 None，照 `shop_refresh` 的做法）：本状态机**每一帧都从
    画面重判页面**（见 `KnightsDonationStateMachine` 的类 docstring），拨了下一帧就被覆盖，
    留着只会制造「日志说拨到了 A、实际画面是 B」的假象。

    落在**骑士团主页**时额外给 ``entry``：那一页在导航链上（大厅 → 骑士团主页），
    从这里接着导航能省掉一次「进入骑士团」的点击。

    ⚠️ 人停在**大厅**上时返回 None（``activity_entry`` 在骑士团主页上，大厅上不成立）⇒
    照旧走「回大厅 → 进骑士团」，与接力挂上之前的行为完全一致。
    """
    return observe_page_probe(
        machine,
        screen,
        resumable=_RESUMABLE_STATES,
        entry_page=KnightsDonationState.GUILD_HOME,
        entry=KNIGHTS_GUILD_HOME_PAGE,
        label=state_label,
    )
