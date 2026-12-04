"""Fail-closed navigation from any supported Epic Seven page."""

from dataclasses import dataclass
from pathlib import Path
from time import sleep as default_sleep
from typing import Callable, Optional

import numpy as np

from auto_game_unified.core.battle_supervisor import valid_game_frame
from auto_game_unified.core.matcher import (
    MATCH_MODE_RAW,
    MATCH_MODE_SMOOTH,
    MATCH_MODE_WHITE_MASK,
    Match,
    find_best_template,
    load_template,
    locate_with_fallback,
)
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.core.failure_history import freeze_before_retry, retry_recovered
from auto_game_unified.core.vision_session import read_profile_atom
from auto_game_unified.core.supervisor import (
    StableObservation,
    left_page,
)
from auto_game_unified.games.epic7.arena import (
    arena_tab_point,
    find_rank_promotion_confirm,
)
from auto_game_unified.games.epic7.activity_column import (
    ACTIVITY_SCROLL_END_Y,
    ACTIVITY_SCROLL_LIMIT_PER_DIRECTION,
    ACTIVITY_SCROLL_MS,
    ACTIVITY_SCROLL_START_Y,
    ACTIVITY_SCROLL_TAIL_END_Y,
    ACTIVITY_SCROLL_TAIL_START_Y,
    ACTIVITY_SCROLL_X,
)
from auto_game_unified.games.epic7.evidence.arena import THRESHOLDS as ARENA_THRESHOLDS
from auto_game_unified.games.epic7.evidence.pet_adoption import HOUSE_ADOPT_BUTTON, HOUSE_TITLE
from auto_game_unified.games.epic7.evidence.story import THRESHOLDS as STORY_THRESHOLDS
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.games.epic7.global_popups import (
    SharedNoticeCloseUnconfirmed,
    find_arena_rank_reward_close,
    find_friendship_points_popup_close,
    find_gift_support_close,
    find_knights_signin_close,
    find_knights_weekly_reward_close,
    find_season_commission_close,
    find_worldboss_support_reward_close,
)
from auto_game_unified.games.epic7.home_return import (
    HomeReturnTemplates,
    build_home_return_templates,
    return_home_v2,
)
from auto_game_unified.games.epic7.story import (
    find_prepare_battle_button,
    find_story_skip_button,
    find_story_skip_confirm,
    find_watch_story_button,
)
from auto_game_unified.games.epic7.hero_synthesis import (
    HERO_INFORMATION_TAB_POINT,
    hero_equipment_tab_selected,
    hero_information_tab_selected,
    hero_tab_blue_pixel_counts,
    imprint_button_saturation,
)
from auto_game_unified.games.epic7.evidence.shop_refresh import (
    REGIONS as SHOP_REFRESH_REGIONS,
    ShopPage,
    ShopRefreshObserver,
    build_shop_refresh_evidence,
    build_shop_refresh_observer,
)
from auto_game_unified.games.epic7.evidence.world_boss import (
    KNIGHTS_ENTRY_REGION,
    KNIGHTS_ENTRY_THRESHOLD,
    REGIONS as WORLD_BOSS_REGIONS,
    SELECT_TEAM_TEXT,
    build_world_boss_evidence,
)
from auto_game_unified.games.epic7.evidence.sanctuary import (
    REGIONS as SANCTUARY_REGIONS,
    SANCTUARY_FOREST_ROW,
    build_sanctuary_evidence,
)
from auto_game_unified.games.epic7.evidence.tower import (
    REGIONS as TOWER_REGIONS,
    build_tower_evidence,
)
from auto_game_unified.games.epic7.modes import MODE_LABELS, MODE_SPECS
from auto_game_unified.games.epic7.navigation_plan import NavigationPlan
from auto_game_unified.games.epic7.shared_text import (
    confirm_text_template,
    corroborate_text_candidate,
    find_exact_text,
    read_text_backed_atom,
)
from auto_game_unified.games.epic7.unknown_screen import (
    LobbySpectatorWake,
    SpectatorWakeResult,
    UnknownScreenWake,
    UnknownWakeResult,
)


REFERENCE_SIZE = (1982, 1132)

# 段位提升确认框的「箭头 + 确认」联合判据门槛。以前这个值按平台分叉
# （PC 0.85 / 模拟器 0.90），分叉的原因是拿模拟器的图去认 PC 的按钮；
# 现在差异收敛到图片，阈值只剩模拟器基线这一套。
ARENA_RANK_CONFIRM_THRESHOLD = 0.90

# 左侧竖排菜单的**统一扫描带**（1982x1132 画布）。菜单项会随账号进度增减而整体上移/下移，
# 例如没有「光辉里程碑」时，下面三项比有该项的账号高约 93px。按单项写死 y 区间
# 会漏掉少菜单项的账号；整条菜单带一次扫完，命中哪里就点哪里。
# 只覆盖左侧 240px 宽、y=250~950 的有限区域，不放大到整屏，避免把别的页面混进来。
LEFT_MENU_REGION = (0, 250, 240, 700)

# 白字文字候选的固定阈值（与 ``lobby_story_tight_white`` 同把尺子）。
WHITE_TEXT_THRESHOLD = 0.90

# **整颗锚点**改走白掩膜口径的登记表：锚点 -> 该口径下的门槛。
#
# ⚠️ 口径与阈值**必须成对登记**：白掩膜比的是「哪些像素是白的」，
# 与原样 RGB 的分数不在同一量纲。沿用原样那条 0.82 等于把判据换成另一个东西
# （项目红线，见 docs/decisions/0013 与 matcher.py 顶部注释）。
#
# ⚠️ 这张表的值**优先于调用点传的 threshold**：口径既然在这里定，线也必须在这里定，
# 否则同一个锚点会有两个出处，改一处漏一处。
WHITE_MASK_ANCHORS = {
    # 大厅「故事」入口的第二种长相（白字压任意底图）。
    "lobby_story_tight_white": 0.90,
}

# ⚠️ 反面教材（2026-11-22）：右上角那颗四格方块**不能**走白掩膜。
# 它是**纯色块**（蓝色 R=68/G=135/B=235），白色像素占比 **0.000** ⇒ 白掩膜后模板
# 整块全黑，`TM_CCOEFF_NORMED` 拿全黑去比全黑窗口会退化成"处处 1.0000"，
# 落点漂到区域左上角（1821,75）而不是图标中心（1862,106），点击直接点空。
# **判据看起来"修好了"，其实变成了永真**。是导航测试断言点击坐标时才暴露的。
#
# 立规矩：给任何锚点登记白掩膜之前，先量模板的白像素占比；占比接近 0 就是纯色图标，
# 白掩膜对它无意义。
#
# ⚠️ 同一次事故的第二层教训：当时把它的掉分（0.4685）归因成「换号换了配色」，
# 还据此裁了一张橙版模板 —— 真因是**抓图通道错乱**（`core/window.py` 的 ADB 通道
# 拿到 BGR 却原样当 RGB 用，R/B 互换，蓝于是显示成橙）。修复抓图后同一帧蓝版
# 就是 0.9979。⇒ **任何"某处外观变了"的结论，先排除抓图口径**：同一模板在同批帧
# 上做一次通道互换对照，能过就说明是图的问题，不是游戏的问题。

# 原样口径候选全部不过阈时才试的白字候选。口径与阈值各自独立，
# 不拿白字分去和原样分比高低（见 docs/decisions/0012）。
#
# 登记的条件只有一条：**控件上确实有稳定中文标签，而原样模板裁的是图标**。
# 图标会挂未读角标、会换配色、会随主题变暗，文字都不会。
EXTRA_WHITE_CANDIDATES = {
    # 主线故事入口「Episode」（2026-11-22 补）。原模板 lobby_story 310x60 同时裁了
    # 左侧的橙色 "New Story" 角标 —— 那是**会变的状态**，没有新篇章时它消失，原模板
    # 在真机帧 20261122_114740 上只剩 0.7630（阈 0.80）⇒ 导航认得出大厅、却点不进
    # 主线（observe 早就在用 tight_white 认页，只有点击锚点漏了兜底）。登记白字候选
    # 后，原样不过阈时用它自己的 0.90 口径补一次：同帧 0.9974，历史大厅夹具上原样
    # 仍是 1.0000 ⇒ 老路径逐字节不变。模板白像素占比 0.1661（非纯色图标，白掩膜安全）。
    "lobby_story": ("lobby_story_tight_white",),
    # 活动页「更多精彩活动」**选中态**：新版蓝底页那一行只认白字笔画
    # （旧版橙底模板 0.6242）。⚠️ 它属于**选中态**，绝不能挂到 ``activity_more``
    # 头上 —— 那一行两种态的文字内容一样，挂错就等于「选中态也认成未选中态」，
    # 扫描会把它当"找到了"点一下，反而把选中取消掉。
    # 2026-11-23 真机：新版蓝底页选中态那一行的**原样**掉到 0.6189（旧版米黄底
    # 模板 0.9884 ⇒ 底色换了），白字候选 activity_more_text_white 也只有 0.8631，
    # 两样都过不了各自的线 ⇒ 导航把已选中的行当成找不到，连点 4 次把它取消，
    # 社区签到从此进不去（诊断图 activity_web_promo_blue_selected_live_20261123）。
    # 补一候选：**同一张旧模板改走白掩膜**（白像素占比 0.1648，非纯色块）：
    # 今早帧 0.9217，跨 5 张选中态帧 0.8642~1.0000，未选中态最高只有 0.4972。
    # ⚠️ 顺序不能换：原样仍排第一，转场帧靠它 0.8924 过阈；改成整颗锚点走白掩膜
    # （0.90）反而会把那帧从 0.8924 压到 0.8642，等于用新帧换掉旧帧。
    "activity_more_selected": (
        "activity_more_selected_white",
        "activity_more_text_white",
    ),
    "lobby_shop_entry": ("lobby_shop_entry_text_white",),
    "lobby_side_story": ("lobby_side_story_text_white",),
    "lobby_sanctuary": ("lobby_sanctuary_text_white",),
    # 大厅底部那排入口（钢铁工坊 / 骑士团 / 欧勒毕斯指南）同样是「图标 + 中文名」。
    "lobby_knights": ("lobby_knights_text_white",),
    # 快捷菜单里同样是「图标 + 中文名」，原模板只裁了图标。
    "quick_menu_hero": ("quick_menu_hero_text_white",),
    "quick_menu_knights": ("quick_menu_knights_text_white",),
    "pet_house_entry": ("pet_house_entry_text_white",),
}

# 显式声明为**文字/文字按钮**的导航锚点：PC 上原样不过阈时允许走
# ``locate_with_fallback(text=True)`` 的低通 + 近原生尺度（模拟器不启用）。
# 只列以文字为主体的控件；图标、卡片美术、白掩膜锚点不在此列。
#
# ⚠️ 入列必须**每颗都有 PC 现场帧**背书，不能凭「PC 字体不同」推测：
#   - `expedition_entry`：2026-12-04 09:50 赛季菜单帧 0.7606 → 0.9434；
#   - `expedition_home`：`home_pc_live_20261204` 0.7827 → 0.9632（1.01）。
# 2026-12-04 全量门禁：赛季三锚点入列后，队伍选择/真机子页的低通把
# 「战斗」标题和「赛季」标签串成赛季页 ⇒ 接力误报「赛季菜单」；
# 因此 `expedition_battle_title` / `expedition_season_active` /
# `expedition_season_tab` / `battle_general_*` 等未取得现场帧的锚点先按
# 原样口径，补锚点必须同时附现场帧与正反回归。
NAV_TEXT_ANCHORS: frozenset[str] = frozenset({
    "expedition_entry", "expedition_home",
})
# ⚠️ lobby_battle / exit_* 不在列：lobby_battle 是带状态角标的图标（去掉角标后
# 低通仍能过阈 ⇒ 测试明确要求 None）；exit_* 会在「跳过剧情确认」上假命中，
# 把剧情页误判成退出弹窗。它们的平台差异继续走各自的逐锚点兜底。

# 白字候选的「几何中心 → 文字中心」校正（2026-11-22）。
#
# **为什么需要**：白字模板裁的是文字，但裁的时候文字没放在正中 —— 下面或右边
# 留了空白。匹配报告的 ``Match.center`` 是**模板几何中心**，点击点照它走，就会
# 系统性偏离文字中心。
#
# 现场（2026-11-22 13:28 实跑）：``lobby_sanctuary`` 走白字候选命中 0.9291、
# 报告 center=(82,372)，而「圣域」二字实际在 y=353~373（中心 363）⇒ 点击落在
# **文字底边的缝上**，连点 4 次都没进圣域。同帧原样模板给 (84,364)（正是文字
# 中心）却只有 0.7396 没过阈 —— 大厅背景当天换成了浅色主题。
#
# **为什么不写进 ``_CLICK_OFFSETS``**：那张表按**锚点**登记，raw 与白字两条路径
# 共用，而两条路径的偏差不一样（raw 模板内容居中、白字模板不居中）。主线
# ``lobby_story`` 就是现成的反例：它的 (45,-14) 是给 raw 模板（310x60、左侧还
# 裁进了 New Story 角标）算的，白字紧模板再叠加就成 (41,-22)，落点偏右 41px。
# 主线本次不动（实跑能进，用户未报问题），只修「裁歪且没有任何补偿」的两处。
#
# 值 = **文字 bbox 中心 − 模板几何中心**，直接加到 ``Match.center`` 上
# （即「几何中心 + 本值 = 文字中心」）。⚠️ 模板一旦重裁，这张表要跟着重算
# （重裁后偏差应接近 0，届时整条删掉）；
# ``tests/test_navigation.py`` 那条白字居中测试会把过期钉出来。
_WHITE_TEXT_CENTER_FIX = {
    # 105x35，文字只占上面 0~18 行、下面空了 16 行 ⇒ 几何中心比文字中心低 8px。
    "lobby_sanctuary_text_white": (1, -8),
    # 92x35，文字偏右 8、偏下 3（左右留白不对称）。
    "lobby_shop_entry_text_white": (8, 3),
}

# `lobby_side_story` 的白字候选沿革（2026-11-22 两次实跑，别再反复横跳）：
# ① 当天早些时候曾加过一次，理由是「新账号帧只有 0.7261 认不出」；当晚查出那帧
#    是抓图通道错乱（BGR 当 RGB 用），按正确通道重存后原样模板 0.8945 本来就过阈
#    ⇒ 属于被错图误导，整条撤回（模板/字段/装配/登记全删）。
# ② 当天 16:08 又撞出真·不过阈：大厅入口整块改画（多了 New Substory 蓝字 + 绿色
#    New 角标），原样只剩 0.7048。这次先做了通道互换对照（互换后 0.7040，几乎不变
#    ⇒ 排除通道错乱），白字掩膜口径 0.8987 ⇒ 确认是真的换皮，恢复白字候选。
# 教训：加候选前先做「原样 vs 通道互换」对照，确认是换皮而非抓图问题；两次外观
#     变化的区分就靠这一步，不要凭「某一张帧不过阈」就加或删。

# 「回家」那套模板（v2 要用，其中六个直接复用迷宫那条路的模板文件）。
TEMPLATE_ROOT = Path(__file__).resolve().parent / "templates"


@dataclass(frozen=True)
class PageObservation:
    name: str
    confidence: float


# 日志用画面名：observe() 的页面标识 -> 中文画面描述
PAGE_LABELS = {
    "invalid": "无效画面",
    "friendship_points_popup": "友情点数弹窗",
    "arena_rank_promotion": "竞技场段位晋升弹窗",
    "exit_dialog": "退出确认框",
    "story_skip_confirm": "跳过剧情确认",
    "story_playing": "剧情播放中",
    "lobby": "大厅",
    "battle_menu": "战斗菜单",
    # 「战斗」菜单的**第三个**标签页（既不是「一般」也不是「赛季」）。它的文字会变
    # （09-25 写着「活动」、10-12 写着「事件」），所以名字只按**位置**取，
    # 判据只用「一般与赛季都没被选中」这个骨架条件。见 ``battle_general_active``。
    "battle_other_menu": "战斗菜单·其他标签页",
    "season_menu": "赛季菜单",
    "expedition_home": "远征主页",
    "tower_home": "月塔主页",
    "arena_mode": "竞技场模式选择",
    "fodder_episode_detail": "支线详情",
    "fodder_special_book": "特别之书",
    "fodder_side_story": "支线故事",
    "hero_list": "英雄列表",
    "hero_equipment": "英雄装备子页",
    "quick_menu": "快捷菜单",
    # 成就页（2026-11-08，成就领取路线的落点）。
    "achievement": "成就页",
    # 宠物小屋（2026-11-15，宠物领养路线的导航终点）。
    "pet_house": "宠物小屋",
    # 钢铁工坊·制作装备页（2026-11-17，装备制作路线的导航终点）。
    "craft_home": "装备制作页",
    "story_ready": "主线入口",
    "arena_ready": "竞技场入口",
    "shop_refresh": "秘密商店",
    "knights_home": "骑士团主页",
    "worldboss_home": "世界首领战主页",
    "sanctuary_home": "圣域主页",
    # ---- 社区签到路线（2026-10-06）----
    # ⚠️ 三条都只是**横屏段**的画面。真正进社区后是竖屏，横屏通道认不出来，
    # 由 ``core/portrait.py`` 那条独立链路负责，画面名不在这张表里。
    "activity_menu": "活动页（未选推广）",
    "activity_web_promo": "活动页（推广态/可前往）",
    "web_activity_list": "网页活动列表",
    "knights_signin_popup": "骑士团签到弹窗",
    "gift_support_popup": "领取支援物品弹窗",
    "knights_weekly_reward_popup": "骑士团周结算奖励弹窗",
    "worldboss_support_reward_popup": "世界首领辅助队伍奖励弹窗",
    "arena_rank_reward_popup": "段位升级奖励弹窗",
    "unknown": "未知画面",
}

# 日志用模式名：模式标识 -> 中文模式名。
#
# ⚠️ 直接用 ``modes.MODE_LABELS``（那边的 ``ModeSpec.label`` 是唯一来源），
# **不要**在这里再写一份。这里曾经有一张自己的表，而且漏了 ``survivor`` ——
# 下面 ``.get(mode, mode)`` 有默认值兜底，漏了不会报错，只会把日志悄悄写成英文名。
# （因为 survivor ``needs_navigation=False`` 走不到那条日志，一直没人发现。）
# 现在这份引用是**全量**的（含 survivor），比原来那张手抄表更正确。


# 「接力」白名单：模式 -> 允许 ``navigate(already_at=...)`` 的导航链页面。
#
# ⚠️ 唯一来源是每条路线在 ``modes.MODE_SPECS`` 里声明的 ``NavigationPlan.resume_entries``；
# 这里只是给调试和既有测试留一个**只读视图** —— 别再往这里手抄页面名。
# 白名单**保持显式、不从 steps 派生**：「链条上有这个页面」不等于「允许从它接力」
# （迷宫的落点全在业务链上，它的白名单就该是空的）。
# 传别的一律报错，不做静默降级（失败关闭）。
_RESUME_ENTRY_PAGES = {
    name: spec.navigation_plan.resume_entries
    for name, spec in MODE_SPECS.items()
    if spec.navigation_plan is not None
}



def _plan_for(mode: str) -> NavigationPlan:
    """按模式名取导航链；唯一来源是 ``modes.MODE_SPECS``。

    ⚠️ 报错文案 `导航不支持的模式：{mode}` 与 2026-09-30 之前那个 ``else`` 分支
    逐字一致，别改 —— 那是「传了没有导航的路线」时外面唯一看得到的线索。
    """
    spec = MODE_SPECS.get(mode)
    if spec is None or spec.navigation_plan is None:
        raise ValueError(f"导航不支持的模式：{mode}")
    return spec.navigation_plan


def page_label(name: str) -> str:
    return PAGE_LABELS.get(name, name)


@dataclass
class _StoryRecoveryAttempts:
    action: str | None = None
    clicks: int = 0


# 进竞技场时站错页签的回切上限：一次切页就够，两次仍没到对手列表即报明确错误。
_ARENA_TAB_RECOVERY_LIMIT = 2


@dataclass
class _ArenaTabRecoveryAttempts:
    clicks: int = 0


@dataclass(frozen=True)
class NavigationTemplates:
    arena_rank_promotion_arrow: np.ndarray
    arena_rank_confirm: np.ndarray
    friendship_points_title: np.ndarray
    friendship_points_close: np.ndarray
    lobby_story: np.ndarray
    # 抗背景第二形态：只裁「Episode」四字的紧模板 + 白字掩膜口径。
    # 2026-11-21：换大厅背景后原模板从 0.93 掉到 0.84（阈 0.80），余量只剩 0.04。
    # 这张紧模板在新紫黑 / 旧木桌 / 旧动画三种背景上白字口径 1.00 / 1.00 / 0.93，
    # 全库 18 张过 0.90 全是真大厅页；原模板不动，二者「任一命中」即认大厅。
    lobby_story_tight_white: np.ndarray
    lobby_arena: np.ndarray
    lobby_battle: np.ndarray
    lobby_hero: np.ndarray
    # ---- 快捷菜单（2026-10-04 新增）----
    #
    # 背景：大厅右下角那条**横排快捷栏**（英雄 / 骑士团 / …）是**账号自己排的**，
    # 不同账号位置不一样（用户原话：「这个是快捷栏，相当于」）。靠它进「英雄列表」
    # 与「骑士团」在别的账号上会点错地方。
    #
    # 改走**右上角蓝色四格 → 快捷菜单 → 菜单里的入口**。用户确认菜单是**固定布局**
    # （真机三张不同底页/不同时间的菜单帧实测：两个图标命中在**逐像素相同的中心**）。
    #
    # ``lobby_quick_menu_button`` —— 大厅右上那颗四格方块（开菜单的按钮）。
    # ⚠️ 它**不能**直接照抄迷宫那张 ``quick_menu_button``：那是另一个长相，
    # 在大厅上只有 0.4834。而且大厅这颗左上角会挂**橙色未读角标**（角标里还可能带
    # 数字，如「2」）⇒ 角标是**可变内容**，绝不能裁进模板。裁法：**从角标下方起裁**
    # （只取四格的下 3/4），实测干净帧 1.0000 / 带角标帧 0.9983 ⇒ 角标免疫。
    #
    # ⚠️ 2026-11-22：一度以为「换号会把整颗图标换成另一种配色」（蓝四格 → 橙四格，
    # 实测 0.4685），并据此加了橙版候选、把字段改成多候选 tuple。**那是误判**：根因是
    # 抓图通道错乱（ADB 给 BGR 被当 RGB 用，R/B 互换 ⇒ 蓝显示成橙）。修复抓图后同一帧
    # 蓝版就是 0.9979。⇒ 橙版模板、多候选结构**都已还原**，退回单模板。
    #
    # 教训：被错图误导的改动一律还原，不做「结构留着将来用」这类优化式保留
    # （用户 2026-11-22 明确）。
    #
    # ⚠️ 这颗是**纯色块**（白像素占比 0.000）⇒ 走白掩膜会退化成永真且落点漂到
    # 区域左上角，**不许**把它登记进 ``WHITE_MASK_ANCHORS``。
    lobby_quick_menu_button: np.ndarray
    # 快捷菜单第 1 行最右那颗「英雄」（进英雄列表）。
    #
    # 这两颗**同时**也是「菜单已展开」的身份判据（``observe()`` 里两个都要命中）。
    # ⚠️ 刻意**不用**那块大网格 ``quick_menu_grid_top``（迷宫那张）：它罩住整片菜单底图，
    # 对底页不同 / 节日装饰浮层敏感 —— 实测三张菜单帧给出 1.0000 / 0.9978 / **0.7987**，
    # 最后那张（`pet_gift`，菜单区上盖着一份节日礼物装饰）掉到 0.82 门槛之下。
    # 两颗图标在同样三帧上分别有 0.997+ / 0.997，且**菜单专属**（全库次高仅 0.41/0.44）。
    quick_menu_hero: np.ndarray
    # 那一格下方的「英雄」二字（白字候选，原样图标不过阈时才试）。
    quick_menu_hero_text_white: np.ndarray
    # 快捷菜单第 3 行中间那颗「骑士团」（进骑士团主页）。
    # ⚠️ 它左上角也有个**蓝点**（未读角标）。模板从盾牌本体起裁，**零蓝点像素**。
    quick_menu_knights: np.ndarray
    quick_menu_knights_text_white: np.ndarray
    # 快捷菜单第 4 行第 1 个「成就」（进成就页，2026-11-08）。
    #
    # ⚠️ 这个入口左上角常挂一颗**橙红角标 + 数字**（未领成就数，天天在变：13 / 7 / 2…）。
    # 角标压在图标左上角，与图标本体重叠约 17px。裁法和大厅那颗蓝四格**同一套**：
    # **从角标下边缘（y=765）起裁**，只取「图标下半 + 下面的『成就』二字」⇒ 角标免疫。
    # 实测：带角标帧 1.0000 / 把角标抹掉后 **0.9901**；成就页与大厅两帧反例
    # 0.1819 / 0.2083 ⇒ 0.90 门槛两侧余量 0.09 / 0.69。
    # ⚠️ **`navigation/` 下这份是 PC 图的副本，不是模拟器样本**。导航模板是**所有路线
    # 共享的装配**（``build_navigation_templates`` 缺一张就整个导航器起不来），所以
    # 不能让一条「只有 PC 素材」的路线把模拟器那 15 条的导航一起搞挂。
    # 模拟器真要跑成就时，会先在 ``build_achievement_templates`` 缺另外 5 张图那里
    # 就 fail-closed（那才是正确的失败点），走不到用这张图去匹配快捷菜单。
    achievement_entry: np.ndarray
    # 成就页左上角「成就」标题 —— 给 ``observe()`` 认「现在是成就页」。
    # 复用 ``templates/achievement/page_title.png``（不另存第二份）。
    # ⚠️ 同理：``achievement/page_title.png`` 也是 PC 图副本，只为让共享导航器
    # 能构建；模拟器那条路线在构造期就会因缺图报错。
    achievement_page_title: np.ndarray
    # 快捷菜单第 2 行中间「宠物小屋」的小房子图标（进宠物小屋，2026-11-15）。
    # ⚠️ 只裁图标本体（爪印 + 烟囱 + 门 + 底横线），不含左上角会出现的红点角标。
    # 与第 4 行中间「英雄休息室」的城堡图标**不是同一形状**：全库扫下来
    # 本页 1.0000、那个图标 0.5610 ⇒ 0.80 门槛能证伪，不靠顺序蒙。
    pet_house_entry: np.ndarray
    # 那一格下方的「宠物小屋」四字（白字候选）。
    pet_house_entry_text_white: np.ndarray
    # 宠物小屋左上「宠物小屋」标题，给 observe() 认「现在是宠物小屋」。
    # 复用 templates/pet_adoption/house_title.png（不另存第二份）。
    pet_house_page_title: np.ndarray
    pet_house_adopt_button: np.ndarray
    # 快捷菜单第 3 行第 3 列「钢铁工坊」入口（铁砧图标 + 四字标签，2026-11-17）。
    # ⚠️ 裁了图标**和**文字：同排左侧是「宠物小屋」、上方是「招募」，
    # 只要图标本体时与那两格的相似度都超过 0.80。
    craft_workshop_entry: np.ndarray
    # 制作装备页左侧竖排第 1 个图标（蓝底高亮态）。用高亮态而不是标题：
    # 左上「钢铁工坊」在工坊所有子页都在，只有这个高亮框是「我正在制作装备」。
    # 实测：制作页 1.0000、批量强化页 0.6707。
    craft_home_tab: np.ndarray
    # 装备子页（英雄界面左侧那个剑盾图标）的选中态。
    # ⚠️ **必需模板，不是可选的**：它是 ``observe()`` 区分「英雄列表」与
    # 「英雄装备子页」的**唯一依据**。历史上这里写成 ``Optional`` 并配
    # ``if exists() else None``，模板被误删后判据**静默消失**、页面退化到靠
    # 「管理装备」按钮撞轮廓去猜，2026-10-03 真机改版就直接认不出（unknown）。
    # 判据型锚点必须 fail closed：模板没了要在加载期报错，而不是悄悄降级。
    hero_equipment_tab_active: np.ndarray
    imprint_button_normal: np.ndarray
    exit_title: np.ndarray
    exit_cancel: np.ndarray
    exit_title_updated: np.ndarray
    exit_cancel_updated: np.ndarray
    arena_mode_title: np.ndarray
    # 「每周对战奖励」标题：竞技场**枢纽各页签共用**的左侧栏锚点（交战对手页 /
    # NPC 页 / 战斗记录 / 排名 / 名誉殿堂 / 竞技场故事上都有）。2026-11-24 现场：
    # 游戏记住上次页签，进竞技场直接落在「战斗记录」⇒ 没有 `arena_ready` 也没有
    # `novice_arena`，整页 unknown ⇒ 只等 3 分钟后报「进入竞技场失败」。用这颗
    # 锚点把「人在竞技场里、只是站错页签」和「根本不在竞技场」分开：真帧 1.0000，
    # 全库 arena 夹具除枢纽页外最高 0.4428（每周排名弹窗），阈 0.90 有余量。
    # 复用 arena 证据里的同名图，不另存第二份。
    arena_hub_title: np.ndarray
    # 竞技场模式选择页底部四个入口里的**第二个**（「新手竞技场」/「竞技场」那个）。
    # ⚠️ 它**有两种长相**：入口名随账号状态变 —— 新手期叫「新手竞技场」，脱离新手期后
    # 叫「竞技场」（2026-10-05 用户实机确认）。旧模板在那一帧只有 **0.7301**、低于
    # 0.82 门槛，而 `observe()` 判 `arena_mode` 要的是「标题 **且** 这个按钮」都命中
    # ⇒ 整个「竞技场模式选择」页认不出来（导航、接力一起受影响）。
    # 语义与 ``lobby_shop_entry`` 一致：**任一候选过阈即命中**，取过阈里分数最高的。
    novice_arena: tuple[np.ndarray, ...]
    story_back: np.ndarray
    story_watch: np.ndarray
    story_skip: np.ndarray
    story_skip_confirm: np.ndarray
    story_ready: np.ndarray
    # 「准备战斗」按钮换皮版；PC 还有第二套渲染，见 _load_navigation_candidates。
    story_ready_updated: tuple[np.ndarray, ...]
    arena_ready: np.ndarray
    expedition_battle_title: np.ndarray
    expedition_season_tab: np.ndarray
    expedition_season_active: np.ndarray
    # 「战斗」页左起第一格「一般」标签条（240x90，与「赛季」同尺寸、紧挨在其左侧）。
    # 存在理由：游戏**记住**上次停在哪个标签页 —— 跑过远征（它要点「赛季」）之后，
    # 下一次从大厅点进「战斗」会直接落在赛季页；而**迷宫入口只在「一般」页**。
    # 2026-10-04 每日任务就卡在这里：迷宫的导航链只认 battle_menu，落到 season_menu
    # 后干等 92 秒然后报「导航开始前应处于[大厅]」。这枚锚点是 season_menu →
    # battle_menu 的唯一通道（远征那条链是反向的：battle_menu → season_menu）。
    #
    # ⚠️ 它只有「切回一般页」那一步在用（当点击定位源），**不参与判页** ——
    # 判「这一页是不是一般页」看下面的 ``battle_general_active``。
    #
    # ⚠️⚠️ 2026-10-13：这枚锚点从**单张**改成**两张候选**。「切回一般页」这一步的
    # 来源页有两个（赛季页 / 第三页），而「一般」标签在两者上的底纹不同 ——
    # 同框 (105,175,240,90) 实测（246 张 1982x1132 帧全扫）：
    #
    #     截自赛季页的那张：第三页 0.8185（差 0.0015 不到 0.82 门槛 ⇒ **定位不到**）
    #     截自第三页的那张：第三页 1.0000、赛季页 0.7154
    #
    # 只留第一张的代价就是「第三页上这一步直接抛『缺少导航锚点』」。两张合起来，
    # 两个来源页都能靠图定位。语义与 ``lobby_shop_entry`` / ``novice_arena`` 一致：
    # **任一候选过阈即命中**，取过阈里分数最高的（见 ``_locate``）。
    #
    # 为什么点得准：本锚点区域 (100,165,250,105) 只比模板大 10x15 像素，命中中心
    # 恒在 (225±5, 222±3) 之内 —— 无论哪张候选胜出，落点都在「一般」标签这一格里。
    # 六类页面实测命中中心**全是 (225, 220)**。所以它不需要 ``fixed_point``。
    battle_general_tab: tuple[np.ndarray, ...]
    # 「一般」标签的**选中态**。判「这是不是一般页」用**它**。
    #
    # ⚠️⚠️ 2026-10-12：游戏记住的标签页**不止「赛季」一种**。那天迷宫强化石从大厅
    # 点进「战斗」落在**第三个标签页**上（当天它叫「事件」），而旧口径是
    # 「顶栏标题 + 『赛季』**未**选中」—— 第三个标签页同样满足 ⇒ 被当成一般页
    # ⇒ 迷宫的「切回一般页」被 ``skip_if_observed`` 跳过 ⇒ 迷宫路线接手后只认
    # 一般页那四张卡片 ⇒ 判「认不出」⇒ 干等 60 秒超时（诊断帧
    # ``20261012_230105_464105_unknown_screen_unresolved.png``，实跑日志
    # ``epic7_labyrinth_stone.log`` 23:01:02）。
    #
    # ⚠️ 第三个标签页的**文字会变**（09-25 的帧上写着「活动」、10-12 的帧上写着
    # 「事件」）⇒ 绝不许拿它的文字当模板（``topics/disciplines.md``：模板里不放
    # 会变化的内容）。所以三个标签页一律按「**哪个标签被选中**」分，不认第三个
    # 标签叫什么。
    #
    # 源帧：``tests/fixtures/epic7_labyrinth_stone/battle_menu.png``（2026-09-25 真机
    # 帧，一般页），框 ``(105, 175, 240, 90)`` —— 与 ``battle_general_tab`` **严格
    # 同框**（同框的意义见 ``topics/anchors.md`` 第 9 条：命中中心不变，两态可比）。
    #
    # 分离度（**246 张** 1982x1132 帧全扫，门槛 0.82，2026-10-13 实测）：
    #
    #     1.0000  epic7_labyrinth_stone/battle_menu.png        （真·一般页 09-25）
    #     0.9734  epic7_navigation/expedition_battle_menu.png  （真·一般页）
    #     0.6313  epic7_navigation/arena_mode.png              （次高，负例）
    #     0.5259  battle_menu_third_tab_20261012               （第三页，负例）
    #     0.2891  expedition_season_menu.png                   （赛季页，负例）
    #
    # ⇒ 过阈只有那两张真·一般页，与次高之间空档 **0.19**，零误命中。
    # ⚠️ 已知边界：正例只有那两张一般页帧；「命中」这一侧没有 10 月的帧背书
    # （10-12 有帧的是**第三页**，它 0.5259 是负例、符合预期）。
    battle_general_active: np.ndarray
    expedition_entry: np.ndarray
    expedition_home: np.ndarray
    lobby_story_click_offset: tuple[int, int]
    lobby_side_story: np.ndarray
    # 大厅「支线故事」四字的白字紧模板：入口整块（含 New Substory 角标）换皮时
    # 原样不过阈，用它自己的白字口径补一次。只裁文字、不含会变的角标。
    lobby_side_story_text_white: np.ndarray
    # 「特别的时间之书」按钮；PC 两套渲染互为候选，见 _load_navigation_candidates。
    side_story_special_book: tuple[np.ndarray, ...]
    special_book_episode: np.ndarray
    episode_adventure: np.ndarray
    fodder_stage_title: np.ndarray
    fodder_prepare_battle: np.ndarray
    # 「秘密商店」入口是唯一会挂通知角标的大厅入口，故它的候选模板**不止一张**
    # （干净版 + 带角标版），任一过阈即可命中。其余锚点仍是单张 ndarray。
    lobby_shop_entry: tuple[np.ndarray, ...]
    # 抗菜单项增减：只含「秘密商店」四字的白字候选，原样图标候选不过阈时才试。
    lobby_shop_entry_text_white: np.ndarray
    lobby_knights: np.ndarray
    # 大厅底部那排入口下方的「骑士团」三字（白字候选）。盾牌图标跨主题会变暗
    # （紫黑主题实测 0.7140 < 0.82），文字仍是 1.0000。
    lobby_knights_text_white: np.ndarray
    worldboss_entry: np.ndarray
    # 首领战主页右下角按钮有两种长相：可打时「选择队伍」，未开放/次数用完时换成
    # 「管理辅助队伍」（2026-11-09 实跑帧，旧图只有 0.5107）。任一过阈即认作该页。
    lobby_worldboss_select_team: tuple[np.ndarray, ...]
    # 大厅左侧竖排菜单最上面那个「圣域」入口（在「光辉里程碑」上方）。
    # ⚠️ 截的是**文字标签**而不是那个城墙堡垒图标 —— 图标上没有文字，做模板只会
    # 截到一片渐变色块；文字是唯一「只此一处」的稳定特征。代价见
    # ``docs/maintenance/sanctuary.md``「已知缺口」：没有「带红点角标」的第二张候选图。
    lobby_sanctuary: np.ndarray
    # 抗菜单项增减：只含「圣域」二字的白字候选，原样候选不过阈时才试。
    lobby_sanctuary_text_white: np.ndarray
    # 圣域主页右侧第一行「精灵之森」的文字。**只为 ``observe()`` 判页而存在** ——
    # 导航把画面送到圣域主页后，``_transition`` 要靠 ``observe()`` 认出
    # ``sanctuary_home`` 才算转场成功（没有它这条转场永远验收不通过、只会超时）。
    # ⚠️ 复用 ``evidence/sanctuary.py`` 的锚点图，**不另存一份** —— 与
    # ``lobby_worldboss_select_team`` 复用 ``world_boss`` 的图同一个道理：
    # 同一个控件维护两份模板迟早漂移。
    sanctuary_forest_row: np.ndarray
    # 月塔主页右下角的「入场」按钮。**只为 ``observe()`` 判页而存在** ——
    # 导航把画面送到月塔主页后，``_transition`` 要靠 ``observe()`` 认出
    # ``tower_home`` 才算转场成功。
    # ⚠️ 复用 ``evidence/tower.py`` 的 ``home_enter`` 锚点图，**不另存一份** ——
    # 与 ``sanctuary_forest_row`` / ``lobby_worldboss_select_team`` 同一个道理：
    # 同一个控件维护两份模板迟早漂移。
    tower_home: np.ndarray
    # 月塔主页左上角的「欧多马顿塔」标题（仅文字）。2026-11-04 加：月光剧场主页
    # 右下角也有一枚**同款的绿色「入场」按钮**，会把 ``tower_home`` 的 ``home_enter``
    # 锚点高分吃下（月光剧场主页帧 0.9266 @ (1693,1008) 落在 region 内）⇒
    # 月光剧场主页被误判成月塔主页，导航转场合同彻底走偏。
    # 这枚标题是月塔主页**专有**的（月光剧场主页只有「月光剧场」标题），用作
    # ``tower_home`` 的**证伪第二维**：两枚锚点同时过阈才认月塔主页，缺一不可。
    # 「月塔主页 vs 非月塔页」的第二维不再靠图：原来那张只存在于 ``tower/pc/``，
    # 2026-12-01 随 PC 素材清理删除后，两端都改成精确读标题「欧多马顿塔」
    # （见 `_observe_page` 的 tower_home 分支）。
    knights_signin_title: np.ndarray
    knights_signin_close: np.ndarray
    gift_support_title: np.ndarray
    gift_support_close: np.ndarray
    knights_weekly_reward_title: np.ndarray
    knights_weekly_reward_close: np.ndarray
    worldboss_support_reward_title: np.ndarray
    worldboss_support_reward_close: np.ndarray
    # 「段位升级奖励」弹窗（2026-10-20）。它是**段位提升弹窗的下一层**：
    # 点掉「段位提升」之后马上弹出来，只在一路升到新段位时出现一次。
    # 与上面那个世界首领弹窗同形同理 —— 盖住底页、把锚点压暗 ⇒ 必须先报出来让守卫点掉。
    arena_rank_reward_title: np.ndarray
    arena_rank_reward_close: np.ndarray
    # ---- 社区签到路线（2026-10-06）----
    # 大厅左侧竖排最后一个「活动」入口（记事本+星+时钟图标 与「活动」二字）。
    # ⚠️ 与 ``lobby_knights`` 同理：实测 220 张同尺寸夹具里过阈 12 张、**全是大厅类帧**
    # ⇒ 它是**大厅常驻控件**，只作**点击目标**，**不能判页**（判页看下面三张）。
    #
    # ⚠️ 2026-11-05 起改成两张候选：游戏给这颗入口挂了橙色「N」角标，还把整列
    # 上移约 24 像素 ⇒ 原图在当天真机帧上只剩 0.7956~0.8049（门槛 0.82），
    # 社区签到 19:09 / 19:41 / 19:42 连着三次停在「大厅缺少导航锚点 lobby_activity」。
    # 第二张只裁「活动」二字（不含会变的角标与图标上半）：当天两帧 1.0000 / 0.9972、
    # 旧版大厅帧 0.8902；原图在旧帧仍是 1.0000，``_locate`` 取高分者 ⇒ 旧画面的
    # 判定与点击点一字不改。
    # 全库 2471 张 1982x1132 帧复扫：第二张新覆盖 22 张，全是原本差一点的大厅类帧
    # （原图 0.7648~0.8105），没有把别的页面认成入口；PC 抓帧上第二张 ≤0.8199
    # 不过阈，仍由原图命中。
    lobby_activity: tuple[np.ndarray, ...]
    # 游戏内「活动」页左列表里的「更多精彩活动」那一行（**未选中态**）。
    #
    # ⚠️⚠️ **2026-10-18 起它不再是 ``activity_menu`` 的判据**，只当点击目标。
    # 它同时被当成判页锚点害了三次（10-07 挤到 y=686、10-18 漂到 y=258）：
    # 那一行会随列表滚动上下跑，而游戏**记得上次点了哪个活动** ⇒ 列表停在哪
    # 完全由上一次的点击决定 ⇒ 它是**会动的**，不配当判据。
    # 判页改用下面的 ``activity_page_shell``。
    # ⚠️ 选中的那个会出现「前往活动页」，是**另一个态**（``activity_web_promo``）；
    # 本模板在那个态上只有 0.25~0.34 —— 两态靠下面那张白字模板区分。
    activity_more: np.ndarray
    # 活动页的**页面骨架**：横幅底部那一条（缎带 + 星角 + 虚线），y 130~175。
    #
    # ⚠️ **两个候选**：游戏 2026-10-18 之后把活动页**整页换版**了 ——
    # 旧版是米黄横幅（缎带 + 星角 + 虚线），新版是蓝底面板（左上「‹ 活动」标题栏
    # + 左侧分类列表）。2026-10-29 / 10-30 社区签到连续两次 ✗ 就是撞在新版上：
    # 旧模板实测 **0.6063**（阈值 0.90）⇒ 整页判 ``unknown`` ⇒ 只等 ⇒ 2 分钟超时，
    # 而它**每次**都必然发生，不是偶发。
    #
    # 两版**各管一版、互不串味**（2026-10-30 复扫 550 张 1132x1982 横屏帧）：
    #   * 旧模板过阈 8 张，全是旧版活动页（0.9659~1.0000），在新版上 0.6063；
    #   * 新模板过阈 10 张，全是新版活动页（1.0000），在旧版上 0.8957；
    #   * 两版以外的帧，两个模板都不超过 0.7001（``shop_refresh``）。
    # ⇒ 取最高分过阈者的语义不变（``_locate`` 本来就支持多候选），阈值仍 0.90。
    #
    # ⚠️ 新模板**只取「‹ 活动」这几个字的形状**（150x52，不含右侧那一大片底色）。
    # 这是用户 2026-10-30 的提醒：「整个活动的背景颜色好像有点变化，要选两者之间
    # **共通**的东西」。他说得对 —— 第一版模板是 330x60，右边 2/3 是大片蓝渐变，
    # 底色一旦换皮，分数就被拖下去（实测：同样这段文字，**米黄底**上只有 0.8957）。
    # 裁瘦之后只剩文字+箭头，底色权重几乎为零。
    #
    # 实测（2026-10-30，同一批帧，区域 (0,66,400,121)）：
    #   瘦版 150x52：新版两页 1.0000 / 旧版 0.9560 / 负样本最高 **0.6517**
    #   原版 330x60：新版两页 1.0000 / 旧版 0.8957 / 负样本最高 0.6981
    # ⇒ 瘦版不但更抗换皮，**负样本天花板还低 0.046**，判别力反而更强。
    #
    # ⚠️ 顺带钉一个事实：**「活动列表」和「某个活动的详情页」这两页的标题栏是一模一样的**
    # （实测左上角平均 RGB 都是 83.5/118.6/174，同一个模板两页都 1.0000）。
    # 所以判页**分不开**这两者 —— 这不是模板的问题，是它们本来就是同一个页头。
    # 区分只能靠内容（那一行在不在），也就是 ``_transition`` 里"扫完退一层"那段。
    #
    # ⚠️ 失效方式必须写清：改了标题文字（历史上横幅标题就从「活动」改成过「事件」）
    # ⇒ 判不出活动页 ⇒ 导航在第一步报「应处于[活动页]」**收手**，不会瞎点。
    #
    # 旧模板的原始选型记录（2026-10-18 全库扫描）保留如下，供以后重裁时对照：
    #   * 标题文字不行 —— 横幅上的标题曾从「活动」改成「事件」；
    #   * 左上角那个返回箭头 ``‹`` 不行 —— 它在所有子页上都是 1.0000
    #     （战斗三页 / 赛季页 / 竞技场页全中），完全分不开；
    #   * 横幅右半边不行 —— 它跨进了右侧内容区（10-18 那帧在那里变成了深蓝）。
    #   * 阈值 0.90（``observe`` 里登记）。旧版正样本 6 张 0.9659~1.0000，
    #     负样本最高 0.6496（``pause_menu``）⇒ 分离度 +0.316。
    activity_page_shell: tuple[np.ndarray, ...]
    # 「更多精彩活动」**选中态**那一行里的**白字**（橙底白字）。
    #
    # ⚠️⚠️ **为什么不用「前往活动页」按钮（``web_activity_gate``）当选中态判据**：
    # 那颗按钮上有一团**会滑动的光球**。2026-10-06 光球罩住「活动」二字 ⇒
    # 1.0000；2026-10-07 光球滑到右边罩住「动页」⇒ **同一位置 (1690,968) 掉到
    # 0.7282** ⇒ 过不了 0.82 ⇒ 整页判 ``unknown``，导航第二步超时失败关闭。
    # 这就是 ``docs/TRANSITION_CONTRACTS.md`` 明令禁止的「模板里放会动的元素」。
    #
    # 本模板只取**白字那一块**（52x154，2026-10-07 真机帧裁的），不含光球、
    # 不含橙底渐变的边界、不含橙点。全库 369 张横屏帧实测：
    # 选中态 0.8924~1.0000（跨两天两帧都过阈，含转场动画中那帧 0.8924），
    # **未选中态只有 0.2482 / 0.3435，全库次高 0.3732** ⇒ 空档 0.37→0.89 极宽。
    activity_more_selected: np.ndarray
    # 与 ``activity_more_selected`` **同一张图、只换白掩膜口径**（2026-11-23）。
    # 原样认的是「米黄底 + 白字」，新版行改成蓝底后只剩 0.6189；白掩膜只认那
    # 一排白字笔画，跨底色稳定。它排在原样之后：原样过阈的帧结果逐字节不变。
    activity_more_selected_white: np.ndarray
    # 「更多精彩活动」在**新版蓝底页**上的白字（2026-11-22）。
    #
    # 为什么要补：新版活动页那一行是**蓝底白字**，上面那张旧模板（米黄底灰字）
    # 在 10-30 的新版帧上只有 **0.4024**，`activity_more_selected` 也只有 0.6242
    # ⇒ 两态都认不出 ⇒ 「选中更多精彩活动」这一步在 10-30 被整步删掉，改成
    # 直接点右侧固定坐标。而 11-22 活动页第三次换版后，那个固定坐标落在了
    # 「D-18 灰烬的默示 / 开启 5-1」的锁卡上，社区签到点 4 次全空。
    #
    # 白字口径：只认**白色笔画**，与底色（蓝/浅蓝/换皮）无关。模板 338x43，
    # 白像素占比 0.1487（非纯色块，白掩膜安全）。实测（2026-11-22）：
    #   10-30 列表页（选中态）1.0000；10-30 详情页 0.3782；今日新版 0.3414。
    activity_more_text_white: np.ndarray
    # 「网页活动入口」那个**分组标题**（新版左列，蓝字 + 虚线 + ◇）。
    #
    # 只在 ``_ACTIVITY_ROW_FALLBACKS`` 里当**兜底定位**用：当「更多精彩活动」
    # 那一行是**未选中态（灰字）**、原样与白字都认不出时，退一步认出它所在分组
    # 的标题，再点标题下方第一行。分组结构（标题 + 首行）比文字颜色稳定。
    #
    # ⚠️ 它**不是判据**，也不参与 ``observe``：只有网页活动那一组有这个标题，
    # 普通活动页没有（实测 10-30 详情页 0.3954、11-22 新版 0.6659，都低于 0.82）。
    activity_web_entry: np.ndarray
    # 「前往活动页」按钮 —— **只当点击目标**（第 3 步要按它），**不当判据**
    # （光球会滑动，见上）。⚠️ 正是这一点让它在 10-07 掉到 0.7282。
    # 只裁了光晕盖不到的右段（65x34），整钮是半透明的、背后横幅会呼吸发光。
    web_activity_gate: np.ndarray
    # 横屏「网页活动列表」页右侧的「游戏社区」按钮 —— **竖屏社区就从这里进**。
    web_community: np.ndarray
    shop_refresh_observer: ShopRefreshObserver
    # 本套模板服务哪个后端。PC 专属的新增判据只在它为真时启用；
    # 普通 ``Path`` / 模拟器构造出来的模板一律是 False，走原来的判定路径。
    shared_only: bool = False


def _load_optional_template(path) -> Optional[np.ndarray]:
    """PC 专属图：文件存在才加载，模拟器回落路径上没有这张图时为 None。"""
    return load_template(str(path)) if Path(path).is_file() else None


def _load_navigation_candidates(directory, basename: str) -> tuple[np.ndarray, ...]:
    """主图必载；``<basename>_alt.png`` 存在才追加为第二候选（缺失不报错）。

    两种用途，机制同一条：

    * **PC 同一控件有两套画法**（alt 放在 ``pc/`` 下，模拟器解析到的是不存在
      的同名文件 ⇒ 只有一张主图，行为零改动）。2026-11-04 实测「特别的时间之书」
      两套互比 0.7720、「准备战斗」0.8515。
    * **同一控件真有第二种外观**（alt 与主图并列放在共享目录）。⚠️ 2026-11-22
      那次「大厅四格方块换配色」的经验**不能照抄**：它是抓图通道错乱造成的假象，
      不是第二长相。加 alt 之前先排除抓图口径（见 ``WHITE_MASK_ANCHORS`` 上方的
      第二层教训）。

    ⚠️ 这里**不做存在性 fail-closed**：alt 是「另一种长相」，不是判据本体，
    缺了顶多少一档长相，主图照旧工作。主图缺失仍由 ``load_template`` 抛错。
    """
    primary = load_template(str(directory / f"{basename}.png"))
    alt = directory / f"{basename}_alt.png"
    if not Path(alt).is_file():
        return (primary,)
    return (primary, load_template(str(alt)))


def build_navigation_templates(template_root: Path) -> NavigationTemplates:
    navigation = template_root / "navigation"
    global_templates = template_root / "global"
    shop_evidence = build_shop_refresh_evidence(template_root)
    shop_entry = shop_evidence.atom("lobby_shop_entry")
    world_boss_evidence = build_world_boss_evidence(template_root / "world_boss")
    world_boss_select_team = world_boss_evidence.atom("select_team_button")
    sanctuary_evidence = build_sanctuary_evidence(template_root / "sanctuary")
    sanctuary_forest_row = sanctuary_evidence.atom("forest_row")
    tower_evidence = build_tower_evidence(template_root / "tower")
    tower_home = tower_evidence.atom("home_enter")
    return NavigationTemplates(
        arena_rank_promotion_arrow=load_template(
            str(global_templates / "arena_rank_promotion_arrow.png")
        ),
        arena_rank_confirm=load_template(str(template_root / "rank_confirm.png")),
        friendship_points_title=load_template(
            str(global_templates / "friendship_points_title.png")
        ),
        friendship_points_close=load_template(
            str(global_templates / "friendship_points_close.png")
        ),
        lobby_story=load_template(str(navigation / "lobby_story.png")),
        lobby_story_tight_white=load_template(
            str(navigation / "lobby_story_tight_white.png")
        ),
        lobby_arena=load_template(str(navigation / "lobby_arena.png")),
        lobby_battle=load_template(str(navigation / "lobby_battle.png")),
        lobby_hero=load_template(str(navigation / "lobby_hero.png")),
        # 快捷菜单三张：大厅蓝四格 + 两个菜单入口（入口同时兼作「菜单已展开」判据），
        # 见 ``NavigationTemplates`` 上那段的说明。
        lobby_quick_menu_button=load_template(
            str(navigation / "lobby_quick_menu_button.png")
        ),
        quick_menu_hero=load_template(str(navigation / "quick_menu_hero.png")),
        quick_menu_hero_text_white=load_template(
            str(navigation / "quick_menu_hero_text_white.png")
        ),
        quick_menu_knights=load_template(str(navigation / "quick_menu_knights.png")),
        quick_menu_knights_text_white=load_template(
            str(navigation / "quick_menu_knights_text_white.png")
        ),
        achievement_entry=load_template(str(navigation / "achievement_entry.png")),
        achievement_page_title=load_template(
            str(template_root / "achievement" / "page_title.png")
        ),
        pet_house_entry=load_template(str(navigation / "pet_house_entry.png")),
        pet_house_entry_text_white=load_template(
            str(navigation / "pet_house_entry_text_white.png")
        ),
        pet_house_page_title=load_template(
            str(template_root / "pet_adoption" / HOUSE_TITLE.template_path)
        ),
        pet_house_adopt_button=load_template(
            str(template_root / "pet_adoption" / HOUSE_ADOPT_BUTTON.template_path)
        ),
        craft_workshop_entry=load_template(
            str(navigation / "craft_workshop_entry.png")
        ),
        craft_home_tab=load_template(str(navigation / "craft_home_tab.png")),
        # 直接 load_template：模板缺失就抛 FileNotFoundError（fail closed）。
        # 这里**不许**再写 ``if path.exists() else None`` —— 那会让判据静默降级。
        hero_equipment_tab_active=load_template(
            str(navigation / "hero_equipment_tab_active.png")
        ),
        imprint_button_normal=load_template(
            str(template_root / "hero" / "imprint_button_normal.png")
        ),
        exit_title=load_template(str(navigation / "exit_title.png")),
        exit_cancel=load_template(str(navigation / "exit_cancel.png")),
        exit_title_updated=load_template(str(navigation / "exit_title_updated.png")),
        exit_cancel_updated=load_template(str(navigation / "exit_cancel_updated.png")),
        arena_mode_title=load_template(str(navigation / "arena_mode_title.png")),
        arena_hub_title=load_template(str(template_root / "arena_weekly_reward_title.png")),
        # 两张候选：`novice_arena` = 新手期长相，`arena_entry` = 脱离新手期后的长相。
        # 顺序不影响结果（`_locate` 取过阈候选里的最高分，不看先后）。
        novice_arena=(
            load_template(str(navigation / "novice_arena.png")),
            load_template(str(navigation / "arena_entry.png")),
        ),
        story_back=load_template(str(navigation / "story_back.png")),
        story_watch=load_template(str(template_root / "story" / "watch_story.png")),
        story_skip=load_template(str(template_root / "story" / "skip.png")),
        story_skip_confirm=load_template(
            str(template_root / "story" / "skip_confirm.png")
        ),
        story_ready=load_template(str(template_root / "story" / "prepare_battle.png")),
        story_ready_updated=_load_navigation_candidates(
            template_root / "story", "prepare_battle_updated"
        ),
        arena_ready=load_template(str(template_root / "list_ready.png")),
        expedition_battle_title=load_template(
            str(navigation / "expedition_battle_title.png")
        ),
        expedition_season_tab=load_template(
            str(navigation / "expedition_season_tab.png")
        ),
        expedition_season_active=load_template(
            str(navigation / "expedition_season_active.png")
        ),
        # 两张候选：「一般」标签在**赛季页**上的样子（源帧 2026-10-04 08:17，迷宫的
        # 「切回一般页」就是照它写的）与在**第三页**上的样子（源帧 2026-10-12 23:02）。
        # 模板取的都是「一般」处于**未选中**时的样子 —— 也正是需要点它时它的样子。
        # 为什么必须是两张、各管哪个来源页，见
        # ``NavigationTemplates.battle_general_tab``。
        battle_general_tab=(
            load_template(str(navigation / "battle_general_tab.png")),
            load_template(str(navigation / "battle_general_tab_third_page.png")),
        ),
        # 直接 load_template：缺文件就抛 FileNotFoundError（fail closed）。
        # 与 ``battle_general_tab`` 同框、同一枚标签的**选中态**。
        battle_general_active=load_template(
            str(navigation / "battle_general_active.png")
        ),
        expedition_entry=load_template(str(navigation / "expedition_entry.png")),
        expedition_home=load_template(str(navigation / "expedition_home.png")),
        # 「故事入口」的点击点在命中中心之上加这个偏移。
        # 2026-10-15：模板从 350x110 裁到 310x60（去掉上部会变的公告板背景 + 左侧门框，
        # 见 docs/maintenance/template_dynamic_content_review.md 第七节），命中中心随之
        # 从 (1725,315) 漂到 (1745,340)。这里把偏移由 (65,11) 调成 (45,-14)，
        # 使**点击点保持原来的 (1790,326) 不动**，改动对真机点击零影响。
        lobby_story_click_offset=(45, -14),
        lobby_side_story=load_template(str(navigation / "lobby_side_story.png")),
        lobby_side_story_text_white=load_template(
            str(navigation / "lobby_side_story_text_white.png")
        ),
        side_story_special_book=_load_navigation_candidates(
            navigation, "side_story_special_book"
        ),
        special_book_episode=load_template(
            str(navigation / "special_book_episode.png")
        ),
        episode_adventure=load_template(str(navigation / "episode_adventure.png")),
        fodder_stage_title=load_template(str(navigation / "fodder_stage_title.png")),
        fodder_prepare_battle=load_template(
            str(template_root / "repeat" / "prepare_battle.png")
        ),
        lobby_shop_entry=tuple(
            load_template(str(template_root / path))
            for path in (shop_entry.template_path, *shop_entry.alt_template_paths)
        ),
        lobby_shop_entry_text_white=load_template(
            str(template_root / "shop_refresh" / "lobby_shop_entry_text_white.png")
        ),
        lobby_knights=load_template(str(navigation / "lobby_knights.png")),
        lobby_knights_text_white=load_template(
            str(navigation / "lobby_knights_text_white.png")
        ),
        worldboss_entry=load_template(str(navigation / "worldboss_entry.png")),
        lobby_worldboss_select_team=(
            load_template(
                str(template_root / "world_boss" / world_boss_select_team.template_path)
            ),
            load_template(str(template_root / "world_boss" / "manage_support_team.png")),
        ),
        lobby_sanctuary=load_template(str(navigation / "lobby_sanctuary.png")),
        lobby_sanctuary_text_white=load_template(
            str(navigation / "lobby_sanctuary_text_white.png")
        ),
        sanctuary_forest_row=load_template(
            str(template_root / "sanctuary" / sanctuary_forest_row.template_path)
        ),
        tower_home=load_template(
            str(template_root / "tower" / tower_home.template_path)
        ),
        knights_signin_title=load_template(
            str(navigation / "knights_signin_title.png")
        ),
        knights_signin_close=load_template(
            str(navigation / "knights_signin_close.png")
        ),
        gift_support_title=load_template(
            str(navigation / "gift_support_title.png")
        ),
        gift_support_close=load_template(
            str(navigation / "gift_support_close.png")
        ),
        knights_weekly_reward_title=load_template(
            str(navigation / "knights_weekly_reward_title.png")
        ),
        knights_weekly_reward_close=load_template(
            str(navigation / "knights_weekly_reward_close.png")
        ),
        worldboss_support_reward_title=load_template(
            str(navigation / "worldboss_support_reward_title.png")
        ),
        worldboss_support_reward_close=load_template(
            str(navigation / "worldboss_support_reward_close.png")
        ),
        arena_rank_reward_title=load_template(
            str(navigation / "arena_rank_reward_title.png")
        ),
        arena_rank_reward_close=load_template(
            str(navigation / "arena_rank_reward_close.png")
        ),
        # 社区签到路线（2026-10-06）。全部直接 ``load_template``：缺文件就抛
        # ``FileNotFoundError``（fail closed），不写 ``exists() else None``。
        lobby_activity=(
            load_template(str(navigation / "lobby_activity.png")),
            load_template(str(navigation / "lobby_activity_label.png")),
            # 少「光辉里程碑」的账号整列上移，前两张在 2026-11-21 失败帧上只有
            # 0.31 / 0.39；这张按当前真机帧重裁，旧账号仍由前两张命中。
            load_template(str(navigation / "lobby_activity_alt.png")),
        ),
        activity_more=load_template(str(navigation / "activity_more.png")),
        # 两版活动页骨架（旧版米黄横幅 / 新版蓝底标题栏），任一过阈即命中。
        # ⚠️ 缺文件照旧抛 ``FileNotFoundError``（fail closed）—— 删掉任何一个候选
        # 都等于让那一版页面**静默**变成认不出，必须当场炸。
        activity_page_shell=(
            load_template(str(navigation / "activity_page_shell.png")),
            load_template(str(navigation / "activity_page_shell_updated.png")),
        ),
        activity_more_selected=load_template(
            str(navigation / "activity_more_selected.png")
        ),
        activity_more_selected_white=load_template(
            str(navigation / "activity_more_selected.png")
        ),
        activity_more_text_white=load_template(
            str(navigation / "activity_more_text_white.png")
        ),
        activity_web_entry=load_template(
            str(navigation / "activity_web_entry.png")
        ),
        web_activity_gate=load_template(str(navigation / "web_activity_gate.png")),
        web_community=load_template(str(navigation / "web_community.png")),
        shop_refresh_observer=build_shop_refresh_observer(template_root),
        shared_only=bool(getattr(template_root, "shared_only", False)),
    )


# ---- 活动页左列里「那一行」的三个态（2026-10-18）----
#
# 「更多精彩活动」这一行有两个态，两个态在画面上的**位置相同、长相不同**：
# 未选中 = 灰字（``activity_more``）；选中 = 橙底白字（``activity_more_selected``）。
# 扫描时两个都要认，否则「已经是选中态」会被误当成「这一行不在」。
_ACTIVITY_ROW_ANCHORS = frozenset({"activity_more", "activity_more_selected"})
_ACTIVITY_ROW_SIBLINGS = {
    "activity_more": "activity_more_selected",
    "activity_more_selected": "activity_more",
}
# 「那一行的这个态」代表页面上的哪一态 —— 扫描时用来判断「目标态是不是已经在了」。
_ACTIVITY_ROW_STATE = {
    "activity_more": "activity_menu",
    "activity_more_selected": "activity_web_promo",
}
# 「主锚点认不出 ⇒ 退到它所在分组的标题，点标题下方第一行」（2026-11-22）。
#
# 为什么需要：新版活动页那一行有**两种态** —— 选中是蓝底白字（白字模板能认），
# 未选中是**浅底灰字**：白掩膜不认灰字，原样模板又是旧版米黄底 ⇒ 两态都认不出。
# 而用户的要求是「不管进去停在哪一项，都要能找到更多精彩活动」。
# 灰字没有可靠的跨背景口径，所以换一个稳定的锚：**分组结构**。
# 「网页活动入口」是那一组的分组标题（蓝字），它下方第一行永远是「更多精彩活动」。
# 实测 10-30 列表页：标题中心 y=172、那一行白字中心 y=280 ⇒ 偏移 +108。
#
# ⚠️ 兜底只在**扫完两个方向仍没找到**时用（见 ``_scan_activity_column``），
# 正常帧不会走到；走错也只是切换了左列的选中项，不会打开别的东西。
_ACTIVITY_ROW_FALLBACKS = {
    "activity_more": ("activity_web_entry", (0, 108)),
}
# ⚠️ 「原样不过阈 → 再用两端低通补一次」的锚点名单**只有一份**，放在
# ``core/matcher.SMOOTH_FALLBACK_ANCHORS``（导航 / 路线 / 诊断三层共用同一把尺子）。
#
# 为什么是名单制而不是全开：低通会连带抬高冒牌货的分数，开在哪一颗上，
# 就必须用全库夹具证明那一颗「不漏真页、不放冒牌」。
#
# 2026-11-01 实测（308 张夹具，真值 = 现行原样口径的判定结果）：
#   * ``lobby_arena``：原样 0.794（阈 0.82 不过）→ 低通 0.858；翻转数 0
#   * ``arena_ready``：原样 0.841（阈 0.88 不过）→ 低通 0.949；翻转数 0
#   * ``lobby_battle`` 保持在名单之外。带 EVENT 角标的外观有单独的字样与位置验证。


class Epic7Navigator:
    """Return to the lobby, then follow a verified mode-specific route."""

    _BACK_RETRY_SECONDS = 15
    # 「点一次、验收一次」的验收窗口：点完导航锚点后等这么久，如果还停在来源页上，
    # 就认定这一下点击没有生效，立刻交给外层提前重试，而不是把整个转场窗口
    # （transition_frames=90，实测约 92 秒）干等完、再点一次**同样的坐标**。
    # 取值依据：实机成功转场约 4 秒（epic7_shop_refresh.log 2026-09-10
    # 19:33:37 点击 → 19:33:41 转场确认），取 8 秒留 2 倍余量。
    _CLICK_VERIFY_SECONDS = 8.0
    # 「受控返回」没效果时改用的页内返回箭头门槛。
    # 实测 176 张 1982×1132 夹具（runtime_logs/_probe_back_arrow.py）：
    # 真有箭头的页面大多 0.99+，深层页面偏低但仍属同源控件
    # （远征主页 0.8999 / 支线故事 0.8949 / 远征难度选择 0.7760）；
    # 没有箭头的页面最高只有 0.5278（局内战斗）、大厅 0.41、退出框 0.41。
    # 取 0.80 落在两者之间：宁可少点一次，也不在没箭头的地方乱点左上角。
    _IN_PAGE_BACK_THRESHOLD = 0.80
    _HERO_DETAIL_TAB_POINT = HERO_INFORMATION_TAB_POINT
    _HERO_DETAIL_TAB_MAX_ATTEMPTS = 4
    _HERO_DETAIL_TAB_RETRY_SECONDS = 2.0
    # 「锚点不在画面里」时，页内扫描最多滑几下（每个方向）。
    #
    # ⚠️ 2026-10-18：这个数**从 ``_SCROLL_RETRY_LIMIT`` 改名而来**，语义也变了 ——
    # 旧的 3 是「总共滚 3 次」，现在是「**每个方向** 3 次」（反方向给 2 倍）。
    # 这是必须的：只给总共 3 次的话，第二个方向分不到额度，等于还是单向扫描。
    _SCAN_LIMIT_PER_DIRECTION = ACTIVITY_SCROLL_LIMIT_PER_DIRECTION

    _REGIONS = {
        "lobby_story": (1450, 220, 480, 200),
        # 抗背景第二形态与原模板同区域，只是换了裁图和比对口径。
        "lobby_story_tight_white": (1450, 220, 480, 200),
        "lobby_arena": (1600, 520, 330, 220),
        "lobby_battle": (1650, 430, 332, 220),
        "lobby_hero": (1400, 980, 180, 130),
        # 装备图标选中态（蓝色高亮+剑盾）。区域按真机实测高亮块 y 263~358 定，
        # 旧值 (0, 200, 130, 140) 下界只到 340，模板放不进正确位置。
        "hero_equipment_tab_active": (0, 235, 155, 150),
        "imprint_button_normal": (1000, 900, 250, 200),
        "exit_title": (650, 400, 700, 280),
        "exit_cancel": (550, 620, 500, 260),
        "exit_title_updated": (650, 400, 700, 280),
        "exit_cancel_updated": (550, 620, 500, 260),
        "arena_mode_title": (0, 35, 350, 180),
        # 竞技场枢纽左侧栏「每周对战奖励」标题；与 evidence/arena.py 同名锚点同区同阈。
        "arena_hub_title": (10, 670, 220, 60),
        "novice_arena": (400, 780, 650, 352),
        "story_back": (0, 40, 120, 120),
        "story_watch": (1450, 930, 470, 202),
        "story_ready": (1450, 930, 470, 202),
        "story_ready_updated": (1450, 930, 470, 202),
        "arena_ready": (700, 900, 520, 232),
        "lobby_shop_entry": SHOP_REFRESH_REGIONS["lobby_shop_entry"],
        "expedition_battle_title": (0, 35, 350, 180),
        "expedition_season_tab": (250, 140, 500, 200),
        "expedition_season_active": (250, 140, 500, 200),
        # 「一般」标签条那一格：x 105..345、y 175..265（左右各留 5px 余量）。
        # 区域比「赛季」那两个窄，是因为它本身就是要把**左边这一格**抠出来。
        "battle_general_tab": (100, 165, 250, 105),
        # 与 ``battle_general_tab`` **同区域**：同一枚「一般」标签的两个态在同一格里
        # 取值，实测两态互斥（一般页：选中态 1.0000 / 未选中态 0.3532；第三页：
        # 选中态 0.5259 / 未选中态 0.8185）。
        "battle_general_active": (100, 165, 250, 105),
        # 赛季页那排卡片会随赛季换序：上赛季是「战术档案/远征队/考验殿堂」，
        # 远征队居中；2026-09-17 新赛季多了一张「星座考验」，远征队被挤到最右。
        # 原先区域 (850,240,500,260) 只罩住中间那张卡，远征队右移后只拿 0.4395
        # （实机帧 runtime_diagnostics/epic7_expedition/20260917_185800）→ 赛季页整页
        # 认不出来 → 落到「未知画面唤醒」点屏幕中央，而那正好压在新中间的卡上，
        # 表现为「点了中间那张卡」。改为覆盖整行卡片，按「远征队」这个名字模板
        # 命中哪里就点哪里，与卡片在第几号位无关。
        # 实测三张卡标题对该模板的分数：远征队 0.9541 / 战术档案 0.3476 /
        # 星座考验 0.3258（上赛季夹具仍为 1.0000），故放宽区域不会误点别的卡。
        #
        # ⚠️ 2026-10-08：本锚点**已降级为纯点击目标**，不再参与 ``observe()`` 判页。
        # 原因是卡片内容会随赛季阶段变（那次换成了「暗影情报商人委托」，分数掉到
        # 0.4734），把它绑进页面判据会让**整个赛季页**认不出来。判页改用页面骨架
        # （``expedition_battle_title`` + ``expedition_season_active``），详见
        # ``observe()`` 里那段说明。使用方只剩 ``modes.py`` 的
        # ``NavigationStep(..., anchor="expedition_entry")``。
        "expedition_entry": (400, 240, 1580, 260),
        "expedition_home": (1400, 880, 582, 252),
        # ⚠️ 搜索框必须比模板**宽**，否则匹配退化成"逐像素对齐"（2026-11-03 实测）。
        # 这里模板正好 215x120、原搜索框也是 215x120 ⇒ 只能贴在左上角比一次，
        # 拿到 0.8001（阈 0.82）差一点点；而同一个模板全屏能拿到 0.9805 @(1805,440)。
        # 放宽到 400x220 让它在框内能滑到最佳位置，两端（模拟器/PC）都覆盖。
        "lobby_side_story": (1700, 380, 215, 120),
        "side_story_special_book": (1520, 900, 385, 110),
        "special_book_episode": (790, 995, 500, 110),
        "episode_adventure": (1595, 945, 338, 187),
        "fodder_stage_title": (850, 760, 225, 90),
        "fodder_prepare_battle": (1365, 990, 385, 120),
        # 大厅底部「骑士团」盾牌图标。⚠️ 它其实是**大厅常驻控件**：185 张夹具
        # 里每张大厅页都在同一个位置以 0.86~0.96 命中（压暗到 55% 亮度仍 0.9643，
        # 见 runtime_logs/_wb_probe_nav.py）。也就是说它只能拿来「定位点击点」，
        # 不能拿来判「现在是哪一页」—— 判页要看世界首领战图标。
        "lobby_knights": (1150, 960, 420, 150),
        # ---- 快捷菜单（2026-10-04）----
        # 大厅右上那颗蓝四格（开菜单）。区域只罩住**那颗图标**——它是个
        # **全局常驻控件**（几乎每页右上角都有，全库 218 张里 133 张命中），
        # 所以它**不能判页**，只作**点击目标**（每页都在同一位置，点它都能开菜单）。
        # 实测大厅类帧 0.9668~1.0000、非大厅/菜单已开 0.22~0.28 ⇒ 0.82 门槛余量充足。
        "lobby_quick_menu_button": (1795, 55, 190, 110),
        # 菜单第 1 行最右「英雄」。区域只罩那一格（含少量余量），避免蹭到相邻的「图鉴」。
        # 实测：菜单帧 0.9983~0.9987、全库次高 0.4097 ⇒ 余量 0.59。
        "quick_menu_hero": (1745, 200, 150, 130),
        # 菜单第 3 行中间「骑士团」。实测菜单帧 0.9970~0.9973、全库次高 0.4401 ⇒ 余量 0.56。
        # ⚠️ 下沿从 670 放到 690：格子下方的「骑士团」三字（白字候选）落在 y 650~677，
        # 原下沿把它切掉 7px，白字候选只能拿 0.125。放宽后原样分与落点**一字不变**
        # （0.9970 @(1591,584)），因为只是多了下方一片空白。
        "quick_menu_knights": (1555, 550, 150, 140),
        # 菜单第 4 行第 1 个「成就」。区域只罩那一格（模板 52x78 + 一圈余量），
        # 不蹭左边的大厅底图、也不去够右边「英雄休息室」。
        "achievement_entry": (1395, 750, 90, 100),
        # 成就页左上角「成就」标题。区域比两个字大一圈给抗锯齿留余量。
        "achievement_page_title": (55, 50, 210, 95),
        # 快捷菜单第 2 行中间「宠物小屋」。区域只罩这一格（y 360~515），
        # 不碰第 4 行中间「英雄休息室」（y 750~850）。
        # ⚠️ 下沿从 500 放到 515：格子下方的「宠物小屋」四字落在 y 476~503，
        # 原下沿切掉 3px，白字候选只能拿 0.119。放宽后原样分与落点不变（0.9993 @(1570,385)）。
        "pet_house_entry": (1540, 360, 160, 155),
        # 宠物小屋左上「宠物小屋」四字，避开返回箭头与会变的 FPS 数字。
        "pet_house_page_title": HOUSE_TITLE.region,
        "pet_house_adopt_button": HOUSE_ADOPT_BUTTON.region,
        # 快捷菜单第 3 行第 3 列「钢铁工坊」。这一格上方是「招募」、左边是「骑士团」，
        # 所以区域纵向从 y=555 起、只罩一格。
        "craft_workshop_entry": (1750, 555, 130, 145),
        # 制作装备页左侧竖排第 1 个图标（蓝底高亮）。整条竖排从 y=160 起，
        # 这里只罩第一格，避免蹭到第二个（提炼）那一格。
        "craft_home_tab": (10, 160, 120, 120),
        # 骑士团主页的「世界首领战」入口图标（骷髅盾牌）。排他性实测：本页 0.9890，
        # 跨页最高 0.4210（远征海报）。
        "worldboss_entry": KNIGHTS_ENTRY_REGION,
        # 世界首领战主页右下角「选择队伍」按钮。⚠️ 这里复用 evidence/world_boss.py
        # 的锚点图（不是 navigation 目录下的第二份），避免同一个控件维护两份模板。
        "lobby_worldboss_select_team": WORLD_BOSS_REGIONS["select_team_button"],
        # 大厅左侧竖排菜单最上面那个「圣域」文字标签。区域只罩住那一行 ——
        # 实测真机点 (84, 318) 能进圣域主页，命中框中心落在 (84, 314) 附近。
        # ⚠️ 它同时也是**进入圣域**这个动作的点击目标（``_transition`` 用命中框中心点）。
        # 左侧菜单整条扫描带：账号缺少「光辉里程碑」时这颗入口上移约 90px。
        "lobby_sanctuary": LEFT_MENU_REGION,
        # 圣域主页右侧第一行「精灵之森」：**只给 ``observe()`` 判页用**，不是点击目标
        # （点它是 ``sanctuary.py`` 状态机的事）。复用 evidence 那边的区域定义。
        "sanctuary_forest_row": SANCTUARY_REGIONS["forest_row"],
        "tower_home": TOWER_REGIONS["home_enter"],
        # ---- 社区签到路线（2026-10-06）----
        # 大厅左侧竖排最后一个「活动」入口。区域留得比控件大一圈（图标 y 754~812、
        # 「活动」二字 y 826~838 ⇒ 控件占 ~75..845），给大厅动画/节日装饰留余量。
        # ⚠️ 它**同时**是「进入活动」这个动作的点击目标（``_transition`` 用命中框中心）。
        "lobby_activity": LEFT_MENU_REGION,
        # **活动页的页面骨架**（2026-10-18 立）—— ``activity_menu`` / ``activity_web_promo``
        # 现在**只靠它**认页，与列表滚到哪儿完全无关。
        #
        # 区域必须**同时容下两版模板**（所以比单版时高得多）：
        #   旧版 380x45 落在 (0,130) ⇒ 需要 y 130~175；
        #   新版 330x60 落在 (15,72) ⇒ 需要 y 72~132。
        # 取 y 66~187 一条带，两版都放得下。
        #
        # ⚠️ 区域变高之后**必须复扫**，否则就是「用放宽搜索范围换绿」：
        # 2026-10-30 扫 550 张 1132x1982 横屏帧，两个模板过阈的**全部是活动页**
        # （旧 8 张 / 新 10 张），其余帧最高 0.7001（``shop_refresh``）。
        # 阈值仍 0.90（正样本最低 0.8957 落在**另一个候选**上，它由旧模板接管）。
        "activity_page_shell": (0, 66, 400, 121),
        # 「活动」页左列表那一列 —— **点击目标的搜索带，不再是判据**。
        #
        # 三次漂移史（10-06 y=425 / 10-07 y=686 / 10-18 y=258）证明这一行的位置
        # 没有上界：游戏**记得上次点了哪个活动**，列表就停在那一个附近，于是它
        # 既会被上方新活动挤下去、也会因为上方变空而漂上来。
        # ⇒ 2026-10-18 起不再靠区域兜它：先由 ``activity_page_shell`` 确认
        # 「我在活动页」，再交给 ``_scan_activity_column`` **上下扫**
        # （``activity_column.py``），区域只管"扫到之后在哪一带里认"。
        #
        # 安全性实测（2026-10-18，全库 **440 张横屏帧**扫 y 150~320 这条争议窄条）：
        # 区域内过阈的**只有 4 张，且是同一张画面**（当天 12:17 的活动页，被存成
        # 诊断图/current/退出帧四份，0.9959 @ y=258）；其余 436 张**全在 0.20 以下**。
        # 点击点仍取**命中框中心**（`_locate`），所以位置随行浮动不影响点击。
        "activity_more": (0, 150, 420, 1000),
        # 新版那一行的白字、以及「网页活动入口」分组标题 —— 都在同一条左列带里找。
        # 白字模板属于**选中态**，所以与 ``activity_more_selected`` 同界；
        # 分组标题只服务兜底定位，不是判据（见 ``NavigationTemplates`` 上的说明）。
        "activity_more_text_white": (0, 150, 420, 1000),
        "activity_web_entry": (0, 150, 470, 1000),
        # 「更多精彩活动」**选中态**那一行的白字。区域与 ``activity_more`` 共用同一块
        # 搜索带（两态必须同界，否则会造出「这一态判得出、那一态判不出」的裂缝）。
        #
        # 位置漂移同样实测过：10-06 落 y=443、10-07 落 y=726（差 283px、往下），
        # 10-18 未选中态落 y=258（往上）。所以上界跟 ``activity_more`` 一起放到 150。
        # 安全性实测（2026-10-18，440 张横屏帧扫 y 150~320）：**0 张过阈**，
        # 该窄条最高只有 0.1848。更早一次（369 张横屏帧，y 300~1150）过阈 6 张
        # 全是选中态帧、次高 0.3732。
        "activity_more_selected": (0, 150, 420, 1000),
        # 「前往活动页」按钮右下角那一段（只裁了光晕盖不到的部分）。
        # 按钮整块约 x 1580~1770 / y 960~1020，这里把区域放宽到 420x140。
        # ⚠️ **它只当点击目标、不当判据** —— 光球会滑动，同一位置跨帧 1.0000→0.7282，
        # 当判据会把整页判成 ``unknown``（2026-10-07 实跑就是这样失败的）。
        # 判「选中没选中」请用 ``activity_more_selected``。
        "web_activity_gate": (1500, 920, 420, 140),
        # 「网页活动列表」页右侧那一列按钮。「游戏社区」文字实测 x 1620~1732 /
        # y 245~267，区域罩住整列宽度以容纳左右留白。
        # ⚠️ 同上，**未复验**。
        "web_community": (1540, 180, 400, 160),
    }
    # 锚点的点击点相对命中框中心的偏移。
    # ``lobby_story`` 走 ``templates`` 上那份（见 ``_click_offset``），这里的同名条目只为
    # 与历史写法一致而留着；``lobby_arena`` 用这里的。
    _CLICK_OFFSETS = {"lobby_story": (45, -14), "lobby_arena": (0, -12)}

    @classmethod
    def _assert_anchor_templates(cls, templates: NavigationTemplates) -> None:
        """登记在 ``_REGIONS`` 里的判据锚点必须都有模板，缺了当场报错。

        ``_REGIONS`` 的每个键都是 ``observe()`` / ``_transition`` 用来**认页**的
        锚点。锚点模板一旦缺失，判据不会报错、只会**静默消失**：页面认不出来，
        日志上退化成「未知画面」，看不出任何异常，直到游戏改版才暴露
        （2026-10-03 装备子页 ``hero_equipment_tab_active`` 就是这么丢的）。

        所以这里 fail closed：宁可开跑前起不来，也不要带着一个悄悄失效的判据
        跑到真机上。同一个取向见 ``docs/TRANSITION_CONTRACTS.md`` 原则 4 ——
        那条只管**危险动作**的关键模板，这里更严：**所有**判据锚点都不许缺。
        """
        missing = []
        for extra_names in EXTRA_WHITE_CANDIDATES.values():
            for extra_name in extra_names:
                value = getattr(templates, extra_name, None)
                if value is None or (isinstance(value, tuple) and not value):
                    missing.append(extra_name)
        for anchor in cls._REGIONS:
            value = getattr(templates, anchor, None)
            # None = 没加载；空元组 = 候选图一张都没有。两者都是「判据不存在」。
            if value is None or (isinstance(value, tuple) and not value):
                missing.append(anchor)
        if missing:
            raise ValueError(
                "导航判据锚点缺少模板（该判据会静默失效）：" + "、".join(sorted(missing))
            )

    def __init__(
        self,
        templates: NavigationTemplates,
        runtime: Runtime,
        *,
        sleep: Callable[[float], None] = default_sleep,
        poll_seconds: float = 0.5,
        transition_frames: int = 90,
        template_root: Path | None = None,
        arena_opponent_source: str = "player",
    ) -> None:
        self.templates = templates
        # 进竞技场时若游戏记住了上次页签、落在非对战页上，按这个选项切回：
        # ``player`` → 交战对手，``npc`` → NPC 对战。默认与路线选项默认值一致。
        self.arena_opponent_source = arena_opponent_source
        # 「支线故事」入口的搜索框用放宽后的那一版（2026-12-02 两端共用）：
        # 宽一点的框只是「给全」，不改变谁被选中；模拟器夹具仍命中同一处。
        self._REGIONS = {
            **self._REGIONS,
            "lobby_side_story": (1600, 350, 400, 220),
        }
        # 开跑前先确认判据锚点都在。放在构造期而不是 ``observe()`` 里，
        # 是因为「判据缺失」是配置故障，应该在启动时立刻暴露。
        self._assert_anchor_templates(templates)
        self.runtime = runtime
        # 平台差异只在最上游注入一次（``main`` 传进来的模板根已经会按平台挑图）。
        # 不传就用模块级默认根 —— 测试替身与离线脚本走这条路。
        self._template_root = (
            resolve_template_dir(TEMPLATE_ROOT)
            if template_root is None
            else template_root
        )
        # 只有模拟器基线一套阈值；平台差异收敛到图片（templates/**/pc/*.png）。
        self._story_thresholds = STORY_THRESHOLDS
        self._arena_thresholds = ARENA_THRESHOLDS
        self.sleep = sleep
        self.now = runtime.now
        self.poll_seconds = poll_seconds
        self.transition_frames = transition_frames
        self.unknown_screen_wake = UnknownScreenWake(runtime)
        # 大厅观赏模式唤醒：只在「等大厅」上下文启用，有界（2 次），点完由本层
        # 正常的 observe 链路验收是否恢复 UI。与 unknown_screen_wake 分开持有状态。
        self.lobby_spectator_wake = LobbySpectatorWake(runtime)
        # 上一次页内扫描实际滑了几下（只用来把失败文案写成人话：
        # 「已经在页内上下扫过 N 屏，仍不在画面里」）。
        self._scan_swipes_done = 0
        # 「回家」用的那套模板（v2）。懒构建：大部分路线压根不回家，别白读 10 张图。
        self._home_return_templates: Optional[HomeReturnTemplates] = None

    def _locate(self, screen: np.ndarray, name: str, threshold: float = 0.82) -> Optional[Match]:
        """在锚点区域内找到过阈的匹配。

        一个锚点可以登记多个候选模板（``NavigationTemplates`` 里那类字段是
        ``tuple[np.ndarray, ...]``）—— 典型是大厅「秘密商店」入口：它有时会挂
        「未读新内容」的红 N 角标，和干净模板的相似度只有 ~0.81（门槛 0.82）。
        多条候选之间任一过阈即算命中，命中取过阈候选里分数最高的那个。

        原样候选全部不过阈时，才轮到 ``EXTRA_WHITE_CANDIDATES`` 里登记的白字文字候选。
        两种口径各有自己的线（原样 0.82 / 白字 0.90），**不拿白字分去和原样分比高低**；
        原样能认出来的画面继续走老路径，判定结果逐字节不变（见 decisions/0012）。

        ``WHITE_MASK_ANCHORS`` 里登记的锚点**整颗**走白掩膜，且门槛以表里那条为准
        （调用点传的 ``threshold`` 对它无效）—— 口径与阈值必须同一个出处。
        """
        masked_threshold = WHITE_MASK_ANCHORS.get(name)
        if masked_threshold is not None:
            threshold = masked_threshold
        candidates = getattr(self.templates, name)
        if isinstance(candidates, np.ndarray):
            candidates = (candidates,)
        best: Optional[Match] = None
        for template in candidates:
            # 走 ``locate_with_fallback``：原样优先，不过阈才用低通补一次。
            # 与竞技场路线、视觉诊断**同一把尺子**，别在这里另写一套。
            # ⚠️ 白字锚点必须走白字口径，且阈值要单定（0.90 而非 0.80）——
            # 两种口径分数不在同一量纲，沿用旧线会把冒牌放进来（项目红线）。
            mode = (
                MATCH_MODE_WHITE_MASK
                if name in WHITE_MASK_ANCHORS
                else MATCH_MODE_RAW
            )
            match = locate_with_fallback(
                name,
                screen,
                template,
                threshold,
                region=self._REGIONS[name],
                reference_size=REFERENCE_SIZE,
                mode=mode,
                text=name in NAV_TEXT_ANCHORS,
            )
            if match is None or match.score < threshold:
                continue
            if best is None or match.score > best.score:
                best = match
        if best is not None:
            return best

        for extra_name in EXTRA_WHITE_CANDIDATES.get(name, ()):
            template = getattr(self.templates, extra_name)
            match = locate_with_fallback(
                extra_name,
                screen,
                template,
                WHITE_TEXT_THRESHOLD,
                region=self._REGIONS[name],
                reference_size=REFERENCE_SIZE,
                mode=MATCH_MODE_WHITE_MASK,
            )
            if match is not None and match.score >= WHITE_TEXT_THRESHOLD:
                # 白字模板的几何中心不等于文字中心（见 ``_WHITE_TEXT_CENTER_FIX``），
                # 这里把 center 校到文字中心，点击点才不会落到字的边上。
                fix = _WHITE_TEXT_CENTER_FIX.get(extra_name)
                if fix is not None:
                    match = Match(
                        center=(match.center[0] + fix[0], match.center[1] + fix[1]),
                        score=match.score,
                        scale=match.scale,
                    )
                return match
        if name == "lobby_side_story":
            region = (1680, 380, 250, 130)
            template = self.templates.lobby_side_story
            match = find_best_template(screen, template, region, REFERENCE_SIZE)
            if match is not None and match.score >= 0.77:
                return corroborate_text_candidate(screen, template, region, "支线故事", REFERENCE_SIZE, match)
        if name == "lobby_battle":
            match = find_best_template(
                screen, self.templates.lobby_battle, (1750, 517, 145, 56),
                REFERENCE_SIZE, mode=MATCH_MODE_SMOOTH,
            )
            if match is not None and match.score >= threshold:
                badge = find_exact_text(screen, (1750, 465, 130, 54), "EVENT", REFERENCE_SIZE)
                if badge is not None and abs(match.center[0] - badge.center[0]) <= 20 * screen.shape[1] / REFERENCE_SIZE[0]:
                    return match
        if name == "lobby_sanctuary":
            return confirm_text_template(
                screen, self.templates.lobby_sanctuary, (18, 300, 145, 90), "圣域", REFERENCE_SIZE,
            )
        if name == "expedition_entry":
            return confirm_text_template(
                screen, self.templates.expedition_entry, self._REGIONS[name],
                "远征队", REFERENCE_SIZE, threshold=threshold, white_text=True,
            )
        if name == "battle_general_tab" and (
            self._locate(screen, "expedition_battle_title") is not None
            and self._locate(screen, "expedition_season_active") is not None
            and self._locate(screen, "battle_general_active") is None
        ):
            return find_exact_text(screen, (145, 210, 115, 45), "一般", REFERENCE_SIZE)
        return None

    def _click_offset(self, anchor: str) -> tuple[int, int]:
        if anchor == "lobby_story":
            return self.templates.lobby_story_click_offset
        return self._CLICK_OFFSETS.get(anchor, (0, 0))

    def observe(self, screen: np.ndarray) -> PageObservation:
        observation = self._observe_page(screen)
        tracker = getattr(self.runtime, "vision_tracker", None)
        if tracker is not None:
            def measure(frame: np.ndarray):
                from auto_game_unified.games.epic7.vision_calibration import LobbyCalibration
                return LobbyCalibration.from_navigation(self.templates).measure(
                    frame, foreground_is_lobby=True,
                )
            if tracker.observe_page(observation.name, screen, measure):
                profile = tracker.session.profile
                self.runtime.log(
                    f"视觉会话标定={tracker.status} 尺度={profile.scale if profile else 'unknown'} "
                    f"次数={tracker.attempts} 策略=旁路"
                )
        return observation

    def _observe_page(self, screen: np.ndarray) -> PageObservation:
        if not valid_game_frame(screen):
            return PageObservation("invalid", 0.0)

        popup_close = find_friendship_points_popup_close(
            screen,
            self.templates.friendship_points_title,
            self.templates.friendship_points_close,
        )
        if popup_close is not None:
            return PageObservation("friendship_points_popup", popup_close.score)

        # 骑士团签到达成度奖励弹窗（**每天第一次进骑士团**才出现）。
        # ⚠️ 必须排在 worldboss_entry 判定**之前**：这个弹窗盖在骑士团主页上，
        # 实测把 ``worldboss_entry`` 从 0.9890 压到 **0.4477**（低于 0.85 门槛），
        # 所以弹窗开着时底下那一页**认不出来**。必须让 observe 先报出「这是签到弹窗」，
        # 好让 Epic7GlobalPopupGuard 把它点掉，然后才会露出骑士团主页。
        signin_close = find_knights_signin_close(
            screen,
            self.templates.knights_signin_title,
            self.templates.knights_signin_close,
        )
        if signin_close is not None:
            return PageObservation("knights_signin_popup", signin_close.score)

        # 「领取支援物品」弹窗（进骑士团时团员赠送的支援资源到账）。
        # 与签到弹窗同理，盖在骑士团主页上、压暗底页锚点，必须先报出来让守卫点掉。
        gift_close = find_gift_support_close(
            screen,
            self.templates.gift_support_title,
            self.templates.gift_support_close,
        )
        if gift_close is not None:
            return PageObservation("gift_support_popup", gift_close.score)

        # 「获得每周骑士团点数奖励」弹窗（每周一骑士团点数结算时弹出）。
        # 与签到/支援弹窗同理，盖在骑士团主页上、压暗底页锚点，必须先报出来让守卫点掉。
        weekly_reward_close = find_knights_weekly_reward_close(
            screen,
            self.templates.knights_weekly_reward_title,
            self.templates.knights_weekly_reward_close,
        )
        if weekly_reward_close is not None:
            return PageObservation(
                "knights_weekly_reward_popup", weekly_reward_close.score
            )

        # 「世界首领辅助队伍奖励」弹窗（同僚团员借了你的辅助队伍并拿到奖励后，
        # **进世界首领战主页时**弹出）。与上面三个骑士团弹窗同形同理由：它把底页
        # 压暗，「选择队伍」那颗按钮直接认不出来 ⇒ 整页 unknown。
        # ⚠️ 必须排在 ``worldboss_entry`` / ``lobby_worldboss_select_team`` 判定**之前** ——
        # 2026-10-19 08:11 那次导航转场就是栽在「弹窗开着、底页认不出、一直 unknown」
        # 上，一路等到 08:12:44 报 `骑士团主页 → worldboss_home 失败`。
        # 报出页名是为了让 ``Epic7GlobalPopupGuard`` 把它点掉（守卫在 ``runtime.capture``
        # 里跑，见 ``main.py`` 的装配），从而露出底下的世界首领战主页。
        support_reward_close = find_worldboss_support_reward_close(
            screen,
            self.templates.worldboss_support_reward_title,
            self.templates.worldboss_support_reward_close,
        )
        if support_reward_close is not None:
            return PageObservation(
                "worldboss_support_reward_popup", support_reward_close.score
            )

        # 「段位升级奖励」弹窗（2026-10-20）。竞技场打完一局、点掉「段位提升」之后
        # **紧接着**弹出来的第二层，只在首次升至某段位时出现一次。
        #
        # ⚠️ 必须排在 ``arena_rank_promotion`` 判定**之前**：这一页上那颗「确认」按钮
        # 仍在（实测 0.999），只是被弹窗压暗了；段位提升的判据要「箭头 + 确认」两个都中，
        # 箭头已经消失 ⇒ 本来也不会误判成段位提升，但把更具体的一页放前面，
        # 日志里报出来的就是「段位升级奖励弹窗」而不是「未知画面」。
        reward_close = find_arena_rank_reward_close(
            screen,
            self.templates.arena_rank_reward_title,
            self.templates.arena_rank_reward_close,
            shared_only=self.templates.shared_only,
        )
        if reward_close is not None:
            return PageObservation("arena_rank_reward_popup", reward_close.score)

        rank_confirm = find_rank_promotion_confirm(
            screen,
            self.templates.arena_rank_promotion_arrow,
            self.templates.arena_rank_confirm,
            ARENA_RANK_CONFIRM_THRESHOLD,
            shared_only=self.templates.shared_only,
        )
        if rank_confirm is not None:
            return PageObservation("arena_rank_promotion", rank_confirm.score)

        exit_title = self._locate(screen, "exit_title", 0.90)
        exit_cancel = self._locate(screen, "exit_cancel")
        if exit_title and exit_cancel:
            return PageObservation("exit_dialog", min(exit_title.score, exit_cancel.score))
        exit_title_updated = self._locate(screen, "exit_title_updated", 0.90)
        exit_cancel_updated = self._locate(screen, "exit_cancel_updated")
        if exit_title_updated and exit_cancel_updated:
            return PageObservation(
                "exit_dialog",
                min(exit_title_updated.score, exit_cancel_updated.score),
            )

        story_skip_confirm = find_story_skip_confirm(
            screen,
            self.templates.story_skip_confirm,
            self._story_thresholds["skip_confirm"],
        )
        if story_skip_confirm is not None:
            return PageObservation("story_skip_confirm", story_skip_confirm.score)
        story_skip = find_story_skip_button(
            screen,
            self.templates.story_skip,
            self._story_thresholds["skip"],
        )
        if story_skip is not None:
            return PageObservation("story_playing", story_skip.score)

        # 快捷菜单（右上角蓝四格打开的那层浮层，2026-10-04 新增）。
        #
        # ⚠️ **必须排在下面所有「底页判据」之前**。菜单是**盖在底页上的浮层**：
        # 打开时底下那一页（大厅 / 骑士团…）的锚点**还看得见**（只是被压暗），
        # 而模板匹配对压暗不敏感 —— 排在后面就会被判成「已在大厅」提前收工
        # （迷宫那边写着同一条教训：「``quick_menu`` 排在 ``lobby`` 前面」）。
        #
        # 排在弹窗**之后**：弹窗是模态的，盖在菜单上时得先让守卫点掉它。
        #
        # 判据 = **菜单里两个入口图标同时命中**（「与大厅同一套双锚点做法」）。
        #
        # ⚠️ 这里**刻意不用**那块大网格 ``quick_menu_grid_top``：它罩住整片菜单底图，
        # 对**底页不同 / 节日装饰浮层**敏感。实测三张菜单帧上它给出
        # ``1.0000 / 0.9978 / **0.7987**``（第三张是 `pet_gift` 帧，画面上有一份
        # 节日礼物装饰盖在菜单区）—— **0.7987 掉在 0.82 门槛之下**，那一帧就认不出菜单了。
        # 而两个图标本身在三张帧上分别是 ``0.9983+ / 0.9970+``，**最低 0.997**，干净得多。
        # 它们本身也是**菜单专属**（全库 218 张里各只过阈 3 张菜单帧，次高 0.41/0.44）。
        menu_hero = self._locate(screen, "quick_menu_hero")
        menu_knights = self._locate(screen, "quick_menu_knights")
        if menu_hero and menu_knights:
            return PageObservation(
                "quick_menu", min(menu_hero.score, menu_knights.score)
            )

        # 成就页（2026-11-08）。排在快捷菜单**之后**：菜单开着时两个入口图标
        # （hero / knights）就是身份，这一页不可能同时是菜单。
        # 判据只有左上角「成就」两个字 —— 它与成就路线自己用的 ``page_title``
        # 是**同一张图**（复用，不另存第二份）。
        achievement_title = self._locate(screen, "achievement_page_title")
        if achievement_title is not None:
            return PageObservation("achievement", achievement_title.score)

        # 快捷菜单优先；小屋标题与前景的领养按钮同时可见才确认到达。
        pet_house_title = read_profile_atom(
            screen, HOUSE_TITLE, self.templates.pet_house_page_title,
        ).candidate
        if pet_house_title is not None:
            adopt = read_profile_atom(
                screen, HOUSE_ADOPT_BUTTON, self.templates.pet_house_adopt_button,
            ).candidate
            if adopt is not None:
                return PageObservation("pet_house", pet_house_title.score)

        # 钢铁工坊·制作装备页（2026-11-17）。判据是左侧竖排第 1 格的蓝底高亮态：
        # 左上「钢铁工坊」标题在工坊所有子页都有，区分不了制作 / 强化 / 提炼。
        craft_tab = self._locate(screen, "craft_home_tab")
        if craft_tab is not None:
            return PageObservation("craft_home", craft_tab.score)

        shop_observation = self.templates.shop_refresh_observer.observe(screen)
        if shop_observation.page is ShopPage.SHOP:
            scores = shop_observation.scores or {}
            confidence = min(
                scores.get("shop_title", 0.0),
                scores.get("refresh_button_3", 0.0),
                scores.get("buy_button", 0.0),
            )
            return PageObservation("shop_refresh", confidence)

        # ⚠️ 这三条必须排在 lobby 判定**之前**。骑士团主页和世界首领战主页都在顶部
        # 保留了「世界首领战」标题栏、底部也**没有**大厅那排图标（实测骑士团页
        # lobby_knights 0.3562 / 首领战页 0.4017，而大厅页恒在 0.86~0.96），
        # 所以它们本来就过不了大厅的组合判据，会掉到「未知画面」被点屏幕中央。
        #
        # 判据只用两个排他锚点（跨页扫描见 runtime_logs/_wb_probe_nav.py）：
        #   - worldboss_entry（骑士团主页的「世界首领战」骷髅盾牌）：本页 0.9890，
        #     跨页最高 0.4210；
        #   - 首领战主页右下角按钮：可打时「选择队伍」（本页 1.0000/0.9161，跨页最高
        #     0.4192），未开放/次数用完时换成「管理辅助队伍」（2026-11-09 实跑帧，
        #     旧图只有 0.5107）。两张候选任一过阈即认作 worldboss_home。
        # **两页顶部标题完全相同**（实测都是 1.0000），所以只能靠这两个按钮区分。
        worldboss_entry = self._locate(screen, "worldboss_entry", KNIGHTS_ENTRY_THRESHOLD)
        if worldboss_entry:
            return PageObservation("knights_home", worldboss_entry.score)
        select_team = self._locate(screen, "lobby_worldboss_select_team")
        # 2026-12-02：文字兜底改成两端共用（原先是 PC 专属）。
        if select_team is None:
            select_team = confirm_text_template(
                screen, self.templates.lobby_worldboss_select_team[0],
                self._REGIONS["lobby_worldboss_select_team"], SELECT_TEAM_TEXT, REFERENCE_SIZE,
            )
        if select_team:
            return PageObservation("worldboss_home", select_team.score)

        # 圣域主页（``navigate("sanctuary")`` 的落点）。判据是右侧第一行「精灵之森」的
        # 文字 —— 139 张全库夹具扫下来它只在这一页的这个位置命中（全库最高 0.3569），
        # 大厅上更是只有 0.2411，所以放哪儿都不会跟大厅串。
        #
        # ⚠️ 这一条是**必须的**，不是锦上添花：``_transition`` 靠
        # 「``observe()`` 报出目标页名」才算转场成功（见那里的
        # ``observation.name in targets``）。少了它，「大厅 → 进入圣域」那条转场
        # 会一路等到 92 秒超时、重试 4 次然后报错 —— 表现是「这条路线的导航永远进不去」。
        # 判据本体与实测见 ``evidence/sanctuary.py``。
        sanctuary_home = read_text_backed_atom(
            screen, SANCTUARY_FOREST_ROW, self.templates.sanctuary_forest_row,
        ).candidate
        if sanctuary_home:
            return PageObservation("sanctuary_home", sanctuary_home.score)

        # 两张**不同**模板各带各的阈值，任一过阈即认大厅：
        #   原模板 lobby_story 310×60 / 原样口径 / 0.80（模拟器与旧背景一直走它，结果不变）
        #   紧模板 tight_white 60×170 / 白字口径 / 0.90（只认「Episode」四字，不受底图影响）
        # 不做「取两张的最高分、按一条线判」：两种口径的分数不在同一量纲，
        # 并到一条线上就等于让其中一张按别人的尺子判（项目红线：换口径必须重定阈值）。
        lobby_story = self._locate(screen, "lobby_story", 0.80) or self._locate(
            screen, "lobby_story_tight_white", 0.90
        )
        lobby_arena = self._locate(screen, "lobby_arena")
        lobby_battle = self._locate(screen, "lobby_battle")
        lobby_secondary = max(
            (match for match in (lobby_arena, lobby_battle) if match is not None),
            key=lambda match: match.score,
            default=None,
        )
        if lobby_story and lobby_secondary is None:
            lobby_secondary = self._locate(screen, "lobby_side_story")
        if lobby_story and lobby_secondary:
            return PageObservation(
                "lobby", min(lobby_story.score, lobby_secondary.score)
            )

        expedition_home = self._locate(screen, "expedition_home")
        if expedition_home:
            return PageObservation("expedition_home", expedition_home.score)

        # 月塔主页：右下角「入场」按钮 + 左上角「欧多马顿塔」标题**两维同时满足**。
        # 与远征主页**互斥**（不同页面的不同按钮）；而月光剧场主页右下角也有一枚
        # 同款绿色「入场」按钮（会把 ``home_enter`` 高分吃下），必须用专有标题证伪，
        # 否则月光剧场主页会被误判成月塔主页（2026-11-04 实跑踩到）。
        # 全库扫描见 tests/test_tower_resume.py 与 tests/test_navigation.py。
        tower_home = self._locate(screen, "tower_home")
        if tower_home:
            # 2026-12-02：第二维统一成「精确读标题」——原先模拟器拿 ``tower_home``
            # 自己当第二维，等于没有证伪维度；月光剧场主页那枚同款「入场」按钮
            # 会把它顶成月塔主页。
            tower_title = find_exact_text(
                screen, (0, 230, 500, 125), "欧多马顿塔", REFERENCE_SIZE
            )
            if tower_title is not None:
                return PageObservation("tower_home", tower_home.score)

        # ---- 社区签到路线的活动页三态（2026-10-06 立，2026-10-07 改判据）----
        #
        # ⚠️ 这三条**都排在 ``lobby`` 判定之后**：``lobby_activity`` 在大厅帧上恒为
        # 1.0000，若放在前面会把大厅判成活动页。
        #
        # ⚠️⚠️ **顺序在 2026-10-07 换了，原因是判据本身换了**：
        # 选中态原来靠 ``web_activity_gate``（「前往活动页」按钮）认，而那颗按钮上
        # 有一颗**会滑动的光球** —— 10-06 得 1.0000，10-07 同一位置掉到 **0.7282**
        # ⇒ 过不了阈 ⇒ 选中态在代码里等于「不存在」，导航第二步必然失败关闭。
        # 现在选中态改用 ``activity_more_selected``（那一行的**白字**，不含光球），
        # 实测跨两天 0.8924~1.0000、未选中态只有 0.25~0.34。
        # ⇒ ``web_activity_gate`` **降级为纯点击目标**，不再参与判页。
        #
        # 判据本体与全库扫描见 ``docs/maintenance/community_checkin.md``。
        web_community = self._locate(screen, "web_community")
        if web_community:
            return PageObservation("web_activity_list", web_community.score)

        # ⚠️ 选中态必须**排在未选中态前面**：同一帧上两个锚点实测互斥
        # （未选中帧上选中模板 0.25~0.34、选中帧上未选中模板 0.52），
        # 但真出现边缘帧时「先认出谁」不该靠运气 —— 语义上两态互斥，
        # 顺序只影响可读性；这里按「从外到内」：先网页列表、再选中态、最后未选中态。
        activity_more_selected = self._locate(screen, "activity_more_selected")
        if activity_more_selected:
            return PageObservation("activity_web_promo", activity_more_selected.score)

        activity_more = self._locate(screen, "activity_more")
        if activity_more:
            return PageObservation("activity_menu", activity_more.score)

        # ⚠️⚠️ **2026-10-18：判页从「那一行」换到「页面骨架」**（用户拍板）。
        #
        # 上面那条 ``activity_more`` 留作**快路径**（它只在活动页存在，是最精确的
        # 证据），但它**不能当唯一判据** —— 那一行会随列表滚动上下跑：
        #     10-06 y=425 → 10-07 y=686 → 10-18 y=258
        # 而列表停在哪里由「游戏记得上次点了哪个活动」决定，位置**没有上界**。
        # 拿它当判据的直接后果：那一行一旦滚出视野，**整页判 unknown**，
        # ``_transition`` 连「页面认得出、锚点找不到」这个状态都进不去，
        # 于是"滚一屏再找"的兜底在生产上**永远走不到**（这就是 10-08 踩过的
        # 「判据写好了、生产走不到」）。
        #
        # 现在：只要页面骨架在，活动页就认得出 ⇒ 「找不到入口」变成一个**普通状态**
        # ⇒ 才有资格在后面用扫描去解决（``_scan_activity_column``）。
        #
        # 这也是 ``expedition_entry``（10-08）、``web_activity_gate``（10-07）之后再
        # 一次同一条铁律：**判据必须是页面骨架，不能是"那一步要点的东西"**。
        activity_shell = self._locate(screen, "activity_page_shell", 0.90)
        if activity_shell:
            return PageObservation("activity_menu", activity_shell.score)

        # ⚠️⚠️ **赛季页判据在 2026-10-08 摘掉了 ``expedition_entry``**（见下）。
        #
        # 页面判据只能由**页面骨架**构成：顶栏「战斗」标题 + 「赛季」标签条的选中态。
        # 这两样是赛季页之所以是赛季页的东西，**不随赛季轮换变**。
        #
        # 之前第三个锚点用的是 ``expedition_entry``（模板内容是「远征队」三字 + 骷髅
        # 图标），它的**本职是「进入远征队」那一跳的点击目标**，被顺手塞进页面判据
        # 之后就埋了雷：**那排卡片的内容随赛季阶段变**。2026-10-08 跑到月塔时，
        # 远征卡片已变成「暗影情报商人委托」，该模板掉到 **0.4734**（阈 0.82）⇒ 三缺
        # 一 ⇒ 整页判 ``unknown`` ⇒ 点完「战斗」干等 20 秒、重试 2 轮 ⇒
        # ``RuntimeError: 导航开始前应处于[大厅]``，月塔连自己代码都没跑到就被拦在门外
        # （同一帧上**月塔自己的** ``season_tower_title`` 是 1.0000，满分）。
        #
        # ⇒ ``expedition_entry`` **降级为纯点击目标**（``modes.py`` 的
        # ``NavigationStep.anchor`` 照旧用它），不再参与判页。这与 ``web_activity_gate``
        # 的处理方式一致（也是「选中态改判据、旧锚点降级为纯点击目标」）。
        #
        # 全库正负样本复扫（25 张导航夹具 + 月塔报错实机帧，2026-10-08）：
        #   真·赛季页 → 1.0000 / 0.9772 / 0.9772 / 0.9997（四张全部过阈）
        #   最近负样本 → ``expedition_battle_menu`` 0.6006、``arena_list`` 0.5727
        # 最小分离度 **+0.3772**（0.9772 - 0.6006）。
        expedition_title = self._locate(screen, "expedition_battle_title")
        # ⚠️⚠️ 2026-10-12 起，这一页按「**哪个标签被选中**」分成三页
        # （旧口径是「标题 + 『赛季』未选中」，把第三页也当成了 battle_menu）：
        #
        #   一般选中 -> ``battle_menu``       （迷宫入口在这一页）
        #   赛季选中 -> ``season_menu``       （远征 / 月塔入口在这一页）
        #   都不是   -> ``battle_other_menu`` （第三页；见 ``battle_general_active``）
        #
        # 三态互斥，**但判据强度不一样，所以下面的顺序是有讲究的**（2026-10-13 实测，
        # 四张真机帧：一般页 x2 / 赛季页 / 第三页）：
        #
        #   ``battle_general_active``（一般选中）  一般页 1.0000 / 0.9734，其余 0.2891 / 0.5259
        #   ``expedition_season_active``（赛季选中）赛季页 1.0000，第三页 0.7975、
        #                                          一般页 **0.8129**（离 0.82 只差 0.0071）
        #   ``expedition_season_tab``（赛季未选中）一般页 **0.8975** / 第三页 1.0000、
        #                                          赛季页 0.6006 —— 它只说明「赛季没被选中」，
        #                                          所以在**一般页**上也是过阈的
        #
        # 结论：``battle_general_active`` 必须**第一个**判（它最强、抓得最牢）；第三页那一条
        # 必须排在 ``battle_menu`` **之后**（否则一般页会被它抢走 —— ``season_tab`` 在一般页
        # 0.8975 是过阈的）。两处都靠顺序兜住，不能靠「三态分数天然分开」。
        #
        # ⚠️ 「标题没命中就整块不算」是**等价但更快**的写法：旧代码无条件算下面
        # 三个锚点，而它们的结论全部以标题为与条件，title 为 None 时一个都不会成立。
        if expedition_title is not None:
            general_active = self._locate(screen, "battle_general_active")
            if general_active is not None:
                return PageObservation(
                    "battle_menu",
                    min(expedition_title.score, general_active.score),
                )
            season_active = self._locate(screen, "expedition_season_active")
            if season_active is not None:
                return PageObservation(
                    "season_menu",
                    min(expedition_title.score, season_active.score),
                )
            # ⚠️ 第三页的判据**只用「『赛季』没被选中」这一个骨架条件**，不掺第三个
            # 标签的文字（它会变，见 ``battle_general_active``）。走到这里时
            # 「一般」也已确认没选中，两者合起来正好等价于「停在第三页」。
            # ⚠️ ``expedition_season_tab``（未选中态）在**一般页**上同样过阈
            # （实测 0.8975），所以这一条**必须**排在 ``battle_menu`` 后面。
            season_tab = self._locate(screen, "expedition_season_tab")
            if season_tab is not None:
                return PageObservation(
                    "battle_other_menu",
                    min(expedition_title.score, season_tab.score),
                )

        arena_title = self._locate(screen, "arena_mode_title")
        novice = self._locate(screen, "novice_arena")
        if arena_title and novice:
            return PageObservation("arena_mode", min(arena_title.score, novice.score))

        fodder_stage_title = self._locate(screen, "fodder_stage_title")
        fodder_prepare = self._locate(screen, "fodder_prepare_battle")
        if fodder_stage_title and fodder_prepare:
            return PageObservation(
                "fodder_stage", min(fodder_stage_title.score, fodder_prepare.score)
            )
        fodder_episode = self._locate(screen, "episode_adventure")
        if fodder_episode:
            return PageObservation("fodder_episode_detail", fodder_episode.score)
        fodder_book = self._locate(screen, "special_book_episode")
        if fodder_book:
            return PageObservation("fodder_special_book", fodder_book.score)
        fodder_side_story = self._locate(screen, "side_story_special_book")
        if fodder_side_story:
            return PageObservation("fodder_side_story", fodder_side_story.score)
        side_title = find_exact_text(screen, (85, 60, 220, 72), "支线故事", REFERENCE_SIZE)
        if side_title:
            theater = find_exact_text(screen, (1645, 565, 275, 80), "月光剧场", REFERENCE_SIZE)
            if theater:
                return PageObservation("fodder_side_story", min(side_title.score, theater.score))

        # 装备子页判据。模板缺失的情况已在构造期由 ``_assert_anchor_templates``
        # 拦下，此处不必再判 None（再判一次就是又一次静默降级）。
        hero_equipment = self._locate(screen, "hero_equipment_tab_active", 0.85)
        if hero_equipment:
            return PageObservation("hero_equipment", hero_equipment.score)

        hero_list = self._locate(screen, "imprint_button_normal", 0.78)
        if hero_list and hero_equipment_tab_selected(screen):
            return PageObservation("hero_equipment", hero_list.score)
        if hero_list and hero_information_tab_selected(screen):
            return PageObservation("hero_list", hero_list.score)
        # 选中 3S 满级英雄时刻印按钮置灰（深/浅两种灰），正常模板高分失配；
        # 结构匹配（图标轮廓仍在）+ 饱和度确认置灰状态，同样认定为英雄列表。
        grey_button = self._locate(screen, "imprint_button_normal", 0.50)
        if (
            grey_button
            and imprint_button_saturation(screen) < 90
            and hero_equipment_tab_selected(screen)
        ):
            return PageObservation("hero_equipment", grey_button.score)
        if (
            grey_button
            and imprint_button_saturation(screen) < 90
            and hero_information_tab_selected(screen)
        ):
            return PageObservation("hero_list", grey_button.score)

        story = find_prepare_battle_button(
            screen,
            self.templates.story_ready,
            self.templates.story_ready_updated,
            self._story_thresholds["prepare_battle"],
        )
        if story:
            return PageObservation("story_ready", story.score)
        story_watch = find_watch_story_button(
            screen,
            self.templates.story_watch,
            self._story_thresholds["watch_story"],
        )
        if story_watch:
            return PageObservation("story_ready", story_watch.score)
        arena = self._locate(
            screen,
            "arena_ready",
            self._arena_thresholds["list_ready"],
        )
        if arena:
            return PageObservation("arena_ready", arena.score)
        return PageObservation("unknown", 0.0)

    def _capture(self) -> tuple[np.ndarray, PageObservation]:
        screen = self.runtime.capture()
        if self.runtime.diagnostic_dir is not None:
            self.runtime.save_current_frame(screen)
        observation = self.observe(screen)
        return screen, observation

    def _dismiss_global_popup(
        self, screen: np.ndarray, observation: PageObservation
    ) -> bool:
        if observation.name != "friendship_points_popup":
            if observation.name != "arena_rank_promotion":
                return False
            close = find_rank_promotion_confirm(
                screen,
                self.templates.arena_rank_promotion_arrow,
                self.templates.arena_rank_confirm,
                ARENA_RANK_CONFIRM_THRESHOLD,
                shared_only=self.templates.shared_only,
            )
            action = "确认竞技场段位提升"
        else:
            close = find_friendship_points_popup_close(
                screen,
                self.templates.friendship_points_title,
                self.templates.friendship_points_close,
            )
            action = "关闭辅助英雄友情点数提示"
        if close is None:
            raise RuntimeError(
                f"全局弹窗[{page_label(observation.name)}]缺少必需锚点"
            )
        self.runtime.log(
            f"模式=导航 页面={page_label(observation.name)} "
            f"置信度={close.score:.3f} 动作={action}"
        )
        self.runtime.click(close.center, action)
        return True

    def _recover_story(
        self,
        screen: np.ndarray,
        observation: PageObservation,
        attempts: _StoryRecoveryAttempts,
    ) -> bool:
        if observation.name == "story_playing":
            match = find_story_skip_button(
                screen,
                self.templates.story_skip,
                self._story_thresholds["skip"],
            )
            action = "skip-story-during-navigation"
        elif observation.name == "story_skip_confirm":
            match = find_story_skip_confirm(
                screen,
                self.templates.story_skip_confirm,
                self._story_thresholds["skip_confirm"],
            )
            action = "confirm-story-skip-during-navigation"
        else:
            attempts.action = None
            attempts.clicks = 0
            return False
        if match is None:
            raise RuntimeError(
                f"页面[{page_label(observation.name)}]缺少必需动作锚点"
            )
        if attempts.action != observation.name:
            attempts.action = observation.name
            attempts.clicks = 0
        if attempts.clicks >= 4:
            diagnostic = self._diagnostic(f"{observation.name}_recovery_failed")
            raise RuntimeError(
                f"页面[{page_label(observation.name)}]点击4次后仍未消失；"
                f"已保存诊断 {diagnostic}"
            )
        attempts.clicks += 1
        self.runtime.log(
            f"模式=导航 页面={page_label(observation.name)} 动作={action} "
            f"尝试={attempts.clicks}/4 置信度={match.score:.3f}"
        )
        self.runtime.click(match.center, action)
        return True

    def return_home(
        self,
        *,
        stop_probe: Optional[Callable[[np.ndarray], bool]] = None,
    ) -> np.ndarray:
        """受控返回大厅 —— **实现就是 v2**（``home_return.return_home_v2``）。

        ⚠️ 2026-09-26：老的那套循环（只会按 ESC、认不出就点屏幕中央）已**整段删除**，
        10 条路线现在只有一套回家实现。这里保留方法名与签名，是为了让调用方
        （``main.HomeReturn`` / ``daily_tasks`` / 一众测试替身）**一个字都不用改** ——
        它现在是 v2 的薄封装，负责把**只有导航层才有**的三样能力喂进去：

        - ``observe``：页面身份（v2 靠它做「动作发出去之后回头看生效没有」）；
        - ``dismiss``：清路障（系统弹窗 / 退出确认框 / 剧情演出）；
        - ``stop_probe``：接力钩子（原样转发，语义不变）。

        ⚠️ 不要把这三样改回「v2 自己认一遍」：那等于把判据抄成两份，迟早漂移
        （退出确认框那份更要命 —— 那种框上按 ESC 等于「确认退出游戏」）。
        """
        if self._home_return_templates is None:
            self._home_return_templates = build_home_return_templates(
                self._template_root, self.templates
            )
        story_recovery = _StoryRecoveryAttempts()
        self.lobby_spectator_wake.reset()
        return return_home_v2(
            templates=self._home_return_templates,
            runtime=self.runtime,
            observe=lambda screen: self.observe(screen).name,
            dismiss=lambda screen: self._dismiss_roadblock(screen, story_recovery),
            stop_probe=stop_probe,
            # 黑屏上限沿用本导航器的转场规格（老流程就是 ``transition_frames``）。
            invalid_frame_limit=self.transition_frames,
            sleep=self.sleep,
            poll_seconds=self.poll_seconds,
            spectator_wake=self.lobby_spectator_wake,
        )

    def _dismiss_roadblock(
        self, screen: np.ndarray, story_recovery: _StoryRecoveryAttempts
    ) -> bool:
        """清掉挡在回家路上的东西；返回 True 表示这一帧已经动过手，重新观察。

        三样都是**老流程有、v2 不认识**的：

        1. 系统弹窗（友情点数 / 竞技场段位晋升）—— 点掉它，不然它一直盖着页面；
        2. 剧情演出（播放中 / 跳过确认）—— 跳完，不然一直停在剧情页；
        3. **退出确认框** —— 必须点「取消」。⚠️ 这一条最要命：那种框上按 ESC
           在很多游戏里等同于「确认」，v2 的 ESC 兜底会把游戏**真的退掉**。
        """
        observation = self.observe(screen)
        if self._dismiss_global_popup(screen, observation):
            return True
        if self._recover_story(screen, observation, story_recovery):
            return True
        if observation.name == "exit_dialog":
            cancel = self._locate(screen, "exit_cancel") or self._locate(
                screen, "exit_cancel_updated"
            )
            if cancel is None:
                raise RuntimeError("退出确认框缺少取消按钮锚点")
            self.runtime.click(cancel.center, "取消退出游戏")
            return True
        return False

    def navigate(
        self,
        mode: str,
        *,
        lobby_screen: Optional[np.ndarray] = None,
        already_at: Optional[str] = None,
        plan: Optional[NavigationPlan] = None,
    ) -> None:
        """按路线受控导航：执行这条路线自己声明的 ``NavigationPlan``。

        ⚠️ 本方法**不认识任何具名路线**。2026-09-30 之前它是一张
        ``if mode == "story" / elif mode == "arena" / ...`` 的分派链（约 250 行），
        每加一条路线都要回来改这里；现在链条是数据，声明在
        ``modes.MODE_SPECS[...].navigation_plan`` 里 —— 新增路线**不用再动本文件**。

        ``already_at`` 是「接力」用的入口：表示当前画面**已经**落在导航链的哪个页面上。
        执行器据此跳过「到达那一页」以及它前面的所有步，从下一步接着走（已经站在链条
        末端就等于导航已完成）；跳过的步骤不再点任何东西，但**那一帧会继续被当作后续
        步骤的来源帧**。传本模式白名单之外的页面直接报错，不做静默降级（失败关闭）。
        """
        resolved = plan if plan is not None else _plan_for(mode)
        if already_at is not None and already_at not in resolved.resume_entries:
            raise ValueError(
                f"导航不支持从页面[{already_at}]接力进入模式[{mode}]"
            )
        current = lobby_screen
        start = 0
        if already_at is not None:
            for index, step in enumerate(resolved.steps):
                if already_at in step.targets:
                    start = index + 1
                    break
            else:  # pragma: no cover - 由 NavigationPlan.__post_init__ 的不变式兜住
                raise RuntimeError(
                    f"路线 {mode} 的接力白名单里有 {already_at}，但链条上没有这一步"
                )
            self.runtime.log(
                resolved.resume_log(
                    page=page_label(already_at),
                    terminal=start >= len(resolved.steps),
                )
            )
        for step in resolved.steps[start:]:
            if (
                step.skip_if_observed
                and current is not None
                and self.observe(current).name in step.skip_if_observed
            ):
                # 已经在目的地上了（例：远征停在赛季菜单）：跳过这一步，
                # 但**不换帧** —— 下一步就用这一帧当来源。
                continue
            current = self._transition(
                step.source,
                resolved.transition_target(step),
                step.anchor,
                step.label,
                source_screen=current,
                fixed_point=step.fixed_point,
                scroll_before_retry=step.scroll_before_retry,
            )
        self.runtime.log(resolved.ready_log(MODE_LABELS.get(mode, mode)))

    def _recover_arena_wrong_tab(
        self,
        screen: np.ndarray,
        observation: PageObservation,
        targets: tuple[str, ...],
        attempts: _ArenaTabRecoveryAttempts,
    ) -> bool:
        """进竞技场时游戏记住了上次的非对战页签 ⇒ 按对手来源切回对应页签。

        2026-11-24 现场：从模式选择页点「竞技场」后落在「战斗记录」（右侧菜单
        高亮第三项），没有 `list_ready` 也没有 `novice_arena` ⇒ observe 判 unknown
        ⇒ 只等 3 分钟后报「进入竞技场失败」。这里在转场等待循环里认枢纽页签，
        按路线选项点回「交战对手」或「NPC对战」，让原 `arena_ready` 判据接着验收。

        ⚠️ 只处理「进竞技场」这一步（`arena_ready` 在 targets 里）：其它转场的
        unknown 不许被这里接管。判据是**三者的合取**——枢纽锚点在、两个页签锚点
        都不在；少任何一条都不点，避免对加载中/其它路线的画面乱点。
        两次点不动即报错留诊断，不把失败拖成静默长等。
        """
        if observation.name != "unknown" or "arena_ready" not in targets:
            return False
        if self._locate(screen, "arena_ready", ARENA_THRESHOLDS["list_ready"]) is not None:
            return False
        if self._locate(screen, "novice_arena") is not None:
            return False
        hub = self._locate(
            screen, "arena_hub_title", ARENA_THRESHOLDS["weekly_reward_title"]
        )
        if hub is None:
            return False
        if attempts.clicks >= _ARENA_TAB_RECOVERY_LIMIT:
            diagnostic = self._diagnostic("arena_wrong_tab_recovery_failed")
            raise RuntimeError(
                "竞技场停在非对战页签，按对手来源切换页签两次后仍未回到对手列表；"
                f"已保存诊断 {diagnostic}"
            )
        attempts.clicks += 1
        point = arena_tab_point(self.arena_opponent_source)
        action = "切回竞技场对手页签"
        self.runtime.log(
            f"模式=导航 页面=竞技场枢纽 目标=对手列表 "
            f"状态=停在非对战页签 依据=左侧周奖励标题={hub.score:.4f} "
            f"对手来源={self.arena_opponent_source} "
            f"动作={action} 坐标={point} 尝试={attempts.clicks}/"
            f"{_ARENA_TAB_RECOVERY_LIMIT}"
        )
        self.runtime.click(point, action)
        return True

    def _transition(
        self,
        source: str,
        target: str | tuple[str, ...],
        anchor: str,
        action: str,
        *,
        source_screen: Optional[np.ndarray] = None,
        fixed_point: Optional[tuple[int, int]] = None,
        scroll_before_retry: Optional[str] = None,
    ) -> np.ndarray:
        self.unknown_screen_wake.reset()
        # ⚠️⚠️ **2026-10-18 拆掉了 `_wait_for_page_with_scroll`**，这里只等来源页。
        #
        # 旧写法是「等不到来源页 ⇒ 滚一屏再等」，理由是：活动页第 2 步的**判页锚点
        # 就是这一步要找的那张模板**（``activity_menu`` 由 ``activity_more`` 认），
        # 于是「那一行被挤出视野」的表现不是「页面认得出、锚点找不到」，而是
        # **整页判 unknown** ⇒ 只能靠滚一屏把它滚回来。
        #
        # 那条兜底本身是对的，但它治的是症状：**判据长了腿**。既然现在判页交给
        # ``activity_page_shell``（页面骨架，与列表滚动无关），「页面认不出」就不再
        # 是滚动能解决的问题了（真认不出就是真认不出，滚动帮不上）⇒ 这一层
        # 整层删掉，只保留 `_wait_for_page` 自己那套超时 + 唤醒。
        #
        # 「入口不在画面里」这个**真正的**问题下面单独处理（页内扫描），
        # 而且此时页面是**认得出的**，所以那个分支终于在生产上走得通了。
        source_screen = (
            source_screen if source_screen is not None else self._wait_for_page(source)
        )
        targets = (target,) if isinstance(target, str) else target
        target_label = "/".join(targets)
        retry_reason = f"导航重试 {action}"
        # 「扫完仍找不到 ⇒ 先退一层再试」只做一次（见下面的分支）。
        backed_off = False
        commission_close_at: float | None = None
        for attempt in range(1, 5):
            threshold = 0.80 if anchor == "lobby_story" else 0.82
            if fixed_point is not None:                # ⚠️ **固定坐标点击**：按钮上有会动的元素时，模板定位跨天必然掉出阈
                # （社区路线的「前往活动页」按钮：上面有一颗来回滑动的光球，
                # 跨天从 1.0000 掉到 0.7282 ⇒ 抛「缺少导航锚点」，连点都没点）。
                # 为什么敢用固定坐标：**页面身份这道「眼睛」没有少** —— 本步的
                # ``source`` 与 ``targets`` 验收照旧，点空了目标页不出现 ⇒
                # 按额度重试 ⇒ 失败留诊断，而不是无声跳过。
                offset = self._click_offset(anchor)
                click_point = (fixed_point[0] + offset[0], fixed_point[1] + offset[1])
            else:
                match = self._locate(source_screen, anchor, threshold)
                if match is None:
                    # ⚠️ 传入的 ``source_screen`` 可能是刚回家时的**过渡帧**（大厅还在
                    # 动画 / 未稳定）—— 老 ``return_home`` 会等「连续两帧稳定认出大厅」
                    # 才返回，v2 是「第一帧认出大厅就返回」，于是偶尔会把一个还没稳下来的
                    # 大厅帧交进来。个别锚点（尤其大厅左侧那排入口，常是最后渲染的控件）
                    # 在这种帧上会暂时没过阈，直接判「缺少锚点」会把整条路线打挂，
                    # 而且这个 raise 发生在 ``_enter_mode`` 里、跑在 ``run_mode`` 的
                    # try 之外，连日志和诊断都不会留下，只剩每日任务里一个无声的 ``✗``。
                    # 这里先重新等一帧**稳定的**来源页再认一次（正常帧不会进这个分支）。
                    freeze_before_retry(self.runtime, retry_reason)
                    self.runtime.log(
                        f"模式=导航 页面={page_label(source)} 目标={target_label} "
                        f"动作={action} 重试=重新等待稳定来源页（过渡帧锚点未过阈）"
                    )
                    source_screen = self._wait_for_page(source)
                    match = self._locate(source_screen, anchor, threshold)
                    if match is None and scroll_before_retry is not None:
                        # ⚠️⚠️ **「页面认得出、锚点不在画面里」—— 页内扫描**（2026-10-18 重写）。
                        #
                        # 活动页左列**记得上次点了哪个活动** ⇒ 再进来还停在那一个，
                        # 「更多精彩活动」可能被挤到屏幕外（10-07 挤到 y=686）
                        # 也可能因为上面变空而漂上去（10-18 漂到 y=258）。
                        # 位置**没有上界**，所以不猜、也不放大搜索框 —— 上下扫。
                        #
                        # 扫描是**有界**的：回列表头 ``LIMIT`` 次 + 反方向 ``2 × LIMIT`` 次
                        # （第二段多给一倍，专门用来「先抵消第一段滑出去的距离、
                        # 再从另一头扫回来」⇒ 就算手势方向猜反了也照样扫得完全表）。
                        # 扫完仍然没有 ⇒ 报错收手，**绝不蒙着点**。
                        #
                        # ⚠️ 关键前提（也是这一版最重要的结构变化）：**页面必须是认得出的**。
                        # 判页还挂在那一行上的话，这里根本走不到（整页 unknown）。
                        # 现在判页由页面骨架负责，所以这个分支在生产上真的会被执行到。
                        scanned, match, reached = self._scan_page(
                            scroll_before_retry, anchor, targets, source, action
                        )
                        if reached:
                            # 导航器自己判定「目标态已经达成」—— 比如活动页里那行的
                            # **选中态**已经在了（再点一下反而会取消选中）。
                            # ``_transition`` 不认识具体页面，只负责把这件事转成
                            # 一次**不点击**的成功返回。
                            self.runtime.log(
                                f"模式=导航 页面={page_label(source)} "
                                f"目标={target_label} 动作={action} "
                                f"跳过=目标态已经在了（不需要点）"
                            )
                            retry_recovered(self.runtime, retry_reason)
                            return scanned
                        if match is not None:
                            source_screen = scanned
                    if match is None and scroll_before_retry is not None and not backed_off:
                        # ⚠️⚠️ **扫完两个方向仍不在画面里 ⇒ 先退一层再试一次**（2026-10-30）。
                        #
                        # 现场：活动页现在**不止一种长相**。游戏记得上次点了哪个活动 ⇒
                        # 点「活动」进来可能直接落在**那个活动的详情页**上（左侧整列都是
                        # 它的子项：梅铃 / 与梅铃一起吧！/ 修行者兑换所 …），
                        # 根本没有「更多精彩活动」那一行。
                        #
                        # 判页只靠「‹ 活动」标题条（两个页面都有）⇒ 判成活动页；
                        # 于是这里以为「只是那一行滚出视野了」，上下扫满 9 屏 ——
                        # 而那一行在这一页**不存在**，扫多少次都不会出现。
                        #
                        # 所以先按一次返回（活动详情页的「‹ 活动」= 退回列表首页），
                        # 退完**当场看页面身份**：
                        #   * 还是活动页 ⇒ 两页身份相同，说明退回的很可能就是列表首页，
                        #     **就地再认一次**那一行（不重扫，理由见下）；
                        #   * 变成别的页 ⇒ 说明这一页的上级不是活动列表，立刻报明确错误，
                        #     **不白等 `_wait_for_page` 的超时**（那会让失败原因再次失传）。
                        #
                        # ⚠️ 只做一次（``backed_off``）：再退就退到大厅了，那变成了
                        # 「回家」这件事，不属于本步骤。
                        backed_off = True
                        swipes = getattr(self, "_scan_swipes_done", 0)
                        self.runtime.log(
                            f"模式=导航 页面={page_label(source)} "
                            f"目标={target_label} 动作={action} 锚点={anchor} "
                            "原因=上下扫完仍不在画面里 动作=按返回退一层再试一次"
                        )
                        self.runtime.back()
                        screen_after = None
                        observation_after = None
                        for _ in range(6):
                            self.sleep(self.poll_seconds)
                            screen_after, observation_after = self._capture()
                            if observation_after.name != source:
                                break
                        if observation_after.name != source:
                            raise RuntimeError(
                                f"页面[{page_label(source)}]缺少导航锚点 {anchor}"
                                f"（已经在页内上下扫过 {swipes} 屏，仍不在画面里；"
                                "按一次返回后退到了"
                                f"[{page_label(observation_after.name)}] —— "
                                "这一页很可能**确实没有**这个入口，例如停在某个"
                                "活动的详情页上、它的上级并不是活动列表）"
                            )
                        # 退回后**仍判为活动页** ⇒ 说明退回的很可能就是活动列表首页
                        # （两页的身份都是 ``activity_menu``）。就地再认一次；
                        # 还认不到就收手，**不再扫第二遍** —— 那一行在详情页上根本不存在，
                        # 多扫一轮只是把失败拖长。
                        match = self._locate(screen_after, anchor, threshold)
                        if match is None:
                            raise RuntimeError(
                                f"页面[{page_label(source)}]缺少导航锚点 {anchor}"
                                f"（已经在页内上下扫过 {swipes} 屏，仍不在画面里；"
                                "按一次返回退了一层、仍判为活动页之后，"
                                "那一行还是不出现 —— 这一页很可能**确实没有**这个入口）"
                            )
                        source_screen = screen_after
                    if match is None:
                        swipes = getattr(self, "_scan_swipes_done", 0)
                        raise RuntimeError(
                            f"页面[{page_label(source)}]缺少导航锚点 {anchor}"
                            f"（已经在页内上下扫过 {swipes} 屏，仍不在画面里；"
                            f"这一页很可能**确实没有**这个入口，"
                            f"或者入口被游戏改版搬走了。诊断图已存）"
                        )
                offset = self._click_offset(anchor)
                click_point = (match.center[0] + offset[0], match.center[1] + offset[1])
            self.runtime.log(
                f"模式=导航 页面={page_label(source)} 目标={target_label} "
                f"动作={action} 尝试={attempt}/4"
            )
            self.runtime.click(click_point, action)
            # 「点一次、验收一次」：记住点击时刻，循环里回头比一次页面身份。
            verify_started = self.now()
            stable = StableObservation(required=2)
            story_recovery = _StoryRecoveryAttempts()
            arena_tab_recovery = _ArenaTabRecoveryAttempts()
            hero_detail_tab_clicks = 0
            hero_detail_last_click_at: Optional[float] = None
            hero_detail_wait_logged = False
            hero_equipment_seen = False
            hero_container_logged = False
            # 「来源已离开、目标未到，只等」这一档只记一次日志（否则每轮都刷）。
            transition_wait_logged = False
            last_source: Optional[np.ndarray] = None
            for _ in range(self.transition_frames):
                screen, observation = self._capture()
                is_stable = stable.update(observation.name)
                if is_stable and "season_menu" in targets and observation.name in ("unknown", "season_menu"):
                    notice = find_season_commission_close(screen)
                    if notice is not None:
                        if commission_close_at is None:
                            self.runtime.click(notice.center, "关闭暗影情报商人委托提示")
                            commission_close_at = self.now()
                        elif self.now() - commission_close_at >= self._CLICK_VERIFY_SECONDS:
                            raise SharedNoticeCloseUnconfirmed("暗影情报商人委托提示点击关闭后仍在，已停止输入")
                        stable.reset()
                        self.sleep(self.poll_seconds)
                        continue
                if is_stable and self._dismiss_global_popup(screen, observation):
                    stable.reset()
                    self.sleep(1.0)
                    continue
                if is_stable and self._recover_story(
                    screen, observation, story_recovery
                ):
                    stable.reset()
                    self.sleep(1.0)
                    continue
                if is_stable and self._recover_arena_wrong_tab(
                    screen, observation, targets, arena_tab_recovery
                ):
                    stable.reset()
                    self.sleep(self.poll_seconds)
                    continue
                if is_stable and observation.name == "unknown":
                    wake_result = self.unknown_screen_wake.handle(
                        screen,
                        context=f"导航:{page_label(source)}→{target_label}",
                    )
                    if wake_result is UnknownWakeResult.WAITING:
                        self.sleep(self.poll_seconds)
                        continue
                    # ⚠️ **表 D 第二档：「来源已离开、目标未稳 ⇒ 只等」**。
                    #
                    # 2026-10-07 实测踩到的坑：点「打开网页活动列表」之后那个 H5 要
                    # **29 秒**才加载完（实跑日志 10:50:49 点击 → 10:51:18 才认出来），
                    # 期间是**白屏且画面静止**。而 ``UnknownScreenWake`` 只在
                    # 「画面还在变」时给 ``WAITING``，静止的未知页直接给
                    # ``EXHAUSTED``（= 交还上层按失败收尾）⇒
                    # **一次完全正常的加载被判成「点坏了」**，白等 29 秒还失败。
                    #
                    # 所以这里补一条判据：**点完这一下之后、画面已经认不出来源页了**
                    # （``left_page(source, "unknown")`` 为真）⇒ 来源已离开，
                    # 现在正处在「转场 / 加载中」，**只等**，不许当成失败。
                    #
                    # ⚠️ 为什么不直接看画面变化：转场期间**也可能真的静止**
                    # （转场动画走完、H5 还没画完第一帧就是这个样子）。
                    # 「来源还在」才是「没点中」与「正在加载」的唯一可靠区别。
                    #
                    # ⚠️ 为什么**放在 handle() 之后**而不是之前：``handle()`` 负责
                    # 记账与留诊断帧（那张帧是事后查「当时到底长什么样」的唯一物证）。
                    # 在它之前 ``continue`` 会把诊断帧一起跳过 —— 那正是 2026-09-26
                    # 「不点任何地方」那条护栏要保的东西，不能为了社区这一条路线弄丢。
                    if (
                        wake_result is UnknownWakeResult.EXHAUSTED
                        and verify_started is not None
                        and left_page(source, observation.name)
                    ):
                        if not transition_wait_logged:
                            self.runtime.log(
                                f"模式=导航 页面={page_label(source)} "
                                f"目标={target_label} 动作={action} "
                                "当前=认不出的画面 "
                                "状态=来源已离开、目标未到（转场/加载中）"
                                "动作=只等，不判失败 "
                                f"已等={self.now() - verify_started:.0f}秒"
                            )
                            transition_wait_logged = True
                        self.sleep(self.poll_seconds)
                        continue
                elif is_stable:
                    self.unknown_screen_wake.reset()
                if (
                    is_stable
                    and target == "hero_list"
                    and observation.name in {"hero_equipment", "hero_list"}
                    and not hero_container_logged
                ):
                    subpage = (
                        "英雄装备"
                        if observation.name == "hero_equipment"
                        else "英雄信息"
                    )
                    self.runtime.log(
                        "模式=导航 页面=英雄列表容器 状态=已进入 "
                        f"当前子页={subpage}"
                    )
                    hero_container_logged = True
                if (
                    is_stable
                    and target == "hero_list"
                    and observation.name == "hero_equipment"
                ):
                    information_blue, equipment_blue = hero_tab_blue_pixel_counts(
                        screen
                    )
                    hero_equipment_seen = True
                    if hero_detail_last_click_at is not None:
                        remaining = (
                            self._HERO_DETAIL_TAB_RETRY_SECONDS
                            - (self.now() - hero_detail_last_click_at)
                        )
                        if remaining > 0:
                            if not hero_detail_wait_logged:
                                self.runtime.log(
                                    "模式=导航 当前子页=英雄装备 "
                                    "等待=点击后确认装备页退出 "
                                    f"剩余={remaining:.1f}秒 "
                                    f"信息蓝={information_blue} "
                                    f"装备蓝={equipment_blue}"
                                )
                                hero_detail_wait_logged = True
                            self.sleep(self.poll_seconds)
                            continue
                        self.runtime.log(
                            "模式=导航 离开标志=未满足 "
                            "当前子页=英雄装备 "
                            f"信息蓝={information_blue} "
                            f"装备蓝={equipment_blue}"
                        )
                    if (
                        hero_detail_tab_clicks
                        >= self._HERO_DETAIL_TAB_MAX_ATTEMPTS
                    ):
                        diagnostic = self._diagnostic(
                            "hero_information_tab_entry_failed"
                        )
                        raise RuntimeError(
                            "英雄装备页点击4次后仍未离开；"
                            f"信息蓝={information_blue} "
                            f"装备蓝={equipment_blue}；"
                            f"已保存诊断 {diagnostic}"
                        )
                    hero_detail_tab_clicks += 1
                    self.runtime.log(
                        "模式=导航 进入标志=英雄装备已确认 "
                        f"信息蓝={information_blue} "
                        f"装备蓝={equipment_blue} "
                        "动作=切换英雄信息 "
                        f"尝试={hero_detail_tab_clicks}/"
                        f"{self._HERO_DETAIL_TAB_MAX_ATTEMPTS}"
                    )
                    self.runtime.click(
                        self._HERO_DETAIL_TAB_POINT, "切换英雄信息"
                    )
                    hero_detail_last_click_at = self.now()
                    hero_detail_wait_logged = False
                    stable.reset()
                    self.sleep(self.poll_seconds)
                    continue
                # 「点一次、验收一次」：点完等满验收窗口，如果还停在来源页上，
                # 说明这一下点击压根没生效 —— 立刻结束本轮等待交给外层重试，
                # 而不是把整个转场窗口（约 92 秒）干等完、再点一次同样的坐标。
                # 实机日志 epic7_shop_refresh.log 2026-09-10：三次点同一个坐标
                # (82,521)，前两次各白等 92 秒，第三次 4 秒就进去了。
                if is_stable and verify_started is not None:
                    if left_page(source, observation.name):
                        self.runtime.log(
                            f"模式=导航 点击验收=生效 "
                            f"从={page_label(source)} "
                            f"到={page_label(observation.name)} "
                            f"耗时={self.now() - verify_started:.1f}秒"
                        )
                        verify_started = None
                    elif self.now() - verify_started >= self._CLICK_VERIFY_SECONDS:
                        freeze_before_retry(self.runtime, retry_reason)
                        self.runtime.log(
                            f"模式=导航 点击验收=无效 "
                            f"页面={page_label(source)} 动作={action} "
                            f"已等={self._CLICK_VERIFY_SECONDS:.0f}秒 "
                            f"状态=提前重试 尝试={attempt}/4"
                        )
                        if attempt == 2:
                            # 连点两次都纹丝不动（不是单次偶发）⇒ 先确认模拟器输入
                            # 通道还在不在，免得一路盲试到上限、最后只留下一句
                            # 分不清病因的「导航转场失败」（2026-10-03 实测）。
                            self.runtime.ensure_input_channel()
                        last_source = screen
                        break
                if is_stable and observation.name in targets:
                    if target == "hero_list" and observation.name == "hero_list":
                        information_blue, equipment_blue = (
                            hero_tab_blue_pixel_counts(screen)
                        )
                        if hero_equipment_seen:
                            self.runtime.log(
                                "模式=导航 离开标志=英雄装备已离开 "
                                f"信息蓝={information_blue} "
                                f"装备蓝={equipment_blue}"
                            )
                        self.runtime.log(
                            "模式=导航 进入标志=英雄信息已到达 "
                            "连续=2 "
                            f"信息蓝={information_blue} "
                            f"装备蓝={equipment_blue}"
                        )
                    self.runtime.log(
                        f"模式=导航 页面={page_label(observation.name)} "
                        f"置信度={observation.confidence:.3f} 状态=转场确认"
                    )
                    retry_recovered(self.runtime, retry_reason)
                    return screen
                if observation.name == source:
                    last_source = screen
                self.sleep(self.poll_seconds)
            if last_source is not None:
                freeze_before_retry(self.runtime, retry_reason)
                source_screen = last_source
                self.runtime.log(
                    f"模式=导航 页面={page_label(source)} 等待=无转场 "
                    f"重试={attempt}/2"
                )
                continue
            break
        diagnostic = self._diagnostic(f"navigation_{source}_to_{target_label}_failed")
        note = getattr(self.runtime, "network_popup_note", None)
        network_note = note() if callable(note) else ""
        raise RuntimeError(
            f"导航转场 {page_label(source)} → {target_label} 失败"
            f"{network_note}；已保存诊断 {diagnostic}"
        )

    def _wait_for_page(self, expected: str) -> np.ndarray:
        self.unknown_screen_wake.reset()
        self.lobby_spectator_wake.reset()
        stable = StableObservation(required=2)
        story_recovery = _StoryRecoveryAttempts()
        for _ in range(self.transition_frames):
            screen, observation = self._capture()
            is_stable = stable.update(observation.name)
            if is_stable and self._dismiss_global_popup(screen, observation):
                stable.reset()
                self.sleep(1.0)
                continue
            if is_stable and self._recover_story(
                screen, observation, story_recovery
            ):
                stable.reset()
                self.sleep(1.0)
                continue
            if is_stable and observation.name == "unknown":
                # 只在「等大厅」时试观赏模式兜底：观赏模式会让所有大厅锚点归零、
                # observe 报 unknown，人点一下中心就恢复 UI。其他页的 unknown 不碰。
                # 判据 + 有界次数在 LobbySpectatorWake 里；点完本帧交还，下一帧由
                # 正常 observe 链路验收是否恢复成大厅，恢复失败才允许再点一次。
                if expected == "lobby":
                    spectator = self.lobby_spectator_wake.handle(
                        screen, context="等大厅"
                    )
                    if spectator is SpectatorWakeResult.CLICKED:
                        self.sleep(self.poll_seconds)
                        continue
                wake_result = self.unknown_screen_wake.handle(
                    screen,
                    context=f"导航:等待{page_label(expected)}",
                )
                if wake_result is UnknownWakeResult.WAITING:
                    self.sleep(self.poll_seconds)
                    continue
            elif is_stable:
                self.unknown_screen_wake.reset()
                self.lobby_spectator_wake.reset()
            if is_stable and observation.name == expected:
                self.lobby_spectator_wake.reset()
                return screen
            self.sleep(self.poll_seconds)
        diagnostic = self._diagnostic(f"expected_{expected}")
        raise RuntimeError(
            f"导航开始前应处于[{page_label(expected)}]；已保存诊断 {diagnostic}"
        )

    def _scan_page(
        self,
        scanner: str,
        anchor: str,
        targets: tuple[str, ...],
        source: str,
        action: str,
    ) -> tuple[np.ndarray, Optional["Match"], bool]:
        """把这个来源页交给它自己声明的**页内搜索器**去找锚点。

        为什么是「具名搜索器」而不是把逻辑写进 ``_transition``：
        ``_transition`` 是**所有路线共用**的执行器，不许认识「活动页左列」这种东西。
        这里只做分发（``_scan_<声明名>``），怎么扫由导航器自己的方法决定 ——
        与 ``_scroll_<声明名>`` 是同一套思路（见 ``navigation_plan.NavigationStep``）。

        返回 ``(最后那一帧, 命中的 match 或 None, 目标态是否已经达成)``。
        第三项是搜索器自己的判断（例如「这一行已经是选中态了，再点会取消选中」），
        ``_transition`` 只负责把它转成一次**不点击**的成功返回。
        """
        self._scan_swipes_done = 0
        scan = getattr(self, f"_scan_{scanner}", None)
        if scan is None:
            raise RuntimeError(
                f"导航步骤声明了 scroll_before_retry={scanner!r}，"
                f"但导航器上没有 _scan_{scanner} 这个方法"
            )
        return scan(anchor, targets, source, action)

    def _scan_activity_column(
        self,
        anchor: str,
        targets: tuple[str, ...],
        source: str,
        action: str,
    ) -> tuple[np.ndarray, Optional["Match"], bool]:
        """在「活动」页左列里**上下扫**，把 ``anchor`` 那一行找出来。

        ## 为什么不是「把搜索框放大一点」

        用户 2026-10-18 的原话把这个方案判死了：「这个活动我点进去，它可能在任何
        位置都有可能……可能还要上滑下滑，对不对？」——**位置没有上界**，
        而区域是固定的。三次漂移史就是三次放大补丁：

            10-06  y=425（正常）
            10-07  y=460 → 686（被上方活动挤下去）
            10-18  y=258（列表往上滚，顶到上面去）

        ## 扫描的形状

        两个阶段，**每个阶段里每滑一屏就重新认一次**：

            阶段 1  回列表头方向  × ``ACTIVITY_SCROLL_LIMIT_PER_DIRECTION``
            阶段 2  反方向        × ``2 × ACTIVITY_SCROLL_LIMIT_PER_DIRECTION``

        阶段 2 给双倍额度不是随手定的：**手势的物理方向没有在真机上单独验证过**。
        如果方向猜反了，阶段 1 会把列表往反方向推出去 3 屏，阶段 2 先用 3 屏把它
        抵消掉、再用剩下的 3 屏往另一头扫 —— 所以**方向猜错不影响正确性，
        只多花几下**。这就是这套设计要的东西：正确性不依赖一个未验证的假设。

        ## 三个出口（都不是"猜"）

        * 命中 ``anchor`` ⇒ 交给 ``_transition`` 点它（命中框中心）；
        * 只命中**同一行的另一态** ⇒ 目标态已经在了，返回 ``reached=True``，
          ``_transition`` **不点**（点一下会把选中取消掉）；
        * 扫满两个方向仍然没有 ⇒ ``match=None``，调用方**报错收手**。
          绝不按坐标蒙着点。
        """
        # 只对「左列里的行」有意义。别的情况（比如第 3 步那个固定坐标按钮
        # ``web_activity_gate`` 在右半边）扫这个方向毫无用处，直接返回别浪费预算。
        if anchor not in _ACTIVITY_ROW_ANCHORS:
            return self.runtime.capture(), None, False

        sibling = _ACTIVITY_ROW_SIBLINGS.get(anchor)
        fallback = _ACTIVITY_ROW_FALLBACKS.get(anchor)
        fallback_logged = False

        def _probe(frame: np.ndarray) -> tuple[Optional[Match], bool]:
            """返回 ``(要点的 match, 目标态是否已经达成)``。

            ⚠️ 顺序不能换，三个出口一个都不能少：
            1. 先认 ``anchor``（未选中态）—— 认到就点它；
            2. 再认 ``sibling``（选中态）—— 认到说明目标态**已经在了**，
               绝不能点（再点一下会把选中取消掉）；
            3. 最后才退到分组标题兜底（未选中态是灰字、前两步都认不出时）。
               如果第 3 步排在前面，选中态会被它抢走 ⇒ 点一下反而取消选中。
            """
            nonlocal fallback_logged
            found = self._locate(frame, anchor)
            if found is not None:
                return found, False
            if sibling is not None:
                sibling_match = self._locate(frame, sibling)
                if sibling_match is not None:
                    # 那一行已经是**另一个态**了 ⇒ 说明这一步要达成的目标态已成立。
                    # 只有「那一态正是本步的目标」才认，否则仍然算没找到。
                    return None, _ACTIVITY_ROW_STATE.get(sibling) in targets
            if fallback is None:
                return None, False
            entry_anchor, (offset_x, offset_y) = fallback
            entry = self._locate(frame, entry_anchor)
            if entry is None:
                return None, False
            target_y = entry.center[1] + offset_y
            # 标题贴在画面底部时，它下面那一行已经被裁掉了 —— 不蒙着点画面外。
            if not 0 <= target_y < frame.shape[0] - 40:
                return None, False
            if not fallback_logged:
                self.runtime.log(
                    f"模式=导航 页面={page_label(source)} 动作={action} "
                    f"锚点={anchor} 依据=分组标题兜底"
                    f"（{entry_anchor} {entry.score:.4f} @ {entry.center}）"
                )
                fallback_logged = True
            return (
                Match(
                    center=(entry.center[0] + offset_x, target_y),
                    score=entry.score,
                    scale=entry.scale,
                ),
                False,
            )

        screen = self.runtime.capture()
        match, reached = _probe(screen)
        if match is not None:
            return screen, match, False
        if reached:
            return screen, None, True

        plan = [
            (ACTIVITY_SCROLL_START_Y, ACTIVITY_SCROLL_END_Y, "回列表头")
        ] * ACTIVITY_SCROLL_LIMIT_PER_DIRECTION + [
            (ACTIVITY_SCROLL_TAIL_START_Y, ACTIVITY_SCROLL_TAIL_END_Y, "往列表尾部")
        ] * (
            ACTIVITY_SCROLL_LIMIT_PER_DIRECTION * 2
        )
        for index, (start_y, end_y, direction) in enumerate(plan, 1):
            self.runtime.log(
                f"模式=导航 页面={page_label(source)} 动作={action} "
                f"锚点={anchor} 原因=入口不在画面里 动作=活动页左列上下扫 "
                f"方向={direction} 第={index}/{len(plan)}次"
            )
            self.runtime.swipe(
                (ACTIVITY_SCROLL_X, start_y),
                (ACTIVITY_SCROLL_X, end_y),
                ACTIVITY_SCROLL_MS,
                f"活动页左列{direction}",
            )
            self._scan_swipes_done = index
            screen = self.runtime.capture()
            match, reached = _probe(screen)
            if match is not None:
                return screen, match, False
            if reached:
                return screen, None, True
        # 两个方向都扫完了还是没有。⚠️ 先把当时的画面存下来：这种情况八成是
        # **这一页真的没有那个入口**（活动改版 / 入口搬家），事后只有诊断图
        # 能告诉我们「当时到底是什么样子」，日志里那句「扫了 9 屏」帮不上这个忙。
        if self.runtime.diagnostic_dir is not None:
            self.runtime.save_diagnostic("activity_entry_missing")
        # 把「认不出」和「这一页根本没有」分开说 —— 两者的处置完全不同：
        # 前者要补模板，后者是账号/版本没这个入口（社区签到该按路线跳过）。
        if fallback is not None and self._locate(screen, fallback[0]) is None:
            self.runtime.log(
                f"模式=导航 页面={page_label(source)} 动作={action} "
                f"锚点={anchor} 结论=整页没有「网页活动入口」分组"
                "（这一版活动页没有该入口，或这个账号未开放网页活动）"
            )
        return screen, None, False

    def _diagnostic(self, label: str):
        if self.runtime.diagnostic_dir is None:
            return "not-configured"
        return self.runtime.save_diagnostic(label)
