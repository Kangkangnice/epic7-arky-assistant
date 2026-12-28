"""迷宫商人采购：进入指定区域、到达流浪商人、按授权商品逐行购买后安全退出。

- 开局确认 1 区域选中；进场与真实战斗分别识别（morale_smiley / battle_turn_bar）。
- 地图按出口及邻近松鼠、宝箱布局定位；出口搜索及西行有明确次数上限。
- 走路、过场与控件淡入时等待；明确遇战或寻路失败才走失败退出，保留真实原因。
- 强化石须同一行类别与 OCR 行名含「强化石」；友情点数和书签须图标与精确品名一致。
- 售罄与秘密商店共用黄色 0/1 模板；购买前保存同行商品名与配额快照，确认窗只复核商品名。
- 提交后来源页仍在即按公共口径补点；同行由可买变为售罄才入账，配额减一为冗余证据。
- 商店下滑只发手势；列表指纹核对位移，页底核对末屏按钮行与整页位移。
  达到扫描上限却未确认页底时保留现场。
- 确认巡检完成才正常退出；回执未明、识别冲突不得当作成功或重复购买。
- 已进入迷宫与退出后的同一详情页由 entered 进度标记区分。

关键标定：区域选中落差 69、行高 141、容差 90；地图蓝色控件在走路帧占比 0.20，
站定 0.27~0.28。强化石类别位于购买按钮上方（-82）。售罄 0/1 黄色掩膜得分
0.93~0.99、可买行 0.57，阈值 0.72。
具体动作契约见本模块，视觉证据见 evidence/labyrinth_stone.py，
业务手册见 docs/maintenance/labyrinth_stone.md。
"""

from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from time import sleep as default_sleep
from typing import Callable, Optional

import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.frame_geometry import crop_at_legacy_region
from auto_game_unified.core.matcher import (
    InvalidVisualMeasurement,
    Match,
    best_match,
    find_best_template,
    load_template,
    locate_with_fallback,
    overseas_text_enabled,
    scan_repeated_with_fallback,
)
from auto_game_unified.core.recognition_trace import trace_reference_window
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import (
    ManualStop,
    PurchaseReceiptUnclear,
    ResourceExhausted,
    Runtime,
    SceneEvidenceUnconfirmed,
    ShopScanUnconfirmed,
)
from auto_game_unified.games.epic7.evidence.common import EvidenceState
from auto_game_unified.games.epic7.evidence.labyrinth_stone import (
    BUY_ROW_PAIR_TOLERANCE,
    BUY_TO_CATEGORY_DY,
    MAP_BUTTON_BLUE_RATIO,
    MAP_BUTTON_CONTENT,
    MAP_BUTTON_MIN_SCORE,
    MAP_CANVAS,
    MERCHANT_PIN_TO_TARGET,
    REFERENCE_SIZE,
    SHARED_TEXT_ANCHORS,
    build_labyrinth_stone_evidence,
    button_white_pixels,
    map_button_blue_blob,
)
from auto_game_unified.games.epic7.resume_probe import ResumePoint
from auto_game_unified.games.epic7.route_action import RouteAction, coordinate_kwargs
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.evidence.shop_purchase import (
    ShopRowLayout,
    read_shop_row_name,
    read_shop_row_quota,
    read_shop_text,
)
from auto_game_unified.games.epic7.evidence.shop_refresh import (
    LIST_FINGERPRINT_CHANGE_BITS,
    SOLD_OUT_THRESHOLD,
    content_list_fingerprint,
    raw_list_fingerprint,
    shop_fingerprint_distance,
    yellow_mask,
)
from auto_game_unified.games.epic7.shared_text import (
    confirm_text_template, find_exact_content_text, find_exact_text,
)
from auto_game_unified.games.epic7.unknown_screen import UnknownPage, UnrecognizedScreen
from auto_game_unified.games.epic7.template_paths import is_pc, is_template_root


class LabyrinthMapTitleUnconfirmed(SceneEvidenceUnconfirmed):
    """准备战斗页地图名未确认，禁止进场并保留当前画面。"""


class LabyrinthStoneState(Enum):
    BATTLE_MENU = "battle_menu"
    LABYRINTH_LIST = "labyrinth_list"
    LABYRINTH_DETAIL = "labyrinth_detail"
    TEAM = "team"
    STORY = "story"
    ROOM = "room"
    MAP = "map"
    TELEPORT_CONFIRM = "teleport_confirm"
    UNKNOWN_DIALOG = "unknown_dialog"
    MERCHANT_ROOM = "merchant_room"
    SHOP = "shop"
    BUY_CONFIRM = "buy_confirm"
    BATTLE = "battle"
    PAUSE = "pause"
    GIVEUP = "giveup"
    QUICK_MENU = "quick_menu"
    LOBBY = "lobby"
    FINISHED = "finished"


STATE_LABELS = {
    LabyrinthStoneState.BATTLE_MENU: "战斗菜单·一般页",
    LabyrinthStoneState.LABYRINTH_LIST: "迷宫列表",
    LabyrinthStoneState.LABYRINTH_DETAIL: "迷宫详情页",
    LabyrinthStoneState.TEAM: "准备战斗页",
    LabyrinthStoneState.STORY: "开场剧情",
    LabyrinthStoneState.ROOM: "迷宫房间",
    LabyrinthStoneState.MAP: "地图页",
    LabyrinthStoneState.TELEPORT_CONFIRM: "传送确认弹窗",
    LabyrinthStoneState.UNKNOWN_DIALOG: "认不出标题的双按钮弹窗",
    LabyrinthStoneState.MERCHANT_ROOM: "商人房",
    LabyrinthStoneState.SHOP: "商店页",
    LabyrinthStoneState.BUY_CONFIRM: "购买确认弹窗",
    LabyrinthStoneState.BATTLE: "迷宫内战斗（本路线不该出现）",
    LabyrinthStoneState.PAUSE: "暂停菜单",
    LabyrinthStoneState.GIVEUP: "放弃战斗确认框",
    LabyrinthStoneState.QUICK_MENU: "右上角快捷菜单",
    LabyrinthStoneState.LOBBY: "大厅",
    LabyrinthStoneState.FINISHED: "本轮已结束",
}

# evidence 页面键 -> 状态。顺序即判定意图（弹窗在前）。
_PAGE_STATES = (
    ("labyrinth_stone.buy_confirm", LabyrinthStoneState.BUY_CONFIRM),
    ("labyrinth_stone.teleport_confirm", LabyrinthStoneState.TELEPORT_CONFIRM),
    # 标题未识别的双按钮弹窗：必须排在传送弹窗**后面**（传送框也有这两个按钮）。
    ("labyrinth_stone.unknown_dialog", LabyrinthStoneState.UNKNOWN_DIALOG),
    ("labyrinth_stone.giveup_confirm", LabyrinthStoneState.GIVEUP),
    ("labyrinth_stone.pause", LabyrinthStoneState.PAUSE),
    # 快捷菜单是盖在迷宫详情页上的浮层，底下那页的锚点照样可见 ⇒ 必须排在详情页前面。
    ("labyrinth_stone.quick_menu", LabyrinthStoneState.QUICK_MENU),
    # 商店也是盖在商人房上的浮层 ⇒ 排在商人房前面。
    ("labyrinth_stone.shop", LabyrinthStoneState.SHOP),
    ("labyrinth_stone.merchant_room", LabyrinthStoneState.MERCHANT_ROOM),
    # 战斗也必须排在房间前面：战斗画面左上角同样挂着士气笑脸，
    # 两页唯一的差别是底部那条回合条。顺序反了会把真战斗读成房间。
    ("labyrinth_stone.battle", LabyrinthStoneState.BATTLE),
    ("labyrinth_stone.map", LabyrinthStoneState.MAP),
    ("labyrinth_stone.room", LabyrinthStoneState.ROOM),
    ("labyrinth_stone.story", LabyrinthStoneState.STORY),
    ("labyrinth_stone.team", LabyrinthStoneState.TEAM),
    ("labyrinth_stone.labyrinth_detail", LabyrinthStoneState.LABYRINTH_DETAIL),
    ("labyrinth_stone.labyrinth_list", LabyrinthStoneState.LABYRINTH_LIST),
    ("labyrinth_stone.battle_menu", LabyrinthStoneState.BATTLE_MENU),
    ("labyrinth_stone.lobby", LabyrinthStoneState.LOBBY),
)

# 开局接力能落脚的页面：**除了大厅、终态、购买确认框，其余都接**。
#
# ⚠️ 本路线只把**一个**弹窗排除在外 —— 购买确认框。它一旦点下去就花钱，
# 而接力看到的是「停在某个购买框上」这一帧，**认不出这一行买的是什么**：
# 万一是你自己手动点的「强化拳套」，接上去就是替你按了确认。宁可回大厅重走一遍。
# （放弃战斗确认框不在此列：放弃本来就是这条路线自己要做的事，没有额外代价。）
#
# ⚠️ 传送确认框**接**，但接上去一律按取消（见 ``_at_teleport_confirm``）：
# 没有 ``teleport_armed`` 就没有确认授权，而传送要花 3 士气。
#
# ⚠️ ``entered`` 的拨法见 ``mark_entered``：进过迷宫之后再落到详情页，
# 下一步是「回大厅」而不是「再进一次迷宫」。
_RESUMABLE_STATES = tuple(
    state
    for state in LabyrinthStoneState
    if state
    not in (
        LabyrinthStoneState.LOBBY,
        LabyrinthStoneState.FINISHED,
        LabyrinthStoneState.BUY_CONFIRM,
        # 快捷菜单是全局覆盖页，不能证明迷宫接力身份。
        LabyrinthStoneState.QUICK_MENU,
    )
)

# 「已经进过迷宫了」的分界线：站在这几页上说明迷宫已经进去了。
_AFTER_ENTRY_STATES = frozenset(
    {
        LabyrinthStoneState.ROOM,
        LabyrinthStoneState.MAP,
        LabyrinthStoneState.TELEPORT_CONFIRM,
        LabyrinthStoneState.UNKNOWN_DIALOG,
        LabyrinthStoneState.MERCHANT_ROOM,
        LabyrinthStoneState.SHOP,
        LabyrinthStoneState.BUY_CONFIRM,
        LabyrinthStoneState.BATTLE,
        LabyrinthStoneState.PAUSE,
        LabyrinthStoneState.GIVEUP,
    }
)

# 详情页以「1 区域」标签模板与金色选中框的纵向落差判断候选。
# 位置接近不能排除标签模板误识别，入场前仍须在准备战斗页确认地图名。
REGION_ROW_TOLERANCE = 90
# Gold match is the lower-left ornament; OCR both selected and candidate row labels.
_REGION_SELECTED_LABEL_OFFSET = (-46, -94, 125, 47)
_REGION_CANDIDATE_LABEL_OFFSET = (-65, -25, 125, 47)
_REGION_ONE_TEXT = "1区域"

# 准备战斗页右侧地图名独占一行，不包含上方迷宫名或下方目标。
_TEAM_MAP_TITLE = "寂静回廊"
_TEAM_MAP_TITLE_REGION = (1384, 225, 258, 58)
_TEAM_MAP_TITLE_CONTENT = frame_geometry.ContentSearchRegion.from_legacy(_TEAM_MAP_TITLE_REGION)

# 「选择 1 区域」使用同一坐标双击；是否选中仍由页内判据复核。
_REGION_DOUBLE_TAP_GAP_SECONDS = 0.12

# 寻路重试上界不超过三次，与公共同名动作四次额度保持区分。

MAX_MAP_DRAGS = 3  # 地图最多拖几次还看不到目标 pin
MAX_PIN_CLICKS = 2  # 同一个出口 pin 最多点几次
MAX_WEST_WALKS = 3  # 落地之后最多往西走几间房
MAX_SHOP_SCROLLS = 3  # 商店最多下滑几次

# ---- 拖动 / 滑动的手势 ---------------------------------------------------------
#
# 实测（``runtime_logs/_lab_probe2_out.txt``）：一次 ``(376, +297)`` 的拖动把商人 pin
# 从视口外拖进来了。地图开图时视野停在**右下角** ⇒ 内容要往右下拖（= 视角往左上移）。
#
# 地图拖动起点位于地图内容区（实测 x0~1150 / y56~1060）；Runner 直接发手势。
MAP_PAN_START = (300, 620)
MAP_PAN_END = (676, 917)
MAP_PAN_DURATION_MS = 600
# 已识别的出口越界时，将目标向地图内侧留出少量空间；单次位移不超过原搜索手势。
MAP_PAN_CORRECTION_INSET = 64

# 迷宫条目随探险进度排序：先识别当前画面，未命中先向列表头查找一次，
# 再向列表尾查找最多两次（两方向共用滑动预算）。
LIST_SCROLL_START = (1700, 380)
LIST_SCROLL_END = (1700, 900)
LIST_SCROLL_DURATION_MS = 600
MAX_LIST_SCROLLS = 3  # 向列表头一次，再向尾部最多两次
# 区域列表仍回顶部：手指向下拖，固定的选中槽会依次套过每一行。
# 拖到顶部时「1 区域」落入选中槽；与迷宫列表的查找方向不同。
REGION_SCROLL_START = (1180, 500)
REGION_SCROLL_END = (1180, 920)
REGION_SCROLL_DURATION_MS = 600
MAX_REGION_SCROLLS = 3  # 区域列表拖回顶部最多几次
# 滑动动作携带的落点只进日志（真正的输入是 Runner 补发的手势，不点这个坐标）。
LIST_SCROLL_POINT = (1690, 210)
REGION_SCROLL_POINT = (1180, 620)

# 商店列表下滑：起点在「类别列」和「购买列」中间那条商品区里。
MERCHANT_ROW = ShopRowLayout(
    name=(1010, -61, 310, 48),
    quota=(1630, -25, 80, 48),
    price=(1696, -106, 157, 58),
    currency=(1631, -81),
)
SHOP_SCROLL_START = (1400, 880)
SHOP_SCROLL_END = (1400, 580)
SHOP_SCROLL_DURATION_MS = 500
# 售罄 0/1 与秘密商店是同一个控件：模板、黄色掩膜和阈值都借用秘密商店那一份。
SHOP_SOLD_OUT_REGION = (1500, 140, 420, 992)
# 列表指纹只取商品图标/名字列，避开右侧配额与按钮列（买入后只有那两列会变）。
SHOP_LIST_CONTENT_REGION = (833, 68, 447, 940)
# 同一份实拍货架的两行锚点向上移动了 325、326 像素，两份末屏实拍的按钮等距排列。
# 列表下滑约 108 像素也会出现同样的末屏按钮位置，必须同时核对相对首屏的位移。
SHOP_TOP_BUY_ROWS = (299, 516, 734, 951)
SHOP_BOTTOM_OFFSET = 325
SHOP_BOTTOM_BUY_ROWS = (191, 408, 626, 843, 1061)
SHOP_BOTTOM_ROW_TOLERANCE = 5
# 购买控件右侧易压入英雄头像；逐行读取只比左侧 60 列，再把中心补回完整模板中心。
_BUY_BUTTON_MATCH_WIDTH = 60


def state_label(state: LabyrinthStoneState) -> str:
    return STATE_LABELS.get(state, state.value)


def _inside_map_canvas(point: tuple[int, int]) -> bool:
    """目标点落在地图内容区里吗？外面一律不点（那儿可能是别的东西）。"""
    x, y = point
    left, top, width, height = MAP_CANVAS
    return left <= x <= left + width and top <= y <= top + height

def _map_pan_correction(target: tuple[int, int]) -> tuple[int, int]:
    """仅纠正越界轴；有效范围和输入单次幅度保持原契约。"""
    left, top, width, height = MAP_CANVAS

    def axis(value: int, low: int, high: int, limit: int) -> int:
        if value < low:
            return min(limit, low + MAP_PAN_CORRECTION_INSET - value)
        if value > high:
            return max(-limit, high - MAP_PAN_CORRECTION_INSET - value)
        return 0

    return (
        axis(target[0], left, left + width, abs(MAP_PAN_END[0] - MAP_PAN_START[0])),
        axis(target[1], top, top + height, abs(MAP_PAN_END[1] - MAP_PAN_START[1])),
    )


@dataclass(frozen=True)
class LabyrinthStoneAction(RouteAction):
    """一个动作，**必须声明出处与出口验收**（新路线准入，见模块 docstring 对账表）。"""
    reason: str = ""
    map_pan_delta: tuple[int, int] | None = None


@dataclass(frozen=True)
class LabyrinthStoneTemplates:
    labyrinth_card: np.ndarray
    labyrinth_entry: np.ndarray
    # PC 迷宫列表卡片的另一外观；模拟器不装配此候选。
    labyrinth_entry_alt: np.ndarray | None
    # 列表页固定的「进行中的迷宫」标题栏：条目滚出视口后仍能认出这一页。
    labyrinth_list_header: np.ndarray
    select_team_button: np.ndarray
    region_row1_label: np.ndarray
    region_selected_box: np.ndarray
    # PC 专属：图只放在 ``labyrinth_stone/pc/``，模拟器载入为 None。
    battle_start_button: np.ndarray
    skip_button: np.ndarray
    morale_smiley: np.ndarray
    map_button: np.ndarray
    battle_turn_bar: np.ndarray
    room_marker_w: np.ndarray
    map_close_button: np.ndarray
    map_pin_merchant: np.ndarray
    teleport_title: np.ndarray
    teleport_confirm_button: np.ndarray
    teleport_cancel_button: np.ndarray
    merchant_label: np.ndarray
    merchant_body: np.ndarray
    shop_title: np.ndarray
    stone_category: np.ndarray
    stone_in_name: np.ndarray
    # 目标商品图标复用秘密商店同一素材；不同商店的类别标签可能不同。
    covenant_candidate: np.ndarray
    mystic_candidate: np.ndarray
    friendship_candidate: np.ndarray
    # 售罄 0/1 与秘密商店共用同一素材与黄色掩膜口径。
    sold_out_0_of_1_current: np.ndarray
    buy_button: np.ndarray
    shop_footer: np.ndarray
    buy_dialog_title: np.ndarray
    buy_dialog_confirm: np.ndarray
    buy_dialog_cancel: np.ndarray
    pause_title: np.ndarray
    giveup_button: np.ndarray
    giveup_dialog_finish: np.ndarray
    quick_menu_grid_top: np.ndarray
    quick_menu_tavern: np.ndarray
    lobby_episode_menu: np.ndarray
    tabs_bar: np.ndarray
    back_arrow: np.ndarray
    pause_icon: np.ndarray
    quick_menu_button: np.ndarray
    evidence: object = None
    # PC 专属判据仅在 pc 为真时启用。
    pc: bool = False
    shared_only: bool = False


def build_labyrinth_stone_templates(template_dir: Path) -> LabyrinthStoneTemplates:
    def load(name: str) -> np.ndarray:
        return load_template(str(template_dir / f"{name}.png"))

    def load_optional(name: str) -> np.ndarray | None:
        path = template_dir / f"{name}.png"
        return load_template(str(path)) if Path(path).is_file() else None

    def load_shared(name: str) -> np.ndarray:
        """秘密商店里同款商品的图标，跨目录借用（同 tower.py 借 story/auto_off.png）。"""
        return load_template(str(template_dir.parent / "shop_refresh" / f"{name}.png"))

    return LabyrinthStoneTemplates(
        labyrinth_card=load("labyrinth_card"),
        labyrinth_entry=load("labyrinth_entry"),
        # 备选画法：用 `load_optional` —— 模拟器没有这张图，必须拿到 None 而不是抛错。
        labyrinth_entry_alt=load_optional("labyrinth_entry_alt"),
        labyrinth_list_header=load("labyrinth_list_header"),
        select_team_button=load("select_team_button"),
        region_row1_label=load("region_row1_label"),
        region_selected_box=load("region_selected_box"),
        battle_start_button=load("battle_start_button"),
        skip_button=load("skip_button"),
        morale_smiley=load("morale_smiley"),
        map_button=load("map_button"),
        battle_turn_bar=load("battle_turn_bar"),
        room_marker_w=load("room_marker_w"),
        map_close_button=load("map_close_button"),
        map_pin_merchant=load("map_pin_merchant"),
        teleport_title=load("teleport_title"),
        teleport_confirm_button=load("teleport_confirm_button"),
        teleport_cancel_button=load("teleport_cancel_button"),
        merchant_label=load("merchant_label"),
        # 从 160×180 的商人图只取脸部，避开摆动的耳朵、衣服和四肢。
        merchant_body=load("merchant_body")[:40, 53:107],
        shop_title=load("shop_title"),
        stone_category=load("stone_category"),
        stone_in_name=load("stone_in_name"),
        covenant_candidate=load_shared("covenant_candidate"),
        mystic_candidate=load_shared("mystic_candidate"),
        friendship_candidate=load_shared("friendship_candidate"),
        sold_out_0_of_1_current=load_shared("sold_out_0_of_1_current"),
        buy_button=load("buy_button"),
        shop_footer=load("shop_footer"),
        buy_dialog_title=load("buy_dialog_title"),
        buy_dialog_confirm=load("buy_dialog_confirm"),
        buy_dialog_cancel=load("buy_dialog_cancel"),
        pause_title=load("pause_title"),
        giveup_button=load("giveup_button"),
        giveup_dialog_finish=load("giveup_dialog_finish"),
        quick_menu_grid_top=load("quick_menu_grid_top"),
        quick_menu_tavern=load("quick_menu_tavern"),
        lobby_episode_menu=load("lobby_episode_menu"),
        tabs_bar=load("tabs_bar"),
        back_arrow=load("back_arrow"),
        pause_icon=load("pause_icon"),
        quick_menu_button=load("quick_menu_button"),
        evidence=build_labyrinth_stone_evidence(template_dir),
        pc=is_pc(template_dir),
        shared_only=bool(getattr(template_dir, "shared_only", False)),
    )


class LabyrinthStoneStateMachine:
    """迷宫强化石一轮的纯视觉决策：**每一帧都从画面重新判页面**。

    跨帧进度只有四个，全都**画面上看不出来**，所以必须记在状态机上：

    - ``entered``：已经点过「战斗开始」了吗（迷宫详情页会来两次）；
    - ``teleported``：这一趟的传送用掉了没有（决定房间里是「开地图」还是「赶路」）；
    - ``shop_done``：商店逛完了没有（否则离开商店会又被商人房塞回去）；
    - ``map_done``：地图这一段认输了没有（找不到出口就别再开地图了）。

    其余的（拖了几次 / 点了几次 pin / 走了几间房 / 下滑了几次）只是**有界重试的账本**。
    """

    _REFERENCE_SIZE = REFERENCE_SIZE

    def __init__(
        self,
        templates: LabyrinthStoneTemplates | Path,
        *,
        initial_state: LabyrinthStoneState = LabyrinthStoneState.BATTLE_MENU,
        content_pixels: bool = False,
    ) -> None:
        self.templates = (
            build_labyrinth_stone_templates(templates)
            if is_template_root(templates)
            else templates
        )
        self._content_pixels = content_pixels
        self.state = initial_state
        self.completed_cycles = 0
        # 友情点数由路线选项控制，默认购买。
        self.buy_friendship = True
        # 「已经点过战斗开始、人在迷宫里了」。见类 docstring。
        self.entered = False
        self.teleported = False
        self.shop_done = False
        self.map_done = False
        # 这一趟买到手的强化石数量（只用于收尾时汇报，不参与任何决策）。
        # ⚠️ 恢复重进迷宫时**不清零**：它是这一轮的成绩单，不是重试账本。
        self.bought = 0
        # 每一笔买的是商店里哪一行（类别标签的 y，用来在收尾时汇报「买了哪几行」）。
        self.purchase_rows: list[int] = []
        # 记录本路线的购买授权；无授权时取消确认框。
        self.buy_armed = False
        # 刚点的那一行（购买按钮中心 y），确认框确认后记进 ``purchase_rows``。
        self.pending_row: int | None = None
        # 这一行是哪种目标商品：stone / friendship / covenant / mystic。
        self.pending_kind: str | None = None
        # 买入前快照：商品名绑定同一行，配额只作回执的冗余证据。
        self.pending_name: str | None = None
        self.pending_quota: tuple[int, int] | None = None
        # 确认购买只是提交；回店核实同行配额扣减后才入账。
        self.receipt_row: int | None = None
        # 回执成立时与 ``purchase_rows`` 同序记下品类，供收尾分项报账。
        self.receipt_kind: str | None = None
        self.purchase_kinds: list[str] = []
        # 已经提交过购买的行：无论回执成不成立都不再点（防重复扣费）。
        self.handled_rows: list[int] = []
        # 没售罄却没认出卖的是什么的行：这一行被跳过、不买，
        # 收尾时如实报出去 —— 少买一行不能没人知道。
        self.unrecognised_buyable_rows: list[int] = []
        # 有界重试账本（上限见模块常量）。
        # 已完成输入调用的地图拖动次数；候选观察和游戏位移均不据此入账。
        self.map_drags = 0
        self.pin_clicks = 0
        self.walks = 0
        # 入口段：列表 / 区域列表各「拖回顶部」了几次（拖到上界仍不满足就失败关闭）。
        self.list_scrolls = 0
        self.region_scrolls = 0
        # ``shop_scrolls`` 是「下滑了几次」的上限账本；``shop_scroll_verified`` 才是
        # 「核对到列表真的移动了几次」。收尾据此如实措辞：没核对到位移就不许说「翻完了」。
        self.shop_scrolls = 0
        self.shop_scroll_verified = 0
        self.shop_scan_unproven = False
        self._shop_scroll_pending = False
        self._shop_sig_at_top: tuple[tuple[int, np.ndarray], ...] = ()
        self._shop_scroll_candidate: tuple[tuple[int, np.ndarray], ...] = ()
        # 下滑前后各记一次列表指纹：只判列表是否真的动了。
        self._shop_fp_candidate = ""
        self._shop_fp_before_scroll = ""
        self._sold_template_mask = yellow_mask(
            self.templates.sold_out_0_of_1_current
        )
        # 点击指定出口时记录传送授权；无授权时取消传送确认框。
        self.teleport_armed = False
        self.finish_reason = ""
        # 「中途做不下去了」的**真实原因**。非空 = 这一趟不算完成，回家后 Runner 报错。
        # ⚠️ 它与 ``finish_reason`` 是两回事：后者是「正常走完一遍」的结论。
        self.blocked_reason = ""
        self._confirmed_page = ""
        # 迷宫列表点的是哪一颗候选（主图 / PC 备选），写进动作依据便于复盘。
        self._last_entry_candidate = ""

    # ---- 视觉判据 ----

    @contextmanager
    def _search_window(self, screen: np.ndarray, box: tuple[int, int, int, int]):
        if not self._content_pixels:
            yield screen, box, self._REFERENCE_SIZE
            return
        left, top, width, height = box
        ref_w, ref_h = self._REFERENCE_SIZE
        clipped = (left, top, min(width, ref_w - left), min(height, ref_h - top))
        with trace_reference_window(screen, screen, clipped) as pixels:
            size = (pixels.shape[1], pixels.shape[0])
            yield pixels, (0, 0, *size), size

    def _reference_match(self, match: Match | None, box: tuple[int, int, int, int]) -> Match | None:
        if match is None or not self._content_pixels:
            return match
        x, y, _, _ = frame_geometry.visible_reference_region(box)
        point = (match.center[0] + x, match.center[1] + y)
        if frame_geometry.to_render_point(point) is None:
            return None
        return replace(match, center=point)

    def _locate_original(self, screen: np.ndarray, name: str) -> Match | None:
        atom = self.templates.evidence.atom(name)
        template = getattr(self.templates, name)
        with self._search_window(screen, atom.region) as (pixels, region, size):
            match = locate_with_fallback(
                name, pixels, template, atom.threshold, region=region,
                reference_size=size, mode=atom.match_mode, text=atom.text_fallback,
            )
        if match is None and (self.templates.shared_only or overseas_text_enabled()) and name in SHARED_TEXT_ANCHORS:
            box, literal = SHARED_TEXT_ANCHORS[name]
            with self._search_window(screen, box) as (pixels, region, size):
                match = confirm_text_template(pixels, template, region, literal, size)
            return self._reference_match(match, box)
        if match is None and name == "battle_start_button":
            with self._search_window(screen, (95, 62, 210, 80)) as (pixels, region, size):
                title = find_exact_text(pixels, region, "准备战斗", size, white_text=True)
            if title is not None:
                with self._search_window(screen, atom.region) as (pixels, region, size):
                    match = find_exact_text(pixels, region, "战斗开始", size)
        return self._reference_match(match, atom.region)

    def _locate(
        self, screen: np.ndarray, name: str, *, content_render: np.ndarray | None = None,
    ) -> Optional[Match]:
        if self._content_pixels:
            return self._locate_original(screen, name)
        atom = self.templates.evidence.atom(name)
        template = getattr(self.templates, name)
        if content_render is not None and name != "select_team_button":
            raise ValueError("only the maze detail destination has original-pixel evidence")

        def localize(region):
            if content_render is None:
                return screen, region, atom.reference_size, (0, 0)
            roi = frame_geometry.render_roi_for_legacy_region(content_render, region)
            if roi is None:
                raise ValueError("maze detail search rectangle lies outside game content")
            height, width = roi.pixels.shape[:2]
            return roi.pixels, (0, 0, width, height), (width, height), region[:2]

        def reference_match(match, origin):
            if match is None or origin == (0, 0):
                return match
            x, y = origin
            return Match((x + match.center[0], y + match.center[1]), match.score, match.scale)

        view, region, reference, origin = localize(atom.region)
        # 走 ``locate_with_fallback``（与导航层、视觉诊断**同一把尺子**）：原样先比，
        # 不过阈才按 ``SMOOTH_FALLBACK_ANCHORS`` / ``SCALE_FALLBACK_ANCHORS`` 补一次。
        match = locate_with_fallback(
            name,
            view,
            template,
            atom.threshold,
            region=region,
            reference_size=reference,
            mode=atom.match_mode,
            text=atom.text_fallback,
        )
        # 限区精确文字佐证允许 PC 与已确认外服；国服/未知继续原样。
        if match is None and (self.templates.shared_only or overseas_text_enabled()) and name in SHARED_TEXT_ANCHORS:
            region, literal = SHARED_TEXT_ANCHORS[name]
            view, region, reference, origin = localize(region)
            return reference_match(confirm_text_template(view, template, region, literal, reference), origin)
        if match is None and name == "battle_start_button" and find_exact_text(
            screen, (95, 62, 210, 80), "准备战斗", atom.reference_size,
            white_text=True,
        ) is not None:
            return find_exact_text(screen, atom.region, "战斗开始", atom.reference_size)
        return reference_match(match, origin)

    def _best(self, screen: np.ndarray, name: str) -> Optional[Match]:
        """不打分的「最高分」：拿不到阈值也要看它到底几分（判淡入/过场用）。"""
        atom = self.templates.evidence.atom(name)
        with self._search_window(screen, atom.region) as (pixels, region, size):
            match = find_best_template(
                pixels, getattr(self.templates, name), region=region, reference_size=size,
            )
        return self._reference_match(match, atom.region)

    def _locate_all(self, screen: np.ndarray, name: str) -> list[Match]:
        """一屏里有多个同款控件时用这个（商店每一行都有一个「购买」）。

        走逐行读取的公共入口（原样优先，PC 上原样空手且峰值近失时才按锚点自己的
        许可补测），返回顺序仍是分数从高到低 —— 与旧 ``find_all_templates`` 一致。
        """
        atom = self.templates.evidence.atom(name)
        template = getattr(self.templates, name)
        trim_right = 0
        if name == "buy_button":
            trim_right = template.shape[1] - _BUY_BUTTON_MATCH_WIDTH
            template = template[:, :_BUY_BUTTON_MATCH_WIDTH]
        with self._search_window(screen, atom.region) as (pixels, region, size):
            scan = scan_repeated_with_fallback(
                name, pixels, template, atom.threshold,
                region=region, reference_size=size, text=atom.text_fallback,
                prefer_content_view=not self._content_pixels,
            )
        if scan.rejection is not None:
            # 结构性问题（画面比例对不上、模板比搜索区大、候选预算耗尽）不能被
            # 当成「这一页没有这几行」，否则商店会静默变成「无可购买项」。
            raise InvalidVisualMeasurement(f"迷宫逐行锚点 {name}: {scan.rejection}")
        matches = []
        for match in scan.matches:
            if trim_right:
                match = replace(
                    match,
                    center=(match.center[0] + trim_right // 2, match.center[1]),
                )
            found = self._reference_match(match, atom.region)
            if found is not None:
                matches.append(found)
        return matches

    def _required(self, screen: np.ndarray, name: str) -> Match:
        """拿不到就失败关闭：**绝不猜坐标**。"""
        match = self._locate(screen, name)
        if match is None:
            raise UnrecognizedScreen(
                f"迷宫强化石画面[{state_label(self.state)}]未识别到所需控件：{name}；"
                "已停止，未点击目标控件"
            )
        return match

    def _locate_any(self, screen: np.ndarray, names: tuple[str, ...]) -> Optional[Match]:
        """同组候选里分最高的一颗；未装配的候选跳过。找不到返回 None。"""
        best: Optional[Match] = None
        best_name = ""
        for name in names:
            if getattr(self.templates, name, None) is None:
                continue
            match = self._locate(screen, name)
            if match is not None and (best is None or match.score > best.score):
                best, best_name = match, name
        if best is not None:
            self._last_entry_candidate = best_name
        return best

    def _required_any(self, screen: np.ndarray, names: tuple[str, ...]) -> Match:
        """页面 any_of 与点击定位使用同一组候选；未装配的候选跳过。"""
        best = self._locate_any(screen, names)
        if best is None:
            raise UnrecognizedScreen(
                f"迷宫强化石画面[{state_label(self.state)}]未识别到所需控件："
                f"{'/'.join(names)}；已停止，未点击目标控件"
            )
        return best

    def observe_page(
        self, screen: np.ndarray, *, detail_render: np.ndarray | None = None,
    ) -> Optional[LabyrinthStoneState]:
        """Classify in the same order; optionally shadow only the detail landing anchor."""
        profile = self.templates.evidence
        flags = {
            key: (
                self._locate(screen, key, content_render=detail_render)
                if key == "select_team_button" and detail_render is not None else self._locate(screen, key)
            ) is not None
            for key in profile.atoms
        }
        for page_key, state in _PAGE_STATES:
            if profile.page(page_key).evaluate(flags) is EvidenceState.SAFE:
                return state
        return None

    def _region1_selected(self, screen: np.ndarray) -> bool:
        """区域列表现在选中的是 1 区域吗？

        ⚠️ **量不出来就当「没选中」**，去点一下「1 区域」。点已经选中的那一行
        没有任何副作用，而反过来（量不出来就当选中）会默默进错区域 ——
        那是本项目最不能接受的一类错（静默做错事）。真的一直量不出来，
        主循环四次之后会停下并留诊断，不会无限点。
        """
        box = self._locate(screen, "region_selected_box")
        label = self._locate(screen, "region_row1_label")
        if box is None or label is None:
            return False
        if abs(box.center[1] - label.center[1]) > REGION_ROW_TOLERANCE:
            return False
        return self._region_one_label_at(screen, box.center, _REGION_SELECTED_LABEL_OFFSET)

    def _region_one_label_at(
        self, screen: np.ndarray, center: tuple[int, int],
        offset: tuple[int, int, int, int],
    ) -> bool:
        dx, dy, width, height = offset
        region = (center[0] + dx, center[1] + dy, width, height)
        clipped = frame_geometry.clip_legacy_region_to_render(region)
        if clipped is None or clipped[2:] != region[2:]:
            return False
        if self._content_pixels:
            match = find_exact_content_text(
                screen, frame_geometry.ContentSearchRegion.from_legacy(region),
                _REGION_ONE_TEXT, white_text=True,
            )
        else:
            match = find_exact_text(
                screen, region, _REGION_ONE_TEXT, self._REFERENCE_SIZE, white_text=True,
            )
        return match is not None

    # ---- 商店：哪一行还能买 -----------------------------------------------------

    def _row_sold_out_score(self, yellow: np.ndarray, y: int) -> float:
        """这一行的售罄 0/1 得分：黄色掩膜 + 秘密商店同一张模板。"""
        region = (
            SHOP_SOLD_OUT_REGION[0],
            max(SHOP_SOLD_OUT_REGION[1], y - 95),
            SHOP_SOLD_OUT_REGION[2],
            190,
        )
        with self._search_window(yellow, region) as (pixels, box, size):
            match = find_best_template(
                yellow_mask(pixels) if self._content_pixels else pixels,
                self._sold_template_mask, region=box, reference_size=size,
            )
        match = self._reference_match(match, region)
        if match is None or abs(match.center[1] - y) > BUY_ROW_PAIR_TOLERANCE:
            return 0.0
        return float(match.score)

    def _row_sold_out(self, yellow: np.ndarray, y: int) -> bool:
        return self._row_sold_out_score(yellow, y) >= SOLD_OUT_THRESHOLD

    def _record_unrecognised(self, y: int) -> None:
        if not any(
            abs(y - known) <= BUY_ROW_PAIR_TOLERANCE
            for known in self.unrecognised_buyable_rows
        ):
            self.unrecognised_buyable_rows.append(y)

    def _buyable_row(self, screen: np.ndarray):
        """从上往下选择未售罄且商品身份明确的行。

        售罄由与秘密商店共用的黄色 0/1 模板判定（售罄 0.93~0.99、可买 0.57，
        阈 0.72），不再用按钮白字或配额代理。强化石要求同行类别及 OCR 行名含
        「强化石」；友情点数和书签要求共享图标与精确品名。名字读不出或对不上
        目标商品的行不买，按位置记账由收尾报出。
        """
        categories = self._locate_all(screen, "stone_category")
        # 图标路：三张图共用同一个搜索区、同一把尺子，命中任意一个就算目标商品。
        # 友情点数可关闭；关闭后它不进入目标名单，也不会被当成「缺购买按钮」。
        icon_kinds = [
            ("covenant", "covenant_candidate"),
            ("mystic", "mystic_candidate"),
        ]
        if self.buy_friendship:
            icon_kinds.append(("friendship", "friendship_candidate"))
        icons = [
            (kind, match)
            for kind, name in icon_kinds
            for match in self._locate_all(screen, name)
        ]
        buttons = self._locate_all(screen, "buy_button")
        yellow = screen if self._content_pixels else yellow_mask(screen)
        for button in sorted(buttons, key=lambda match: match.center[1]):
            y = button.center[1]
            if any(
                abs(y - handled) <= BUY_ROW_PAIR_TOLERANCE
                for handled in self.handled_rows
            ):
                # 这一行已经提交过购买：不管回执核对结果如何都不再点，防重复扣费。
                continue
            if self._row_sold_out(yellow, y):
                continue
            live = button_white_pixels(screen, button.center, content_pixels=self._content_pixels)
            icon_kind = next(
                (
                    kind
                    for kind, icon in icons
                    if abs(icon.center[1] - y) <= BUY_ROW_PAIR_TOLERANCE
                ),
                None,
            )
            category_ok = any(
                abs(category.center[1] - (y + BUY_TO_CATEGORY_DY))
                <= BUY_ROW_PAIR_TOLERANCE
                for category in categories
            )
            # 名字判据走 OCR：读整行名，含「强化石」才算强化石行。
            # 名字本身就是文字，OCR 不受字体画法/单个字形缩放影响；
            # 单字模板在 PC 上会失配（实测 0.599 < 0.8），模拟器与 PC 统一用 OCR。
            name = read_shop_row_name(screen, y, MERCHANT_ROW, **({"content_pixels": True} if self._content_pixels else {}))
            if icon_kind is None:
                if not (category_ok and name is not None and name.endswith("强化石")):
                    # 没售罄却没认出货：这一行不买，记下来由收尾报出去。
                    self._record_unrecognised(y)
                    continue
                kind = "stone"
            else:
                if name is None:
                    # 名字读不出，确认框无法按商品名授权，跳过并记账。
                    self._record_unrecognised(y)
                    continue
                kind = icon_kind
            return button, live, kind, name
        return None

    # ---- 动作构造 ----

    def _confirm_page(self, page: str) -> None:
        """登记「视觉确认我现在站在哪一页」，供主循环对账转场契约。

        ⚠️ 只在 ``next_action`` 开头按 ``observe_page`` 的结果写，不在 ``_action`` 里写：
        「本帧没有动作」的分支（大厅收工）不会走到 ``_action``，靠它写会让页面
        标识停在上一个动作的来源页，主循环于是认为上一个转场没成功、再点一遍。
        """
        self._confirmed_page = page

    def _capture_point(self, name: str, point: tuple[int, int]) -> tuple[int, int]:
        """把参考坐标动作点收口到当前坐标域；原图模式越界即拒绝下发。"""
        if not self._content_pixels or name == "open-map":
            return point
        physical = frame_geometry.to_render_point(point)
        if physical is None:
            raise UnrecognizedScreen("迷宫商店动作点落在游戏内容之外")
        return physical

    def _action(
        self,
        name: str,
        *,
        point: tuple[int, int],
        source_page: str,
        reason: str,
        target_pages: tuple[str, ...] = (),
        in_page_evidence: str = "",
        map_pan_delta: tuple[int, int] | None = None,
    ) -> LabyrinthStoneAction:
        return LabyrinthStoneAction(
            name=name,
            point=self._capture_point(name, point),
            content_pixels=self._content_pixels,
            source_page=source_page,
            target_pages=target_pages,
            in_page_evidence=in_page_evidence,
            reason=reason,
            map_pan_delta=map_pan_delta,
        )

    def _open_pause(self, screen: np.ndarray, page: str) -> LabyrinthStoneAction:
        """按确认巡检完成或明确失败退出的条件打开暂停菜单。

        走路或控件淡入时等待，不能因为未看见锚点就放弃；失败原因保留至 Runner。
        """
        icon = self._required(screen, "pause_icon")
        return self._action(
            "open-pause",
            point=icon.center,
            source_page=page,
            target_pages=(state_label(LabyrinthStoneState.PAUSE),),
            reason=f"打开暂停菜单准备放弃这一趟（右上角暂停图标@{icon.center}）",
        )

    def _give_up_because(self, screen: np.ndarray, page: str, why: str):
        """中途撤出：记下**真实**原因再去开暂停菜单。

        回家之后 Runner 会拿 ``blocked_reason`` 报错，所以这一趟不会算「完成」。
        """
        self.blocked_reason = why
        action = self._open_pause(screen, page)
        return self._action(
            action.name,
            point=action.point,
            source_page=action.source_page,
            target_pages=action.target_pages,
            reason=f"这一趟到此为止：{why}（先回家，随后报错，不算完成）",
        )

    # ---- 各页决策 ----

    def _at_battle_menu(self, screen: np.ndarray):
        card = self._required(screen, "labyrinth_card")
        return self._action(
            "open-labyrinth",
            point=card.center,
            source_page=state_label(LabyrinthStoneState.BATTLE_MENU),
            # PC 可直达迷宫详情，模拟器可先进入列表；均是合法转场出口。
            target_pages=(
                state_label(LabyrinthStoneState.LABYRINTH_LIST),
                state_label(LabyrinthStoneState.LABYRINTH_DETAIL),
            ),
            reason=f"战斗菜单「一般」页上的迷宫卡片（中心={card.center}）",
        )

    def _at_labyrinth_list(self, screen: np.ndarray):
        page = state_label(LabyrinthStoneState.LABYRINTH_LIST)
        # 页面判据是 any_of(labyrinth_entry, labyrinth_list_header)。
        # 目标不在当前视口时，以列表标题栏确认页面，先向列表头再向尾部查找。
        entry = self._locate_any(screen, ("labyrinth_entry", "labyrinth_entry_alt"))
        if entry is None:
            if self.list_scrolls < MAX_LIST_SCROLLS:
                header = self._locate(screen, "labyrinth_list_header")
                direction = "向列表顶部" if self.list_scrolls == 0 else "向列表底部"
                return self._action(
                    "scroll-labyrinth-list",
                    point=header.center if header is not None else LIST_SCROLL_POINT,
                    source_page=page,
                    in_page_evidence="仍处于「进行中的迷宫」列表页",
                    reason=f"列表里没看到「混乱的提雷尔城」，{direction}查找"
                           f"第 {self.list_scrolls + 1}/{MAX_LIST_SCROLLS} 次",
                )
            raise UnrecognizedScreen(
                "未识别到「混乱的提雷尔城」入口，已停止"
            )
        return self._action(
            "open-labyrinth-entry",
            point=entry.center,
            source_page=page,
            target_pages=(state_label(LabyrinthStoneState.LABYRINTH_DETAIL),),
            reason=f"迷宫列表里的「混乱的提雷尔城」（候选={self._last_entry_candidate} "
            f"分数={entry.score:.4f} 中心={entry.center}）",
        )

    def _at_labyrinth_detail(self, screen: np.ndarray):
        page = state_label(LabyrinthStoneState.LABYRINTH_DETAIL)
        if not self.entered:
            if not self._region1_selected(screen):
                # 每个玩家的区域列表停的位置不同；选中槽固定在列表里，拖到最顶时
                # 「1 区域」正好进槽（有金色边框）。先拖回顶部，拖到上界仍选不中
                # 才退回原来的点选（点已选中的行没有副作用）。
                label = self._locate(screen, "region_row1_label")
                if self.region_scrolls < MAX_REGION_SCROLLS:
                    return self._action(
                        "scroll-regions",
                        point=label.center if label is not None else REGION_SCROLL_POINT,
                        source_page=page,
                        in_page_evidence="尚未确认金色选中框所在行为1区域",
                        reason=f"未确认选中1区域，向下拖（列表回顶部并逐行选过去）"
                               f"第 {self.region_scrolls + 1}/{MAX_REGION_SCROLLS} 次",
                    )
                if label is None or not self._region_one_label_at(
                    screen, label.center, _REGION_CANDIDATE_LABEL_OFFSET,
                ):
                    raise UnrecognizedScreen(
                        "迷宫详情页区域列表拖到上界仍未确认「1 区域」；已停止"
                    )
                return self._action(
                    "select-region-1",
                    point=label.center,
                    source_page=page,
                    in_page_evidence=(
                        "候选标签所在行读到1区域，选中框与该行对应"
                    ),
                    reason=f"已识别候选行1区域，点击该行@{label.center}",
                )
            button = self._required(screen, "select_team_button")
            return self._action(
                "open-team",
                point=button.center,
                source_page=page,
                target_pages=(state_label(LabyrinthStoneState.TEAM),),
                reason=f"区域 1 已选中，点右下绿色「选择队伍」（中心={button.center}）",
            )
        # 已经进过迷宫 ⇒ 是放弃战斗后落回这一页，下一步是从快捷菜单回大厅。
        menu = self._required(screen, "quick_menu_button")
        return self._action(
            "open-quick-menu",
            point=menu.center,
            source_page=page,
            target_pages=(state_label(LabyrinthStoneState.QUICK_MENU),),
            reason=f"迷宫这一趟已经走完，从详情页右上角蓝色菜单回大厅（中心={menu.center}）",
        )

    def _at_team(self, screen: np.ndarray):
        button = self._required(screen, "battle_start_button")
        if self._content_pixels:
            title = find_exact_content_text(
                screen, _TEAM_MAP_TITLE_CONTENT, _TEAM_MAP_TITLE, white_text=True,
            )
        else:
            title = find_exact_text(
                screen, _TEAM_MAP_TITLE_REGION, _TEAM_MAP_TITLE, self._REFERENCE_SIZE,
                white_text=True,
            )
        if title is None:
            raise LabyrinthMapTitleUnconfirmed(
                f"准备战斗页未确认地图名称「{_TEAM_MAP_TITLE}」，未发出战斗开始操作"
            )
        # ⚠️ 进迷宫是一次性的：**点下去的这一帧就把 entered 记上**。
        # 放在这里而不是等看到房间，是因为详情页会来两次 —— 等看到房间再记，
        # 中途一旦被恢复打断就会把「放弃后落回详情页」读成「还没进场」。
        self.entered = True
        return self._action(
            "start-battle",
            point=button.center,
            source_page=state_label(LabyrinthStoneState.TEAM),
            target_pages=(
                state_label(LabyrinthStoneState.ROOM),
                state_label(LabyrinthStoneState.STORY),
                state_label(LabyrinthStoneState.BATTLE),
            ),
            reason=(f"准备战斗页已识别地图「{_TEAM_MAP_TITLE}」，"
                    f"点击「战斗开始」（中心={button.center}）"),
        )

    def _at_story(self, screen: np.ndarray):
        skip = self._required(screen, "skip_button")
        return self._action(
            "skip-story",
            point=skip.center,
            source_page=state_label(LabyrinthStoneState.STORY),
            target_pages=(state_label(LabyrinthStoneState.ROOM),),
            reason=f"开场剧情右上角「跳过」（中心={skip.center}）",
        )

    def _at_battle(self, screen: np.ndarray):
        """迷宫里撞上了战斗：本路线不打仗（``_BATTLE_ENTRY_ACTION = None``）。

        ⚠️ 撤出的依据是**看见了的事实**（底部那条回合条 ⇒ 这是真战斗，站着打不起来、
        也走不动），不是「没看见某个东西」。所以这里可以撤 —— 但必须记原因，
        回家后 Runner 报错（退出码 1），绝不能写成「商店没有可买的强化石」。
        """
        page = state_label(LabyrinthStoneState.BATTLE)
        return self._give_up_because(screen, page, "迷宫里撞上了战斗，本路线不打战斗")

    def _at_room(self, screen: np.ndarray):
        page = state_label(self.state)
        # 商店逛完了（唯一正当的收工理由）⇒ 回家。
        if self.shop_done:
            return self._open_pause(screen, page)
        # 地图那段已经认输 ⇒ 带着真实原因回家（Runner 随后报错，不算完成）。
        if self.map_done:
            return self._give_up_because(
                screen, page, self.blocked_reason or "迷宫里走不下去了"
            )
        if self.teleported:
            # 已经传送过了 ⇒ 人在去商人房的路上：点左下 W 徽记往西赶路。
            marker = self._locate(screen, "room_marker_w")
            # ⚠️ W 徽记认不出来 = **还在走路 / 还在淡入**，不是「这一趟做不成」。
            # 翻车那次就是在这里直接放弃的 —— 现在改成**等**：抛未识别，让主循环
            # 等画面稳定再说。真的一直等不到，由页面超时兜住（响亮失败，不静默放弃）。
            if marker is None:
                raise UnrecognizedScreen(
                    f"迷宫房间[{page}]还在赶路（左下 W 徽记没出现）：等画面站稳，不放弃"
                )
            if self.walks >= MAX_WEST_WALKS:
                # 走满上限还是一间房一间房地有 W 徽记 ⇒ **真到不了**，记原因回家报错。
                return self._give_up_because(
                    screen,
                    page,
                    f"传送落地后往西走了 {MAX_WEST_WALKS} 间房还没走到流浪商人",
                )
            self.walks += 1
            return self._action(
                "walk-west",
                point=marker.center,
                source_page=page,
                in_page_evidence=(
                    "走进另一个房间：画面整体换掉（士气笑脸还在、背景与 W 徽记变了）"
                    " / 出现「流浪商人」标签"
                ),
                reason=(
                    f"传送落地房里点左下 W 徽记往西赶路"
                    f"（第 {self.walks}/{MAX_WEST_WALKS} 次，中心={marker.center}）"
                ),
            )
        # 还没传送 ⇒ 要开地图找出口。判据是**看见了才动手**，两条取或：
        #   ① 模板匹配过 0.30（走路/淡入帧实测 0.337，站定 1.000）
        #   ② 左上角那坨蓝色占比过 0.15（走路帧 0.20，站定 0.27~0.28）
        if self._content_pixels:
            best = find_best_template(
                screen, self.templates.map_button, region=MAP_BUTTON_CONTENT.rect,
                reference_size=frame_geometry.RENDER_SIZE,
            )
        else:
            best = self._best(screen, "map_button")
        ratio, centroid = map_button_blue_blob(screen, content_pixels=self._content_pixels)
        if best is not None and best.score >= MAP_BUTTON_MIN_SCORE:
            point = best.center
            how = f"模板 {best.score:.2f}"
        elif ratio >= MAP_BUTTON_BLUE_RATIO and centroid is not None:
            point = centroid
            how = f"蓝色块占比 {ratio:.2f} 重心{centroid}"
        else:
            # ⚠️ 同样只是**还没到**（走路/过场/淡入），不是做不成 ⇒ 等，不放弃。
            raise UnrecognizedScreen(
                f"迷宫房间[{page}]还没站稳（地图按钮没出现：模板"
                f"{best.score if best else 0:.2f}、蓝色 {ratio:.2f}）：等画面，不放弃"
            )
        return self._action(
            "open-map",
            point=point,
            source_page=page,
            target_pages=(state_label(LabyrinthStoneState.MAP),),
            reason=f"十字路口房间左上角开地图（{how} -> 点 {point}）",
        )

    def _at_map(self, screen: np.ndarray):
        page = state_label(LabyrinthStoneState.MAP)
        pin = self._locate(screen, "map_pin_merchant")
        correction = None
        start = MAP_PAN_START
        blocked = "未识别到通往流浪商人的出口"
        search_reason = "当前画面未识别到商人标记"
        if pin is not None:
            target = (
                pin.center[0] + MERCHANT_PIN_TO_TARGET[0],
                pin.center[1] + MERCHANT_PIN_TO_TARGET[1],
            )
            if _inside_map_canvas(target):
                if self.pin_clicks < MAX_PIN_CLICKS:
                    self.pin_clicks += 1
                    self.teleport_armed = True
                    return self._action(
                        "use-exit-pin",
                        point=target,
                        source_page=page,
                        target_pages=(state_label(LabyrinthStoneState.TELEPORT_CONFIRM),),
                        reason=(
                            f"按布局算出来的出口 pin：蓝松鼠 pin@{pin.center} "
                            f"{MERCHANT_PIN_TO_TARGET} -> 点 {target}"
                        ),
                    )
                search_reason = f"出口候选{target}已达点击次数上限"
                blocked = search_reason
            else:
                correction = _map_pan_correction(target)
                left, top, width, height = MAP_CANVAS
                start = (left + width // 2, top + height // 2)
                blocked = (
                    f"已识别商人标记{pin.center}，出口候选{target}超出地图范围"
                    f"x={left}~{left + width}, y={top}~{top + height}（基准坐标）"
                )
                search_reason = f"{blocked}；计划调整地图{correction}"
        if self.map_drags < MAX_MAP_DRAGS:
            return self._action(
                "pan-map",
                point=start,
                source_page=page,
                in_page_evidence=(
                    "调整地图后重新识别商人标记与出口候选"
                    if correction is not None else
                    "预期地图内容向右下方移动，再检查流浪商人出口是否可见"
                ),
                reason=(
                    f"{search_reason}；"
                    f"已发出地图拖动 {self.map_drags}/{MAX_MAP_DRAGS} 次"
                ),
                map_pan_delta=correction,
            )
        self.map_done = True
        self.blocked_reason = blocked
        close = self._required(screen, "map_close_button")
        return self._action(
            "close-map",
            point=close.center,
            source_page=page,
            target_pages=(state_label(LabyrinthStoneState.ROOM),),
            reason=f"地图拖动已达 {MAX_MAP_DRAGS} 次尝试上限；{self.blocked_reason}；关闭地图（关闭@{close.center}）",
        )

    def _at_teleport_confirm(self, screen: np.ndarray):
        page = state_label(LabyrinthStoneState.TELEPORT_CONFIRM)
        if self.teleport_armed:
            self.teleport_armed = False
            self.teleported = True
            button = self._required(screen, "teleport_confirm_button")
            return self._action(
                "confirm-teleport",
                point=button.center,
                source_page=page,
                target_pages=(state_label(LabyrinthStoneState.ROOM),),
                reason=f"传送确认框「确定」（消耗 3 士气，中心={button.center}）",
            )
        # 未取得传送授权时不确认传送弹窗。
        # 按取消退回地图，绝不替它确认（传送到不知道哪儿去是最贵的错）。
        self.teleport_armed = False
        cancel = self._required(screen, "teleport_cancel_button")
        return self._action(
            "cancel-teleport",
            point=cancel.center,
            source_page=page,
            target_pages=(
                state_label(LabyrinthStoneState.MAP),
                state_label(LabyrinthStoneState.ROOM),
            ),
            reason=f"无传送授权记录，按取消（中心={cancel.center}）",
        )

    def _at_unknown_dialog(self, screen: np.ndarray):
        """标题未识别的双按钮弹窗：底下是谁不知道，一律按取消。"""
        page = state_label(LabyrinthStoneState.UNKNOWN_DIALOG)
        cancel = self._required(screen, "teleport_cancel_button")
        return self._action(
            "cancel-unknown-dialog",
            point=cancel.center,
            source_page=page,
            target_pages=(
                state_label(LabyrinthStoneState.MAP),
                state_label(LabyrinthStoneState.ROOM),
                state_label(LabyrinthStoneState.MERCHANT_ROOM),
                state_label(LabyrinthStoneState.SHOP),
            ),
            reason=f"标题未识别的双按钮弹窗，选择取消（中心={cancel.center}）",
        )

    def _at_merchant_room(self, screen: np.ndarray):
        page = state_label(LabyrinthStoneState.MERCHANT_ROOM)
        if self.shop_done:
            return self._open_pause(screen, page)
        face = self._required(screen, "merchant_body")
        # 脸中心在素材第 20 行，点击仍落在身体中心（第 90 行）。
        point = (face.center[0], face.center[1] + round(70 * face.scale))
        return self._action(
            "open-shop",
            point=point,
            source_page=page,
            target_pages=(state_label(LabyrinthStoneState.SHOP),),
            reason=f"按蓝松鼠脸部定位，点身体开店（脸部中心={face.center}，点击={point}）",
        )

    @staticmethod
    def _shop_row_band(screen: np.ndarray, top: int, bottom: int, *, content_pixels: bool = False) -> np.ndarray:
        """Read a merchandise row band around a legacy match without resampling."""
        left, _, width, _ = SHOP_LIST_CONTENT_REGION
        region = (left, top, width, bottom - top)
        if content_pixels:
            roi = frame_geometry.render_roi_for_legacy_region(screen, region, clip_reference=True)
            if roi is None:
                return screen[:0, :0]
            return roi.pixels
        return crop_at_legacy_region(screen, region)

    def _shop_signature(self, screen: np.ndarray) -> tuple[tuple[int, np.ndarray], ...]:
        ref_bottom = self._REFERENCE_SIZE[1] if self._content_pixels else screen.shape[0]
        # Anchor each row to its item icon and full name, away from its quota/button.
        return tuple(
            (y, self._shop_row_band(screen, y - 70, y - 15, content_pixels=self._content_pixels).copy())
            for button in self._locate_all(screen, "buy_button")
            if 236 <= (y := button.center[1]) <= min(ref_bottom - 1, 1090)
        )

    @staticmethod
    def _shop_rows_match(observed: list[int], expected: tuple[int, ...]) -> bool:
        return len(observed) == len(expected) and all(
            abs(actual - wanted) <= SHOP_BOTTOM_ROW_TOLERANCE
            for actual, wanted in zip(sorted(observed), expected, strict=True)
        )

    @staticmethod
    def _shop_list_fingerprint(screen: np.ndarray, *, content_pixels: bool = False) -> str:
        read = raw_list_fingerprint if content_pixels else content_list_fingerprint
        return read(screen, SHOP_LIST_CONTENT_REGION)

    def _shop_scroll_moved(self, screen: np.ndarray) -> bool:
        """下滑后列表指纹变了没有：与秘密商店同一把尺子和同一个阈值。"""
        if not self._shop_fp_before_scroll:
            return False
        return (
            shop_fingerprint_distance(
                self._shop_list_fingerprint(screen, content_pixels=self._content_pixels),
                self._shop_fp_before_scroll,
            )
            >= LIST_FINGERPRINT_CHANGE_BITS
        )

    def _shop_full_page_moved(self, screen: np.ndarray) -> bool:
        """相对首屏核对整页位移：两行都要向上移动 ``SHOP_BOTTOM_OFFSET``。

        相邻的约 108 像素滚动也会出现同样的末屏按钮位置，只有整页位移才能证明页底。
        """
        offsets: list[int] = []
        distinct = False
        tolerance = SHOP_BOTTOM_ROW_TOLERANCE
        partial = SHOP_TOP_BUY_ROWS[0] - SHOP_BOTTOM_BUY_ROWS[0]
        for before_y, before in self._shop_sig_at_top:
            y = before_y - 70
            target = y - SHOP_BOTTOM_OFFSET
            if target - tolerance < 166:
                continue
            if best_match(self._shop_row_band(screen, y, y + len(before), content_pixels=self._content_pixels), before)[0] >= 0.88:
                continue
            # 同款商品可能在别行得到更高分，只在预期位移附近核对。
            region = self._shop_row_band(screen, target - tolerance, target + len(before) + tolerance, content_pixels=self._content_pixels)
            score, (_, dy) = best_match(region, before)
            if score < 0.88:
                continue
            offsets.append(SHOP_BOTTOM_OFFSET + tolerance - dy)
            mid = y - partial
            mid_region = self._shop_row_band(screen, mid - tolerance, mid + len(before) + tolerance, content_pixels=self._content_pixels)
            if best_match(mid_region, before)[0] < 0.88:
                distinct = True
        return distinct and len(offsets) >= 2 and max(offsets) - min(offsets) <= tolerance

    def _verify_receipt(self, screen: np.ndarray) -> bool:
        """同一行由可买变为售罄即成交；配额减一若读得出必须同时成立。"""
        if (
            self.pending_name is None
            or self.pending_row is None
            or self.observe_page(screen) is not LabyrinthStoneState.SHOP
        ):
            return False
        y = self.pending_row
        if read_shop_row_name(screen, y, MERCHANT_ROW, **({"content_pixels": True} if self._content_pixels else {})) != self.pending_name:
            return False
        if not self._row_sold_out(screen if self._content_pixels else yellow_mask(screen), y):
            return False
        quota = read_shop_row_quota(screen, y, MERCHANT_ROW, **({"content_pixels": True} if self._content_pixels else {}))
        if quota is not None and self.pending_quota is not None:
            remaining, limit = self.pending_quota
            if quota != (remaining - 1, limit):
                return False
        return True

    def _at_shop(self, screen: np.ndarray):
        page = state_label(LabyrinthStoneState.SHOP)
        if self.receipt_row is not None:
            # 确认框已关掉（回到商店）：核对同行配额扣减后才算这一笔买成。
            # 没核对到就继续等；买过的行已在 handled_rows 里，不会重复点。
            if not self._verify_receipt(screen):
                return None
            self.bought += 1
            self.purchase_rows.append(self.receipt_row)
            self.purchase_kinds.append(self.receipt_kind)
            self.receipt_row = None
            self.receipt_kind = None
            self.pending_row = None
            self.pending_kind = None
            self.pending_name = None
            self.pending_quota = None
            self.buy_armed = False
        if self._shop_scroll_pending and self._shop_scroll_moved(screen):
            self.shop_scroll_verified += 1
            self._shop_scroll_pending = False
            # Positions identify submitted rows only in their original viewport.
            self.handled_rows.clear()
        row = self._buyable_row(screen)
        if row is not None:
            button, live, kind, name = row
            names = {
                "friendship": {"友情点数"},
                "covenant": {"圣约书签", "誓约书签"},
                "mystic": {"神秘书签"},
            }
            if (kind == "stone" and not name.endswith("强化石")) or (
                kind != "stone" and name not in names[kind]
            ):
                raise ShopScanUnconfirmed(
                    f"迷宫商店第 {button.center[1]} 行商品名未确认：{name}"
                )
            quota = read_shop_row_quota(screen, button.center[1], MERCHANT_ROW, **({"content_pixels": True} if self._content_pixels else {}))
            self.pending_name = name
            self.pending_quota = quota
            self.buy_armed = True
            self.pending_row = button.center[1]
            self.pending_kind = kind
            return self._action(
                "buy-stone",
                point=button.center,
                source_page=page,
                target_pages=(state_label(LabyrinthStoneState.BUY_CONFIRM),),
                reason=f"「{name}」同一行余量 {quota[0] if quota else '未知'}，"
                       f"按钮白字={live}，点购买@{button.center}进入确认",
            )
        if self._shop_sig_at_top:
            button_rows = [
                button.center[1] for button in self._locate_all(screen, "buy_button")
            ]
            if self._shop_rows_match(
                button_rows, SHOP_BOTTOM_BUY_ROWS
            ) and self._shop_full_page_moved(screen):
                arrow = self._required(screen, "back_arrow")
                self.shop_done = True
                return self._action(
                    "leave-shop",
                    point=arrow.center,
                    source_page=page,
                    target_pages=(state_label(LabyrinthStoneState.MERCHANT_ROOM),),
                    reason="已核对商品行向上位移和末屏布局，当前未识别到符合购买条件的目标商品",
                )
        if self.shop_scrolls < MAX_SHOP_SCROLLS:
            self._shop_scroll_candidate = self._shop_signature(screen)
            self._shop_fp_candidate = self._shop_list_fingerprint(
                screen, content_pixels=self._content_pixels,
            )
            sold_out = self._sold_out_stone_rows(screen)
            footer = self._locate(screen, "shop_footer") or self._required(screen, "shop_title")
            return self._action(
                "scroll-shop",
                point=footer.center,
                source_page=page,
                in_page_evidence="同一商店两个商品行锚点向上移动相同距离",
                reason=f"下滑第 {self.shop_scrolls + 1}/{MAX_SHOP_SCROLLS} 次"
                       f"（已核对位移 {self.shop_scroll_verified} 次，识别售罄强化石 {len(sold_out)} 行）",
            )
        # 商店左侧的每日刷新说明从首屏就出现，不能作为列表的页底证据。
        # 未核对到商品行位移或末屏布局，保留现场。
        self.shop_scan_unproven = True
        self.blocked_reason = (
            f"迷宫商店扫描未确认：已下滑 {self.shop_scrolls} 次，"
            f"核对到 {self.shop_scroll_verified} 次商品行位移，无法确认已翻到底"
        )
        return None

    def _sold_out_stone_rows(self, screen: np.ndarray) -> list[tuple[int, int]]:
        """列出**类别与名字都判定是强化石、但已经售罄**的行（返回按钮中心）。

        只用来写日志：能让用户一眼看出「这几行我认出来了、只是卖完了」，
        而不是「我没认出来」。
        """
        categories = self._locate_all(screen, "stone_category")
        buttons = self._locate_all(screen, "buy_button")
        yellow = screen if self._content_pixels else yellow_mask(screen)
        sold: list[tuple[int, int]] = []
        for button in sorted(buttons, key=lambda match: match.center[1]):
            y = button.center[1]
            category_ok = any(
                abs(category.center[1] - (y + BUY_TO_CATEGORY_DY))
                <= BUY_ROW_PAIR_TOLERANCE
                for category in categories
            )
            if not category_ok:
                continue
            name = read_shop_row_name(screen, y, MERCHANT_ROW, **({"content_pixels": True} if self._content_pixels else {}))
            if name is None or not name.endswith("强化石"):
                continue
            if self._row_sold_out(yellow, y):
                sold.append(button.center)
        return sold

    def _at_buy_confirm(self, screen: np.ndarray):
        page = state_label(LabyrinthStoneState.BUY_CONFIRM)
        if not self.buy_armed:
            # 无购买授权记录时禁止确认购买。
            # 认不出这一行买的是什么，就**绝不替人按确定** —— 花的是真金白银。
            cancel = self._required(screen, "buy_dialog_cancel")
            return self._action(
                "cancel-buy",
                point=cancel.center,
                source_page=page,
                target_pages=(state_label(LabyrinthStoneState.SHOP),),
                reason=f"无购买授权记录，按取消（中心={cancel.center}）",
            )
        button = self._required(screen, "buy_dialog_confirm")
        if self.pending_name is None or (
            read_shop_text(screen, (950, 550, 310, 52), **({"content_pixels": True} if self._content_pixels else {})) != self.pending_name
        ):
            raise ShopScanUnconfirmed("迷宫商店购买确认未匹配本次商品，保留现场")
        return self._action(
            "confirm-buy",
            point=button.center,
            source_page=page,
            target_pages=(state_label(LabyrinthStoneState.SHOP),),
            reason=f"提交购买「{self.pending_name}」1 件，回店核对同行售罄",
        )

    def _at_pause(self, screen: np.ndarray):
        button = self._required(screen, "giveup_button")
        return self._action(
            "give-up",
            point=button.center,
            source_page=state_label(LabyrinthStoneState.PAUSE),
            target_pages=(state_label(LabyrinthStoneState.GIVEUP),),
            reason=f"暂停菜单里的「放弃战斗」（中心={button.center}）",
        )

    def _at_giveup(self, screen: np.ndarray):
        finish = self._required(screen, "giveup_dialog_finish")
        return self._action(
            "confirm-give-up",
            point=finish.center,
            source_page=state_label(LabyrinthStoneState.GIVEUP),
            target_pages=(state_label(LabyrinthStoneState.LABYRINTH_DETAIL),),
            reason=f"放弃确认框里的「结束」（中心={finish.center}）",
        )

    def _at_quick_menu(self, screen: np.ndarray):
        tavern = self._required(screen, "quick_menu_tavern")
        return self._action(
            "go-tavern",
            point=tavern.center,
            source_page=state_label(LabyrinthStoneState.QUICK_MENU),
            target_pages=(state_label(LabyrinthStoneState.LOBBY),),
            reason=f"快捷菜单底部的酒馆图标回首页（中心={tavern.center}）",
        )

    def _at_lobby(self, screen: np.ndarray):
        if not self.shop_done and not self.blocked_reason:
            self.blocked_reason = "未完成迷宫商店巡检"
        if self.blocked_reason:
            # ⚠️ 这一趟**没做成**，只是平安回家了。Runner 会拿 ``blocked_reason``
            # 报错（退出码 1），绝不写「已完成一遍」。
            self._finish(f"已返回大厅；巡检中止原因：{self.blocked_reason}")
            return None
        tally = self._purchase_tally()
        self._finish(f"已回到大厅，本轮结束{tally}")
        return None

    def purchase_breakdown(self) -> str:
        """按品类数**已对账**的购买：强化石 / 友情点数 / 书签（圣约与神秘合并）。"""

        counts: dict[str, int] = {}
        for kind in self.purchase_kinds:
            counts[kind] = counts.get(kind, 0) + 1
        parts: list[str] = []
        if counts.get("stone"):
            parts.append(f"强化石 {counts['stone']} 件")
        if counts.get("friendship"):
            parts.append(f"友情点数 {counts['friendship']} 件")
        bookmarks = counts.get("covenant", 0) + counts.get("mystic", 0)
        if bookmarks:
            parts.append(f"书签 {bookmarks} 件")
        if counts.get("unknown"):
            parts.append(f"未识别品类 {counts['unknown']} 件")
        return "、".join(parts)

    def _purchase_tally(self) -> str:
        """收尾汇报用的**账单**：各类买了几件、分别是商店里哪几行。

        迷宫商店不读报价，账单只报件数与行号；品类只报有对账回执的。
        """
        if not self.bought:
            return "（本轮确认购买 0 件）"
        rows = "、".join(f"第 {row} 行" for row in self.purchase_rows)
        bought = self.purchase_breakdown() or f"目标商品 {self.bought} 件"
        return f"，买了 {bought}（{rows}）"

    def _finish(self, reason: str) -> None:
        self.state = LabyrinthStoneState.FINISHED
        if not self.blocked_reason:
            self.completed_cycles += 1
        self.finish_reason = reason

    # ---- 开局接力（把「已经进过迷宫」这个跨帧进度拨对）----

    def mark_entered(self) -> None:
        """接力到「人已经在迷宫里」的那几页时调用：详情页的下一步才是回大厅。"""
        self.entered = True

    # ---- 主循环接口 ----

    def next_action(self, screen: np.ndarray) -> Optional[LabyrinthStoneAction]:
        page = self.observe_page(screen)
        if page is None:
            self._confirmed_page = ""
            raise UnknownPage(f"迷宫强化石画面[{state_label(self.state)}]未识别")
        self.state = page
        self._confirm_page(state_label(page))
        if page is LabyrinthStoneState.LOBBY:
            return self._at_lobby(screen)
        handler = {
            LabyrinthStoneState.BATTLE_MENU: self._at_battle_menu,
            LabyrinthStoneState.LABYRINTH_LIST: self._at_labyrinth_list,
            LabyrinthStoneState.LABYRINTH_DETAIL: self._at_labyrinth_detail,
            LabyrinthStoneState.TEAM: self._at_team,
            LabyrinthStoneState.STORY: self._at_story,
            LabyrinthStoneState.ROOM: self._at_room,
            LabyrinthStoneState.BATTLE: self._at_battle,
            LabyrinthStoneState.MAP: self._at_map,
            LabyrinthStoneState.TELEPORT_CONFIRM: self._at_teleport_confirm,
            LabyrinthStoneState.UNKNOWN_DIALOG: self._at_unknown_dialog,
            LabyrinthStoneState.MERCHANT_ROOM: self._at_merchant_room,
            LabyrinthStoneState.SHOP: self._at_shop,
            LabyrinthStoneState.BUY_CONFIRM: self._at_buy_confirm,
            LabyrinthStoneState.PAUSE: self._at_pause,
            LabyrinthStoneState.GIVEUP: self._at_giveup,
            LabyrinthStoneState.QUICK_MENU: self._at_quick_menu,
        }[page]
        return handler(screen)

    def preview(self, screen: np.ndarray):
        """稳定确认用的「试算」入口：算完把业务进度**原样还回去**。

        ``next_action`` 会推进 ``entered`` / 计数账本 / ``completed_cycles``，主循环每帧
        都先调 preview 做两帧稳定确认，不还原就会把「一次点击」记成两次。
        """
        snapshot = (
            self.state,
            self.completed_cycles,
            self.entered,
            self.teleported,
            self.shop_done,
            self.map_done,
            self.bought,
            self.map_drags,
            self.pin_clicks,
            self.walks,
            self.list_scrolls,
            self.region_scrolls,
            self.shop_scrolls,
            self.teleport_armed,
            self.finish_reason,
            self.blocked_reason,
            self._confirmed_page,
            list(self.purchase_rows),
            list(self.purchase_kinds),
            self.pending_row,
            self.pending_kind,
            self.pending_name,
            self.pending_quota,
            self.buy_armed,
            # 预览还原回执与确认位移账本，避免试算核销真实业务进度。
            self.receipt_row,
            self.receipt_kind,
            list(self.handled_rows),
            list(self.unrecognised_buyable_rows),
            self.shop_scroll_verified,
            self.shop_scan_unproven,
            self._shop_scroll_pending,
            self._shop_scroll_candidate,
            self._shop_fp_candidate,
            self._shop_fp_before_scroll,
        )
        try:
            action = self.next_action(screen)
            return action, (self.state, self.completed_cycles)
        finally:
            (
                self.state,
                self.completed_cycles,
                self.entered,
                self.teleported,
                self.shop_done,
                self.map_done,
                self.bought,
                self.map_drags,
                self.pin_clicks,
                self.walks,
                self.list_scrolls,
                self.region_scrolls,
                self.shop_scrolls,
                self.teleport_armed,
                self.finish_reason,
                self.blocked_reason,
                self._confirmed_page,
                self.purchase_rows,
                self.purchase_kinds,
                self.pending_row,
                self.pending_kind,
                self.pending_name,
                self.pending_quota,
                self.buy_armed,
                self.receipt_row,
                self.receipt_kind,
                self.handled_rows,
                self.unrecognised_buyable_rows,
                self.shop_scroll_verified,
                self.shop_scan_unproven,
                self._shop_scroll_pending,
                self._shop_scroll_candidate,
                self._shop_fp_candidate,
                self._shop_fp_before_scroll,
            ) = snapshot


class LabyrinthStoneRunner(ModeRunnerBase):
    """迷宫强化石 Runner（主循环协议见 ``ModeRunnerBase``）。"""

    _MODE_LABEL = "迷宫强化石"
    _PRESERVE_SCENE_ERRORS = (LabyrinthMapTitleUnconfirmed,)
    # 新路线准入：动作缺声明直接拒发（含空跑）。
    _REQUIRE_TRANSITION_CONTRACT = True
    _SHOP_PURCHASE_ACTIONS = frozenset({"buy-stone", "confirm-buy"})
    # 进迷宫有一段加载 + 开场剧情，180 秒的默认值不够 ⇒ 放宽到 300。
    _ABSOLUTE_TIMEOUT_SECONDS = 300
    _TIMEOUT_SECONDS = {
        LabyrinthStoneState.BATTLE_MENU: 60,
        LabyrinthStoneState.LABYRINTH_LIST: 60,
        LabyrinthStoneState.LABYRINTH_DETAIL: 60,
        LabyrinthStoneState.TEAM: 60,
        LabyrinthStoneState.STORY: 60,
        LabyrinthStoneState.ROOM: 60,
        LabyrinthStoneState.MAP: 60,
        LabyrinthStoneState.TELEPORT_CONFIRM: 45,
        LabyrinthStoneState.UNKNOWN_DIALOG: 45,
        LabyrinthStoneState.MERCHANT_ROOM: 60,
        # 商店要逐行买（每行一次二次确认），比别的页面给得宽。
        LabyrinthStoneState.SHOP: 120,
        LabyrinthStoneState.BUY_CONFIRM: 45,
        LabyrinthStoneState.BATTLE: 60,
        LabyrinthStoneState.PAUSE: 45,
        LabyrinthStoneState.GIVEUP: 45,
        LabyrinthStoneState.QUICK_MENU: 45,
        LabyrinthStoneState.LOBBY: 45,
        LabyrinthStoneState.FINISHED: 45,
    }
    # 这条路线不打架：只是「进了迷宫」，没有已承诺战斗可移交。
    _BATTLE_ENTRY_ACTION = None
    _SETTLED_BATTLE_STATE = None
    # 商人房入场遮罩可能吞掉开店点击，按普通转场补点；购买沿用同一规则。
    _ORDINARY_TRANSITION_ACTIONS = frozenset({"open-shop", "buy-stone", "confirm-buy"})
    # 双击、拖图、滚动和寻路有自己的输入节奏，不当成普通单击。
    _SHORT_RETRY_ACTIONS = frozenset({
        "select-region-1", "pan-map", "scroll-shop", "walk-west",
        "scroll-labyrinth-list", "scroll-regions",
    })
    _SHORT_RETRY_SECONDS = 8.0

    def __init__(
        self,
        machine: LabyrinthStoneStateMachine,
        runtime: Runtime,
        *,
        sleep: Callable[[float], None] = default_sleep,
        poll_seconds: float = 1.0,
        recovery_gate: RecoveryGate | None = None,
        buy_friendship: bool = True,
    ) -> None:
        super().__init__(
            machine,
            runtime,
            sleep=sleep,
            poll_seconds=poll_seconds,
            recovery_gate=recovery_gate,
        )
        machine.buy_friendship = buy_friendship

    def run(self, max_cycles: Optional[int] = None) -> int:
        """已提交购买却没核对到同行配额扣减时，按「待确认」收尾。

        补点与超时仍走基类主循环；这里只把结论从普通失败改成对账现场：
        正式入口遇到 ``PurchaseReceiptUnclear`` 不回大厅、标待确认，
        否则钱可能已经花了，用户却只看到一条普通超时。
        """
        try:
            return super().run(max_cycles)
        except (ManualStop, PurchaseReceiptUnclear, ResourceExhausted):
            raise
        except RuntimeError as error:
            if self.machine.receipt_row is None:
                raise
            raise PurchaseReceiptUnclear(
                f"迷宫商店第 {self.machine.receipt_row} 行的购买已提交，"
                f"未核对到同行配额扣减；请对账实际扣费。{error}"
            ) from error

    def _state_label(self, state: LabyrinthStoneState) -> str:
        return state_label(state)

    def _action_retry_seconds(self, action_name: str) -> float:
        if action_name in self._SHORT_RETRY_ACTIONS:
            return self._SHORT_RETRY_SECONDS
        return super()._action_retry_seconds(action_name)

    def _stable_action_signature(self, preview_action, outcome) -> str:
        # 越界调整必须连续两帧确认同一方向；未命中搜索与越界调整不能互相累计。
        if preview_action is not None and preview_action.name == "pan-map":
            delta = preview_action.map_pan_delta
            if delta is not None:
                direction = tuple((v > 0) - (v < 0) for v in delta)
                return f"pan-map:adjust:{direction}"
        return super()._stable_action_signature(preview_action, outcome)

    def _gesture_kwargs(self) -> dict[str, bool]:
        return {"content_pixels": True} if self.machine._content_pixels else {}

    def _gesture_point(self, point: tuple[int, int]) -> tuple[int, int]:
        return self.machine._capture_point("gesture", point)

    def _perform_action(self, action: LabyrinthStoneAction) -> None:
        """滚动、地图拖动只发手势；select-region-1 按双击发。"""
        options = self._gesture_kwargs()
        if action.name == "pan-map":
            if self.machine.map_drags >= MAX_MAP_DRAGS:
                raise RuntimeError("地图拖动已达尝试上限")
            start = self._gesture_point(MAP_PAN_START)
            end = self._gesture_point(MAP_PAN_END)
            if action.map_pan_delta is not None:
                start = action.point
                dx, dy = action.map_pan_delta
                end = (start[0] + dx, start[1] + dy)
            self.runtime.swipe(
                start,
                end,
                MAP_PAN_DURATION_MS,
                "labyrinth-map-pan",
                **options,
            )
            if not self.runtime.dry_run:
                self.machine.map_drags += 1
                self.runtime.log(
                    f"模式={self._MODE_LABEL} 地图拖动=输入调用返回 "
                    f"次数={self.machine.map_drags}/{MAX_MAP_DRAGS} 地图位移=未核验"
                )
            return
        if action.name == "scroll-shop":
            self.runtime.swipe(
                self._gesture_point(SHOP_SCROLL_START),
                self._gesture_point(SHOP_SCROLL_END),
                SHOP_SCROLL_DURATION_MS,
                "labyrinth-shop-scroll",
                **options,
            )
            return
        if action.name == "scroll-labyrinth-list":
            # 第一次手指下拖，随后反向拖动，次数仅在执行后推进。
            start = self._gesture_point(LIST_SCROLL_START)
            end = self._gesture_point(LIST_SCROLL_END)
            if self.machine.list_scrolls:
                start, end = end, start
            self.runtime.swipe(
                start,
                end,
                LIST_SCROLL_DURATION_MS,
                "labyrinth-list-scroll",
                **options,
            )
            return
        if action.name == "scroll-regions":
            # 手指向下拖 = 区域列表回顶部；拖的过程中固定选中槽逐行套过去。
            self.runtime.swipe(
                self._gesture_point(REGION_SCROLL_START),
                self._gesture_point(REGION_SCROLL_END),
                REGION_SCROLL_DURATION_MS,
                "labyrinth-region-scroll",
                **options,
            )
            return
        if action.name == "select-region-1":
            self.runtime.click(action.point, action.name, **coordinate_kwargs(action))
            self.sleep(_REGION_DOUBLE_TAP_GAP_SECONDS)
            self.runtime.click(action.point, f"{action.name}_2", **coordinate_kwargs(action))
            return
        super()._perform_action(action)

    def _after_action_click(self, action: LabyrinthStoneAction) -> None:
        """记录已执行的购买提交与列表滑动。"""
        if action.name == "confirm-buy":
            row_y, kind = self.machine.pending_row, self.machine.pending_kind
            assert row_y is not None and kind is not None
            # 提交后不在点击钩子里等回执：确认框还挂着就由主循环按公共口径补点，
            # 关了回到商店再核对同行配额扣减（见 ``_at_shop``）。
            # ⚠️ ``pending_row`` / ``pending_kind`` 必须留到回执核对成立：
            # 补点会再次进到这里，清掉就拿不到「这一笔买的是哪一行」。
            self.machine.receipt_row = row_y
            self.machine.receipt_kind = kind
            if row_y not in self.machine.handled_rows:
                self.machine.handled_rows.append(row_y)
        if action.name == "scroll-shop":
            if self.machine.shop_scrolls == 0 and self.machine._shop_rows_match(
                [y for y, _ in self.machine._shop_scroll_candidate], SHOP_TOP_BUY_ROWS,
            ):
                self.machine._shop_sig_at_top = self.machine._shop_scroll_candidate
            self.machine.shop_scrolls += 1
            self.machine._shop_scroll_pending = True
            self.machine._shop_fp_before_scroll = self.machine._shop_fp_candidate
        if action.name == "scroll-labyrinth-list":
            self.machine.list_scrolls += 1
        if action.name == "scroll-regions":
            self.machine.region_scrolls += 1

    def _check_cycle_completed(
        self, cycles_before: int, max_cycles: Optional[int]
    ) -> bool:
        """区分已返回大厅和巡检完成；未确认的购买仍按交易分支处理。"""
        if self.machine.shop_scan_unproven:
            last_frame = getattr(self.runtime, "last_frame", None)
            screen = last_frame() if callable(last_frame) else None
            reason = self.machine.blocked_reason
            try:
                if screen is not None and self.runtime.diagnostic_dir is not None:
                    self.runtime.save_diagnostic("shop_scan_unconfirmed", screen)
                self.runtime.log(f"模式={self._MODE_LABEL} 停止={reason}")
            except (OSError, RuntimeError) as diagnostic_error:
                raise ShopScanUnconfirmed(f"{reason}；诊断保存失败：{diagnostic_error}") from diagnostic_error
            raise ShopScanUnconfirmed(reason)
        blocked = getattr(self.machine, "blocked_reason", "")
        # ⚠️ 必须等**人真的到家了**才报错：记下原因的那一刻人还在迷宫里，
        # 那时候报错等于把人丢在迷宫里不管（``_close_out`` 也不会跑）。
        if blocked and self.machine.state is LabyrinthStoneState.FINISHED:
            self.runtime.log(
                f"模式={self._MODE_LABEL} 停止={blocked} "
                f"返回大厅=已确认 已购入={self.machine.bought} 件"
            )
            purchase = (
                f"已确认购入目标商品 {self.machine.bought} 件"
                if self.machine.bought else "未购入目标商品"
            )
            raise RuntimeError(f"{blocked}；{purchase}，已返回大厅")
        return super()._check_cycle_completed(cycles_before, max_cycles)

    def route_note(self) -> str:
        """每日结算仅汇总有回执的商品，行号保留在过程账单。"""

        if self.runtime.dry_run:
            return ""
        if not self.machine.bought:
            note = "" if self.machine.blocked_reason else "本轮未购入目标商品"
        else:
            breakdown = getattr(self.machine, "purchase_breakdown", lambda: "")()
            kinds = getattr(self.machine, "purchase_kinds", ())
            if breakdown and len(kinds) == self.machine.bought:
                note = f"购入{breakdown}"
            else:
                # 分项账本不可用时只报告已确认总件数。
                note = f"购入目标商品 {self.machine.bought} 件（强化石 / 友情点数 / 书签）"
        missed = getattr(self.machine, "unrecognised_buyable_rows", ())
        if missed:
            where = "、".join(f"y={y}" for y in missed[:3])
            missed_note = f"另有 {len(missed)} 行可买按钮没认出商品类别（{where}），未购买"
            note = f"{note}；{missed_note}" if note else missed_note
        return note

    def _log_cycle_completed(self) -> None:
        reason = getattr(self.machine, "finish_reason", "")
        self.runtime.log(
            f"模式={self._MODE_LABEL} 状态=完成一遍 "
            f"cycles={self.machine.completed_cycles} 结论={reason or '已走完出口'}"
        )


# ---- 开局接力 ----
# 契约与卡点见 docs/TRANSITION_CONTRACTS.md「接力契约」那一节。





def detect_resume_point(
    machine: "LabyrinthStoneStateMachine",
    screen: np.ndarray,
) -> Optional[ResumePoint]:
    """迷宫强化石开局接力：认出人停在哪一页就就地接管。

    **判据与运行期同源** —— 直接调状态机自己的 ``observe_page``，不另定阈值、不加新锚点。

    ⚠️ 停在**已经进过迷宫**的那几页（房间 / 地图 / 传送框 / 商人房 / 商店 /
    战斗 / 暂停 / 放弃确认）时，必须调 ``mark_entered()``：否则回到迷宫详情页
    会被当成「还没进场」，又点一次「选择队伍」把人送进迷宫 —— 与接力「就地接着做」的本意相反。

    ⚠️ 停在**右上角快捷菜单**上返回 None：那是所有路线共用的全局覆盖页，
    无法单凭该页面确认迷宫接力身份。

    ⚠️ 停在大厅上返回 None：那一页是本路线的**终点**也是所有路线的起点，
    认不出才对（否则每次开跑都会跳过导航）。

    ⚠️ 停在**购买确认框**上也返回 None（理由见 ``_RESUMABLE_STATES``）：认不出这一行
    买的是什么，就不能替人按那个「确定」。代价只是回大厅重走一遍。
    """
    page = machine.observe_page(screen)
    if page is None or page not in _RESUMABLE_STATES:
        return None
    if page in _AFTER_ENTRY_STATES:
        machine.mark_entered()
    return ResumePoint(page=state_label(page))
