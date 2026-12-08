"""社区签到与兑换状态机。

大厅至网页活动列表使用横屏通道；进入 H5 后由 core/portrait.py 的竖屏通道接管。
attach_dual_channel 按方向分派 Runtime 的输入与取图接口；退出须确认横屏。
community_pages 提供页面证据，community_numbers 提供数字读数。
固定坐标见本模块常量；动态正文、未点赞按钮和底部绿色兑换按钮按当前帧定位。
详情与确认页绿色按钮中心标定相差 49px，不能跨页复用坐标。

生产任务为签到、浏览三篇、分享一次，已完成项跳过。点赞机制保留但不在生产清单。
每轮连续执行任务规定次数，再回我的任务核对已完成按钮；不以点击或进度猜测
完成。未完成及中途退出的轮次均计入有界重试；再次进入信息流会回到顶部。
正文位置随卡片内容变化，禁止把固定搜索起点当作点击点。

兑换按配置与商品限购执行。确认提交一次后冻结其他业务动作，等待成功提示及同商品
限购计数更新；确认按钮缺失或变暗不能证明失败，不重发、不回大厅。
回执不明抛 PurchaseReceiptUnclear 保留现场，停止整轮。
签到延迟不能用短时画面不变判断失败；连续未知及超时按状态机门槛处理。
现行流程、安全约束与待验证范围见 docs/maintenance/community_checkin.md。
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from time import sleep as default_sleep
from typing import Any, Callable, Optional, Sequence

import cv2
import numpy as np

from auto_game_unified.core.portrait import (
    PORTRAIT_CANVAS,
    OrientationError,
    PortraitChannel,
)
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import (
    ManualStop,
    PurchaseReceiptUnclear,
    ResourceExhausted,
    Runtime,
)
from auto_game_unified.core.window import Epic7Window
from auto_game_unified.games.epic7 import community_pages as pages
from auto_game_unified.games.epic7.community_numbers import Readout, read_pair
from auto_game_unified.games.epic7.preview_state import restore as restore_state
from auto_game_unified.games.epic7.preview_state import snapshot as snapshot_state
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.runner_base import NOT_STABLE, ModeRunnerBase

# 竖屏基准画布坐标；横屏入口另行注明。

FEED_SEARCH = (181, 92)
#: 信息流关闭控件，退出整个社区。各页关闭位置见 _EXIT_CLOSE_POINTS。
FEED_CLOSE = (937, 92)
FEED_ICON_Y = 538
FEED_ICON_SIGNIN = (240, FEED_ICON_Y)
FEED_ICON_EXCHANGE = (438, FEED_ICON_Y)
FEED_TAB_MINE = (925, 1790)

# 签到入口及判据

# 每日签到图标本身为入口；标定点后3/9秒未变，74秒观察到成功弹窗。
# 短时无变化不证明点击无效。
FEED_SIGNIN_CLICK = (240, FEED_ICON_Y)

# 签到颜色标定：彩色未签平均饱和度49.1，灰色已签0.0；门槛20。
# ROI 排除角标，仅取图标本体。
SIGNIN_ICON_BOX = (190, 495, 90, 75)
SIGNIN_ICON_SATURATION = 20.0
# 暗帧图标饱和度也可能为0；正常亮度200+，压暗仅几十，门槛120。
SIGNIN_ICON_MIN_VALUE = 120.0

# 签到成功关闭控件的颜色连通域中心(539,1212)。
SIGNIN_POPUP_CLOSE = (539, 1212)

# 签到决策最多3次，间隔8帧；达到预算后继续等待状态超时。
# 彩色状态持续8帧不足以证明失败，回执可延迟到74秒。
SIGNIN_CLICK_LIMIT = 3
SIGNIN_RETRY_FRAMES = 8

# 连续颜色未知达到预算才停止，不以单帧加载状态判失败。
SIGNIN_UNKNOWN_FRAME_LIMIT = 4

# 每日任务执行段

# 进入任务后从信息流搜索正文；本坐标仅提供搜索起点，不能直接点击。
# pages.locate_feed_post_tap 依据当前帧定位安全正文带。
FEED_FIRST_POST = (400, 1450)
# 点赞为开关，仅动态定位空心图标，找不到时有界下滑；不在生产清单。
# 已赞实心图标匹配空心模板最高0.43，卡片 y 位置不可固定。
# 滑动起点使用左侧白边；六张页面帧 y240~1760 彩色占比标定：
# x20=0、x40=0~0.012、x60/80=0~0.003、x100=0~0.018、x540=0.057~0.191。
# 避免手势退化成点击时触发图片；网络异常整页刷新不使用此白边规则。
SCROLL_GUTTER_X = 60

# 向下浏览信息流的手势。
FEED_TASK_SCROLL_START = (SCROLL_GUTTER_X, 1500)
FEED_TASK_SCROLL_END = (SCROLL_GUTTER_X, 700)
FEED_TASK_SCROLL_MS = 400

# 回滚信息流顶部以重新定位兑换入口；手指下移，内容下移。
# 内容区 y250~1750，手势360→1750长1390px，避开顶部及底部导航。
FEED_ICON_SCROLL_START = (SCROLL_GUTTER_X, 360)
FEED_ICON_SCROLL_END = (SCROLL_GUTTER_X, 1750)

# 回滚预算4次，每次1390px；合计5560px覆盖标定的六次800px下滑。
# 仍未识别入口不得按固定坐标猜点。
FEED_ICON_RESWIPE_LIMIT = 4

# 正文带结构连续两次不变用于判断滚动停滞；单次可能仍在动画中。
FEED_ICON_STUCK_FRAMES = 2

# 以正文带位置表变化验收实际滚动，不按状态机决策帧数记账。
# 位移门槛120px；同名动作节流期间不得提前消耗滑动预算。
SWIPE_MOVE_MIN_PX = 120

# 上一滑一直没生效（节流没放开 / 页面锁滚动）时，最多重发多少帧就如实报错。
# 生产上竖屏一帧约 2 秒，30 帧 ≈ 60 秒 > 重试窗口（3 秒）的十倍余量；
# 真在滚动却账不动的情况由「位置表变了」覆盖，这条只兜「完全没执行」。
SWIPE_UNEXECUTED_FRAME_LIMIT = 30

# 浏览一篇：打开详情、向下浏览并停留5~10秒，再返回信息流。
# 任务完成以我的任务页回执核对，不以停留或点击次数代替。
POST_SCROLL_START = (SCROLL_GUTTER_X, 1500)
POST_SCROLL_END = (SCROLL_GUTTER_X, 900)
# 停在区间中位，5~10 秒都合规；取中位是为了两边都留余量（也不是掐着下限走）。
POST_DWELL_SECONDS = 6.0

# 每轮连续完成规定次数，再返回任务页核对完成状态。
# 重新进入信息流回到顶部，因此不能每做一次就返回任务页。
TASK_ROUND_TIMES: dict[str, int] = {"browse": 3, "share": 1}
# 点赞不在生产任务清单；保留独立机制及 test_community.py 回归。
# 已点赞状态持续保留，无法保证找到足够未点赞卡片，不能自行重新启用。
# 每条任务最多三轮，正常一轮完成全部次数，其余轮次用于有限容错。
TASK_ATTEMPT_LIMIT = 3

# 脚本及标签须在引用的坐标常量定义后构造。
# 未找到未点赞按钮时有界下滑；连续未命中次数在找到并点击后清零。
LIKE_RESWIPE_LIMIT = 3

# ⚠️ 这一个是**横屏**坐标（1982x1132 兼容画布），不是竖屏的 —— 入口那一下发生在
# 横屏链路上。它同时是 ``navigation`` 里 ``web_community`` 锚点 (1540,180,400,160)
# 的中心，改一处要两边一起改。
WEB_COMMUNITY_ENTRY = (1740, 260)

#: 入口转屏等待预算，与竖屏通道约定一致。
_ENTRY_ROTATION_WAIT_SECONDS = 20.0

#: 收尾最终横屏等待预算；失败留证，不覆盖原运行结论。
_EXIT_ROTATION_WAIT_SECONDS = 8.0

# 右上关闭控件均退出整个社区：信息流(937,92)外径44、
# 兑换中心(989,123)外径48、网络异常(1000,78)外径33、任务页另见 TASKS_CLOSE。
# 兑换中心点击后3秒转横屏，8秒仍在网页活动列表；网络异常页4秒内转横屏。
# 左上返回是 H5 历史栈，兑换与任务页可能互相返回，不用于确定性退出。
EXCHANGE_BACK = (36, 121)
#: 兑换中心右上角的 ✕：**关掉整个社区**（不是「关掉这一层浮层」）。
#: 点完模拟器转回横屏、落在网页活动列表 ⇒ 收工那一步的动作与 ``close_community`` 同形。
EXCHANGE_CLOSE = (989, 123)
#: H5 整页死掉那一屏（白底 +「网络连接异常，下拉刷新」）右上角那颗 ⊗ —— 它**同样关掉整个社区**
#: （真机实测：点完 4 秒内 ``1023x1820`` → ``1920x1080``）。收尾扫地出门时要试到它。
NETWORK_PAGE_CLOSE = (1000, 78)

#: 我的任务页关闭控件：外环 bbox(916,103,49,49)，中心(940,127)。
#: 标定点击后8秒内转横屏；不可用兑换中心坐标替代。
TASKS_CLOSE = (940, 127)
#: 收尾「扫地出门」时**按序试**的四颗 ⊗。⚠️ 只给 ``_leave_portrait_if_needed`` 用 ——
#: 主流程**不许**这样试，必须按判页挑对的那一颗（四颗外径各不相同，不是同一颗挪位置）。
_EXIT_CLOSE_POINTS = (FEED_CLOSE, EXCHANGE_CLOSE, TASKS_CLOSE, NETWORK_PAGE_CLOSE)
#: 每个收尾关闭位置等待5秒，四个位置最多20秒；标定常见转屏1~3秒。
_EXIT_CLOSE_ATTEMPT_SECONDS = 5.0
EXCHANGE_GAIN_POINTS_CARD = (800, 270)

TASKS_BACK = (35, 130)
TASKS_GOTO_EXCHANGE = (961, 554)
TASKS_BUTTON_X = 988

# 入口允许四类已知竖屏页；落兑换中心则进入任务页，落任务页则就地签到。
# 不假定信息流为唯一入口，也不依赖 H5 历史返回。
_COMMUNITY_ENTRY_PAGES = ("feed_home", "exchange_center", "exchange_empty", "tasks_page")
TASK_BUTTON_Y = {"browse": 1205, "like": 1349, "share": 1493}

ITEM_BACK = (62, 124)
POST_BACK = (154, 97)
POST_SHARE = (847, 1832)
# 分享复制链接按钮实测有效中心(539,1665)。
SHARE_COPY_LINK = (539, 1665)
SHARE_CANCEL = (539, 1840)
REDEEM_CONFIRM = (539, 952)

# 底部大绿按钮的搜索带。给足高度：实测按钮在 y 1695~1847 之间移动（差 103px 是按钮高，
# 位置差 49px），上沿留到 1600 是为了页面再重排一点也还罩得住。
GREEN_BUTTON_BAND = (0, 1600, 1080, 320)
GREEN_BUTTON_MIN_AREA = 3000

# 每张商品卡的：点开它的坐标 / 「每日限购 x/y」徽章的位置。
# 徽章都在卡片右上角（实测卡1 x 382..422 / 卡2 x 921..961，y 380..408 与 960..988）。
CARD_POINTS = {1: (250, 639), 2: (789, 639), 3: (250, 1219), 4: (789, 1219)}
CARD_LIMIT_BOXES = {
    1: (382, 380, 40, 28),
    2: (921, 380, 40, 28),
    3: (382, 960, 40, 28),
    4: (921, 960, 40, 28),
}

@dataclass(frozen=True)
class TaskStep:
    """任务脚本步骤。
    page 声明来源页；enter 为人工可读的入口说明。
    换页以 next_page 声明出口；同页以 evidence 描述变化，
    需要机器验证的步骤以 verify 绑定 _evidence_seen。
    声明不等于验收：不得将本页填为换页目标以绕过确认，
    也不得在来源不符时沿用坐标。
    """

    kind: str                       # tap / tap_post / tap_like / swipe
    page: str                       # 这一步必须在哪一页动手
    # 点击点或滑动起点；tap_like/tap_post 可为 None，由当前画面定位。
    # 缺少动态候选时不得回落到默认坐标。
    point: Optional[tuple[int, int]]
    note: str                       # 日志用的人话
    enter: str = ""                 # 入口标志：动手前必须看到什么（见类文档）
    next_page: str = ""             # 换页：这一步做完应该在哪一页
    evidence: str = ""              # 不换页：靠页面内什么变化验收（给人 + 给契约看）
    verify: str = ""                # 不换页：``_evidence_seen`` 真去读的检查项
    end: tuple[int, int] = ()       # 滑动的终点（只有 ``swipe`` 用）
    # 动作后的停留时长，由 Runner 执行，不在状态机内 sleep。
    dwell_seconds: float = 0.0


# 不换页那一步的验收检查项。值就是 ``TaskStep.verify`` 的取值。
_VERIFY_LIKE_ON = "like_on"        # 卡片 👍 由灰转绿

# 出手之后最多等几帧看业务结果（主循环约一秒一帧 ⇒ 这里约 8 秒）。
# ⚠️ 等不到就**作废本遍**，绝不重复出手 —— 那颗 👍 是开关，点第二次会把赞取消。
_VERIFY_FRAME_LIMIT = 8

# ── 一轮的脚本 ────────────────────────────────────────────────────────────────
#
# 粒度是**一轮**：轮内**连续做完** ``TASK_ROUND_TIMES`` 次，做完才回「我的任务」对账一次。
# 每条任务写成「一个单元 × N 次」，中间夹一次「换下一个」的动作（只有浏览需要）。

# 浏览**一篇**：点开 → 在详情里往下滑一下并停留 → 返回。
_BROWSE_ONE: tuple[TaskStep, ...] = (
    TaskStep(
        "tap_post",
        "feed_home",
        None,  # 位置**现找**：见 pages.locate_feed_post_tap 与 FEED_FIRST_POST 那段
        "点开一张帖子（落点现找，绝不在图片上下手）",
        enter="在信息流，这一篇还没点过（本轮还没为它滑过）",
        next_page="post_detail",
    ),
    TaskStep(
        "swipe",
        "post_detail",
        POST_SCROLL_START,
        "在帖子里往下滑一下，再停一会儿",
        enter="在帖子详情（刚点进来）",
        evidence="帖子详情往上滚了一小段，并停够 5~10 秒（本页不变）",
        end=POST_SCROLL_END,
        dwell_seconds=POST_DWELL_SECONDS,
    ),
    TaskStep(
        "tap",
        "post_detail",
        POST_BACK,
        "看完退回信息流",
        enter="在帖子详情，已经滑过、停够了",
        next_page="feed_home",
    ),
)

# 返回信息流后滚动切换下一篇；位移不证明唯一帖子身份，仍需任务页验收。
_BROWSE_NEXT_POST = TaskStep(
    "swipe",
    "feed_home",
    FEED_TASK_SCROLL_START,
    "往下滑一次，把下一篇帖子带上来",
    enter="在信息流，下一篇还没上来",
    evidence="信息流滚动了一屏（本页不变）",
    end=FEED_TASK_SCROLL_END,
)

# 点赞单元先动态定位空心按钮，未找到才由 _drive_task 有界下滑。
# 单步点赞不允许重复点击已赞控件。
_LIKE_ONE: tuple[TaskStep, ...] = (
    TaskStep(
        "tap_like",
        "feed_home",
        None,  # 位置现找：见 TaskStep.point 与 pages.locate_card_like
        "找一颗还没点过的 👍 点下去",
        enter="在信息流，这一屏还有一颗没点过的 👍（没有就先往下滑，见 _drive_task）",
        evidence="那颗 👍 由空心描边变成实心青绿",
        verify=_VERIFY_LIKE_ON,
    ),
)

# 分享**一次**：本来就是一次做完，不重复。
_SHARE_ROUND: tuple[TaskStep, ...] = (
    TaskStep(
        "tap_post",
        "feed_home",
        None,  # 位置**现找**（同上）
        "点开一张帖子（落点现找，绝不在图片上下手）",
        enter="在信息流",
        next_page="post_detail",
    ),
    TaskStep(
        "tap",
        "post_detail",
        POST_SHARE,
        "点帖子底部的分享",
        enter="在帖子详情",
        next_page="share_sheet",
    ),
    TaskStep(
        "tap",
        "share_sheet",
        SHARE_COPY_LINK,
        "点「复制链接」（分享面板**不会**自己收起）",
        enter="在分享面板",
        # 复制链接为页内动作；面板仍在不证明分享已计入任务，最终由任务页核对。
        evidence="分享面板仍然在（复制成功不会收起面板）",
    ),
    # 复制完必须**主动**点「取消」把面板收掉，下一步「返回」才点得到帖子详情。
    TaskStep(
        "tap",
        "share_sheet",
        SHARE_CANCEL,
        "点「取消」收起分享面板",
        enter="在分享面板（已经复制过链接）",
        next_page="post_detail",
    ),
    TaskStep(
        "tap",
        "post_detail",
        POST_BACK,
        "返回信息流",
        enter="在帖子详情（分享面板已收起）",
        next_page="feed_home",
    ),
)


def _round_script(
    unit: tuple[TaskStep, ...],
    times: int,
    *,
    between: TaskStep | None = None,
) -> tuple[TaskStep, ...]:
    """把「一个单元」重复 ``times`` 次拼成一**轮**；``between`` 夹在两次之间。

    为什么要拼而不是手抄：浏览一轮是 11 步，手抄很容易把中间那次下滑多写一次或
    少写一次 —— 多滑一次会**跳过一篇**（少浏览一次），少滑一次会**重复浏览同一篇**。
    两种错都只在真机上才看得出来，所以在源头消掉。
    """
    steps: list[TaskStep] = []
    for index in range(times):
        steps.extend(unit)
        if between is not None and index + 1 < times:
            steps.append(between)
    return tuple(steps)


TASK_SCRIPT: dict[str, tuple[TaskStep, ...]] = {
    "browse": _round_script(
        _BROWSE_ONE, TASK_ROUND_TIMES["browse"], between=_BROWSE_NEXT_POST
    ),
    "share": _SHARE_ROUND,
}

# 任务 key → 中文名（日志用；与「我的任务」页面上的字一一对应）。
TASK_LABELS = {row.key: row.label for row in pages.TASK_ROWS}

    # H5 网络异常使用慢速下拉刷新（800ms）。
    # 关闭控件与刷新入口独立，关闭点 (1000,78)，标定框 (984,62,33,33)。
NETWORK_PULL_START = (540, 560)
NETWORK_PULL_END = (540, 1560)
NETWORK_PULL_MS = 800

# 一次运行内**总共**拉活几次就不再试。按「页面刚死」那一次记一笔，**不是按帧** ——
# 按帧记的话计数器几秒就穿（实跑证据：旧计数器 21 秒内涨了 3）。
#
# ⚠️ 上限的作用与旧写法**不同**，别照旧注释理解：旧写法每次换一个动作名
# （``logout_community`` / ``enter_community``），主循环那本「同一动作 4 次」的账
# **记不到它**，所以才要自己记一笔账防乒乓。现在动作名**固定**
# （``refresh_community_page``），同一页反复拉活由主循环那本账兜住（4 次即失败关闭）；
# 这道闸门管的是另一件事 —— 「拉活 → 活过来 → 干两下 → 又死」这种**跨页面**的反复横跳。
NETWORK_REFRESH_LIMIT = 3


class CommunityDataMissing(RuntimeError):
    """这条路线要用到的真机数据还没采到。

    ⚠️ 专门开一个类型，是为了让「缺数据」与「画面认不出」在日志里**分得开**：
    前者要去补采，后者要看现场帧。合成一个会让人一直查错方向。
    """


class CommunityState(Enum):
    WEB_ENTRY = "web_entry"      # 横屏·网页活动列表，要点「游戏社区」
    ENTERING = "entering"        # 已点「游戏社区」，等模拟器转成竖屏
    FEED = "feed"                # 信息流（首页）
    SIGNIN_DONE = "signin_done"  # 「签到成功！」弹窗，要关掉
    POST_DETAIL = "post_detail"
    SHARE_SHEET = "share_sheet"
    TASKS = "tasks"              # 我的任务（任务枢纽）
    EXCHANGE = "exchange"        # 兑换中心
    ITEM_DETAIL = "item_detail"
    ORDER_CONFIRM = "order_confirm"
    REDEEM_DONE = "redeem_done"
    CLOSING = "closing"          # 已点「退出社区」，等模拟器转回横屏
    REFRESHING = "refreshing"    # 已发出「下拉刷新」，等 H5 活过来
    IMAGE_VIEWER = "image_viewer"  # 图片被点开放大成全屏，已按返回键，等它消失
    #: **陌生页**：判页认不出、也不在任何已知浮层里。走「逃生门」（返回键），
    #: 不再原地干等 —— 见 ``_on_stranger_page`` 与 ``STRANGER_RECOVER_STEPS``。
    RECOVERING = "recovering"
    BLOCKED = "blocked"          # 网络异常，连着拉活也没活过来，停
    DONE = "done"


STATE_LABELS = {
    CommunityState.WEB_ENTRY: "网页活动列表（入口）",
    CommunityState.ENTERING: "已点社区入口，等转竖屏",
    CommunityState.FEED: "社区信息流",
    CommunityState.SIGNIN_DONE: "签到成功弹窗",
    CommunityState.POST_DETAIL: "帖子详情",
    CommunityState.SHARE_SHEET: "分享面板",
    CommunityState.TASKS: "我的任务",
    CommunityState.EXCHANGE: "兑换中心",
    CommunityState.ITEM_DETAIL: "商品详情",
    CommunityState.ORDER_CONFIRM: "订单确认",
    CommunityState.REDEEM_DONE: "兑换成功",
    CommunityState.CLOSING: "已退出社区，等转回横屏",
    CommunityState.IMAGE_VIEWER: "图片被放大成全屏，已按返回键等它消失",
    CommunityState.REFRESHING: "已下拉刷新，等 H5 活过来",
    CommunityState.RECOVERING: "陌生页，正在按返回键退出它",
    CommunityState.BLOCKED: "网络异常（拉活没成功）",
    CommunityState.DONE: "已收工",
}


def state_label(state: CommunityState) -> str:
    return STATE_LABELS.get(state, state.value)


# 「正在转场 / 加载，页面还没稳」的状态。这几档里 ``observe`` 判不出页面**不算故障**，
# 正确反应是**只等**（转场契约：来源已离开、目标未稳 ⇒ 只等待）。
#
# ⚠️ 只放真的**在转场**的那几档。竖屏段别的状态认不出仍然是硬错误 —— 那时页面早该在了，
# 认不出就是真出问题了，不该拿「可能是加载中」当借口。
_SETTLING_STATES = frozenset(
    {
        CommunityState.ENTERING,    # 点完「游戏社区」：等模拟器转竖屏 + H5 画出首帧
        CommunityState.REFRESHING,  # 发完下拉刷新：等 H5 重新画出来
        # 按完返回键关查看器：那一刻 H5 正在收这个覆盖层，会有几帧谁也认不出。
        # 不放进这里的话，那几帧会走「认不出 ⇒ 硬错误」⇒ 刚修好的路又断在这儿。
        CommunityState.IMAGE_VIEWER,
    }
)

# ── 陌生页逃生门（2026-10-18 立）─────────────────────────────────────────────
#
# ## 它治的是什么 —— 先把「根」说清楚
#
# 之前的约定是：**认不出这一页 ⇒ 抛错、等状态超时（150 秒）⇒ 整条路线失败**。
# 这条约定默认了一个前提：**程序只会在已登记的那 11 页之间移动**。
# 而社区是个 H5，页面是**开放集合**（账号主页 / 话题页 / 转发页 / 举报页 / 活动页…），
# 这个前提根本不成立。
#
# 于是每一次"点歪了一点点"都变成一次整条路线失败。11 天里同样的失败 **15 次**
# （``runtime_logs/epic7_community.log`` 里 ``UnrecognizedCommunityScreen`` 那 15 行），
# 每一次都长得一模一样：``最高分 0.0000；已知观察=[]``。
#
# ## 为什么「再补一页判据」不是办法
#
# 那是**用穷举去对抗一个开放集合**。已经补过：图片查看器、兑换图标、正文带、四宫格两个落点…
# 每补一个，H5 那边还有下一个。补不完。
#
# ## 所以改成：陌生页是一等公民的**可恢复状态**
#
# 不认识的页面,**先退出去**再说。退出去之后回到已登记页 —— 判页立刻重新接上。
# 「返回」是这一族 H5 页面**唯一通用的逃生门**：账号主页、话题页、图片查看器、
# 分享面板、帖子详情，按返回都回到上一层。
#
# ## 动作阶梯（**有界**，绝不死循环）
#
# | 序 | 动作 | 为什么 |
# | --- | --- | --- |
# | 1 | 系统返回键 | `portrait.back()` = `adb shell input keyevent 4`，通道现成（图片查看器在用） |
# | 2 | 系统返回键（再来一次） | 有的页第一下只关掉一层浮层；也可能是按早了没吃到 |
# | 3 | 点**左上角返回箭头** | ⚠️ 实测「我的任务」页对系统返回键**完全没反应**（`core/portrait.py::back` 的 docstring），只靠返回键会漏这一页 |
#
# 三步都走完还是认不出 ⇒ 抛错收手（走原有的失败路径）。
#
# ## 两条不许省的保险
#
# - **按一次 → 判一次**：每按完必须等 ``STRANGER_WAIT_FRAMES`` 帧重新判页，判到已知页立刻停。
#   连按会把社区**整个退出去**（代价是重进 90 秒），比现在的错还贵。
# - **先等两帧再动手**：点完页面那一两秒 H5 可能正在画下一屏，那时整个画面本来就认不出。
#   不等就直接按返回，会把一次**正常的转场**当成陌生页处理掉。
STRANGER_RECOVER_STEPS: tuple[str, ...] = ("back", "back", "back_arrow")

#: 每一级动作之间**先等几帧再判**。
#:
#: ⚠️ 取 4 而不是 2，是有实测依据的：日志里「点击 → 目标页确认」的间隔
#: （18:30:20→25 / 25→29 / 29→33 / 33→37）一直是 **4~5 秒**。
#: 等得比它短 ⇒ 会把一次**正常的换页转场**当成陌生页、按返回把它按掉 ——
#: 那比"晚几秒恢复"贵得多。等得比它长也只是多等一两秒。
#: 上限：3 级 × (4 帧确认 + 1 次动作) ≈ 15 帧，压在 ``RECOVERING`` 的 60 秒里。
STRANGER_WAIT_FRAMES = 4

#: 第 3 级那条路用的点：**左上角的返回箭头**。
#:
#: 之所以要钉一个点，是因为对一个**不认识的**页面没法现找锚点（认得出就不用逃生门了）。
#: 账号主页（``20261018_183328_870617_timeout_feed.png``）的 ‹ 实测在 (43, 70) 附近；
#: 帖子详情是 (154, 97)、我的任务是 (35, 130) —— 三者都在左上这块 200x160 里，
#: 所以取它们的中间值，落在这块区域的任何一个箭头热区上都仍然算"按到了箭头那一块"。
STRANGER_BACK_ARROW = (60, 95)

#: 逃生门产出的动作名。``_transition_completed`` 靠它认「这一下是去退陌生页的」，
#: 从而把上一个动作的出口验收**作废**（不然那个等不来的目标会一直在等）。
STRANGER_ACTIONS = frozenset({"stranger_back", "stranger_back_arrow"})


# 兑换提交后等待 redeem_done 回执，再核对对应商品限购计数。
# 未确认回执或计数时保留现场，不继续兑换、不返回大厅。
# 提交前未找到可用确认按钮才走兑换失败分支，提交后按钮缺失不作为失败证据。
# 成功弹窗曾观测到相似度 0.6156，低于 0.82 门槛；未知页不能据此触发重提。

#: 「打开商品 → 陌生页 → 返回 → 再打开」这个循环的**硬上限**。
#:
#: 现场那次它转了几十圈（旧代码 400 帧里开了 25 次单），因为每圈都回到
#: ``EXCHANGE`` 再把 ``state_started`` 重置一次 ⇒ 60 秒状态超时永远等不到。
#: 正常流程里「点开商品」下一帧就该判出 ``item_detail``（判出即清零），
#: 所以连开 5 次都没到商品详情 = 这一页根本认不出，收手留证据。
REDEEM_OPEN_ATTEMPT_LIMIT = 5


@dataclass(frozen=True)
class CommunityAction(RouteAction):
    """社区路线的一次点击（或一次滑动）。

    ⚠️ ``swipe_end`` 非空表示这一步是**滑动**：``point`` 是起点、``swipe_end`` 是终点。
    为什么要单独一个字段而不是靠动作名猜：``runner_base`` 主循环只会 ``runtime.click``，
    没有滑动通道（其它要滑动的路线都是自己直接调 ``runtime.swipe`` 绕开动作循环）。
    而社区这几步是状态机产出的动作，绕不开 ⇒ 由 Runner 认这个字段换发滑动
    （见 ``CommunityRunner._perform_action``）。
    """

    point: tuple[int, int]
    swipe_end: tuple[int, int] = ()
    #: 出手之后**再停几秒**（0 = 不停）。浏览那一篇要用。睡眠由 Runner 去做 ——
    #: 与 ``swipe_end`` 同一条分工：状态机只声明意图，不碰 ``sleep``。
    dwell_seconds: float = 0.0
    #: 这一步按**返回键**而不是点击（``point`` 只是兜底落点）。
    #:
    #: 目前只有「图片查看器」用它：那一屏上**没有任何可点的控件** —— 实测上下两条
    #: 全黑带占 83%、中间只有一张帖子里的图，连返回箭头都没有，能消掉它的只有
    #: 系统返回键（``runtime._back``，竖屏段走 ``portrait.back()``，
    #: 与收尾那步用的是同一条通道）。
    #:
    #: ⚠️ 仍然要填 ``point``（``RouteAction`` 的契约，没有默认值）—— 填的是**图片正中**：
    #: 万一这面旗子没被认出来，落在图片上（有可能顺手关掉查看器）也比落在 ``(0, 0)``
    #: 强得多 ——「静默点 (0,0)」正是本文件明确要避免的那种最难查的失败。
    press_back: bool = False


# ── 固定兑换清单 ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class RedemptionTarget:
    """商品的每日限购目标，按当前已兑换次数判断剩余额度。"""

    card: int
    name: str
    price: int
    daily_limit: int


# 用户指定的固定清单。金币卡（3 号，15 积分）**刻意不在清单里**。
REDEMPTION_PLAN: tuple[RedemptionTarget, ...] = (
    RedemptionTarget(1, "行动力*30", 20, 2),
    RedemptionTarget(2, "下级万能装备强化石", 50, 1),
    RedemptionTarget(4, "下级万能饰品强化石", 50, 1),
)


@dataclass(frozen=True)
class ExchangeReadout:
    """读取商品限购计数 (已兑, 限购上限)；无法识别返回 None，不猜测余额。"""

    limits: dict[int, Optional[tuple[int, int]]]

    def describe(self) -> str:
        parts: list[str] = []
        for card in sorted(self.limits):
            value = self.limits[card]
            parts.append(
                f"卡{card}={value[0]}/{value[1]}" if value is not None else f"卡{card}=读不出"
            )
        return " ".join(parts)


def read_exchange(screen: np.ndarray, glyphs: dict[int, np.ndarray]) -> ExchangeReadout:
    """读兑换中心：四张卡各自的「每日限购 x/y」。**不读积分余额**（理由见上）。"""
    limits: dict[int, Optional[tuple[int, int]]] = {}
    for card, box in CARD_LIMIT_BOXES.items():
        pair: Readout = read_pair(screen, box, glyphs)
        limits[card] = pair.value if isinstance(pair.value, tuple) else None
    return ExchangeReadout(limits=limits)


@dataclass(frozen=True)
class RedeemStep:
    """兑换中心上「下一步做什么」的结论。"""

    kind: str                       # open_card / retry_empty / insufficient / done / blocked
    card: Optional[int] = None
    point: Optional[tuple[int, int]] = None
    reason: str = ""

    @property
    def is_terminal(self) -> bool:
        return self.kind in {"insufficient", "done", "blocked"}


def plan_redeem(
    readout: Optional[ExchangeReadout],
    *,
    plan: Sequence[RedemptionTarget] = REDEMPTION_PLAN,
) -> RedeemStep:
    """按清单顺序兑换至目标上限；读数缺失或游戏限购不足时阻塞。

    readout 为 None 时返回 retry_empty。本函数不读取积分余额。
    """
    if readout is None:
        return RedeemStep("retry_empty", reason="兑换中心还没读到商品（多半是空列表态）")
    for target in plan:
        current = readout.limits.get(target.card)
        if current is None:
            return RedeemStep(
                "blocked",
                card=target.card,
                reason=f"卡{target.card}（{target.name}）的每日限购读不出来",
            )
        already, limit = current
        if already >= target.daily_limit:
            continue
        if already >= limit:
            # 游戏侧限购比清单目标还小 ⇒ 清单或读数是错的，别硬点。
            return RedeemStep(
                "blocked",
                card=target.card,
                reason=(
                    f"卡{target.card}（{target.name}）游戏限购只有 {limit}，"
                    f"清单却要求 {target.daily_limit} —— 两边对不上"
                ),
            )
        return RedeemStep(
            "open_card",
            card=target.card,
            point=CARD_POINTS[target.card],
            reason=(
                f"「{target.name}」已兑 {already}/{target.daily_limit}，"
                f"还差 {target.daily_limit - already} 次（每件 {target.price} 积分）"
            ),
        )
    return RedeemStep("done", reason="清单上每件都已兑到每日限购上限")


# ── 底部绿按钮：必须每帧现量 ──────────────────────────────────────────────────


def locate_green_button(
    screen: np.ndarray,
    *,
    band: tuple[int, int, int, int] = GREEN_BUTTON_BAND,
    min_area: int = GREEN_BUTTON_MIN_AREA,
) -> Optional[tuple[int, int]]:
    """在画面底部按**颜色**找那颗大绿按钮，返回中心点；找不到返回 ``None``。

    为什么不用模板：那颗按钮「立即兑换」与「确认兑换」只差两个字，模板分不开
    （见 ``community_pages`` 模块头）；而它的**位置还会随页面重排移动**
    （商品详情页 y 中心 1795 / 订单确认页 1746，差 49px）。按颜色找既避开了文字差异，
    也天然每帧现量。套路与 ``repeat.py`` 里找「开始战斗」一致。

    ⚠️ 「已点过、按钮变禁用暗绿」的帧上会**找不到** —— 这是特性不是缺陷：
    回到这里时不该再点第二次。
    """
    x, y, w, h = band
    patch = screen[y : y + h, x : x + w]
    if patch.size == 0:
        return None
    # 屏幕是 RGB（见 core/portrait.py 的 capture）。
    red, green, blue = patch[:, :, 0].astype(int), patch[:, :, 1].astype(int), patch[:, :, 2].astype(int)
    mask = ((green > 120) & (green - red > 25) & (green - blue > 10)).astype(np.uint8)
    count, _, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
    best_area = 0
    best_center: Optional[tuple[int, int]] = None
    for index in range(1, count):
        area = int(stats[index, cv2.CC_STAT_AREA])
        if area <= min_area or area <= best_area:
            continue
        best_area = area
        center_x, center_y = centroids[index]
        best_center = (x + int(round(center_x)), y + int(round(center_y)))
    return best_center


def locate_bottom_green_button(screen: np.ndarray) -> tuple[int, int]:
    """同 ``locate_green_button``，但找不到就抛 —— 用于「非点不可」的场合。"""
    point = locate_green_button(screen)
    if point is None:
        raise RuntimeError(
            "底部绿按钮没找到（按颜色定位）；可能是这页根本不是商品详情/订单确认，"
            "也可能是按钮已被点过、处在禁用暗绿态"
        )
    return point


def is_portrait_frame(screen: np.ndarray) -> bool:
    """这一帧是不是竖屏段（1080x1920）。

    ⚠️ 只认**严格等于** ``PORTRAIT_CANVAS``：竖屏通道自己就承诺拿不到这个尺寸时
    当场报错（见 ``core/portrait.py``），所以这里看到别的尺寸只可能是「还在横屏」
    或「转屏动画的中间帧」—— 两种都该按「不是竖屏」处理（不点、等）。
    """
    return (
        screen.shape[0] == PORTRAIT_CANVAS[1] and screen.shape[1] == PORTRAIT_CANVAS[0]
    )


def _box_patch(screen: np.ndarray, box: tuple[int, int, int, int]) -> Optional[np.ndarray]:
    x, y, w, h = box
    if y < 0 or x < 0 or y + h > screen.shape[0] or x + w > screen.shape[1]:
        return None
    patch = screen[y : y + h, x : x + w]
    return patch if patch.size else None


def feed_signin_state(screen: np.ndarray) -> str:
    """按签到控件颜色区分 todo、done 与 unknown。

    彩色和灰态标定平均饱和度分别为 49.1 和 0.0，正常信息流亮度约 200 以上。
    越界或低于 SIGNIN_ICON_MIN_VALUE 时返回 unknown，避免将压暗弹窗误读为灰态。
    """
    patch = _box_patch(screen, SIGNIN_ICON_BOX)
    if patch is None:
        return "unknown"
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    saturation = float(hsv[:, :, 1].mean())
    value = float(hsv[:, :, 2].mean())
    if value < SIGNIN_ICON_MIN_VALUE:
        return "unknown"
    return "todo" if saturation >= SIGNIN_ICON_SATURATION else "done"


def card_like_is_on(screen: np.ndarray, point: tuple[int, int]) -> Optional[bool]:
    """在实际点赞位置读取颜色；证据不可用返回 None，避免重复切换点赞状态。"""
    patch = _box_patch(screen, pages.card_like_reading_box(point))
    if patch is None:
        return None
    red, green, blue = (
        patch[:, :, 0].astype(int),
        patch[:, :, 1].astype(int),
        patch[:, :, 2].astype(int),
    )
    mask = (green > 120) & (green - red > 25) & (green - blue > 10)
    return bool(mask.mean() >= 0.08)


# ── 状态机 ────────────────────────────────────────────────────────────────────


@dataclass
class CommunityProgress:
    """这条路线跑到哪了。**只记事实**，不记推断。"""

    signed_in: Optional[bool] = None
    tasks: dict[str, str] = field(default_factory=dict)
    redeemed: dict[int, int] = field(default_factory=dict)
    # ⚠️ 2026-11-15 起不再记余额：余额不读了（改成「兑到失败为止」），
    # 留一个永远 None 的字段只会让后来的人以为还在读。

    def tasks_all_done(self) -> bool:
        return bool(self.tasks) and all(state == "done" for state in self.tasks.values())


class CommunityStateMachine:
    """纯决策：给一帧竖屏画面，说下一步点哪。

    与项目其它状态机同构：只做判断，不碰 ``sleep`` / 不点、不认识 Runtime。
    """

    def __init__(
        self,
        templates: dict[str, np.ndarray],
        glyphs: dict[int, np.ndarray],
        *,
        plan: Sequence[RedemptionTarget] = REDEMPTION_PLAN,
        state: CommunityState = CommunityState.WEB_ENTRY,
    ) -> None:
        self.templates = templates
        self.glyphs = glyphs
        self.plan = tuple(plan)
        self.state = state
        # ⚠️ 主循环每轮都读它（`run()` 的循环条件、`_check_cycle_completed`），
        # 漏了就是实跑第一轮 AttributeError —— 单看状态机自己是发现不了的。
        self.completed_cycles = 0
        self.progress = CommunityProgress()
        self.last_redeem: Optional[RedeemStep] = None
        self.last_page: Optional[pages.PageJudgement] = None
        # 点进社区后**第一眼**看到的是哪一页（``feed_home`` / ``exchange_center`` / …）。
        # 由网页决定，路线不假设一定是信息流；四个已知页都能接上（见 ``_COMMUNITY_ENTRY_PAGES``）。
        # 当前签到分支已改成只看 ``signed_in is None``，不再依赖这个标记；字段保留用于诊断。
        self.entry_page: str = ""
        # 当前等待原因，供运行心跳日志使用。
        self.last_reason = ""
        # 非空表示「要点码 2 退出」的原因（兑换失败 / 积分不够）。为什么用字段而不是直接抛：
        # 见 ``_on_exchange_center`` 的 insufficient 分支 —— 得先把社区关掉转回横屏。
        self.stop_reason = ""
        # 这次兑换**没兑成**：订单确认页那颗「确认兑换」一进来就是灰的（多半积分不够）。
        # 置位后不再重试（否则「限购没满 + 兑不了」会原地死循环），直接退社区收工。
        self.redeem_failed = False
        # 本页**已经点过**「确认兑换」没有。用来区分两种「按钮是灰的」：
        # 一进来就灰 = 兑不了；点过之后变灰 = 正在等结果（实测 3~40 秒），必须等。
        self._confirm_clicked = False
        # 确认兑换决策进入待回执状态；成功提示后仍需核对限购计数。
        self.redeem_pending = False
        #: 在途那一笔是清单里的哪张卡（对账日志要说清「哪件商品」，不能只说「一次兑换」）。
        self.redeem_pending_card: Optional[int] = None
        # 成功弹窗收起后，必须在兑换中心看到这一笔对应的限购计数。
        self.redeem_expected_count: Optional[int] = None
        #: 最近一次「点开商品」挑的是哪张卡（进订单确认时抄给 ``redeem_pending_card``）。
        self.redeem_card: Optional[int] = None
        #: 连着点开商品几次都**没走到商品详情**（陌生页逃生的循环账，见
        #: ``REDEEM_OPEN_ATTEMPT_LIMIT``）。判出 ``item_detail`` 即清零。
        self.redeem_open_attempts = 0
        # 这一次运行里**拉活 H5**（下加拉活）了几次。按「页面刚死」那一次记一笔，
        # 不是按帧 —— 按帧记的话计数器几秒就穿（旧写法实跑 21 秒涨了 3）。
        self._network_refreshes = 0
        self._confirmed_page = ""
        # 签到决策及其有界重试账本，不等同于实际点击或签到成功。
        self.signin_clicked = False
        #: 签到点过几次（上限 ``SIGNIN_CLICK_LIMIT``）与距上一次点已等了几帧。
        self.signin_attempts = 0
        self.signin_wait_frames = 0
        #: 「签到那块读不出颜色」连续出现了几帧（见 ``SIGNIN_UNKNOWN_FRAME_LIMIT``）。
        self.signin_unknown_frames = 0
        # 到兑换中心只是为了**路过**（去「我的任务」的必经之路：兑换中心 → 获取积分卡）。
        # 置位时 `_on_exchange_center` 只点「获取积分卡」，不做兑换决策。
        self.via_exchange = False
        # 正在跑哪条每日任务（`browse` / `like` / `share`），以及跑到脚本第几步。
        # 非空时信息流 / 帖子详情 / 分享面板三页都交给 `_drive_task` 推脚本。
        self.active_task: Optional[str] = None
        self.task_step = 0
        # 「已经出手、正在等业务结果」的检查项（``TaskStep.verify``），空表示不等。
        # 等不到就作废本遍，**绝不重复出手**（那颗 👍 是开关）。
        self.pending_verify = ""
        self._verify_frames = 0
        # 「点赞」那一步因为**这一屏找不到没点过的 👍** 而**临时再滑一屏**的次数。
        # 没有它，一屏全是已点过的卡片就能把主循环卡在信息流里空转。
        # 计的是**连着**几次都没找到；一找到并点下去就归零。
        self.like_reswipes = 0
        # 最近一次「点赞」**实际点下去的那个点**（``pages.locate_card_like`` 现找出来的）。
        # 两个用处：① 出手之后按**这个点**去读「变绿了没有」—— 老代码读的是写死的
        # 框（实际是 tab 栏），于是那道验收永远读成「没变」；② 日志里报得出到底点了哪。
        # ``None`` 表示还没点过任何一颗。
        self.like_point: Optional[tuple[int, int]] = None
        # 「回我的任务」那一步因为**这一屏看不见信息流顶部的「兑换」图标**而
        # **往回滚一屏**的次数。原因见 ``_return_to_tasks``：任务做完时信息流多半
        # 已经滑过好几屏，四宫格早滚出视野，钉死的那个坐标底下是帖子图片。
        # 计的是**连着**几次都没看见；看见并点下去就归零。
        self.feed_icon_reswipes = 0
        # 滑动账本以页面结构变化为证据；首次记账同时建立基线。
        self._pending_swipe_name: Optional[str] = None
        self._pending_swipe_tops: Optional[list[int]] = None
        self._pending_swipe_streak = 0
        # 每条任务试过几遍、哪几条已经判定「今天做不成」。
        self.task_attempts: dict[str, int] = {}
        self.stuck_tasks: set[str] = set()
        # 上一次在「我的任务」页读到的三行状态（用来判「刚跑完的那条涨没涨」）。
        self._tasks_before: dict[str, str] = {}
        # 陌生页恢复账本：恢复步骤、等待帧数与任务回退位置。
        self._stranger_attempts = 0
        self._stranger_waits = 0
        self._stranger_task: Optional[str] = None
        self._stranger_step = 0
        #: 已经为哪一步回退过一次（同一步只准回退一次，否则就是死循环）。
        self._stranger_rewound_for: Optional[int] = None
        #: 「刚从陌生页退回来」这件事的一次性日志文案（由 Runner 取走并打进日志）。
        #: 为什么不在状态机里直接打：状态机是**纯决策**，不认识 Runtime。
        #: 为什么不在 ``_on_recovered`` 里塞进 ``last_reason``：下一步的处理函数会
        #: 立刻覆盖它（任务文案），那句话就永远看不见了。
        self._recover_note = ""

    # ---- 观察 ----

    def observe(self, screen: np.ndarray) -> pages.PageJudgement:
        """委托页面判定器识别当前页面，无法识别时返回 unknown。"""
        return pages.judge_page(screen, self.templates)

    # ---- 决策 ----

    def next_action(self, screen: np.ndarray) -> Optional[CommunityAction]:
        if self.state is CommunityState.DONE:
            self.last_reason = "已收工，不再出手"
            return None
        portrait = is_portrait_frame(screen)
        if self.state is CommunityState.CLOSING:
            # 已点「退出社区」⇒ 这段时间**不判页面**：页面正在消失、窗口正在旋转，
            # 拿一堆半截画面去认锚点只会认出一堆 `unknown` 并抛「认不出」。
            # 只看方向：转回横屏就收工，还在竖屏就等。
            if portrait:
                self.last_reason = "已点退出社区，等模拟器转回横屏"
                return None
            return self._finish_closing()
        if not portrait:
            return self._on_landscape(screen)
        page = self.observe(screen)
        self.last_page = page
        self._confirmed_page = page.name
        # 入口第一眼落在哪一页（只记一次）。见 ``entry_page`` 的说明。
        if (
            self.state is CommunityState.ENTERING
            and not self.entry_page
            and page.name != "unknown"
        ):
            self.entry_page = page.name
        # 横竖屏方向不能单独证明进入目标页；过渡阶段等待已知页面证据。
        if self.state in _SETTLING_STATES and page.name == "unknown":
            self.last_reason = {
                CommunityState.ENTERING: "已转成竖屏但社区页面还没加载出来（转场中），只等不判失败",
                CommunityState.REFRESHING: "已发出下拉刷新、H5 还没画出来，只等不判失败",
                CommunityState.IMAGE_VIEWER: "已按返回键关图片查看器、H5 还没画回来，只等不判失败",
            }.get(self.state, "转场中，只等不判失败")
            return None
        # 待兑换回执的处理优先于陌生页恢复；未知画面不能触发返回操作。
        if self.redeem_pending and page.name != "redeem_done":
            self.last_reason = (
                f"{self.redeem_item_label()}的「确认兑换」已发出，只等这一笔的回执"
                f"（当前页面={page.label}）；不重复提交、不按返回、不重新开单"
            )
            return None
        if self.redeem_expected_count is not None and page.name not in {
            "redeem_done", "item_detail", "exchange_center",
        }:
            self.last_reason = "已收到兑换成功回执，等待返回兑换中心核对限购计数"
            return None
        # 认不出这一页 ⇒ **不再原地干等到超时**，走逃生门（见 ``STRANGER_RECOVER_STEPS``）。
        if page.name == "unknown":
            return self._on_stranger_page(page)
        if self.state is CommunityState.RECOVERING:
            self._on_recovered(page)
        handler = {
            "network_error": self._on_network_error,
            "image_viewer": self._on_image_viewer,
            "redeem_done": self._on_redeem_done,
            "order_confirm": self._on_order_confirm,
            "item_detail": self._on_item_detail,
            "exchange_empty": self._on_exchange_empty,
            "exchange_center": self._on_exchange_center,
            "tasks_page": self._on_tasks,
            "share_sheet": self._on_share_sheet,
            "post_detail": self._on_post_detail,
            "signin_done": self._on_signin_done,
            "feed_home": self._on_feed,
        }.get(page.name)
        if handler is None:
            # ⚠️ 走到这里说明**判据认得这一页、但状态机没给它接线**（``ANCHORS`` 里加了
            # 一页却忘了在 ``handler`` 表里加处理函数）。这是**接线 bug**，不是"认不出"——
            # 真正的"认不出"（``unknown``）在上面就被 ``_on_stranger_page`` 接走了。
            self.last_reason = f"「{page.label}」这一页有判据但状态机没接线"
            raise RuntimeError(
                f"社区页面「{page.name}」（{page.label}）有判据、判出来了，"
                "但 next_action 的 handler 表里没有它：新加一页时漏了接线"
            )
        return handler(screen, page)

    # ---- 陌生页逃生门 ----

    def _stranger_report(self, page) -> str:
        """记录陌生页的真实匹配分数及前三名候选，供定位判据问题。"""
        if not page.scores:
            return "最像的三页=无（连一个锚点都没算出分）"
        tops = "、".join(item.describe() for item in page.scores[:3])
        return f"最像的三页={tops}"

    def _on_stranger_page(self, page) -> Optional[CommunityAction]:
        """判页认不出 ⇒ **先退出去**，而不是原地等到超时。

        见 ``STRANGER_RECOVER_STEPS``（为什么是返回键、为什么必须有 3 级、
        为什么"按一次判一次"）。这里的职责只有三件：

        1. 第一次进来时记住「当时在跑哪条任务的第几步」（逃生成功后要退回去重做）；
        2. 每级动作之间**等够帧数再判**（排除"转场画到一半"）；
        3. 阶梯用尽 ⇒ 抛错收手，走原有的失败路径（不无限按）。
        """
        self.state = CommunityState.RECOVERING
        report = self._stranger_report(page)
        if self._stranger_attempts == 0 and self._stranger_waits == 0:
            # 只记一次：这一趟陌生页是从哪条任务的第几步掉进去的。
            self._stranger_task = self.active_task
            self._stranger_step = self.task_step
        total = len(STRANGER_RECOVER_STEPS)
        if self._stranger_waits < STRANGER_WAIT_FRAMES:
            self._stranger_waits += 1
            self.last_reason = (
                f"陌生页（{report}）：先等 {self._stranger_waits}/{STRANGER_WAIT_FRAMES} 帧，"
                "排除「转场画到一半」再动手"
            )
            return None
        if self._stranger_attempts >= total:
            self.last_reason = (
                f"陌生页（{report}）：返回键 ×2 与左上角箭头都试过，还没退出这一页"
            )
            raise UnrecognizedCommunityScreen(
                f"社区画面认不出（{report}）；"
                f"已按返回键/箭头共 {total} 次都没能退出这一页，"
                "判定为「退不出去的陌生页」，停止并留诊断"
            )
        step = STRANGER_RECOVER_STEPS[self._stranger_attempts]
        self._stranger_attempts += 1
        self._stranger_waits = 0
        index = f"第 {self._stranger_attempts}/{total} 级"
        if step == "back":
            self.last_reason = (
                f"陌生页（{report}）：{index} —— 按系统返回键，把它退掉回到上一层"
            )
            return CommunityAction(
                "stranger_back",
                STRANGER_BACK_ARROW,
                press_back=True,
                source_page="unknown",
                in_page_evidence="按系统返回键离开这个陌生页（画面结构应发生变化）",
                reason=self.last_reason,
            )
        self.last_reason = (
            f"陌生页（{report}）：{index} —— 系统返回键没推动，改点左上角的返回箭头"
        )
        return CommunityAction(
            "stranger_back_arrow",
            STRANGER_BACK_ARROW,
            source_page="unknown",
            in_page_evidence="点左上角的返回箭头离开这个陌生页（画面结构应发生变化）",
            reason=self.last_reason,
        )

    def _on_recovered(self, page) -> None:
        """从陌生页退回来了（这一帧已经判出了已知页）。

        两件事：
        - **把刚才那一步退回来重做**（``task_step -= 1``）：出手那一帧 ``task_step``
          已经翻过去了，不退回来的话下一帧会拿"下一步该在帖子详情"去核信息流 ⇒
          误判成"中间那一下没点中" ⇒ 整轮任务作废。**同一步只准退一次**，
          否则点歪 + 退回来会变成死循环。
        - 账本清零：下一次遇到的是**新的**陌生页，阶梯从头走。
        """
        rewound = False
        if (
            self._stranger_task is not None
            and self._stranger_task == self.active_task
            and self._stranger_step == self.task_step
            and self.task_step > 0
            and self._stranger_rewound_for != self.task_step - 1
        ):
            self._stranger_rewound_for = self.task_step - 1
            self.task_step -= 1
            self.pending_verify = ""
            self._verify_frames = 0
            rewound = True
        self.last_reason = f"陌生页已经退出来了，回到「{page.label}」" + (
            "；刚才那一步退回来重做（同一个位置不会再点第二次）" if rewound else ""
        )
        self._recover_note = (
            f"陌生页已退出（按返回第 {self._stranger_attempts} 级生效），"
            f"回到「{page.label}」"
            + ("；那一步退回来重做" if rewound else "")
        )
        self._stranger_attempts = 0
        self._stranger_waits = 0
        self._stranger_task = None
        self._stranger_step = 0

    def take_recovered_note(self) -> str:
        """取走「刚从陌生页退回来」的日志文案（取一次就清空）。

        ⚠️ 必须**取一次就清**：主循环每帧会先 ``preview`` 再真跑，不清的话同一句会打两遍。
        （``preview`` 会 ``_snapshot`` / ``_restore``，所以试算那一次留下的文案会被还原掉，
        真正被取走的是真跑那一次 —— 与 ``_pending_swipe_*`` 同一套道理。）
        """
        note = self._recover_note
        self._recover_note = ""
        return note

    def _finish_closing(self) -> None:
        """退出社区之后、画面已回到横屏 ⇒ 收工。

        到这一帧之前**一直不抛任何结论**，就是为了让「回大厅」那一步拿到横屏画面
        （见 ``_on_exchange_center`` 的 ``insufficient`` 分支）。
        """
        if self.stop_reason:
            self.state = CommunityState.DONE
            raise RedeemBudgetExhausted(self.stop_reason)
        self._finish("社区页已关闭、画面转回横屏" + self._stuck_note())
        return None

    def _on_landscape(self, screen: np.ndarray) -> Optional[CommunityAction]:
        """横屏帧上的决策。

        ⚠️ **入口那一下与退出那一下都发生在横屏**：从大厅走到网页活动列表走的是横屏
        链路，点完「游戏社区」模拟器才转成竖屏；退出社区之后又会转回来。
        所以这里不能一律「非竖屏就不动」—— 那样入口与收尾永远触发不了。

        ## 入口的出口标志（表 A / 表 B 的 N4）

        点「游戏社区」之后，**必须看到下面两样才算这一步走通**，缺一不可：

        1. **方向证据**：拿到一帧 ``1080x1920``（竖屏画布）。这是「转屏了」。
        2. **页面证据**：那一帧能判成 ``feed_home``（社区信息流，底栏「首页」激活）。

        ⚠️ 2026-10-07 修的就是这里：原来这个状态**只看方向**（还是横屏就再点一次），
        于是有两种失败都判成同一件事：
          - 10:51 点了 2 秒就判失败进收尾（方向变了但画布还是不对 ⇒ 崩）；
          - 10:52 等满 20 秒报「转屏超时」（方向压根没变 ⇒ 重点了 4 次）。
        现在方向之外还看画幅与页面，**判不出的那一刻不会说「没点中」**，
        只会说「还没打开、等」——「认不出」与「没点中」是两件事，混起来就是瞎重试。
        """
        if self.state is CommunityState.WEB_ENTRY:
            self.state = CommunityState.ENTERING
            self.last_reason = "网页活动列表上点「游戏社区」，之后模拟器会切成竖屏"
            return CommunityAction(
                "enter_community",
                WEB_COMMUNITY_ENTRY,
                source_page="web_activity_list",
                target_pages=_COMMUNITY_ENTRY_PAGES,
                reason=self.last_reason,
            )
        if self.state is CommunityState.ENTERING:
            # ⚠️ 这里能收到横屏帧，只说明「**此刻**还没转过来」，
            # 不说明「那一下没点中」—— 转屏动画本身就要一两秒。所以重试的判据是
            # **有界等待**：竖屏通道自己会等 20 秒，进来这里说明那 20 秒已经耗尽了
            # （或者方向对了但画布还不对）。此时才允许再点一次。
            #
            # 次数与间隔由主循环给（``_action_retry_seconds("enter_community")``
            # 比 20 秒那段等待更长），4 次还不行就响亮失败 —— 不会无限点。
            self.last_reason = (
                "已点过入口但这一帧仍是横屏（竖屏通道已等满 "
                f"{_ENTRY_ROTATION_WAIT_SECONDS:.0f} 秒），重新点一次「游戏社区」"
            )
            return CommunityAction(
                "enter_community",
                WEB_COMMUNITY_ENTRY,
                source_page="web_activity_list",
                target_pages=_COMMUNITY_ENTRY_PAGES,
                reason=self.last_reason,
            )
        if self.state is CommunityState.RECOVERING:
            # 逃生门把社区**整个退出去**了（返回键按过头 / 那一页恰好是 H5 的首屏）。
            # 不猜、也不重进（用户 2026-09-26 拍板「回家就是结束」）——
            # 只说清为什么，等状态超时收尾。返回 None 是为了让 10 秒心跳持续吐出这句，
            # 不至于又变成一片空白。
            self.last_reason = (
                "陌生页逃生按返回按过头了：社区已经被退到横屏（网页活动列表）。"
                "这一轮做不下去了，等超时收尾"
            )
            return None
        # 别的状态拿到横屏帧：**不点**，等（多半是转屏动画期间）。
        self.last_reason = f"横屏帧，当前状态={state_label(self.state)}，等待画面转过去"
        return None

    def preview(self, screen: np.ndarray):
        snapshot = self._snapshot()
        try:
            action = self.next_action(screen)
            return action, (self.state, self._confirmed_page)
        finally:
            self._restore(snapshot)

    #: 试算时**不参与回滚**的基础设施字段：整个运行期只读。
    _PREVIEW_STABLE_FIELDS = frozenset({"templates", "glyphs", "plan"})

    def _snapshot(self) -> dict[str, Any]:
        """保存状态机字段供预览还原，仅排除 _PREVIEW_STABLE_FIELDS。"""
        return snapshot_state(self, stable=self._PREVIEW_STABLE_FIELDS)

    def _restore(self, snapshot: dict[str, Any]) -> None:
        # 传 stable：只读基础设施既不进快照，也不该在还原时被当成「新增字段」删掉。
        restore_state(self, snapshot, stable=self._PREVIEW_STABLE_FIELDS)

    # ---- 各页的处理 ----

    def _on_network_error(self, screen: np.ndarray, page) -> CommunityAction:
        """在网络异常页执行有界刷新。

        同一异常页仅登记一次刷新；刷新阶段白屏或未知画面先等待。
        """
        if self.state is not CommunityState.REFRESHING:
            self._network_refreshes += 1
        if self._network_refreshes > NETWORK_REFRESH_LIMIT:
            self.state = CommunityState.BLOCKED
            raise RuntimeError(
                f"社区网页这次运行里已经拉了 {self._network_refreshes - 1} 次活，"
                "每次还是「网络连接异常」；H5 起不来了（网络断了 / 活动页维护中），"
                "停止并留诊断"
            )
        self.state = CommunityState.REFRESHING
        return CommunityAction(
            "refresh_community_page",
            NETWORK_PULL_START,
            swipe_end=NETWORK_PULL_END,
            source_page=page.name,
            in_page_evidence="「网络连接异常，下拉刷新」这一页消失（刷新后落回社区页面）",
            reason=(
                "H5 报「网络连接异常，下拉刷新」，照它要求的做：往下拖一屏触发刷新"
                f"（第 {self._network_refreshes}/{NETWORK_REFRESH_LIMIT} 次）"
            ),
        )

    def _on_image_viewer(self, screen: np.ndarray, page) -> CommunityAction:
        """恢复图片查看器：通过返回键退出，不猜测固定目标页或关闭坐标。

        查看器标定黑色行占比约 0.828~0.837。
        """
        viewer = pages.detect_image_viewer(screen)
        point = (
            viewer.center
            if viewer is not None
            else (screen.shape[1] // 2, screen.shape[0] // 2)
        )
        self.state = CommunityState.IMAGE_VIEWER
        return CommunityAction(
            "dismiss_image_viewer",
            point,
            press_back=True,
            source_page=page.name,
            in_page_evidence="图片查看器消失（退回社区页面）",
            reason="整屏只剩一张帖子里的图（上下都是纯黑），按返回键关掉这个查看器",
        )

    def redeem_item_label(self) -> str:
        """在途那一笔是清单里的哪件商品（日志/对账文案用）。

        ⚠️ 对账现场必须**说清是哪件商品**：现场那次只写「一次兑换」，
        事后要对照「行动力*30 已 2/2」才知道扣的是哪一笔。
        """
        card = self.redeem_pending_card
        if card is None:
            card = self.redeem_card
        if card is None:
            return "这一笔兑换"
        for target in self.plan:
            if target.card == card:
                return f"卡{card}「{target.name}」"
        return f"卡{card}"

    def _on_redeem_done(self, screen: np.ndarray, page) -> CommunityAction:
        """确认兑换成功提示，并登记后续限购计数核对要求。

        收起弹窗后允许回到兑换中心或商品详情；提示本身不证明计数已经更新。
        """
        self.state = CommunityState.REDEEM_DONE
        # 可信回执到了 ⇒ 这一笔事务结束。**只有这里**能清掉在途标记：
        # 于是「同一笔只提交一次」不靠各页自觉，而靠这一个入口收口。
        if self.redeem_pending:
            card = self.redeem_pending_card
            before = self.progress.redeemed.get(card) if card is not None else None
            if before is not None:
                self.redeem_expected_count = before + 1
            self.redeem_pending = False
            self.redeem_pending_card = None
            self._confirm_clicked = False
            # 走到回执 = 这一圈真的有业务结果，循环账清零。
            self.redeem_open_attempts = 0
        return CommunityAction(
            "ack_redeem_done",
            REDEEM_CONFIRM,
            source_page=page.name,
            target_pages=("exchange_center", "item_detail"),
            reason="兑换成功弹窗，点「确认」收起（收起后一次退两级，落回兑换中心）",
        )

    def _on_order_confirm(self, screen: np.ndarray, page) -> Optional[CommunityAction]:
        self.state = CommunityState.ORDER_CONFIRM
        point = locate_green_button(screen)
        if self.redeem_pending:
            # 常态下走不到这里（``next_action`` 的「事务在途」闸门已先一步返回 None）。
            # 留着是为了「闸门被谁调换顺序也不会有第二次提交」—— 它守的是钱。
            self.last_reason = (
                f"{self.redeem_item_label()}的「确认兑换」已发出，只等这一笔的回执"
            )
            return None
        if point is None:
            if not self._confirm_clicked:
                # 仅提交前未识别到可用确认按钮时进入失败分支。
                # 未识别到按钮不等于已经证实余额不足。
                self.redeem_failed = True
                self.stop_reason = (
                    "兑换失败：订单确认页的「确认兑换」是灰的（多半积分不够）"
                )
                # 此处仍在订单确认页，退出社区后才进入 CLOSING。
                return CommunityAction(
                    "back_from_redeem_failed",
                    REDEEM_CONFIRM,
                    source_page=page.name,
                    target_pages=("item_detail",),
                    press_back=True,
                    reason="兑换点不动 —— 先退回商品详情；失败现场已在发出前存图",
                )
            # ⚠️ 点过「确认兑换」之后按钮会变禁用暗绿（颜色定位找不到），而结果要
            # **>7 秒**（实测 3~40 秒）才弹。这**不是**故障，是正常的「等结果」——
            # 所以这里返回 None（不出手、等下一帧），**不要**报错：
            # 报错会被主循环当成「画面认不出」去重试，白等一轮还容易误判。
            # 状态超时（`_TIMEOUT_SECONDS` 里给得比最长等待更宽）才是这条等待的上限。
            self.last_reason = "订单确认页按钮已是禁用态，等兑换结果（实测 3~40 秒）"
            return None
        self._confirm_clicked = True
        # 事务在途：从这里开始到 ``redeem_done`` 之间，**不再发任何输入**。
        self.redeem_pending = True
        self.redeem_pending_card = self.redeem_card
        return CommunityAction(
            "confirm_redeem",
            point,
            source_page=page.name,
            target_pages=("redeem_done", "item_detail"),
            reason="订单确认页，点「确认兑换」（位置逐帧现量；这一笔只提交一次）",
        )

    def _on_item_detail(self, screen: np.ndarray, page) -> CommunityAction:
        if self.redeem_expected_count is not None:
            return CommunityAction(
                "back_to_check_redeem_count",
                ITEM_BACK,
                press_back=True,
                source_page=page.name,
                target_pages=("exchange_center",),
                reason="上一笔已有成功回执，返回兑换中心核对限购计数",
            )
        if self.redeem_failed:
            # 从商品详情返回兑换中心；最终关闭社区前不进入 CLOSING。
            self.state = CommunityState.ITEM_DETAIL
            return CommunityAction(
                "back_from_item_failed",
                ITEM_BACK,
                source_page=page.name,
                target_pages=("exchange_center", "exchange_empty"),
                press_back=True,
                reason="兑换失败，从商品详情退回兑换中心",
            )
        self.state = CommunityState.ITEM_DETAIL
        if self.redeem_pending:
            # 上一笔已提交、回执还没确认 ⇒ **不重新开单**（现场那次就是从这里又走了一遍
            # 「立即兑换 → 确认兑换」，把同一件商品提交了第二次）。
            self.last_reason = (
                f"{self.redeem_item_label()}的「确认兑换」已发出，回执未确认；"
                "先不重新开单，等这一笔的结果"
            )
            return None
        # 到了商品详情 ⇒ 「点开商品」这一圈算走通了，陌生页循环账清零。
        self.redeem_open_attempts = 0
        # 即将进订单确认页：把「点过确认没有」清零，好让下一页区分
        # 「一进来就灰」（兑不了）和「点过之后变灰」（等结果）。
        self._confirm_clicked = False
        point = locate_bottom_green_button(screen)
        return CommunityAction(
            "open_order_confirm",
            point,
            source_page=page.name,
            target_pages=("order_confirm",),
            reason="商品详情，点「立即兑换」进入订单确认（位置逐帧现量）",
        )

    def _on_exchange_empty(self, screen: np.ndarray, page) -> CommunityAction:
        """处理兑换空列表，H5 返回可能回到信息流或任务页。"""
        self.state = CommunityState.EXCHANGE
        # H5 历史栈允许返回 feed_home 或 tasks_page，不假定唯一入口。
        return CommunityAction(
            "leave_empty_exchange",
            EXCHANGE_BACK,
            source_page=page.name,
            target_pages=("tasks_page", "feed_home"),
            reason="兑换中心是空列表（偶发），点左上角 `<` 退回上一页（我的任务或信息流）",
        )

    def _on_exchange_center(self, screen: np.ndarray, page) -> Optional[CommunityAction]:
        readout = None
        if self.redeem_expected_count is not None:
            readout = read_exchange(screen, self.glyphs)
            card = self.redeem_card
            count = readout.limits.get(card) if card is not None else None
            if count is None or count[0] != self.redeem_expected_count:
                self.last_reason = (
                    f"{self.redeem_item_label()}已有成功回执，等待限购计数更新至"
                    f" {self.redeem_expected_count}（当前={count or '读不出'}）"
                )
                return None
            self.redeem_expected_count = None
            self.redeem_card = None
        self.state = CommunityState.EXCHANGE
        if self.via_exchange:
            # 经兑换中心的获取积分入口进入任务页；底部「我的」不是任务入口。
            self.via_exchange = False
            return CommunityAction(
                "goto_tasks_card",
                EXCHANGE_GAIN_POINTS_CARD,
                source_page=page.name,
                target_pages=("tasks_page",),
                reason="路过兑换中心，点「获取积分卡」进我的任务（这一帧不做兑换决策）",
            )
        if self.progress.signed_in is None and page.name in (
            "exchange_center",
            "exchange_empty",
        ):
            # 签到状态尚未确认时，经兑换中心进入任务页就地签到。
            return CommunityAction(
                "goto_tasks_card",
                EXCHANGE_GAIN_POINTS_CARD,
                source_page=page.name,
                target_pages=("tasks_page",),
                reason=(
                    f"进社区落在「{page.label}」、签到还没做 ⇒ 点「获取积分卡」"
                    "进我的任务，在签到日历上就地签到"
                ),
            )
        if self.redeem_failed:
            # 上一次兑换没成（多半是积分不够）⇒ 不再试，直接退社区收工。
            # 失败现场已经在 ``back_from_redeem_failed`` 那一下存过图。
            self.state = CommunityState.CLOSING
            return CommunityAction(
                "leave_exchange",
                EXCHANGE_CLOSE,
                source_page=page.name,
                target_pages=("web_activity_list",),
                reason=(
                    f"{self.stop_reason}；点兑换中心右上角 ✕ 退出社区"
                    "（真机实测：这一下关的是**整个社区**，一步回到横屏）"
                ),
            )
        if readout is None:
            readout = read_exchange(screen, self.glyphs)
        for card, value in readout.limits.items():
            if value is not None:
                self.progress.redeemed[card] = value[0]
        step = plan_redeem(readout, plan=self.plan)
        self.last_redeem = step
        if step.kind == "open_card" and step.point is not None:
            # 有界尝试打开商品，识别到详情页后清理打开重试账本。
            self.redeem_open_attempts += 1
            if self.redeem_open_attempts > REDEEM_OPEN_ATTEMPT_LIMIT:
                # 先写一句 ``last_reason``：结论要经门槛两帧确认，主循环随后还会等
                # 到 ``EXCHANGE`` 超时才收尾，这段静默期里心跳日志得说清在等什么。
                self.last_reason = (
                    f"兑换中心连点 {REDEEM_OPEN_ATTEMPT_LIMIT} 次都没判出商品详情，"
                    "判定这一层反复认不出，准备停止并留证据"
                )
                raise UnrecognizedCommunityScreen(
                    f"兑换中心连点 {REDEEM_OPEN_ATTEMPT_LIMIT} 次「商品卡」都没能判出商品详情"
                    f"（这一圈最近落点={self.last_page.name if self.last_page else '未知'}，"
                    f"判页依据={self.last_page.describe() if self.last_page else '无'}）；"
                    "判定为「兑换中心这一层反复认不出」，停止并留诊断"
                )
            self.redeem_card = step.card
            return CommunityAction(
                "open_item",
                step.point,
                source_page=page.name,
                target_pages=("item_detail",),
                reason=f"卡{step.card}：{step.reason}",
            )
        if step.kind == "insufficient":
            # 余额不够 —— 这是**正常业务退出**（退出码 2），不是故障。
            #
            # ⚠️ 但**不在这里直接抛**：此刻人还停在社区的竖屏页面里，直接抛出去，
            # 收尾那步要拿横屏通道去取图，会抛「render size changed」——
            # 于是「资源耗尽」这条正常结论会变成一次看不懂的失败，
            # 而且模拟器被留在竖屏（下一个任务连大厅都回不去）。
            # 所以先按正常出口退出社区、等转回横屏，到横屏那一帧再抛
            # （抛的时机在 ``_finish_closing``）。
            self.stop_reason = step.reason
            self.state = CommunityState.CLOSING
            return CommunityAction(
                "leave_exchange",
                EXCHANGE_CLOSE,
                source_page=page.name,
                target_pages=("web_activity_list",),
                reason=(
                    f"{step.reason}；点兑换中心右上角 ✕ 退出社区"
                    "（真机实测：这一下关的是**整个社区**，一步回到横屏）"
                ),
            )
        if step.kind == "done":
            # ⚠️ 与 ``_on_feed`` 里那句 ``close_community`` **同形**（``CLOSING`` +
            # 目标 ``web_activity_list``）：两处都是「关掉整个社区」，只是那一颗 ✕
            # 长在信息流右上角、这一颗长在兑换中心右上角。同一种语义就只该有一种写法。
            self.state = CommunityState.CLOSING
            return CommunityAction(
                "leave_exchange",
                EXCHANGE_CLOSE,
                source_page=page.name,
                target_pages=("web_activity_list",),
                reason="兑换清单已跑满，点兑换中心右上角 ✕ 退出社区（一步回横屏）",
            )
        if step.kind == "retry_empty":
            return CommunityAction(
                "leave_empty_exchange",
                EXCHANGE_BACK,
                source_page=page.name,
                in_page_evidence="空列表态退回，准备重进",
                reason=step.reason,
            )
        raise CommunityDataMissing(f"兑换中心无法决策：{step.reason}")

    def _on_tasks(self, screen: np.ndarray, page) -> CommunityAction:
        """在任务页处理签到、浏览三次和分享一次。

        每轮执行后回任务页以已完成按钮核对结果，不以脚本步数代替任务进度。
        重试有上限；未完成的轮次按任务账本处理。
        """
        self.state = CommunityState.TASKS
        if self.progress.signed_in is None and self.active_task is None:
            # 使用任务页日历就地签到，不依赖 H5 历史返回。
            claim = pages.locate_tasks_signin_claim(screen, self.templates)
            if claim is not None:
                self.signin_clicked = True
                return CommunityAction(
                    "tap_signin_in_tasks",
                    claim,
                    source_page=page.name,
                    target_pages=("signin_done",),
                    reason=(
                        "我的任务页签到日历上有「领」角标（今天还没签）⇒ 点那一格签到"
                        f"（角标现找、落点 {claim}；角标只在今日可领格出现，"
                        "签到完成后会消失）"
                    ),
                )
            # 没有「领」角标 ⇒ 今天这一格已经领过。这是**页面事实**，不是猜：
            # 角标随签到消失，实测签到后同一页最高只到 0.42（阈 0.82）。
            self.progress.signed_in = True
            self.last_reason = (
                "我的任务页签到日历上没有「领」角标 ⇒ 今天已经签过，接着跑任务"
            )
        rows = pages.observe_task_rows(screen, self.templates)
        self.progress.tasks = {row.key: row.state for row in rows}
        unknown = [row.label for row in rows if row.state == "unknown"]
        if unknown:
            raise CommunityDataMissing(
                "「我的任务」有三行认不出做没做：" + "、".join(unknown)
            )
        if self.active_task is not None:
            key = self.active_task
            script = TASK_SCRIPT.get(key, ())
            why = ""
            if self.task_step < len(script):
                if self.task_step == 0:
                    # 尚未进入任务脚本时不登记已执行轮次，继续尝试启动任务。
                    return self._start_task(key, page)
                # ⚠️ 走了一半作废 ⇒ **必须记账**，否则是**死循环**：
                # 「作废 → 回任务页 → 重排 → 又作废」那一串动作名相邻两两都不同
                # （``start_task`` / ``task_xx_1`` / ``back_to_tasks_via_exchange`` /
                # ``goto_tasks_card``）⇒ 主循环那本「同一动作 4 次」的账**记不到它**，
                # 而每次点击都会刷新 ``absolute_started``、绝对超时也兜不住。
                # 项目红线：绝不死循环。
                why = (
                    f"任务「{TASK_LABELS.get(key, key)}」这一轮没跑完就回来了"
                    "（中途那一下没生效）"
                )
            retry = self._reconcile_task(rows, page, why=why)
            if retry is not None:
                return retry
        pending = next(
            (row for row in rows if row.is_todo and row.key not in self.stuck_tasks),
            None,
        )
        if pending is not None:
            if pending.key in TASK_SCRIPT:
                return self._start_task(pending.key, page)
            # 页面上有这一行、却没有对应脚本 ⇒ 记一笔「今天做不成」，别在这儿空转。
            self.stuck_tasks.add(pending.key)
            self.last_reason = f"任务「{pending.label}」没有执行脚本，跳过它继续"
        # 已有停止原因时不再进入兑换。
        if not self._redeem_finished() and not self.stop_reason:
            return CommunityAction(
                "goto_exchange",
                TASKS_GOTO_EXCHANGE,
                source_page=page.name,
                target_pages=("exchange_center", "exchange_empty"),
                reason="三条任务都有结论了，走「去兑换」进兑换中心",
            )
        # 使用任务页关闭控件退出社区，等待实际横屏方向证据。
        self.state = CommunityState.CLOSING
        return CommunityAction(
            "leave_tasks",
            TASKS_CLOSE,
            source_page=page.name,
            target_pages=("web_activity_list",),
            reason="任务与兑换都完成，点我的任务右上角 ✕ 一步退出社区（不依赖 H5 历史返回）",
        )

    def _start_task(self, key: str, page) -> CommunityAction:
        """点这一行的「去完成」，并把**这一轮**的脚本从头排上。

        ⚠️ 一轮 = 把 ``TASK_ROUND_TIMES`` 次连续做完（见 ``TASK_SCRIPT``）。
        所以这里排上的是整轮的动作序列，中途**不回**「我的任务」。
        """
        self.active_task = key
        self.task_step = 0
        self.like_reswipes = 0
        self.like_point = None
        self.feed_icon_reswipes = 0
        self.pending_verify = ""
        self._verify_frames = 0
        # 新一轮从头排脚本 ⇒ 上一轮的滑动手势账本证据全部作废。
        self._pending_swipe_name = None
        self._pending_swipe_tops = None
        self._pending_swipe_streak = 0
        label = TASK_LABELS.get(key, key)
        return CommunityAction(
            "start_task",
            (TASKS_BUTTON_X, TASK_BUTTON_Y[key]),
            source_page=page.name if page is not None else "tasks_page",
            target_pages=("feed_home",),
            reason=f"任务「{label}」还没完成，点它那行的「去完成」",
        )

    def _reconcile_task(
        self, rows, page, *, why: str = ""
    ) -> Optional[CommunityAction]:
        """回到「我的任务」时给刚跑完的那条任务**对账**（一轮一次）。

        返回 ``None`` 表示这条已经了结（做成了 / 判定今天做不成），调用方接着挑下一条；
        返回一个动作表示「还没做成，原地再来一轮」。

        ``why`` 非空表示这一轮**没跑完就回来了**（中途作废）—— 这种也要记账，
        消息里要如实说清楚，别让它看起来像「跑完一整轮仍然没成」。
        """
        key = self.active_task
        if key is None:  # pragma: no cover - 调用方已经判过
            return None
        row = next((item for item in rows if item.key == key), None)
        label = row.label if row is not None else TASK_LABELS.get(key, key)
        self.active_task = None
        self.task_step = 0
        self.pending_verify = ""
        self._verify_frames = 0
        self.feed_icon_reswipes = 0
        # 对账 = 这一轮了结 ⇒ 滑动手势的账本证据一并作废（下一轮重新立基线）。
        self._pending_swipe_name = None
        self._pending_swipe_tops = None
        self._pending_swipe_streak = 0
        # ⚠️ 顺序要紧：先清 ``pending_verify`` 再清 ``like_point``。
        # 反过来的话，万一中间有一帧接着跑，``_evidence_seen`` 会因为
        # 「要验变绿、却没点过」而抛 —— 那是接线自检，不该在对账路径上响。
        self.like_point = None
        lead = f"{why}；" if why else ""
        if row is not None and row.is_done:
            self.task_attempts.pop(key, None)
            self.last_reason = f"{lead}任务「{label}」做成了，计数已推进"
            return None
        attempts = self.task_attempts.get(key, 0) + 1
        self.task_attempts[key] = attempts
        if attempts >= TASK_ATTEMPT_LIMIT:
            self.stuck_tasks.add(key)
            self.last_reason = (
                f"{lead}任务「{label}」连着 {attempts} 轮都没让这一行变成「已完成」，"
                "判定今天做不成，跳过它继续跑别的"
            )
            return None
        self.last_reason = (
            f"{lead}任务「{label}」第 {attempts} 轮结束，这一行还没变成「已完成」，"
            "再来一轮"
        )
        return self._start_task(key, page)

    def _drive_task(self, screen: np.ndarray, page) -> Optional[CommunityAction]:
        """按当前任务步骤及来源页执行动作。

        换页步骤等待目标页面；页内步骤等待相应证据。点赞先定位未点赞控件，
        再核对状态变化。来源不符时放弃当前尝试，不使用盲点坐标。
        """
        key = self.active_task
        if key is None:  # pragma: no cover - 调用方已经判过
            return None
        label = TASK_LABELS.get(key, key)
        script = TASK_SCRIPT.get(key, ())
        # 保留 active_task 直到回任务页核对；脚本结束前先处理待验证步骤。
        if self.pending_verify:
            issued = script[self.task_step - 1] if self.task_step else None
            if issued is None:  # pragma: no cover - pending_verify 只由出手那一帧设置
                self.pending_verify = ""
            else:
                verdict = self._await_step_result(screen, page, issued, label)
                if verdict is not None:
                    return verdict
            # 待验证步骤仍存在时继续等待，清空后推进同一轮任务。
                if self.pending_verify:
                    return None
        if self.task_step >= len(script):
            return self._return_to_tasks(
                screen, page, f"任务「{label}」一轮动作做完，回去核对计数"
            )
        step = script[self.task_step]
        if page.name != step.page:
            return self._return_to_tasks(
                screen,
                page,
                f"任务「{label}」第 {self.task_step + 1} 步该在「{step.page}」动手，"
                f"实际停在「{page.name}」——中间那一下没点中",
            )
        # 「位置运行时现找」那一步找出来的点；别的步保持 ``None``（用脚本里写的）。
        located: Optional[tuple[int, int]] = None
        if step.kind == "tap_like":
            found = pages.locate_card_like(screen, self.templates)
            if found is None:
                # 动态寻找未点赞控件；没有候选时有界滑动或结束当前尝试。
                counted = self._register_swipe_emission(
                    "task_like_reswipe", pages.feed_band_tops(screen)
                )
                if counted:
                    if self.like_reswipes >= LIKE_RESWIPE_LIMIT:
                        return self._return_to_tasks(
                            screen,
                            page,
                            f"任务「{label}」连滑 {self.like_reswipes} 屏都没找到一颗"
                            "还没点过的 👍，本遍作废",
                        )
                    self.like_reswipes += 1
                    note = f"（第 {self.like_reswipes}/{LIKE_RESWIPE_LIMIT} 次）"
                else:
                    note = (
                        f"（仍在等第 {self.like_reswipes} 屏生效："
                        "上一滑还没执行，主循环同名动作节流中，不重复记账）"
                    )
                return self._step_action(
                    "task_like_reswipe",
                    TaskStep(
                        "swipe",
                        "feed_home",
                        FEED_TASK_SCROLL_START,
                        "",
                        evidence="信息流再滚动一屏，换一屏卡片（本页不变）",
                        end=FEED_TASK_SCROLL_END,
                    ),
                    page,
                    reason=(
                        f"任务「{label}」：这一屏没有还没点过的 👍，"
                        f"往下滑一屏再找{note}"
                    ),
                )
            self.like_reswipes = 0
            self._pending_swipe_name = None
            self._pending_swipe_tops = None
            self._pending_swipe_streak = 0
            self.like_point = found
            located = found
        elif step.kind == "tap_post":
            # 定位全宽正文区域；无候选时结束当前尝试，不使用盲点坐标。
            found = pages.locate_feed_post_tap(screen, FEED_FIRST_POST)
            if found is None:
                return self._return_to_tasks(
                    screen,
                    page,
                    f"任务「{label}」在信息流里找不到一段可以安全点开的通栏正文"
                    "（整屏只有图片 / 只有标题 / 空白），不蒙着点，本遍作废",
                )
            located = found
        self.task_step += 1
        if located is not None:
            # 现找出来的点要**把依据写进 reason**：日志里只看到坐标的话，
            # 下次再出问题就分不清「现找算错了」还是「点没生效」。
            if step.kind == "tap_post":
                why = (
                    f"任务「{label}」：现找出来的正文段落带在 {located}"
                    f"（通栏 ≥{pages.FEED_TAP_SPAN_MIN}px + 白底 + 有字 + 不是图片），点它"
                )
            else:
                why = f"任务「{label}」：现找出来的 👍 在 {located}（空心 = 还没点过），点它"
        else:
            why = f"任务「{label}」：{step.note}"
        action = self._step_action(
            f"task_{key}_{self.task_step}",
            step,
            page,
            reason=why,
            # ⚠️ 位置是**现找出来的**，不是脚本里写死的 ⇒ 用 ``point`` 覆盖传下去。
            # 脚本那一步的 ``point`` 是 ``None``（见 ``TaskStep.point``）。
            point=located,
        )
        if step.verify:
        # 页内动作登记待验证状态，后续根据页面证据推进。
            self.pending_verify = step.verify
            self._verify_frames = 0
        return action

    def _step_action(
        self,
        name: str,
        step: "TaskStep",
        page,
        *,
        reason: str,
        point: Optional[tuple[int, int]] = None,
    ) -> CommunityAction:
        """把脚本里的一步包装成带出口验收的动作。

        ``point`` 给「位置运行时现找」的那些步用（``TaskStep.point is None``）：
        调用方先把位置找出来，再从这里覆盖进去。⚠️ 两边都没给就**当场抛** ——
        静默退回 ``(0, 0)`` 会在屏幕左上角点一下，那种失败最难查。

        ⚠️ 换页的一步只写 ``next_page``，另外两个是**全局异常态**（签到弹窗可能迟到
        一分多钟、网络异常页会把 H5 弄死）；它们出现时状态机会优先处理，
        所以必须让这一步的验收放行，否则会卡在「页面既不是来源也不是目标」的缝里。
        """
        target = point if point is not None else step.point
        if target is None:
            raise RuntimeError(
                f"任务脚本里第 {self.task_step} 步（{name}）没有点击点："
                "脚本写的是「位置运行时现找」，但调用方没把找出来的点传进来"
            )
        if step.next_page:
            evidence = {
                "target_pages": (step.next_page, "signin_done", "network_error"),
            }
        else:
            evidence = {"in_page_evidence": step.evidence}
        if step.kind == "swipe":
            return CommunityAction(
                name,
                target,
                swipe_end=step.end,
                dwell_seconds=step.dwell_seconds,
                source_page=page.name,
                reason=reason,
                **evidence,
            )
        return CommunityAction(
            name,
            target,
            dwell_seconds=step.dwell_seconds,
            source_page=page.name,
            reason=reason,
            **evidence,
        )

    def _await_step_result(
        self, screen: np.ndarray, page, step: "TaskStep", label: str
    ) -> Optional[CommunityAction]:
        """上一步已经出手，等它的业务结果。

        ⚠️ **绝不出手第二次**：那颗 👍 是开关，第一次其实生效了而我们没读到时
        再点一次会把赞**取消**掉。所以这里只等、不对就作废本遍 —— 交给「我的任务」
        对账去判要不要再来一遍（计数才是权威）。

        返回值只有两种：
        * ``None``  —— 要么「还在等」（``pending_verify`` 仍非空），
          要么「**这一步做成了**」（已清空）。调用方靠 ``pending_verify`` 区分，
          看到清空就**接着推本轮的下一步**。
        * ``CommunityAction`` —— 等超了帧数上限，本遍作废回「我的任务」对账。
        """
        if self._evidence_seen(screen, self.pending_verify):
            self.pending_verify = ""
            self._verify_frames = 0
            self.last_reason = f"任务「{label}」：已看到「{step.evidence}」，这一步做成了"
            # 单步验证通过后继续当前任务轮次，不提前返回任务页。
            return None
        self._verify_frames += 1
        if self._verify_frames >= _VERIFY_FRAME_LIMIT:
            self.pending_verify = ""
            self._verify_frames = 0
            return self._return_to_tasks(
                screen,
                page,
                f"任务「{label}」出手之后等了 {_VERIFY_FRAME_LIMIT} 帧也没看到"
                f"「{step.evidence}」，本遍作废（不重复点，怕点反）",
            )
        self.last_reason = (
            f"任务「{label}」已出手，等看到「{step.evidence}」"
            f"（第 {self._verify_frames}/{_VERIFY_FRAME_LIMIT} 帧）"
        )
        return None

    def _evidence_seen(self, screen: np.ndarray, verify: str) -> bool:
        """``verify`` 这一项在当前帧上成立了吗。

        ⚠️ 只认有实测依据的检查项。没有检查项（``verify=""``）意味着这一步的验收
        靠换页或下一帧重判画面，这里不拦 ⇒ 返回 True。

        ⚠️ 是**实例方法**（不再是 ``staticmethod``）：「变绿了没有」必须读
        **刚点下去的那一颗**（``self.like_point``）。老写法读的是写死的框，
        而那一块是 tab 栏 ⇒ 这道验收恒为「没变」，每遍都会白等 8 帧再作废。
        """
        if verify == _VERIFY_LIKE_ON:
            if self.like_point is None:
                # 没点过任何一颗却要验「变绿了」⇒ 接线断了（只有出手那一帧会设它）。
                # 报错而不是猜：猜「绿了」会把没做的事记成做成了。
                raise RuntimeError(
                    "要验收「👍 变绿了」，但这一轮一次都没点过（like_point 为空）；"
                    "接线断了（见 _drive_task 的 tap_like 分支）"
                )
            return card_like_is_on(screen, self.like_point) is True
        return True

    def _register_swipe_emission(self, name: str, tops: list[int]) -> bool:
        """根据页面结构变化更新滑动账本。

        首次记账同时建立基线；后续正文带变化才推进计数，未变化则累计等待帧。
        预览与实际决策共用同一帧，跨帧账本必须由快照机制完整恢复。
        """
        if self._pending_swipe_name != name or self._pending_swipe_tops is None:
            # 第一滑（或上一个手势已被别的动作打断）⇒ 记账并立基线。
            self._pending_swipe_name = name
            self._pending_swipe_tops = tops
            self._pending_swipe_streak = 0
            return True
        prev = self._pending_swipe_tops
        # ``strict=False``：长度不等那一支由前面的 ``or`` 短路包住了，走到 ``zip`` 时
        # 两条带子必然等长；显式声明只是别让 zip 静默截断（ruff B905）。
        moved = len(prev) != len(tops) or any(
            abs(a - b) >= SWIPE_MOVE_MIN_PX for a, b in zip(prev, tops, strict=False)
        )
        if moved:
            # 上一滑执行了 ⇒ 记账，拿当前帧当新基线。
            self._pending_swipe_tops = tops
            self._pending_swipe_streak = 0
            return True
        self._pending_swipe_streak += 1
        if self._pending_swipe_streak > SWIPE_UNEXECUTED_FRAME_LIMIT:
            raise RuntimeError(
                f"动作 {name} 连发 {self._pending_swipe_streak} 帧都没看到页面滚动："
                "滑动手势一直没被执行（主循环节流没放开 / 页面锁滚动），"
                "停止并留诊断——这与「滚了几屏没找到目标」是两回事"
            )
        return False

    def _return_to_tasks(self, screen: np.ndarray, page, reason: str) -> CommunityAction:
        """通过兑换入口返回任务页。

        依据入口可见性决定点击或有界回滑；达到预算或停滞条件时结束尝试。
        """
        if page.name == "feed_home":
            if not pages.feed_exchange_icon_visible(screen, self.templates):
                counted = self._register_swipe_emission(
                    "feed_scroll_back_for_exchange", pages.feed_band_tops(screen)
                )
                if counted:
                    if self.feed_icon_reswipes >= FEED_ICON_RESWIPE_LIMIT:
                        raise CommunityDataMissing(
                            f"往回滚了 {self.feed_icon_reswipes} 次，信息流顶部还是看不见"
                            "「兑换」图标，没法经兑换中心回我的任务（入口可能搬家了）"
                        )
                    self.feed_icon_reswipes += 1
                    note = f"（第 {self.feed_icon_reswipes}/{FEED_ICON_RESWIPE_LIMIT} 次）"
                else:
                # 区分已有结构变化后的停滞与始终没有变化，分别使用对应等待预算。
                    if (
                        self.feed_icon_reswipes >= 2
                        and self._pending_swipe_streak >= FEED_ICON_STUCK_FRAMES
                    ):
                        raise CommunityDataMissing(
                            f"往回滚了 {self.feed_icon_reswipes} 次，画面上又连着 "
                            f"{self._pending_swipe_streak} 次纹丝不动（已经滚到顶了），"
                            "信息流顶部还是看不见「兑换」图标，没法经兑换中心回我的任务"
                            "（入口可能搬家了）"
                        )
                    note = (
                        f"（第 {self.feed_icon_reswipes} 次滑出去之后画面还没落定，"
                        "再滚一次看）"
                    )
                return CommunityAction(
                    "feed_scroll_back_for_exchange",
                    FEED_ICON_SCROLL_START,
                    swipe_end=FEED_ICON_SCROLL_END,
                    source_page=page.name,
                    in_page_evidence="信息流往回滚一屏，把顶部四宫格露出来（本页不变）",
                    reason=(
                        f"{reason}；这一屏看不见「兑换」图标（八成滚下去了），"
                        f"先往回滚一屏再问{note}"
                    ),
                )
            self.feed_icon_reswipes = 0
            self._pending_swipe_name = None
            self._pending_swipe_tops = None
            self._pending_swipe_streak = 0
            self.via_exchange = True
            return CommunityAction(
                "back_to_tasks_via_exchange",
                FEED_ICON_EXCHANGE,
                source_page=page.name,
                target_pages=("exchange_center", "exchange_empty"),
                reason=f"{reason}；经兑换中心回我的任务",
            )
        if page.name == "post_detail":
            return CommunityAction(
                "back_to_tasks_from_post",
                POST_BACK,
                source_page=page.name,
                target_pages=("feed_home",),
                reason=f"{reason}；先退回信息流",
            )
        return CommunityAction(
            "back_to_tasks_dismiss_sheet",
            SHARE_CANCEL,
            source_page=page.name,
            target_pages=("post_detail", "feed_home"),
            reason=f"{reason}；先收掉分享面板",
        )

    def _on_feed(self, screen: np.ndarray, page) -> Optional[CommunityAction]:
        self.state = CommunityState.FEED
        if self.active_task is not None:
            return self._drive_task(screen, page)
        if self.stop_reason or self._finishing():
            # 两条路都走「关掉社区 → 转回横屏 → 再收工」：
            # ① 清单兑满（正常完成）；② 积分不够（资源耗尽，退出码 2）。
            # 后者要在横屏那一帧才抛（见 ``_on_landscape``），所以在竖屏页面上
            # 两条路的动作完全一样。
            again = "积分不够，不再兑换" if self.stop_reason else "任务与兑换都完成"
            again += self._stuck_note()
            self.state = CommunityState.CLOSING
            return CommunityAction(
                "close_community",
                FEED_CLOSE,
                source_page=page.name,
                target_pages=("web_activity_list",),
                reason=f"{again}，点信息流右上角的 X 退出社区",
            )
        state = feed_signin_state(screen)
        self.progress.signed_in = state == "done"
        if state == "done":
            self.signin_attempts = 0
            self.signin_wait_frames = 0
            self.signin_unknown_frames = 0
        if state == "unknown":
            # 连续未知达到上限才停止，单帧加载或遮挡先等待。
            self.signin_unknown_frames += 1
            if self.signin_unknown_frames < SIGNIN_UNKNOWN_FRAME_LIMIT:
                self.last_reason = (
                    "信息流上「每日签到」那块暂时读不出颜色"
                    f"（{self.signin_unknown_frames}/{SIGNIN_UNKNOWN_FRAME_LIMIT} 帧，先等）"
                )
                return None
            self.last_reason = (
                "信息流上「每日签到」那块连续 "
                f"{self.signin_unknown_frames} 帧读不出颜色（出界，或画面被弹窗压暗）"
            )
            raise CommunityDataMissing(
                "信息流上「每日签到」图标那块读不出颜色，说不出今天签没签。"
                "**不猜**：猜「已签」会漏签，猜「未签」会白点一下。"
            )
        self.signin_unknown_frames = 0
        if state == "todo":
            if self.signin_attempts < SIGNIN_CLICK_LIMIT and (
                self.signin_attempts == 0
                or self.signin_wait_frames >= SIGNIN_RETRY_FRAMES
            ):
                self.signin_attempts += 1
                self.signin_wait_frames = 0
                self.signin_clicked = True
                return CommunityAction(
                    "tap_signin",
                    FEED_SIGNIN_CLICK,
                    source_page=page.name,
                    # 同页签到以图标变灰或成功弹窗验收，不用本页身份代替回执。
                    in_page_evidence="签到图标由彩色变灰，或出现「签到成功」弹窗",
                    reason=(
                        "「每日签到」图标是彩色的（今天还没签），点它签到；"
                        "等待签到图标变灰或成功弹窗，画面暂未变化不能判定点击失败"
                        f"（第 {self.signin_attempts}/{SIGNIN_CLICK_LIMIT} 次）"
                    ),
                )
            if self.signin_attempts >= SIGNIN_CLICK_LIMIT:
                # 预算耗尽停止重发，继续等待状态超时；未变化不证明签到失败。
                self.last_reason = (
                    f"「每日签到」已生成 {self.signin_attempts} 次点击决策、图标仍是彩色的；"
                    "达到决策预算，不再追加点击，继续等待签到证据"
                )
                return None
            self.signin_wait_frames += 1
            self.last_reason = (
                f"「每日签到」已生成第 {self.signin_attempts}/{SIGNIN_CLICK_LIMIT} 次点击决策，"
                "等图标变灰或签到弹窗出现"
                f"（已等 {self.signin_wait_frames}/{SIGNIN_RETRY_FRAMES} 帧）"
            )
            return None
        # 今天已经签过 ⇒ 去「我的任务」。⚠️ 底栏那个「我的」不是它（见 `_return_to_tasks`）。
        self.via_exchange = True
        return CommunityAction(
            "goto_tasks_via_exchange",
            FEED_ICON_EXCHANGE,
            source_page=page.name,
            target_pages=("exchange_center", "exchange_empty"),
            reason="今天已签到，走「兑换」图标 → 兑换中心 →「获取积分卡」进我的任务",
        )

    def _on_signin_done(self, screen: np.ndarray, page) -> CommunityAction:
        """关闭签到成功弹窗，后续重新识别页面。"""
        self.state = CommunityState.SIGNIN_DONE
        # 弹窗出现就是「签到成功」这个事实本身 —— 无论入口是信息流图标还是
        # 我的任务签到格，都该把进度记下来。
        self.progress.signed_in = True
        return CommunityAction(
            "ack_signin_done",
            SIGNIN_POPUP_CLOSE,
            source_page=page.name,
            # ⚠️ 签到有**两个**入口：信息流的图标、我的任务的签到格。
            # 关闭后回到发起签到的那个页面，所以两个落点都要接受 ——
            # 只写 ``feed_home`` 时，从我的任务签的那一次会判「转场超时」。
            target_pages=("feed_home", "tasks_page"),
            reason="签到成功弹窗，点「关闭」收起（坐标由颜色连通域量出，别照渲染图目测）",
        )

    def _on_post_detail(self, screen: np.ndarray, page) -> CommunityAction:
        self.state = CommunityState.POST_DETAIL
        if self.active_task is not None:
            return self._drive_task(screen, page)
        # 不在任务流程里却停在帖子详情 ⇒ 退回信息流，不在这里乱点。
        self.last_reason = "不在任何任务流程里却停在帖子详情，退回信息流"
        return CommunityAction(
            "post_detail_back",
            POST_BACK,
            source_page=page.name,
            target_pages=("feed_home",),
            reason=self.last_reason,
        )

    def _on_share_sheet(self, screen: np.ndarray, page) -> CommunityAction:
        self.state = CommunityState.SHARE_SHEET
        if self.active_task is not None:
            return self._drive_task(screen, page)
        # 分享任务由 `TASK_SCRIPT` 驱动（帖子详情 → 分享 → 复制链接）。
        # 走到这里说明是**流程外**跑到了分享面板 ⇒ 收掉它。
        self.last_reason = "不在任务流程里却停在分享面板，点「取消」收掉"
        return CommunityAction(
            "cancel_share_sheet",
            SHARE_CANCEL,
            source_page=page.name,
            target_pages=("post_detail", "feed_home"),
            reason=self.last_reason,
        )

    def _redeem_finished(self) -> bool:
        """清单是否已经全部兑满（用最近一次读到的限购次数判断）。"""
        if not self.progress.redeemed:
            return False
        for target in self.plan:
            current = self.progress.redeemed.get(target.card)
            if current is None or current < target.daily_limit:
                return False
        return True

    def _tasks_settled(self) -> bool:
        """三条任务是不是都「有结论」了：**做成了**，或者判定**今天做不成**。

        ⚠️ 为什么不沿用 ``progress.tasks_all_done()``（三条全 done）：那会让路线
        在「有一条今天就是做不成」时**永远出不去** —— 收尾条件永远不满足，于是
        在信息流与我的任务之间来回转到超时。判定做不成的（``stuck_tasks``）也算「有结论」，
        但**会写进收尾日志**（`_on_feed` 把它们的名字串进 reason），不做无声跳过。
        """
        if not self.progress.tasks:
            return False
        for key, state in self.progress.tasks.items():
            if state == "done" or key in self.stuck_tasks:
                continue
            return False
        return True

    def _finishing(self) -> bool:
        """这条路线的事是不是都做完了（三条任务 + 清单兑换）。"""
        return self._tasks_settled() and self._redeem_finished()

    def _stuck_note(self) -> str:
        """今天做不成的任务，拼成一句给人看的话（空串表示没有）。"""
        if not self.stuck_tasks:
            return ""
        labels = "、".join(
            TASK_LABELS.get(key, key) for key in sorted(self.stuck_tasks)
        )
        return f"（今天做不成的任务：{labels}）"

    def _finish(self, reason: str) -> None:
        """收官：轮次 +1，主循环据此在 ``max_cycles`` 满足时收工并回大厅。

        ⚠️ 只能在**没有任何动作要发**的那一帧调它。主循环的次序是
        「先发动作、再看轮次有没有推进」——两者同帧发生时动作会被跳过，
        表现为「明明该点的那一下没点，整条路线却报完成」。
        """
        self.state = CommunityState.DONE
        self.completed_cycles += 1
        self.last_reason = reason


class UnrecognizedCommunityScreen(RuntimeError):
    """社区竖屏画面认不出。与项目里 ``UnrecognizedScreen`` 同义，单独一个名字便于日志区分。"""


class RedeemBudgetExhausted(ResourceExhausted):
    """积分不够继续兑换 —— **正常业务退出**，不是故障（对应退出码 2）。

    ⚠️ 必须继承 ``ResourceExhausted`` 而不是 ``RuntimeError``：主循环靠
    「是不是 ``ResourceExhausted``」决定退出码。挂在 ``RuntimeError`` 下会被
    当成「画面认不出」去等超时，最后报**退出码 1**（故障）—— 明明只是没分了。
    """

    stop_label = "积分不足"


# ── 实跑许可 ──────────────────────────────────────────────────────────────────

#: 预检放行标记，由 modes._preflight_community 调用时读取；不代替运行时判据。
LIVE_RUN_READY = True

#: 还**只**有单次样本、没被第二天真机复验过的地方。闸门放行之后它只当注释用；
#: 一旦哪天要重新关上闸门（改判据 / 客户端改版），把这句话抄进 ``MISSING_LIVE_DATA``
#: 就能立刻恢复成「干跑照常、实跑拦住」。
#:
#: ⚠️ 2026-10-07 更新：横屏段那两个判据**已跨天复验**（活动页选中态换成白字模板，
#: 跨两天 0.8924~1.0000；未选中态跨两天 0.9145/0.991）。剩下的缺口是：
#: ① 三条每日任务的执行坐标只有 10-07 单日样本；
#: ② 行动力**第二次**兑换的链路没有真机帧（`REDEMPTION_PLAN` 定的是每日限购 2）。
MISSING_LIVE_DATA = (
    "三条每日任务的执行脚本里，`FEED_FIRST_POST`（信息流第一张帖子卡）与"
    "`FEED_TASK_SCROLL_*`（滑一次的位移量）只在 2026-10-07 单日样本上验证过；"
    "点赞那颗 👍 已改成模板定位（`card_like_off`，离线分离度 1.0000 vs 0.43、"
    "全库零误报），但**还没在真机上跑完一整轮**；行动力每日限购 2、"
    "但只有第一次兑换的真机帧，第二次的「兑换成功 → 回商品详情 → 再兑一次」链路没有样本"
)


def build_screen_reader(template_root: Path):
    """一次把判页模板与数字字模都加载好（两个都 fail-closed）。"""
    from auto_game_unified.games.epic7.community_numbers import load_digit_glyphs

    return pages.build_page_templates(template_root), load_digit_glyphs(template_root)


# ── 双通道：把竖屏链路接进横屏 Runtime ───────────────────────────────────────


class ChannelSwitch:
    """这条路线当前该走横屏通道还是竖屏通道。

    ## 方向由「路线自己的意图」决定，不是每帧去问窗口

    问一次方向要抓一帧画面（约 1 秒），每帧都问等于给主循环平白加一份开销。所以这里只在**换向的那几秒**里轮询：状态机点了「游戏社区」就
    ``expect_portrait()``，点了「退出社区」就 ``expect_landscape()``；轮询看到窗口
    真的转过去了就锁定，之后一帧都不再问。

    ## 换向途中「还没转过去」时，为什么不能回横屏

    转屏是**带动画的**：窗口渲染尺寸会在中途变化，横屏那套 ``capture()`` 会直接抛
    「LDPlayer render size changed」。所以「已点入口、还没转过去」这段时间照样交给
    竖屏通道 —— 它自己会**等**（``wait_for_portrait``，默认最长 20 秒），等到真的
    竖过来才取图。等不到就说明那一下没点中，由 ``attach_dual_channel`` 退回横屏
    让状态机重点一次。
    """

    LANDSCAPE = "landscape"
    PORTRAIT = "portrait"
    PENDING_PORTRAIT = "pending_portrait"
    PENDING_LANDSCAPE = "pending_landscape"
            # PENDING_EITHER 根据实际方向决定返回后的通道。
    PENDING_EITHER = "pending_either"

    def __init__(
        self,
        portrait: PortraitChannel,
        *,
        log: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.portrait = portrait
        self.state = self.LANDSCAPE
        # 问过多少次方向。测试用它钉「锁定之后不再问」。
        self.probes = 0
        # 「开关与真实方向不一致」这类纠正必须**出声**：它是记录与现实脱节的唯一
        # 证据，不出声就又变成一次「静默走错通道」。
        self._log = log if log is not None else (lambda _message: None)

    def expect(self, target: str) -> None:
        if target == "portrait":
            self.state = self.PENDING_PORTRAIT
        else:
            self.state = self.PENDING_LANDSCAPE

    def expect_either(self) -> None:
        """下一步方向不确定（按返回键退出兑换中心：可能回信息流，也可能回横屏）。"""
        self.state = self.PENDING_EITHER

    def use_portrait(self) -> bool:
        """根据通道状态及实际设备方向决定竖屏采集路径。

        PORTRAIT 沿用当前通道，LANDSCAPE 探测方向并纠正，待定状态以实际方向消歧。
        """
        if self.state == self.PORTRAIT:
            return True
        if self.state == self.PENDING_EITHER:
            # 方向不确定：问一次窗口，按真实方向锁定。只在这一个动作之后用一次，
            # 不会给主循环带来「每帧问方向」的开销。
            self.probes += 1
            portrait_now = self.portrait.is_portrait()
            self.state = self.PORTRAIT if portrait_now else self.LANDSCAPE
            return portrait_now
        if self.state == self.LANDSCAPE:
            # ⚠️ 已锁定横屏，但**先核对真实方向**（见上面 docstring 的「用户点 2」）。
            self.probes += 1
            if not self.portrait.is_portrait():
                return False
            self.state = self.PENDING_PORTRAIT
            self._log(
                "竖屏通道 方向=开关说是横屏、实际已是竖屏 "
                "处理=纠正为竖屏 原因=窗口真实方向与通道记录不一致；"
                "继续按横屏取图会撞「render size changed」并触发失败收尾关掉社区"
            )
            return True
        self.probes += 1
        portrait_now = self.portrait.is_portrait()
        if self.state == self.PENDING_PORTRAIT:
            if portrait_now:
                self.state = self.PORTRAIT
            return True
        # PENDING_LANDSCAPE
        if not portrait_now:
            self.state = self.LANDSCAPE
            return False
        return True

    def demote_to_landscape(self) -> None:
        """等转屏失败 ⇒ 回到横屏判断（让状态机重新点一次入口）。"""
        self.state = self.LANDSCAPE


def attach_dual_channel(runtime: Runtime, portrait: PortraitChannel) -> ChannelSwitch:
    """把竖屏通道接进 ``Runtime`` —— **保留 Runtime 原本的每一层语义**。

    ## 为什么换掉它的四个「原始通道」，而不是在外面垫一层壳

    ``Runtime.capture / click / swipe / back`` 各自还做三件事：查停止请求
    （P 键 / 界面上的 stop 文件）、写运行日志、取图那条再叠一层全局弹窗判据
    （``set_capture_guard``）。在外面垫壳就必须把这些**再实现一遍** —— 那就是
    「同一个行为两份实现」，以后 ``Runtime`` 改了这一份不会跟着改（项目里因为
    「同一事实抄两处」漂移过多次）。所以这里只替换最底下的四个通道，上面每一层照旧。

    ## 代价与防线

    它要写 ``Runtime`` 的四个私有属性，所以：

    ① 先 ``hasattr`` 探一遍 —— 属性被改名会在**开跑前**当场报错，不会静默失效；
    ② 只替换这四个，不新增也不删除任何属性；
    ③ 干跑**完全不接**（`capture` 直接走原实现）：干跑不该去碰 adb、也不该让模拟器转屏；
    ④ 每个替换点先把原实现存下来，横屏段原样转发。

    ⚠️ 只适用于**模拟器后端**（``PortraitChannel`` 走 ADB，不认品牌）。PC 后端由
    ``CommunityRunner`` 在装配前拦下。
    """
    names = ("_capture", "_click", "_swipe", "_back")
    missing = [name for name in names if not hasattr(runtime, name)]
    if missing:
        raise RuntimeError(
            f"Runtime 少了这些通道属性：{missing}。"
            "社区路线的竖屏接入依赖它们，Runtime 改名了就要跟着改"
            "（见 community.attach_dual_channel）。"
        )
    landscape_capture: Callable[[], np.ndarray] = runtime._capture
    landscape_click: Callable[[tuple[int, int]], None] = runtime._click
    landscape_swipe: Callable[[tuple[int, int], tuple[int, int], int], None] = (
        runtime._swipe
    )
    landscape_back: Callable[[], None] = runtime._back
    switch = ChannelSwitch(portrait, log=runtime.log)

    def _fallback_to_landscape(reason: str) -> np.ndarray:
        """竖屏采集失败时仅在实际横屏方向下回退横屏通道；否则继续竖屏重试。"""
        if portrait.is_portrait():
            runtime.log(
                f"竖屏通道 方向=已是竖屏 处理=不退回横屏、留在竖屏继续等 "
                f"原因={reason} 后果=退回横屏会拿竖屏画面撞横屏模板、"
                f"并触发失败收尾把社区关掉"
            )
                # 实际仍为竖屏时重试竖屏采集，方向异常由上层等待逻辑处理。
            return portrait.capture()
        switch.demote_to_landscape()
        runtime.log(
            f"竖屏通道 方向=社区未真正打开 处理=退回横屏重试入口点击 原因={reason}"
        )
        return landscape_capture()

    def capture() -> np.ndarray:
        if runtime.dry_run or not switch.use_portrait():
            return landscape_capture()
        try:
            return portrait.capture()
        except OrientationError as error:
            # 方向或画布不匹配时，仅按实际设备方向选择回退路径。
            return _fallback_to_landscape(str(error))
        except RuntimeError as error:
            # ⚠️ **兜底的兜底**（2026-10-07 加，见 ``tests/test_community.py``
            # ``test_wrong_canvas_size_also_falls_back_instead_of_crashing``）。
            #
            # 为什么不靠上面那一行就够：``portrait`` 是**注进来的**（测试用替身、
            # 将来还可能换实现），它抛什么类型不归这一层管。而这里的失败代价
            # **不对称** —— 兜住的后果是「退回横屏重试一次」，漏掉的后果是
            # 「整条路线崩掉、模拟器被留在竖屏」（10:51 实跑的原样）。
            #
            # ⚠️ 只兜「取图」这一层，且只在**已经准备退回横屏**的方向状态下 ——
            # 横屏段（``use_portrait()`` 为假）根本走不到这里，所以不会把
            # 横屏自己的真实故障一起吞掉。
            return _fallback_to_landscape(f"{type(error).__name__}: {error}")

    def click(point: tuple[int, int]) -> None:
        if runtime.dry_run:
            return
        if switch.use_portrait():
            portrait.click(point)
            return
        landscape_click(point)

    def swipe(start: tuple[int, int], end: tuple[int, int], duration_ms: int) -> None:
        if runtime.dry_run:
            return
        if switch.use_portrait():
            portrait.swipe(start, end, duration_ms)
            return
        landscape_swipe(start, end, duration_ms)

    def back() -> None:
        if runtime.dry_run:
            return
        if switch.use_portrait():
            portrait.back()
            return
        landscape_back()

    runtime._capture = capture
    runtime._click = click
    runtime._swipe = swipe
    runtime._back = back
    return switch


# ── Runner ────────────────────────────────────────────────────────────────────


class CommunityRunner(ModeRunnerBase):
    """社区签到路线（横屏导航 + 竖屏社区）的 Runner。

    ⚠️ 打开 ``_REQUIRE_TRANSITION_CONTRACT``：每个动作都要在发出前通过
    「source_page + 出口验收」的机器校验（含空跑）。

    ## 与基类的两条约定

    - **不覆写 ``_stable_next_action`` 的主流程**，只在 ``super()`` 之后补一条
      **等待心跳**（见类里的 ``_stable_next_action``）—— 覆写必须把基类的实现调回去，
      否则「结论门槛」会被绕过（``modes._base_conclusion_gate_protected`` 会拦下来）。
    - **覆写 ``run()`` 只为了装配两条通道**，主循环照旧委托给基类，所以
      「收尾回首页」与结论门槛都还在。

    ## ⚠️ 这条路线跑得比较久（正常，不是卡住）

    两段正常的长等待：**等签到弹窗**（实测最慢 74 秒）与**等兑换结果**（实测 3~40 秒）。
    两段都「不出手、不打分、不报警」，所以配了一条 10 秒心跳，日志不会空着。
    """

    _MODE_LABEL = "社区签到"
    _REQUIRE_TRANSITION_CONTRACT = True
    _TIMEOUT_SECONDS = {
        CommunityState.WEB_ENTRY: 90,
        # 转屏实测 3 秒内完成；给 60 秒是因为竖屏通道自己会先等满 20 秒
        # （等不到就退回横屏重试一次），这一档要罩得住那几轮。
        CommunityState.ENTERING: 120,
        # 签到响应曾观测到 74 秒等待，不能以短暂无变化判定失败。
        CommunityState.FEED: 150,
        CommunityState.POST_DETAIL: 45,
        CommunityState.SHARE_SHEET: 45,
        CommunityState.TASKS: 60,
        CommunityState.EXCHANGE: 60,
        CommunityState.ITEM_DETAIL: 45,
        # ⚠️ 这一档**必须**比「等兑换结果」的实测上限宽：按钮点完要 3~40 秒才出结果，
        # 这期间按钮是禁用态（颜色定位找不到）⇒ ``next_action`` 一直返回 None。
        # 给 45 秒的话，一次 40 秒的正常等待就会被判成「画面无动作超时」。
        CommunityState.ORDER_CONFIRM: 150,
        CommunityState.REDEEM_DONE: 45,
        CommunityState.SIGNIN_DONE: 45,
        CommunityState.CLOSING: 90,
        # 下拉刷新之后 H5 要重新拉数据、重画首帧；给足一屏时间。
        # ⚠️ 这一档只在「拉完刷新之后一帧都没动作」时才用得上；正常情况下状态机会
        # 继续发 ``refresh_community_page``（同一页还在报异常），那本账由主循环记。
        CommunityState.REFRESHING: 60,
        CommunityState.BLOCKED: 45,
        # 陌生页逃生门：3 级 × (2 帧确认 + 1 次动作) ≈ 15 秒就该走完。
        # 给 60 秒是给"返回键按下去 H5 过一会儿才响应"留余量；正常 3 秒内就恢复了。
        # ⚠️ 这一档同时也是"按返回按过头、社区被退掉"那一档的上限（见 ``_on_landscape``）。
        CommunityState.RECOVERING: 60,
        # 图片查看器：返回键按下去，那一屏要么没了、要么还在（实测 H5 立刻响应）。
        # 45 秒纯属「别让状态机卡死」的上限 —— 正常一两帧就换页了。
        # ⚠️ 真要点满 45 秒，说明返回键没生效（例如点开的其实是游戏原生全屏预览、
        # 不吃 keyevent 4），那时日志里会留下「已按返回键关图片查看器」而画面不动。
        CommunityState.IMAGE_VIEWER: 45,
        CommunityState.DONE: 45,
    }
    # 这条路线不打架，没有「已承诺战斗」环节。
    _BATTLE_ENTRY_ACTION = None
    _SETTLED_BATTLE_STATE = None
    # 默认 45 秒是给「换页」定的。这几个动作点完**立刻**能看出生效没有
    # （弹窗收起来 / 面板关掉 / 退回上一页），45 秒纯属白等。
    _QUICK_ACTIONS = frozenset(
        {
            "ack_redeem_done",
            "ack_signin_done",
            "cancel_share_sheet",
            "post_detail_back",
            "back_to_tasks_from_post",
            "back_to_tasks_dismiss_sheet",
            "leave_empty_exchange",
            "leave_exchange",
            "leave_tasks",
            "close_community",
            "logout_community",
            # 下拉刷新的效果看得很快：手势一松，要么页面消失、要么还是那一页。
            # 按默认 45 秒等，白白把「拉活→再看一眼」的循环拖成一分钟一次。
            "refresh_community_page",
            # 关图片查看器同理：返回键按下去，那一屏要么没了、要么还在。
            "dismiss_image_viewer",
            # 签到：点完 4~6 秒内必出弹窗或图标变灰（实测 07:15:42→07:15:48）。
            # 走默认 45 秒的话，「点空 → 等 8 帧 → 再点」这条自愈链会被节流拖死。
            "tap_signin",
            # 我的任务页签到格同理（实测点完 4 秒内出弹窗）。
            "tap_signin_in_tasks",
            # 陌生页逃生门的两级动作：返回键按下去，要么退回上一层、要么没动。
            # 按默认 45 秒等，一轮逃生要拖成两分多钟，而它总共只有 3 级。
            "stranger_back",
            "stranger_back_arrow",
        }
    )
    _QUICK_RETRY_SECONDS = 8.0
        # 滑动重试窗口为 3 秒；与页面结构变化账本分别约束。
    _SWIPE_RETRY_SECONDS = 3.0
    _SWIPE_ACTIONS = frozenset({"task_like_reswipe", "feed_scroll_back_for_exchange"})
    #: 盖住整屏、**可能出现在任何一步之后**的浮层页。
    #:
    #: 判据是「这一页在 ``next_action`` 里**有收场动作**」——三个都有：
    #: ``image_viewer`` 按返回键、``network_error`` 下拉刷新、``signin_done`` 点「关闭」。
    #: 它们一旦出现，上一动作的出口验收就此作废（见 ``_transition_completed``）。
    #:
    #: ⚠️ 往里加人之前先问「它那一页真能推得动吗」：放行一个推不动的页等于把死锁
    #: 从主循环搬到状态机里，更难查。``test_community.py`` 有一条用例拿 ``handler``
    #: 那张表逐个核。
    _GLOBAL_OVERLAY_PAGES = frozenset({"image_viewer", "network_error", "signin_done"})
    # ⚠️ 入口那一下的重试间隔**必须比竖屏通道的等待更宽**（默认等满 20 秒才认输），
    # 否则会在转屏动画还没走完时又点一次 —— 那时的横屏坐标已经不可信了。
    _ENTRY_RETRY_SECONDS = 25.0
    _WAIT_HEARTBEAT_SECONDS = 10.0
    #: 换向窗口里「取不到图」的最长等待。给 30 秒是因为竖屏通道自己已经先等了
    #: 20 秒方向，再留一段给安卓侧 rotation 生效；等满还不行才准判失败。
    _CAPTURE_SETTLE_SECONDS = 30.0
    #: 这段等待里每隔多久说一句在等什么（否则日志又是一片空白）。
    _CAPTURE_SETTLE_LOG_SECONDS = 5.0
    #: 「确认兑换已发出、这一笔的回执还没拿到」时的最长等待。
    #:
    #: ⚠️ 上界实测 3~40 秒（见 ``ORDER_CONFIRM`` 那一段），给 90 秒罩住慢回执；
    #: 同时**必须小于** ``_TIMEOUT_SECONDS[ORDER_CONFIRM] = 150`` —— 否则先撞状态超时，
    #: 报出来的是「画面没有动作」，而真正该说的是「这笔兑换要人工对账」。
    _RECEIPT_WAIT_SECONDS = 90.0
    # 收到回执后，给兑换中心回显计数留出时间，并在 REDEEM_DONE 的状态超时前停止。
    _REDEEM_COUNT_WAIT_SECONDS = 30.0
    _RECEIPT_SAFE_ACTIONS = frozenset({"ack_redeem_done", "back_to_check_redeem_count"})

    def __init__(
        self,
        machine: CommunityStateMachine,
        runtime: Runtime,
        *,
        sleep: Callable[[float], None] = default_sleep,
        poll_seconds: float = 1.0,
        recovery_gate: RecoveryGate | None = None,
        portrait: Optional[PortraitChannel] = None,
        redeem_energy: bool = True,
        redeem_stone: bool = True,
    ) -> None:
        super().__init__(
            machine,
            runtime,
            sleep=sleep,
            poll_seconds=poll_seconds,
            recovery_gate=recovery_gate,
        )
        # 兑换清单按选项过滤：行动力 = card 1，两类强化石 = card 2 / 4。
        # 测试替身可能没有 plan，跳过过滤即可。
        if hasattr(machine, "plan"):
            machine.plan = tuple(
                target
                for target in machine.plan
                if (redeem_energy or target.card != 1)
                and (redeem_stone or target.card not in (2, 4))
            )
        self.machine = machine
        # 竖屏通道可以在测试里注入（免得真去连模拟器）。
        self._portrait = portrait
        self._switch: Optional[ChannelSwitch] = None
        self._wait_frame_saved = False
        self._last_wait_log_at: Optional[float] = None
        # 开始向设备发送确认时记时。通道报错时设备仍可能已收到点击。
        self._receipt_started: Optional[float] = None
        self._redeem_count_started: Optional[float] = None
        #: 回执未明 ⇒ **保留现场**：不再退出社区、不按返回、不回大厅。
        #: 置位后 ``_leave_portrait_if_needed`` 与 ``_close_out`` 一律不动游戏。
        self._hold_scene = False

    # ---- 装配 ----

    def run(self, max_cycles: Optional[int] = None) -> int:
        self._attach_channels()
        self._collapse_status_bar()
        self._enter_community_immediately()
        stopped = False
        try:
            # 主循环委托给基类：收尾（``_close_out``）与结论门槛都在那边。
            return super().run(max_cycles=max_cycles)
        except ManualStop:
            # 用户按 P 喊停 ⇒ 一个字都不动游戏（全线统一口径）。所以下面那段
            # 兜底收尾**不能**在这里跑。
            stopped = True
            raise
        except PurchaseReceiptUnclear:
            raise
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            if self._receipt_started is None:
                raise
            self._stop_on_receipt_error(error, "确认兑换发送后对账中断")
        finally:
            # 失败路径的兜底：人可能还停在社区的竖屏页面里，而 ``main`` 的
            # 「异常也回家」要拿横屏通道取图，竖屏下会直接抛「render size changed」。
            # 正常路径用不到它（状态机在横屏那一帧才收工），且它是幂等的。
            if not stopped:
                self._leave_portrait_if_needed()

    def _enter_community_immediately(self) -> None:
        """导航后尝试提前点击社区入口以缩短等待。

        不保证落点；后续由状态机确认页面。干跑跳过，异常不阻断正常入口流程。
        """
        if self.runtime.dry_run:
            return
        try:
            screen = self.runtime.capture()
        except Exception as error:  # noqa: BLE001 —— 加速失败不挡主流程
            self.runtime.log(
                f"模式={self._MODE_LABEL} 入口=抢点前的取图失败（已忽略） "
                f"原因={type(error).__name__}: {error}"
            )
            return
        if is_portrait_frame(screen):
            return
        self.runtime.log(
            f"模式={self._MODE_LABEL} 入口=导航已验收，提前点一次「游戏社区」（只为省几秒，不改变落点）"
        )
        try:
            # 横屏直连窗口时可省去一次方向探测；不据此推断入口落点。
            window = self._landscape_window()
            clicker = getattr(window, "click", None)
            if callable(clicker):
                clicker(WEB_COMMUNITY_ENTRY)
            else:
                self.runtime.click(WEB_COMMUNITY_ENTRY, "enter_community")
        except Exception as error:  # noqa: BLE001 —— 同上
            self.runtime.log(
                f"模式={self._MODE_LABEL} 入口=抢点失败（已忽略） "
                f"原因={type(error).__name__}: {error}"
            )
            return
        self.sleep(3.0)

    def _collapse_status_bar(self) -> None:
        """尝试关闭通知面板，不用于处理 heads-up 通知。"""
        window = self._landscape_window()
        client = getattr(window, "adb_client", None)
        if client is None:
            return
        try:
            client.run_shell("cmd statusbar collapse")
        except Exception as error:  # noqa: BLE001 —— 清场是旁路，失败不影响主流程
            self.runtime.log(
                f"模式={self._MODE_LABEL} 运行前收起通知栏失败（已忽略） "
                f"原因={type(error).__name__}: {error}"
            )

    def _attach_channels(self) -> None:
        if self.runtime.dry_run:
            self.runtime.log(
                f"模式={self._MODE_LABEL} 竖屏通道=干跑不接 "
                "原因=干跑不碰 adb，也不该让模拟器转屏"
            )
            return
        window = self._landscape_window()
        if window is not None and not isinstance(window, Epic7Window):
            # 不拦的后果是**静默点错客户端**：`PortraitChannel` 会去操作别的窗口，
            # 画面看着没问题，点的是别人。
            raise RuntimeError(
                "社区签到路线的竖屏段需要模拟器后端（走 adb）；"
                f"当前横屏通道是 {type(window).__name__}，需改用默认的模拟器后端"
            )
        portrait = self._portrait or PortraitChannel(window=window)
        self._portrait = portrait
        # 竖屏采集诊断接入运行日志。
        portrait.set_event_sink(self.runtime.log)
        self._switch = attach_dual_channel(self.runtime, portrait)
        self.runtime.log(
            f"模式={self._MODE_LABEL} 竖屏通道=已接入 "
            f"画布={PORTRAIT_CANVAS[0]}x{PORTRAIT_CANVAS[1]} "
            "分工=横屏走窗口链路，点进社区后按方向切到 adb 链路"
        )

    def _landscape_window(self) -> Any:
        """优先获取竖屏通道窗口，其次获取运行采集函数所属窗口。"""
        portrait = getattr(self, "_portrait", None)
        if portrait is not None:
            window = getattr(portrait, "_window", None)
            if window is not None:
                return window
        capture = getattr(self.runtime, "_capture", None)
        return getattr(capture, "__self__", None)

    # ---- 基类钩子 ----

    def _state_label(self, state: CommunityState) -> str:
        return state_label(state)

    def _action_retry_seconds(self, action_name: str) -> float:
        if action_name == "enter_community":
            return self._ENTRY_RETRY_SECONDS
        # 任务脚本那几步（点开帖子 / 返回 / 点赞 / 复制链接 / 再滑一次）点完**立刻**
        # 能看出生效没有，按 45 秒等就是白等 —— 一天三条任务各来几遍，时间全耗在这。
        if action_name in self._SWIPE_ACTIONS:
            return self._SWIPE_RETRY_SECONDS
        if action_name in self._QUICK_ACTIONS or action_name.startswith("task_"):
            return self._QUICK_RETRY_SECONDS
        return super()._action_retry_seconds(action_name)

    def _perform_action(self, action: Any) -> None:
        """依次处理返回键、滑动及父类点击路径，保持各自执行条件。"""
        if action.name == "confirm_redeem":
            if self._receipt_started is not None:
                self._stop_on_receipt_unclear(
                    self.runtime.last_frame(), self.now() - self._receipt_started
                )
            card = self.machine.redeem_pending_card
            if card is None or card not in self.machine.progress.redeemed:
                raise UnrecognizedCommunityScreen("订单确认页的商品来源未核实，停止兑换")
            self._receipt_started = self.now()
        if getattr(action, "press_back", False):
            if action.name == "back_from_redeem_failed":
                # 动作还没发出去，此刻的画面就是「兑不了」的现场 —— 用户点名要的
                # 「失败那一下的截图」，趁这一帧存掉。
                self._save_redeem_failure_frame()
            # 走 ``runtime.back`` 而不是 ``_back``：前者会 ``_stop_if_requested()``
            # 并把这一下写进日志（「安全停止」要能在等待期间生效），后者是裸通道。
            # 竖屏段由 ``_install_dual_channel`` 打的补丁自动转成 ``portrait.back()``
            # （keyevent 4），与收尾那步用的是同一条通道。
            #
            # ⚠️ 这里 **return**：``press_back`` 与「滑动 + 停留」是互斥的两条路。
            # 不断开的话，后面 ``else`` 分支会补一次点击（点在图片正中），
            # 等于刚按完返回又去点那一屏 —— 正好把要关的东西再打开。
            self.runtime.back(action.name)
            return
        end = getattr(action, "swipe_end", ())
        if end:
            self.runtime.swipe(
                action.point,
                end,
                FEED_TASK_SCROLL_MS,
                action.name,
            )
        else:
            super()._perform_action(action)
        dwell = getattr(action, "dwell_seconds", 0.0)
        if dwell > 0:
            # 「浏览」那一篇：滑完要**停一会儿**，游戏才认这次浏览（用户口径 5~10 秒）。
            # 睡眠放在发完动作之后；状态机只声明意图（``TaskStep.dwell_seconds``），
            # 睡多久归这一层管 —— 与 ``swipe_end`` 同一条分工。
            self.runtime.log(
                f"模式={self._MODE_LABEL} 动作={action.name} 停留={dwell:.0f}秒 "
                "处理=浏览帖子要在详情里停住一会儿才算一次"
            )
            self.sleep(dwell)

    def _save_redeem_failure_frame(self) -> None:
        """把「兑不了」那一帧存成诊断图（用户点名要的失败现场）。

        存图失败**绝不能挡住收尾**：此刻人还在社区竖屏页里，把社区关掉、转回横屏
        比留一张图重要得多。
        """
        try:
            path = self.runtime.save_diagnostic("redeem_failed", self._capture_frame())
        except Exception as error:  # noqa: BLE001 —— 见 docstring
            self.runtime.log(
                f"模式={self._MODE_LABEL} 兑换失败现场存图失败 "
                f"原因={type(error).__name__}: {error}"
            )
            return
        self.runtime.log(f"模式={self._MODE_LABEL} 兑换失败现场={path}")

    def _capture_frame(self) -> np.ndarray:
        """采集画面；待兑换回执期间截图超时按回执未明处理，保留对账现场。"""
        try:
            return self._capture_with_rotation_wait()
        except subprocess.TimeoutExpired as error:
            if self._receipt_started is None:
                raise
            self._stop_on_receipt_error(
                error, "读取回执时截图超时", "community_receipt_capture_timeout"
            )

    def _capture_with_rotation_wait(self) -> np.ndarray:
        """方向切换期间有界重试 OrientationError，不以暂时画布异常判断业务失败。"""
        # 正式入口的全局弹窗守卫可能发出点击。兑换对账期间只读取画面。
        capture = (
            self.runtime.capture_unguarded if self._receipt_started is not None
            else self.runtime.capture
        )
        if self.runtime.dry_run or self._switch is None:
            return capture()
        try:
            return capture()
        except OrientationError as error:
            reason = str(error)
        started = self.now()
        logged_at = 0.0
        while True:
            elapsed = self.now() - started
            if elapsed >= self._CAPTURE_SETTLE_SECONDS:
                self.runtime.log(
                    f"模式={self._MODE_LABEL} 取图=转场中等满 "
                    f"已等={elapsed:.0f}秒 原因={reason} "
                    "处理=按失败收尾（社区多半没真正打开）"
                )
                raise OrientationError(reason)
            if elapsed - logged_at >= self._CAPTURE_SETTLE_LOG_SECONDS:
                self.runtime.log(
                    f"模式={self._MODE_LABEL} 取图=转场中，等画面就绪 "
                    f"已等={elapsed:.0f}秒/{self._CAPTURE_SETTLE_SECONDS:.0f}秒 "
                    f"原因={reason}"
                )
                logged_at = elapsed
            self.sleep(self.poll_seconds)
            try:
                return capture()
            except OrientationError as error:
                reason = str(error)

    def _after_action_click(self, action: Any) -> None:
        """根据已执行的入口或退出动作更新通道方向预期。"""
        name = getattr(action, "name", "")
        if self._switch is None:
            return
        if name == "enter_community":
            self._switch.expect("portrait")
        elif name in (
            "close_community",
            "logout_community",
            "leave_exchange",
            # 任务页关闭动作预期切回横屏。
            "leave_tasks",
        ):
            self._switch.expect("landscape")

    def _transition_completed(
        self, previous_action: Any, current_action: Any, confirmed_page: str
    ) -> bool:
        """处理转场验收及特殊覆盖层。

        覆盖层或陌生页恢复可以结束旧转场账本，但不表示业务成功。
        待兑换回执时终止旧确认动作的重放，继续等待回执。
        """
        if confirmed_page in self._GLOBAL_OVERLAY_PAGES:
            self.runtime.log(
                f"模式={self._MODE_LABEL} 转场作废={previous_action.name} "
                f"原因=被「{confirmed_page}」这层盖住了落点，先收掉它再重来"
            )
            return True
            # 确认兑换已经提交后停止旧转场重放；等待业务回执。
        if (
            previous_action is not None
            and getattr(previous_action, "name", "") == "confirm_redeem"
            and getattr(self.machine, "redeem_pending", False)
        ):
            self.runtime.log(
                f"模式={self._MODE_LABEL} 转场作废=confirm_redeem "
                "原因=这一笔已经提交，先等它的回执（不重发、不按返回）"
            )
            return True
            # 陌生页恢复动作结束旧转场账本，以允许有界恢复。
        if getattr(current_action, "name", "") in STRANGER_ACTIONS:
            self.runtime.log(
                f"模式={self._MODE_LABEL} 转场作废={previous_action.name} "
                "原因=落点上是个认不出的陌生页，先按返回把它退掉再重来"
            )
            return True
        # 其他转场委托公共验收。
        return super()._transition_completed(
            previous_action, current_action, confirmed_page
        )

    def _transition_success_detail(
        self, previous_action: Any, current_action: Any
    ) -> str:
        if getattr(previous_action, "name", "") == "confirm_redeem" and getattr(
            self.machine, "redeem_pending", False
        ):
            return (
                "（实为「确认兑换」已提交、回执还没到：本步**不算做成**，"
                "只是不再重发，等这一笔的结果）"
            )
        if getattr(current_action, "source_page", "") == "network_error":
            return "（实为 H5 报「网络连接异常」：这个转场作废，改走下加拉活）"
        if getattr(current_action, "source_page", "") == "image_viewer":
            return "（实为帖子图片被放大成查看器：这个转场作废，改走按返回键）"
        if getattr(current_action, "name", "") in STRANGER_ACTIONS:
            return "（实为落到了一个认不出的陌生页：这个转场作废，改走返回键退出它）"
        return super()._transition_success_detail(previous_action, current_action)

    def _stable_next_action(self, screen: np.ndarray, stable: Any):
        """复用公共稳定判定，并按当前等待原因输出心跳。"""
        result = super()._stable_next_action(screen, stable)
        # 先完成公共结论判定，再检查兑换回执。
        result = self._hold_until_receipt(screen, result)
        # 独立记录一次恢复事件，不依赖 last_reason 的后续覆盖。
        taker = getattr(self.machine, "take_recovered_note", None)
        recovered = taker() if callable(taker) else ""
        if recovered:
            self.runtime.log(f"模式={self._MODE_LABEL} 恢复={recovered}")
        if result is NOT_STABLE or result is not None:
            self._last_wait_log_at = None
            return result
        now = self.now()
        if not self._wait_frame_saved:
            self._save_wait_frame(screen)
        if self._last_wait_log_at is None or (
            now - self._last_wait_log_at >= self._WAIT_HEARTBEAT_SECONDS
        ):
            self.runtime.log(
                f"模式={self._MODE_LABEL} 等待=无动作 "
                f"页面={self._state_label(self.machine.state)} "
                f"依据={getattr(self.machine, 'last_reason', '') or '未说明'} "
                f"通道={'竖屏' if self._switch and self._switch.use_portrait() else '横屏'}"
            )
            self._last_wait_log_at = now
        return result

    def _save_wait_frame(self, screen: np.ndarray) -> None:
        """判据沉默时留一张现场帧（只留第一张）。

        为什么必须留：沉默的形态是「什么都不做」，一张图都不会走到超时分支 ——
        事后再想查就只剩一张空白日志。⚠️ 诊断**绝不许**打断主循环，所以整个包在
        ``try/except`` 里：存不下就记一笔，照常跑。
        """
        self._wait_frame_saved = True
        if self.runtime.diagnostic_dir is None:
            return
        try:
            self.runtime.save_diagnostic("community_wait_silent", screen)
        except Exception as error:  # noqa: BLE001 - 诊断失败绝不打断主循环
            self.runtime.log(
                f"模式={self._MODE_LABEL} 等待现场帧保存失败（已忽略） 原因={error}"
            )

    def _log_cycle_completed(self) -> None:
        self.runtime.log(
            f"模式={self._MODE_LABEL} 状态=完成一遍 "
            f"cycles={self.machine.completed_cycles} "
            f"结论={getattr(self.machine, 'last_reason', '') or '已走完出口'}"
        )

    # ---- 兑换事务：确认发出后先等这一笔的回执 ----
    #
    # 现场与规矩见 ``REDEEM_OPEN_ATTEMPT_LIMIT`` 上方那段。这里只落到执行层：
    # ① 在途期间**拦下所有输入**（状态机已经把动作收敛成 None，这一层再兜一次，
    #    因为「一次都不许发」比「尽量不发」贵不了多少，而漏一次就是多扣一笔）；
    # ② 等满 ``_RECEIPT_WAIT_SECONDS`` 仍没回执 ⇒ 留现场 + ``PurchaseReceiptUnclear``，
    #    与竞技场购票共用同一套停机语义（``main.run_mode`` 不回大厅、
    #    ``run_daily_tasks`` 停整轮）。

    def _hold_until_receipt(self, screen: np.ndarray, result: Any) -> Any:
        """在途期间只放行「收起回执」；等不到就停手待对账。

        ⚠️ 这里**不许把动作改写成 None 再返回**：那是「改写判定」，会被
        ``_stable_next_action_checked`` 判成绕过结论门槛，整条路线按失败关闭。
        真正让主循环停手的是两处：① 状态机在途期间只返回 None；
        ② ``_transition_completed`` 把这一步的转场判成**已结束**，
        于是主循环不会把 ``confirm_redeem`` 原样重发（它才是重复点击的源头）。
        这一层只留最强的一条：**看到不许发的动作 ⇒ 直接对账停机**，不发那一下。
        """
        if self._receipt_started is None:
            return result
        pending = self.machine.redeem_pending
        checking_count = self.machine.redeem_expected_count is not None
        if not pending and not checking_count:
            self._receipt_started = None
            self._redeem_count_started = None
            return result
        if checking_count and self._redeem_count_started is None:
            self._redeem_count_started = self.now()
            self.runtime.log(
                f"模式={self._MODE_LABEL} 兑换=收到成功回执 商品={self.machine.redeem_item_label()} "
                f"下一步=核对限购计数 {self.machine.redeem_expected_count}"
            )
        started = self._receipt_started if pending else self._redeem_count_started
        assert started is not None
        waited = self.now() - started
        allowed = result is None or result is NOT_STABLE or (
            checking_count and result.name in self._RECEIPT_SAFE_ACTIONS
        )
        limit = self._RECEIPT_WAIT_SECONDS if pending else self._REDEEM_COUNT_WAIT_SECONDS
        if not allowed or waited >= limit:
            self._stop_on_receipt_unclear(screen, waited)
        return result

    def _stop_on_receipt_unclear(self, screen: Optional[np.ndarray], waited: float) -> None:
        """回执或限购计数等待超时：保留现场及证据，不再输入或返回大厅。"""
        self._hold_scene = True
        page = getattr(self.machine, "last_page", None)
        last_page = getattr(page, "label", "") or getattr(page, "name", "") or "未知"
        item = self.machine.redeem_item_label()
        reason = (
            "已收到成功回执，但限购计数未对上"
            if self.machine.redeem_expected_count is not None else "没拿到可信回执"
        )
        diagnostic = "（没有可用画面）"
        if screen is not None:
            try:
                diagnostic = str(self.runtime.save_diagnostic("community_receipt_unclear", screen))
            except Exception as error:  # noqa: BLE001 - 存图失败不该盖掉对账结论
                diagnostic = f"（现场帧保存失败：{type(error).__name__}: {error}）"
        self.runtime.log(
            f"模式={self._MODE_LABEL} 停止=兑换回执未明 商品={item} "
            f"原因={reason} 已等={waited:.0f}秒 最后页面={last_page} 现场={diagnostic} "
            "处理=停在原地待人工对账（不按返回、不重新开单、不回大厅）"
        )
        raise PurchaseReceiptUnclear(
            f"{item} 的「确认兑换」已提交一次，等待 {waited:.0f} 秒后{reason}"
            f"（最后页面={last_page}）；已停止发送输入、保留现场待人工对账。"
            f"最后可用画面={diagnostic}"
        )

    def _stop_on_receipt_error(
        self, error: Exception, reason: str, label: str = "community_receipt_interrupted"
    ) -> None:
        """设备消息已送出或发送结果不明时，保留最后一次成功截图。"""
        self._hold_scene = True
        frame = self.runtime.last_frame()
        diagnostic = "（没有可用画面）"
        if frame is not None:
            try:
                diagnostic = str(
                    self.runtime.save_diagnostic(label, frame)
                )
            except Exception as inner:  # noqa: BLE001 - 同上
                diagnostic = f"（现场帧保存失败：{type(inner).__name__}: {inner}）"
        item = self.machine.redeem_item_label()
        summary = f"{type(error).__name__}: {error}"
        self.runtime.log(
            f"模式={self._MODE_LABEL} 停止=兑换回执未明 商品={item} "
            f"原因={reason}（{summary}） 最后可用画面={diagnostic} "
            "处理=停在原地待人工对账（不按返回、不重新开单、不回大厅）"
        )
        raise PurchaseReceiptUnclear(
            f"{item} 的「确认兑换」已尝试发送一次，{reason}（{summary}）；"
            "未能确认本笔对账结果，请核对实际扣费。"
            f"最后可用证据={diagnostic}"
        ) from error

    def _close_out(self) -> None:
        """普通收尾先退出社区、确认横屏，再委托公共回大厅流程。

        待对账现场不执行任何退出动作；普通收尾失败记录原因，不覆盖原运行结论。
        """
        if self._hold_scene:
            # 确认兑换已提交、回执未明 ⇒ 这一屏就是**对账现场**。
            # 退社区 / 按返回 / 回大厅都会把它抹掉，所以这里一步都不走。
            self.runtime.log(
                f"模式={self._MODE_LABEL} 收尾=保留对账现场 "
                "动作=不退出社区、不按返回、不回大厅 "
                "原因=「确认兑换」已提交一次、回执未明"
            )
            return
        if self._finish_home is None and not self.runtime.dry_run:
            # ⚠️ 基类 ``_close_out`` 在钩子缺失时是**静默 return**（一行日志都没有）
            # ⇒「终点保证是首页」这条契约会**悄悄失效**，日志上看不出任何异常。
            # 本路线既然把终点写进了契约（见 docstring），就在这里出声。
            self.runtime.log(
                f"模式={self._MODE_LABEL} 收尾=没有可用的「回首页」钩子 "
                "影响=退出社区后只会停在网页活动列表（横屏），到不了大厅 "
                "原因=钩子没装（只挂在能导航且非干跑的运行上）"
            )
        self._leave_portrait_if_needed()
        super()._close_out()

    def _leave_portrait_if_needed(self) -> None:
        """收尾时确认退出竖屏并同步通道状态。
        回执未明保留现场，不输入；手动停止另由上层处理。
        关闭控件使用有界位置列表，转屏失败留证且不覆盖原结论。
        """
        switch = self._switch
        if switch is None or self.runtime.dry_run:
            return
        if self._hold_scene:
            # 同上：回执未明时这一屏是对账现场，**一个字都不发**。
            # ``run()`` 的 ``finally`` 会调到这里，所以这道闸门必须在本方法里也有。
            self.runtime.log(
                f"模式={self._MODE_LABEL} 收尾=保留对账现场 动作=不尝试退出社区 "
                "原因=「确认兑换」已提交一次、回执未明"
            )
            return
        try:
            if not switch.portrait.is_portrait():
                # 已在横屏，只同步通道记录。
                switch.demote_to_landscape()
                return
            self.runtime.log(
                f"模式={self._MODE_LABEL} 收尾=人还在社区竖屏页面里 "
                "动作=先退出社区，等转回横屏再回首页"
            )
            # 收尾按唯一关闭位置表逐项尝试，每项均等待横屏确认；
            # 耗尽后报告失败，不额外猜测关闭位置。
            portrait = switch.portrait
            points = _EXIT_CLOSE_POINTS
            for index, point in enumerate(points, 1):
                portrait.click(point)
                try:
                    portrait.wait_for_landscape(timeout=_EXIT_CLOSE_ATTEMPT_SECONDS)
                    break
                except OrientationError as error:
                    if index == len(points):
                        raise
                    self.runtime.log(
                        f"模式={self._MODE_LABEL} 收尾=第 {index}/"
                        f"{len(points)} 颗 ⊗ {point} 没关掉这一屏，"
                        f"换下一颗 原因={error}"
                    )
            for _ in range(2):
                if not portrait.is_portrait():
                    break
                portrait.back()
            # 确认横屏后才允许交接横屏通道。
            portrait.wait_for_landscape(timeout=_EXIT_ROTATION_WAIT_SECONDS)
        except Exception as error:  # noqa: BLE001 - 收尾绝不外抛
            self.runtime.log(
                f"模式={self._MODE_LABEL} 收尾=退出社区失败（已忽略） 原因={error}"
            )
            return
        # 再次读取实际方向；等待返回不单独证明横屏已恢复。
        still_portrait = switch.portrait.is_portrait()
        if still_portrait:
            self.runtime.log(
                f"模式={self._MODE_LABEL} 收尾=等回横屏超时，当前仍在竖屏 "
                f"已等={_EXIT_ROTATION_WAIT_SECONDS:.0f}秒 "
                "影响=随后的回首页大概率失败（横屏通道取不到竖屏画面）"
                "处理=已忽略，不改本次运行结论"
            )
            return
        switch.demote_to_landscape()
        self.runtime.log(
            f"模式={self._MODE_LABEL} 收尾=已退出社区且方向已转回横屏 "
            f"已等回横屏≤{_EXIT_ROTATION_WAIT_SECONDS:.0f}秒"
        )


def build_community_machine(
    template_root: Path, state: str
) -> CommunityStateMachine:
    """``modes.MODE_SPECS`` 用的工厂：把判页模板与数字字模都加载好（fail-closed）。"""
    templates, glyphs = build_screen_reader(template_root / "community")
    return CommunityStateMachine(templates, glyphs, state=CommunityState(state))
