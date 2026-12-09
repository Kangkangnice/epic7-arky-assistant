"""月光剧场视觉证据：模板、区域、阈值与页面组合。
业务与门票授权见 moonlight_theater.py 及对应维护手册。

F/Free 仅表明免费状态，不是进入剧场或观览的唯一条件；已有券可用，
500,000金币购票只取消。两种覆盖层依标题区分，确认按钮只定位。
已完成分集可能免费重看，须核对选中行完成证据；奖励橙点与下载按钮分开判。
剧情箭头会闪烁；常驻HUD与暗场字幕补足页面证据，战斗联合布局及HUD判定。
CLEAR 共享支线白掩膜模板（阈0.80），不复用支线继续箭头的落点。
共享456帧标定：正0.9398~1.0000、反最高0.3036；本路线正0.9806、其他12帧最高0.2195。
字幕与CLEAR使用(760,1000)，分集页为空白；(960,1000)落入进行观览按钮，不可复用。
观看按钮白掩膜正例最低0.913，三类覆盖层0；raw覆盖层0.974~1.000。
剧情箭头紧裁27×19，正例最低0.9005、其他0.9239/1.0000/0.9958，
本路线反例最高0.5871、全黑0（阈0.80）；含背景44×36在淡入帧仅0.7022。
同帧形状掩膜0.9773、0.85尺度0.7549；跨主线/支线同箭头可达0.99，不独立证明路线。
返回箭头紧裁47×57（中心56,100）；白掩膜排除覆盖层，标定随 MATCH_MODES。
奖励关闭共享 sanctuary/popup_close.png（0.9829），导航复用支线入口。
海报变化比较中间卡片局部，而非整帧相等，见 THEATER_POSTER_REGION。
不同背景、血量和队伍的覆盖不由有限夹具推定；缺口见现行 TODO。
"""

from dataclasses import dataclass
from pathlib import Path

from auto_game_unified.core.matcher import MATCH_MODE_RAW, MATCH_MODE_WHITE_MASK
from auto_game_unified.core.visual_evidence import VisualKind

from .common import AtomEvidence, EvidenceProfile, PageEvidence

REFERENCE_SIZE = (1982, 1132)

DEFAULT_THRESHOLD = 0.80

# 名称 -> (搜索区域 x,y,w,h)。模板本体在 ``templates/moonlight_theater/<名称>.png``，
# 两个 ``../`` 开头的是**复用别的路线的图**，不复制副本。
REGIONS: dict[str, tuple[int, int, int, int]] = {
    # 支线故事页右侧「月光剧场」入口卡片的角色插画。
    "entry_card": (1520, 430, 470, 140),
    # 同一张卡片左上角的绿色 F 角标（32x32 八角星）。
    "entry_free": (1520, 400, 140, 100),
    # 剧场选择页：当前（中间）海报左上角的 Free 全称角标。
    # ⚠️ 位置**固定**（实测两张帧都是 (701,178)-(789,266)）——角标跟着「中间那一格」走，
    # 不跟着具体海报走，所以固定区域就够。侧边海报另有自己的小号角标，本路线不看。
    "free_badge": (680, 160, 130, 130),
    # 入场按钮紧裁85×60白字及纯绿底，排除变化背景；中心(1712,1018)。
    "enter_button": (1600, 890, 382, 242),
    # 返回箭头仅裁本体47×57，中心即点击点。
    "back_button": (0, 20, 180, 110),
    # 分集页右下「进行观览」按钮。
    # ⚠️ 只截**那四个白字**，不截整颗按钮：按钮左半边有两种形态（「刚入场」是
    # 胶片图标、「有门票」是金色票根 + ``1/0``），整颗截会让模板只在其中一种命中。
    "watch_button": (1080, 1010, 360, 90),
    # 分集页「领取观览奖励」下载按钮左上角的**橙点**。只有这一幕能领时才亮。
    "reward_dot": (1240, 850, 200, 160),
    # 观览指南弹窗标题。
    "guide_title": (820, 320, 360, 110),
    # 观览指南弹窗「确认」按钮。
    "guide_confirm": (930, 730, 400, 120),
    # 购买剧场门票弹窗标题（安全判据）。
    "purchase_title": (650, 185, 700, 120),
    # 购买门票弹窗「取消」按钮。
    "purchase_cancel": (500, 875, 420, 120),
    # ⚠️ 与上面那个**不是同一个弹窗**：「使用剧场门票」消耗的是**已持有的券**
    # （实测文案：距离免费观览还剩6天。确定要使用1张剧场门票来立即观看吗? 持有:1）。
    # 身份靠**标题**判，按钮只当锚点 —— 两个弹窗的按钮长得像，拿按钮判会串。
    "use_ticket_title": (770, 185, 380, 140),
    # 该弹窗的「确认」（蓝）与「取消」（金边）；实测命中在 (1108,839) / (788,848)。
    "ticket_confirm": (940, 770, 340, 140),
    "ticket_cancel": (620, 780, 340, 130),
    # 剧情页底部续行箭头 ▼（剧情页**唯一**的正向锚点）。
    # ⚠️ 区域给得比箭头本体（27×19）宽很多是**故意的**：▼ 会上下浮动，搜索区要够大。
    # ⚠️ 但**模板本身只留箭头**（见本文件第 7 条）—— 模板里含背景 = 换个底图就失效。
    "story_continue": (900, 1060, 140, 72),
    # 剧情页的**常驻**锚点：右上角那排图标里的「记录」（书卷+时钟）。
    # ▼ 会闪、会消失（打字中 / 黑屏 / 闪烁相位），这一颗不会 —— 理由与实测见
    # ``STORY_HUD_REGION`` 上面那段。
    "story_hud": (1500, 40, 440, 140),
    # 本路线补充战斗HUD三锚点；血量及头像含变化内容，需多队伍实帧验证。
    "battle_hp_bar": (388, 1052, 164, 60),
    "battle_avatar_axis": (0, 288, 86, 148),
    "battle_round_buttons": (1798, 904, 118, 118),
    # 复用的两张：区域沿用各自路线的实测值。
    "battle_clear": (400, 200, 1000, 500),
    "reward_popup_close": (840, 800, 300, 70),
}

# ``../xxx/yyy.png`` = 复用别的路线目录里的图，本路线不存副本。
_TEMPLATE_PATHS = {
    "entry_card": "entry_card.png",
    "entry_free": "entry_free.png",
    "free_badge": "free_badge.png",
    "enter_button": "enter_button.png",
    "back_button": "back_button.png",
    "watch_button": "watch_button.png",
    "reward_dot": "reward_dot.png",
    "guide_title": "guide_title.png",
    "guide_confirm": "guide_confirm.png",
    "purchase_title": "purchase_title.png",
    "purchase_cancel": "purchase_cancel.png",
    # 与上面那条**名字像、语义相反**：那条是「花金币买」，这条是「花已持有的券」。
    "use_ticket_title": "use_ticket_title.png",
    "ticket_confirm": "ticket_confirm.png",
    "ticket_cancel": "ticket_cancel.png",
    "story_continue": "story_continue.png",
    "story_hud": "story_hud.png",
    "battle_hp_bar": "battle_hp_bar.png",
    "battle_avatar_axis": "battle_avatar_axis.png",
    "battle_round_buttons": "battle_round_buttons.png",
    "battle_clear": "../side_story/battle_clear.png",
    "reward_popup_close": "../sanctuary/popup_close.png",
}

THRESHOLDS = {
    key: DEFAULT_THRESHOLD for key in REGIONS
}

# 「使用剧场门票」那三枚**不另定阈值**，但它们的分离度靠的是**搜索区域窄**，
# 不是靠阈值 —— 实测（14 张夹具，按上面 ``REGIONS`` 的区域内取值）：
#
# ============================  ========  ==========================================
# 锚点                           真阳性     区域内天花板
# ============================  ========  ==========================================
# ``use_ticket_title``          1.0000    0.2791（reward_popup）
# ``ticket_confirm``            1.0000    0.1967（guide）
# ``ticket_cancel``             1.0000    0.2080（reward_popup）
# ============================  ========  ==========================================
#
# ⚠️⚠️ **别为了「保险」把 ``ticket_confirm`` 的区域放宽**：观览指南弹窗的「确认」
# 是同一个蓝色控件、只是高了约 48px，全图搜索时能拿 **0.7892** —— 放宽一行就可能
# 贴着阈值过，而它就在「确认」位置上，点下去等于替用户确认了点什么。
# 而且它只是**点击锚点**（身份由 ``use_ticket_title`` 判），所以宁可定位不到
# （走取消兜底）也不能放宽。

# 观看按钮、CLEAR、返回箭头用白掩膜排除覆盖层。
# 返回标定（ROI0,20,180,110，阈0.80）：分集0.9198~1.0000，
# 剧场选择/支线0.9198~0.9283；四类弹窗0（raw0.9738~0.9759），战斗/剧情/CLEAR 0~0.2743。
MATCH_MODES = {
    "watch_button": MATCH_MODE_WHITE_MASK,
    "battle_clear": MATCH_MODE_WHITE_MASK,
    "back_button": MATCH_MODE_WHITE_MASK,
}

# OCR 单读「进行观览」字样，避开左侧票根和右侧集数。关闭覆盖图时，
# 分集页还必须看见未被弹窗压暗的返回箭头，才接受这个候选。
WATCH_TEXT_REGION = (1130, 1010, 250, 90)

# 共享战斗布局可能漏识别本路线彩色行动头像（白占比0.037）；三HUD候选补充。
# battle夹具三项均1.0000，其余13帧单项最高0.4700（CLEAR回合按钮）。
# 投票与剧情排除由 observe_page 实施；变化血量及头像仍需更多样本。
BATTLE_ANCHORS = ("battle_hp_bar", "battle_avatar_axis", "battle_round_buttons")
#: 三枚里至少命中几枚才算战斗。取 2 而不是 1：单枚的容错靠「任何一枚都能骗过」换来的，
#: 而 2/3 在 14 张夹具上**误报 0 次**、真阳 3/3（数据见上表）。
BATTLE_ANCHOR_VOTES = 2

# 角标脉动，模板未命中时局部橙色像素补充。
# 44×44区域可领262、其余13帧0；放大至200×160会混入战斗241、分集138。
# 色相、饱和、亮度门槛与运行测量一致，勿扩大区域。
REWARD_DOT_PIXEL_REGION = (1270, 882, 44, 44)
#: 阈值取 60：真阳 262、天花板 0，留 4 倍余量（橙点闪到最小时也还有 200 上下）。
REWARD_DOT_MIN_ORANGE_PIXELS = 60

# 选中框内绿勾/绿字独立确认完成，避免免费重看已完成分集。
# 16实机帧：8完成838~865绿像素，8可观览/冷却0；4夹具0~11。
# 门槛200；ROI避开进行观览按钮。选中框淡金RGB(238,235,204)，H≈28/S≈33/V≈240。
EPISODE_PANEL_REGION = (1340, 140, 380, 985)
#: 一行里有多少个「淡金」像素才算一条框线。实测框线横跨 ~150px，给 80 留余量。
EPISODE_FRAME_LINE_MIN_PIXELS = 80
#: 只找到一条边（框贴着画面底部、下边框被裁掉）时，按这个高度补出框底。
EPISODE_FRAME_HEIGHT = 110
#: 框内绿色像素到这个数就算「已完成」。
EPISODE_DONE_MIN_GREEN_PIXELS = 200

# ⚠️ 判定顺序**就是这个元组的顺序**，三处硬约束：
# 1. ``purchase`` / ``use_ticket`` 必须最前 —— 它们盖在分集页上，而底页元素仍然可见；
#    晚判一步就会去点「进行观览」，那是会真花钱/真花券的。
# 2. ``guide`` 也必须排在 ``episode`` 之前（同一个理由，它同样盖在分集页上）。
# 3. ``story`` 排在 ``clear`` 之前：CLEAR 出现前的那一帧里 ▼ 还在，
#    先判 story 只是多点一次字幕，无害；反过来会漏掉剧情推进。
_PAGES = (
    PageEvidence("moonlight.purchase", required=("purchase_title",)),
    # 使用已有券与金币购票语义相反，须独立确认标题。
    PageEvidence("moonlight.use_ticket", required=("use_ticket_title",)),
    PageEvidence("moonlight.guide", required=("guide_title",)),
    PageEvidence("moonlight.reward", required=("reward_popup_close",)),
    PageEvidence("moonlight.story", required=("story_continue",)),
    PageEvidence("moonlight.clear", required=("battle_clear",)),
    PageEvidence("moonlight.episode", required=("watch_button",)),
    PageEvidence("moonlight.list", required=("enter_button",)),
    PageEvidence("moonlight.entry", required=("entry_card",)),
)

# 剧情页字幕点击点，**也是 CLEAR 过场的推进点**（`_at_clear` 复用它）。
#
# ⚠️ 实测：``(960,1000)`` 也落在分集页的「进行观览」按钮上（误触过一次，弹出了
# 购买门票）。``(760,1000)`` 在分集页是空白区、在剧情页仍在字幕框内 ⇒ 用它。
# 正因为 CLEAR 之后落到的不是剧情页就是分集页，这个点才敢给两处共用 ——
# 换点之前先确认它在**这三张页面**上都不落按钮。
STORY_CLICK_POINT = (760, 1000)

# 「点了字幕之后画面到底动没动」的指纹里**要挖掉**的那一块 —— 就是 ▼ 自己。
#
# ▼ 是闪的（闪烁动画），把它算进指纹 ⇒ 「每帧都在变」恒成立 ⇒ 「点了几次都没反应」
# 永远发现不了，主循环那本「同名动作重复 4 次就判死」的账也永远记不上。
# 反过来字幕框**必须**算进去：同一张背景连着说十句台词时，只有字幕在变，
# 而那就是真的在推进。
STORY_ARROW_EXCLUDE = (900, 1060, 140, 72)  # 与 REGIONS["story_continue"] 同框

# 暗场剧情联合暗像素及字幕白字；暗占比/字幕白占比标定：
# 剧情99.4%/1.33%，指南94.3%/0.13%，使用券95.1%/0.52%，购票86.0%/0.91%，
# 奖励91.7%/0.01%，分集46.8%/7.12%，列表49.2%/1.11%，CLEAR37.3%/0%。
# 明确覆盖层与CLEAR证据优先；暗场只作相应分派的兜底。
# 常驻剧情HUD记录图标：正0.9979/0.9859/0.9908、反最高0.6343（阈0.80）。
# 页面身份不等于字幕已推进。
STORY_HUD_REGION = (1500, 40, 440, 140)
STORY_HUD_THRESHOLD = 0.80
STORY_DARK_FRAME_MIN_DARK_RATIO = 0.90
STORY_DARK_FRAME_SUBTITLE_REGION = (300, 820, 1400, 240)  # x, y, 宽, 高
STORY_DARK_FRAME_MIN_SUBTITLE_WHITE = 0.010

# 游戏记忆上次海报；先左归位再右扫描。左落点按布局对称推导，缺独立实机复验；
# 依局部变化及有界归位保护，不宣称七剧场全覆盖。
THEATER_NEXT_POINT = (1450, 550)
THEATER_PREV_POINT = (532, 550)

# 归位阶段最多点几次左边。兜底用：海报总数是 7 张（底部 7 个圆点），留一点余量。
# 加这道上界是为了防「点左边有效但中间海报区域判不出变化」时无限往左点下去。
MAX_SWEEP_LEFT_STEPS = 10

# 当前（中间那张）海报的画面区域 —— 用来回答「点了右边之后，选中的剧场换了没有」。
#
# ⚠️ 为什么不能拿整帧逐字节判等（``screens_are_identical``）来判「右边没了」：
# 那条判据问的是「有没有一个像素变过」，而**只要版面还在动就不成立**。
# 实机帧实测（``runtime_logs/_moon_frames/``）：
#
#   ==================================  ====================
#   对比                                 海报区域的画面差
#   ==================================  ====================
#   同一剧场、两次点开（13_idx2→15_idx2）  **0.000**（逐字节相同）
#   换到下一张（15_idx6→15_idx7）          63.997
#   换到下一张（15_idx5→15_idx6）          87.316
#   换到下一张（14_idx1→15_idx2）         100.029
#   换到下一张（15_idx3→15_idx4）          75.661
#   ==================================  ====================
#
# ⇒ 用「海报区域的 ``meaningful_change``（阈值 2.0）」判：换没换，间隔 0.0 ↔ 64+，
# 中间隔着两个数量级。（阈值 2.0 是 ``core.supervisor.meaningful_change`` 自带的口径，
# 那里测过待机页的画面差只有 0.095~0.862。）
THEATER_POSTER_REGION = (700, 170, 520, 690)

# 分集页「领取观览奖励」下载按钮的中心（实测点这里弹出「获得奖励」）。
# 判据用的是它左上角的橙点 ``reward_dot``，按钮本身在「可领 / 已领」下长得一样，
# 不能当判据；这个常量只负责「按哪儿」。
REWARD_BUTTON_POINT = (1307, 932)


@dataclass(frozen=True)
class FreeProbe:
    """剧场选择页上「当前剧场还有没有免费额度」的实测结果。"""

    badge: object
    has_free: bool


# 指南标题 PC 原样0.6866（阈0.80），用同区文字佐证；
# 购买/使用券标题已有各自文字路径，不重复登记。
TITLE_LITERALS: dict[str, str] = {
    "guide_title": "观览指南",
}


_VISUAL_KINDS = {
    "entry_card": VisualKind.ICON,
    "entry_free": VisualKind.COMPOSITE,
    "free_badge": VisualKind.COMPOSITE,
    "enter_button": VisualKind.TEXT,
    "back_button": VisualKind.WHITE_GLYPH,
    "watch_button": VisualKind.TEXT,
    "reward_dot": VisualKind.STATE,
    "guide_title": VisualKind.TEXT,
    "guide_confirm": VisualKind.TEXT,
    "purchase_title": VisualKind.TEXT,
    "purchase_cancel": VisualKind.TEXT,
    "use_ticket_title": VisualKind.TEXT,
    "ticket_confirm": VisualKind.TEXT,
    "ticket_cancel": VisualKind.TEXT,
    "story_continue": VisualKind.ICON,
    "story_hud": VisualKind.ICON,
    "battle_hp_bar": VisualKind.COMPOSITE,
    "battle_avatar_axis": VisualKind.COMPOSITE,
    "battle_round_buttons": VisualKind.COMPOSITE,
    "battle_clear": VisualKind.WHITE_GLYPH,
    "reward_popup_close": VisualKind.TEXT,
}

# PC 文字类锚点允许公共低通及近原生尺度补救，独立弹窗标题与按钮保留语义。
_TEXT_FALLBACK_ATOMS = frozenset({
    "enter_button",
    "watch_button",
    "guide_title",
    "guide_confirm",
    "purchase_title",
    "purchase_cancel",
    "use_ticket_title",
    "ticket_confirm",
    "ticket_cancel",
    "reward_popup_close",
})


def build_moonlight_evidence(template_dir: Path) -> EvidenceProfile:
    atoms = {
        key: AtomEvidence(
            key=key,
            template_path=relative_path,
            region=REGIONS[key],
            threshold=THRESHOLDS[key],
            reference_size=REFERENCE_SIZE,
            visual_kind=_VISUAL_KINDS[key],
            match_mode=MATCH_MODES.get(key, MATCH_MODE_RAW),
            text_fallback=key in _TEXT_FALLBACK_ATOMS,
            title_literal=TITLE_LITERALS.get(key, ""),
        )
        for key, relative_path in _TEMPLATE_PATHS.items()
    }
    return EvidenceProfile(
        atoms=atoms,
        pages=_PAGES,
        config_path=str(Path(__file__).resolve()),
        template_root=template_dir,
    )
