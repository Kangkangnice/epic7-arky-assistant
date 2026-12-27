from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep as default_sleep
from typing import Callable, Literal, TYPE_CHECKING

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.capture_timing import capture_part
from auto_game_unified.core.matcher import (
    MATCH_MODE_RAW, MATCH_MODE_SMOOTH, SCALE_FALLBACK_STEPS, Match,
    find_template, load_template, locate_with_fallback, overseas_text_enabled, scan_unique_template,
)
from auto_game_unified.core.failure_history import freeze_before_retry, retry_recovered
from auto_game_unified.core.recognition_trace import (
    require_reference_window_source,
    trace_content_search,
    trace_reference_window,
)
from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
from .shared_text import ExactTextTraceSource, confirm_text_template, find_exact_text

if TYPE_CHECKING:
    from auto_game_unified.core.runtime import Runtime


def _locate_text(
    screen: np.ndarray,
    template: np.ndarray,
    threshold: float,
    region: tuple[int, int, int, int] | None = None,
    *,
    reference_size: tuple[int, int] | None = None,
    mode: str = MATCH_MODE_RAW,
) -> Match | None:
    """Popup titles and "点击关闭" lines are text: allow the PC text fallback.

    Raw still wins and the caller's own threshold still decides. Emulator and
    white-mask anchors keep the single-pass behavior.
    """
    return locate_with_fallback(
        "", screen, template, threshold, region=region,
        reference_size=reference_size, mode=mode, text=True,
    )


@dataclass(frozen=True)
class NetworkReconnectTemplates:
    """断线文案与重试位置证据。

    文案的不同外观与按钮外观不固定配对。文案模板负责识别，retry_button
    只用于定位；OCR 兜底须同时确认文案与重试按钮文字。
    """

    message: np.ndarray
    message_alt: np.ndarray | None = None
    retry_button: np.ndarray | None = None
    # 同一句文案的小尺寸候选；标定原尺寸 0.6882，缩至 0.97 后 0.9335。
    # 独立候选用于覆盖字形尺度变化，缺失时不参与匹配。
    message_reconnect: np.ndarray | None = None


@dataclass(frozen=True)
class IntimacyLevelUpTemplates:
    title: np.ndarray


@dataclass(frozen=True)
class FriendshipPointsTemplates:
    title: np.ndarray
    close: np.ndarray


@dataclass(frozen=True)
class FriendRequestTemplates:
    title: np.ndarray
    cancel: np.ndarray


@dataclass(frozen=True)
class KnightsSigninTemplates:
    title: np.ndarray
    close: np.ndarray
    shared_only: bool = False


@dataclass(frozen=True)
class GiftSupportTemplates:
    title: np.ndarray
    close: np.ndarray


@dataclass(frozen=True)
class KnightsWeeklyRewardTemplates:
    title: np.ndarray
    close: np.ndarray


@dataclass(frozen=True)
class WorldBossSupportRewardTemplates:
    """「世界首领辅助队伍奖励」弹窗（标题 + 点击关闭，与骑士团那三个同形）。

    ⚠️ 两个锚点**分工不同**，别照抄成「两个判据」：
    - ``title``（「世界首领辅助队伍奖励」）= **排他锚点**，跨页最高只有 0.3320；
    - ``close``（底部「点击关闭」那行灰字）= **点击点**。它单独**完全不排他**
      —— 全库扫下来 `reward_popup` 0.8993、`popup_spring` / `popup_penguin_*`
      都在 0.8991（同一种「底部居中 点击关闭」灰字控件），所以必须靠标题兜住。

    ⚠️ ``close`` 只能用**原样比较**（``MATCH_MODE_RAW``）：那行灰字峰值亮度只有
    **171**，低于白掩膜的 200 下界 —— 走 ``MATCH_MODE_WHITE_MASK`` 会被整片抹成 0，
    常量模板在 CCOEFF 下退化成「处处 1.0000」（实测世界首领主页十几张帧全变 1.0）。
    """

    title: np.ndarray
    close: np.ndarray


@dataclass(frozen=True)
class ArenaRankRewardTemplates:
    """「竞技场段位升级奖励」弹窗（标题 + 点击关闭，与骑士团那四个同形）。

    它是**段位提升弹窗的下一层**：点掉「段位提升」之后马上弹出来，
    首次升至各段位时才出现（一次性），所以平时跑不到、也就一直没被发现。

    ``title``（「升级奖励」）= 排他锚点（负样本最高 0.4675）；
    ``close``（底部「点击关闭」）= 点击点，单独**完全不排他**
    （同一行灰字在 `reward_popup.png` 一类领奖弹窗上最高 0.9852），必须靠标题兜住。
    """

    title: np.ndarray
    close: np.ndarray
    shared_only: bool = False


@dataclass(frozen=True)
class BattleRecordTemplates:
    """「战斗记录」弹窗（竞技场防守战绩 / 段位变动通知）。

    标题「战斗记录」下面写着「根据防御队的战斗结果和排名变动，段位变更如下。」，
    中间是段位从 Ⅱ 掉到 Ⅲ 的图示，底部是通用的「点击关闭」。

    ``title`` = 排他锚点（2026-10-30 实测：真帧 1.0000，其余横屏帧最高 0.2388）；
    ``close`` = 点击点，**复用「段位升级奖励」那张**（同一行灰字，不另存第二份）。
    ⚠️ close 单独完全不排他，必须靠标题兜住 —— 与 ``ArenaRankRewardTemplates`` 同一条规矩。

    它和「段位提升」「升级奖励」是**三件不同的事**，别合并：
    那两层是打完一局之后的流程内弹窗（点确认 → 段位提升 → 升级奖励），
    这一层是**进竞技场时就弹**的防守战报，业务上跟「刚才那局」没关系。
    """

    title: np.ndarray
    close: np.ndarray


@dataclass(frozen=True)
class WeeklyRankStartTemplates:
    """「新的每周排名开始！」弹窗（每周结算后的段位重置通知）。

    与「战斗记录」「段位升级奖励」是三件不同的事：那两层分别是防守战报和
    打完一局后的奖励，这一层是**每周结算**、进竞技场时一次性弹出的通知。

    ``title`` = 排他锚点（紧裁「新的每周排名开始！」白字 378x51；真帧 1.0000，
    全库 440 张横屏夹具最高 0.3672）；``close`` = 点击点，复用「段位升级奖励」
    那张通用「点击关闭」灰字图（同一控件只存一份，本层实测 0.9847）。
    ⚠️ close 单独不排他，必须靠标题兜住；这一层的关闭按钮比别层**低**
    （中心约 (961, 936)），所以两块 ROI 都要自己定，照抄别层会两边切掉。
    """

    title: np.ndarray
    close: np.ndarray


@dataclass(frozen=True)
class WeeklyRankSelectTemplates:
    """「每周排名选择奖励」弹窗（每周结算后二选一：天空石 / 神秘奖牌）。

    每周排名开始通知关闭后，游戏可显示奖励选择弹窗。

    这一层与其它弹窗的根本区别：**点一下关不掉**。必须先选中一个奖励，
    再点「领取选择的奖励」。所以它不返回固定点击点，而是「当前该点哪一个」：

    - 领取按钮**文字还是灰的** ⇒ 还没选中 ⇒ 点 ``sky_stone``
      （默认左侧 800 天空石）。
    - 领取按钮**文字变白** ⇒ 已选中 ⇒ 点 ``confirm`` 领取。

    ``title`` = 排他锚点（紧裁「每周排名选择奖励」白字 366x52；真帧 1.0000，
    442 张夹具在同一 ROI 口径下最高 0.5267）；``sky_stone`` = 左侧天空石卡片整块
    127x127（真帧 1.0000，反例最高 0.7357）；``mystic`` = 右侧神秘奖励卡片整块
    127x127（标定真帧 1.0000）；
    ``confirm`` = 底部按钮文字 213x38（真帧 1.0000，反例最高 0.3730）。

    ⚠️ 三张图都裁自**模拟器**现场帧。PC 端会压低文字类锚点（见
    ``PC_TEMPLATE_MIGRATION.md``），真要在 PC 上跑这条时，先量一次分数再决定是否补
    ``navigation/pc/`` 同名图。
    """

    title: np.ndarray
    sky_stone: np.ndarray
    mystic: np.ndarray
    confirm: np.ndarray


@dataclass(frozen=True)
class KnightsGrowthRankTemplates:
    """「骑士团成长Rank提升」弹窗（标题 + 点击关闭，与骑士团那四个同形）。

    标题「骑士团成长Rank提升」，下面一行「已达到骑士团成长Rank.NN。」，
    中间是段位徽章，底部通用「点击关闭」。

    ``title`` = 排他锚点（2026-10-30 实测：真帧 1.0000，全库 559 张横屏帧里
    次高只有 **0.3210**）；``close`` = 点击点，单独不排他（同一行灰字）。

    ⚠️ 它与「签到 / 领取支援 / 每周点数奖励」是**同一族的第 5 个**，都盖在骑士团相关页上。
    这一层只在**骑士团成长等级提升**时出现（低频，但撞上就必然卡住整条路线）。
    """

    title: np.ndarray
    close: np.ndarray


@dataclass(frozen=True)
class PetGiftTemplates:
    """宠物小屋礼物角标（**单锚点**：整个角标就是要点的目标，没有标题/关闭点）。"""

    badge: np.ndarray


@dataclass(frozen=True)
class WebNetworkErrorTemplates:
    """游戏内网页（WebView）报「网络错误」时的两个锚点。

    ⚠️ 这一层**必须双锚点**，而且两个锚点的分工与别的弹窗**反着来**，别照抄：

    - ``message``（那条黑底白字的长条）= **排他锚点**。它出现 = 网页这条路出事了。
    - ``close``（网页容器右上角那颗圆钮 X）= **点击点**。
      ⚠️ 它是**网页本来就有的控件** —— 每一张网页帧上都在（实测正常网页帧上
      0.9739~0.9970），所以它**单独不能当判据**，只能当「点哪儿」。

    与 ``NetworkReconnectTemplates`` 的区别：那片断线弹窗是**模态**的，点画面任何位置都
    能消掉，所以那里「主锚点排他即可、命中点屏幕中央」；而这条长条**只有那个 X 能消**，
    点别处没用 —— 所以它的第二个锚点不是「多余的配对」，而是**必须存在的点击目标**。
    """

    message: np.ndarray
    close: np.ndarray


@dataclass(frozen=True)
class UncontrollableTemplates:
    """「无法控制」剧情提示弹窗（标题居中 + 底部「✕ 点击关闭」）。

    它是标准的**居中模态弹窗**（不像「骑士团活动」是整屏页面），放全局守卫是安全的。

    ⚠️ 模板只有 PC 版 ⇒ 模拟器加载成 None ⇒ 整段跳过，行为不变。
    """

    title: np.ndarray | None
    close: np.ndarray | None


@dataclass(frozen=True)
class TutorialUnlockTemplates:
    """「轻触后解锁【XX】」教学遮罩。

    这层不是普通提示框：它是**全屏模态教学层**，把底下「准备战斗」和 ESC 一起吞掉。

    判据只裁黑框**左半**（蓝色左框角 +「轻触后解锁」），刻意不含角色名 —— 那是会变
    的内容。4 张正例 0.9999~1.0000，全库 360 张反例最高 0.4323（阈 0.82）。
    点击点两候选：右上角「跳过教学 ✕」（明确退出教学、不触发角色解锁）；找不到
    再点黑框箭头指向的高亮图标（教学本身要求轻触的目标）。两者都定位不到就
    **不动手**，不猜坐标。

    ⚠️ 三张图都只在 ``templates/global/pc/`` 下 ⇒ 模拟器加载成 None ⇒ 整段跳过。
    """

    title: np.ndarray | None
    skip: np.ndarray | None
    highlight: np.ndarray | None
    # 优先定位跳过教学控件内的 ✕；缺失时回落 skip 中心。
    confirm: np.ndarray | None = None


@dataclass(frozen=True)
class TutorialSkipTemplates:
    """大厅右上角常驻的「跳过教学 ✕」（新手账号才有，老账号没有）。

    教学控件占用大厅快捷菜单位置。点击点必须是文字右侧的 ✕；
    文字仅展开或收起说明，✕ 才用于结束教学。

    ⚠️ 两张图都只在 ``templates/global/pc/`` 下 ⇒ 模拟器加载成 None ⇒ 整段跳过。
    """

    button: np.ndarray | None
    confirm: np.ndarray | None


@dataclass(frozen=True)
class KnightsActivityTemplates:
    """「骑士团活动」页：左上标题 + 底部「✕ 点击关闭」。

    骑士团活动是整屏页面，PC 客户端退出需定位关闭控件。

    ⚠️ 模板只有 PC 版（``templates/global/pc/``）—— 模拟器加载不到 ⇒ 两个字段都是
    None 时跳过该识别。
    """

    title: np.ndarray | None
    close: np.ndarray | None


@dataclass(frozen=True)
class DateChangeTemplates:
    """「日期变更，将前往大厅。」弹窗：标题排他 + 底部「点击关闭」定位。

    模板位于 ``templates/global/pc/``；模拟器加载不到时两个字段均为 None，跳过该弹窗。
    """

    title: np.ndarray | None
    close: np.ndarray | None
    shared_only: bool = False


@dataclass(frozen=True)
class LoginRewardTemplates:
    """「获得登录奖励」弹窗：标题排他 + 底部「点击关闭」定位。字段口径同上。"""

    title: np.ndarray | None
    close: np.ndarray | None
    shared_only: bool = False


@dataclass(frozen=True)
class BattleStartConfirmTemplates:
    """「战斗开始」确认弹窗：标题排他 + 「不再显示」定位。

    队伍页点击「开始战斗」后可出现确认弹窗，文案为
    「点击不再显示按钮，今日内将不再显示弹窗，并开始战斗」。

    ## 为什么它是全局弹窗、而不是某条路线的一页

    **只要点「开始战斗」就会弹** —— 远征、竞技场、塔、剧情、世界王，当天第一次
    开打都会撞上。做成某条路线的页面，只有那条路线能过，其余每天各卡一次
    （等满 45 秒转场预算才报「未稳定进入战斗中」）。守卫挂在取画面那一层，
    每帧都过、**包括等待转场的循环**，所以它能在业务"还没开车"的时候把门点开。

    ## 点哪一颗是业务口径，不是猜的

    三颗按钮结果完全不同：**「不再显示」= 当天不再弹 + 直接开打**；
    「确认」保留后续提示；「取消」返回队伍页。`never_again` 定位「不再显示」按钮。

    ## 标题必须限定在弹窗中部

    标题「战斗开始」四个字，队伍页右下角那颗绿色按钮上**也印着**。全图搜会把没弹窗
    的队伍页认成弹窗，然后去点「不再显示」那个坐标（那里是别的东西）。
    所以两块区域都写死：标题取弹窗中部，按钮取弹窗下方。

    ⚠️ 哪天这个弹窗变成**带业务选择**的（选难度 / 选队伍 / 用不用叶子），必须把它从
    守卫退回路线 —— 守卫没有业务上下文，点错就是真错。现在这一版是纯确认，
    所以适合放这里。
    """

    title: np.ndarray | None
    never_again: np.ndarray | None


_REFERENCE_SIZE = frame_geometry.REFERENCE_SIZE

# 已知弹窗点击预算的唯一常量，失败文案及回归应引用它。
# 实测点击时间 1/4/7/10 秒，25 秒熔断；保留 adb 偶发丢点容错。
_MAX_POPUP_CLICKS = 4

_MESSAGE_REGION = (700, 450, 600, 180)
# 文案排他门槛，标定跨页最高 0.5543。
_NETWORK_THRESHOLD = 0.88
# 重试按钮只决定点击位置，不参与模板文案判定。
# PC 横带布局中心可能位于文案和按钮之间，优先定位按钮。
# 标定：三张重试按钮正例 0.9434~1.0000，364 张夹具中其余页面无 >=0.80 命中。
_NETWORK_RETRY_BUTTON_THRESHOLD = 0.88
# 亲密度提升弹窗是内容驱动高度的居中弹窗（有无「解锁的附加功能」会改变总高度），
# 标题和关闭提示会随整体上下移动；只按标题文本找锚点，不再写死标题/关闭提示绝对坐标。
# 标定：长版（2026-08-15，标题 y273~318）1.0，短版（2026-12-16，标题 y349~394）0.931。
_INTIMACY_TITLE_REGION = (820, 160, 640, 360)
# 标题中心 → 弹窗正文区（"轻触后关闭"，点正文即可关闭）。
# 长版落 (1135,475)、短版落 (1135,552)，均在弹窗正文内，不依赖下方内容块或关闭提示位置。
_INTIMACY_BODY_OFFSET_Y = 180
_FRIENDSHIP_TITLE_REGION = (600, 150, 800, 180)
_FRIENDSHIP_CLOSE_REGION = (750, 840, 450, 190)
_FRIENDSHIP_ANCHOR_THRESHOLD = 0.55
_FRIEND_REQUEST_TITLE_REGION = (650, 240, 700, 160)
_FRIEND_REQUEST_CANCEL_REGION = (550, 720, 500, 230)
# 骑士团签到弹窗：标题在面板上部，「点击关闭」在面板下部（面板会盖住骑士团主页）。
_KNIGHTS_SIGNIN_TITLE_REGION = (700, 260, 600, 90)
_KNIGHTS_SIGNIN_CLOSE_REGION = (860, 810, 280, 70)
# ⚠️ 阈值 0.80 是按「标题锚点」定的，不是按关闭点 —— 关闭点单独不可靠：
# 全库 187 张实测「点击关闭」这四个字在 hero 的 imprint_sss_warning_popup 上能拿
# **0.9986**、imprint_result_popup 0.9908、reward_popup 0.9846、expedition
# victory_popup 0.9355 —— 因为它们用的是同一种「底部居中点击关闭/点击继续」灰字控件。
# 而标题锚点跨页最高只有 **0.3278**（hero/reward_popup），离 0.80 有 0.47 余量。
# ⇒ 必须**双锚点同时命中**才算（见 find_knights_signin_close），
#   只用关闭点会在别的弹窗上乱点。这与项目记忆里「arena/expedition 共用 confirm 锚点」
#   是同一类坑。扫描脚本：runtime_logs/_knights_signin_probe.py。
_KNIGHTS_SIGNIN_THRESHOLD = 0.80
# 「领取支援物品」弹窗（进骑士团时团员赠送的支援资源到账，会盖住骑士团主页）：
# 标题在面板上部（与签到弹窗同一 ROI），「点击关闭」在面板下部。
# 与签到弹窗同理：标题锚点排他、关闭点不排他（hero/reward_popup 上单独 0.9996），
# 必须**双锚点同时命中**。实测弹窗帧 title=1.0000 / close=1.0000；
# 跨页标题最高只有 0.3240，签到弹窗在这张图上标题仅 0.3220 ⇒ 两者互不误触。
_GIFT_SUPPORT_TITLE_REGION = (700, 260, 600, 90)
_GIFT_SUPPORT_CLOSE_REGION = (860, 810, 300, 80)
_GIFT_SUPPORT_THRESHOLD = 0.80
# 每周骑士团点数奖励须同时命中专有标题及关闭点。
# 标定正例均1.0000，跨页标题最高0.3376；关闭控件在英雄奖励页可达0.9996。
_KNIGHTS_WEEKLY_REWARD_TITLE_REGION = (700, 260, 600, 90)
_KNIGHTS_WEEKLY_REWARD_CLOSE_REGION = (860, 810, 300, 80)
_KNIGHTS_WEEKLY_REWARD_THRESHOLD = 0.80
# 世界首领辅助队伍奖励需标题及关闭点同时命中。
# 280帧标定：标题正例1.0000、跨页最高0.3320；关闭跨页0.8993。
# 标题非文字区域均值6.3，使用原样比较。
_WORLDBOSS_SUPPORT_TITLE_REGION = (700, 262, 520, 80)
_WORLDBOSS_SUPPORT_CLOSE_REGION = (860, 770, 300, 90)
_WORLDBOSS_SUPPORT_THRESHOLD = 0.80
# 段位升级奖励是段位提升之后独立的模态通知。
# 关闭控件跨页可达0.9852，标题反例最高0.4675，须双锚点。
# 305张横屏帧标定：双锚点正例1.0000，负例 min 最高0.2993，门槛0.88。
_ARENA_RANK_REWARD_TITLE_REGION = (820, 285, 360, 80)
_ARENA_RANK_REWARD_CLOSE_REGION = (860, 795, 280, 110)
_ARENA_RANK_REWARD_THRESHOLD = 0.88
# 竞技场战斗记录是入场时的防守战绩或段位变动通知。
# 标题 y242~285，比升级奖励高约59px，关闭区域与升级奖励共用。
_BATTLE_RECORD_TITLE_REGION = (820, 226, 360, 80)
_BATTLE_RECORD_CLOSE_REGION = _ARENA_RANK_REWARD_CLOSE_REGION
_BATTLE_RECORD_THRESHOLD = 0.88
# 每周排名开始通知：标题 y206~257，关闭文字 y900~945，分别限定 ROI。
_WEEKLY_RANK_START_TITLE_REGION = (740, 180, 500, 120)
_WEEKLY_RANK_START_CLOSE_REGION = (820, 850, 340, 130)
_WEEKLY_RANK_START_THRESHOLD = 0.88
# 每周排名选择奖励：标题 y307 附近，卡片 y575~702，领取文字 y837 附近。
_WEEKLY_RANK_SELECT_TITLE_REGION = (740, 275, 460, 110)
# 左天空石、右神秘奖励，两张卡片必须均处于搜索范围；交叉分0.3273。
_WEEKLY_RANK_SELECT_CARD_REGION = (735, 535, 430, 200)
_WEEKLY_RANK_SELECT_CONFIRM_REGION = (820, 800, 300, 100)
# 亮度判据的区域：正好框住「领取选择的奖励」这六个字（不掺按钮底色）。
_WEEKLY_RANK_SELECT_CONFIRM_TEXT_REGION = (853, 831, 213, 38)
_WEEKLY_RANK_SELECT_THRESHOLD = 0.88
# 未选中灰字标定 p99=153、白像素占比0；白字门槛0.01。
# 白字只用于领取按钮亮态，选择意图还须核对卡片选中状态。
_WEEKLY_RANK_SELECT_CONFIRM_LIT_RATIO = 0.01
_WEEKLY_RANK_SELECT_LUMA = 170
_WEEKLY_RANK_SELECT_SPREAD = 60
# 骑士团成长Rank提升：长标题432×54，关闭点 y1033 附近；
# 使用独立 ROI，避免与较低矮的段位奖励弹窗混淆。
_KNIGHTS_GROWTH_TITLE_REGION = (720, 160, 500, 90)
_KNIGHTS_GROWTH_CLOSE_REGION = (880, 995, 220, 90)
_KNIGHTS_GROWTH_THRESHOLD = 0.88
# 宠物礼物角标位于快捷菜单，不是模态弹窗；本体即点击目标。
# 213张夹具标定：自身1.0000、次高0.5017，门槛0.80。
_PET_GIFT_BADGE_REGION = (1500, 300, 300, 220)
_PET_GIFT_THRESHOLD = 0.80

# 网络失败分三类：横屏断线重试、竖屏社区网络异常、横屏 WebView 网络错误。
# 本判据负责第三类，需黑底白字长条和网页关闭 X 同时成立。
# 断线模板在此帧最高0.3147/0.3619，低于0.88。
# 标定：两张正例长条/X均1.0000，加载中长条0.2455/0.2450、X0.9970；
# 正常网页长条0.2161、X0.9739，227张横屏负例长条最高0.4908。
_WEB_NETWORK_MESSAGE_REGION = (560, 500, 860, 190)
_WEB_ERROR_CLOSE_REGION = (1790, 20, 192, 140)
# 原图按可见交集重定；不再用右侧 62px、顶部 32px 的空白带参与匹配。
_WEB_ERROR_CLOSE_CONTENT_REGION = frame_geometry.ContentSearchRegion((1790, 0, 130, 108))
# 门槛取 0.80，比别的弹窗那两档（0.82 / 0.88）都宽，是**故意的** —— 代价不对称：
#   漏掉长条 ⇒ 网页加载不完整、整条社区路线进不去（就是今天的形状，代价最大）；
#   误命中   ⇒ 在正常网页上点一下 X，把网页关掉，导航重试一次即可恢复。
# 而最近的负例只有 0.4908，0.80 离它仍有 0.31 的余量（正例是纯黑底 + 白字，对比度极高，
# ``TM_CCOEFF_NORMED`` 给的是 1.0000，留 0.20 的抗渲染差异余量）。
_WEB_NETWORK_THRESHOLD = 0.80
# 圆钮 X 只负责**定位**（判据是长条）：正例最低实测 0.9739、非网页帧 0.3155 ⇒ 0.85 够。
_WEB_ERROR_CLOSE_THRESHOLD = 0.85


def load_network_reconnect_templates(
    template_dir: Path,
) -> NetworkReconnectTemplates:
    alt_message = template_dir / "network_disconnected_message.png"
    retry_button = template_dir / "network_retry_button.png"
    reconnect_message = template_dir / "network_reconnect_message.png"
    return NetworkReconnectTemplates(
        message=load_template(str(template_dir / "network_message.png")),
        message_alt=(load_template(str(alt_message)) if alt_message.exists() else None),
        # 仅在模板配置中存在独立重试按钮时启用。
        # 无按钮模板时，文案模板命中保留屏幕中心落点。
        retry_button=(
            load_template(str(retry_button)) if retry_button.exists() else None
        ),
        # 可选的额外断线文案模板。
        message_reconnect=(
            load_template(str(reconnect_message))
            if reconnect_message.exists()
            else None
        ),
    )


def load_intimacy_level_up_templates(
    template_dir: Path,
) -> IntimacyLevelUpTemplates:
    return IntimacyLevelUpTemplates(
        title=load_template(str(template_dir / "intimacy_level_up_title.png")),
    )


def load_friendship_points_templates(
    template_dir: Path,
) -> FriendshipPointsTemplates:
    return FriendshipPointsTemplates(
        title=load_template(str(template_dir / "friendship_points_title.png")),
        close=load_template(str(template_dir / "friendship_points_close.png")),
    )


def load_friend_request_templates(
    template_dir: Path,
) -> FriendRequestTemplates:
    return FriendRequestTemplates(
        title=load_template(str(template_dir / "friend_request_title.png")),
        cancel=load_template(str(template_dir / "friend_request_cancel.png")),
    )


def load_knights_signin_templates(
    template_dir: Path,
) -> KnightsSigninTemplates:
    return KnightsSigninTemplates(
        title=load_template(str(template_dir / "knights_signin_title.png")),
        close=load_template(str(template_dir / "knights_signin_close.png")),
        shared_only=bool(getattr(template_dir, "shared_only", False)),
    )


def load_gift_support_templates(
    template_dir: Path,
) -> GiftSupportTemplates:
    return GiftSupportTemplates(
        title=load_template(str(template_dir / "gift_support_title.png")),
        close=load_template(str(template_dir / "gift_support_close.png")),
    )


def load_knights_weekly_reward_templates(
    template_dir: Path,
) -> KnightsWeeklyRewardTemplates:
    return KnightsWeeklyRewardTemplates(
        title=load_template(str(template_dir / "knights_weekly_reward_title.png")),
        close=load_template(str(template_dir / "knights_weekly_reward_close.png")),
    )


def load_worldboss_support_reward_templates(
    template_dir: Path,
) -> WorldBossSupportRewardTemplates:
    """读「世界首领辅助队伍奖励」弹窗的两个锚点（``templates/navigation`` 下）。

    与骑士团那三个弹窗同目录（它们说的是同一页上的事：盖在骑士团 / 世界首领战主页上）。
    两张都直接 ``load_template`` —— 缺一张就开跑前抛，不做静默降级。
    """
    return WorldBossSupportRewardTemplates(
        title=load_template(str(template_dir / "worldboss_support_reward_title.png")),
        close=load_template(str(template_dir / "worldboss_support_reward_close.png")),
    )


def load_knights_growth_rank_templates(
    template_dir: Path,
) -> KnightsGrowthRankTemplates:
    """读「骑士团成长Rank提升」弹窗的两个锚点（``templates/navigation`` 下）。

    与骑士团那三个弹窗同目录（它们说的是同一页上的事）。
    两张都直接 ``load_template`` —— 缺一张就开跑前抛，不做静默降级。
    """
    return KnightsGrowthRankTemplates(
        title=load_template(str(template_dir / "knights_growth_rank_title.png")),
        close=load_template(str(template_dir / "knights_growth_rank_close.png")),
    )


def load_battle_record_templates(
    template_dir: Path,
) -> BattleRecordTemplates:
    """读「战斗记录」弹窗的两个锚点（``templates/navigation`` 下）。

    ``close`` **直接读「段位升级奖励」那张**（同一行「点击关闭」灰字）——
    同一个控件只该有一份图，另存第二份迟早漂移。
    两张都直接 ``load_template`` —— 缺一张就开跑前抛，不做静默降级。
    """
    return BattleRecordTemplates(
        title=load_template(str(template_dir / "battle_record_title.png")),
        close=load_template(str(template_dir / "arena_rank_reward_close.png")),
    )


def load_weekly_rank_start_templates(
    template_dir: Path,
) -> WeeklyRankStartTemplates:
    """读「新的每周排名开始！」弹窗的两个锚点（``templates/navigation`` 下）。

    ``close`` 复用「段位升级奖励」那张通用「点击关闭」灰字图 —— 同一个控件只存一份。
    两张都直接 ``load_template``，缺图就开跑前抛，不做静默降级。
    """
    return WeeklyRankStartTemplates(
        title=load_template(str(template_dir / "weekly_rank_start_title.png")),
        close=load_template(str(template_dir / "arena_rank_reward_close.png")),
    )


def load_weekly_rank_select_templates(
    template_dir: Path,
) -> WeeklyRankSelectTemplates:
    """读「每周排名选择奖励」弹窗的三个锚点（``templates/navigation`` 下）。

    三张都是本层专用，缺一张就开跑前抛 —— 尤其 ``sky_stone`` 是「点哪个奖励」的
    唯一依据，缺了不能退回写死坐标，那会点错奖励且一周只能领一次。
    """
    return WeeklyRankSelectTemplates(
        title=load_template(str(template_dir / "weekly_rank_select_title.png")),
        sky_stone=load_template(str(template_dir / "weekly_rank_select_sky_stone.png")),
        mystic=load_template(str(template_dir / "weekly_rank_select_mystic.png")),
        confirm=load_template(str(template_dir / "weekly_rank_select_confirm.png")),
    )


def load_arena_rank_reward_templates(
    template_dir: Path,
) -> ArenaRankRewardTemplates:
    """读「竞技场段位升级奖励」弹窗的两个锚点（``templates/navigation`` 下）。

    放 ``navigation/`` 与 ``worldboss_support_reward_*`` 同一目录 —— 它们都是
    「盖在某一页上、压暗底页锚点」的模态弹窗，导航那边的 ``observe()`` 也要报出页名，
    两边读同一份图，别放两处。
    两张都直接 ``load_template`` —— 缺一张就开跑前抛，不做静默降级。
    """
    return ArenaRankRewardTemplates(
        title=load_template(str(template_dir / "arena_rank_reward_title.png")),
        close=load_template(str(template_dir / "arena_rank_reward_close.png")),
        shared_only=bool(getattr(template_dir, "shared_only", False)),
    )


def load_pet_gift_templates(template_dir: Path) -> PetGiftTemplates:
    return PetGiftTemplates(
        badge=load_template(str(template_dir / "pet_gift_badge.png")),
    )


def load_web_network_error_templates(
    template_dir: Path,
) -> WebNetworkErrorTemplates:
    """读「网页网络错误」的两个锚点（``templates/navigation`` 下）。

    ⚠️ **fail closed**：两张都直接 ``load_template``，缺一张就当场抛 —— 不做
    ``if exists() else None`` 静默降级。
    """
    return WebNetworkErrorTemplates(
        message=load_template(str(template_dir / "web_network_message.png")),
        close=load_template(str(template_dir / "web_error_close.png")),
    )


def find_intimacy_level_up_dismiss(
    screen: np.ndarray,
    templates: IntimacyLevelUpTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """按标题文本找锚点，返回标题下方正文区的相对点击点。

    同一种弹窗会因内容块（有无「解锁的附加功能」）改变高度并整体垂直居中：
    长版标题在 y≈295，短版在 y≈372（1982×1132 基准）。只按标题锚定、点击点
    用相对标题的固定偏移（换算屏幕比例），不依赖下方关闭提示的绝对位置。
    """
    lower = np.array([0, 0, 100])
    upper = np.array([179, 100, 255])
    ref_x, ref_y, ref_width, ref_height = _INTIMACY_TITLE_REGION
    if content_render is None:
        scale_x = screen.shape[1] / _REFERENCE_SIZE[0]
        scale_y = screen.shape[0] / _REFERENCE_SIZE[1]
        x, y, width, height = (
            round(ref_x * scale_x),
            round(ref_y * scale_y),
            round(ref_width * scale_x),
            round(ref_height * scale_y),
        )
        search = frame_geometry.crop_at_legacy_region(screen, (x, y, width, height))
    else:
        region = frame_geometry.ContentSearchRegion.from_legacy(_INTIMACY_TITLE_REGION)
        frame_geometry.require_content_search(content_render, region)
        left, top, width, height = region.rect
        search = content_render[top:top + height, left:left + width]
        x, y, scale_y = ref_x, ref_y, 1.0
    search_hsv = cv2.cvtColor(search, cv2.COLOR_RGB2HSV)
    template_hsv = cv2.cvtColor(templates.title, cv2.COLOR_RGB2HSV)
    match = find_template(
        cv2.inRange(search_hsv, lower, upper),
        cv2.inRange(template_hsv, lower, upper),
        0.82,
        reference_size=(ref_width, ref_height),
    )
    if match is None:
        return None
    title_x = x + match.center[0]
    title_y = y + match.center[1]
    offset_y = round(_INTIMACY_BODY_OFFSET_Y * scale_y)
    return Match((title_x, title_y + offset_y), match.score)


def find_network_retry(
    screen: np.ndarray,
    templates: NetworkReconnectTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """识别断线提示并返回本次可用的重试位置。

    文案外观与按钮独立：交叉样本的文案、按钮得分分别为 0.9992、0.9854，
    不要求固定配对。文案模板阈值 0.88，标定跨页最高 0.5543。
    文案模板命中后优先定位 retry_button，未命中时按现行策略返回屏幕中心；
    全屏横带的中心可能位于文案与按钮之间，因此不能把中心点击等同于重试成功。
    模板文案未命中时，精确文字兜底必须同时定位「点击重试」，否则返回 None。
    """
    if content_render is not None and templates.retry_button is not None:
        raise ValueError("network retry template requires whole reference frame competition")
    reader = _PopupRegionReader(screen, content_render)
    for message_template in (
        templates.message,
        templates.message_alt,
        templates.message_reconnect,
    ):
        if message_template is None:
            continue
        message = reader.template(message_template, _NETWORK_THRESHOLD, _MESSAGE_REGION)
        if message is not None:
            if templates.retry_button is not None:
                retry = find_template(
                    screen,
                    templates.retry_button,
                    _NETWORK_RETRY_BUTTON_THRESHOLD,
                    reference_size=_REFERENCE_SIZE,
                )
                if retry is not None:
                    return Match(retry.center, message.score)
            # Keep the legacy fallback's semantic point; the center of the
            # content frame has a different location once padding is removed.
            width, height = _REFERENCE_SIZE if content_render is not None else (screen.shape[1], screen.shape[0])
            return Match((width // 2, height // 2), message.score)
    if templates.message is None:
        return None
    message = reader.confirm(
        templates.message, _MESSAGE_REGION, "网络连接异常，请重新连接",
        threshold=_NETWORK_THRESHOLD, white_text=True,
    )
    if message is None:
        return None
    retry = reader.exact((700, 650, 520, 140), "点击重试", white_text=True)
    return Match(retry.center, min(message.score, retry.score)) if retry is not None else None


class _PopupRegionReader:
    """Use the existing local evidence rules, returning reference-frame Match centers.

    Explicit content readers do not need a full reference frame. Production
    literal OCR reads fully contained game pixels without changing scaling or
    recognition trace coordinates; other legacy cases retain their source.
    A legacy region supplied with ``content_render`` must lie entirely inside
    the original game content; cross-edge controls use an explicit
    ``ContentSearchRegion`` instead of synthesized padding.
    """

    def __init__(self, screen: np.ndarray, content_render: np.ndarray | None) -> None:
        self.screen = screen
        self.content_render = content_render
        if content_render is not None:
            require_reference_window_source(screen, content_render)

    @staticmethod
    def _content_region(
        region: tuple[int, int, int, int] | frame_geometry.ContentSearchRegion,
    ) -> frame_geometry.ContentSearchRegion:
        if isinstance(region, frame_geometry.ContentSearchRegion):
            return region
        rect = frame_geometry.clip_legacy_region_to_render(region)
        if rect is None or rect[2:] != region[2:]:
            raise ValueError("popup search region must lie entirely within original game content")
        return frame_geometry.ContentSearchRegion(rect)

    def _window(
        self,
        region: tuple[int, int, int, int] | frame_geometry.ContentSearchRegion,
        read: Callable[[np.ndarray, tuple[int, int, int, int], tuple[int, int]], Match | None],
    ) -> Match | None:
        if self.content_render is None:
            if isinstance(region, frame_geometry.ContentSearchRegion):
                raise ValueError("content search region requires an original frame")
            return read(self.screen, region, _REFERENCE_SIZE)
        native = self._content_region(region)
        left, top, width, height = native.rect
        if self.screen is self.content_render:
            window = trace_content_search(self.content_render, native)
        else:
            window = trace_reference_window(
                self.screen, self.content_render,
                (left, top + frame_geometry.LEGACY_TOP, width, height),
            )
        with window as pixels:
            match = read(pixels, (0, 0, width, height), (width, height))
        if match is None:
            return None
        center = frame_geometry.to_legacy_point(
            (left + int(match.center[0]), top + int(match.center[1])),
        )
        if center is None:
            raise ValueError("popup match is outside original game content")
        return Match(center, match.score, match.scale)

    def locate(
        self, template: np.ndarray, threshold: float,
        region: tuple[int, int, int, int] | frame_geometry.ContentSearchRegion,
    ) -> Match | None:
        return self._window(region, lambda view, box, size: _locate_text(
            view, template, threshold, region=box, reference_size=size,
        ))

    def template(
        self, template: np.ndarray, threshold: float,
        region: tuple[int, int, int, int] | frame_geometry.ContentSearchRegion,
        *, mode: str = MATCH_MODE_RAW,
    ) -> Match | None:
        options = {"mode": mode} if mode != MATCH_MODE_RAW else {}
        return self._window(region, lambda view, box, size: find_template(
            view, template, threshold, region=box, reference_size=size, **options,
        ))

    def confirm(
        self, template: np.ndarray,
        region: tuple[int, int, int, int] | frame_geometry.ContentSearchRegion,
        literal: str, *, threshold: float | None = None, white_text: bool = False,
    ) -> Match | None:
        options = {} if threshold is None else {"threshold": threshold}
        if white_text:
            options["white_text"] = True
        return self._window(region, lambda view, box, size: confirm_text_template(
            view, template, box, literal, size, **options,
        ))

    def exact(
        self, region: tuple[int, int, int, int], literal: str, *, white_text: bool = False,
        prefer_white_mask: bool = False,
    ) -> Match | None:
        options = {"white_text": True} if white_text else {}
        if prefer_white_mask:
            options["prefer_white_mask"] = True
        width, height = _REFERENCE_SIZE
        if (self.content_render is None and self.screen.shape == (height, width, 3)
                and self.screen.dtype == np.uint8):
            # Read the complete game ROI while preserving the captured frame's
            # coordinates for recognition trace and any authorized click.
            clipped = frame_geometry.clip_legacy_region_to_render(region)
            if clipped is not None and clipped[2:] == region[2:]:
                view, origin = frame_geometry.crop_at_content_region(self.screen, clipped)
                _, _, w, h = region
                match = find_exact_text(
                    view, (0, 0, w, h), literal, (w, h),
                    trace_source=ExactTextTraceSource(self.screen, origin, _REFERENCE_SIZE),
                    **options,
                )
                if match is None:
                    return None
                x, y = origin
                cx, cy = match.center
                return Match((x + cx, y + cy), match.score, match.scale)
        return self._window(region, lambda view, box, size: find_exact_text(
            view, box, literal, size, **options,
        ))


def find_friendship_points_popup_close(
    screen: np.ndarray,
    title_template: np.ndarray,
    close_template: np.ndarray,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """Return the close anchor only when both friendship-popup anchors exist."""
    lower = np.array([0, 0, 120])
    upper = np.array([179, 110, 255])

    def locate(template: np.ndarray, region: tuple[int, int, int, int]):
        scale_x = 1.0 if content_render is not None else screen.shape[1] / _REFERENCE_SIZE[0]
        scale_y = 1.0 if content_render is not None else screen.shape[0] / _REFERENCE_SIZE[1]
        ref_x, ref_y, ref_width, ref_height = region
        x, y, width, height = (
            round(ref_x * scale_x),
            round(ref_y * scale_y),
            round(ref_width * scale_x),
            round(ref_height * scale_y),
        )
        if content_render is None:
            search = frame_geometry.crop_at_legacy_region(screen, (x, y, width, height))
        else:
            roi = frame_geometry.render_roi_for_legacy_region(content_render, region)
            if roi is None:
                raise ValueError("friendship popup search region is outside game content")
            search = roi.pixels
        search_hsv = cv2.cvtColor(search, cv2.COLOR_RGB2HSV)
        template_hsv = cv2.cvtColor(template, cv2.COLOR_RGB2HSV)
        match = find_template(
            cv2.inRange(search_hsv, lower, upper),
            cv2.inRange(template_hsv, lower, upper),
            _FRIENDSHIP_ANCHOR_THRESHOLD,
            reference_size=(ref_width, ref_height),
        )
        if match is None:
            return None
        return Match((x + match.center[0], y + match.center[1]), match.score)

    title = locate(title_template, _FRIENDSHIP_TITLE_REGION)
    close = locate(close_template, _FRIENDSHIP_CLOSE_REGION)
    if title is None or close is None:
        return None
    return Match(close.center, min(title.score, close.score))


def _read_friend_request(
    screen: np.ndarray,
    title_template: np.ndarray,
    cancel_template: np.ndarray,
    *,
    content_render: np.ndarray | None = None,
) -> tuple[Match | None, Match | None]:
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(title_template, 0.82, _FRIEND_REQUEST_TITLE_REGION)
    if title is None:
        return None, None
    return title, reader.locate(cancel_template, 0.82, _FRIEND_REQUEST_CANCEL_REGION)


def find_friend_request_cancel(
    screen: np.ndarray,
    title_template: np.ndarray,
    cancel_template: np.ndarray,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """Return Cancel only when both friend-request popup anchors are present."""
    title, cancel = _read_friend_request(screen, title_template, cancel_template, content_render=content_render)
    if title is None or cancel is None:
        return None
    return Match(cancel.center, min(title.score, cancel.score))


# 领取支援物品独立于赠送支援及世界首领辅助奖励；交叉标题分0.4572/0.2150，
# 对应关闭点0.6551/0.7082，故需专有标题证据。
_GIFT_CLAIM_TITLE_REGION = (760, 250, 460, 120)
_GIFT_CLAIM_CLOSE_REGION = (830, 800, 320, 120)
_GIFT_CLAIM_THRESHOLD = 0.85


@dataclass(frozen=True)
class GiftClaimTemplates:
    title: np.ndarray | None
    close: np.ndarray


def _load_shared_notice_close(template_dir: Path) -> np.ndarray | None:
    # Same text control as the arena rank reward. The title identifies the
    # notice; the close control alone never authorizes dismissing a page.
    path = template_dir.parent / "navigation" / "arena_rank_reward_close.png"
    return load_template(str(path)) if path.is_file() else None


def _find_shared_template_notice_close(
    screen: np.ndarray,
    template: np.ndarray,
    title_region: tuple[int, int, int, int],
    title_text: str,
    close_region: tuple[int, int, int, int],
    threshold: float,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """Shared close candidate plus exact foreground title and literal close OCR.

    Keep the existing visual threshold and bounded scale range. Match close
    first as a cheap prefilter; only run OCR when a visual candidate exists.
    A unique OCR label must agree spatially with every above-threshold hit.
    """
    reader = _PopupRegionReader(screen, content_render)
    original_title_region, original_close_region = title_region, close_region
    reference_size = _REFERENCE_SIZE
    if content_render is not None:
        frame_geometry.require_render_frame(content_render)
        raw_title = frame_geometry.clip_legacy_region_to_render(title_region)
        raw_close = frame_geometry.clip_legacy_region_to_render(close_region)
        if (raw_title is None or raw_close is None
                or raw_title[2:] != title_region[2:] or raw_close[2:] != close_region[2:]):
            raise ValueError("shared notice regions must be entirely within original game content")
        screen, reference_size = content_render, frame_geometry.RENDER_SIZE
        title_region, close_region = raw_title, raw_close
    attempts = [(MATCH_MODE_RAW, 1.0), (MATCH_MODE_SMOOTH, 1.0)]
    attempts.extend((MATCH_MODE_SMOOTH, scale) for scale in SCALE_FALLBACK_STEPS)
    candidates = []
    for mode, scale in attempts:
        scan = scan_unique_template(
            screen, template, threshold, close_region, reference_size,
            mode=mode, template_scale=scale,
        )
        if scan.rejection == "multiple_peaks":
            # The same frame contains two plausible close controls.
            return None
        if scan.best is not None and scan.rejection is None and scan.best.score >= threshold:
            candidates.append(scan.best)
        if mode == MATCH_MODE_RAW and candidates:
            break
    if not candidates:
        return None
    if content_render is not None:
        # The matcher candidates and the action both return to route reference
        # coordinates, while OCR attributes its own region to the real capture.
        lifted = []
        for hit in candidates:
            center = frame_geometry.to_legacy_point(hit.center)
            if center is None:
                raise ValueError("shared notice match is outside original game content")
            lifted.append(Match(center, hit.score, hit.scale))
        candidates = lifted
        title = reader.exact(original_title_region, title_text)
        close = reader.exact(original_close_region, "点击关闭") if title is not None else None
    else:
        title = find_exact_text(screen, title_region, title_text, reference_size)
        close = find_exact_text(screen, close_region, "点击关闭", reference_size) if title is not None else None
    if title is None:
        return None
    if close is None:
        raise SharedNoticeCloseUnconfirmed(f"「{title_text}」弹窗的关闭标签无法确认，已停止输入")
    sx = screen.shape[1] / reference_size[0]
    sy = screen.shape[0] / reference_size[1]
    if any(
        abs(hit.center[0] - close.center[0]) > template.shape[1] * sx / 2
        or abs(hit.center[1] - close.center[1]) > template.shape[0] * sy / 2
        for hit in candidates
    ):
        raise SharedNoticeCloseUnconfirmed(f"「{title_text}」弹窗关闭位置冲突，已停止输入")
    return candidates[0]


def load_gift_claim_templates(template_dir: Path) -> GiftClaimTemplates | None:
    title = template_dir / "gift_claim_title.png"
    close = template_dir / "gift_claim_close.png"
    if not (title.exists() and close.exists()):
        shared = _load_shared_notice_close(template_dir)
        return GiftClaimTemplates(None, shared) if shared is not None else None
    return GiftClaimTemplates(
        title=load_template(str(title)),
        close=load_template(str(close)),
    )


def find_gift_claim_close(
    screen: np.ndarray,
    templates: GiftClaimTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """Return the close control only when both 领取支援物品 anchors are present."""
    if templates.title is None:
        return _find_shared_template_notice_close(
            screen, templates.close, _GIFT_CLAIM_TITLE_REGION, "领取支援物品",
            _GIFT_CLAIM_CLOSE_REGION, _GIFT_CLAIM_THRESHOLD, content_render=content_render,
        )
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(templates.title, _GIFT_CLAIM_THRESHOLD, _GIFT_CLAIM_TITLE_REGION)
    if title is None:
        return None
    close = reader.locate(templates.close, _GIFT_CLAIM_THRESHOLD, _GIFT_CLAIM_CLOSE_REGION)
    if close is None:
        return None
    return Match(close.center, min(title.score, close.score))


# 账号 Rank 提升使用不含可变等级及行动力数字的固定标题和底部箭头。
# 素材标定来源为 PC 帧；不据此宣称双端实机验收。
_ACCOUNT_RANK_UP_TITLE_REGION = (600, 920, 800, 120)
_ACCOUNT_RANK_UP_CLOSE_REGION = (760, 1000, 460, 140)
# 原图止于第 1080 行：底部 8px 不在游戏内容内，按实际可见 132 行声明。
_ACCOUNT_RANK_UP_CLOSE_CONTENT_REGION = frame_geometry.ContentSearchRegion((760, 948, 460, 132))
_ACCOUNT_RANK_UP_THRESHOLD = 0.85


@dataclass(frozen=True)
class AccountRankUpTemplates:
    title: np.ndarray
    close: np.ndarray


def load_account_rank_up_templates(
    template_dir: Path,
) -> AccountRankUpTemplates | None:
    title = template_dir / "account_rank_up_title.png"
    close = template_dir / "account_rank_up_close.png"
    if not (title.exists() and close.exists()):
        return None
    return AccountRankUpTemplates(
        title=load_template(str(title)),
        close=load_template(str(close)),
    )


def _read_account_rank_up(
    screen: np.ndarray,
    templates: AccountRankUpTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> tuple[bool, Match | None]:
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(templates.title, _ACCOUNT_RANK_UP_THRESHOLD, _ACCOUNT_RANK_UP_TITLE_REGION)
    if title is None:
        return False, None
    close_region = (
        _ACCOUNT_RANK_UP_CLOSE_REGION
        if content_render is None
        else _ACCOUNT_RANK_UP_CLOSE_CONTENT_REGION
    )
    close = reader.locate(templates.close, _ACCOUNT_RANK_UP_THRESHOLD, close_region)
    if close is None:
        return True, None
    return True, Match(close.center, min(title.score, close.score))


def find_account_rank_up_close(
    screen: np.ndarray,
    templates: AccountRankUpTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """Return the close control only when both 账号 Rank 提升 anchors are present."""
    return _read_account_rank_up(screen, templates, content_render=content_render)[1]


# 账号升等小窗不同于整屏 Rank 提升；交叉模板分0.72/0.51。
# 使用固定正文及关闭控件，排除变化的行动力上限数字。
_ACCOUNT_LEVEL_UP_TITLE_REGION = (700, 430, 600, 120)
_ACCOUNT_LEVEL_UP_CLOSE_REGION = (860, 700, 300, 150)
_ACCOUNT_LEVEL_UP_THRESHOLD = 0.85


@dataclass(frozen=True)
class SmithUpgradeTemplates:
    title: np.ndarray
    close: np.ndarray


def load_smith_upgrade_templates(template_dir: Path) -> SmithUpgradeTemplates:
    return SmithUpgradeTemplates(
        title=load_template(str(template_dir / "smith_upgrade_title.png")),
        close=load_template(str(template_dir / "smith_upgrade_close.png")),
    )


def find_smith_upgrade_close(
    screen: np.ndarray,
    templates: SmithUpgradeTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """只有专属标题和底部「轻触后关闭」同时出现，才返回关闭证据。"""
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(templates.title, 0.85, (690, 200, 520, 140))
    if title is None:
        return None
    close = reader.locate(templates.close, 0.85, (810, 1040, 300, 90))
    if close is None:
        return None
    return Match(close.center, min(title.score, close.score))


@dataclass(frozen=True)
class AccountLevelUpTemplates:
    title: np.ndarray
    close: np.ndarray


def load_account_level_up_templates(
    template_dir: Path,
) -> AccountLevelUpTemplates | None:
    title = template_dir / "account_level_up_title.png"
    close = template_dir / "account_level_up_close.png"
    if not (title.exists() and close.exists()):
        return None
    return AccountLevelUpTemplates(
        title=load_template(str(title)),
        close=load_template(str(close)),
    )


def _read_account_level_up(
    screen: np.ndarray,
    templates: AccountLevelUpTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> tuple[bool, Match | None]:
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(templates.title, _ACCOUNT_LEVEL_UP_THRESHOLD, _ACCOUNT_LEVEL_UP_TITLE_REGION)
    if title is None:
        return False, None
    close = reader.locate(templates.close, _ACCOUNT_LEVEL_UP_THRESHOLD, _ACCOUNT_LEVEL_UP_CLOSE_REGION)
    if close is None:
        return True, None
    return True, Match(close.center, min(title.score, close.score))


def find_account_level_up_close(
    screen: np.ndarray,
    templates: AccountLevelUpTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """Return the close control only when both 账号升等 anchors are present."""
    return _read_account_level_up(screen, templates, content_render=content_render)[1]


# 支线故事解锁通知的正文和插画可变，只使用固定标题及关闭点双锚点。
_SIDE_STORY_NOTICE_TITLE_REGION = (760, 240, 460, 120)
_SIDE_STORY_NOTICE_CLOSE_REGION = (830, 840, 320, 120)
_SIDE_STORY_NOTICE_THRESHOLD = 0.85


@dataclass(frozen=True)
class SideStoryNoticeTemplates:
    title: np.ndarray | None
    close: np.ndarray


def load_side_story_notice_templates(
    template_dir: Path,
) -> SideStoryNoticeTemplates | None:
    title = template_dir / "side_story_notice_title.png"
    close = template_dir / "side_story_notice_close.png"
    if not (title.exists() and close.exists()):
        shared = _load_shared_notice_close(template_dir)
        return SideStoryNoticeTemplates(None, shared) if shared is not None else None
    return SideStoryNoticeTemplates(
        title=load_template(str(title)),
        close=load_template(str(close)),
    )


def find_side_story_notice_close(
    screen: np.ndarray,
    templates: SideStoryNoticeTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """Return the close control only when both 支线故事通知 anchors are present."""
    if templates.title is None:
        return _find_shared_template_notice_close(
            screen, templates.close, _SIDE_STORY_NOTICE_TITLE_REGION, "支线故事通知",
            _SIDE_STORY_NOTICE_CLOSE_REGION, _SIDE_STORY_NOTICE_THRESHOLD,
            content_render=content_render,
        )
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(
        templates.title,
        _SIDE_STORY_NOTICE_THRESHOLD,
        _SIDE_STORY_NOTICE_TITLE_REGION,
    )
    if title is None:
        return None
    close = reader.locate(
        templates.close,
        _SIDE_STORY_NOTICE_THRESHOLD,
        _SIDE_STORY_NOTICE_CLOSE_REGION,
    )
    if close is None:
        return None
    return Match(close.center, min(title.score, close.score))


# 获得奖励通知的正文及奖励图标可变，使用固定标题与关闭双锚点。
# bonus_reward 在该通知样本仅0.7724，低于0.80，不可混用。
_REWARD_NOTICE_TITLE_REGION = (800, 240, 500, 120)
_REWARD_NOTICE_CLOSE_REGION = (830, 780, 320, 120)
_REWARD_NOTICE_THRESHOLD = 0.85


@dataclass(frozen=True)
class RewardNoticeTemplates:
    title: np.ndarray | None
    close: np.ndarray


def load_reward_notice_templates(template_dir: Path) -> RewardNoticeTemplates | None:
    title = template_dir / "reward_notice_title.png"
    close = template_dir / "reward_notice_close.png"
    if not (title.exists() and close.exists()):
        shared = _load_shared_notice_close(template_dir)
        return RewardNoticeTemplates(None, shared) if shared is not None else None
    return RewardNoticeTemplates(
        title=load_template(str(title)),
        close=load_template(str(close)),
    )


def find_reward_notice_close(
    screen: np.ndarray,
    templates: RewardNoticeTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """Return the close control only when both 获得奖励 anchors are present."""
    if templates.title is None:
        return _find_shared_template_notice_close(
            screen, templates.close, _REWARD_NOTICE_TITLE_REGION, "获得奖励",
            _REWARD_NOTICE_CLOSE_REGION, _REWARD_NOTICE_THRESHOLD,
            content_render=content_render,
        )
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(
        templates.title,
        _REWARD_NOTICE_THRESHOLD,
        _REWARD_NOTICE_TITLE_REGION,
    )
    if title is None:
        return None
    close = reader.locate(
        templates.close,
        _REWARD_NOTICE_THRESHOLD,
        _REWARD_NOTICE_CLOSE_REGION,
    )
    if close is None:
        return None
    return Match(close.center, min(title.score, close.score))


def find_knights_signin_close(
    screen: np.ndarray,
    title_template: np.ndarray,
    close_template: np.ndarray,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """Return the close anchor only when both knights-signin popup anchors exist.

    这是「每天第一次进骑士团」的签到达成度奖励弹窗。它盖在骑士团主页上，
    把底页的 ``worldboss_entry`` 锚点从 0.9890 压到 0.4477（低于 0.85 门槛），
    所以弹窗期间页面识别必然失败 —— 必须先关掉它再识别，不能指望穿透。

    两个锚点都命中才算，避免「点击关闭」这四个字在别的弹窗上撞车。
    实测弹窗帧上双锚点都是 1.0000，弹窗关闭后标题掉到 0.1799、关闭点掉到 0.3012。
    """
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(title_template, _KNIGHTS_SIGNIN_THRESHOLD, _KNIGHTS_SIGNIN_TITLE_REGION)
    if title is not None:
        close = reader.locate(close_template, _KNIGHTS_SIGNIN_THRESHOLD, _KNIGHTS_SIGNIN_CLOSE_REGION)
        if close is not None:
            return Match(close.center, min(title.score, close.score))
    # 双端共用精确文字兜底；两项文字证据均须成立。
    close = reader.confirm(close_template, _KNIGHTS_SIGNIN_CLOSE_REGION, "点击关闭")
    if close is not None and reader.exact(_KNIGHTS_SIGNIN_TITLE_REGION, "骑士团签到达成度奖励") is not None:
        return close
    return None


def find_gift_support_close(
    screen: np.ndarray,
    title_template: np.ndarray,
    close_template: np.ndarray,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """Return the close anchor only when both gift-support popup anchors exist.

    这是「进骑士团时团员赠送的支援资源到账」弹窗（标题「领取支援物品」）。
    它和签到弹窗一样盖在骑士团主页上，会把底页锚点压暗 ⇒ 弹窗期间页面识别必然失败，
    必须先关掉它再识别，不能指望穿透。

    两个锚点都命中才算：标题锚点排他（跨页最高 0.3240），
    但「点击关闭」这四个字单独不排他（hero/reward_popup 上 0.9996），
    所以必须靠标题把「点击关闭」的乱命中挡掉。
    实测弹窗帧双锚点都是 1.0000。
    """
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(title_template, _GIFT_SUPPORT_THRESHOLD, _GIFT_SUPPORT_TITLE_REGION)
    if title is None:
        return None
    close = reader.locate(close_template, _GIFT_SUPPORT_THRESHOLD, _GIFT_SUPPORT_CLOSE_REGION)
    if close is None:
        return None
    return Match(close.center, min(title.score, close.score))


def find_knights_weekly_reward_close(
    screen: np.ndarray,
    title_template: np.ndarray,
    close_template: np.ndarray,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """Return the close anchor only when both weekly-reward popup anchors exist.

    这是「每周一骑士团点数结算」弹窗（标题「获得每周骑士团点数奖励」）。
    它和签到/支援弹窗一样盖在骑士团主页上，会把底页锚点压暗 ⇒ 弹窗期间页面
    识别必然失败，必须先关掉它再识别，不能指望穿透。

    两个锚点都命中才算：标题锚点排他（跨页最高 0.3376），
    但「点击关闭」这四个字单独不排他（hero/reward_popup 上 0.9996），
    所以必须靠标题把「点击关闭」的乱命中挡掉。实测弹窗帧双锚点都是 1.0000。
    """
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(title_template, _KNIGHTS_WEEKLY_REWARD_THRESHOLD, _KNIGHTS_WEEKLY_REWARD_TITLE_REGION)
    if title is None:
        return None
    close = reader.locate(close_template, _KNIGHTS_WEEKLY_REWARD_THRESHOLD, _KNIGHTS_WEEKLY_REWARD_CLOSE_REGION)
    if close is None:
        return None
    return Match(close.center, min(title.score, close.score))


def find_worldboss_support_reward_close(
    screen: np.ndarray,
    title_template: np.ndarray,
    close_template: np.ndarray,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """认「世界首领辅助队伍奖励」弹窗，命中就返回底部「点击关闭」那行灰字的中心。

    这是**每天都会遇到**的一层：同僚团员借你的辅助队伍出战并拿到奖励后，进
    「世界首领战主页」时可弹出并压暗底页，需独立识别。

    为什么必须双锚点：标题排他（跨页最高 0.3320），但「点击关闭」这四个字在
    ``reward_popup`` 上是 0.8993、``popup_spring`` / ``popup_penguin_*`` 都是 0.8991
    —— 那是游戏里通用的一条灰字控件，**单独用会在别的领奖弹窗上乱点**。
    """
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(title_template, _WORLDBOSS_SUPPORT_THRESHOLD, _WORLDBOSS_SUPPORT_TITLE_REGION)
    if title is None:
        return None
    close = reader.locate(close_template, _WORLDBOSS_SUPPORT_THRESHOLD, _WORLDBOSS_SUPPORT_CLOSE_REGION)
    if close is None:
        return None
    return Match(close.center, min(title.score, close.score))


# 未知页面恢复模块在业务页面连续未知后调用此关闭控件判据。
# 通用关闭字样不排他：515张夹具中22张过0.85、27张过0.80，均为弹窗或结果框。
# 关闭 y 跨弹窗约770~1040，故全屏搜索；正例0.9025，落点(902,820)。
# 原样 RGB 匹配；灰字峰值171低于白掩膜200，不能使用白掩膜。
# 复用世界首领奖励关闭模板；不能用该证据独自证明业务回执。
_GENERIC_CLOSE_THRESHOLD = 0.85
# 通用关闭模板中心在文字，实际输入目标为下方箭头。
# 标定文字中心 y834/843，箭头 y887/889，差46~53px；偏移+50只改变落点。
_GENERIC_CLOSE_ARROW_OFFSET_Y = 50


def find_generic_click_close(
    screen: np.ndarray, close_template: np.ndarray
) -> Match | None:
    """未知模态弹窗底部的「点击关闭」→ 返回**箭头开关**的落点；没有就 None。

    本函数只回答「画面上有没有那行灰字、点哪」，**不回答**「这是不是弹窗」。
    仅供未知页面恢复的后置流程与只读前景阻断检测调用。

    落点含 ``_GENERIC_CLOSE_ARROW_OFFSET_Y`` 下移：灰字本身不响应点击，下方 ∨ 才是开关。
    """
    match = _locate_text(
        screen,
        close_template,
        _GENERIC_CLOSE_THRESHOLD,
        reference_size=_REFERENCE_SIZE,
    )
    if match is None:
        return None
    offset = round(_GENERIC_CLOSE_ARROW_OFFSET_Y * screen.shape[0] / _REFERENCE_SIZE[1])
    return Match((match.center[0], match.center[1] + offset), match.score)



def find_generic_close_content(
    render: np.ndarray, close_template: np.ndarray
) -> Match | None:
    """Reuse the existing close template/offset on native game pixels.

    Return the physical game point so callers declare content_pixels=True.
    Never scale the 1920px game into the old padded canvas.
    """
    frame_geometry.require_render_frame(render)
    match = _locate_text(
        render, close_template, _GENERIC_CLOSE_THRESHOLD,
        reference_size=frame_geometry.RENDER_SIZE,
    )
    if match is None:
        return None
    point = (match.center[0], match.center[1] + _GENERIC_CLOSE_ARROW_OFFSET_Y)
    return Match(point, match.score) if frame_geometry.is_content_point(point) else None

def find_arena_rank_reward_close(
    screen: np.ndarray,
    title_template: np.ndarray,
    close_template: np.ndarray,
    *,
    shared_only: bool = False,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """认「竞技场段位升级奖励」弹窗，命中就返回底部「点击关闭」那行字的中心。

    首次升至各段位时可出现升级奖励弹窗，覆盖并压暗底页；
    应独立识别该弹窗，而非依赖底页锚点完成转场验收。

    为什么必须双锚点：标题「升级奖励」排他（全库负样本最高 0.4675），
    而「点击关闭」这四个字是游戏里通用的一条灰字 —— 全库实测最像的到 **0.9852**
    （`reward_popup.png` 一类领奖弹窗），单锚点会在它们上面乱点。
    """
    reader = _PopupRegionReader(screen, content_render)
    if shared_only or overseas_text_enabled():
        title = reader.confirm(title_template, _ARENA_RANK_REWARD_TITLE_REGION, "升级奖励")
        if title is None:
            return None
        close = reader.confirm(close_template, _ARENA_RANK_REWARD_CLOSE_REGION, "点击关闭")
        if close is None:
            raise SharedNoticeCloseUnconfirmed("「升级奖励」弹窗的关闭标签无法确认，已停止输入")
        return Match(close.center, min(title.score, close.score))
    title = reader.template(title_template, _ARENA_RANK_REWARD_THRESHOLD, _ARENA_RANK_REWARD_TITLE_REGION)
    if title is None:
        return None
    close = reader.template(close_template, _ARENA_RANK_REWARD_THRESHOLD, _ARENA_RANK_REWARD_CLOSE_REGION)
    if close is None:
        return None
    return Match(close.center, min(title.score, close.score))


def find_knights_growth_rank_close(
    screen: np.ndarray,
    title_template: np.ndarray,
    close_template: np.ndarray,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """认「骑士团成长Rank提升」弹窗，命中就返回底部「点击关闭」那行字的中心。

    与「段位升级奖励」同一条分工：标题排他（全库次高 0.3210）、关闭点给位置。
    """
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(title_template, _KNIGHTS_GROWTH_THRESHOLD, _KNIGHTS_GROWTH_TITLE_REGION)
    if title is None:
        return None
    close = reader.locate(close_template, _KNIGHTS_GROWTH_THRESHOLD, _KNIGHTS_GROWTH_CLOSE_REGION)
    if close is None:
        return None
    return Match(close.center, min(title.score, close.score))


def find_battle_record_close(
    screen: np.ndarray,
    title_template: np.ndarray,
    close_template: np.ndarray,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """认「战斗记录」弹窗，命中就返回底部「点击关闭」那行字的中心。

    防守战报可覆盖并压暗对手列表；标定中 `list_ready` 为 0.7230，竞技场标题仍为 0.9981。

    为什么必须双锚点：标题「战斗记录」排他（真帧 1.0000 / 其余横屏帧最高 0.2388），
    而「点击关闭」是通用灰字（同一行控件在全库最像的到 0.9852），单锚点会乱点。
    """
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(title_template, _BATTLE_RECORD_THRESHOLD, _BATTLE_RECORD_TITLE_REGION)
    if title is None:
        return None
    close = reader.locate(close_template, _BATTLE_RECORD_THRESHOLD, _BATTLE_RECORD_CLOSE_REGION)
    if close is None:
        return None
    return Match(close.center, min(title.score, close.score))


def find_weekly_rank_start_close(
    screen: np.ndarray,
    title_template: np.ndarray,
    close_template: np.ndarray,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """认「新的每周排名开始！」弹窗，命中就返回底部「点击关闭」的中心。

    双锚点：标题排他，关闭点给位置。ROI 与「战斗记录」/「段位奖励」都不同 ——
    这一层的标题更高、关闭按钮更低，照抄别层会两边都切掉。
    """
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(title_template, _WEEKLY_RANK_START_THRESHOLD, _WEEKLY_RANK_START_TITLE_REGION)
    if title is None:
        return None
    close = reader.locate(close_template, _WEEKLY_RANK_START_THRESHOLD, _WEEKLY_RANK_START_CLOSE_REGION)
    if close is None:
        return None
    return Match(close.center, min(title.score, close.score))


def _weekly_rank_patch(
    screen: np.ndarray, region: tuple[int, int, int, int], content_render: np.ndarray | None,
) -> np.ndarray:
    if content_render is None:
        return frame_geometry.crop_at_legacy_region(screen, region)
    roi = frame_geometry.render_roi_for_legacy_region(content_render, region)
    if roi is None:
        raise ValueError("weekly rank search region is outside game content")
    return roi.pixels


def _weekly_rank_select_confirm_lit(
    screen: np.ndarray, *, content_render: np.ndarray | None = None,
) -> bool:
    """「领取选择的奖励」按钮文字是否已经变白（等价于「已经选中了某个奖励」）。

    只看这一小块文字区域的白像素占比。未选中时文字是灰的：标定帧实测 p99 亮度只有 153、白像素占比 0.0000；选中后文字转白，占比会成片出现。
    """
    x, y, w, h = _WEEKLY_RANK_SELECT_CONFIRM_TEXT_REGION
    scale_x = 1.0 if content_render is not None else screen.shape[1] / _REFERENCE_SIZE[0]
    scale_y = 1.0 if content_render is not None else screen.shape[0] / _REFERENCE_SIZE[1]
    if abs(scale_x - scale_y) > 0.02:
        raise RuntimeError("画面宽高比与模板基准不一致")
    x, y = round(x * scale_x), round(y * scale_y)
    w, h = round(w * scale_x), round(h * scale_y)
    patch = _weekly_rank_patch(screen, (x, y, w, h), content_render).astype(np.int16)
    luma = patch.mean(axis=2)
    spread = patch.max(axis=2) - patch.min(axis=2)
    lit = (luma > _WEEKLY_RANK_SELECT_LUMA) & (spread < _WEEKLY_RANK_SELECT_SPREAD)
    return float(lit.mean()) > _WEEKLY_RANK_SELECT_CONFIRM_LIT_RATIO


def _find_weekly_rank_choice_title(
    screen: np.ndarray, *, content_render: np.ndarray | None = None,
) -> Match | None:
    if content_render is None:
        return find_exact_text(screen, (710, 265, 540, 105), "每周排名选择奖励", _REFERENCE_SIZE)
    return _PopupRegionReader(screen, content_render).exact((710, 265, 540, 105), "每周排名选择奖励")


def _weekly_rank_reward_selected(
    screen: np.ndarray, *, mystic: bool, content_render: np.ndarray | None = None,
) -> bool:
    # The selected reward has a long gold border above the card.
    sx = 1.0 if content_render is not None else screen.shape[1] / _REFERENCE_SIZE[0]
    sy = 1.0 if content_render is not None else screen.shape[0] / _REFERENCE_SIZE[1]
    left = 965 if mystic else 715
    x, x_end = round(left * sx), round((left + 230) * sx)
    y, y_end = round(515 * sy), round(560 * sy)
    strip = _weekly_rank_patch(screen, (x, y, x_end - x, y_end - y), content_render)
    if not strip.size:
        return False
    hsv = cv2.cvtColor(strip, cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(hsv, (16, 15, 160), (44, 182, 255))
    return bool((gold > 0).mean(axis=1).max() > 0.7)


def _read_weekly_rank_select_title(
    screen: np.ndarray,
    title_template: np.ndarray,
    *,
    content_render: np.ndarray | None = None,
) -> tuple[Match | None, bool]:
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(title_template, _WEEKLY_RANK_SELECT_THRESHOLD, _WEEKLY_RANK_SELECT_TITLE_REGION)
    if title is not None:
        return title, False
    if content_render is None:
        return _find_weekly_rank_choice_title(screen), True
    return reader.exact((710, 265, 540, 105), "每周排名选择奖励"), True


def find_weekly_rank_select_action(
    screen: np.ndarray,
    templates: WeeklyRankSelectTemplates,
    *,
    reward: str = "diamond",
    content_render: np.ndarray | None = None,
) -> tuple[Match, str] | None:
    """认「每周排名选择奖励」弹窗，返回**这一次该点哪里**和动作名。

    这层弹窗要两次点击才能过：先选钻石，再点领取。守卫每轮都会重新判画面，
    所以这里靠「领取按钮亮没亮」决定这一步点哪，不需要跨帧记忆，也不写死坐标：

    - 按钮文字还灰 ⇒ 返回天空石卡片中心，动作 ``select-weekly-rank-diamond``；
    - 按钮文字已白 ⇒ 返回领取按钮中心，动作 ``claim-weekly-rank-select``。
    """
    # Even with an original frame, Match centers remain in route reference coordinates.
    reader = _PopupRegionReader(screen, content_render)
    title, updated = _read_weekly_rank_select_title(screen, templates.title, content_render=content_render)
    if title is None:
        return None
    confirm = reader.template(
        templates.confirm, _WEEKLY_RANK_SELECT_THRESHOLD, _WEEKLY_RANK_SELECT_CONFIRM_REGION,
    )
    if confirm is None and updated:
        confirm = reader.confirm(templates.confirm, (700, 790, 620, 130), "领取选择的奖励")
    if confirm is None:
        return None
    wish_mystic = reward == "mystic"
    # 领取须确认目标卡已选中、另一张未选中；白字按钮不等于选择证据。
    selected_wish = _weekly_rank_reward_selected(screen, mystic=wish_mystic, content_render=content_render)
    selected_other = _weekly_rank_reward_selected(screen, mystic=not wish_mystic, content_render=content_render)
    if (
        _weekly_rank_select_confirm_lit(screen, content_render=content_render)
        and selected_wish
        and not selected_other
    ):
        return Match(confirm.center, min(title.score, confirm.score)), "claim-weekly-rank-select"
    # 默认天空石，可配置神秘书签；未识别目标卡时返回 None，不替换奖励。
    card_template = templates.mystic if wish_mystic else templates.sky_stone
    card = reader.template(card_template, _WEEKLY_RANK_SELECT_THRESHOLD, _WEEKLY_RANK_SELECT_CARD_REGION)
    if card is None and updated:
        region = (995, 535, 175, 200) if wish_mystic else (735, 535, 205, 200)
        card = reader.template(card_template, _WEEKLY_RANK_SELECT_THRESHOLD, region, mode=MATCH_MODE_SMOOTH)
    if card is None:
        return None
    action = (
        "select-weekly-rank-mystic" if wish_mystic else "select-weekly-rank-diamond"
    )
    return Match(card.center, min(title.score, card.score)), action


def find_web_network_error_close(
    screen: np.ndarray,
    templates: WebNetworkErrorTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """认网页的「网络错误」长条，命中就返回**网页容器右上角那颗 X** 当点击点。

    ## 为什么点击点不是「屏幕中央」（与断线弹窗的关键区别）

    断线弹窗是**模态**的：点画面任何位置都会触发重试，所以那边命中就点中央。
    网络错误长条没有按钮；网页容器的关闭位置必须单独识别。

    ⇒ 唯一能消掉它的就是右上角那颗圆钮 X。它同时**会关掉整个网页**，
    于是导航会重新点一次「前往活动页」把网页再打开一遍 —— 这正是我们要的重试。

    ## 为什么两个锚点都要，而不是只用长条 + 一个钉死的坐标

    长条出现的位置固定（实测两张真机帧逐像素相同，都在 ``(624,550,672,84)``），
    但「X 在哪」这件事**应当由画面说了算**：网页面板将来挪一寸，钉死的坐标就点到别处去，
    而长条仍旧会命中。所以第二个锚点是**定位**用的，不是多余的配对。

    两个锚点职责独立：
    长条是**判据**（认事），X 是**定位**（认点），X 换皮肤只会让定位失败（返回 None，
    保守不动手），不会让判据失真。
    """
    reader = _PopupRegionReader(screen, content_render)
    message = reader.template(templates.message, _WEB_NETWORK_THRESHOLD, _WEB_NETWORK_MESSAGE_REGION)
    if message is None:
        return None
    close_region = (
        _WEB_ERROR_CLOSE_REGION
        if content_render is None
        else _WEB_ERROR_CLOSE_CONTENT_REGION
    )
    close = reader.template(templates.close, _WEB_ERROR_CLOSE_THRESHOLD, close_region)
    if close is None:
        # 长条在、X 却定位不到 ⇒ **不动手**（返回 None 让上层照旧失败并留诊断），
        # 而不是退回一个猜的坐标：这一点旁边就是屏幕右边缘，点偏了没有第二次机会。
        return None
    return Match(close.center, min(message.score, close.score))


def find_pet_gift_badge(
    screen: np.ndarray,
    badge_template: np.ndarray,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """认「宠物小屋礼物角标」，返回点击点（角标中心）。

    与上面几个弹窗不同，这是**单锚点**：那个角标没有「标题 + 关闭点」，
    整个角标本身就是要点掉的目标（理由与实测余量见
    ``_PET_GIFT_BADGE_REGION`` 上方的注释）。
    点它一下 → 礼物领取、角标消失；不点则一直挂着，每天回家都会看见。
    """
    return _PopupRegionReader(screen, content_render).template(
        badge_template, _PET_GIFT_THRESHOLD, _PET_GIFT_BADGE_REGION,
    )


# 全局弹窗守卫认得出的**弹窗种类全集**（`_find_popup` 返回的第二项）。
# 路线契约的「覆盖层」只许引用这里的类别，不按模板文件名反推 —— 模板会改名，
# 类别不会。守卫新增一种弹窗时必须同时把它加进本集合（测试会比对源码里的返回值）。
POPUP_KINDS: frozenset[str] = frozenset(
    {
        "network",
        "equipment_bag_full",
        "web_network_error",
        "uncontrollable",
        "tutorial_unlock",
        "tutorial_skip",
        "date_change",
        "battle_start_confirm",
        "login_reward",
        "intimacy",
        "friendship_points",
        "friend_request",
        "side_story_notice",
        "reward_notice",
        "gift_claim",
        "account_rank_up",
        "account_level_up",
        "smith_upgrade",
        "knights_signin",
        "gift_support",
        "knights_weekly_reward",
        "worldboss_support_reward",
        "arena_rank_reward",
        "battle_record",
        "weekly_rank_start",
        "weekly_rank_select",
        "knights_growth_rank",
        "pet_gift",
    }
)


@dataclass(frozen=True)
class OriginalPopupEvidence:
    """Read-only classification, deliberately without a click point or clear state."""

    status: Literal["confirmed", "unsafe", "not_covered"]
    name: str | None = None
    reason: str | None = None


class Epic7GlobalPopupGuard:
    """Consume known system popups before business state machines see them."""

    def __init__(
        self,
        templates: NetworkReconnectTemplates,
        *,
        intimacy_templates: IntimacyLevelUpTemplates | None = None,
        friendship_templates: FriendshipPointsTemplates | None = None,
        friend_request_templates: FriendRequestTemplates | None = None,
        side_story_notice_templates: SideStoryNoticeTemplates | None = None,
        reward_notice_templates: RewardNoticeTemplates | None = None,
        gift_claim_templates: GiftClaimTemplates | None = None,
        account_rank_up_templates: AccountRankUpTemplates | None = None,
        # 账号升等与整屏 Rank 提升分别识别。
        account_level_up_templates: AccountLevelUpTemplates | None = None,
        smith_upgrade_templates: SmithUpgradeTemplates | None = None,
        knights_signin_templates: KnightsSigninTemplates | None = None,
        gift_support_templates: GiftSupportTemplates | None = None,
        knights_weekly_reward_templates: KnightsWeeklyRewardTemplates | None = None,
        worldboss_support_reward_templates: WorldBossSupportRewardTemplates
        | None = None,
        arena_rank_reward_templates: ArenaRankRewardTemplates | None = None,
        battle_record_templates: BattleRecordTemplates | None = None,
        weekly_rank_start_templates: WeeklyRankStartTemplates | None = None,
        weekly_rank_select_templates: WeeklyRankSelectTemplates | None = None,
        # 「每周排名选择奖励」二选一里要哪一张：``diamond``（默认）/ ``mystic``。
        weekly_reward: str = "diamond",
        knights_growth_rank_templates: KnightsGrowthRankTemplates | None = None,
        pet_gift_templates: PetGiftTemplates | None = None,
        web_network_error_templates: WebNetworkErrorTemplates | None = None,
        # 日期变更与登录奖励分别使用对应判据。
        date_change_templates: DateChangeTemplates | None = None,
        # 开战确认由共享守卫处理，须有当前动作授权。
        battle_start_confirm_templates: BattleStartConfirmTemplates | None = None,
        knights_activity_templates: KnightsActivityTemplates | None = None,
        uncontrollable_templates: UncontrollableTemplates | None = None,
        tutorial_unlock_templates: TutorialUnlockTemplates | None = None,
        # 新手大厅跳过教学控件。
        tutorial_skip_templates: TutorialSkipTemplates | None = None,
        login_reward_templates: LoginRewardTemplates | None = None,
        # 装备背包满取消弹窗后仍须传递资源限制结果。
        equipment_bag_full_templates: "EquipmentBagFullTemplates | None" = None,
        sleep: Callable[[float], None] = default_sleep,
        now: Callable[[], float] = monotonic,
        poll_seconds: float = 1.0,
        retry_interval_seconds: float = 3.0,
        failure_seconds: float = 15.0,
    ) -> None:
        self.templates = templates
        self.intimacy_templates = intimacy_templates
        self.friendship_templates = friendship_templates
        self.friend_request_templates = friend_request_templates
        self.side_story_notice_templates = side_story_notice_templates
        self.reward_notice_templates = reward_notice_templates
        self.gift_claim_templates = gift_claim_templates
        self.account_rank_up_templates = account_rank_up_templates
        self.account_level_up_templates = account_level_up_templates
        self.smith_upgrade_templates = smith_upgrade_templates
        self.knights_signin_templates = knights_signin_templates
        self.gift_support_templates = gift_support_templates
        self.knights_weekly_reward_templates = knights_weekly_reward_templates
        self.worldboss_support_reward_templates = worldboss_support_reward_templates
        self.arena_rank_reward_templates = arena_rank_reward_templates
        self.battle_record_templates = battle_record_templates
        self.weekly_rank_start_templates = weekly_rank_start_templates
        self.weekly_rank_select_templates = weekly_rank_select_templates
        # 只认两个值：``mystic`` 才换卡，其余（含手改坏的存档值）一律回落到钻石。
        self.weekly_reward = "mystic" if weekly_reward == "mystic" else "diamond"
        self.knights_growth_rank_templates = knights_growth_rank_templates
        self.pet_gift_templates = pet_gift_templates
        self.web_network_error_templates = web_network_error_templates
        self.date_change_templates = date_change_templates
        self.battle_start_confirm_templates = battle_start_confirm_templates
        self.knights_activity_templates = knights_activity_templates
        self.uncontrollable_templates = uncontrollable_templates
        self.tutorial_unlock_templates = tutorial_unlock_templates
        self.tutorial_skip_templates = tutorial_skip_templates
        self.login_reward_templates = login_reward_templates
        self.equipment_bag_full_templates = equipment_bag_full_templates
        self.sleep = sleep
        self.now = now
        self.poll_seconds = poll_seconds
        self.retry_interval_seconds = retry_interval_seconds
        self.failure_seconds = failure_seconds

    def _inspect_original_tutorial_skip(self, render: np.ndarray) -> bool:
        templates = self.tutorial_skip_templates
        if templates is None:
            return False
        title, close = _read_tutorial_skip_controls(render, templates, content_render=render)
        if title is not None and close is None:
            raise SharedNoticeCloseUnconfirmed("「跳过教学」的关闭标签无法确认")
        return title is not None

    def inspect_original(self, render: np.ndarray) -> OriginalPopupEvidence:
        """Read covered foreground guards without authorizing or attempting input.

        This is an observation candidate, not an equivalent to the full guard:
        a miss cannot rule out remaining global or route-owned overlays.
        """
        try:
            frame_geometry.require_render_frame(render)
        except ValueError:
            return OriginalPopupEvidence("not_covered", reason="invalid-original-frame")
        if self.templates.retry_button is not None:
            # Retain the original order and rules if a custom whole-frame
            # retry template is configured; never skip that competing guard.
            return OriginalPopupEvidence("not_covered", "network", "whole-frame-retry-template")

        kwargs = {"content_render": render}
        paired = (
            ("knights_signin", find_knights_signin_close, self.knights_signin_templates),
            ("gift_support", find_gift_support_close, self.gift_support_templates),
            ("knights_weekly_reward", find_knights_weekly_reward_close, self.knights_weekly_reward_templates),
            ("worldboss_support_reward", find_worldboss_support_reward_close, self.worldboss_support_reward_templates),
        )
        options = (
            ("network", lambda: find_network_retry(render, self.templates, **kwargs)),
            ("equipment_bag_full", lambda: self.equipment_bag_full_templates is not None
             and find_equipment_bag_full_close(render, self.equipment_bag_full_templates, **kwargs)),
            ("web_network_error", lambda: self.web_network_error_templates is not None
             and find_web_network_error_close(render, self.web_network_error_templates, **kwargs)),
            ("tutorial_skip", lambda: self._inspect_original_tutorial_skip(render)),
            ("battle_start_confirm", lambda: self.battle_start_confirm_templates is not None
             and find_battle_start_confirm(render, self.battle_start_confirm_templates, **kwargs)),
            ("date_change", lambda: self.date_change_templates is not None
             and find_date_change_close(render, self.date_change_templates, **kwargs)),
            ("login_reward", lambda: self.login_reward_templates is not None
             and find_login_reward_close(render, self.login_reward_templates, **kwargs)),
            ("intimacy", lambda: self.intimacy_templates is not None
             and find_intimacy_level_up_dismiss(render, self.intimacy_templates, **kwargs)),
        )
        for name, read in options:
            try:
                if read():
                    return OriginalPopupEvidence("confirmed", name)
            except SharedNoticeCloseUnconfirmed:
                return OriginalPopupEvidence("unsafe", name, "close-not-confirmed")
        # The friend request must not hide a higher-priority friendship notice.
        friendship = self.friendship_templates
        if friendship is not None and find_friendship_points_popup_close(
            render, friendship.title, friendship.close, **kwargs,
        ):
            return OriginalPopupEvidence("confirmed", "friendship_points")
        request = self.friend_request_templates
        if request is not None:
            title, cancel = _read_friend_request(
                render, request.title, request.cancel, content_render=render,
            )
            if title is not None:
                if cancel is None:
                    return OriginalPopupEvidence("unsafe", "friend_request", "close-not-confirmed")
                return OriginalPopupEvidence("confirmed", "friend_request")
        notices = (
            ("side_story_notice", find_side_story_notice_close, self.side_story_notice_templates),
            ("reward_notice", find_reward_notice_close, self.reward_notice_templates),
            ("gift_claim", find_gift_claim_close, self.gift_claim_templates),
        )
        for name, read, templates in notices:
            if templates is not None:
                try:
                    if read(render, templates, **kwargs):
                        return OriginalPopupEvidence("confirmed", name)
                except SharedNoticeCloseUnconfirmed:
                    return OriginalPopupEvidence("unsafe", name, "close-not-confirmed")
        smith_upgrade = self.smith_upgrade_templates
        if smith_upgrade is not None and find_smith_upgrade_close(render, smith_upgrade, **kwargs):
            return OriginalPopupEvidence("confirmed", "smith_upgrade")
        for name, read, templates in paired:
            if templates is not None and read(render, templates.title, templates.close, **kwargs):
                return OriginalPopupEvidence("confirmed", name)
        account_rank = self.account_rank_up_templates
        if account_rank is not None:
            title, close = _read_account_rank_up(render, account_rank, content_render=render)
            if title:
                if close is None:
                    return OriginalPopupEvidence("unsafe", "account_rank_up", "close-not-confirmed")
                return OriginalPopupEvidence("confirmed", "account_rank_up")
        account_level = self.account_level_up_templates
        if account_level is not None:
            title, close = _read_account_level_up(render, account_level, content_render=render)
            if title:
                if close is None:
                    return OriginalPopupEvidence("unsafe", "account_level_up", "close-not-confirmed")
                return OriginalPopupEvidence("confirmed", "account_level_up")
        rank = self.arena_rank_reward_templates
        if rank is not None:
            try:
                if find_arena_rank_reward_close(
                    render, rank.title, rank.close, shared_only=rank.shared_only, **kwargs,
                ):
                    return OriginalPopupEvidence("confirmed", "arena_rank_reward")
            except SharedNoticeCloseUnconfirmed:
                return OriginalPopupEvidence("unsafe", "arena_rank_reward", "close-not-confirmed")
        for name, read, templates in (
            ("battle_record", find_battle_record_close, self.battle_record_templates),
            ("weekly_rank_start", find_weekly_rank_start_close, self.weekly_rank_start_templates),
            ("knights_growth_rank", find_knights_growth_rank_close, self.knights_growth_rank_templates),
        ):
            if templates is not None and read(render, templates.title, templates.close, **kwargs):
                return OriginalPopupEvidence("confirmed", name)
        select = self.weekly_rank_select_templates
        if select is not None:
            title, _ = _read_weekly_rank_select_title(render, select.title, content_render=render)
            if title is not None:
                return OriginalPopupEvidence("unsafe", "weekly_rank_select", "reward-choice-unchecked")
        gift = self.pet_gift_templates
        if gift is not None and find_pet_gift_badge(render, gift.badge, **kwargs):
            return OriginalPopupEvidence("confirmed", "pet_gift")
        generic = self.worldboss_support_reward_templates
        if generic is not None and _locate_text(
            render, generic.close, _GENERIC_CLOSE_THRESHOLD, reference_size=frame_geometry.RENDER_SIZE,
        ) is not None:
            # The untyped label can veto entry, but it neither identifies an
            # actionable popup nor supplies the legacy arrow offset.
            return OriginalPopupEvidence("unsafe", "unknown_popup", "untyped-close-label")
        return OriginalPopupEvidence("not_covered", reason="unverified-foreground")

    def navigation_is_blocked(self, screen: np.ndarray) -> bool:
        """Run the complete configured popup veto on original pixels without dismissing."""
        try:
            frame_geometry.require_render_frame(screen)
            match, *_ = self._find_popup(
                screen, allow_battle_start=True, content_render=screen,
            )
        except (ValueError, SharedNoticeCloseUnconfirmed):
            return True
        templates = self.worldboss_support_reward_templates
        # Read-only foreground veto remains conservative even if the arrow
        # offset itself would leave the usable game region.
        return match is not None or (
            templates is not None and _locate_text(
                screen, templates.close, _GENERIC_CLOSE_THRESHOLD, reference_size=frame_geometry.RENDER_SIZE,
            ) is not None
        )

    def _find_light_popup(
        self, screen: np.ndarray, *, content_render: np.ndarray | None = None,
    ) -> tuple[Match | None, str | None, str | None, str | None, str | None]:
        """秘密商店专用快速检查：网络重连、网页网络错误、日期变更、登录奖励。

        由商店 Runner 显式启用；首次完整检查和离店公共守卫由运行作用域控制。
        这四类之外的通知不在此分支检查，不能把它当成其他路线的完整守卫。
        """
        if content_render is not None:
            require_reference_window_source(screen, content_render)
        options = {} if content_render is None else {"content_render": content_render}
        native_only = content_render is not None and screen.shape[:2] == content_render.shape[:2]
        if self.templates.retry_button is not None:
            if native_only:
                raise ValueError("custom network retry requires legacy full-frame evidence")
            match = find_network_retry(screen, self.templates)
        else:
            match = find_network_retry(screen, self.templates, **options)
        if match is not None:
            return (
                match,
                "network",
                "retry-network",
                "network_retry_failed",
                f"网络异常提示重试操作{_MAX_POPUP_CLICKS}次后仍未消失",
            )
        if self.web_network_error_templates is not None:
            match = find_web_network_error_close(
                screen, self.web_network_error_templates, **options,
            )
            if match is not None:
                return (
                    match,
                    "web_network_error",
                    "dismiss-web-network-error",
                    "web_network_error_failed",
                    f"网页「网络错误」右上角的 X 点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.date_change_templates is not None:
            with capture_part("date_change"):
                match = find_date_change_close(screen, self.date_change_templates, prefer_white_mask=True, **options)
            if match is not None:
                return (
                    match,
                    "date_change",
                    "dismiss-date-change",
                    "date_change_failed",
                    f"「日期变更」弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.login_reward_templates is not None:
            with capture_part("login_reward"):
                match = find_login_reward_close(screen, self.login_reward_templates, prefer_white_mask=True, **options)
            if match is not None:
                return (
                    match,
                    "login_reward",
                    "dismiss-login-reward",
                    "login_reward_failed",
                    f"「获得登录奖励」弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        return None, None, None, None, None

    def _find_popup(
        self,
        screen: np.ndarray,
        *,
        allow_battle_start: bool = True,
        content_render: np.ndarray | None = None,
        light: bool = False,
    ) -> tuple[Match | None, str | None, str | None, str | None, str | None]:
        """按优先级返回首个命中的弹窗（匹配点, 标识, 动作, 诊断标签, 失败文案）。

        ``allow_battle_start`` 只控一件事：「战斗开始」确认要不要参与。这颗弹窗的
        「不再显示」**点下去就是提交开战**，所以只有本轮已发出开战动作、正在等这
        一局的路线才拿得到它（见 ``Runtime.note_battle_entry_committed``）。

        ``content_render`` opts into matching bounded controls from original pixels.
        Returned Match points stay in the route reference coordinates.

        ``light`` 仅用于秘密商店作用域，限制为该路线登记的四类通知；
        默认 False 保持公共完整检查。
        """
        if light:
            return self._find_light_popup(screen, content_render=content_render)
        if content_render is not None:
            require_reference_window_source(screen, content_render)
        options = {} if content_render is None else {"content_render": content_render}
        native_only = content_render is not None and screen.shape[:2] == content_render.shape[:2]
        # Custom full-image retry evidence preserves its whole-canvas competition.
        # The first argument is still the compatible frame when one is available.
        if self.templates.retry_button is not None:
            if native_only:
                raise ValueError("custom network retry requires legacy full-frame evidence")
            match = find_network_retry(screen, self.templates)
        else:
            match = find_network_retry(screen, self.templates, **options)
        if match is not None:
            return (
                match,
                "network",
                "retry-network",
                "network_retry_failed",
                f"网络异常提示重试操作{_MAX_POPUP_CLICKS}次后仍未消失",
            )
        if self.equipment_bag_full_templates is not None:
            match = find_equipment_bag_full_close(
                screen, self.equipment_bag_full_templates,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "equipment_bag_full",
                    "dismiss-equipment-bag-full",
                    "equipment_bag_full_failed",
                    f"「装备背包已满」点关闭按钮{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.web_network_error_templates is not None:
            match = find_web_network_error_close(
                screen, self.web_network_error_templates,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "web_network_error",
                    "dismiss-web-network-error",
                    "web_network_error_failed",
                    f"网页「网络错误」右上角的 X 点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        # 日期变更优先于登录奖励；居中模态剧情窗也由共享守卫处理。
        if self.uncontrollable_templates is not None:
            match = find_uncontrollable_close(screen, self.uncontrollable_templates, **options)
            if match is not None:
                return (
                    match,
                    "uncontrollable",
                    "dismiss-uncontrollable",
                    "uncontrollable_failed",
                    f"「无法控制」弹窗底部「点击关闭」点了{_MAX_POPUP_CLICKS}次仍未关掉",
                )
        # 解锁教学遮罩可能覆盖准备战斗及返回输入；360张反例最高0.4323。
        if self.tutorial_unlock_templates is not None:
            match = find_tutorial_unlock_skip(screen, self.tutorial_unlock_templates, **options)
            if match is not None:
                return (
                    match,
                    "tutorial_unlock",
                    "dismiss-tutorial-unlock",
                    "tutorial_unlock_failed",
                    f"「轻触后解锁」教学遮罩点了{_MAX_POPUP_CLICKS}次仍未消失",
                )
        # 跳过教学控件覆盖快捷菜单位置，须先关闭再进入菜单。
        if self.tutorial_skip_templates is not None:
            point = find_tutorial_skip_point(screen, self.tutorial_skip_templates, **options)
            if point is not None:
                return (
                    point,
                    "tutorial_skip",
                    "dismiss-tutorial-skip",
                    "tutorial_skip_failed",
                    f"「跳过教学」按钮点了{_MAX_POPUP_CLICKS}次仍未消失",
                )
        # ⚠️「骑士团活动」页**不能**放在这里：骑士团捐赠路线正常流程就会切到
        # 「每周任务」标签（实测 22:33:42 `open-weekly-tab` 之后就在那一页），
        # 守卫每帧都点在 capture 层跑 ⇒ 一进那页就被踢出去，路线直接失败。
        # 它只在「回首页」这个场景需要 —— 见 `home_return.find_knights_activity_close`。
        if allow_battle_start and self.battle_start_confirm_templates is not None:
            match = find_battle_start_confirm(
                screen, self.battle_start_confirm_templates,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "battle_start_confirm",
                    "dismiss-battle-start-confirm",
                    "battle_start_confirm_failed",
                    f"「战斗开始」确认弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.date_change_templates is not None:
            with capture_part("date_change"):
                match = find_date_change_close(screen, self.date_change_templates, **options)
            if match is not None:
                return (
                    match,
                    "date_change",
                    "dismiss-date-change",
                    "date_change_failed",
                    f"「日期变更」弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.login_reward_templates is not None:
            with capture_part("login_reward"):
                match = find_login_reward_close(screen, self.login_reward_templates, **options)
            if match is not None:
                return (
                    match,
                    "login_reward",
                    "dismiss-login-reward",
                    "login_reward_failed",
                    f"「获得登录奖励」弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.intimacy_templates is not None:
            match = find_intimacy_level_up_dismiss(screen, self.intimacy_templates, **options)
            if match is not None:
                return (
                    match,
                    "intimacy",
                    "dismiss-intimacy-level-up",
                    "intimacy_level_up_failed",
                    f"亲密度提升弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.friendship_templates is not None:
            match = find_friendship_points_popup_close(
                screen,
                self.friendship_templates.title,
                self.friendship_templates.close,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "friendship_points",
                    "close-friendship-points-popup",
                    "friendship_points_failed",
                    f"友情点数弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.friend_request_templates is not None:
            match = find_friend_request_cancel(
                screen,
                self.friend_request_templates.title,
                self.friend_request_templates.cancel,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "friend_request",
                    "cancel-friend-request",
                    "friend_request_failed",
                    f"好友申请弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.side_story_notice_templates is not None:
            match = find_side_story_notice_close(
                screen, self.side_story_notice_templates,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "side_story_notice",
                    "dismiss-side-story-notice",
                    "side_story_notice_failed",
                    f"支线故事通知点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.reward_notice_templates is not None:
            match = find_reward_notice_close(screen, self.reward_notice_templates, **options)
            if match is not None:
                return (
                    match,
                    "reward_notice",
                    "dismiss-reward-notice",
                    "reward_notice_failed",
                    f"获得奖励通知点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if (
            self.gift_claim_templates is not None
            and (
                self.gift_claim_templates.title is not None
                or self.gift_support_templates is None
                or find_gift_support_close(
                    screen, self.gift_support_templates.title, self.gift_support_templates.close,
                    **options,
                ) is None
            )
        ):
            match = find_gift_claim_close(screen, self.gift_claim_templates, **options)
            if match is not None:
                return (
                    match,
                    "gift_claim",
                    "dismiss-gift-claim",
                    "gift_claim_failed",
                    f"领取支援物品弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.account_rank_up_templates is not None:
            match = find_account_rank_up_close(screen, self.account_rank_up_templates, **options)
            if match is not None:
                return (
                    match,
                    "account_rank_up",
                    "dismiss-account-rank-up",
                    "account_rank_up_failed",
                    f"账号Rank提升弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.account_level_up_templates is not None:
            match = find_account_level_up_close(screen, self.account_level_up_templates, **options)
            if match is not None:
                return (
                    match,
                    "account_level_up",
                    "dismiss-account-level-up",
                    "account_level_up_failed",
                    f"账号升等弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.smith_upgrade_templates is not None:
            match = find_smith_upgrade_close(screen, self.smith_upgrade_templates, **options)
            if match is not None:
                return (
                    match,
                    "smith_upgrade",
                    "dismiss-smith-upgrade",
                    "smith_upgrade_failed",
                    f"铁匠铺升级弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.knights_signin_templates is not None:
            match = find_knights_signin_close(
                screen,
                self.knights_signin_templates.title,
                self.knights_signin_templates.close,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "knights_signin",
                    "close-knights-signin",
                    "knights_signin_failed",
                    f"骑士团签到弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.gift_support_templates is not None:
            match = find_gift_support_close(
                screen,
                self.gift_support_templates.title,
                self.gift_support_templates.close,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "gift_support",
                    "close-gift-support",
                    "gift_support_failed",
                    f"领取支援物品弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.knights_weekly_reward_templates is not None:
            match = find_knights_weekly_reward_close(
                screen,
                self.knights_weekly_reward_templates.title,
                self.knights_weekly_reward_templates.close,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "knights_weekly_reward",
                    "close-knights-weekly-reward",
                    "knights_weekly_reward_failed",
                    f"骑士团周结算奖励弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.worldboss_support_reward_templates is not None:
            match = find_worldboss_support_reward_close(
                screen,
                self.worldboss_support_reward_templates.title,
                self.worldboss_support_reward_templates.close,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "worldboss_support_reward",
                    "close-worldboss-support-reward",
                    "worldboss_support_reward_failed",
                    f"世界首领辅助队伍奖励弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.arena_rank_reward_templates is not None:
            match = find_arena_rank_reward_close(
                screen,
                self.arena_rank_reward_templates.title,
                self.arena_rank_reward_templates.close,
                shared_only=self.arena_rank_reward_templates.shared_only,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "arena_rank_reward",
                    "close-arena-rank-reward",
                    "arena_rank_reward_failed",
                    f"段位升级奖励弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.battle_record_templates is not None:
            match = find_battle_record_close(
                screen,
                self.battle_record_templates.title,
                self.battle_record_templates.close,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "battle_record",
                    "close-battle-record",
                    "battle_record_failed",
                    f"战斗记录弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.weekly_rank_start_templates is not None:
            match = find_weekly_rank_start_close(
                screen,
                self.weekly_rank_start_templates.title,
                self.weekly_rank_start_templates.close,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "weekly_rank_start",
                    "close-weekly-rank-start",
                    "weekly_rank_start_failed",
                    f"新的每周排名弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.weekly_rank_select_templates is not None:
            with capture_part("weekly_rank"):
                choice = find_weekly_rank_select_action(
                    screen,
                    self.weekly_rank_select_templates,
                    reward=self.weekly_reward,
                    **options,
                )
                if choice is not None:
                    match, action = choice
                    return (
                        match,
                        "weekly_rank_select",
                        action,
                        "weekly_rank_select_failed",
                        f"每周排名选择奖励弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                    )
                if _find_weekly_rank_choice_title(screen, **options) is not None:
                    raise SharedNoticeCloseUnconfirmed("竞技场「每周排名选择奖励」的当前奖励卡或领取按钮无法确认，已停止输入")
        if self.knights_growth_rank_templates is not None:
            match = find_knights_growth_rank_close(
                screen,
                self.knights_growth_rank_templates.title,
                self.knights_growth_rank_templates.close,
                **options,
            )
            if match is not None:
                return (
                    match,
                    "knights_growth_rank",
                    "close-knights-growth-rank",
                    "knights_growth_rank_failed",
                    f"骑士团成长Rank提升弹窗点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        if self.pet_gift_templates is not None:
            match = find_pet_gift_badge(screen, self.pet_gift_templates.badge, **options)
            if match is not None:
                return (
                    match,
                    "pet_gift",
                    "claim-pet-gift",
                    "pet_gift_failed",
                    f"宠物小屋礼物角标点击{_MAX_POPUP_CLICKS}次后仍未消失",
                )
        return None, None, None, None, None

    def find_unknown_close(self, screen: np.ndarray, *, original_pixels: bool) -> tuple[int, int] | None:
        """Read-only generic close capability for confirmed UNKNOWN pages only.

        Original-pixel callers receive a physical game point; legacy canvas
        callers keep the reference point for explicit compatibility replay.
        """
        templates = self.worldboss_support_reward_templates
        if templates is None:
            return None
        if original_pixels:
            match = find_generic_close_content(screen, templates.close)
            return None if match is None else match.center
        match = find_generic_click_close(screen, templates.close)
        if match is None or frame_geometry.to_render_point(match.center) is None:
            return None
        return match.center

    def __call__(
        self, runtime: "Runtime", screen: np.ndarray
    ) -> tuple[np.ndarray, bool]:
        return self._handle(runtime, screen, original_pixels=False)

    def handle_original(self, runtime: "Runtime", render: np.ndarray) -> tuple[np.ndarray, bool]:
        """Explicit original-frame capture guard for routes that use bounded popup evidence.

        Share the dispatch/recapture loop and preserve its reference action points.
        The capture producer must keep the same domain throughout this call.
        """
        return self._handle(runtime, render, original_pixels=True)

    def _handle(
        self, runtime: "Runtime", screen: np.ndarray, *, original_pixels: bool,
    ) -> tuple[np.ndarray, bool]:
        # 1080×1920 竖屏直接放行，
        # 避免宽高比守卫失败。竖屏社区由 community_pages 独立识别。
        # 横屏 WebView 网络错误与竖屏社区网络异常不是同一判据。
        if not original_pixels and screen.shape[1] < screen.shape[0]:
            return screen, False

        stable_frames = 0
        clicks = 0
        last_click_at: float | None = None
        handled = False
        active_popup: str | None = None
        # 提交账本跨抓帧保留，防止弹窗短暂消失又出现时重复提交。
        rank_claim_at: float | None = (
            float(getattr(runtime, "weekly_rank_claim_at", 0.0)) or None
        )
        # 「战斗开始」确认只在已承诺开战的窗口里才允许点（见 _find_popup 的说明）。
        # 默认 False：成就领取、倒计时巡检这类不开打的路线画面上残留着这层确认时，
        # 守卫**不认它、也不点它**（点「不再显示」= 替用户白打一场）。
        window_open = bool(getattr(runtime, "battle_entry_committed", False))
        allow_battle_start = window_open
        if original_pixels and self.templates.retry_button is not None:
            # No unsupported whole-image fallback can silently become a miss.
            raise SceneEvidenceUnconfirmed("原图弹窗尚不支持当前整图关闭判据，未发出输入")
        # 只有秘密商店 Runner 设置轻量标志；首次商店抓帧消耗完整检查标志。
        # 离店、异常或其他路线默认使用原公共完整守卫。
        light = bool(getattr(runtime, "popup_guard_light", False))
        if light and bool(getattr(runtime, "popup_full_check_pending", False)):
            runtime.popup_full_check_pending = False
            light = False
        while True:
            # Bind each retry to its own capture. Historical inputs with real
            # margin pixels cannot use a view that treats those pixels as zeros.
            if original_pixels:
                try:
                    frame_geometry.require_render_frame(screen)
                except ValueError as error:
                    raise SceneEvidenceUnconfirmed("弹窗复核收到非横屏原图，停止后续输入") from error
                content_render = screen
            else:
                content_render = frame_geometry.canonical_render_view(screen)
            match, popup, action, diagnostic_label, failure_message = self._find_popup(
                screen,
                allow_battle_start=allow_battle_start,
                content_render=content_render,
                light=light,
            )
            if match is None:
                if active_popup is not None:
                    retry_recovered(runtime, f"弹窗处理 {active_popup}")
                return screen, handled
            if original_pixels:
                input_point = frame_geometry.to_render_point(match.center)
                if input_point is None:
                    raise SceneEvidenceUnconfirmed("弹窗关闭点落在原图之外，未发出输入")
                input_options: dict[str, bool] = {"content_pixels": True}
            else:
                input_point = match.center
                input_options = {}
            handled = True
            if popup == "equipment_bag_full":
                # 点掉这一层就**立刻收工**：背包满了，点掉也做不出下一件。
                # 只点一次、不进点击预算循环 —— 再点也不会有新结果。
                runtime.click(input_point, action, **input_options)
                runtime.note_blocking_popup("装备背包已满")
                runtime.log(
                    "模式=全局弹窗 弹出=装备背包已满 动作=关掉弹窗后按资源耗尽收工"
                )
                return screen, True
            if popup != active_popup:
                if active_popup is not None:
                    retry_recovered(runtime, f"弹窗处理 {active_popup}")
                active_popup = popup
                stable_frames = 1
                clicks = 0
                last_click_at = None
            else:
                stable_frames += 1
            current = self.now()
            if popup == "weekly_rank_select" and rank_claim_at is not None:
                if current - rank_claim_at >= self.failure_seconds:
                    raise SharedNoticeCloseUnconfirmed("每周排名奖励领取已提交一次，回执未明，已停止输入")
                self.sleep(self.poll_seconds)
                screen = runtime.capture_unguarded()
                continue
            # ⚠️ 「战斗开始」确认点一次就等于**提交开战**：重复点只是把同一道确认再
            # 提交一遍（点完画面还在时，坐标底下已经不是那颗按钮了）。所以它的点击
            # 预算是 1，之后只等画面自己推进；等不到就按 ``failure_seconds`` 失败关闭，
            # 绝不补点。已登记的其余弹窗仍是 4 次预算（模拟器卡顿会吞掉转场期间的输入）。
            click_budget = 1 if popup == "battle_start_confirm" else _MAX_POPUP_CLICKS
            if stable_frames >= 2:
                # 本次开战已经提交过这道确认 ⇒ 画面里再出现同一层也只等，不补点。
                # 提交记录保存在守卫实例上（跨抓帧），不是这里的局部变量。
                already_submitted = (
                    popup == "battle_start_confirm"
                    and bool(getattr(runtime, "battle_confirm_submitted", False))
                )
                if already_submitted:
                    if (
                        self.now()
                        - float(getattr(runtime, "battle_confirm_submitted_at", 0.0))
                        >= self.failure_seconds
                    ):
                        raise RuntimeError(
                            "「战斗开始」确认已提交一次，画面迟迟未推进；"
                            "按不重复提交处理，已停止等待"
                        )
                elif (
                    last_click_at is None
                    or (
                        clicks < click_budget
                        and current - last_click_at >= self.retry_interval_seconds
                    )
                ):
                    freeze_before_retry(runtime, f"弹窗处理 {popup}")
                    runtime.click(input_point, action, **input_options)
                    if action == "claim-weekly-rank-select":
                        rank_claim_at = self.now()
                        runtime.weekly_rank_claim_at = rank_claim_at
                    clicks += 1
                    last_click_at = current
                    if popup == "battle_start_confirm":
                        runtime.battle_confirm_submitted = True
                        runtime.battle_confirm_submitted_at = self.now()
                    # 输入调用返回后记录网络提示处理次数，不据此判断实际网络状态。
                    if popup == "network":
                        note = getattr(runtime, "note_network_popup", None)
                        if callable(note):
                            note()
                elif (
                    clicks >= click_budget
                    and last_click_at is not None
                    and current - last_click_at >= self.failure_seconds
                ):
                    detail = (
                        f"已保存诊断 {runtime.save_diagnostic(diagnostic_label, screen)}"
                        if runtime.diagnostic_dir is not None
                        else "未配置诊断目录"
                    )
                    raise RuntimeError(f"{failure_message}；{detail}")
            self.sleep(self.poll_seconds)
            screen = runtime.capture_unguarded()

# 日期变更及登录奖励：固定标题排他、关闭点用于定位，两者缺一不输入。
# 364张夹具标定标题负例最高0.5517/0.5703，门槛0.82。
# 不使用屏幕中心猜测关闭点，避免点中奖励格子。

# 两页的 ROI 都从 1982x1132 的 PC 真机帧上量：
#   标题「变更日期」208x49 落在 (857,353)；「点击关闭」138x30 落在 (892,755)。
#   标题「获得登录奖励」304x49 落在 (806,227)；「点击关闭」111x24 落在 (924,1081)。
_DATE_CHANGE_TITLE_REGION = (800, 320, 400, 120)
# 「骑士团活动」页：标题在左上角（实测 bbox 103,152 215x42），关闭在底部中间偏右
# （实测 bbox 933,1082 92x21）。两个区域都留了一圈余量。
_KNIGHTS_ACTIVITY_TITLE_REGION = (60, 120, 340, 110)
_KNIGHTS_ACTIVITY_CLOSE_REGION = (820, 1040, 400, 80)
# 「无法控制」剧情弹窗：标题居中（实测 bbox 872,175 约 190x48），关闭在弹窗底部
# —— 与「骑士团活动」那颗「点击关闭」是同一个控件（实测都命中 (933,1082) 92x21）。
_UNCONTROLLABLE_TITLE_REGION = (820, 150, 340, 110)
_UNCONTROLLABLE_CLOSE_REGION = (820, 1040, 400, 80)
# 教学遮罩三锚点标定 bbox：黑框(880,810,260,170)，
# 跳过教学(1605,50,315,100)，高亮图标(1050,975,160,140)。
_TUTORIAL_TITLE_REGION = (850, 780, 620, 230)
_TUTORIAL_SKIP_REGION = (1580, 30, 400, 150)
# 原图按可见交集重定；不再补右侧 60px、顶部 30px 的空白带。
_TUTORIAL_SKIP_CONTENT_REGION = frame_geometry.ContentSearchRegion((1580, 0, 340, 128))
_TUTORIAL_HIGHLIGHT_REGION = (1020, 950, 240, 182)
# 高亮框有呼吸动画：4 张正例 0.7894~1.0000，全库反例最高 0.6148。
# 它**只定位点击点、不参与判据**，所以给 0.70；判据仍是 title 的 0.82。
_TUTORIAL_HIGHLIGHT_THRESHOLD = 0.70
_DATE_CHANGE_CLOSE_REGION = (800, 720, 400, 110)
_LOGIN_REWARD_TITLE_REGION = (760, 190, 480, 120)
_LOGIN_REWARD_CLOSE_REGION = (860, 1040, 280, 90)
# 开战确认标题限定在弹窗中部，排除队伍页右下同名按钮。
_BATTLE_START_CONFIRM_TITLE_REGION = (830, 280, 340, 140)
_BATTLE_START_CONFIRM_CLOSE_REGION = (1090, 780, 400, 150)
# 标题门槛 0.82：与 friendship / side_story_notice 同档；跨页最高 0.5703，余量 0.25。
_GAME_NOTICE_TITLE_THRESHOLD = 0.82
# 关闭点门槛 0.85：它只定位、不判定，正例自匹配 1.0000，留 0.15 抗渲染差异。
_GAME_NOTICE_CLOSE_THRESHOLD = 0.85


def load_date_change_templates(template_dir: Path) -> DateChangeTemplates:
    if getattr(template_dir, "shared_only", False) or overseas_text_enabled():
        return DateChangeTemplates(title=None, close=None, shared_only=True)
    title = template_dir / "date_change_title.png"
    close = template_dir / "date_change_close.png"
    if not (title.exists() and close.exists()):
        return DateChangeTemplates(title=None, close=None)
    return DateChangeTemplates(
        title=load_template(str(title)),
        close=load_template(str(close)),
    )


def load_battle_start_confirm_templates(
    template_dir: Path,
) -> BattleStartConfirmTemplates:
    """「战斗开始」确认弹窗的两块模板；缺一就整段跳过（行为与加它之前一致）。"""
    title = template_dir / "battle_start_confirm_title.png"
    never_again = template_dir / "battle_start_confirm_never_again.png"
    if not (title.exists() and never_again.exists()):
        return BattleStartConfirmTemplates(title=None, never_again=None)
    return BattleStartConfirmTemplates(
        title=load_template(str(title)),
        never_again=load_template(str(never_again)),
    )


def load_login_reward_templates(template_dir: Path) -> LoginRewardTemplates:
    if getattr(template_dir, "shared_only", False) or overseas_text_enabled():
        return LoginRewardTemplates(title=None, close=None, shared_only=True)
    title = template_dir / "login_reward_title.png"
    close = template_dir / "login_reward_close.png"
    if not (title.exists() and close.exists()):
        return LoginRewardTemplates(title=None, close=None)
    return LoginRewardTemplates(
        title=load_template(str(title)),
        close=load_template(str(close)),
    )


def _find_titled_popup_close(
    screen: np.ndarray,
    title_template: np.ndarray,
    close_template: np.ndarray,
    title_region: tuple[int, int, int, int],
    close_region: tuple[int, int, int, int],
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """标题成立且关闭点定位得到 ⇒ 返回关闭点；任一不成立 ⇒ None（不动手）。"""
    reader = _PopupRegionReader(screen, content_render)
    title = reader.locate(title_template, _GAME_NOTICE_TITLE_THRESHOLD, title_region)
    if title is None:
        return None
    close = reader.locate(close_template, _GAME_NOTICE_CLOSE_THRESHOLD, close_region)
    if close is None:
        return None
    return Match(close.center, min(title.score, close.score))


def load_uncontrollable_templates(template_dir: Path) -> UncontrollableTemplates:
    title = template_dir / "uncontrollable_title.png"
    close = template_dir / "uncontrollable_close.png"
    if not (title.exists() and close.exists()):
        return UncontrollableTemplates(title=None, close=None)
    return UncontrollableTemplates(
        title=load_template(str(title)),
        close=load_template(str(close)),
    )


def find_uncontrollable_close(
    screen: np.ndarray,
    templates: UncontrollableTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """「无法控制」弹窗底部「✕ 点击关闭」；标题不成立就不动手。"""
    if templates.title is None or templates.close is None:
        return None
    return _find_titled_popup_close(
        screen,
        templates.title,
        templates.close,
        _UNCONTROLLABLE_TITLE_REGION,
        _UNCONTROLLABLE_CLOSE_REGION,
        content_render=content_render,
    )


def load_tutorial_unlock_templates(template_dir: Path) -> TutorialUnlockTemplates:
    """三张图都在 ``global/pc/``；模拟器口径下一张都找不到 ⇒ 整段跳过。"""
    title = template_dir / "tutorial_unlock_title.png"
    skip = template_dir / "tutorial_skip_button.png"
    highlight = template_dir / "tutorial_highlight_icon.png"
    if not title.exists():
        return TutorialUnlockTemplates(title=None, skip=None, highlight=None)
    confirm = template_dir / "tutorial_skip_confirm.png"
    return TutorialUnlockTemplates(
        title=load_template(str(title)),
        skip=load_template(str(skip)) if skip.exists() else None,
        highlight=load_template(str(highlight)) if highlight.exists() else None,
        confirm=load_template(str(confirm)) if confirm.exists() else None,
    )


def load_tutorial_skip_templates(template_dir: Path) -> TutorialSkipTemplates:
    """读取大厅右上角「跳过教学 ✕」使用的两个共享模板。"""
    button = template_dir / "tutorial_skip_button.png"
    confirm = template_dir / "tutorial_skip_confirm.png"
    if not button.exists() or not confirm.exists():
        return TutorialSkipTemplates(button=None, confirm=None)
    return TutorialSkipTemplates(
        button=load_template(str(button)),
        confirm=load_template(str(confirm)),
    )


def _tutorial_skip_region(
    content_render: np.ndarray | None,
) -> tuple[int, int, int, int] | frame_geometry.ContentSearchRegion:
    return _TUTORIAL_SKIP_REGION if content_render is None else _TUTORIAL_SKIP_CONTENT_REGION


def _read_tutorial_skip_controls(
    screen: np.ndarray,
    templates: TutorialSkipTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> tuple[Match | None, Match | None]:
    if templates.button is None or templates.confirm is None:
        return None, None
    reader = _PopupRegionReader(screen, content_render)
    region = _tutorial_skip_region(content_render)
    button = reader.template(templates.button, _GAME_NOTICE_CLOSE_THRESHOLD, region)
    if button is None:
        button = reader.confirm(
            templates.button, region, "跳过教学",
            threshold=_GAME_NOTICE_CLOSE_THRESHOLD, white_text=True,
        )
    if button is None:
        return None, None
    confirm = reader.template(templates.confirm, _GAME_NOTICE_CLOSE_THRESHOLD, region)
    return button, confirm


def find_tutorial_skip_point(
    screen: np.ndarray,
    templates: TutorialSkipTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """认「跳过教学」按钮 ⇒ 返回那个 ✕，仅标题存在不允许点击。"""
    button, confirm = _read_tutorial_skip_controls(screen, templates, content_render=content_render)
    if button is None or confirm is None:
        return None
    return Match(confirm.center, min(button.score, confirm.score))


def find_tutorial_unlock_skip(
    screen: np.ndarray,
    templates: TutorialUnlockTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """认出「轻触后解锁」遮罩 ⇒ 返回可点的关闭点；认不出 / 定位不到 ⇒ None。

    判据只有 ``title`` 一颗（黑框左半，排他）。``skip`` / ``highlight`` **只决定点哪**：
    优先点右上角「跳过教学 ✕」，找不到再点黑框箭头指向的高亮图标。两个都定位
    不到就保守不动手 —— 绝不退回猜出来的坐标。
    """
    if templates.title is None:
        return None
    reader = _PopupRegionReader(screen, content_render)
    region = _tutorial_skip_region(content_render)
    title = reader.locate(
        templates.title,
        _GAME_NOTICE_TITLE_THRESHOLD,
        _TUTORIAL_TITLE_REGION,
    )
    if title is None:
        return None
    if templates.skip is not None:
        skip = reader.template(
            templates.skip,
            _GAME_NOTICE_CLOSE_THRESHOLD,
            region,
        )
        if skip is not None:
            # 优先定位 ✕，文字区域只会展开/收起说明；缺失时回落中心。
            if templates.confirm is not None:
                confirm = reader.template(
                    templates.confirm,
                    _GAME_NOTICE_CLOSE_THRESHOLD,
                    region,
                )
                if confirm is not None:
                    return Match(
                        confirm.center,
                        min(title.score, skip.score, confirm.score),
                    )
            return Match(skip.center, min(title.score, skip.score))
    if templates.highlight is not None:
        highlight = reader.template(
            templates.highlight,
            _TUTORIAL_HIGHLIGHT_THRESHOLD,
            _TUTORIAL_HIGHLIGHT_REGION,
        )
        if highlight is not None:
            return Match(highlight.center, min(title.score, highlight.score))
    return None


def load_knights_activity_templates(template_dir: Path) -> KnightsActivityTemplates:
    title = template_dir / "knights_activity_title.png"
    close = template_dir / "knights_activity_close.png"
    if not (title.exists() and close.exists()):
        return KnightsActivityTemplates(title=None, close=None)
    return KnightsActivityTemplates(
        title=load_template(str(title)),
        close=load_template(str(close)),
    )


def find_knights_activity_close(
    screen: np.ndarray,
    templates: KnightsActivityTemplates,
) -> Match | None:
    """「骑士团活动」页底部的「✕ 点击关闭」；标题不成立就不动手。"""
    if templates.title is None or templates.close is None:
        return None
    return _find_titled_popup_close(
        screen,
        templates.title,
        templates.close,
        _KNIGHTS_ACTIVITY_TITLE_REGION,
        _KNIGHTS_ACTIVITY_CLOSE_REGION,
    )


class SharedNoticeCloseUnconfirmed(RuntimeError):
    """A foreground notice has no confirmed close target."""


def _find_shared_notice_close(
    screen: np.ndarray,
    title_region: tuple[int, int, int, int],
    title_text: str,
    close_region: tuple[int, int, int, int],
    close_text: str,
    *,
    content_render: np.ndarray | None = None,
    prefer_white_mask: bool = False,
) -> Match | None:
    reader = _PopupRegionReader(screen, content_render)
    title = reader.exact(title_region, title_text, prefer_white_mask=prefer_white_mask)
    if title is None:
        return None
    close = reader.exact(close_region, close_text)
    if close is None:
        # 看到标题但找不到唯一关闭标签时，不能让业务继续使用被盖住的底页。
        raise SharedNoticeCloseUnconfirmed(f"「{title_text}」弹窗的关闭标签无法确认，已停止输入")
    return Match(close.center, min(title.score, close.score))


def find_season_commission_close(
    screen: np.ndarray, *, content_render: np.ndarray | None = None,
) -> Match | None:
    return _find_shared_notice_close(
        screen, (650, 180, 630, 135), "暗影情报商人全新委托", (810, 870, 300, 100), "点击关闭",
        content_render=content_render,
    )


def find_date_change_close(
    screen: np.ndarray,
    templates: DateChangeTemplates,
    *,
    content_render: np.ndarray | None = None,
    prefer_white_mask: bool = False,
) -> Match | None:
    """「日期变更，将前往大厅。」弹窗的「点击关闭」。"""
    if templates.shared_only:
        return _find_shared_notice_close(
            screen, _DATE_CHANGE_TITLE_REGION, "变更日期",
            _DATE_CHANGE_CLOSE_REGION, "点击关闭",
            content_render=content_render, prefer_white_mask=prefer_white_mask,
        )
    if templates.title is None or templates.close is None:
        return None
    return _find_titled_popup_close(
        screen,
        templates.title,
        templates.close,
        _DATE_CHANGE_TITLE_REGION,
        _DATE_CHANGE_CLOSE_REGION,
        content_render=content_render,
    )


def find_login_reward_close(
    screen: np.ndarray,
    templates: LoginRewardTemplates,
    *,
    content_render: np.ndarray | None = None,
    prefer_white_mask: bool = False,
) -> Match | None:
    """「获得登录奖励」弹窗的「点击关闭」。"""
    if templates.shared_only:
        return _find_shared_notice_close(
            screen, _LOGIN_REWARD_TITLE_REGION, "获得登录奖励",
            _LOGIN_REWARD_CLOSE_REGION, "×点击关闭",
            content_render=content_render, prefer_white_mask=prefer_white_mask,
        )
    if templates.title is None or templates.close is None:
        return None
    return _find_titled_popup_close(
        screen,
        templates.title,
        templates.close,
        _LOGIN_REWARD_TITLE_REGION,
        _LOGIN_REWARD_CLOSE_REGION,
        content_render=content_render,
    )


def find_battle_start_confirm(
    screen: np.ndarray,
    templates: BattleStartConfirmTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """「战斗开始」确认弹窗的「不再显示」——标题不成立就绝不动手。"""
    if templates.title is None or templates.never_again is None:
        return None
    return _find_titled_popup_close(
        screen,
        templates.title,
        templates.never_again,
        _BATTLE_START_CONFIRM_TITLE_REGION,
        _BATTLE_START_CONFIRM_CLOSE_REGION,
        content_render=content_render,
    )


# 装备背包空间不足：固定正文与取消按钮双锚点；禁止整理或扩充。
# 标定正文0.9737、取消0.9718，四张负例最高0.27/0.43。
# 取消后背包仍满，Runtime.blocking_popup 传递 EquipmentBagFull，
# 走 ResourceExhausted 资源限制收尾通道。


@dataclass(frozen=True)
class EquipmentBagFullTemplates:
    """文案认事、关闭点认点，语义是「只关掉弹窗」，不改用户背包。"""

    message: np.ndarray
    close: np.ndarray


# 文案两行实测 420x67；关闭点「取消」在左半（620,796）。区域都留足余量。
_EQUIPMENT_BAG_FULL_MESSAGE_REGION = (560, 450, 660, 190)
_EQUIPMENT_BAG_FULL_CLOSE_REGION = (450, 660, 900, 180)


def load_equipment_bag_full_templates(
    template_dir: Path,
) -> EquipmentBagFullTemplates | None:
    message = template_dir / "equipment_bag_full_message.png"
    close = template_dir / "equipment_bag_full_cancel.png"
    if not (message.exists() and close.exists()):
        return None
    return EquipmentBagFullTemplates(
        message=load_template(str(message)),
        close=load_template(str(close)),
    )


def find_equipment_bag_full_close(
    screen: np.ndarray,
    templates: EquipmentBagFullTemplates,
    *,
    content_render: np.ndarray | None = None,
) -> Match | None:
    """「装备背包已满」的关闭点；文案不成立就不动手。"""
    return _find_titled_popup_close(
        screen,
        templates.message,
        templates.close,
        _EQUIPMENT_BAG_FULL_MESSAGE_REGION,
        _EQUIPMENT_BAG_FULL_CLOSE_REGION,
        content_render=content_render,
    )
