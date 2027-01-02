"""Fail-closed navigation from any supported Epic Seven page."""

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import sleep as default_sleep
from typing import Callable, Optional

import numpy as np

from auto_game_unified.core import frame_geometry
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
from auto_game_unified.core.recognition_trace import trace_content_search
from auto_game_unified.core.runtime import Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.core.failure_history import freeze_before_retry, operation_basis, retry_recovered
from auto_game_unified.core.supervisor import (
    DEFAULT_ACTION_RETRY_SECONDS,
    StableObservation,
    left_page,
)
from auto_game_unified.games.epic7.evidence.community_entry import (
    WEB_COMMUNITY_CONTENT_REGION,
    locate_original_web_community,
)
from auto_game_unified.games.epic7.arena import (
    arena_tab_point,
    find_rank_promotion_confirm,
)
from auto_game_unified.games.epic7.battle_tabs import has_optional_tab_selected, inspect_battle_tab
from auto_game_unified.games.epic7.activity_column import (
    ACTIVITY_SCROLL_END_Y,
    ACTIVITY_SCROLL_LIMIT_PER_DIRECTION,
    ACTIVITY_SCROLL_MS,
    ACTIVITY_SCROLL_START_Y,
    ACTIVITY_SCROLL_TAIL_END_Y,
    ACTIVITY_SCROLL_TAIL_START_Y,
    ACTIVITY_SCROLL_X,
)
from auto_game_unified.games.epic7.evidence.arena import (
    THRESHOLDS as ARENA_THRESHOLDS,
    WEEKLY_REWARD_TITLE_REGION,
)
from auto_game_unified.games.epic7.evidence.daily_shop import ENTRY_BOX, ShopReader
from auto_game_unified.games.epic7.evidence.daily_summon import SummonReader
from auto_game_unified.games.epic7.evidence.pet_adoption import HOUSE_ADOPT_BUTTON, HOUSE_TITLE
from auto_game_unified.games.epic7.evidence.pet_house_content import observe_pet_house_anchors_content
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
    SANCTUARY_FOREST_ROW,
    build_sanctuary_evidence,
    sanctuary_home_score_content,
)
from auto_game_unified.games.epic7.evidence.tower import (
    REGIONS as TOWER_REGIONS,
    build_tower_evidence,
)
from auto_game_unified.games.epic7.modes import MODE_LABELS, MODE_SPECS
from auto_game_unified.games.epic7.lobby_text_evidence import (
    LOBBY_TEXT_ANCHORS,
    locate_lobby_battle,
    locate_lobby_text_anchor,
)
from auto_game_unified.games.epic7.navigation_plan import NavigationPlan
from auto_game_unified.games.epic7.shared_text import (
    confirm_text_template,
    corroborate_text_candidate,
    find_exact_content_text,
    find_exact_text,
    read_text_backed_atom,
)
from auto_game_unified.games.epic7.unknown_screen import (
    LobbySpectatorWake,
    SpectatorWakeResult,
    UnknownPopupObserver,
    UnknownScreenWake,
    UnknownWakeResult,
)


REFERENCE_SIZE = frame_geometry.RENDER_SIZE

# 段位提升确认框的「箭头 + 确认」联合判据门槛，两端共用。
ARENA_RANK_CONFIRM_THRESHOLD = 0.90

# 左侧竖排菜单的统一原图扫描带。菜单项会随账号进度增减而整体上移/下移，
# 例如没有「光辉里程碑」时，下面三项比有该项的账号高约 93px。按单项写死 y 区间
# 会漏掉少菜单项的账号；整条菜单带一次扫完，命中哪里就点哪里。
# 只覆盖左侧 240px 宽、y=198~898 的有限区域，不放大到整屏，避免把别的页面混进来。
LEFT_MENU_REGION = (0, 198, 240, 700)

# 图标只取避开角标的稳定部分。相对命中中心还原按钮落点，菜单缺项时随图标移动。
_LEFT_ICON_OFFSETS = {
    "lobby_sanctuary": (1, 45),
    "lobby_shop_entry": (-14, 4),
    "lobby_activity": (-16, 25),
}

# 白字文字候选的固定阈值（与 ``lobby_story_tight_white`` 同把尺子）。
WHITE_TEXT_THRESHOLD = 0.90
LOBBY_STORY_THRESHOLD = 0.80

# **整颗锚点**改走白掩膜口径的登记表：锚点 -> 该口径下的门槛。
#
# ⚠️ 口径与阈值**必须成对登记**：白掩膜比的是「哪些像素是白的」，
# 与原样 RGB 的分数不在同一量纲。沿用原样那条 0.82 等于把判据换成另一个东西
# （项目红线，见 docs/decisions/0019 与 matcher.py 顶部注释）。
#
# ⚠️ 这张表的值**优先于调用点传的 threshold**：口径既然在这里定，线也必须在这里定，
# 否则同一个锚点会有两个出处，改一处漏一处。
WHITE_MASK_ANCHORS = {
    # 大厅「故事」入口的第二种长相（白字压任意底图）。
    "lobby_story_tight_white": 0.90,
}

# 四格图标是纯色块，白像素占比0；白掩膜会产生恒定模板，
# 旧实现曾在任意位置返回满分，当前匹配器拒绝恒定掩膜。
# 先排除 RGB/BGR 通道错误：错色帧0.4685，正确通道同帧0.9979。
# 纯色锚点不得登记白掩膜。

# 原样口径候选全部不过阈时才试的白字候选。口径与阈值各自独立，
# 不拿白字分去和原样分比高低（见 docs/decisions/0012）。
#
# 选择有稳定白字的控件，分别验证角标、主题和选中态变化下的字形与落点。
# 纯图标保留原样，选中态与未选中态分开验证。
EXTRA_WHITE_CANDIDATES = {
    # Episode 原样模板含可变 New Story 角标；缺角标时实测0.7630。
    # 紧裁白字候选同帧0.9974，门槛0.90；白像素占比0.1661。
    "lobby_story": ("lobby_story_tight_white",),
    # 更多精彩活动的选中态独立登记，不能与未选中态混用。
    # 蓝底选中帧原样0.6189、白字候选0.8631；原模板白掩膜0.9217。
    # 五张选中帧白掩膜0.8642~1.0000，未选中最高0.4972；
    # 原样优先，转场帧原样0.8924而白掩膜仅0.8642。
    "activity_more_selected": (
        "activity_more_selected_white",
        "activity_more_text_white",
    ),
    **{name: (f"{name}_text_white",) for name in _LEFT_ICON_OFFSETS},
    "lobby_side_story": ("lobby_side_story_text_white",),
    # 大厅底部那排入口（钢铁工坊 / 骑士团 / 欧勒毕斯指南）同样是「图标 + 中文名」。
    "lobby_knights": ("lobby_knights_text_white",),
    # 快捷菜单里同样是「图标 + 中文名」，原模板只裁了图标。
    "quick_menu_hero": ("quick_menu_hero_text_white",),
    "quick_menu_knights": ("quick_menu_knights_text_white",),
    "pet_house_entry": ("pet_house_entry_text_white",),
}

# 仅已标定的文字类锚点允许 PC 低通及近原生尺度兜底。
# 远征入口0.7606→0.9434，主页0.7827→0.9632（1.01）。
# 赛季/一般页签及战斗标题不能直接加入：低通会使部分队伍页误判为赛季。
# 扩展登记须有现场帧、正反回归及点击位置验收。
NAV_TEXT_ANCHORS: frozenset[str] = frozenset({
    "expedition_entry", "expedition_home", "arena_hub_title",
})
# ⚠️ lobby_battle / exit_* 不在列：lobby_battle 是带状态角标的图标（去掉角标后
# 低通仍能过阈 ⇒ 测试明确要求 None）；exit_* 会在「跳过剧情确认」上假命中，
# 把剧情页误判成退出弹窗。它们的平台差异继续走各自的逐锚点兜底。

# 白字候选中心修正 = 文字 bbox 中心 - 模板几何中心。
# 圣域标定：白字0.9291中心(82,372)，实际文字中心 y363；
# 同帧原样0.7396中心(84,364)，两条路径不可共用偏移。
# 重裁后须重新标定；_CLICK_OFFSETS 与白字候选修正用途不同。
_WHITE_TEXT_CENTER_FIX = {
    # 105x35，文字只占上面 0~18 行、下面空了 16 行 ⇒ 几何中心比文字中心低 8px。
    "lobby_sanctuary_text_white": (1, -8),
    # 92x35，文字偏右 8、偏下 3（左右留白不对称）。
    "lobby_shop_entry_text_white": (8, 3),
}

# 支线入口白字候选用于变化外观：原样0.7048、换通道0.7040、白掩膜0.8987。
# 候选变更前先排除通道问题；错误通道样本0.7261，正确通道0.8945。

# 返回大厅与各路线共享的模板根目录。
TEMPLATE_ROOT = Path(__file__).resolve().parent / "templates"


_TOWER_HOME_TITLE_REGION = frame_geometry.ContentSearchRegion((0, 178, 500, 125))
# Full bottom label of the normal/novice entry card in the shared game-content view.
_ARENA_ENTRY_LABEL_REGION = frame_geometry.ContentSearchRegion((505, 971, 400, 77))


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
    # 第三个标签的名称会变化；以「一般」与「赛季」均未选中的布局判定。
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
    # 成就页导航终点。
    "achievement": "成就页",
    "daily_store": "商店",
    "summon_list": "召唤",
    # 宠物小屋导航终点。
    "pet_house": "宠物小屋",
    # 钢铁工坊制作装备导航终点。
    "craft_home": "装备制作页",
    "story_ready": "主线入口",
    "arena_ready": "竞技场入口",
    "shop_refresh": "秘密商店",
    "knights_home": "骑士团主页",
    "worldboss_home": "世界首领战主页",
    "sanctuary_home": "圣域主页",
    # ---- 社区签到路线 ----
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

# 日志中文模式名取 modes.MODE_LABELS，唯一来源为 ModeSpec.label。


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
    """从 modes.MODE_SPECS 读取导航链；无导航计划的模式报错。"""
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
    # Episode 紧裁白字候选跨三种大厅背景标定1.00/1.00/0.93；
    # 18张过0.90样本均为大厅。与原样模板任一命中即可。
    lobby_story_tight_white: np.ndarray
    daily_store: ShopReader
    summon: SummonReader
    lobby_arena: np.ndarray
    lobby_battle: np.ndarray
    lobby_hero: np.ndarray
    # 快捷菜单使用右上四格及固定菜单入口，不依赖账号自定义横排快捷栏。
    # 大厅四格与迷宫模板交叉仅0.4834；裁下部排除左上未读角标，
    # 无角标/有角标样本1.0000/0.9983。
    # 纯色图标不得使用白掩膜；颜色异常先排除抓图通道问题。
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
    # 成就入口从 y765 起裁，排除重叠约17px的可变角标；
    # 带角标1.0000、去角标0.9901，成就页/大厅反例0.1819/0.2083，门槛0.90。
    # 导航共享模板必须完整加载；路线开放状态以 STATUS/注册表为准。
    achievement_entry: np.ndarray
    # 成就页左上角「成就」标题 —— 给 ``observe()`` 认「现在是成就页」。
    # 复用 ``templates/achievement/page_title.png``（不另存第二份）。
    # ⚠️ 同理：``achievement/page_title.png`` 也是 PC 图副本，只为让共享导航器
    # 能构建；模拟器那条路线在构造期就会因缺图报错。
    achievement_page_title: np.ndarray
    # 宠物小屋图标排除红点；与英雄休息室城堡图标交叉0.5610，正例1.0000。
    pet_house_entry: np.ndarray
    # 那一格下方的「宠物小屋」四字（白字候选）。
    pet_house_entry_text_white: np.ndarray
    # 宠物小屋左上「宠物小屋」标题，给 observe() 认「现在是宠物小屋」。
    # 复用 templates/pet_adoption/house_title.png（不另存第二份）。
    pet_house_page_title: np.ndarray
    pet_house_adopt_button: np.ndarray
    # 钢铁工坊图标和文字共同裁剪，排除仅凭图标与相邻入口混淆。
    craft_workshop_entry: np.ndarray
    # 制作装备页左侧竖排第 1 个图标（蓝底高亮态）。用高亮态而不是标题：
    # 左上「钢铁工坊」在工坊所有子页都在，只有这个高亮框是「我正在制作装备」。
    # 实测：制作页 1.0000、批量强化页 0.6707。
    craft_home_tab: np.ndarray
    # 装备子页选中态是区分英雄列表和装备子页的必需证据；
    # 缺模板应在加载期报错，不允许静默退化。
    hero_equipment_tab_active: np.ndarray
    imprint_button_normal: np.ndarray
    exit_title: np.ndarray
    exit_cancel: np.ndarray
    exit_title_updated: np.ndarray
    exit_cancel_updated: np.ndarray
    arena_mode_title: np.ndarray
    # 竞技场枢纽共用每周对战奖励标题，识别已在竞技场但页签不同。
    # 正例1.0000、非枢纽竞技场夹具最高0.4428，门槛0.90；复用 arena 同名模板。
    arena_hub_title: np.ndarray
    # 新手竞技场/竞技场两种入口名按候选匹配；单候选跨形态仅0.7301。
    # 任一过阈即命中，取最高分候选。
    novice_arena: tuple[np.ndarray, ...]
    story_back: np.ndarray
    story_watch: np.ndarray
    story_skip: np.ndarray
    story_skip_confirm: np.ndarray
    story_ready: np.ndarray
    # 「准备战斗」按钮的共享真实外观。
    story_ready_updated: tuple[np.ndarray, ...]
    arena_ready: np.ndarray
    expedition_battle_title: np.ndarray
    expedition_season_tab: np.ndarray
    expedition_season_active: np.ndarray
    # 一般页签点击锚点不用于判页；游戏可能停留在赛季或第三页签。
    # 两候选同框(105,175,240,90)：赛季来源模板在第三页0.8185，
    # 第三页来源模板在第三页1.0000、赛季0.7154；门槛0.82。
    # 搜索区(100,165,250,105)，命中中心(225±5,222±3)，六类帧实测(225,220)。
    battle_general_tab: tuple[np.ndarray, ...]
    # 一般页必须有一般标签选中态，不能以赛季未选中推断；第三标签文字会变。
    # 246张横屏帧标定：一般页两张正例1.0000/0.9734，
    # 竞技场0.6313、第三页0.5259、赛季0.2891，门槛0.82。
    # 两态模板同框(105,175,240,90)；正例覆盖仍限于已标定帧。
    battle_general_active: np.ndarray
    expedition_entry: np.ndarray
    expedition_home: np.ndarray
    lobby_story_click_offset: tuple[int, int]
    lobby_side_story: np.ndarray
    # 大厅「支线故事」四字的白字紧模板：入口整块（含 New Substory 角标）换皮时
    # 原样不过阈，用它自己的白字口径补一次。只裁文字、不含会变的角标。
    lobby_side_story_text_white: np.ndarray
    # 「特别的时间之书」按钮使用共享素材。
    side_story_special_book: tuple[np.ndarray, ...]
    special_book_episode: np.ndarray
    episode_adventure: np.ndarray
    fodder_stage_title: np.ndarray
    fodder_prepare_battle: np.ndarray
    lobby_shop_entry: np.ndarray
    lobby_shop_entry_text_white: np.ndarray
    lobby_knights: np.ndarray
    # 大厅底部那排入口下方的「骑士团」三字（白字候选）。盾牌图标跨主题会变暗
    # （紫黑主题实测 0.7140 < 0.82），文字仍是 1.0000。
    lobby_knights_text_white: np.ndarray
    worldboss_entry: np.ndarray
    # 首领战主页选择队伍/管理辅助队伍两种按钮形态均可作为页面证据。
    lobby_worldboss_select_team: tuple[np.ndarray, ...]
    lobby_sanctuary: np.ndarray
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
    # 月塔绿色入场与月光剧场入口可能同形（后者匹配0.9266）。
    # 月塔须同时有精确标题“欧多马顿塔”，不能只凭入场按钮确认。
    knights_signin_title: np.ndarray
    knights_signin_close: np.ndarray
    gift_support_title: np.ndarray
    gift_support_close: np.ndarray
    knights_weekly_reward_title: np.ndarray
    knights_weekly_reward_close: np.ndarray
    worldboss_support_reward_title: np.ndarray
    worldboss_support_reward_close: np.ndarray
    # 段位升级奖励覆盖段位提升页，须先识别上层通知。
    arena_rank_reward_title: np.ndarray
    arena_rank_reward_close: np.ndarray
    # ---- 社区签到路线 ----
    # 大厅常驻活动入口，仅作点击目标，不用于判页。
    lobby_activity: np.ndarray
    lobby_activity_text_white: np.ndarray
    # 更多精彩活动未选中态，仅作点击目标；列表滚动及记忆选项会改变位置。
    # 选中态另用白字模板，未选中模板在选中态分数为 0.25~0.34。
    activity_more: np.ndarray
    # 活动页骨架的两种外观候选：横幅边缘与左上活动标题。
    # 标题候选只取文字与箭头，避免大面积动态背景影响得分。
    # 标定：150x52 标题候选在两种活动页得分 1.0000/0.9560，反例最高 0.6517；
    # 横幅候选标定正例 0.9659~1.0000，反例最高 0.6496。判页门槛 0.90。
    # 活动列表与详情共用标题，必须通过内容区区分；标题不足时不得盲目点击。
    activity_page_shell: tuple[np.ndarray, ...]
    # 更多精彩活动选中态白字不含动态光球、橙点及渐变边缘。
    # 369帧标定：选中0.8924~1.0000，未选中0.2482/0.3435，其他最高0.3732。
    # 前往活动页按钮受光球遮挡可降至0.7282，不作为选中态判据。
    activity_more_selected: np.ndarray
    # Current activity UI: text identifies the row; arrow and glyph brightness identify its state.
    activity_more_row_label: np.ndarray
    activity_more_selected_arrow: np.ndarray
    activity_web_entry_label: np.ndarray
    activity_web_entry_fold_arrow: np.ndarray
    activity_web_entry_expanded_arrow: np.ndarray
    # 同一选中态模板的白掩膜候选，原样优先；跨底色匹配白色笔画。
    activity_more_selected_white: np.ndarray
    # 蓝底活动列表白字候选：338×43，白像素占比0.1487。
    # 标定选中列表 1.0000、详情 0.3782、另一列表外观 0.3414；只覆盖所裁外观。
    activity_more_text_white: np.ndarray
    # 左列「网页活动入口」分组标题（蓝字、虚线、◇）。
    #
    # 只在 ``_ACTIVITY_ROW_FALLBACKS`` 里当**兜底定位**用：当「更多精彩活动」
    # 那一行是**未选中态（灰字）**、原样与白字都认不出时，退一步认出它所在分组
    # 的标题，再点标题下方第一行。分组结构（标题 + 首行）比文字颜色稳定。
    #
    # ⚠️ 它**不是判据**，也不参与 ``observe``：只有网页活动那一组有这个标题，
    # 普通活动详情页反例分数为 0.3954 / 0.6659，低于 0.82。
    activity_web_entry: np.ndarray
    # 「前往活动页」只用于点击，不用于判页；取不受动态光晕影响的右段。
    web_activity_gate: np.ndarray
    # 横屏「网页活动列表」页右侧的「游戏社区」按钮 —— **竖屏社区就从这里进**。
    web_community: np.ndarray
    shop_refresh_observer: ShopRefreshObserver
    # PC 后端标记，控制明确登记的平台定位分支。
    render_compensation: bool = False

    @property
    def summon_entry(self) -> np.ndarray:
        return self.summon.images["entrance"]

    @property
    def daily_store_entry(self) -> np.ndarray:
        return self.daily_store.images["entrance"]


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
        daily_store=ShopReader(template_root, navigation=True),
        summon=SummonReader(template_root, navigation=True),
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
        story_ready_updated=(load_template(str(template_root / "story" / "prepare_battle_updated.png")),),
        arena_ready=load_template(str(template_root / "list_ready.png")),
        expedition_battle_title=load_template(
            str(navigation / "expedition_battle_title.png")
        ),
        # 只含页签文字一侧：左侧提示点带光晕，烤进模板会把实机帧压到 0.7905。
        expedition_season_tab=load_template(
            str(navigation / "expedition_season_tab.png")
        ),
        expedition_season_active=load_template(
            str(navigation / "expedition_season_active.png")
        ),
        # 一般页签的两张未选中形态：赛季页及第三页，供切换定位。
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
        expedition_home=load_template(str(template_root / "expedition" / "home.png")),
        # 310×60 故事入口模板中心标定(1745,340)，偏移(45,-14)，目标(1790,326)。
        lobby_story_click_offset=(45, -14),
        lobby_side_story=load_template(str(navigation / "lobby_side_story.png")),
        lobby_side_story_text_white=load_template(
            str(navigation / "lobby_side_story_text_white.png")
        ),
        side_story_special_book=(load_template(str(navigation / "side_story_special_book.png")),),
        special_book_episode=load_template(
            str(navigation / "special_book_episode.png")
        ),
        episode_adventure=load_template(str(navigation / "episode_adventure.png")),
        fodder_stage_title=load_template(str(navigation / "fodder_stage_title.png")),
        fodder_prepare_battle=load_template(
            str(template_root / "repeat" / "prepare_battle.png")
        ),
        lobby_shop_entry=load_template(str(template_root / shop_entry.template_path)),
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
        # 社区导航模板全部必需，缺文件时加载失败。
        lobby_activity=load_template(str(navigation / "lobby_activity.png")),
        lobby_activity_text_white=load_template(
            str(navigation / "lobby_activity_text_white.png")
        ),
        activity_more=load_template(str(navigation / "activity_more.png")),
        # 两种活动页骨架候选任一过阈；均为必需资源。
        activity_page_shell=(
            load_template(str(navigation / "activity_page_shell.png")),
            load_template(str(navigation / "activity_page_shell_updated.png")),
        ),
        activity_more_selected=load_template(
            str(navigation / "activity_more_selected.png")
        ),
        activity_more_row_label=load_template(str(navigation / "activity_more_row_label.png")),
        activity_more_selected_arrow=load_template(
            str(navigation / "activity_more_selected_arrow.png")
        ),
        activity_web_entry_label=load_template(str(navigation / "activity_web_entry_label.png")),
        activity_web_entry_fold_arrow=load_template(str(navigation / "activity_web_entry_fold_arrow.png")),
        activity_web_entry_expanded_arrow=load_template(
            str(navigation / "activity_web_entry_expanded_arrow.png")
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
        render_compensation=bool(getattr(template_root, "render_compensation", False)),
    )


# 更多精彩活动有未选中灰字及选中白字两种态，扫描时均须识别。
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
# 扫描两向均未找到入口时，可按网页活动入口分组标题定位其首行。
# 标定标题中心y172、首行y280，偏移+108；不得代替页面身份确认。
_ACTIVITY_ROW_FALLBACKS = {
    "activity_more": ("activity_web_entry", (0, 108)),
}
# 低通兜底名单由 core.matcher.SMOOTH_FALLBACK_ANCHORS 统一维护。
# 308张夹具标定 lobby_arena 0.794→0.858、arena_ready 0.841→0.949，
# 相对原样判定零翻转；lobby_battle 不在名单，需独立 EVENT 证据。


class Epic7Navigator:
    """Return to the lobby, then follow a verified mode-specific route."""

    _BACK_RETRY_SECONDS = 15
    _CLICK_VERIFY_SECONDS = DEFAULT_ACTION_RETRY_SECONDS
    # 委托提示只关闭一次，保持独立的关闭验收窗口。
    _COMMISSION_CLOSE_TIMEOUT_SECONDS = 8.0
    # 「受控返回」没效果时改用的页内返回箭头门槛。
    # 实际页面标定：
    # 真有箭头的页面大多 0.99+，深层页面偏低但仍属同源控件
    # （远征主页 0.8999 / 支线故事 0.8949 / 远征难度选择 0.7760）；
    # 没有箭头的页面最高只有 0.5278（局内战斗）、大厅 0.41、退出框 0.41。
    # 取 0.80 落在两者之间：宁可少点一次，也不在没箭头的地方乱点左上角。
    _IN_PAGE_BACK_THRESHOLD = 0.80
    _HERO_DETAIL_TAB_POINT = HERO_INFORMATION_TAB_POINT
    _HERO_DETAIL_TAB_MAX_ATTEMPTS = 4
    _HERO_DETAIL_TAB_RETRY_SECONDS = 2.0
    # 页内扫描预算：首方向3次，反方向给双倍额度。
    _SCAN_LIMIT_PER_DIRECTION = ACTIVITY_SCROLL_LIMIT_PER_DIRECTION

    # 原图搜索区：页面证据与可点击目标按相同像素坐标声明；
    # 共用控件使用同一个原图区域。
    _REGIONS = {
        "daily_store_entry": ENTRY_BOX,
        "summon_entry": SummonReader.ENTRY_BOX,
        "lobby_story": (1450, 168, 470, 200),
        "lobby_story_tight_white": (1450, 168, 470, 200),
        "lobby_arena": (1600, 468, 320, 220),
        "lobby_battle": (1650, 378, 270, 220),
        "lobby_hero": (1400, 928, 180, 130),
        "hero_equipment_tab_active": (0, 183, 155, 150),
        "imprint_button_normal": (1000, 848, 250, 200),
        "exit_title": (650, 348, 700, 280),
        "exit_cancel": (550, 568, 500, 260),
        "exit_title_updated": (650, 348, 700, 280),
        "exit_cancel_updated": (550, 568, 500, 260),
        "arena_mode_title": (0, 0, 350, 163),
        "arena_hub_title": WEEKLY_REWARD_TITLE_REGION,
        "novice_arena": (400, 728, 650, 352),
        "story_back": (0, 0, 120, 108),
        "story_watch": (1450, 878, 470, 202),
        "story_ready": (1450, 878, 470, 202),
        "story_ready_updated": (1450, 878, 470, 202),
        "arena_ready": (700, 848, 520, 232),
        **dict.fromkeys(_LEFT_ICON_OFFSETS, LEFT_MENU_REGION),
        "expedition_battle_title": (0, 0, 350, 163),
        "expedition_season_tab": (250, 88, 500, 200),
        # 一般、赛季选中和未选中各自证据，匹配不等于允许点击已选中的页签。
        "expedition_season_active": (250, 88, 500, 200),
        "battle_general_tab": (100, 113, 250, 105),
        "battle_general_active": (100, 113, 250, 105),
        "expedition_entry": (400, 188, 1520, 260),
        "expedition_home": (1400, 828, 520, 252),
        "lobby_side_story": (1600, 298, 320, 220),
        "side_story_special_book": (1520, 848, 385, 110),
        "special_book_episode": (790, 943, 500, 110),
        "episode_adventure": (1595, 893, 325, 187),
        "fodder_stage_title": (850, 708, 225, 90),
        # 骑士团和四格是常驻控件，只定位点击，不作为页面身份。
        "fodder_prepare_battle": (1365, 938, 385, 120),
        "lobby_knights": (1150, 908, 420, 150),
        "lobby_quick_menu_button": (1795, 3, 125, 110),
        "quick_menu_hero": (1745, 148, 150, 130),
        "quick_menu_knights": (1555, 498, 150, 140),
        # 快捷菜单各入口限于自己的图标及文字，避免相邻控件串门。
        "achievement_entry": (1395, 698, 90, 100),
        "achievement_page_title": (55, 0, 210, 93),
        "pet_house_entry": (1540, 308, 160, 155),
        "pet_house_page_title": HOUSE_TITLE.region,
        "pet_house_adopt_button": HOUSE_ADOPT_BUTTON.region,
        "craft_workshop_entry": (1750, 503, 130, 145),
        "craft_home_tab": (10, 108, 120, 120),
        "worldboss_entry": KNIGHTS_ENTRY_REGION,
        "lobby_worldboss_select_team": WORLD_BOSS_REGIONS["select_team_button"],
        "sanctuary_forest_row": SANCTUARY_FOREST_ROW.region,
        "tower_home": TOWER_REGIONS["home_enter"],
        "activity_page_shell": (0, 14, 400, 121),
        # 活动选中/未选中及分组标题共用完整左列；活动骨架独立判页。
        "activity_more": (0, 98, 420, 982),
        "activity_more_text_white": (0, 98, 420, 982),
        "activity_web_entry": (0, 98, 470, 982),
        "activity_more_selected": (0, 98, 420, 982),
        "web_activity_gate": (1500, 868, 420, 140),
        "web_community": WEB_COMMUNITY_CONTENT_REGION.rect,
    }
    _CLICK_OFFSETS = {"lobby_story": (45, -14), "lobby_arena": (0, -12)}

    @classmethod
    def _assert_anchor_templates(cls, templates: NavigationTemplates) -> None:
        """登记在 ``_REGIONS`` 里的判据锚点必须都有模板，缺了当场报错。

        ``_REGIONS`` 的每个键都是 ``observe()`` / ``_transition`` 用来**认页**的
        锚点。锚点模板一旦缺失，判据不会报错、只会**静默消失**：页面认不出来，
        日志会退化成「未知画面」，无法直接反映模板缺失。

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
        # Relative state markers are required assets but are not independent full-column anchors.
        relative_activity_templates = (
            "activity_more_row_label", "activity_more_selected_arrow",
            "activity_web_entry_label", "activity_web_entry_fold_arrow",
            "activity_web_entry_expanded_arrow",
        )
        for anchor in (*cls._REGIONS, *relative_activity_templates):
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
        # 开跑前先确认判据锚点都在。放在构造期而不是 ``observe()`` 里，
        # 是因为「判据缺失」是配置故障，应该在启动时立刻暴露。
        self._assert_anchor_templates(templates)
        self.runtime = runtime
        # main 传入共享模板根及后端元数据；模板文件不按平台选择。
        # 不传就用模块级默认根 —— 测试替身与离线脚本走这条路。
        self._template_root = (
            resolve_template_dir(TEMPLATE_ROOT)
            if template_root is None
            else template_root
        )
        # 两端共用阈值；必要的识别补偿由公共匹配层处理。
        self._story_thresholds = STORY_THRESHOLDS
        self._arena_thresholds = ARENA_THRESHOLDS
        self.sleep = sleep
        self.now = runtime.now
        self.poll_seconds = poll_seconds
        self.transition_frames = transition_frames
        self.unknown_screen_wake = UnknownScreenWake(runtime)
        self.unknown_popup = UnknownPopupObserver(runtime)
        # 大厅观赏模式唤醒：只在「等大厅」上下文启用，有界（2 次），点完由本层
        # 正常的 observe 链路验收是否恢复 UI。与 unknown_screen_wake 分开持有状态。
        self.lobby_spectator_wake = LobbySpectatorWake(runtime)
        # 上一次页内扫描实际滑了几下（只用来把失败文案写成人话：
        # 「已经在页内上下扫过 N 屏，仍不在画面里」）。
        self._scan_swipes_done = 0
        # 首次调用返回大厅时才加载相应模板。
        self._home_return_templates: Optional[HomeReturnTemplates] = None

    def _locate(
        self,
        screen: np.ndarray,
        name: str,
        threshold: float = 0.82,
        *,
        lobby_text_fallback: bool = False,
    ) -> Optional[Match]:
        """在锚点区域内找到过阈的匹配。

        一个锚点可以登记多个候选模板（``NavigationTemplates`` 里那类字段是
        ``tuple[np.ndarray, ...]``）—— 典型是大厅「秘密商店」入口：它有时会挂
        「未读新内容」的红 N 角标，和干净模板的相似度只有 ~0.81（门槛 0.82）。
        多条候选之间任一过阈即算命中，命中取过阈候选里分数最高的那个。

        主候选全部未通过时，才尝试 ``EXTRA_WHITE_CANDIDATES`` 登记的额外白字候选。
        白字候选使用 0.90 的专用阈值，不与主候选分数比较（见 decisions/0012）。

        ``WHITE_MASK_ANCHORS`` 里登记的锚点**整颗**走白掩膜，且门槛以表里那条为准
        （调用点传的 ``threshold`` 对它无效）—— 口径与阈值必须同一个出处。

        ``lobby_text_fallback`` 只允许大厅语境传入：右侧三个文字入口在既有候选
        全部缺席后，尝试「低通模板候选 + 限区 OCR 字面佐证」的背景无关候选。
        """
        frame_geometry.require_render_frame(screen)
        if name == "summon_entry":
            return self.templates.summon.entrance(screen)
        if name == "daily_store_entry":
            match = self.templates.daily_store.entrance(screen)
            if match is None and lobby_text_fallback:
                return self._locate_lobby_text(screen, name)
            return match
        if name == "novice_arena":
            return self._locate_arena_entry_label(screen)
        if name in ("activity_more_row_label", "activity_web_entry_label"):
            # Both labels reuse the existing complete left-column search regions.
            region = self._REGIONS["activity_more" if name == "activity_more_row_label" else "activity_web_entry"]
            match = find_best_template(screen, getattr(self.templates, name), region, REFERENCE_SIZE)
            return match if match is not None and match.score >= threshold else None
        if name in ("activity_more", "activity_more_selected", "activity_more_selected_arrow"):
            row = self._locate(screen, "activity_more_row_label", threshold)
            if row is not None:
                state = self._current_activity_row_state(screen, row)
                expected = "unselected" if name == "activity_more" else "selected"
                return row if state == expected else None
            if name == "activity_more_selected_arrow":
                return None

        @contextmanager
        def localize(region):
            physical = frame_geometry.ContentSearchRegion(region)
            x, y, w, h = physical.rect
            with trace_content_search(screen, physical) as pixels:
                yield pixels, (0, 0, w, h), (w, h), (x, y)

        def to_original(match, origin):
            if match is None or origin == (0, 0):
                return match
            x, y = origin
            return Match((x + match.center[0], y + match.center[1]), match.score, match.scale)

        def search(region, reader):
            with localize(region) as (pixels, box, size, origin):
                return to_original(reader(pixels, box, size), origin)

        def locate(anchor, template, cutoff, *, mode, text=False):
            return search(self._REGIONS[name], lambda pixels, box, size: locate_with_fallback(
                anchor, pixels, template, cutoff, region=box,
                reference_size=size, mode=mode, text=text,
            ))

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
            # 两种口径分数不可直接比较，白掩膜使用自己的阈值。
            mode = (
                MATCH_MODE_WHITE_MASK
                if name in WHITE_MASK_ANCHORS
                else MATCH_MODE_RAW
            )
            match = locate(name, template, threshold, mode=mode, text=name in NAV_TEXT_ANCHORS)
            if match is None or match.score < threshold:
                continue
            if best is None or match.score > best.score:
                best = match
        if best is not None:
            if name in _LEFT_ICON_OFFSETS:
                dx, dy = _LEFT_ICON_OFFSETS[name]
                return Match(
                    center=(best.center[0] + dx, best.center[1] + dy),
                    score=best.score,
                    scale=best.scale,
                )
            return best

        for extra_name in EXTRA_WHITE_CANDIDATES.get(name, ()):
            template = getattr(self.templates, extra_name)
            match = locate(extra_name, template, WHITE_TEXT_THRESHOLD, mode=MATCH_MODE_WHITE_MASK)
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
            with localize((1680, 328, 240, 130)) as (pixels, box, size, origin):
                template = self.templates.lobby_side_story
                match = find_best_template(pixels, template, box, size)
                if match is not None and match.score >= 0.77:
                    match = corroborate_text_candidate(pixels, template, box, "支线故事", size, match)
                    return to_original(match, origin)
        if name == "lobby_battle":
            match = search((1750, 465, 145, 56), lambda pixels, box, size: find_best_template(
                pixels, self.templates.lobby_battle, box, size, mode=MATCH_MODE_SMOOTH,
            ))
            if match is not None and match.score >= threshold:
                badge = search((1750, 413, 130, 54), lambda pixels, box, size: find_exact_text(
                    pixels, box, "EVENT", size,
                ))
                if badge is not None and abs(match.center[0] - badge.center[0]) <= 20:
                    return match
        if name == "expedition_entry":
            return search(self._REGIONS[name], lambda pixels, box, size: confirm_text_template(
                pixels, self.templates.expedition_entry, box,
                "远征队", size, threshold=threshold, white_text=True,
            ))
        if name == "battle_general_tab" and (
            self._locate(screen, "expedition_battle_title") is not None
            and self._locate(screen, "expedition_season_active") is not None
            and self._locate(screen, "battle_general_active") is None
        ):
            return search((145, 158, 115, 45), lambda pixels, box, size: find_exact_text(
                pixels, box, "一般", size,
            ))
        if lobby_text_fallback and name in LOBBY_TEXT_ANCHORS:
            return self._locate_lobby_text(screen, name)
        return None

    def _current_activity_row_state(self, screen: np.ndarray, row: Match) -> str | None:
        """Text correlation identifies the row, not its selected state."""
        x, y = row.center
        template = self.templates.activity_more_row_label
        h, w = template.shape[:2]
        # Current shared geometry uses the original 1920x1080 frame.
        left, top = x - w // 2, y - h // 2
        if row.scale != 1.0 or left < 0 or top < 0 or left + w > screen.shape[1] or top + h > screen.shape[0]:
            return None
        glyphs = np.min(template, axis=2) >= 145
        if not np.any(glyphs):
            return None
        brightness = float(np.median(np.min(screen[top:top + h, left:left + w], axis=2)[glyphs]))
        # Selected marker lies immediately left of this same label, not anywhere in the list.
        arrow_roi = (max(0, x - 132), max(0, y - 24), 48, 48)
        arrow = find_best_template(screen, self.templates.activity_more_selected_arrow, arrow_roi, REFERENCE_SIZE)
        if arrow is not None and arrow.score >= 0.82 and brightness >= 220:
            return "selected"
        if arrow is not None and arrow.score < 0.65 and 125 <= brightness <= 200:
            return "unselected"
        return None

    def _activity_fold_marker(
        self, screen: np.ndarray, group: Match, *, expanded: bool = False
    ) -> Match | None:
        """Confirm one of the two arrow directions on the same identified header."""
        x, y = group.center
        region = (x + 177, y - 17, 40, 35)
        if group.scale != 1.0 or region[1] < 0 or region[0] + region[2] > screen.shape[1]:
            return None
        up = find_best_template(screen, self.templates.activity_web_entry_fold_arrow, region, REFERENCE_SIZE)
        down = find_best_template(screen, self.templates.activity_web_entry_expanded_arrow, region, REFERENCE_SIZE)
        wanted, other = (down, up) if expanded else (up, down)
        if wanted is None or wanted.score < 0.82 or (other is not None and other.score >= 0.82):
            return None
        return wanted

    def _locate_arena_entry_label(self, screen: np.ndarray) -> Match | None:
        """Read the centered, complete entry label on the foreground arena hub."""
        if self._locate(screen, "arena_mode_title") is None:
            return None
        region = _ARENA_ENTRY_LABEL_REGION
        x, _, width, _ = region.rect
        middle = x + width / 2
        # A split OCR result for the suffix of a longer label is off-center.
        # The region is for reading only; input uses the text's measured center.
        hits = []
        for label in ("竞技场", "新手竞技场"):
            match = find_exact_content_text(screen, region, label)
            if match is not None and abs(match.center[0] - middle) <= width / 20:
                hits.append(match)
        if len(hits) != 1:
            return None
        return hits[0]

    def _locate_lobby_text(self, screen: np.ndarray, anchor: str) -> Match | None:
        frame_geometry.require_render_frame(screen)
        if anchor == "lobby_battle":
            return locate_lobby_battle(screen, self.templates.lobby_battle)
        return locate_lobby_text_anchor(
            screen, anchor, self.templates,
        )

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

    def observe_lobby_anchors_content(self, render: np.ndarray) -> float | None:
        """Read lobby anchors from original pixels, not a page or input verdict.

        Foreground overlays and other page identities are intentionally not
        covered here. This method only observes the supplied frame; it never authorizes navigation, wakeup, or any other action.
        """
        if not valid_game_frame(render):
            return None

        def locate(name, threshold=0.82, *, lobby_text_fallback=False):
            return self._locate(
                render, name, threshold, lobby_text_fallback=lobby_text_fallback,
            )

        return self._lobby_anchors_score(locate)

    @staticmethod
    def _lobby_anchors_score(shadow_anchor: Callable[..., Match | None]) -> float | None:
        """Read the primary and secondary original-frame lobby anchors."""
        # 两张**不同**模板各带各的阈值，任一过阈即认大厅：
        #   lobby_story 310×60 / 原样口径 / 0.80
        #   紧模板 tight_white 60×170 / 白字口径 / 0.90（只认「Episode」四字，不受底图影响）
        # 不做「取两张的最高分、按一条线判」：两种口径的分数不在同一量纲，
        # 并到一条线上就等于让其中一张按别人的尺子判（项目红线：换口径必须重定阈值）。
        lobby_story_orig = shadow_anchor("lobby_story", LOBBY_STORY_THRESHOLD)
        lobby_story_white = shadow_anchor("lobby_story_tight_white", 0.90)
        lobby_story = lobby_story_orig or lobby_story_white
        lobby_arena = shadow_anchor("lobby_arena")
        lobby_battle = shadow_anchor("lobby_battle")
        lobby_secondary = max(
            (match for match in (lobby_arena, lobby_battle) if match is not None),
            key=lambda match: match.score,
            default=None,
        )
        if lobby_story and lobby_secondary is None:
            lobby_secondary = shadow_anchor("lobby_side_story")
        # 右侧三个文字入口的既有候选在亮色/换背景画面全部缺席时，才在
        # Episode 白字主证据已成立的前提下尝试背景无关文字候选。主证据用白字
        # 紧模板收口，避免教学跳过等遮罩页仅靠旧原样分命中而误入大厅。
        if lobby_story_white is not None and lobby_secondary is None:
            for anchor in ("lobby_arena", "lobby_battle", "lobby_side_story"):
                lobby_secondary = shadow_anchor(anchor, lobby_text_fallback=True)
                if lobby_secondary is not None:
                    break
        if lobby_story and lobby_secondary:
            return min(lobby_story.score, lobby_secondary.score)
        return None

    @staticmethod
    def _exit_dialog_observation(locate: Callable[..., Match | None]) -> PageObservation | None:
        for title_anchor, cancel_anchor in (
            ("exit_title", "exit_cancel"),
            ("exit_title_updated", "exit_cancel_updated"),
        ):
            title = locate(title_anchor, 0.90)
            cancel = locate(cancel_anchor)
            if title and cancel:
                return PageObservation("exit_dialog", min(title.score, cancel.score))
        return None

    @staticmethod
    def _quick_menu_observation(locate: Callable[..., Match | None]) -> PageObservation | None:
        hero = locate("quick_menu_hero")
        knights = locate("quick_menu_knights")
        if hero and knights:
            return PageObservation("quick_menu", min(hero.score, knights.score))
        return None

    def observe_navigation_blocker_content(self, render: np.ndarray) -> PageObservation | None:
        """Read confirmed navigation blockers; a miss does not clear other overlays."""
        if not valid_game_frame(render):
            return None

        def locate(name: str, threshold: float = 0.82) -> Match | None:
            return self._locate(render, name, threshold)

        overlay = self._exit_dialog_observation(locate) or self._quick_menu_observation(locate)
        if overlay is not None:
            return overlay

        # These observations can only veto a lobby click. They don't clear
        # overlays or grant any route permission.
        achievement = locate("achievement_page_title")
        if achievement is not None:
            return PageObservation("achievement", achievement.score)
        pet_house = observe_pet_house_anchors_content(
            render, self.templates.pet_house_page_title, self.templates.pet_house_adopt_button,
        )
        if pet_house is not None:
            return PageObservation("pet_house", pet_house)
        craft = locate("craft_home_tab")
        if craft is not None:
            return PageObservation("craft_home", craft.score)
        shop = self.templates.shop_refresh_observer.observe_shop_anchors_content(render)
        if shop is not None:
            return PageObservation("shop_refresh", shop)
        for anchor, page, threshold in (
            ("worldboss_entry", "knights_home", KNIGHTS_ENTRY_THRESHOLD),
            ("lobby_worldboss_select_team", "worldboss_home", 0.82),
        ):
            match = locate(anchor, threshold)
            if match is not None:
                return PageObservation(page, match.score)
        # Keep the same bounded text check in original game pixels.
        region = frame_geometry.ContentSearchRegion(self._REGIONS["lobby_worldboss_select_team"])
        with trace_content_search(render, region) as pixels:
            height, width = pixels.shape[:2]
            match = confirm_text_template(
                pixels, self.templates.lobby_worldboss_select_team[0],
                (0, 0, width, height), SELECT_TEAM_TEXT, (width, height),
            )
            if match is not None:
                return PageObservation("worldboss_home", match.score)
        sanctuary = sanctuary_home_score_content(render, self.templates.sanctuary_forest_row)
        if sanctuary is not None:
            return PageObservation("sanctuary_home", sanctuary)
        return None

    def observe_expedition_home_anchors_content(self, render: np.ndarray) -> PageObservation:
        """Read the arrival anchor, not foreground or input authority."""
        if not valid_game_frame(render):
            return PageObservation("invalid", 0.0)
        anchor = self._locate(render, "expedition_home")
        if anchor is None:
            return PageObservation("unknown", 0.0)
        return PageObservation("expedition_home", anchor.score)

    def observe_tower_home_anchors_content(self, render: np.ndarray) -> PageObservation:
        """Read both arrival anchors, without deciding foreground or authorizing input."""
        if not valid_game_frame(render):
            return PageObservation("invalid", 0.0)
        return self._tower_home_observation(render) or PageObservation("unknown", 0.0)

    def _tower_home_observation(self, screen: np.ndarray) -> PageObservation | None:
        button = self._locate(screen, "tower_home")
        if button is None:
            return None
        title = find_exact_content_text(
            screen, _TOWER_HOME_TITLE_REGION, "欧多马顿塔",
        )
        return PageObservation("tower_home", button.score) if title is not None else None

    def observe_battle_menu_anchors_content(self, render: np.ndarray) -> PageObservation:
        """Measure battle menu anchors without a compatibility frame or input authority."""
        if not valid_game_frame(render):
            return PageObservation("invalid", 0.0)

        def locate(name: str) -> Match | None:
            return self._locate(render, name)

        return (
            self._battle_menu_observation(locate)
            or self._observe_optional_battle_tab(render, locate)
            or PageObservation("unknown", 0.0)
        )

    def _observe_optional_battle_tab(
        self, rgb: np.ndarray, locate: Callable[[str], Match | None],
    ) -> PageObservation | None:
        title = locate("expedition_battle_title")
        if title is None:
            return None
        frame_geometry.require_render_frame(rgb)
        general = inspect_battle_tab(
            rgb, title, "general",
            (self.templates.battle_general_tab[0], self.templates.battle_general_active),
        )
        season = inspect_battle_tab(
            rgb, title, "season",
            (self.templates.expedition_season_tab, self.templates.expedition_season_active),
        )
        if (
            general.state == season.state == "unselected"
            and season.target is not None
            and has_optional_tab_selected(rgb, title, season.target)
        ):
            return PageObservation("battle_other_menu", title.score)
        return None

    @staticmethod
    def _battle_menu_observation(locate: Callable[[str], Match | None]) -> PageObservation | None:
        """Read the ordered, title-backed original-frame menu evidence."""
        title = locate("expedition_battle_title")
        if title is None:
            return None
        # 未选中的赛季标签在一般页也能命中，必须最后检查。
        for anchor, page in (
            ("battle_general_active", "battle_menu"),
            ("expedition_season_active", "season_menu"),
            ("expedition_season_tab", "battle_other_menu"),
        ):
            tab = locate(anchor)
            if tab is not None:
                return PageObservation(page, min(title.score, tab.score))
        return None

    def _observe_page(
        self, screen: np.ndarray,
    ) -> PageObservation:
        frame_geometry.require_render_frame(screen)

        def shadow_anchor(
            name: str, threshold: float | None = None, *, lobby_text_fallback: bool = False,
        ) -> Match | None:
            args = () if threshold is None else (threshold,)
            kwargs = {"lobby_text_fallback": True} if lobby_text_fallback else {}
            return self._locate(screen, name, *args, **kwargs)

        if not valid_game_frame(screen):
            return PageObservation("invalid", 0.0)

        # Page-priority checks share the same exact windows as the popup guard.
        popup_close = find_friendship_points_popup_close(
            screen,
            self.templates.friendship_points_title,
            self.templates.friendship_points_close,
        )
        if popup_close is not None:
            return PageObservation("friendship_points_popup", popup_close.score)

        # 骑士团签到达成度弹窗优先于底页；覆盖使 worldboss_entry 从0.9890降至0.4477。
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

        # 首领辅助奖励覆盖主页，须先于 worldboss_entry 和选择队伍判据识别。
        support_reward_close = find_worldboss_support_reward_close(
            screen,
            self.templates.worldboss_support_reward_title,
            self.templates.worldboss_support_reward_close,
        )
        if support_reward_close is not None:
            return PageObservation(
                "worldboss_support_reward_popup", support_reward_close.score
            )

        # 段位升级奖励优先于段位提升，底层确认按钮仍可达0.999。
        reward_close = find_arena_rank_reward_close(
            screen,
            self.templates.arena_rank_reward_title,
            self.templates.arena_rank_reward_close,
            render_compensation=self.templates.render_compensation,
        )
        if reward_close is not None:
            return PageObservation("arena_rank_reward_popup", reward_close.score)

        rank_confirm = find_rank_promotion_confirm(
            screen,
            self.templates.arena_rank_promotion_arrow,
            self.templates.arena_rank_confirm,
            ARENA_RANK_CONFIRM_THRESHOLD,
            render_compensation=self.templates.render_compensation,
        )
        if rank_confirm is not None:
            return PageObservation("arena_rank_promotion", rank_confirm.score)

        exit_dialog = self._exit_dialog_observation(shadow_anchor)
        if exit_dialog is not None:
            return exit_dialog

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

        # 模态弹窗 > 快捷菜单 > 底页；菜单以两个专有入口图标同时命中确认。
        # 三张菜单帧网格分1.0000/0.9978/0.7987，低分为礼物遮挡；
        # 两图标最低0.997，218张样本中各仅三张菜单帧过阈，次高0.41/0.44。
        quick_menu = self._quick_menu_observation(shadow_anchor)
        if quick_menu is not None:
            return quick_menu

        if (tab := self.templates.summon.list_page(screen)) is not None:
            return PageObservation("summon_list", tab.score)

        if (store := self.templates.daily_store.store(screen)) is not None:
            return PageObservation("daily_store", store.score)

        # 成就页使用路线共用标题模板，优先级低于快捷菜单。
        achievement_title = self._locate(screen, "achievement_page_title")
        if achievement_title is not None:
            return PageObservation("achievement", achievement_title.score)

        # 快捷菜单优先；小屋标题与前景的领养按钮同时可见才确认到达。
        house_score = observe_pet_house_anchors_content(
            screen, self.templates.pet_house_page_title, self.templates.pet_house_adopt_button,
        )
        if house_score is not None:
            return PageObservation("pet_house", house_score)

        # 工坊制作子页使用首格选中态，不能仅凭所有子页共有的工坊标题。
        craft_tab = shadow_anchor("craft_home_tab")
        if craft_tab is not None:
            return PageObservation("craft_home", craft_tab.score)

        shop_observer = self.templates.shop_refresh_observer
        shop_observation = shop_observer.observe(screen)
        if shop_observation.page is ShopPage.SHOP:
            scores = shop_observation.scores or {}
            confidence = min(
                scores.get("shop_title", 0.0),
                scores.get("refresh_button_3", 0.0),
                scores.get("buy_button", 0.0),
            )
            return PageObservation("shop_refresh", confidence)

        # 骑士团及首领战主页顶部标题相同，按专有入口与按钮形态区分。
        # 骑士团入口0.9890、跨页0.4210；首领选择队伍1.0000/0.9161、跨页0.4192。
        # 管理辅助队伍为另一合法按钮形态；选择队伍模板在该样本仅0.5107。
        worldboss_entry = self._locate(screen, "worldboss_entry", KNIGHTS_ENTRY_THRESHOLD)
        if worldboss_entry:
            return PageObservation("knights_home", worldboss_entry.score)
        select_team = self._locate(screen, "lobby_worldboss_select_team")
        # 双端共用文字兜底。
        if select_team is None:
            with trace_content_search(screen, frame_geometry.ContentSearchRegion((1450, 938, 470, 130))) as window:
                size = (window.shape[1], window.shape[0])
                select_team = confirm_text_template(
                    window, self.templates.lobby_worldboss_select_team[0],
                    (0, 0, *size), SELECT_TEAM_TEXT, size,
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

        lobby_score = self._lobby_anchors_score(shadow_anchor)
        if lobby_score is not None:
            return PageObservation("lobby", lobby_score)

        expedition_home = shadow_anchor("expedition_home")
        if expedition_home:
            return PageObservation("expedition_home", expedition_home.score)

        # 月塔以入场按钮与专有标题两维确认，排除月光剧场同形按钮。
        tower_home = self._tower_home_observation(screen)
        if tower_home is not None:
            return tower_home

        # 活动页判定低于大厅，lobby_activity 在大厅上可达1.0000。
        # 选中态依据固定白字（0.8924~1.0000，未选中0.25~0.34），
        # 前往活动页按钮只供点击定位。
        web_community = locate_original_web_community(screen, self.templates.web_community)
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

        # 入口行可能滚出视野；活动骨架独立确认页面，随后才允许页内扫描。
        activity_shell = self._locate(screen, "activity_page_shell", 0.90)
        if activity_shell:
            return PageObservation("activity_menu", activity_shell.score)

        battle_menu = self._battle_menu_observation(shadow_anchor)
        if battle_menu is not None:
            return battle_menu
        battle_menu = self._observe_optional_battle_tab(screen, shadow_anchor)
        if battle_menu is not None:
            return battle_menu

        arena_title = shadow_anchor("arena_mode_title")
        novice = shadow_anchor("novice_arena")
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
        def exact_title(region, text):
            with trace_content_search(screen, frame_geometry.ContentSearchRegion(region)) as pixels:
                size = pixels.shape[1], pixels.shape[0]
                return find_exact_text(pixels, (0, 0, *size), text, size)

        side_title = exact_title((85, 8, 220, 72), "支线故事")
        if side_title:
            theater = exact_title((1645, 513, 275, 80), "月光剧场")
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
        arena = shadow_anchor("arena_ready", self._arena_thresholds["list_ready"])
        if arena:
            return PageObservation("arena_ready", arena.score)
        return PageObservation("unknown", 0.0)

    def _capture(self) -> tuple[np.ndarray, PageObservation]:
        screen = self.runtime.capture()
        if self.runtime.diagnostic_dir is not None:
            self.runtime.save_current_frame(screen)
        observation = self.observe(screen)
        if observation.name != "unknown":
            self.unknown_popup.reset()
        return screen, observation

    def _dismiss_global_popup(
        self, screen: np.ndarray, observation: PageObservation
    ) -> bool:
        frame_geometry.require_render_frame(screen)
        if observation.name != "friendship_points_popup":
            if observation.name != "arena_rank_promotion":
                return False
            close = find_rank_promotion_confirm(
                screen,
                self.templates.arena_rank_promotion_arrow,
                self.templates.arena_rank_confirm,
                ARENA_RANK_CONFIRM_THRESHOLD,
                render_compensation=self.templates.render_compensation,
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
        with operation_basis(self.runtime, screen):
            point = close.center
            if not frame_geometry.is_content_point(point):
                raise RuntimeError(f"全局弹窗[{page_label(observation.name)}]关闭点落在原图之外")
            self.runtime.click(
                point, action
            )
        return True

    def _recover_story(
        self,
        screen: np.ndarray,
        observation: PageObservation,
        attempts: _StoryRecoveryAttempts,
    ) -> bool:
        frame_geometry.require_render_frame(screen)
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
        with operation_basis(self.runtime, screen):
            self.runtime.click(match.center, action)
        return True

    def return_home(
        self,
        *,
        stop_probe: Optional[Callable[[np.ndarray], bool]] = None,
        original_closeout_page: Callable[[np.ndarray], str | None] | None = None,
    ) -> np.ndarray:
        """调用公共返回大厅流程，注入页面观察、路障处理和接力钩子。

        页面身份与弹窗判据由导航层维护。退出确认框应显式点「取消」，
        不走通用 ESC 兜底。
        """
        if self._home_return_templates is None:
            self._home_return_templates = build_home_return_templates(
                self._template_root, self.templates
            )
        story_recovery = _StoryRecoveryAttempts()

        def observe(screen: np.ndarray) -> str:
            name = self.observe(screen).name
            if name == "unknown" and original_closeout_page is not None:
                return original_closeout_page(screen) or name
            return name

        return return_home_v2(
            templates=self._home_return_templates,
            runtime=self.runtime,
            observe=observe,
            dismiss=lambda screen: self._dismiss_roadblock(screen, story_recovery),
            stop_probe=stop_probe,
            # 返回大厅的无效帧上限使用本导航器的转场预算。
            invalid_frame_limit=self.transition_frames,
            sleep=self.sleep,
            poll_seconds=self.poll_seconds,
        )

    def _dismiss_roadblock(
        self, screen: np.ndarray, story_recovery: _StoryRecoveryAttempts
    ) -> bool:
        """处理系统弹窗、剧情演出或退出确认框；已处理则返回 True，要求重新观察。

        对退出确认框，只点击识别到的「取消」按钮；缺少取消锚点时报错。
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
            with operation_basis(self.runtime, screen):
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

        执行器按 ``modes.MODE_SPECS[...].navigation_plan`` 执行路线声明，不包含具名路线分派。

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

        转场等待期间识别竞技场枢纽页签，按路线选项切换到交战对手或 NPC 对战，
        随后由 ``arena_ready`` 判据验收。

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
        with operation_basis(self.runtime, screen):
            self.runtime.click(point, action)
        return True

    def _locate_battle_switch(self, screen: np.ndarray, anchor: str) -> Match | None:
        """Fallback only after normal matching fails on a confirmed battle menu."""
        if self._observe_page(screen).name not in ("battle_menu", "season_menu", "battle_other_menu"):
            return None
        title = self._locate(screen, "expedition_battle_title")
        if title is None:
            return None
        frame_geometry.require_render_frame(screen)
        if anchor == "battle_general_tab":
            state = inspect_battle_tab(
                screen, title, "general",
                (self.templates.battle_general_tab[0], self.templates.battle_general_active),
            )
        else:
            state = inspect_battle_tab(
                screen, title, "season",
                (self.templates.expedition_season_tab, self.templates.expedition_season_active),
            )
        if state.state != "unselected" or state.target is None:
            return None
        return state.target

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
        self.unknown_popup.reset()
        self.lobby_spectator_wake.reset()
        # 等待来源页身份；仅已确认页面内允许对缺失点击目标扫描。
        source_screen = (
            source_screen if source_screen is not None else self._wait_for_page(source)
        )
        targets = (target,) if isinstance(target, str) else target
        battle_tab_switch = (
            anchor == "battle_general_tab" and targets == ("battle_menu",)
            or anchor == "expedition_season_tab" and targets == ("season_menu",)
        )
        if battle_tab_switch and source_screen is not None:
            observed_source = self._observe_page(source_screen).name
            # Maze can arrive on the optional tab while the plan's nominal
            # source is Season. Retries must wait on the observed page.
            if observed_source in targets:
                return source_screen
            if observed_source in ("battle_menu", "season_menu", "battle_other_menu"):
                source = observed_source
        target_label = "/".join(targets)
        retry_reason = f"导航重试 {action}"
        # 「扫完仍找不到 ⇒ 先退一层再试」只做一次（见下面的分支）。
        def locate_anchor(screen: np.ndarray, threshold: float) -> Match | None:
            if battle_tab_switch:
                # A label template can still match a changing or obscured tab.
                # Keep the established click point only after its own state
                # proves that the target is not selected on this same frame.
                state_target = self._locate_battle_switch(screen, anchor)
                if state_target is None:
                    return None
                return self._locate(screen, anchor, threshold) or state_target
            return self._locate(screen, anchor, threshold, lobby_text_fallback=source == "lobby")

        backed_off = False
        commission_close_at: float | None = None
        for attempt in range(1, 5):
            threshold = LOBBY_STORY_THRESHOLD if anchor == "lobby_story" else 0.82
            gate_match = None
            current_activity_layout = False
            if fixed_point is not None and anchor == "web_activity_gate":
                # Follow the current button; only the established non-arrow layout
                # permits the validated literal point when its glow obscures the template.
                gate_match = locate_anchor(source_screen, threshold)
                current_activity_layout = gate_match is None and self._locate(
                    source_screen, "activity_more_selected_arrow"
                ) is not None
            if fixed_point is not None and gate_match is None and not current_activity_layout:
                # 固定点适用于已确认来源页的控件；动态遮挡可能压低模板分数
                # （活动按钮光球遮挡样本为 0.7282）。仍按同一目标页验收与重试预算执行。
                offset = self._click_offset(anchor)
                frame_geometry.require_render_frame(source_screen)
                click_point = fixed_point[0] + offset[0], fixed_point[1] + offset[1]
                if not frame_geometry.is_content_point(click_point):
                    raise ValueError("导航固定点不在原图内")
            else:
                match = gate_match or locate_anchor(source_screen, threshold)
                if match is None:
                    # 过渡帧可能已能确认来源页，但入口控件尚未渲染完成。
                    # 锚点未命中时先等来源页稳定，再匹配一次。
                    freeze_before_retry(self.runtime, retry_reason)
                    self.runtime.log(
                        f"模式=导航 页面={page_label(source)} 目标={target_label} "
                        f"动作={action} 重试=重新等待稳定来源页（锚点未识别）"
                    )
                    source_screen = self._wait_for_page(source)
                    match = locate_anchor(source_screen, threshold)
                    if match is None and scroll_before_retry is not None:
                        # 已确认活动页内缺入口时，两方向有界扫描（LIMIT + 2×LIMIT）。
                        # 扫描失败不猜测点击位置。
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
                        # 活动详情也可能共享活动标题但不含目标行。
                        # 扫描耗尽后仅返回一层，再核对当前身份并就地识别；
                        # 不在活动页则立即报错，不继续返回大厅。
                        backed_off = True
                        swipes = getattr(self, "_scan_swipes_done", 0)
                        self.runtime.log(
                            f"模式=导航 页面={page_label(source)} "
                            f"目标={target_label} 动作={action} 锚点={anchor} "
                            "原因=上下扫描后仍未识别到锚点 动作=按返回退一层再试一次"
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
                                f"（已经在页内上下扫过 {swipes} 屏，仍未识别到锚点；"
                                "按一次返回后识别到"
                                f"[{page_label(observation_after.name)}]，不再判为来源页）"
                            )
                        # 退回后**仍判为活动页** ⇒ 说明退回的很可能就是活动列表首页
                        # （两页的身份都是 ``activity_menu``）。就地再认一次；
                        # 还认不到就收手，**不再扫第二遍** —— 那一行在详情页上根本不存在，
                        # 多扫一轮只是把失败拖长。
                        match = self._locate(
                            screen_after,
                            anchor,
                            threshold,
                            lobby_text_fallback=source == "lobby",
                        )
                        if match is None:
                            raise RuntimeError(
                                f"页面[{page_label(source)}]缺少导航锚点 {anchor}"
                                f"（已经在页内上下扫过 {swipes} 屏，仍未识别到锚点；"
                                "按一次返回后仍判为活动页，"
                                "仍未识别到目标锚点）"
                            )
                        source_screen = screen_after
                    if match is None:
                        swipes = getattr(self, "_scan_swipes_done", 0)
                        raise RuntimeError(
                            f"页面[{page_label(source)}]缺少导航锚点 {anchor}"
                            f"（页内扫描次数={swipes}，仍未识别到锚点）"
                        )
                offset = self._click_offset(anchor)
                click_point = (match.center[0] + offset[0], match.center[1] + offset[1])
            self.runtime.log(
                f"模式=导航 页面={page_label(source)} 目标={target_label} "
                f"动作={action} 尝试={attempt}/4"
            )
            with operation_basis(self.runtime, source_screen):
                frame_geometry.require_render_frame(source_screen)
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
            input_channel_checked = False
            last_source: Optional[np.ndarray] = None
            for _ in range(self.transition_frames):
                screen, observation = self._capture()
                is_stable = stable.update(observation.name)
                if is_stable and "season_menu" in targets and observation.name in ("unknown", "season_menu"):
                    notice = find_season_commission_close(screen)
                    if notice is not None:
                        if commission_close_at is None:
                            with operation_basis(self.runtime, screen):
                                point = notice.center
                                if not frame_geometry.is_content_point(point):
                                    raise SharedNoticeCloseUnconfirmed("暗影情报商人委托提示关闭点落在原图之外")
                                self.runtime.click(
                                    point, "关闭暗影情报商人委托提示",
                                )
                            commission_close_at = self.now()
                        elif self.now() - commission_close_at >= self._COMMISSION_CLOSE_TIMEOUT_SECONDS:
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
                    # 2026-12-23 现场（E7-20261223-1952-5596）：大厅点秘密商店
                    # （lobby_shop_entry 0.9946 / 阈 0.82）后落入观赏模式，原转场等待
                    # 只观察不唤醒 ⇒ 15 帧后超时。仅「从大厅出发」的转场复用同一套
                    # 有界唤醒；点中心退出展示后由既有「提前重试」重新点原动作。
                    if source == "lobby":
                        spectator = self.lobby_spectator_wake.handle(
                            screen, context="等大厅"
                        )
                        if spectator is SpectatorWakeResult.CLICKED:
                            self.unknown_popup.reset()
                            self.sleep(self.poll_seconds)
                            continue
                    if self.unknown_popup.handle(
                        screen, context=f"导航:{page_label(source)}→{target_label}",
                    ):
                        stable.reset()
                        self.sleep(self.poll_seconds)
                        continue
                    wake_result = self.unknown_screen_wake.handle(
                        screen,
                        context=f"导航:{page_label(source)}→{target_label}",
                    )
                    if wake_result is UnknownWakeResult.WAITING:
                        self.sleep(self.poll_seconds)
                        continue
                    # 来源已离开、目标未稳定时只等待；静止白屏也可能是正常加载。
                    # H5实测加载29秒；handle() 仍负责未知画面记账及诊断，
                    # 不因等待分支跳过留证。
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
                    with operation_basis(self.runtime, screen):
                        if not frame_geometry.is_content_point(self._HERO_DETAIL_TAB_POINT):
                            raise ValueError("英雄信息页签不在原图内")
                        self.runtime.click(
                            self._HERO_DETAIL_TAB_POINT,
                            "切换英雄信息",
                        )
                    hero_detail_last_click_at = self.now()
                    hero_detail_wait_logged = False
                    stable.reset()
                    self.sleep(self.poll_seconds)
                    continue
                # 验收窗口耗尽且来源仍在，有剩余点击预算才交外层重试。
                if is_stable and verify_started is not None:
                    if left_page(source, observation.name):
                        self.runtime.log(
                            f"模式=导航 点击验收=生效 "
                            f"从={page_label(source)} "
                            f"到={page_label(observation.name)} "
                            f"耗时={self.now() - verify_started:.1f}秒"
                        )
                        verify_started = None
                    elif (
                        attempt < 4
                        and observation.name not in targets
                        and self.now() - verify_started >= self._CLICK_VERIFY_SECONDS
                    ):
                        freeze_before_retry(self.runtime, retry_reason)
                        self.runtime.log(
                            f"模式=导航 点击验收=无效 "
                            f"页面={page_label(source)} 动作={action} "
                            f"已等={self._CLICK_VERIFY_SECONDS:.0f}秒 "
                            f"状态=提前重试 尝试={attempt}/4"
                        )
                        if attempt == 2 and not input_channel_checked:
                            # 通道探测可能耗时；完成后重新确认来源，不能沿用探测前的帧。
                            self.runtime.ensure_input_channel()
                            input_channel_checked = True
                            stable.reset()
                            continue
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
                self.sleep(self.poll_seconds)
            # 只使用本轮验收明确允许重试的稳定来源帧，不使用转场前缓存。
            if last_source is not None and attempt < 4:
                source_screen = last_source
                self.runtime.log(
                    f"模式=导航 页面={page_label(source)} 等待=无转场 "
                    f"重试={attempt}/4"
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
        self.unknown_popup.reset()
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
                        self.unknown_popup.reset()
                        self.sleep(self.poll_seconds)
                        continue
                if self.unknown_popup.handle(screen, context=f"导航:等待{page_label(expected)}"):
                    stable.reset()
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

        活动入口位置随列表内容及滚动状态变化，固定搜索区域无法覆盖全部列表。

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
        expanded_once = False

        def _probe(frame: np.ndarray) -> tuple[np.ndarray, Optional[Match], bool]:
            """返回最新截图、要点的 match、目标态是否已经达成。

            ⚠️ 顺序不能换，三个出口一个都不能少：
            1. 先认 ``anchor``（未选中态）—— 认到就点它；
            2. 再认 ``sibling``（选中态）—— 认到说明目标态**已经在了**，
               绝不能点（再点一下会把选中取消掉）；
            3. 新版分组折叠时确认箭头并展开；只在已验证的旧布局使用分组标题定位。
               新版不从标题推测行位置。
            """
            nonlocal fallback_logged, expanded_once
            # 每次滑动后必须重新确认原图页身份；旧帧不授权新输入。
            observed = self._observe_page(frame).name
            if observed in targets:
                return frame, None, True
            if observed != source:
                raise SceneEvidenceUnconfirmed(
                    f"活动页扫描期间页面身份变化：预期[{page_label(source)}]，"
                    f"识别到[{page_label(observed)}]，停止后续滑动"
                )
            found = self._locate(frame, anchor)
            if found is not None:
                return frame, found, False
            if sibling is not None:
                sibling_match = self._locate(frame, sibling)
                if sibling_match is not None:
                    # 那一行已经是**另一个态**了 ⇒ 说明这一步要达成的目标态已成立。
                    # 只有「那一态正是本步的目标」才认，否则仍然算没找到。
                    return frame, None, _ACTIVITY_ROW_STATE.get(sibling) in targets
            group = self._locate(frame, "activity_web_entry_label")
            if group is not None:
                folded = self._activity_fold_marker(frame, group)
                if folded is None:
                    return frame, None, False
                if expanded_once:
                    raise SceneEvidenceUnconfirmed("网页活动入口仍然折叠，停止后续输入")
                expanded_once = True
                with operation_basis(self.runtime, frame):
                    self.runtime.click(folded.center, "展开网页活动入口")
                for _ in range(8):
                    self.sleep(self.poll_seconds)
                    frame = self.runtime.capture()
                    observed = self._observe_page(frame).name
                    if observed in targets:
                        return frame, None, True
                    if observed != source:
                        raise SceneEvidenceUnconfirmed("展开网页活动入口后页面身份变化")
                    fresh_group = self._locate(frame, "activity_web_entry_label")
                    if fresh_group is not None and self._activity_fold_marker(
                        frame, fresh_group, expanded=True
                    ) is not None:
                        return _probe(frame)
                raise SceneEvidenceUnconfirmed("网页活动入口未确认展开，停止后续输入")
            if fallback is None:
                return frame, None, False
            entry_anchor, (offset_x, offset_y) = fallback
            entry = self._locate(frame, entry_anchor)
            if entry is None:
                return frame, None, False
            target_y = entry.center[1] + offset_y
            # 标题贴在画面底部时，它下面那一行已经被裁掉了 —— 不蒙着点画面外。
            if not 0 <= target_y < frame.shape[0] - 40:
                return frame, None, False
            if not fallback_logged:
                self.runtime.log(
                    f"模式=导航 页面={page_label(source)} 动作={action} "
                    f"锚点={anchor} 依据=分组标题兜底"
                    f"（{entry_anchor} {entry.score:.4f} @ {entry.center}）"
                )
                fallback_logged = True
            return (
                frame,
                Match(
                    center=(entry.center[0] + offset_x, target_y),
                    score=entry.score,
                    scale=entry.scale,
                ),
                False,
            )

        screen = self.runtime.capture()
        screen, match, reached = _probe(screen)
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
            with operation_basis(self.runtime, screen):
                frame_geometry.require_render_frame(screen)
                start, end = (ACTIVITY_SCROLL_X, start_y), (ACTIVITY_SCROLL_X, end_y)
                if not (frame_geometry.is_content_point(start) and frame_geometry.is_content_point(end)):
                    raise ValueError("活动扫描手势不在原图内")
                self.runtime.swipe(
                    start, end,
                    ACTIVITY_SCROLL_MS, f"活动页左列{direction}",
                )
            self._scan_swipes_done = index
            screen = self.runtime.capture()
            screen, match, reached = _probe(screen)
            if match is not None:
                return screen, match, False
            if reached:
                return screen, None, True
        # 有界双向扫描未找到目标时保留诊断画面。
        if self.runtime.diagnostic_dir is not None:
            self.runtime.save_diagnostic("activity_entry_missing")
        # 单独记录网页活动分组锚点未命中；不据此推断账号权限或版本差异。
        if fallback is not None and self._locate(screen, fallback[0]) is None:
            self.runtime.log(
                f"模式=导航 页面={page_label(source)} 动作={action} "
                f"锚点={anchor} 结论=扫描未找到目标，末帧网页活动分组锚点未命中"
            )
        return screen, None, False

    def _diagnostic(self, label: str):
        if self.runtime.diagnostic_dir is None:
            return "not-configured"
        return self.runtime.save_diagnostic(label)
