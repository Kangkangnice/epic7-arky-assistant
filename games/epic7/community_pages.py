"""社区 H5 的竖屏页面证据，使用 1080×1920 独立画布。

兑换是叠层结构：商品详情 → 订单确认 → 兑换成功弹窗（x260..820, y731..997）。
下层可能仍可见；整体压暗不保证模板分下降（×0.45 的实测分为 0.9987）。
立即兑换按钮在盖层上仍达 0.9587，确认兑换按钮在成功弹窗下仍达 1.0000。
订单确认与成功弹窗选同一 ROI 的不同内容，来源帧 1.0000、交叉 0.23~0.41。

feed_home 与 item_detail 是栈根兜底，不以共享按钮单独确认页面。
先识别上层，再由 resolve_stack_root 检查栈根证据及盖层是否缺失。
判据标定样本为 105 张竖屏帧（42 类唯一页面）；九个锚点零可疑命中。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional, Union

import numpy as np

from auto_game_unified.core.matcher import best_match, load_template
from auto_game_unified.core.portrait import PORTRAIT_CANVAS
from auto_game_unified.games.epic7.community_numbers import PORTRAIT_SIZE

# 门槛与项目其它锚点同口径。9 个锚点实测在来源帧上都是 1.0000、对手 ≤0.41，
# 0.82 处在很宽的空档里。
THRESHOLD = 0.82

PAGES_DIRNAME = "pages"

# 日志用中文画面名。
PAGE_LABELS = {
    "feed_home": "社区首页（帖子列表）",
    "exchange_center": "兑换中心",
    "exchange_empty": "兑换中心（空列表，要重试）",
    "tasks_page": "我的任务",
    "item_detail": "商品详情",
    "order_confirm": "订单确认",
    "redeem_done": "兑换成功",
    "share_sheet": "分享面板",
    "post_detail": "帖子详情",
    "network_error": "网络连接异常（H5 已死）",
    "image_viewer": "图片查看器（帖子里的图片被放大到全屏）",
    "signin_done": "签到成功弹窗",
    "task_todo": "任务行·去完成",
    "task_done": "任务行·已完成",
    "unknown": "认不出的画面",
}


@dataclass(frozen=True)
class PageAnchor:
    """页面锚点及其局部搜索区域，坐标为竖屏标准画布。
    pad 为位移容差；三类锚点 1~2 px 漂移曾产生 0.5659、0.5123、0.6156，
    4 px 容差下正例 0.9981~1.0000，首页/回执反例最高 0.2141/0.1192。
    """

    name: str
    region: tuple[int, int, int, int]
    note: str
    pad: int = 0


@dataclass(frozen=True)
class TaskRow:
    """「我的任务」页里的一行任务。

    ``title_template`` 是这一行**标题文字**的模板名（「浏览帖子 / 分享帖子」）。
    行位置先由标题模板现找，再在标题右侧找按钮——行距、整块清单的上下位置都不写死。
    """

    key: str
    label: str
    title_template: str


@dataclass(frozen=True)
class TaskRowState:
    """一行任务的读数。``state`` 取 ``"todo"`` / ``"done"`` / ``"unknown"``。

    ⚠️ ``"unknown"`` 是**必须存在**的第三态：两个按钮都没过阈时**不许猜**是哪一种 ——
    猜错会让路线「以为做完了」而漏掉任务，或者「以为没做」而反复点同一个按钮。

    ``point`` 是这一行按钮的**实际中心点**（todo/done 都有；unknown 为 ``None``）。
    点击必须用它，不许回落到写死的坐标。
    """

    key: str
    label: str
    state: str
    confidence: float
    point: Optional[tuple[int, int]] = None

    @property
    def is_todo(self) -> bool:
        return self.state == "todo"

    @property
    def is_done(self) -> bool:
        return self.state == "done"

    def describe(self) -> str:
        text = {"todo": "未完成", "done": "已完成", "unknown": "认不出"}[self.state]
        return f"{self.label}={text}" + (f"({self.confidence:.4f})" if self.state != "unknown" else "")


# ── 锚点表 ────────────────────────────────────────────────────────────────────
#
# ⚠️ 加锚点前先问两件事（这两条各让一个候选作废过）：
#   ① 这块内容是**该页专有**的吗？（共享控件不行：底栏四格、左上角放大镜）
#   ② 这块内容**会不会变**？（数值/名字/倒计时/轮播横幅不行）
ANCHORS: tuple[PageAnchor, ...] = (
    PageAnchor("feed_home", (125, 1738, 65, 100), "底栏「首页」页签激活态（青绿）", pad=4),
    PageAnchor("exchange_center", (410, 96, 260, 68), "居中标题「兑换中心」"),
    # 空列表态（偶发，记忆里点名的隐患）：认不出来就会对着空白页反复点商品卡。
    # 文案是浅灰细字，位置实测 x 375..666 / y 1237..1270。
    PageAnchor("exchange_empty", (360, 1220, 320, 70), "「暂时还没有商品哦」"),
    PageAnchor("tasks_page", (390, 96, 190, 68), "居中标题「我的任务」"),
    PageAnchor("item_detail", (140, 1730, 800, 110), "底部「立即兑换」（叠层，见模块头）"),
    PageAnchor("order_confirm", (270, 745, 540, 240), "订单确认页·固定免责提示"),
    # 回执允许 4 px 位移容差；标定固定窗口仅 0.6156。
    PageAnchor("redeem_done", (265, 736, 550, 256), "「兑换成功」弹窗本体", pad=4),
    PageAnchor("share_sheet", (330, 1570, 420, 220), "分享面板「复制链接」"),
    # 帖子详情使用固定分享箭头，排除可变评论数。
    # 54 张唯一帧中 13 张详情帧为 1.0000，其余最高 0.3x。
    PageAnchor(
        "post_detail",
        (790, 1790, 110, 85),
        "帖子底部操作栏·分享箭头（不含评论数）",
        # 分享箭头偏移 (1,2) px 时固定窗口仅 0.5123，pad=4 后 1.0000。
        pad=4,
    ),
    # 「签到成功！」弹窗的**表头**（✅ 图标 + 那行字）——弹窗本体里「获得 行动力*50 /
    # 同时经验+55」逐次不同，只有表头是固定的。实测在弹窗帧上 1.0000，
    # 全库次高分只有 0.1419，是一道很宽的空档。
    PageAnchor("signin_done", (271, 628, 539, 103), "「签到成功！」弹窗表头"),
    PageAnchor("network_error", (280, 880, 520, 260), "「网络连接异常，下拉刷新」"),
)

# 「我的任务」页三行任务的按钮**长相**模板。
#
# ⚠️ 这两个**不是页面判据**（所以不在 ``ANCHORS`` 里）：它们表达的是「这一行做没做」，
# 而且同一帧上会**同时出现两种**（实测 `tasks_one_browse_done` 上第 1、3 行是绿
# 「去完成」、第 2 行是灰「已完成」）。当页面判据用会导致「一帧命中两个锚点」。
# 正确用法是 ``observe_task_rows()``：在**每一行的搜索带**里各判一次。
TASK_BUTTON_ANCHORS: tuple[PageAnchor, ...] = (
    PageAnchor("task_todo", (927, 1178, 121, 55), "任务行绿底「去完成」"),
    PageAnchor("task_done", (944, 1191, 88, 27), "任务行灰底「已完成」"),
)

TASK_ROW_ANCHORS = tuple(anchor.name for anchor in TASK_BUTTON_ANCHORS)

# 行标题模板：只截「浏览帖子 / 分享帖子」四个字，**不含后面的 (x/3) 计数**——
# 计数每跑一次都在变，收进模板会让同一行在 0/3、1/3、3/3 之间认不出来。
# 行距会随网页排版变（2026-10-06 标定版间距 144px，2026-12-13 现场变成 128px），
# 所以行位置不写死，先找标题、再由标题推按钮搜索带（见 ``observe_task_rows``）。
TASK_TITLE_ANCHORS: tuple[PageAnchor, ...] = (
    PageAnchor("task_title_browse", (29, 1170, 152, 41), "任务行标题·浏览帖子"),
    PageAnchor("task_title_share", (29, 1458, 152, 41), "任务行标题·分享帖子"),
)

# 任务清单只含浏览、分享；点赞状态跨运行持久化，故不纳入每日任务。
TASK_ROWS: tuple["TaskRow", ...] = (
    TaskRow("browse", "浏览帖子", "task_title_browse"),
    TaskRow("share", "分享帖子", "task_title_share"),
)

#: 行标题的搜索带：整块「每日任务」清单区（标题 x≈33 起，四行文字纵向都罩住）。
#: 已知两版排版里标题行分别落在 y1155/1282/1409（128px 行距）与
#: y1174/1317/1462（144px 行距），这条带都覆盖。
TASK_TITLE_STRIP = (14, 1100, 346, 540)

#: 按钮搜索带相对**标题上沿**的偏移 (x, dy, w, h)。
#: 「去完成」按钮上沿＝标题上沿+4、高55；「已完成」文字上沿＝标题上沿+17、高27。
#: 上下各留约 24px，排版再挤/再松一点也罩得住。
#: ⚠️ 宽度必须让 x+w ≤ 1080（画布右缘）：越界切片会被 numpy 悄悄裁短，
#: 形状校验直接判 unknown —— 这跟「按钮找不到」是两码事，日志里要能区分。
TASK_BUTTON_STRIP_OFFSET = (880, -24, 200, 100)

# 我的任务页日历今日可领角标：无需依赖 H5 返回历史。
# 正例 1.0000；签到后 0.3865~0.4186；其他竖屏页最高 0.4768。
# 样本为 22 张竖屏夹具及现场帧，门槛 0.82。
SIGNIN_CLAIM_ANCHORS: tuple[PageAnchor, ...] = (
    PageAnchor(
        "tasks_signin_claim",
        (483, 784, 23, 23),
        "我的任务·签到日历「领」角标（只在今日可领那一格右上角）",
    ),
)

SIGNIN_CLAIM_NAMES = tuple(anchor.name for anchor in SIGNIN_CLAIM_ANCHORS)

#: 找「领」角标的搜索带：整条签到日历行。上方是社区等级条、下方是「每日任务」标题，
#: 都不会出现这种蓝色小角标。
SIGNIN_CLAIM_STRIP = (0, 740, 1080, 200)

#: 角标中心 → 格子中心的偏移。实测角标中心 (494, 795)、格子中心 (455, 837)。
#: ⚠️ 不能钉格子坐标：日历是 8 天滚动窗，今天排在第几格会随日期变。
SIGNIN_CLAIM_CELL_OFFSET = (-39, 42)


def locate_tasks_signin_claim(
    screen: np.ndarray,
    templates: dict[str, np.ndarray],
    *,
    threshold: float = THRESHOLD,
) -> Optional[tuple[int, int]]:
    """在「我的任务」页找今日可领的签到格子 ⇒ 返回格子中心；没有可领的返回 ``None``。

    ``None`` 的语义是「这一页没有『领』角标」= **今天已经签过**（签完角标会消失）。
    调用方据此把签到判为已完成，继续跑任务；**不要**拿它当「没找到就点个默认位置」。

    ⚠️ 只在这一页用。别页的同一坐标是别的内容（``feed_signin_state`` 那种整页固定框
    的判据也同理，只在它自己那一页有效 —— 本次实测在任务页上调用会读到错的 ``done``）。
    """
    _assert_portrait(screen)
    template = templates.get("tasks_signin_claim")
    if template is None:
        raise KeyError(
            "签到「领」角标锚点 tasks_signin_claim 没有模板；"
            "build_page_templates() 是 fail-closed 的"
        )
    x, y, w, h = SIGNIN_CLAIM_STRIP
    patch = screen[y : y + h, x : x + w]
    if patch.shape[0] != h or patch.shape[1] != w:
        # 出界 ⇒ 不是标准竖屏画布，当「没有可领角标」处理（与 locate_card_like 同口径）。
        return None
    score, offset = best_match(patch.astype(np.float32), template.astype(np.float32))
    if not np.isfinite(score) or float(score) < threshold:
        return None
    badge = (
        x + offset[0] + template.shape[1] // 2,
        y + offset[1] + template.shape[0] // 2,
    )
    dx, dy = SIGNIN_CLAIM_CELL_OFFSET
    return (badge[0] + dx, badge[1] + dy)

# 信息流卡片点赞图标不是页面证据；卡片高度会变化，必须动态定位。
# 六帧标定空心图标 x883..925，y330/490/863/1143/1314/1523/1674；
# 同帧两图标 y756 与1314，固定 y 不成立。
# 已点赞实心绿图标匹配空心模板最高 0.43。
CARD_LIKE_ANCHORS: tuple[PageAnchor, ...] = (
    PageAnchor("card_like_off", (881, 1312, 47, 43), "信息流卡片右下角**未点赞**的空心 👍"),
)

CARD_LIKE_NAMES = tuple(anchor.name for anchor in CARD_LIKE_ANCHORS)

#: 找 👍 的**搜索带**。x 收得很窄（👍 只在 883..925），y 铺满卡片区 ——
#: 搜索面小 ⇒ 单帧一次全带搜索只要约 11ms，且全库竖屏帧零误报。
#: y 从 240 起：再往上就是顶部横幅/图标行与 tab 栏，卡片基本不会露到那儿。
CARD_LIKE_STRIP = (860, 240, 120, 1520)

#: 读「这颗 👍 变成实心绿了没有」的那个框的**边长**（宽、高）。
#: 与模板同尺寸，且以点击点为**中心**读数 —— 对称取值，读数框不会因为裁剪而偏移
#: （模板纪律：裁剪会带动点击点，要保点不变就对称取）。
CARD_LIKE_READ_SIZE = (47, 43)

# 浏览帖子的点击点是官方帖标题行首的「官」字标（蓝底白字圆角方块）。
# 标题内容每天变、图标不变 ⇒ 它是帖子卡片的固定外壳图标：命中即「这是一张
# 官方帖子卡」，点标中心打开帖子详情，不再靠文字带的像素统计猜「像不像正文」。
# 标定：7 张信息流夹具 + 现场帧共 11 处，原样匹配 0.9868~1.0000；
# 非信息流页（查看器/详情/任务/兑换/分享面板）最高 0.5174，门槛 0.82 在宽空档。
FEED_BADGE_ANCHORS: tuple[PageAnchor, ...] = (
    PageAnchor(
        "feed_official_badge",
        (119, 1036, 39, 39),
        "信息流官方帖标题行首「官」字标",
    ),
)

FEED_BADGE_NAMES = tuple(anchor.name for anchor in FEED_BADGE_ANCHORS)

#: 找「官」字标的搜索带 ``(x, y, w, h)``：x 铺满整行，y 从 250 起避开顶部搜索栏与
#: tab 行、到 1750 止避开底部四格导航栏；被这两条边界截掉一半的标放不进模板，不会命中。
FEED_BADGE_STRIP = (0, 250, 1080, 1500)

# 信息流文字带统计：**只用于滚动是否真的发生过的证据**（``feed_band_tops``），
# 不做点击判据（浏览落点改用上面的「官」字标）。
# 五张信息流帧逐12px扫描的125条带：
# 正文彩色占比0.000~0.098、暗像素0.030~0.239、纯白0.655~0.960；
# 图片彩色>=0.147、暗0.020~0.13、白0.22~0.67；白缝暗像素约0。
# 使用彩色<=0.12、暗>=0.03、白>=0.65，后者也用于挡黑白照片。

#: 找文字带的搜索区 ``(x, y, w, h)``。**x 铺满整行**（判据与上面那张表同口径）；
#: y 从 250 起 —— 再往上就是顶部搜索栏与 **tab 行（那行有字）**，会被误当成正文带；
#: 到 1750 止 —— 再往下是底部四格导航栏（同样有字）。
FEED_TAP_STRIP = (0, 250, 1080, 1500)

#: 一行里「彩色像素」（``max-min`` 超过 ``FEED_TAP_SATURATION``）占比的上限。
#: 真机帧上正文带 ≤0.017、图片 ≥0.24 ⇒ 0.12 坐在一个很宽的空档里。
FEED_TAP_COLORFUL_MAX = 0.12

#: 一行里「暗像素」（``max < 128``）占比的下限 = 「这一行确实有字」。
FEED_TAP_INK_MIN = 0.03

#: 一行里「纯白像素」（``min > 235``）占比的下限 = 「这是白底卡片，不是照片」。
FEED_TAP_WHITE_MIN = 0.65

#: 判「彩色」的饱和度阈值（与量分离度那一版同口径）。
FEED_TAP_SATURATION = 35

#: 逐行扫的**步长**。取 12 而不是 1：单像素行太噪，一条 12px 的带已经足够窄。
FEED_TAP_SLAB = 12

# 回我的任务经信息流兑换图标进入兑换中心。
# 图标可能滚出视野；该锚点仅验证可见性，不提供点击位置。
FEED_ICON_ANCHORS: tuple[PageAnchor, ...] = (
    PageAnchor(
        "feed_icon_exchange",
        (386, 485, 80, 94),
        "信息流顶部四宫格里的「兑换」钱袋图标（只判在不在，不当点击点）",
    ),
)

FEED_ICON_NAMES = tuple(anchor.name for anchor in FEED_ICON_ANCHORS)

# 搜索带 x330~530、y200~700，须覆盖图标 y532 与275 两种落点。
# 正例0.9998~1.0000，滚走后0.7080，完全不可见样本0.0000；
# 门槛0.82。
FEED_ICON_STRIP = (330, 200, 200, 500)

# 兜底态：没有专有正向特征，只能由「栈根判据 + 未检出盖层」推出来。
STACK_ROOT_FALLBACKS = {
    "feed_home": ("feed_home",),            # 栈根判据就是它自己那个青绿页签
    "item_detail": ("exchange_center",),    # 兑换流程的栈根判据是兑换中心标题
}

# 每个栈里「会盖住栈根」的页。栈根兜底时必须这些**都没命中**。
STACK_OVERLAYS = {
    "feed_home": ("post_detail", "signin_done", "network_error", "image_viewer"),
    "item_detail": ("order_confirm", "redeem_done", "network_error"),
}

# 同栈下层证据可能透过上层，跨栈命中须核查锚点专属性。
PAGE_STACKS = {
    "feed_home": "feed",
    "post_detail": "feed",
    "share_sheet": "feed",
    "signin_done": "feed",
    "tasks_page": "tasks",
    "exchange_center": "exchange",
    "exchange_empty": "exchange",
    "item_detail": "exchange",
    "order_confirm": "exchange",
    "redeem_done": "exchange",
    # 它会把整个 H5 弄死，不属于任何一条业务栈，必须能独立认出来。
    "network_error": "global",
    # 它把**整屏**都盖住（底下那层连一个像素都露不出来），同样独立成栈。
    "image_viewer": "global",
}

# 叠层优先级：数字越小越靠上。同一次观察里有多个命中时，取最靠上的那个当当前页。
# 依据就是模块头那张叠层图 —— 成功弹窗在订单确认页之上，订单确认页在商品详情之上。
LAYER_ORDER = {
    # 查看器盖住**整屏**（实测上下两条全黑带占 83%），底下那层一个像素都露不出来
    # ⇒ 比「网络异常」还靠上。判它走的是**结构性判据**（不是模板），见
    # ``detect_image_viewer``；给 -1 是为了不动其余各档的相对次序。
    "image_viewer": -1,
    "network_error": 0,   # 它会把整个 H5 弄死，优先级最高，必须先认出来退出重进
    "redeem_done": 1,
    "order_confirm": 2,
    "share_sheet": 3,
    # 签到成功盖层优先于信息流；盖层帧的底页分可达0.9999。
    "signin_done": 2,
    "post_detail": 4,
    # 空列表是兑换中心的**子状态**（标题还在），比「兑换中心」本身更具体 ⇒ 排在它上面，
    # 否则空列表会被判成「正常兑换中心」，路线就会去点不存在的商品卡。
    "exchange_empty": 5,
    "exchange_center": 6,
    "tasks_page": 6,
    "feed_home": 6,
    "item_detail": 7,
}


@dataclass(frozen=True)
class TemplateRoot:
    """模板根目录（``templates/community``）。"""

    path: Path

    def page_path(self, name: str) -> Path:
        return self.path / PAGES_DIRNAME / f"{name}.png"


def build_page_templates(template_root: Union[str, Path]) -> dict[str, np.ndarray]:
    """加载全部声明的页面与控件模板；缺失时直接抛 FileNotFoundError。"""
    root = TemplateRoot(Path(template_root))
    templates: dict[str, np.ndarray] = {}
    missing: list[str] = []
    for anchor in (
        *ANCHORS,
        *TASK_BUTTON_ANCHORS,
        *TASK_TITLE_ANCHORS,
        *CARD_LIKE_ANCHORS,
        *FEED_ICON_ANCHORS,
        *FEED_BADGE_ANCHORS,
        *SIGNIN_CLAIM_ANCHORS,
    ):
        path = root.page_path(anchor.name)
        if not path.is_file():
            missing.append(f"{anchor.name}（{path}）")
            continue
        templates[anchor.name] = load_template(str(path))
    if missing:
        raise FileNotFoundError(
            "缺社区页面判据模板：" + "、".join(missing) + "；判据型模板不许缺，缺失必须在这里报错"
        )
    return templates


def _assert_portrait(screen: np.ndarray) -> None:
    if screen.shape[0] != PORTRAIT_CANVAS[1] or screen.shape[1] != PORTRAIT_CANVAS[0]:
        raise ValueError(
            f"社区页面判据只吃竖屏 {PORTRAIT_CANVAS[0]}x{PORTRAIT_CANVAS[1]}，"
            f"拿到 {screen.shape[1]}x{screen.shape[0]}；"
            "横屏帧喂进来会判出莫名其妙的结果"
        )


@dataclass(frozen=True)
class Observation:
    name: str
    confidence: float
    region: tuple[int, int, int, int]

    def describe(self) -> str:
        label = PAGE_LABELS.get(self.name, self.name)
        return f"{label} {self.confidence:.4f}"


@dataclass(frozen=True)
class PageJudgement:
    """页面判定及诊断证据。
    fallback=True 表示栈根兜底，而非独立正向页面锚点。
    scores 保留全量真实分数，observations 只保留过阈证据。
    未识别时也保留各锚点分数，便于区分陌生页面与门槛近失。
    """

    name: str
    confidence: float
    observations: tuple[Observation, ...]
    fallback: bool = False
    #: 全部锚点的真实分数（降序）。``observations`` 是它的**过阈子集**。
    scores: tuple[Observation, ...] = ()

    @property
    def label(self) -> str:
        return PAGE_LABELS.get(self.name, self.name)

    def describe(self) -> str:
        if self.fallback:
            return f"{self.label}（兜底，无正向判据命中）"
        return f"{self.label} {self.confidence:.4f}"


def observe_pages(
    screen: np.ndarray,
    templates: dict[str, np.ndarray],
    *,
    threshold: float = THRESHOLD,
    names: Optional[Iterable[str]] = None,
    collect_all: bool = False,
) -> tuple[Observation, ...]:
    """在**各锚点自己的限定区域内**搜模板，返回所有过阈的观察，按分数从高到低。

    区域限定是刻意的：与横屏那套一致，既快，也天然挡掉「别处也有个长得像的东西」。

    ``collect_all=True`` ⇒ **不过阈的也返回**（诊断用，见 ``PageJudgement.scores``）。
    ⚠️ 它只是「别把分数丢掉」，**不是另一个判据**：匹配本身一次都没多跑，
    返回后由调用方按 ``threshold`` 自己切。**别在别处用它做业务判断**——
    「没过阈的分数」恰恰是不能当结论用的那些。
    """
    _assert_portrait(screen)
    wanted = set(names) if names is not None else None
    found: list[Observation] = []
    for anchor in ANCHORS:
        if wanted is not None and anchor.name not in wanted:
            continue
        template = templates.get(anchor.name)
        if template is None:
            raise KeyError(f"锚点 {anchor.name} 没有模板；build_page_templates() 是 fail-closed 的，不该走到这里")
        x, y, w, h = anchor.region
        # pad 只在锚点四周扩几像素搜模板；默认 0 ⇒ 与旧代码逐字节同形。
        # 命中点回读成**画布绝对坐标**，让 Observation.region 始终指向真实位置，
        # 而不是模板的名义位置（位移容差的可观测证据）。
        pad = anchor.pad
        left, top = x - pad, y - pad
        patch = screen[top : top + h + 2 * pad, left : left + w + 2 * pad]
        if patch.shape[0] < h or patch.shape[1] < w:
            continue
        score, offset = best_match(patch.astype(np.float32), template.astype(np.float32))
        if not np.isfinite(score):
            continue
        hit_region = (left + offset[0], top + offset[1], w, h)
        if collect_all or score >= threshold:
            found.append(Observation(anchor.name, float(score), hit_region))
    found.sort(key=lambda item: (-item.confidence, LAYER_ORDER.get(item.name, 99)))
    return tuple(found)


def top_page(observations: Iterable[Observation]) -> Optional[Observation]:
    """从观察里挑「当前页」：**先看叠层优先级，再看分数**。

    ⚠️ 不能只按分数挑：下层页面在上层被压暗后照样能拿高分（模块头那张表），
    只有叠层次序才说得清谁盖着谁。
    """
    candidates = [item for item in observations if item.name not in TASK_ROW_ANCHORS]
    if not candidates:
        return None
    best = min(candidates, key=lambda item: (LAYER_ORDER.get(item.name, 99), -item.confidence))
    return best


# 图片查看器为全屏结构判据：上下黑带与中间内容带，不依赖可变帖子图片。
# 1080×1920 四张正例全黑行占比0.828~0.837，内容带 y795~1125/803~1115；
# 其余已标定竖屏帧为0，样本共34张；门槛0.60。
IMAGE_VIEWER_BLACK_MAX_CHANNEL = 40
IMAGE_VIEWER_BLACK_ROW_FRACTION = 0.98
IMAGE_VIEWER_MIN_BLACK_FRACTION = 0.60
IMAGE_VIEWER_MIN_BAND_HEIGHT = 60


@dataclass(frozen=True)
class ImageViewerFrame:
    """帖子图片被放大成全屏时的画面结构。``band`` 是中间那条内容带的 y 起止。"""

    band: tuple[int, int]

    @property
    def center(self) -> tuple[int, int]:
        """点击点：内容带正中。

        ⚠️ 这条判据的动作本意是**按返回键**（``CommunityAction.press_back``），
        这个点只是「万一返回键那一路没被认出来」时的兜底：落在图片上，
        比落在 ``(0, 0)`` 强得多（点 (0,0) 是最难查的那种失败）。
        """
        return (PORTRAIT_CANVAS[0] // 2, (self.band[0] + self.band[1]) // 2)


def detect_image_viewer(screen: np.ndarray) -> Optional[ImageViewerFrame]:
    """认「有人把帖子里的图片点开放大了」。认不出返回 ``None``。

    三步全是**结构**，与图片内容无关：

    1. 一行里 ≥98% 的像素「近乎全黑」（``max(r,g,b) < 40``）⇒ 这一行算**黑行**；
    2. 黑行占比 ≥ ``IMAGE_VIEWER_MIN_BLACK_FRACTION``；
    3. 剩下的非黑行连成一条带，且**不贴上下边缘**、高度 ≥ ``IMAGE_VIEWER_MIN_BAND_HEIGHT``。

    第 3 条是防「整屏纯黑」（加载中的黑屏之类）被误认成查看器。
    """
    _assert_portrait(screen)
    # ⚠️ 不开 ``.astype(np.int16)``：uint8 直接跟 40 比就够，而那次转型要给
    # 1920x1080x3 的帧再开一份 12MB 的临时数组（实测这一条占了本判据大半时间，
    # 而它在**每一帧**上都要跑）。省掉它，结果逐位不变。
    black_rows = (screen.max(axis=2) < IMAGE_VIEWER_BLACK_MAX_CHANNEL).mean(
        axis=1
    ) >= IMAGE_VIEWER_BLACK_ROW_FRACTION
    if float(black_rows.mean()) < IMAGE_VIEWER_MIN_BLACK_FRACTION:
        return None
    content = np.flatnonzero(~black_rows)
    if content.size == 0:
        return None
    top, bottom = int(content[0]), int(content[-1])
    if top <= 0 or bottom >= screen.shape[0] - 1:
        return None
    if bottom - top + 1 < IMAGE_VIEWER_MIN_BAND_HEIGHT:
        return None
    return ImageViewerFrame((top, bottom))


def judge_page(
    screen: np.ndarray,
    templates: dict[str, np.ndarray],
    *,
    threshold: float = THRESHOLD,
) -> PageJudgement:
    """按查看器、正向叠层证据、栈根兜底、unknown 的顺序判页。
    生产状态机 observe 委托本入口；未知页面不猜测身份。
    """
    # 一趟匹配、两份用途：``scores`` 留全部真实分（诊断），``observations`` 只留过阈的（判页）。
    # ⚠️ 只许调**一次** ``observe_pages``：调两次等于把 11 个锚点的匹配跑两遍。
    scores = observe_pages(
        screen, templates, threshold=threshold, collect_all=True
    )
    observations = tuple(
        item for item in scores if item.confidence >= threshold
    )
    viewer = detect_image_viewer(screen)
    if viewer is not None:
        band = (  # 区域只用于诊断展示：内容带那一条
            0,
            viewer.band[0],
            PORTRAIT_CANVAS[0],
            viewer.band[1] - viewer.band[0] + 1,
        )
        return PageJudgement(
            "image_viewer",
            1.0,
            (Observation("image_viewer", 1.0, band), *observations),
            scores=scores,
        )
    top = top_page(observations)
    if top is not None:
        return PageJudgement(top.name, top.confidence, observations, scores=scores)
    # 栈内没有盖层 ⇒ 试栈根兜底（首页列表 / 商品详情这两页没有专有判据）。
    # 次序就是 ``STACK_ROOT_FALLBACKS`` 的插入序（feed_home 在前），别再抄一份元组。
    for root in STACK_ROOT_FALLBACKS:
        resolved = resolve_stack_root(observations, root)
        if resolved is not None:
            # 兜底那一支不认识 ``scores``（它只看过阈的观察）⇒ 在这里补上，
            # 否则「兜底命中」的帧在日志里又变回「没有分数」。
            return PageJudgement(
                resolved.name,
                resolved.confidence,
                resolved.observations,
                fallback=resolved.fallback,
                scores=scores,
            )
    return PageJudgement("unknown", 0.0, observations, scores=scores)


def observe_task_rows(
    screen: np.ndarray,
    templates: dict[str, np.ndarray],
    *,
    threshold: float = THRESHOLD,
) -> tuple[TaskRowState, ...]:
    """读「我的任务」页两行各自做没做，并给出按钮的**实际中心点**。

    先按行标题文字（不含计数）找到这一行，再以标题上沿为锚在右侧找「去完成/已完成」，
    取分高者；两个都没过阈 ⇒ ``unknown``。

    ⚠️ 不许退回写死行带：2026-12-13 晚间同一页面的行距从标定版 144px 变成 128px，
    分享行的固定带 (900,1448,180,90) 只扫到 0.1603 ⇒ unknown ⇒ 等满 60 秒超时退出。
    标题模板在两版排版上实测 0.9704~1.0000，按标题推按钮带后按钮分 ≥0.9853。

    ⚠️ 三态是刻意的：认不出时返回 ``unknown`` 而不是默认成某一种 ——
    「以为做完了」会漏任务，「以为没做」会对着同一个按钮反复点。
    """
    _assert_portrait(screen)
    out: list[TaskRowState] = []
    sx, sy, sw, sh = TASK_TITLE_STRIP
    bx0, bdy, bw, bh = TASK_BUTTON_STRIP_OFFSET
    for row in TASK_ROWS:
        title = templates.get(row.title_template)
        if title is None:
            raise KeyError(
                f"任务行标题模板 {row.title_template} 没有模板；"
                "build_page_templates() 是 fail-closed 的"
            )
        title_patch = screen[sy : sy + sh, sx : sx + sw]
        if title_patch.shape[0] != sh or title_patch.shape[1] != sw:
            out.append(TaskRowState(row.key, row.label, "unknown", 0.0))
            continue
        title_score, title_offset = best_match(
            title_patch.astype(np.float32), title.astype(np.float32)
        )
        if not np.isfinite(title_score) or float(title_score) < threshold:
            out.append(TaskRowState(row.key, row.label, "unknown", 0.0))
            continue
        by = sy + title_offset[1] + bdy
        patch = screen[by : by + bh, bx0 : bx0 + bw]
        if patch.shape[0] != bh or patch.shape[1] != bw:
            out.append(TaskRowState(row.key, row.label, "unknown", 0.0))
            continue
        scores: dict[str, float] = {}
        points: dict[str, tuple[int, int]] = {}
        for name in TASK_ROW_ANCHORS:
            template = templates.get(name)
            if template is None:
                raise KeyError(f"任务按钮锚点 {name} 没有模板；build_page_templates() 是 fail-closed 的")
            score, offset = best_match(patch.astype(np.float32), template.astype(np.float32))
            scores[name] = float(score) if np.isfinite(score) else 0.0
            points[name] = (
                bx0 + offset[0] + template.shape[1] // 2,
                by + offset[1] + template.shape[0] // 2,
            )
        best = max(scores, key=lambda key: scores[key])
        if scores[best] < threshold:
            out.append(TaskRowState(row.key, row.label, "unknown", scores[best]))
            continue
        out.append(
            TaskRowState(
                row.key,
                row.label,
                "todo" if best == "task_todo" else "done",
                scores[best],
                points[best],
            )
        )
    return tuple(out)


def locate_card_like(
    screen: np.ndarray,
    templates: dict[str, np.ndarray],
    *,
    threshold: float = THRESHOLD,
) -> Optional[tuple[int, int]]:
    """动态定位未点赞空心图标；找不到返回 None，不回落到盲坐标。
    使用共享 best_match 评分；六张空心正例1.0000，实心绿0.43，
    其他页面最高0.40，门槛0.82。
    """
    _assert_portrait(screen)
    template = templates.get("card_like_off")
    if template is None:
        raise KeyError(
            "卡片 👍 锚点 card_like_off 没有模板；build_page_templates() 是 fail-closed 的"
        )
    x, y, w, h = CARD_LIKE_STRIP
    patch = screen[y : y + h, x : x + w]
    if patch.shape[0] != h or patch.shape[1] != w:
        # 出界 ⇒ 这一帧不是标准竖屏画布，交给上层当「没找到」处理。
        return None
    score, offset = best_match(patch.astype(np.float32), template.astype(np.float32))
    if not np.isfinite(score) or float(score) < threshold:
        return None
    height, width = template.shape[0], template.shape[1]
    return (x + offset[0] + width // 2, y + offset[1] + height // 2)


def card_like_reading_box(point: tuple[int, int]) -> tuple[int, int, int, int]:
    """给一个 👍 的点击点，返回**读它颜色**的那个框（以该点为中心，对称取）。

    ⚠️ 必须以**点出来的那个点**为中心读数：老写法读的是一个写死的框
    ``(880, 700, 70, 70)``，而那一块实际是 tab 栏「骑士团」三个字（纯白）⇒
    「点完了变绿了没有」这道验收**永远读成「没变」**，每遍都会走到超时作废。
    """
    width, height = CARD_LIKE_READ_SIZE
    return (point[0] - width // 2, point[1] - height // 2, width, height)


def feed_tap_band_is_text(screen: np.ndarray, top: int, height: int) -> bool:
    """判定白底有字的非图片带：低彩色占比、足够暗像素及纯白占比同时成立。
    跨通道 max/min 与 RGB/BGR 顺序无关。
    此判据只供滚动证据（``feed_band_tops``）；浏览帖子的点击点不由它决定。
    """
    band = screen[top : top + height].astype(np.int16)
    if band.size == 0:
        return False
    pixels = band.reshape(-1, band.shape[-1])
    high = pixels.max(axis=1)
    low = pixels.min(axis=1)
    colorful = float(((high - low) > FEED_TAP_SATURATION).mean())
    ink = float((high < 128).mean())
    white = float((low > 235).mean())
    return (
        colorful <= FEED_TAP_COLORFUL_MAX
        and ink >= FEED_TAP_INK_MIN
        and white >= FEED_TAP_WHITE_MIN
    )


def locate_feed_official_badge(
    screen: np.ndarray,
    templates: dict[str, np.ndarray],
    *,
    threshold: float = THRESHOLD,
) -> Optional[tuple[int, int]]:
    """在信息流里找官方帖的「官」字标，返回标中心；找不到返回 None。

    命中即肯认「这是一张官方帖子卡」（固定外壳图标，与标题内容无关），点标中心
    打开帖子详情。找不到时调用方不得回落盲坐标或统计带猜测 —— 整屏只有非官方帖
    时按安全作废处理。
    """
    _assert_portrait(screen)
    template = templates.get("feed_official_badge")
    if template is None:
        raise KeyError(
            "官方帖「官」字标锚点 feed_official_badge 没有模板；"
            "build_page_templates() 是 fail-closed 的"
        )
    x, y, w, h = FEED_BADGE_STRIP
    patch = screen[y : y + h, x : x + w]
    if patch.shape[0] != h or patch.shape[1] != w:
        # 出界 ⇒ 非标准竖屏画布，交给上层当「没找到」处理（与 locate_card_like 同口径）。
        return None
    score, offset = best_match(patch.astype(np.float32), template.astype(np.float32))
    if not np.isfinite(score) or float(score) < threshold:
        return None
    height, width = template.shape[0], template.shape[1]
    return (x + offset[0] + width // 2, y + offset[1] + height // 2)


def feed_band_tops(
    screen: np.ndarray,
    *,
    strip: tuple[int, int, int, int] = FEED_TAP_STRIP,
    slab: int = FEED_TAP_SLAB,
) -> list[int]:
    """返回所有文字带上沿 y，供滑动前后结构变化验收。
    此处只判文字带，不加其它结构条件，以保留滚动证据的灵敏度。
    """
    _assert_portrait(screen)
    y0 = strip[1]
    bottom = min(y0 + strip[3], screen.shape[0])
    return [
        top
        for top in range(y0, bottom - slab + 1, slab)
        if feed_tap_band_is_text(screen, top, slab)
    ]


def feed_exchange_icon_visible(
    screen: np.ndarray,
    templates: dict[str, np.ndarray],
    *,
    threshold: float = THRESHOLD,
) -> bool:
    """验证兑换图标是否可见，不返回点击点。
    False 时调用方需回滚并重新确认，不能点击滚动后的盲坐标。
    标定正例0.9998~1.0000（y532及275），滚走0.7080，
    其他竖屏页最高0.6056，完全不可见0.0000；门槛0.82。
    签到成功弹窗背景可达0.9998，须由上层页面优先级保护。
    """
    _assert_portrait(screen)
    template = templates.get("feed_icon_exchange")
    if template is None:
        raise KeyError(
            "「兑换」图标锚点 feed_icon_exchange 没有模板；"
            "build_page_templates() 是 fail-closed 的"
        )
    x, y, w, h = FEED_ICON_STRIP
    patch = screen[y : y + h, x : x + w]
    if patch.shape[0] != h or patch.shape[1] != w:
        # 出界 ⇒ 不是标准竖屏画布，当「看不见」处理（调用方会往回滚）。
        return False
    score, _ = best_match(patch.astype(np.float32), template.astype(np.float32))
    return bool(np.isfinite(score) and float(score) >= threshold)


def resolve_stack_root(
    observations: Iterable[Observation],
    root: str,
    *,
    threshold: float = THRESHOLD,
) -> Optional[PageJudgement]:
    """栈根兜底：``root`` 的栈根判据命中、且**该栈的盖层一个都没命中** ⇒ 就是 ``root``。

    用法（业务侧）::

        # 首页列表：底栏「首页」青绿页签还在，且没看到帖子详情
        resolve_stack_root(obs, "feed_home")

        # 商品详情：兑换流程里，没收看到订单确认页 / 成功弹窗
        resolve_stack_root(obs, "item_detail")

    ⚠️ 这是**兜底**，不是正向判据：``PageJudgement.fallback`` 为 True，
    日志里必须写清楚（``describe()`` 已经带了「兜底」字样）。
    """
    items = list(observations)
    hit = {item.name for item in items}
    stack_anchor = STACK_ROOT_FALLBACKS.get(root)
    if stack_anchor is None:
        raise KeyError(f"{root} 不是栈根兜底态；可用的有 {sorted(STACK_ROOT_FALLBACKS)}")
    if not any(name in hit for name in stack_anchor):
        return None
    if any(name in hit for name in STACK_OVERLAYS.get(root, ())):
        return None
    base = next((item for item in items if item.name in stack_anchor), None)
    return PageJudgement(root, base.confidence if base else 0.0, tuple(items), fallback=True)


def assert_anchor_regions_inside_canvas() -> None:
    """构造期自检：每个锚点区域都必须落在竖屏画布内、尺寸为正。

    与横屏 ``Epic7Navigator._assert_anchor_templates()`` 同一个用意 ——
    区域写错了（负数、越界）会让匹配悄悄退化成「什么都搜不到」，
    在这里喊出来比在真机上查便宜得多。
    """
    width, height = PORTRAIT_CANVAS
    for anchor in ANCHORS:
        x, y, w, h = anchor.region
        if w <= 0 or h <= 0:
            raise ValueError(f"锚点 {anchor.name} 区域尺寸非正：{anchor.region}")
        if x < 0 or y < 0 or x + w > width or y + h > height:
            raise ValueError(
                f"锚点 {anchor.name} 区域 {anchor.region} 越出竖屏画布 {width}x{height}"
            )


assert_anchor_regions_inside_canvas()
assert PORTRAIT_SIZE == PORTRAIT_CANVAS, "community_numbers 与 portrait 的画布口径必须一致"
