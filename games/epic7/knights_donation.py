"""骑士团捐赠路线：请求支援、资源支援与每周任务，具体游戏逻辑见
``docs/maintenance/knights_donation.md``。

- 进入骑士团活动不依赖大厅红点；请求支援每天一次，按相对亮度判断可用性，
  先确认花格选中。曾见灰按钮仍以 0.9846 命中形状，故不能只用模板分数判可用。
- 支援按钮在材料不足、达到上限时仍可能保持绿色；数字读数见 ``knights_support_digits``。
  只对明确读出「持有≥需求」的行提交；读不出就跳过（不 fail-open）。本人行缺少需求文字。
  上限读「已用 N/200」，N>170 收工；读不出也跳过整个支援环节。模拟器与 PC 统一走 OCR。
- 支援列表会重排，点击点取当前画面匹配中心。支援可以直接弹奖励或先进入确认框，
  两种路径均需等待业务回执。列表返回不等于提交失败；回执不明时禁止新支援、滚动、切页，
  不重发不可逆动作。只在收到支援奖励时入账，待确认状态不得被每周任务奖励污染。
- 材料不足提示一闪而过，不能把没有捕获到提示当作成功证据。同行跳过记录与已提交记录
  职责不同；具体执行及超时见状态机和 Runner，正反例见对应测试。
- 每周任务领取同样依赖当前画面，不能沿用列表变动前的坐标。
"""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import re
from subprocess import TimeoutExpired
from time import sleep as default_sleep
from typing import Callable, Optional

import numpy as np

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
from auto_game_unified.core.runtime import ManualStop, PurchaseReceiptUnclear, Runtime
from auto_game_unified.games.epic7.evidence.common import EvidenceState
from auto_game_unified.games.epic7.evidence.knights_donation import (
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

# 开局接力能落脚的页面。
#
# ⚠️ 另外四处**刻意不接力**，理由分三种：
#   1. ``support_confirm``（支援资源确认框）/ ``request_popup``（请求支援）点下去
#      **不可逆** —— 前者消耗材料、后者花掉当天唯一一次请求额度。接力到那一页
#      等于**助手替你按下不可逆的确认**。``arena`` 的「买票弹窗压住的队伍页」就是这么
#      用 ``no_ticket`` 显式排除的（见 docs/RESUME_COVERAGE.md）。
#   2. ``reward_popup``（获得奖励）虽然可逆，但它的判据 ``reward_title`` **不排他**：
#      2026-09-24 全库 226 张扫描实测，``epic7_hero/reward_popup.png`` 与
#      ``epic7_story/bonus_reward.png`` 都能让它命中 ⇒ 接力过去会在**别的路线的弹窗上**
#      按骑士团弹窗的坐标点一下。要接它得先补排他锚点、重跑扫描。
#   3. ``activity_panel``（活动界面兜底页）没有**正例**：同一次扫描里自家 11 张夹具
#      没有一张判成它（因为它们都能被更具体的页认出来）。判据没在真帧上验证过就不接。
#
# ⚠️ 而弹窗**本来也不需要接力**：返回大厅那一下 Back 会先关掉它（=取消），下一帧
# 人就落在底页上，探针在那一刻就地接管 —— 效果一样，还更安全。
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

# ---- 「漏行」是怎么修的（2026-12-08，第二版）----------------------------------
#
# 缺陷：这一页每行的按钮本来是**逐行按像素分认出来再点的**，认几行就点几行。某一行
# 的按钮没过阈，那一行就被当成「这行没有可支援的」，**漏支援且无人知晓** ——
# 变量行数的列表没法用固定行数对账（同页还有「本人」灰按钮与「已满」勾，本就不该点）。
#
# 为什么不能靠"报一声"收工：报一声只是把问题挪到人眼，机器人该点还是没点。
#
# 修法：**行身份改由文字判定，像素只负责给位置**。
#   ① 像素按低门槛（0.55）找「可能有按钮」的位置 —— 这一步容忍尺寸/渲染差异；
#   ② 对每个位置读出按钮上的字：读出「支援1个」就是可支援行（即使像素没过 0.80
#      也照样点）；读出别的东西（「本人」、持有数）就不是这一行，静默跳过；
#      读不出 ⇒ 身份未知，不点，写进日志与动作理由供人工核对。
# 实测（同一帧同一行，2026-12-08）：把按钮缩到 0.90 时像素分从 0.928 掉到 0.569
# （连近失带都出局），而文字仍读出「支援1个」；模糊 σ=2.0 时像素 0.803、文字正常。
# 文字标定的门槛沿用项目既有 OCR 口径 0.62（``find_exact_text`` 同值）。
SUPPORT_CANDIDATE_PROBE = 0.55
SUPPORT_ROW_LABEL = "支援1个"
SUPPORT_LABEL_MIN_SCORE = 0.62
# 明确的「不是支援行」：本人行写「本人」，已满行旁边写「持有：N」。
# ⚠️ 只有**读成这几种已知非支援标签**才静默跳过；读成别的字（如「支覆1个」这类
# 误读）一律算身份未确认 —— 否则一次误读就会把真按钮静默漏掉，正是要修的这个病。
SUPPORT_NON_ROW_LABELS = ("本人", "持有", "已满")

# ---- 「请求支援」今天已经用过 ⇒ 按钮变灰（2026-09-25 用户实跑撞上）----
#
# 事故：当天第二次运行时「请求支援」已经用掉了、按钮**变灰**，但——
# ⚠️ **模板分认不出来**：``TM_CCOEFF_NORMED`` 对亮度缩放不敏感，而变灰只是文字亮度变了、
# 字形一模一样 ⇒ 灰帧上模板仍得 **0.9846**（能点帧 1.0000，只差 0.015）。
# 于是程序照点，页面当然不变 ⇒ 每次白等 ``REQUEST_POPUP`` 的 42 秒转场超时 × 4 次
# ⇒ ``停止=动作[request-support]连续 4 次未生效``，整条路线提前收工。
#
# 所以判据只能看**亮度**；而**绝对亮度会被页面淡入骗**（world_boss 2026-09-23 已踩过：
# 绝对阈值 ``V>=90`` 在整屏压暗到 50% 时自己塌掉，把「还有次数」误判成「次数用完」）
# ⇒ 这里用**相对亮度**：按钮区域 V 的 99.9 分位 ÷ **整幅画面** V 的均值。
#
# 实测（``runtime_logs/_probe_request_fade.py``，9 张真帧；并把同一帧乘亮度系数
# 1.0/0.8/0.6/0.5/0.4/0.3 模拟淡入，全程几乎不动）：
# - **能点**（5 张，褐底与深蓝底两种外观）：**2.321 ~ 2.347**
# - **已灰**（4 张，含用户当天实跑帧）：**1.195 ~ 1.215**
# 两侧差 1.9 倍 ⇒ 阈值 1.70，两边各留约 40% 余量。**改这个数前先重跑那个探针。**
#
# ⚠️ 另一条死路（记下来免得再试）：比「能点模板」与「灰模板」谁分高 —— 两者形状相同，
# CCOEFF 把亮度差归一化掉了，分数几乎一样，分不开。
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


# ---- 「今日支援上限」满没满（2026-09-26 补的**画面判据**）----
#
# 以前这条只能靠「``support-one`` 连点 4 次推不动」倒推，日志里写的是**推测**：
# 「多半是今日支援上限已满」。两处代价（2026-09-25 实跑都撞上了）：
#   ① 一天里第二次跑捐赠，又要白点 4 次、再恢复导航一次，才得出同一结论；
#   ② 「没推进」也可能是别的原因（点丢了 / 那一行真的吃不下），却一律写成「上限满了」。
#
# 现在直接读右上角那一行「今日支援上限 N/200」的**数字本身**：
# 整串当一张模板匹配（用户 2026-09-26 定的做法），命中「200/200」= 满了。
#
# 模板来源：2026-09-25 21:38 那次实跑的现场帧
# （``runtime_diagnostics/epic7_knights_donation/20260925_213803_468044_knights_support-one_stuck.png``，
# 就是 support-one 推不动的那一帧，右上角正是 200/200）。裁框由字形探针定位：
# 7 个字形落在画布 x 1244..1350、y 199..221。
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

# ---- 上限读数：已用 N/200，按 N 判断（2026-12-07 拍板）----
# 整串模板只能认「满」这一个点；180/200 这种「再加 30 就溢出」的状态认不出。
# 9 张夹具的 OCR 实测：全部读出 N/200，置信度 0.74~0.86（见回归测试）。
# 判定口径：已用 > 170 收工（170 时再支援一次 +30 正好到上限，仍可做）。
SUPPORT_LIMIT_TOTAL = 200
SUPPORT_LIMIT_STOP_AT = 170
SUPPORT_LIMIT_PATTERN = re.compile(rf"([0-9]{{1,3}})/{SUPPORT_LIMIT_TOTAL}")


def read_support_limit_used(
    screen: np.ndarray,
    *,
    region: tuple[int, int, int, int] = SUPPORT_LIMIT_REGION,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
) -> Optional[int]:
    """读右上角「今日支援上限」的**已用点数 N**（``N/200`` 里的 N）。

    认不出（被弹窗盖住、淡入、分辨率不符）返回 ``None`` —— 调用方必须据此
    **跳过整个支援环节**（2026-12-07 拍板，不再退回「照旧点」）。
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
    # 右上角「今日支援上限 200/200」的**整串**外观：历史回归判据的正例来源。
    # 主流程 2026-12-07 起改用 ``read_support_limit_used`` 读数字，此模板只保留供
    # 历史用例回溯；判据细节见 ``support_limit_full``。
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
    ) -> None:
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
        # ⚠️ 「这一格别再点了」的跳过表（记按钮中心的 y）。**两条来路共用**：
        #   ① **点之前**读出「持有 < 需求」（材料不足，2026-09-25 补的前置判据）⇒ 没点；
        #   ② 点过但回到列表页没等到「获得奖励」⇒ 那一下没生效。
        # 实测（用户 2026-09-24 确认）：团员要的材料我持有不足时，确认框点完行不会消失、
        # 点数也不涨 —— 游戏只在下方**闪一行小字「材料不足」**，一闪就没（做不成判据，
        # 详见模块 docstring）⇒
        # 必须记住这一行、下一次挑**别的**绿按钮，否则会一直挑到同一行、
        # 四次之后整条路线中止，永远轮不到下面那个能支援的人。
        # ⚠️ **键是绝对 y、只在「列表没动过」时才有效**：支援成功会重排、下滑会
        # 整体移位 —— 这两种情况一发生，旧的 y 就指到**别人**头上了，必须清空
        # （见 ``_at_reward_popup`` 与 `_at_resource_support` 的第 3 步）。
        self.skipped_rows: set[int] = set()
        # 按钮上那行字的读数缓存（键是行的绝对 y；空串表示「读不出」）。
        # 同一行会被逐帧重判，读字很贵，读过就记住；列表一滚动/一重排就清空。
        self._support_label_cache: dict[int, str] = {}
        # 本次判帧里「像支援按钮但读不出身份」的位置，供动作理由报出去。
        self._support_unlabelled: list[Match] = []
        # 本次判帧里「像素没过阈、但文字确认是「支援1个」」被救回来的行。
        self._support_rescued: list[Match] = []
        # 本轮已经点下去、还在等结果的支援（按钮中心的 y）。它表达的是
        # 「这一下到底生效没有」的待结算状态，画面里看不出来。
        self.pending_support_y: Optional[int] = None
        # 这一笔支援的**确认**已经发出去了（「支援资源」确认框里的「支援1个」）。
        # ⚠️ 确认框会一直停在画面上直到服务器回执，而主循环每 8 秒就允许重发同名动作
        # ⇒ 没有这个记号就会**重复提交同一笔支援**（每一下都真扣材料，不可逆）。
        # 收到「获得奖励」或退回列表（没等到回执）才复位，见 ``_at_support_confirm``。
        self.support_submitted = False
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
        # 「支援这一节到此为止」：``support-one`` 连点 4 次都没推进时由 Runner 置上
        # （见 ``_on_action_exhausted``）。置上之后**一个支援按钮都不点**，
        # 进到资源支援页直接切「每周任务」—— 用户 2026-09-25 的要求：
        # 「碰到了捐赠上限，那就跳过这个环节，那就直接到下一步那个每周任务」。
        #
        # ⚠️ 2026-09-26 更正：原注释写「画面里看不出上限满了，只能靠推不动推出来」——
        # 前半句只对了一半：**列表里的绿按钮**确实看不出（照样是绿的、点下去连提示都不弹），
        # 但右上角那一行「今日支援上限 N/200」是清清楚楚的。现在有画面判据
        # ``support_limit_full``，这条标志退化成**兜底**（判据没读到数字时才用得上）。
        self.support_closed = False
        # 收工理由（写进运行日志的「结论=」，认页面时不出来，只在 _finish 里写）。
        self.finish_reason = ""
        self._confirmed_page = ""

    # ---- 视觉判据 ----

    def _locate(self, screen: np.ndarray, name: str) -> Optional[Match]:
        atom = self.templates.evidence.atom(name)
        template = getattr(self.templates, name)
        match = locate_with_fallback(
            name,
            screen,
            template,
            atom.threshold,
            region=atom.region,
            reference_size=atom.reference_size,
            mode=atom.match_mode,
            text=atom.text_fallback,
        )
        # 2026-12-02：文字补救推广到两端（原先是 PC 专属）。
        if match is None and name in ("request_support_button", "popup_title"):
            return confirm_text_template(
                screen, template, atom.region, REQUEST_SUPPORT_TEXT, atom.reference_size
            )
        if match is None and name == "reward_title" and find_exact_text(
            screen, (735, 373, 465, 45), "成功支援，已获得下列的奖励。", atom.reference_size,
        ) is not None:
            return confirm_text_template(
                screen, template, atom.region, "获得奖励", atom.reference_size,
                threshold=atom.threshold,
            )
        # 2026-12-06：每周任务奖励是**另一句**正文（12-06 13:36 现场：点「领取」后
        # 弹「获得奖励」，标题原样 0.78 差 0.02 不过阈，整页因此失识并停下）。
        # `reward_title` 刻意不进文字兜底名单（低通会把「英雄传送奖励」等同款标题
        # 一起抬过阈），所以这里按同一条「正文佐证」的路子补一句：正文精确读到
        # 「完成骑士团每周任务，已发送下列奖励。」才认这颗标题。
        if match is None and name == "reward_title" and find_exact_text(
            screen, (300, 340, 1400, 200), "完成骑士团每周任务，已发送下列奖励。",
            atom.reference_size,
        ) is not None:
            return confirm_text_template(
                screen, template, atom.region, "获得奖励", atom.reference_size,
                threshold=atom.threshold,
            )
        return match

    def _required(self, screen: np.ndarray, name: str) -> Match:
        """拿不到就失败关闭：**绝不猜坐标**。"""
        match = self._locate(screen, name)
        if match is None and name in ("tab_resource_support", "tab_weekly_tasks"):
            atom = self.templates.evidence.atom(name)
            text = "资源支援" if name == "tab_resource_support" else "每周任务"
            match = find_exact_text(screen, atom.region, text, atom.reference_size)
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
        irreversible: bool = False,
    ) -> KnightsDonationAction:
        return KnightsDonationAction(
            name=name,
            point=point,
            source_page=source_page,
            target_pages=target_pages,
            in_page_evidence=in_page_evidence,
            reason=reason,
            irreversible=irreversible,
        )

    # ---- 各页决策 ----

    def _at_guild_home(self, screen: np.ndarray):
        # ⚠️ **不看红点**（用户 2026-09-24 更正）：有没有红点都进。
        # 原先这里以「图标有没有红点」决定进不进、没红点就整条路线结束 —— 已拿掉。
        # 于是「今天其实没事可做」这天也会整条走完：请求支援（若当天还没发）、
        # 支援列表找不到人、下滑两轮、切到每周任务发现没得领，然后正常收工。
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
        """整列里**所有**绿色「支援1个」按钮，按分数从高到低。

        为什么不能只取最高分那个：一屏可能有多个一模一样的按钮，而业务要逐个点过去。

        分两段取证，缺一不可：

        * **像素给位置**：先按锚点阈值找（这一段的判定与从前一字不差）；不够时再按
          低门槛找候选，容忍尺寸与渲染差异。
        * **文字给身份**：低门槛捞出来的位置必须读出「支援1个」才算这一行。读成别的
          （「本人」、持有数）⇒ 静默跳过；读不出 ⇒ 身份未知，不点，留给
          ``_support_unlabelled_note`` 报出去。这样「漏行」要么被救回、要么被看见。
        """
        atom = self.templates.evidence.atom("support_one_button")
        scan = scan_repeated_templates(
            screen,
            self.templates.support_one_button,
            atom.threshold,
            region=atom.region,
            reference_size=atom.reference_size,
            min_gap=SUPPORT_PEAK_MIN_GAP,
        )
        if scan.rejection is not None:
            raise UnrecognizedScreen(f"骑士团支援行判据未知：{scan.rejection}")
        if not scan.matches:
            # PC 字形/底板的原图分数可能刚低于门槛。重用同一形状和同一门槛测平滑图。
            scan = scan_repeated_templates(
                screen,
                self.templates.support_one_button,
                atom.threshold,
                region=atom.region,
                reference_size=atom.reference_size,
                min_gap=SUPPORT_PEAK_MIN_GAP,
                mode=MATCH_MODE_SMOOTH,
            )
            if scan.rejection is not None:
                raise UnrecognizedScreen(f"骑士团支援行判据未知：{scan.rejection}")
        passed = list(scan.matches)

        probe = scan_repeated_templates(
            screen,
            self.templates.support_one_button,
            SUPPORT_CANDIDATE_PROBE,
            region=atom.region,
            reference_size=atom.reference_size,
            min_gap=SUPPORT_PEAK_MIN_GAP,
        )
        if probe.rejection is not None:
            raise UnrecognizedScreen(f"骑士团支援行判据未知：{probe.rejection}")

        rescued: list[Match] = []
        unlabelled: list[Match] = []
        for match in probe.matches:
            if any(abs(match.center[1] - row.center[1]) < SUPPORT_PEAK_MIN_GAP for row in passed):
                continue
            label = self._support_row_label(screen, match.center)
            if label == SUPPORT_ROW_LABEL:
                rescued.append(match)
            elif label is not None and label.startswith(SUPPORT_NON_ROW_LABELS):
                # 读成「本人」「持有：N」「已满」⇒ 这一行本就不该支援，静默跳过。
                continue
            else:
                # 读不出、或读成一个既不是支援也不是已知非支援的字（多半是误读）：
                # 身份未确认 ⇒ 不点，报出去，绝不静默当成「这行没得支援」。
                unlabelled.append(match)
        self._support_unlabelled = unlabelled
        self._support_rescued = rescued
        return [*passed, *rescued]

    def _support_row_label(self, screen: np.ndarray, center: tuple[int, int]) -> str | None:
        """读出这一行按钮上写的字；读不出返回 None。

        只裁按钮本体（模板尺寸）—— 同一列上方还有「持有：N」，裁进来说明取错了地方。
        按行 y 缓存：同一行在一屏里会被逐帧重判，没必要反复花钱读字；列表滚动后清空
        （``_at_resource_support`` 的下滑分支负责）。
        """
        cached = self._support_label_cache.get(center[1])
        if cached is not None:
            return cached if cached != "" else None
        template = self.templates.support_one_button
        height, width = template.shape[:2]
        left, top = center[0] - width // 2, center[1] - height // 2
        if left < 0 or top < 0:
            return None
        patch = screen[top:top + height, left:left + width]
        if patch.shape[0] != height or patch.shape[1] != width:
            return None
        try:
            hits = _read_region(patch.tobytes(), patch.shape)
        except Exception:  # noqa: BLE001 - 读字失败按「读不出」处理，不许影响判据
            return None
        for text, score, _center in hits:
            if score < SUPPORT_LABEL_MIN_SCORE:
                continue
            self._support_label_cache[center[1]] = text.strip()
            return text.strip()
        self._support_label_cache[center[1]] = ""
        return None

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
        # 0') 支援这一节已经收工 ⇒ **一个按钮都不点**，直接切「每周任务」。
        #
        #    触发场景（2026-09-25 晚实跑）：右上角「今日支援上限 200/200」满了，
        #    列表里的绿按钮却**照样是绿的**、点下去什么都不发生 ⇒ ``support-one``
        #    连点 4 次推不动 ⇒ Runner 置上 ``support_closed``，主循环**原地**重新
        #    决策一次（不再回大厅重新导航）。重新决策落到这一页时就在这里掉头：
        #    支援不做了，但**每周任务照做**（这正是用户要的「跳过这一节，走下一步」；
        #    改了之前会整条路线收工、把每周任务一起丢掉）。
        #    ② 另外一路**不进这页**也能收工：右上角「今日支援上限 200/200」是**看得见的**
        #    画面证据（2026-09-26 补的判据 ``support_limit_full``）。它比「推不动」更早、
        #    也更准 —— 后者只是症状，前者是原因。两条来路在日志里**分开写**，不混。
        # ⚠️ 回执未明 ⇒ **先处理待确认状态，再决定要不要切页**。上限满了也一样：
        # 这一笔的「获得奖励」还没到，先切到每周任务去领奖，下一笔奖励就会混进来
        # 被当成这笔支援的回执（2026-11-30 复验）。不下滑、不新支援，只等回执；
        # 一直等不到就由状态超时收尾，保留待确认状态。
        if self.support_receipt_pending and self.pending_support_y is None:
            return None
        # 0) 回到列表不代表提交失败或材料不足。保留已提交行及待确认状态；
        #    只有获得奖励回执才允许入账，回执未明时不选择下一行。
        #
        #    ⚠️ 2026-11-30 返工：这一行还要记进 ``submitted_rows``（**下滑不清**）。
        #    跳过表按 y 记，下滑一次就整张清掉（y 会指到别人头上，清空是对的），
        #    于是「点第一行 → 跳过 → 下滑 → 又点回第一行」每一下都真扣材料。
        #    已提交过的行不随下滑失效：列表没动时它指的还是同一行；真的滑动了，
        #    最多是少支援下面一个团员（宁可漏一个，也不重复提交同一笔）。
        if self.pending_support_y is not None:
            self.skipped_rows.add(self.pending_support_y)
            self.submitted_rows.add(self.pending_support_y)
            self.pending_support_y = None
            # ``support_submitted`` 只挡「确认框还挂在画面上时的重复提交」，
            # 回到列表就说明这一笔的确认阶段结束了 ⇒ 复位，下一行才提交得出去。
            # 是否入账由 ``support_receipt_pending`` 决定：没收到回执就一直挂着，
            # 迟到回执到达时仍然只入账一次。
            self.support_submitted = False
            # 这一笔的回执还没到 ⇒ 回到列表也**只等**：不下滑、不新支援。
            # 真滑动过的行已经不在原来的 y 上，继续按 y 挑只会把同一笔再提交一次。
            return None
        # 0') 待确认已结算，才看这一节要不要收工。
        # 2026-12-07 拍板：直接读「已用 N/200」，N > 170（再加一次 30 会溢出）就收工；
        # 读不出不再当作没满照旧点，而是跳过整个支援环节，避免白点 / 误烧材料。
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
        # 1) 每天一次的「请求支援」。同一次运行里只做一次。
        #
        #    ⚠️ 还要看**今天是不是已经请求过了**（2026-09-25 用户实跑撞上）：额度用完
        #    按钮会**变灰**，但形状没变 ⇒ 模板照样命中（灰帧 0.9846）⇒ 照点的话页面不变、
        #    每次白等 42 秒转场超时 × 4 次、整条路线提前收工。变灰只体现在**亮度**上，
        #    判据见 ``request_button_relative_v``。
        #    这一步跳过时**不影响**「支援别人」—— 列表里的绿按钮跟这个额度无关，
        #    当天第二个运行照样有人可以支援（用户那次现场就是这样）。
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
                # 今天已经请求过了 ⇒ 只把账记上、往下走去支援别人，**绝不点它**。
                self.request_done = True
                request_note = "；今天已经请求过支援了（右上「请求支援」是灰的），跳过请求这一步"
        # 2) 支援别人。列表会重排，所以每轮都在整列里重新认绿色按钮；
        #    已经判定「吃不下」的行跳过，去点下一个。
        #
        #    前置判据：点之前先读这一行的「持有：N」与按钮上的「支援 M 个」。
        #    只有**明确读出 N ≥ M** 才点；``N < M``（材料不足）与读不出（``None``）
        #    都不点 —— 2026-12-07 拍板不再 fail-open：读不出说明判据没拿到证据，
        #    此时点下去可能白烧材料或撞「本人」行，代价高于漏支援一次。
        #    模拟器与 PC 统一走 ``read_row_numbers_ocr``，不再分两套读数。
        #    本人行（按钮写「本人」）需求读不出 ⇒ 跳过，与旧 PC 分支行为一致。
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
                # 点下去就是真实支援（有的行直接发奖、有的行弹确认框）⇒ 不可逆：
                # 来源页没变也不许补点，否则同一笔会被提交两次。
                irreversible=True,
            )
        # 3) 视口内没有可点的 ⇒ 可能一屏放不下，下滑再看（有界）。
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
                    f"视口内没有可支援的成员，下滑第 {self.support_scrolls}/{MAX_SUPPORT_SCROLLS} 次"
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
            reason=f"已经没有可支援的成员了，切到「每周任务」{self._skipped_note(short_rows)}{request_note}{near_miss_note}",
        )

    def _row_numbers(self, screen: np.ndarray, button_center: tuple[int, int]) -> RowNumbers:
        """读这一行的「持有：N」与按钮「支援 M 个」（读不出时两侧是 None）。

        2026-12-07 起模拟器与 PC 统一走 OCR；旧字模不再参与决策，
        模板里的 ``digit_glyphs`` 仍加载只是为历史回归留证。
        """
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
        靠「获得奖励」回执入账；未见回执不能认定失败，也不能重发。
        ``target_pages`` 声明两种可见落点，列表落点本身不证明业务成功或失败。
        材料不足提示转瞬即逝，不用作回执。前置数字判据只是部分覆盖，
        进入确认框不代表数字一定未知。
        """
        # 这一笔已经提交过、确认框还挂在画面上（服务器还没回执）⇒ 只等，不再点。
        # 「支援1个」点一下就真的支援出去了，重复点 = 重复扣材料，且无法撤销。
        if self.support_submitted:
            return None
        button = self._required(screen, "support_confirm_button")
        self.support_submitted = True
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
            # 点一下就真的支援出去（扣材料、不可逆）⇒ 主循环不许因为「还在这一页」
            # 就重发一次；回执没来就等超时失败，保留现场。
            irreversible=True,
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
                reason="在弹窗里选「下级精灵之花」（每天固定选它，永远不会缺）",
            )
        confirm = self._required(screen, "popup_confirm")
        self.request_pending = True
        return self._action(
            "confirm-request",
            point=confirm.center,
            source_page=state_label(KnightsDonationState.REQUEST_POPUP),
            target_pages=(state_label(KnightsDonationState.RESOURCE_SUPPORT),),
            reason="弹窗底部「请求支援」，发出即消耗今天的唯一一次额度",
            irreversible=True,
        )

    def _at_reward_popup(self, screen: np.ndarray):
        title = self._required(screen, "reward_title")
        # 支援链路完成一次 ⇒ 下滑次数账本清零（下一段还能重新往下找）。
        self.support_scrolls = 0
        if self.support_receipt_pending:
            # **收到回执才入账**：这一笔真的支援出去了，笔数 +1、待回执状态清掉。
            self.supported_count += 1
            self.support_receipt_pending = False
        self.support_submitted = False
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
        self._finish("每周任务已经没有可领的点数档位和可领的任务了")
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
        if self.request_pending:
            if (
                page != KnightsDonationState.RESOURCE_SUPPORT
                or self._request_button_still_alive(screen)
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
            self.support_submitted,
            self.support_receipt_pending,
            self.supported_count,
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
                self.support_submitted,
                self.support_receipt_pending,
                self.supported_count,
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
    # 动作重试窗口。默认 45 秒是给「换页」定的；本路线这几个动作要么是**弹窗内的一步**
    # （点完立刻能看出生效没有），要么是**同页领奖**（点完原地变灰），
    # 用 45 秒纯属白等 —— 这正是 world_boss 记过的「领奖干等 40 多秒」那一类。
    _SHORT_RETRY_ACTIONS = frozenset(
        {
            "select-flower",
            "support-one",
            "confirm-support",
            "claim-milestone",
            "claim-task",
            # 下滑是**同一个动作名连发两次**（账本上限 2 次），第二次点击会走「同名动作
            # 等待重试窗口」那条路；用默认 45 秒就是白等 45 秒。它没有「点了没生效」
            # 的补救动作（滑不动也会照账本往下走），所以短窗口没有副作用。
            "scroll-support",
        }
    )
    _SHORT_RETRY_SECONDS = 8.0

    def route_note(self) -> str:
        """给每日任务结算用的一句话结论。

        这条路线没有「支援成功几行 / 领了几个档位」的累计计数：状态机每帧会试算
        动作，在那里加计数必须同步改预览快照。宁可只报由收工判据保证的结论，
        也不编一个看着像真的数字。
        """
        if self.runtime.dry_run or self.machine.completed_cycles < 1:
            return ""
        if self.machine.request_done:
            return "下级精灵之花已请求；逐行支援与每周任务奖励已处理"
        return "逐行支援与每周任务奖励已处理"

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

    def run(self, max_cycles: Optional[int] = None) -> int:
        try:
            return super().run(max_cycles)
        except (ManualStop, PurchaseReceiptUnclear):
            raise
        except (RuntimeError, TimeoutExpired) as error:
            if self.machine.request_pending:
                raise PurchaseReceiptUnclear(
                    f"骑士团请求支援已提交，回执未明，保留现场核对；{error}"
                ) from error
            raise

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
        """点 4 次都推不动：**支援这一节与别的动作处理不同**。

        ⚠️ 原注释写着「支撑到上限时列表里的绿按钮会自己变灰（同一玩家一天只能支援
        一次），所以绿色按钮一直点不动 = 真的出了问题」—— 这条假设 **2026-09-25 晚
        被实跑证伪**：那时右上角「今日支援上限 200/200」已经满了，而列表里的绿按钮
        **照样是绿的**、点下去什么都不发生（游戏连提示都不弹）。
        旧行为是返回 True 就地收尾 ⇒ **整条路线提前结束**，后面的「每周任务」领奖
        跟着一起丢掉。

        所以 ``support-one`` 推不动时：置上「支援这一节收工」，返回 False 交给
        ``run()`` 去给一次「换个办法」的机会 —— 主循环**原地**重新决策一次，
        状态机在资源支援页看到那个标志就把流程推进到「每周任务」。
        代价为零（不用再回大厅重新导航那二十几秒），
        换回的是「这一天的每周任务照做」。

        ⚠️ 2026-09-26 更正：这段注释原来写的是「返回 False 放行走**恢复导航**
        （回大厅重新导航再回来）」。用户当天拍板「回家就是结束，不可能再回到
        这个任务」⇒ ``runner_base`` 那条「回大厅重新导航然后接着跑」整段删掉，
        改成**原地**让路线重新决策一次。这条路线要的语义没变，只是少绕一趟大厅。

        ⚠️ 「换个办法」**只给一次**（``runner_base._self_heal_used``）：重新决策
        如果还是 ``support-one`` 本身，主循环立刻收手，**不会**再多点 4 次。

        其它动作推不动 ⇒ 维持原样（优雅收尾）：那才是真的出了问题。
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
            f"模式={self._MODE_LABEL} 停止=动作[{action.name}]连续 4 次未生效 "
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
