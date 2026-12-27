"""Fail-closed navigation from any supported Epic Seven page."""

from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from time import sleep as default_sleep
from typing import Callable, Optional

import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.battle_supervisor import valid_game_frame, valid_game_frame_content
from auto_game_unified.core.matcher import (
    MATCH_MODE_RAW,
    MATCH_MODE_SMOOTH,
    MATCH_MODE_WHITE_MASK,
    Match,
    find_best_template,
    load_template,
    locate_with_fallback,
)
from auto_game_unified.core.recognition_trace import trace_content_search, trace_reference_window
from auto_game_unified.core.runtime import Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.core.failure_history import freeze_before_retry, operation_basis, retry_recovered
from auto_game_unified.core.vision_session import read_profile_atom
from auto_game_unified.core.supervisor import (
    DEFAULT_ACTION_RETRY_SECONDS,
    StableObservation,
    left_page,
)
from auto_game_unified.games.epic7.evidence.community_entry import (
    WEB_COMMUNITY_REGION,
    WEB_COMMUNITY_THRESHOLD,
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
    LOBBY_CONTENT_REGIONS,
    LOBBY_TEXT_ANCHORS,
    locate_battle_in_unpadded_render,
    locate_battle_on_content,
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


REFERENCE_SIZE = (1982, 1132)

# 段位提升确认框的「箭头 + 确认」联合判据门槛，两端共用。
ARENA_RANK_CONFIRM_THRESHOLD = 0.90

# 左侧竖排菜单的**统一扫描带**（1982x1132 画布）。菜单项会随账号进度增减而整体上移/下移，
# 例如没有「光辉里程碑」时，下面三项比有该项的账号高约 93px。按单项写死 y 区间
# 会漏掉少菜单项的账号；整条菜单带一次扫完，命中哪里就点哪里。
# 只覆盖左侧 240px 宽、y=250~950 的有限区域，不放大到整屏，避免把别的页面混进来。
LEFT_MENU_REGION = SHOP_REFRESH_REGIONS["lobby_shop_entry"]

# 图标只取避开角标的稳定部分。相对命中中心还原按钮落点，菜单缺项时随图标移动。
_LEFT_ICON_OFFSETS = {
    "lobby_sanctuary": (1, 45),
    "lobby_shop_entry": (-14, 4),
    "lobby_activity": (-16, 25),
}

# 白字文字候选的固定阈值（与 ``lobby_story_tight_white`` 同把尺子）。
WHITE_TEXT_THRESHOLD = 0.90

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
# 匹配退化为处处1.0000，中心漂到(1821,75)而非(1862,106)。
# 先排除 RGB/BGR 通道错误：错色帧0.4685，正确通道同帧0.9979。
# 纯色锚点不得登记白掩膜。

# 原样口径候选全部不过阈时才试的白字候选。口径与阈值各自独立，
# 不拿白字分去和原样分比高低（见 docs/decisions/0012）。
#
# 登记的条件只有一条：**控件上确实有稳定中文标签，而原样模板裁的是图标**。
# 图标会挂未读角标、会换配色、会随主题变暗，文字都不会。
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


# Explicitly migrated anchors for the read-only content-coordinate shadow.
_CONTENT_SHADOW_ANCHORS = frozenset({
    "exit_title", "exit_cancel", "exit_title_updated", "exit_cancel_updated",
    "quick_menu_hero", "quick_menu_knights",
    "lobby_story", "lobby_story_tight_white", "lobby_arena", "lobby_battle", "lobby_side_story",
    "expedition_battle_title", "battle_general_active", "expedition_season_active",
    "expedition_season_tab", "arena_mode_title", "novice_arena", "craft_home_tab",
    "expedition_entry", "expedition_home", "arena_ready", "tower_home",
    "achievement_page_title", "worldboss_entry", "lobby_worldboss_select_team",
})

# Anchors here have no dependence on even local legacy padding.
_STRICT_CONTENT_SHADOW_ANCHORS = frozenset({
    "craft_home_tab", "arena_ready", "worldboss_entry",
})
_TOWER_HOME_TITLE_REGION = (0, 230, 500, 125)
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
    # 「准备战斗」按钮换皮版；PC 还有第二套渲染，见 _load_navigation_candidates。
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
    # 「特别的时间之书」按钮；PC 两套渲染互为候选，见 _load_navigation_candidates。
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
    shared_only: bool = False


def _load_optional_template(path) -> Optional[np.ndarray]:
    """PC 专属图：文件存在才加载，模拟器回落路径上没有这张图时为 None。"""
    return load_template(str(path)) if Path(path).is_file() else None


def _load_navigation_candidates(directory, basename: str) -> tuple[np.ndarray, ...]:
    """主图必载；``<basename>_alt.png`` 存在才追加为第二候选（缺失不报错）。

    两种用途，机制同一条：

    * PC 专用候选位于 ``pc/``；模拟器缺少该候选时只加载主图。
      标定互比分数：特别的时间之书 0.7720，准备战斗 0.8515。
    * 跨端共享的另一种真实外观与主图并列；登记前须排除抓图通道差异。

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
        expedition_home=load_template(str(navigation / "expedition_home.png")),
        # 310×60 故事入口模板中心标定(1745,340)，偏移(45,-14)，目标(1790,326)。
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
    # 实测 176 张 1982×1132 夹具（runtime_logs/_probe_back_arrow.py）：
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

    _REGIONS = {
        "lobby_story": (1450, 220, 480, 200),
        # 抗背景第二形态与原模板同区域，只是换了裁图和比对口径。
        "lobby_story_tight_white": (1450, 220, 480, 200),
        "lobby_arena": (1600, 520, 330, 220),
        "lobby_battle": (1650, 430, 332, 220),
        "lobby_hero": (1400, 980, 180, 130),
        # 装备图标选中态（蓝色高亮+剑盾）；搜索区完整覆盖高亮块 y 263~358。
        "hero_equipment_tab_active": (0, 235, 155, 150),
        "imprint_button_normal": (1000, 900, 250, 200),
        "exit_title": (650, 400, 700, 280),
        "exit_cancel": (550, 620, 500, 260),
        "exit_title_updated": (650, 400, 700, 280),
        "exit_cancel_updated": (550, 620, 500, 260),
        "arena_mode_title": (0, 52, 350, 163),  # 两种来源都从可见标题区的首行开始。
        # 竞技场枢纽左侧栏「每周对战奖励」标题；与 evidence/arena.py 同名锚点同区同阈。
        "arena_hub_title": WEEKLY_REWARD_TITLE_REGION,
        "novice_arena": (400, 780, 650, 352),
        "story_back": (0, 40, 120, 120),
        "story_watch": (1450, 930, 470, 202),
        "story_ready": (1450, 930, 470, 202),
        "story_ready_updated": (1450, 930, 470, 202),
        "arena_ready": (700, 900, 520, 232),
        **dict.fromkeys(_LEFT_ICON_OFFSETS, LEFT_MENU_REGION),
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
        # 远征卡片会换位，覆盖整行；标题标定远征0.9541、战术0.3476、星座0.3258。
        # 卡片内容也会随赛季变（暗影商人样本0.4734），仅作点击目标，不参与判页。
        "expedition_entry": (400, 240, 1580, 260),
        "expedition_home": (1400, 880, 582, 252),
        # 215×120模板同尺寸窗口仅0.8001，全屏0.9805 @(1805,440)；
        # 400×220搜索区留足位移余量，覆盖两端。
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
        # 四格为常驻点击控件：218张中133张命中，不能用于页面身份。
        # 大厅类帧0.9668~1.0000，菜单已开等反例0.22~0.28。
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
        "worldboss_entry": (KNIGHTS_ENTRY_REGION[0], KNIGHTS_ENTRY_REGION[1] + frame_geometry.LEGACY_TOP, *KNIGHTS_ENTRY_REGION[2:]),
        # 世界首领战主页右下角「选择队伍」按钮。⚠️ 这里复用 evidence/world_boss.py
        # 的锚点图（不是 navigation 目录下的第二份），避免同一个控件维护两份模板。
        "lobby_worldboss_select_team": (WORLD_BOSS_REGIONS["select_team_button"][0], WORLD_BOSS_REGIONS["select_team_button"][1] + frame_geometry.LEGACY_TOP, REFERENCE_SIZE[0] - WORLD_BOSS_REGIONS["select_team_button"][0], WORLD_BOSS_REGIONS["select_team_button"][3]),
        # 圣域主页右侧第一行「精灵之森」：**只给 ``observe()`` 判页用**，不是点击目标
        # （点它是 ``sanctuary.py`` 状态机的事）。复用 evidence 那边的区域定义。
        "sanctuary_forest_row": (1650, 280, 270, 70),
        "tower_home": (TOWER_REGIONS["home_enter"][0], TOWER_REGIONS["home_enter"][1] + frame_geometry.LEGACY_TOP, REFERENCE_SIZE[0] - TOWER_REGIONS["home_enter"][0], TOWER_REGIONS["home_enter"][3]),
        # ---- 社区签到路线 ----
        # 活动骨架搜索带 y66~187 同时覆盖两版：380×45 @(0,130)、330×60 @(15,72)。
        # 550 帧标定：两种候选各有 8 / 10 张活动页过阈，反例最高 0.7001（阈 0.90）。
        "activity_page_shell": (0, 66, 400, 121),
        # 更多精彩活动位置随滚动变化，需在已确认活动页内扫描。
        # 440张标定帧的 y150~320 窄带，仅同一活动帧的四份样本过阈
        # （0.9959 @y258），其他436张均低于0.20。
        "activity_more": (0, 150, 420, 1000),
        # 活动选中态白字和「网页活动入口」分组标题在同一左列搜索带。
        # 白字模板属于**选中态**，所以与 ``activity_more_selected`` 同界；
        # 分组标题只服务兜底定位，不是判据（见 ``NavigationTemplates`` 上的说明）。
        "activity_more_text_white": (0, 150, 420, 1000),
        "activity_web_entry": (0, 150, 470, 1000),
        # 选中态与未选中态共用搜索带；实测位置y443/726/258。
        # 440帧窄带最高0.1848；369帧宽带六张过阈均选中态，次高0.3732。
        "activity_more_selected": (0, 150, 420, 1000),
        # 前往活动页按钮为点击目标；光球遮挡导致跨帧1.0000→0.7282。
        # 选中态由 activity_more_selected 独立确认。
        "web_activity_gate": (1500, 920, 420, 140),
        # 「网页活动列表」页右侧那一列按钮。「游戏社区」文字实测 x 1620~1732 /
        # y 245~267，区域罩住整列宽度以容纳左右留白。
        # ⚠️ 同上，**未复验**。
        "web_community": WEB_COMMUNITY_REGION,
    }
    # 点击偏移相对匹配中心；lobby_story 使用模板字段，lobby_arena 使用本表。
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
        battle_content_pilot: bool = True,
    ) -> None:
        self.templates = templates
        self._battle_content_pilot = battle_content_pilot
        # 进竞技场时若游戏记住了上次页签、落在非对战页上，按这个选项切回：
        # ``player`` → 交战对手，``npc`` → NPC 对战。默认与路线选项默认值一致。
        self.arena_opponent_source = arena_opponent_source
        # 两端共用支线故事入口搜索区，保留原候选及阈值。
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
        self.unknown_popup = UnknownPopupObserver(runtime)
        # 大厅观赏模式唤醒：只在「等大厅」上下文启用，有界（2 次），点完由本层
        # 正常的 observe 链路验收是否恢复 UI。与 unknown_screen_wake 分开持有状态。
        self.lobby_spectator_wake = LobbySpectatorWake(runtime)
        # 上一次页内扫描实际滑了几下（只用来把失败文案写成人话：
        # 「已经在页内上下扫过 N 屏，仍不在画面里」）。
        self._scan_swipes_done = 0
        # 首次调用返回大厅时才加载相应模板。
        self._home_return_templates: Optional[HomeReturnTemplates] = None

    def _raw_navigation_capture(self, screen: np.ndarray) -> bool:
        if getattr(self.runtime, "raw_landscape_capture", False) is not True:
            return False
        frame_geometry.require_render_frame(screen)
        return True

    def _locate(
        self,
        screen: np.ndarray,
        name: str,
        threshold: float = 0.82,
        *,
        lobby_text_fallback: bool = False,
        content_render: np.ndarray | None = None,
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
        raw_capture = self._raw_navigation_capture(screen)
        if raw_capture:
            if content_render is not None and content_render is not screen:
                raise ValueError("raw navigation requires the same source frame")
            content_render = screen
        if raw_capture and name == "novice_arena":
            return self._locate_arena_entry_label(screen)
        if content_render is not None and not raw_capture and name not in _CONTENT_SHADOW_ANCHORS:
            raise ValueError("anchor does not support content shadow inspection")

        @contextmanager
        def localize(region):
            if content_render is None:
                yield screen, region, REFERENCE_SIZE, (0, 0)
                return
            if raw_capture:
                physical = LOBBY_CONTENT_REGIONS.get(name) if region == self._REGIONS[name] else None
                if physical is None:
                    x, y, w, h = region
                    visible = frame_geometry.clip_legacy_region_to_render(
                        (x, y, min(w, REFERENCE_SIZE[0] - x), min(h, REFERENCE_SIZE[1] - y))
                    )
                    if visible is None:
                        raise ValueError("导航识别区在游戏内容之外")
                    physical = frame_geometry.ContentSearchRegion(visible)
                x, y, w, h = physical.rect
                with trace_content_search(content_render, physical) as pixels:
                    yield pixels, (0, 0, w, h), (w, h), (x, y)
                return
            if name in _STRICT_CONTENT_SHADOW_ANCHORS:
                physical = frame_geometry.ContentSearchRegion.from_legacy(region)
                x, y, w, h = physical.rect
                origin = (x, y + frame_geometry.LEGACY_TOP)
                with trace_content_search(content_render, physical) as pixels:
                    yield pixels, (0, 0, w, h), (w, h), origin
                return
            x, y, w, h = frame_geometry.visible_reference_region(region)
            roi = frame_geometry.render_roi_for_legacy_region(content_render, region, clip_reference=True)
            if roi is None:
                raise ValueError("navigation search region is outside game content")
            yield roi.pixels, (0, 0, w, h), (w, h), (x, y)

        def to_reference(match, origin):
            if match is None or origin == (0, 0):
                return match
            x, y = origin
            return Match((x + match.center[0], y + match.center[1]), match.score, match.scale)

        def search(region, reader):
            with localize(region) as (pixels, box, size, origin):
                return to_reference(reader(pixels, box, size), origin)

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
                sx = 1.0 if raw_capture else screen.shape[1] / REFERENCE_SIZE[0]
                sy = 1.0 if raw_capture else screen.shape[0] / REFERENCE_SIZE[1]
                return Match(
                    center=(best.center[0] + round(dx * sx),
                            best.center[1] + round(dy * sy)),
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
            with localize((1680, 380, 250, 130)) as (pixels, box, size, origin):
                template = self.templates.lobby_side_story
                match = find_best_template(pixels, template, box, size)
                if match is not None and match.score >= 0.77:
                    match = corroborate_text_candidate(pixels, template, box, "支线故事", size, match)
                    return to_reference(match, origin)
        if name == "lobby_battle":
            match = search((1750, 517, 145, 56), lambda pixels, box, size: find_best_template(
                pixels, self.templates.lobby_battle, box, size, mode=MATCH_MODE_SMOOTH,
            ))
            if match is not None and match.score >= threshold:
                badge = search((1750, 465, 130, 54), lambda pixels, box, size: find_exact_text(
                    pixels, box, "EVENT", size,
                ))
                sx = 1.0 if content_render is not None else screen.shape[1] / REFERENCE_SIZE[0]
                if badge is not None and abs(match.center[0] - badge.center[0]) <= 20 * sx:
                    return match
        if name == "expedition_entry":
            return search(self._REGIONS[name], lambda pixels, box, size: confirm_text_template(
                pixels, self.templates.expedition_entry, box,
                "远征队", size, threshold=threshold, white_text=True,
            ))
        if (content_render is None or raw_capture) and name == "battle_general_tab" and (
            self._locate(screen, "expedition_battle_title") is not None
            and self._locate(screen, "expedition_season_active") is not None
            and self._locate(screen, "battle_general_active") is None
        ):
            return search((145, 210, 115, 45), lambda pixels, box, size: find_exact_text(
                pixels, box, "一般", size,
            ))
        if raw_capture and lobby_text_fallback and name == "lobby_battle":
            # This reader already returns a game-content coordinate.
            return locate_battle_in_unpadded_render(screen, self.templates.lobby_battle)
        if content_render is not None:
            if lobby_text_fallback and name in LOBBY_TEXT_ANCHORS:
                return locate_lobby_text_anchor(
                    screen, name, self.templates, reference_size=REFERENCE_SIZE,
                    content_render=content_render,
                )
            return None
        if lobby_text_fallback and name in LOBBY_TEXT_ANCHORS:
            return self._locate_lobby_text(screen, name)
        return None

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
        if self._battle_content_pilot and anchor == "lobby_battle":
            match, equivalent = locate_battle_on_content(screen, self.templates.lobby_battle)
            if equivalent:
                if match is None:
                    return None
                point = frame_geometry.to_legacy_point(match.center)
                return Match(point, match.score, match.scale) if point is not None else None
        return locate_lobby_text_anchor(
            screen, anchor, self.templates, reference_size=REFERENCE_SIZE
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
        covered here. This method neither creates a compatibility frame nor
        authorizes navigation, wakeup, or any other action.
        """
        if not valid_game_frame_content(render):
            return None

        def locate(name, threshold=0.82, *, lobby_text_fallback=False):
            return self._locate(
                render, name, threshold, lobby_text_fallback=lobby_text_fallback,
                content_render=render,
            )

        return self._lobby_anchors_score(locate)

    @staticmethod
    def _lobby_anchors_score(shadow_anchor: Callable[..., Match | None]) -> float | None:
        """Use one primary/secondary anchor policy for both coordinate domains."""
        # 两张**不同**模板各带各的阈值，任一过阈即认大厅：
        #   lobby_story 310×60 / 原样口径 / 0.80
        #   紧模板 tight_white 60×170 / 白字口径 / 0.90（只认「Episode」四字，不受底图影响）
        # 不做「取两张的最高分、按一条线判」：两种口径的分数不在同一量纲，
        # 并到一条线上就等于让其中一张按别人的尺子判（项目红线：换口径必须重定阈值）。
        lobby_story_orig = shadow_anchor("lobby_story", 0.80)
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
        if not valid_game_frame_content(render):
            return None

        def locate(name: str, threshold: float = 0.82) -> Match | None:
            return self._locate(render, name, threshold, content_render=render)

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
        # Preserve the same bounded smoothing and text check. The local
        # rectangle retains its right edge without rebuilding the full frame.
        region = self._REGIONS["lobby_worldboss_select_team"]
        roi = frame_geometry.render_roi_for_legacy_region(render, region, clip_reference=True)
        if roi is not None:
            height, width = roi.pixels.shape[:2]
            match = confirm_text_template(
                roi.pixels, self.templates.lobby_worldboss_select_team[0],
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
        if not valid_game_frame_content(render):
            return PageObservation("invalid", 0.0)
        anchor = self._locate(render, "expedition_home", content_render=render)
        if anchor is None:
            return PageObservation("unknown", 0.0)
        return PageObservation("expedition_home", anchor.score)

    def observe_tower_home_anchors_content(self, render: np.ndarray) -> PageObservation:
        """Read both arrival anchors, without deciding foreground or authorizing input."""
        if not valid_game_frame_content(render):
            return PageObservation("invalid", 0.0)
        return self._tower_home_observation(render, content_render=render) or PageObservation("unknown", 0.0)

    def _tower_home_observation(
        self, screen: np.ndarray, *, content_render: np.ndarray | None = None,
    ) -> PageObservation | None:
        if content_render is None:
            button = self._locate(screen, "tower_home")
            if button is None:
                return None
            title = find_exact_text(screen, _TOWER_HOME_TITLE_REGION, "欧多马顿塔", REFERENCE_SIZE)
        else:
            button = self._locate(content_render, "tower_home", content_render=content_render)
            if button is None:
                return None
            title = find_exact_content_text(
                content_render, frame_geometry.ContentSearchRegion.from_legacy(_TOWER_HOME_TITLE_REGION), "欧多马顿塔",
            )
        return PageObservation("tower_home", button.score) if title is not None else None

    def observe_battle_menu_anchors_content(self, render: np.ndarray) -> PageObservation:
        """Measure battle menu anchors without a compatibility frame or input authority."""
        if not valid_game_frame_content(render):
            return PageObservation("invalid", 0.0)

        def locate(name: str) -> Match | None:
            return self._locate(render, name, content_render=render)

        return (
            self._battle_menu_observation(locate)
            or self._observe_optional_battle_tab(render, locate, content=True)
            or PageObservation("unknown", 0.0)
        )

    def _battle_tab_pixels(
        self, rgb: np.ndarray, title: Match, *, content: bool,
    ) -> tuple[np.ndarray, Match, bool] | None:
        """Use physical pixels when a normal title leaves the whole tab group inside them."""
        native = content and self._raw_navigation_capture(rgb)
        center = title.center if native else frame_geometry.to_render_point(title.center)
        if not content:
            if center is None:
                return rgb, title, False
            x, y, width, height = self._REGIONS["expedition_battle_title"]
            tx, ty = title.center
            # Every glyph/selected-state crop is below the battle title. Even
            # the rightmost optional tab fits inside game pixels for a title
            # in this search box; the raw view neither clips nor pads them.
            if not (x <= tx < x + width and y <= ty < y + height):
                return rgb, title, False
            try:
                rgb = frame_geometry.render_view(rgb)
            except ValueError:
                return rgb, title, False
        if center is None:
            return None
        return rgb, Match(center, title.score, title.scale), True

    def _observe_optional_battle_tab(
        self, rgb: np.ndarray, locate: Callable[[str], Match | None], *, content: bool = False,
    ) -> PageObservation | None:
        title = locate("expedition_battle_title")
        if title is None:
            return None
        pixels = self._battle_tab_pixels(rgb, title, content=content)
        if pixels is None:
            return None
        rgb, title, content = pixels
        general = inspect_battle_tab(
            rgb, title, "general",
            (self.templates.battle_general_tab[0], self.templates.battle_general_active),
            content=content,
        )
        season = inspect_battle_tab(
            rgb, title, "season",
            (self.templates.expedition_season_tab, self.templates.expedition_season_active),
            content=content,
        )
        if (
            general.state == season.state == "unselected"
            and season.target is not None
            and has_optional_tab_selected(rgb, title, season.target, content=content)
        ):
            return PageObservation("battle_other_menu", title.score)
        return None

    @staticmethod
    def _battle_menu_observation(locate: Callable[[str], Match | None]) -> PageObservation | None:
        """Keep the same ordered, title-backed anchor policy in both domains."""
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
        self, screen: np.ndarray, *, content_render: np.ndarray | None = None,
    ) -> PageObservation:
        raw_capture = self._raw_navigation_capture(screen)
        if raw_capture:
            if content_render is not None and content_render is not screen:
                raise ValueError("raw navigation requires the same source frame")
            content_render = screen

        def shadow_anchor(
            name: str, threshold: float | None = None, *, lobby_text_fallback: bool = False,
        ) -> Match | None:
            args = () if threshold is None else (threshold,)
            kwargs = {"lobby_text_fallback": True} if lobby_text_fallback else {}
            if content_render is not None:
                kwargs["content_render"] = content_render
            return self._locate(screen, name, *args, **kwargs)

        valid = valid_game_frame(screen) if content_render is None else valid_game_frame_content(content_render)
        if not valid:
            return PageObservation("invalid", 0.0)

        # Page-priority checks share the same exact windows as the popup guard.
        # Keep legacy-only page readers on screen until they have per-reader parity.
        reference_render = (
            frame_geometry.canonical_render_view(screen) if content_render is None else content_render
        )
        # A shadow can supply independent pixels alongside an archived comparison
        # frame. Trace only the actual source; never attribute the shadow to that archive.
        reference_source = screen if content_render is None else content_render
        popup_frame = {"content_render": reference_render} if reference_render is not None else {}
        popup_close = find_friendship_points_popup_close(
            reference_source,
            self.templates.friendship_points_title,
            self.templates.friendship_points_close,
            **popup_frame,
        )
        if popup_close is not None:
            return PageObservation("friendship_points_popup", popup_close.score)

        # 骑士团签到达成度弹窗优先于底页；覆盖使 worldboss_entry 从0.9890降至0.4477。
        signin_close = find_knights_signin_close(
            reference_source,
            self.templates.knights_signin_title,
            self.templates.knights_signin_close,
            **popup_frame,
        )
        if signin_close is not None:
            return PageObservation("knights_signin_popup", signin_close.score)

        # 「领取支援物品」弹窗（进骑士团时团员赠送的支援资源到账）。
        # 与签到弹窗同理，盖在骑士团主页上、压暗底页锚点，必须先报出来让守卫点掉。
        gift_close = find_gift_support_close(
            reference_source,
            self.templates.gift_support_title,
            self.templates.gift_support_close,
            **popup_frame,
        )
        if gift_close is not None:
            return PageObservation("gift_support_popup", gift_close.score)

        # 「获得每周骑士团点数奖励」弹窗（每周一骑士团点数结算时弹出）。
        # 与签到/支援弹窗同理，盖在骑士团主页上、压暗底页锚点，必须先报出来让守卫点掉。
        weekly_reward_close = find_knights_weekly_reward_close(
            reference_source,
            self.templates.knights_weekly_reward_title,
            self.templates.knights_weekly_reward_close,
            **popup_frame,
        )
        if weekly_reward_close is not None:
            return PageObservation(
                "knights_weekly_reward_popup", weekly_reward_close.score
            )

        # 首领辅助奖励覆盖主页，须先于 worldboss_entry 和选择队伍判据识别。
        support_reward_close = find_worldboss_support_reward_close(
            reference_source,
            self.templates.worldboss_support_reward_title,
            self.templates.worldboss_support_reward_close,
            **popup_frame,
        )
        if support_reward_close is not None:
            return PageObservation(
                "worldboss_support_reward_popup", support_reward_close.score
            )

        # 段位升级奖励优先于段位提升，底层确认按钮仍可达0.999。
        reward_close = find_arena_rank_reward_close(
            reference_source,
            self.templates.arena_rank_reward_title,
            self.templates.arena_rank_reward_close,
            shared_only=self.templates.shared_only,
            **popup_frame,
        )
        if reward_close is not None:
            return PageObservation("arena_rank_reward_popup", reward_close.score)

        rank_confirm = find_rank_promotion_confirm(
            reference_render,
            self.templates.arena_rank_promotion_arrow,
            self.templates.arena_rank_confirm,
            ARENA_RANK_CONFIRM_THRESHOLD,
            shared_only=self.templates.shared_only,
        ) if reference_render is not None else None
        if rank_confirm is not None:
            return PageObservation("arena_rank_promotion", rank_confirm.score)

        exit_dialog = self._exit_dialog_observation(shadow_anchor)
        if exit_dialog is not None:
            return exit_dialog

        story_skip_confirm = find_story_skip_confirm(
            reference_source,
            self.templates.story_skip_confirm,
            self._story_thresholds["skip_confirm"],
            **popup_frame,
        )
        if story_skip_confirm is not None:
            return PageObservation("story_skip_confirm", story_skip_confirm.score)
        story_skip = find_story_skip_button(
            reference_source,
            self.templates.story_skip,
            self._story_thresholds["skip"],
            **popup_frame,
        )
        if story_skip is not None:
            return PageObservation("story_playing", story_skip.score)

        # 模态弹窗 > 快捷菜单 > 底页；菜单以两个专有入口图标同时命中确认。
        # 三张菜单帧网格分1.0000/0.9978/0.7987，低分为礼物遮挡；
        # 两图标最低0.997，218张样本中各仅三张菜单帧过阈，次高0.41/0.44。
        quick_menu = self._quick_menu_observation(shadow_anchor)
        if quick_menu is not None:
            return quick_menu

        # 成就页使用路线共用标题模板，优先级低于快捷菜单。
        achievement_title = self._locate(screen, "achievement_page_title")
        if achievement_title is not None:
            return PageObservation("achievement", achievement_title.score)

        # 快捷菜单优先；小屋标题与前景的领养按钮同时可见才确认到达。
        if raw_capture:
            house_score = observe_pet_house_anchors_content(
                screen, self.templates.pet_house_page_title, self.templates.pet_house_adopt_button,
            )
            if house_score is not None:
                return PageObservation("pet_house", house_score)
        else:
            pet_house_title = read_profile_atom(
                screen, HOUSE_TITLE, self.templates.pet_house_page_title,
            ).candidate
            if pet_house_title is not None:
                adopt = read_profile_atom(
                    screen, HOUSE_ADOPT_BUTTON, self.templates.pet_house_adopt_button,
                ).candidate
                if adopt is not None:
                    return PageObservation("pet_house", pet_house_title.score)

        # 工坊制作子页使用首格选中态，不能仅凭所有子页共有的工坊标题。
        craft_tab = shadow_anchor("craft_home_tab")
        if craft_tab is not None:
            return PageObservation("craft_home", craft_tab.score)

        shop_observer = self.templates.shop_refresh_observer
        shop_observation = (
            shop_observer.observe(screen, content_pixels=True)
            if raw_capture else shop_observer.observe(screen)
        )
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
            region = self._REGIONS["lobby_worldboss_select_team"]
            if reference_render is None:
                select_team = confirm_text_template(
                    screen, self.templates.lobby_worldboss_select_team[0],
                    region, SELECT_TEAM_TEXT, REFERENCE_SIZE,
                )
            else:
                with trace_content_search(reference_render, frame_geometry.ContentSearchRegion((1450, 938, 470, 130))) as window:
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
        if screen.shape == (frame_geometry.RENDER_SIZE[1], frame_geometry.RENDER_SIZE[0], 3):
            sanctuary_home = read_text_backed_atom(
                screen, SANCTUARY_FOREST_ROW, self.templates.sanctuary_forest_row,
            ).candidate
        elif reference_render is None:
            sanctuary_home = read_text_backed_atom(
                screen, replace(SANCTUARY_FOREST_ROW, region=self._REGIONS["sanctuary_forest_row"],
                                reference_size=frame_geometry.REFERENCE_SIZE), self.templates.sanctuary_forest_row,
            ).candidate
        else:
            with trace_reference_window(reference_source, reference_render, self._REGIONS["sanctuary_forest_row"]) as window:
                size = (window.shape[1], window.shape[0])
                forest_row = replace(
                    SANCTUARY_FOREST_ROW, region=(0, 0, *size),
                    reference_size=size, prefer_content_view=False,
                )
                sanctuary_home = read_text_backed_atom(
                    window, forest_row, self.templates.sanctuary_forest_row,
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
        tower_home = self._tower_home_observation(screen, content_render=content_render)
        if tower_home is not None:
            return tower_home

        # 活动页判定低于大厅，lobby_activity 在大厅上可达1.0000。
        # 选中态依据固定白字（0.8924~1.0000，未选中0.25~0.34），
        # 前往活动页按钮只供点击定位。
        web_community = (
            locate_original_web_community(screen, self.templates.web_community)
            if self._raw_navigation_capture(screen)
            else self._locate(screen, "web_community", WEB_COMMUNITY_THRESHOLD)
        )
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
        battle_menu = self._observe_optional_battle_tab(
            screen if content_render is None else content_render,
            shadow_anchor, content=content_render is not None,
        )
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
            if not raw_capture:
                return find_exact_text(screen, region, text, REFERENCE_SIZE)
            with trace_reference_window(screen, screen, region) as pixels:
                size = pixels.shape[1], pixels.shape[0]
                return find_exact_text(pixels, (0, 0, *size), text, size)

        side_title = exact_title((85, 60, 220, 72), "支线故事")
        if side_title:
            theater = exact_title((1645, 565, 275, 80), "月光剧场")
            if theater:
                return PageObservation("fodder_side_story", min(side_title.score, theater.score))

        # 装备子页判据。模板缺失的情况已在构造期由 ``_assert_anchor_templates``
        # 拦下，此处不必再判 None（再判一次就是又一次静默降级）。
        hero_equipment = self._locate(screen, "hero_equipment_tab_active", 0.85)
        if hero_equipment:
            return PageObservation("hero_equipment", hero_equipment.score)

        hero_pixels = {"content_pixels": True} if raw_capture else {}
        hero_list = self._locate(screen, "imprint_button_normal", 0.78)
        if hero_list and hero_equipment_tab_selected(screen, **hero_pixels):
            return PageObservation("hero_equipment", hero_list.score)
        if hero_list and hero_information_tab_selected(screen, **hero_pixels):
            return PageObservation("hero_list", hero_list.score)
        # 选中 3S 满级英雄时刻印按钮置灰（深/浅两种灰），正常模板高分失配；
        # 结构匹配（图标轮廓仍在）+ 饱和度确认置灰状态，同样认定为英雄列表。
        grey_button = self._locate(screen, "imprint_button_normal", 0.50)
        if (
            grey_button
            and imprint_button_saturation(screen, **hero_pixels) < 90
            and hero_equipment_tab_selected(screen, **hero_pixels)
        ):
            return PageObservation("hero_equipment", grey_button.score)
        if (
            grey_button
            and imprint_button_saturation(screen, **hero_pixels) < 90
            and hero_information_tab_selected(screen, **hero_pixels)
        ):
            return PageObservation("hero_list", grey_button.score)

        story = find_prepare_battle_button(
            screen,
            self.templates.story_ready,
            self.templates.story_ready_updated,
            self._story_thresholds["prepare_battle"],
            **({"content_render": screen} if raw_capture else {}),
        )
        if story:
            return PageObservation("story_ready", story.score)
        story_watch = find_watch_story_button(
            screen,
            self.templates.story_watch,
            self._story_thresholds["watch_story"],
            **({"content_render": screen} if raw_capture else {}),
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
        content = {"content_render": screen} if self._raw_navigation_capture(screen) else {}
        if observation.name != "friendship_points_popup":
            if observation.name != "arena_rank_promotion":
                return False
            rank_frame = screen if self._raw_navigation_capture(screen) else frame_geometry.canonical_render_view(screen)
            close = find_rank_promotion_confirm(
                rank_frame,
                self.templates.arena_rank_promotion_arrow,
                self.templates.arena_rank_confirm,
                ARENA_RANK_CONFIRM_THRESHOLD,
                shared_only=self.templates.shared_only,
            ) if rank_frame is not None else None
            action = "确认竞技场段位提升"
        else:
            close = find_friendship_points_popup_close(
                screen,
                self.templates.friendship_points_title,
                self.templates.friendship_points_close,
                **content,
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
            raw = self._raw_navigation_capture(screen)
            if observation.name == "arena_rank_promotion":
                point = close.center if raw else frame_geometry.to_legacy_point(close.center)
            else:
                point = frame_geometry.to_render_point(close.center) if raw else close.center
            if point is None:
                raise RuntimeError(f"全局弹窗[{page_label(observation.name)}]关闭点落在原图之外")
            self.runtime.click(
                point, action, **({"content_pixels": True} if raw else {})
            )
        return True

    def _recover_story(
        self,
        screen: np.ndarray,
        observation: PageObservation,
        attempts: _StoryRecoveryAttempts,
    ) -> bool:
        content = {"content_render": screen} if self._raw_navigation_capture(screen) else {}
        if observation.name == "story_playing":
            match = find_story_skip_button(
                screen,
                self.templates.story_skip,
                self._story_thresholds["skip"],
                **content,
            )
            action = "skip-story-during-navigation"
        elif observation.name == "story_skip_confirm":
            match = find_story_skip_confirm(
                screen,
                self.templates.story_skip_confirm,
                self._story_thresholds["skip_confirm"],
                **content,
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
            self.runtime.click(match.center, action, **({"content_pixels": True} if content else {}))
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
                self.runtime.click(cancel.center, "取消退出游戏", **({"content_pixels": True} if self._raw_navigation_capture(screen) else {}))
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
        content = self._raw_navigation_capture(screen)
        point = arena_tab_point(self.arena_opponent_source, content_pixels=content)
        action = "切回竞技场对手页签"
        self.runtime.log(
            f"模式=导航 页面=竞技场枢纽 目标=对手列表 "
            f"状态=停在非对战页签 依据=左侧周奖励标题={hub.score:.4f} "
            f"对手来源={self.arena_opponent_source} "
            f"动作={action} 坐标={point} 尝试={attempts.clicks}/"
            f"{_ARENA_TAB_RECOVERY_LIMIT}"
        )
        with operation_basis(self.runtime, screen):
            self.runtime.click(point, action, **({"content_pixels": True} if content else {}))
        return True

    def _locate_battle_switch(self, screen: np.ndarray, anchor: str) -> Match | None:
        """Fallback only after normal matching fails on a confirmed battle menu."""
        if self._observe_page(screen).name not in ("battle_menu", "season_menu", "battle_other_menu"):
            return None
        title = self._locate(screen, "expedition_battle_title")
        if title is None:
            return None
        pixels = self._battle_tab_pixels(screen, title, content=self._raw_navigation_capture(screen))
        if pixels is None:
            return None
        rgb, title, content = pixels
        if anchor == "battle_general_tab":
            state = inspect_battle_tab(
                rgb, title, "general",
                (self.templates.battle_general_tab[0], self.templates.battle_general_active),
                content=content,
            )
        else:
            state = inspect_battle_tab(
                rgb, title, "season",
                (self.templates.expedition_season_tab, self.templates.expedition_season_active),
                content=content,
            )
        if state.state != "unselected" or state.target is None:
            return None
        if not content or self._raw_navigation_capture(screen):
            return state.target
        point = frame_geometry.to_legacy_point(state.target.center)
        return Match(point, state.target.score, state.target.scale) if point is not None else None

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
            if battle_tab_switch and self._raw_navigation_capture(screen):
                # A label template can still match a changing or obscured tab.
                # Keep the established click point only after its own state
                # proves that the target is not selected on this same frame.
                state_target = self._locate_battle_switch(screen, anchor)
                if state_target is None:
                    return None
                return self._locate(screen, anchor, threshold) or state_target
            known = self._locate(screen, anchor, threshold, lobby_text_fallback=source == "lobby")
            if known is not None or not battle_tab_switch:
                return known
            return self._locate_battle_switch(screen, anchor)

        backed_off = False
        commission_close_at: float | None = None
        for attempt in range(1, 5):
            threshold = 0.80 if anchor == "lobby_story" else 0.82
            if fixed_point is not None:
                # 固定点适用于已确认来源页的控件；动态遮挡可能压低模板分数
                # （活动按钮光球遮挡样本为 0.7282）。仍按同一目标页验收与重试预算执行。
                offset = self._click_offset(anchor)
                click_point = frame_geometry.point_for_capture(
                    (fixed_point[0] + offset[0], fixed_point[1] + offset[1]),
                    content_pixels=self._raw_navigation_capture(source_screen),
                )
            else:
                match = locate_anchor(source_screen, threshold)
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
                content_click = self._raw_navigation_capture(source_screen)
                self.runtime.click(
                    click_point, action, **({"content_pixels": True} if content_click else {}),
                )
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
                    raw = self._raw_navigation_capture(screen)
                    if raw:
                        notice = find_season_commission_close(screen, content_render=screen)
                    else:
                        notice = find_season_commission_close(screen)
                    if notice is not None:
                        if commission_close_at is None:
                            with operation_basis(self.runtime, screen):
                                point = (
                                    frame_geometry.to_render_point(notice.center)
                                    if raw else notice.center
                                )
                                if point is None:
                                    raise SharedNoticeCloseUnconfirmed("暗影情报商人委托提示关闭点落在原图之外")
                                self.runtime.click(
                                    point, "关闭暗影情报商人委托提示",
                                    **({"content_pixels": True} if raw else {}),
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
                        content = self._raw_navigation_capture(screen)
                        self.runtime.click(
                            frame_geometry.point_for_capture(self._HERO_DETAIL_TAB_POINT, content_pixels=content),
                            "切换英雄信息", **({"content_pixels": True} if content else {}),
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
            if self._raw_navigation_capture(frame):
                # A guarded capture following a scroll is a new observation,
                # not continued authority to use the old activity coordinates.
                # The selected state is a valid destination, not a lost page.
                observed = self._observe_page(frame).name
                if observed in targets:
                    return None, True
                if observed != source:
                    raise SceneEvidenceUnconfirmed(
                        f"活动页扫描期间页面身份变化：预期[{page_label(source)}]，"
                        f"识别到[{page_label(observed)}]，停止后续滑动"
                    )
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
            with operation_basis(self.runtime, screen):
                content = self._raw_navigation_capture(screen)
                self.runtime.swipe(
                    frame_geometry.point_for_capture((ACTIVITY_SCROLL_X, start_y), content_pixels=content),
                    frame_geometry.point_for_capture((ACTIVITY_SCROLL_X, end_y), content_pixels=content),
                    ACTIVITY_SCROLL_MS, f"活动页左列{direction}",
                    **({"content_pixels": True} if content else {}),
                )
            self._scan_swipes_done = index
            screen = self.runtime.capture()
            match, reached = _probe(screen)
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
