"""迷宫视觉证据：区域、模板、阈值与页面组合。
业务决策与交易授权见 labyrinth_stone.py 及对应维护手册。

房间与战斗共享四格底座，不能单靠公共 battle_scene_visible 判战斗。
士气笑脸为房间证据（房间0.86~1.00、战斗0.0398）；地图按钮只定位。
半透明菱形在暖色房间仅0.3021/0.4280/0.6482（深色房间1.0000）。
地图无夹紧，搜索、拖动、再搜索；N/E/W/S 为固定 HUD。
出口由松鼠和宝箱布局确认，松鼠至目标偏移(+171,-159)。
地图内容区约x0~1150/y56~1060；一次拖动实测(+376,+297)。
W 徽记紧裁90×90，四房间0.83~1.00、跨页最高0.285；
中途无 W 的房间为已知形态（0.31），单帧缺失不直接授权放弃。

购买按钮亮灰原样交叉分0.9531；背景压暗可使售罄按钮相对亮度达1.26~1.43。
现行判据在116×46按钮 footprint 内计数 V≥200 的像素；
正例817~844，售罄/裁边反例0~3，门槛400。相对亮度或单亮点不得授权购买。
强化石类别中心为按钮中心y−82（9行差81~83，行距218，容差60）。
强化石须同行类别和石字；友情点/书签用对应图标。报价、配额、授权和回执由路线复核。
默认阈值0.80，迷宫列表0.85；具体以 THRESHOLDS 为准，标定随各常量维护。
"""

from dataclasses import replace
from pathlib import Path
from typing import Optional

import cv2
import numpy as np


from auto_game_unified.core import frame_geometry
from auto_game_unified.core.visual_evidence import VisualKind
from .common import AtomEvidence, EvidenceProfile, PageEvidence


REFERENCE_SIZE = frame_geometry.REFERENCE_SIZE

DEFAULT_THRESHOLD = 0.80

# 搜索区域一律用**基准画布坐标**（1982x1132）。区域比模板大一圈即可：
# 区域写太松会把别的页面上的同形控件框进来（例：``region_selected_box`` 写满全屏时，
# 会在地图/暂停页上假命中 0.86 —— 见下）。
REGIONS = {
    # ---- 入场段：大厅 → 进迷宫 ----
    # 战斗页「一般」tab 上的四张卡片标题（精灵祭坛 / 讨伐 / 迷宫 / 异界之隙）。
    # 区域罩住整排，容忍卡片横向滚动。
    "labyrinth_card": (150, 290, 1780, 140),
    # 迷宫列表右栏的「混乱的提雷尔城」条目文字。
    "labyrinth_entry": (1400, 190, 582, 940),
    # PC 列表卡片另一外观；原候选0.7138、另一候选1.0000（阈0.85）。
    # 仅 PC 画像装配该候选，页面 any_of 与定位一致。
    "labyrinth_entry_alt": (1400, 190, 582, 940),
    # 列表右栏顶部固定的「进行中的迷宫」标题栏。条目标题会被滚出视口，
    # 这一行跟着面板走、不随列表滚动 ⇒ 它是「列表页还在」的唯一排他证据。
    # 模板只裁六个字（不含「：N」）：进行中的迷宫数量按玩家进度变化。
    # 原样：模拟器1.000、详情/商店/快捷菜单≤0.322；PC原样0.57~0.71、
    # 低通×1.01为0.888~0.937（阈0.80），反例≤0.55。
    "labyrinth_list_header": (1540, 170, 442, 80),
    # 迷宫详情页右下角绿色「选择队伍」。这一页的排他锚点。
    "select_team_button": (1350, 960, 632, 172),
    # 1区域标签 PC y≈467、模拟器y555~745，搜索区覆盖两端。
    # 窄框在y621产生0.848错误候选并与选中框误配，不能收窄至遗漏首行。
    "region_row1_label": (990, 400, 400, 360),
    # 区域列表里的金色圆角选中框（页内证据：判断选中的是不是区域 1）。
    # ⚠️ 区域必须**卡在区域列表这一栏**（x 990~1390 / y 400~1120）：
    # 写满全屏时它会在跳过剧情的帧上、暂停菜单帧上命中 0.8368~0.8618。
    # 搜索区覆盖 PC 首行参考框 y≈537 与模拟器首行参考框 y≈690。
    # ``REGION_ROW_TOLERANCE`` 独立校验选中框与首行标签的距离。
    "region_selected_box": (990, 400, 400, 720),
    # 准备战斗页右下角绿色「战斗开始」。这一页的排他锚点。
    "battle_start_button": (1350, 960, 632, 172),
    # 开场剧情右上角「跳过」。
    "skip_button": (1700, 55, 282, 95),
    # ---- 迷宫内 ----
    # 房间左上角那颗**士气笑脸**（不透明、跨房间稳定）。**房间的排他锚点**，
    # 理由见模块 docstring 第 1 条（蓝色菱形在这里站不住）。
    "morale_smiley": (150, 240, 150, 80),
    # 房间左上角蓝色菱形（开地图按钮）。**只是点击目标**，不进 ``_PAGES``：
    # 它半透明、模板连背景一起拍 ⇒ 暖色房间上只有 0.30~0.65（docstring 第 1 条）。
    "map_button": (0, 40, 260, 200),
    # 战斗界面底部的回合条。**只为把「真战斗」从房间里切出来**：房间帧 ≤0.0941、
    # 战斗帧 1.0000（``runtime_logs/_lab_anchor_probe.py``）。
    "battle_turn_bar": (600, 1000, 760, 132),
    # 左下 W 徽记（赶路用）。**模板是 90×90**（docstring 第 4 条）：142×142 会把地面
    # 拍进去，换一间房就掉到 0.61。区域卡死在左下角那一块，反例最高 0.285。
    "room_marker_w": (60, 715, 260, 250),
    # 地图页右下角「关闭」。地图页的排他锚点。
    "map_close_button": (1350, 980, 632, 152),
    # 地图上的「流浪商人」pin。搜索区罩住整个地图区（右侧信息栏留出来）。
    "map_pin_merchant": (0, 0, 1420, 1132),
    # 传送确认弹窗。**两个按钮成对出现**：确定 x=1124 / 取消 x=802，y 都是 796。
    # 取消按钮是「点错了 / 弹窗不是我们叫出来的」时的退路。
    "teleport_title": (700, 300, 600, 200),
    "teleport_confirm_button": (900, 700, 450, 190),
    "teleport_cancel_button": (640, 745, 324, 104),
    # ---- 商人房 + 商店 ----
    # 蓝松鼠头顶的「流浪商人」标签。**商人房的排他锚点**（房间也有 map_button，
    # 所以这一页必须排在 ``room`` 前面）。
    "merchant_label": (800, 280, 400, 270),
    # 商人本体是开店点击目标；头顶标签不授权点击。
    "merchant_body": (800, 440, 380, 300),
    # 商店页左上角标题「商人」。这一页的排他锚点。
    "shop_title": (95, 55, 200, 95),
    # 左侧类别标签列（召唤 / 强化石 / 强化拳套 …）。一屏可能有多行 ⇒ 用 find_all_templates。
    # ⚠️ 下沿顶到画面底（y=1132）：原来写 950 会把最下面那行的标签切掉一半，
    # 于是那一行「配不上对」被当成强化拳套跳过了。
    "stone_category": (990, 150, 170, 982),
    # 商品名列里的那个「石」字（第二道锁）。区域的 x **只罩商品名那一列**，
    # 不碰左边的类别列；字号与类别标签不同 ⇒ 两者不会互相误命中（实测已验证）。
    "stone_in_name": (1030, 150, 260, 982),
    # 商品图标共享秘密商店素材；类别可能随商店改变。
# 友情点双店1.0000/0.9966；圣约书签正/反0.9815/0.559、神秘0.966/0.391（阈0.80）。
    "covenant_candidate": (830, 150, 200, 982),
    "mystic_candidate": (830, 150, 200, 982),
    "friendship_candidate": (830, 150, 200, 982),
    # 右侧「购买」按钮列。一屏可能有多行 ⇒ 用 find_all_templates。
    "buy_button": (1690, 150, 220, 950),
    # 商店页左下角「向商人购买的商品 每天会更新一次。」—— 翻页用的无副作用落点。
    "shop_footer": (40, 970, 360, 130),
    # 购买二次确认弹窗。
    "buy_dialog_title": (800, 220, 400, 150),
    "buy_dialog_confirm": (880, 740, 490, 140),
    # 弹窗左侧「取消」用于退出无购买授权的确认框。
    "buy_dialog_cancel": (600, 740, 400, 140),
    # ---- 退出链路 ----
    "pause_title": (850, 270, 240, 130),
    "giveup_button": (700, 400, 500, 140),
    "giveup_dialog_finish": (940, 660, 360, 140),
    # 快捷菜单：右上角那一片图标网格 + 底部那排（日志 / 房子 / 啤酒杯 / 齿轮）。
    "quick_menu_grid_top": (1500, 230, 300, 240),
    # ⚠️ 区域下沿必须过 995：酒馆图标 92x100、中心 y≈945 ⇒ 占到 y 895~995，
    # 写 (1600,850,170,140)（下沿 990）会把图标切掉 5 像素，分数从 1.0 掉到 0.61。
    "quick_menu_tavern": (1590, 860, 230, 200),
    # 大厅右侧的 Episode 菜单。``lobby`` 排最后，它是终态。
    "lobby_episode_menu": (1650, 280, 332, 230),
    # ---- 点击目标（**不进 ``_PAGES``**，它们会在多页上命中）----
    # 战斗页顶部的「一般 / 赛季 / 活动」页签条。
    "tabs_bar": (40, 165, 620, 130),
    # 左上返回箭头（商店、迷宫列表、迷宫里都有）。
    "back_arrow": (10, 40, 140, 120),
    # 迷宫里右上角那排图标最右一个：``‖``（暂停）。
    # ⚠️ 和 ``quick_menu_button`` 位置几乎重合、**图形不同** —— 房间/战斗里最右是 ``‖``，
    # 列表/详情页最右是蓝色四格网格。两页的图标集本来就不一样（已放大比对过）。
    "pause_icon": (1780, 40, 140, 110),
    # 迷宫详情页右上角蓝色四格网格（快捷菜单入口）。
    "quick_menu_button": (1790, 45, 130, 110),
}

THRESHOLDS = {key: DEFAULT_THRESHOLD for key in REGIONS}
# 「混乱的提雷尔城」这串字在迷宫详情页右上角也有（那页已被 select_team_button 先认走），
# 抬到 0.85 让两页这层更干净。
THRESHOLDS["labyrinth_entry"] = 0.85
THRESHOLDS["labyrinth_entry_alt"] = 0.85

# 列表卡片的条目在右栏约 y=480；详情页右上角 y≈203 也会显示同名标题。
SHARED_TEXT_ANCHORS = {
    "labyrinth_entry": ((1400, 375, 582, 195), "混乱的提雷尔城"),
    "select_team_button": (REGIONS["select_team_button"], "选择队伍"),
    # PC 确认标题/取消原样0.7623/0.75（阈0.80），允许精确文字佐证。
    # 含价格的购买按钮不使用整行文字兜底。
    "buy_dialog_title": (REGIONS["buy_dialog_title"], "购买商品"),
    "buy_dialog_cancel": (REGIONS["buy_dialog_cancel"], "取消"),
}

# 额外入口候选只声明搜索区域，没有独立的共享模板。
_NO_SHARED_TEMPLATE = frozenset({"labyrinth_entry_alt"})
_TEMPLATE_PATHS = {
    key: f"{key}.png" for key in REGIONS if key not in _NO_SHARED_TEMPLATE
}
# 这三张不是本路线的图，是**同一个商品**在秘密商店里的那份（不另存第二份，会漂移）。
# 运行时由 ``build_labyrinth_stone_templates`` 从 shop_refresh/ 载入；这里把路径写对，
# 全库审计工具（report_scale_margin / audit_scale_fallback）才找得到它们。
_SHARED_SHOP_ICON_KEYS = (
    "covenant_candidate",
    "mystic_candidate",
    "friendship_candidate",
)
_TEMPLATE_PATHS.update(
    {key: f"../shop_refresh/{key}.png" for key in _SHARED_SHOP_ICON_KEYS}
)

# 页面键 -> 判定顺序（**顺序即意图**）。下面几条是刻意的：
#   - 三个弹窗排最前：它们盖在底页上，而模板匹配对「压暗」不敏感；
#   - ``quick_menu`` 排在 ``lobby`` 前面：快捷菜单展开时大厅右侧那套 Episode 菜单
#     照样可见（实测 exit_bluemenu 帧），排后面会被当成「已回到大厅」提前收工；
#   - ``merchant_room`` 排在 ``room`` 前面：商人房里 ``map_button`` 也在；
#   - ``map`` 排在 ``room`` 前面：地图页左上角那颗蓝菱形**还看得见**（实测 step09_diamond）；
#   - ``team`` / ``labyrinth_detail`` 排在 ``labyrinth_list`` 前面：详情页右上角
#     也写着「混乱的提雷尔城」，和列表条目是同一串字。
_PAGES = (
    PageEvidence("labyrinth_stone.buy_confirm", required=("buy_dialog_title",)),
    PageEvidence("labyrinth_stone.teleport_confirm", required=("teleport_title",)),
    # 认不出标题的**双按钮弹窗**（实测帧 ``merchant_go``）：底下是谁不知道，
    # 但确定/取消两个按钮都在 ⇒ 一律按取消走，别去猜「确定」会干什么。
    # ⚠️ 必须排在 ``teleport_confirm`` 后面 —— 传送弹窗也有这两个按钮。
    PageEvidence(
        "labyrinth_stone.unknown_dialog",
        required=("teleport_confirm_button", "teleport_cancel_button"),
    ),
    PageEvidence("labyrinth_stone.giveup_confirm", required=("giveup_dialog_finish",)),
    PageEvidence("labyrinth_stone.pause", required=("pause_title",)),
    PageEvidence(
        "labyrinth_stone.shop",
        required=("shop_title",),
        any_of=(("buy_button", "stone_category"),),
    ),
    PageEvidence("labyrinth_stone.quick_menu", required=("quick_menu_grid_top",)),
    PageEvidence("labyrinth_stone.merchant_room", required=("merchant_label",)),
    # ⚠️ ``battle`` 必须排在 ``room`` 前面：战斗画面左上角同样挂着士气笑脸
    # （房间与战斗的差别只在底部那条回合条上）。顺序反了会把真战斗读成房间。
    PageEvidence("labyrinth_stone.battle", required=("battle_turn_bar",)),
    PageEvidence("labyrinth_stone.map", required=("map_close_button",)),
    PageEvidence("labyrinth_stone.room", required=("morale_smiley",)),
    PageEvidence("labyrinth_stone.story", required=("skip_button",)),
    PageEvidence("labyrinth_stone.team", required=("battle_start_button",)),
    PageEvidence("labyrinth_stone.labyrinth_detail", required=("select_team_button",)),
    PageEvidence(
        "labyrinth_stone.labyrinth_list",
        # 两张「混乱的提雷尔城」条目图任一命中即可（PC 上这张卡片有两种画法）；
        # 条目被滚出视口时，靠固定标题栏「进行中的迷宫」仍能认出这是列表页。
        any_of=(("labyrinth_entry", "labyrinth_list_header"),),
    ),
    PageEvidence("labyrinth_stone.battle_menu", required=("labyrinth_card",)),
    PageEvidence("labyrinth_stone.lobby", required=("lobby_episode_menu",)),
)

# ⚠️ 这里**故意不放**「页面键 -> 中文名」的对照表：日志用的页面名由
# ``games/epic7/labyrinth_stone.py::STATE_LABELS`` 独家所有，状态机的
# ``source_page`` / ``target_pages`` 全部从它派生（``state_label``）。
# 两处各留一张表迟早会漂移 —— 而主循环的转场对账只做**字符串相等**，
# 一旦漂移就是「转场永远验收不通过」而不是报错。


# 文本兜底沿用已验证的锚点名单。图标、地图 pin、半透明徽记和商品列表
# 不在此列。价格与按钮一起裁入的购买确认仍沿用原有授权。
_TEXT_FALLBACK_ATOMS = frozenset({
    # ⚠️ select_team_button / battle_start_button 不在列：两页同一位置各有一颗
    # 绿色按钮、只有文字不同（「选择队伍」/「战斗开始」），低通会把它们互相抬过阈。
    "labyrinth_entry",
    "labyrinth_list_header",
    "region_row1_label", "skip_button",
    "teleport_title", "teleport_confirm_button", "teleport_cancel_button",
    "merchant_label", "shop_title", "buy_dialog_title", "buy_dialog_confirm",
    "buy_dialog_cancel", "pause_title", "giveup_button", "giveup_dialog_finish",
    "lobby_episode_menu",
    # 强化石类别、名称及购买按钮属于文字锚点。
    "stone_category", "stone_in_name", "buy_button",
})

_VISUAL_KINDS = {
    "labyrinth_card": VisualKind.COMPOSITE,
    "labyrinth_entry": VisualKind.TEXT,
    "labyrinth_list_header": VisualKind.TEXT,
    "select_team_button": VisualKind.TEXT,
    "region_row1_label": VisualKind.TEXT,
    "region_selected_box": VisualKind.STATE,
    "battle_start_button": VisualKind.TEXT,
    "skip_button": VisualKind.COMPOSITE,
    "morale_smiley": VisualKind.ICON,
    "map_button": VisualKind.ICON,
    "battle_turn_bar": VisualKind.STATE,
    "room_marker_w": VisualKind.ICON,
    "map_close_button": VisualKind.COMPOSITE,
    "map_pin_merchant": VisualKind.COMPOSITE,
    "teleport_title": VisualKind.TEXT,
    "teleport_confirm_button": VisualKind.TEXT,
    "teleport_cancel_button": VisualKind.TEXT,
    "merchant_label": VisualKind.COMPOSITE,
    "merchant_body": VisualKind.ICON,
    "shop_title": VisualKind.TEXT,
    "stone_category": VisualKind.TEXT,
    "stone_in_name": VisualKind.TEXT,
    "covenant_candidate": VisualKind.ICON,
    "mystic_candidate": VisualKind.ICON,
    "friendship_candidate": VisualKind.ICON,
    "buy_button": VisualKind.TEXT,
    "shop_footer": VisualKind.COMPOSITE,
    "buy_dialog_title": VisualKind.TEXT,
    "buy_dialog_confirm": VisualKind.COMPOSITE,
    "buy_dialog_cancel": VisualKind.TEXT,
    "pause_title": VisualKind.TEXT,
    "giveup_button": VisualKind.TEXT,
    "giveup_dialog_finish": VisualKind.TEXT,
    "quick_menu_grid_top": VisualKind.COMPOSITE,
    "quick_menu_tavern": VisualKind.WHITE_GLYPH,
    "lobby_episode_menu": VisualKind.COMPOSITE,
    "tabs_bar": VisualKind.COMPOSITE,
    "back_arrow": VisualKind.WHITE_GLYPH,
    "pause_icon": VisualKind.WHITE_GLYPH,
    "quick_menu_button": VisualKind.ICON,
}


def build_labyrinth_stone_evidence(template_dir: Path) -> EvidenceProfile:
    atoms = {
        key: AtomEvidence(
            key=key,
            template_path=relative_path,
            region=REGIONS[key],
            threshold=THRESHOLDS[key],
            reference_size=REFERENCE_SIZE,
            visual_kind=_VISUAL_KINDS[key],
            text_fallback=key in _TEXT_FALLBACK_ATOMS,
        )
        for key, relative_path in _TEMPLATE_PATHS.items()
    }
    pages = tuple(
        replace(page, any_of=(("labyrinth_entry", "labyrinth_list_header"),))
        if page.key == "labyrinth_stone.labyrinth_list"
        else replace(page, required=(*page.required, "region_row1_label"))
        if page.key == "labyrinth_stone.labyrinth_detail"
        else page
        for page in _PAGES
    )
    return EvidenceProfile(
        atoms=atoms,
        pages=pages,
        config_path=str(Path(__file__).resolve()),
        template_root=template_dir,
    )


# ---- 「这一行还买得到吗」：白字像素判据 ---------------------------------------------
#
# 见模块 docstring 第 2 条。判据放在 evidence 模块是因为它和阈值一样属于「口径」，
# 业务代码只调用、不自己算。

# 购买按钮**底板**的半径（相对按钮模板中心）。实测口径：中心 ±(80, 32)。
# ⚠️ 只留给旧口径 ``button_relative_v``（「同一帧里哪一行刚买过」的相对比较）。
# 判「买不买」**不许**用这个窗口 —— 它比按钮模板左右各宽 22px，会圈到邻行的东西。
BUY_PAD_HALF = (80, 32)

# 白字窗口限于 buy_button 模板 footprint（116×46），避免邻行白字污染。
BUY_TEXT_HALF = (58, 23)

# 「算白」的门槛（V = max(R,G,B)）。亮按钮上的「购买」是纯白 255，售罄按钮本体
# 只有 140~146 ⇒ 200 落在两者中间，且淡入/压暗不会凭空造出一整片白字。
BUY_WHITE_TEXT_V = 200

# 背景压暗可使售罄按钮相对亮度1.26~1.43；单亮点亦不可靠（灰按钮143、邻行碎片239）。
# 标定（runtime_logs/_probe_buy_white_pixels.py，V≥200）：
# shop.png 亮行835/844；shop_mostly_bought.png 亮844、售罄0；
# 实机亮817/835/844、售罄0、裁边售罄3（宽窗口38）。
# 窄窗口正例最低817、反例最高3，门槛400；证据不足不按亮态购买。
BUY_BUTTON_WHITE_PIXELS = 400

# 旧口径保留：仅用于「同一帧内哪一行刚买过」的**相对**比较（阈值不参与购买决策）。
BUY_BUTTON_ALIVE_RATIO = 1.20


def button_white_pixels(
    screen: np.ndarray,
    center: tuple[int, int],
    half: tuple[int, int] = BUY_TEXT_HALF,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    content_pixels: bool = False,
) -> int:
    """在按钮 footprint 内计数 V≥BUY_WHITE_TEXT_V 的像素。

    可用态817~844，售罄及裁边反例0~3；不用整帧相对亮度或单像素最大值。
    """
    scale_x = 1.0 if content_pixels else screen.shape[1] / reference_size[0]
    scale_y = 1.0 if content_pixels else screen.shape[0] / reference_size[1]
    center_x, center_y = center
    half_w, half_h = half
    x0 = round((center_x - half_w) * scale_x)
    x1 = round((center_x + half_w) * scale_x)
    y0 = round((center_y - half_h) * scale_y)
    y1 = round((center_y + half_h) * scale_y)
    left, top = max(x0, 0), max(y0, 0)
    if content_pixels:
        if reference_size != REFERENCE_SIZE:
            raise ValueError("original maze button requires legacy reference coordinates")
        roi = frame_geometry.render_roi_for_legacy_region(
            screen, (left, top, x1 - left, y1 - top), clip_reference=True,
        )
        if roi is None:
            return 0
        patch = roi.pixels
    else:
        patch = screen[top : max(y1, 0), left : max(x1, 0)]
    if patch.size == 0:
        return 0
    # V = max(R,G,B)，与 HSV 的 V 逐像素相同（见 button_relative_v 的注释）。
    return int((patch.max(axis=2) >= BUY_WHITE_TEXT_V).sum())


def button_relative_v(
    screen: np.ndarray,
    center: tuple[int, int],
    half: tuple[int, int] = BUY_PAD_HALF,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
) -> float:
    """量一块区域**相对整幅画面**的亮度（旧口径，**别拿它决定买不买**）。

    ⚠️ 真机上它会把「已售罄」判成「还能买」：商店打开时背景被压暗，整幅画面
    平均亮度掉得比按钮快 ⇒ 灰按钮也能算出 1.25。决定买不买请用
    ``button_white_pixels``。
    """
    scale_x = screen.shape[1] / reference_size[0]
    scale_y = screen.shape[0] / reference_size[1]
    center_x, center_y = center
    half_w, half_h = half
    x0 = round((center_x - half_w) * scale_x)
    x1 = round((center_x + half_w) * scale_x)
    y0 = round((center_y - half_h) * scale_y)
    y1 = round((center_y + half_h) * scale_y)
    patch = screen[max(y0, 0) : max(y1, 0), max(x0, 0) : max(x1, 0)]
    if patch.size == 0:
        return 0.0
    frame_v = float(screen.max(axis=2).mean())
    if frame_v <= 0.0:
        return 0.0
    return float(patch.max(axis=2).mean()) / frame_v


# 地图按钮半透明，走路/淡入模板仅0.34~0.49。
# 蓝色块重心补充点击证据；走路0.2008、站定0.2684~0.2846、黑帧0。
# 两证据取或；缺失仅表示未确认，不能授权放弃。

# 模板匹配的兜底线：房间类实测最低 0.337（走路第一帧）与 0.396（另一间房），
# 而会走到这条分支的帧里没有更低的 ⇒ 0.30 刚好兜住。
MAP_BUTTON_MIN_SCORE = 0.30

# 蓝色块的口径：只看色相和饱和度，**不看亮度** —— 淡入时 V 会整体压低，
# 带上亮度门槛又会被淡入骗一次（骑士团捐赠那条老教训）。
# 房间类最低 0.1422（那间房蓝色很淡，靠模板那条兜）、走路 0.20、站定 0.27~0.28。
MAP_BUTTON_CONTENT = frame_geometry.ContentSearchRegion((0, 0, 260, 188))
MAP_BUTTON_BLUE_RATIO = 0.15

# OpenCV HSV 里 H 是 0~179，蓝≈120。区间取 95~135，与项目里其它蓝色判据一致。
MAP_BUTTON_BLUE_HUE = (95, 135)
MAP_BUTTON_BLUE_SAT = 60


def map_button_blue_blob(
    screen: np.ndarray,
    *,
    region: tuple[int, int, int, int] = REGIONS["map_button"],
    content_pixels: bool = False,
) -> tuple[float, Optional[tuple[int, int]]]:
    """左上角那坨蓝色的**占比**与**重心**（全画布坐标）。

    返回 ``(占比, 重心)``；一个蓝色像素都没有时重心是 ``None``。
    重心可以直接当点击点用 —— 站定帧量出来 (98,130)，与菱形模板中心 (102,137)
    差不到 7 像素，而按钮本身有 156×142 那么大。
    """
    x, y, w, h = region
    if content_pixels:
        if region != REGIONS["map_button"]:
            raise ValueError("地图按钮仅支持已标定的原图范围")
        roi = frame_geometry.read_content_roi(screen, MAP_BUTTON_CONTENT)
        x0, y0 = roi.origin
        crop = roi.pixels
    else:
        scale_x = screen.shape[1] / REFERENCE_SIZE[0]
        scale_y = screen.shape[0] / REFERENCE_SIZE[1]
        x0, y0 = round(x * scale_x), round(y * scale_y)
        x1, y1 = round((x + w) * scale_x), round((y + h) * scale_y)
        crop = screen[max(y0, 0) : y1, max(x0, 0) : x1]
    if crop.size == 0:
        return 0.0, None
    hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)
    hue, sat = hsv[:, :, 0], hsv[:, :, 1]
    mask = (
        (hue >= MAP_BUTTON_BLUE_HUE[0])
        & (hue <= MAP_BUTTON_BLUE_HUE[1])
        & (sat >= MAP_BUTTON_BLUE_SAT)
    )
    # Preserve the calibrated blue-pixel requirement without manufacturing the blank top rows.
    ratio = np.count_nonzero(mask) / (w * h) if content_pixels else float(mask.mean())
    ys, xs = np.nonzero(mask)
    if not len(xs):
        return ratio, None
    return ratio, (int(xs.mean()) + x0, int(ys.mean()) + y0)


# ---- 地图 pin 的布局判据 ----------------------------------------------------------

# 蓝松鼠 pin 中心 -> 目标（出口传送门）pin 中心的实测偏移（基准画布像素）。
# 实测帧：``runtime_logs/_lab_capture_redo_pan1_after.png``
# 松鼠 pin 中心 (528, 289)、目标 pin 中心 (699, 130)。
MERCHANT_PIN_TO_TARGET = (171, -159)

# 地图内容区的实测范围（docstring 第 3 条）。算出来的目标 pin 落在外面就不点。
MAP_CANVAS = (0, 56, 1150, 1060)

# 同行类别中心 y=按钮中心 y−82；两帧9行标定差81~83。
# 样本类别/按钮y：212/293、429/512、647/729、865/946。
# 偏移符号不得反转，否则会将相邻商品类别配给当前行。
BUY_TO_CATEGORY_DY = -82

# 行距 218 ⇒ 容差 60 两边各留 130+ 像素空档（相邻行的类别在 ±218 处）。
BUY_ROW_PAIR_TOLERANCE = 60

# ---- 第二道锁：商品名里必须有一个「石」字 --------------------------------------
#
# ⚠️ 光靠「类别标签」这一条不够 —— 上面那次事故就是它单独失灵的结果。
# 商品名（下级装备强化石 / 传说神器强化石）里都有「石」，而强化拳套、友情点数没有。
# 于是再问一句「这一行的商品名里有没有『石』」，两条都成立才买。
#
# 实测区分度（阈值 0.80）：
#   强化石商品名 0.943~1.000 / 强化拳套 0.508 / 友情点数 0.459
# ⇒ 中间隔着 0.44，比类别标签那条（0.90 vs 0.74，只隔 0.16）厚得多。
#
# 商品名中心 y = 类别中心 y + 48 = 购买按钮中心 y − 34（两张帧实测 −34~−39）。
STONE_NAME_TO_BUY_DY = -34
# 行距 218 ⇒ 容差 30 两边各留 180+ 像素空档；同时刚好把类别行那个「石」
# （在 −82 处，距目标 48）排除在外。
STONE_NAME_TOLERANCE = 30
