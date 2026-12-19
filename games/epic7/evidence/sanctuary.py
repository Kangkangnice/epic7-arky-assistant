"""圣域收菜（``sanctuary``）路线的视觉证据档案。

本模块只放资源、区域、阈值和页面判据；业务决策在 ``games/epic7/sanctuary.py``。

## 业务边界

仅精灵之森三行资源及照料；领取完成弹窗须主动关闭。
覆盖层等待6秒仍为19.8/20.0亮度且有关闭控件，不以静等作为验收。

## 领取判据

领取奖励固定文字为可领证据，红点与闪烁不是必需条件。
12帧0.4秒间隔标定：相邻差0.68~2.49，整幅亮度53.29~54.86，
文字正例最低0.9744，负例最高0.5498（阈0.80）。
模板只裁领取奖励四字，排除动态星饰。

## 三行材料的位置（基准画布 1982×1132，实测）

药丸底 y 353..491 / 528..662 / 699..820，**行距 173**；「领取奖励」文字带：

| 行 | 材料 | 可用时文字带 (x, y) | 不可用时那一位写什么 |
|---|---|---|---|
| 1 | 企鹅巢穴 | 1505..1610, 430..461 | 倒计时（实测 ``10:11:23``） |
| 2 | 精灵之泉 | 1505..1610, 603..634 | 倒计时（实测 ``20:23:39``） |
| 3 | 魔罗戈拉种植地 | 1505..1610, 776..807 | 倒计时（实测 ``96:08:55``） |

⇒ 整条带子一次 ``find_all_templates`` 就能把「现在有几行可领」全找出来
（``claimable_rows``），行距 173 远大于非极大值抑制半径 60。

## 页面互斥的实测依据（本路线 30 张 1982×1132 真机帧 + 全库 275 张夹具扫描）

扫描工具：``runtime_logs/_sanctuary_cut_templates.py verify``（gitignore，需要时重建）。
⚠️ 它用 ``cv2.imread`` 读帧后**必须 BGR→RGB** 再喂 matcher —— 口径不一致会拿到假分数
（``load_template`` 返回 RGB，实测同类问题能把 1.0000 压到 0.87）。

| 锚点 | 区域（x,y,w,h） | 阈值 | 本路线正例最低 | 本路线负例最高 | **全库最高** |
|---|---|---|---|---|---|
| ``forest_row`` | (1650,280,280,70) | 0.80 | 0.9999 | 0.2411 | **0.3569** |
| ``forest_title`` | (60,55,300,95) | 0.80 | 1.0000 | 0.3806 | 0.6496 |
| ``claim_text`` | (1470,418,430,400) | 0.80 | **0.9744** | 0.5498 | 0.4157 |
| ``popup_close`` | (840,800,300,70) | 0.80 | 1.0000 | 0.2310 | ⚠️ **0.9999（不排他）** |

### 首页排他依据

短标题「圣域」在重复刷图 stage_3_7 的「圣域最深处」可达0.9784，不能授权主页。
采用独立精灵之森行 forest_row，跨库最高0.3569。

### ⚠️ ``popup_close`` 故意不排他：「点击关闭」是游戏通用控件

全库扫描里，``epic7_hero/reward_popup.png`` 与骑士团捐赠的两张「获得奖励」弹窗
都是 **0.9999** —— 它们是**同一个控件**（游戏的通用奖励弹窗底部固定写「点击关闭」）。

该关闭控件不排他；只在已确认路线上下文中按覆盖层顺序处理，
不得把通用关闭文字视作跨路线奖励或业务成功的证明。

### 判定顺序：弹窗必须排在最前

弹窗**盖在**精灵之森页上、只是把底页压暗。实测弹窗开着时 ``forest_title`` 仍然
**0.9998**（≥0.80）—— 也就是说只靠 ``forest_title`` 分不出「弹窗开着」和「弹窗关着」。
所以 ``_PAGES`` 必须把 ``sanctuary.claim_popup`` 排在 ``sanctuary.forest`` **之前**
（真正的判定顺序在 ``games/epic7/sanctuary.py`` 的 ``_PAGE_STATES``，两处必须一致）。

⚠️ 顺带一个有用的副作用：弹窗开着时 ``claim_text`` 只有 **0.5498**（底页被压暗）
⇒ 即使顺序写错了、把弹窗判成精灵之森页，也不会误点「领取奖励」。

## 照料按钮：位置及可用态

实测位置：亮绿药丸 **x1604 y871 w247 h43**（中心 1727, 892），在第三行
「魔罗戈拉种植地」药丸下方偏右；**旁边（同一行左边）有一个计时器**：

| 帧 | 三行状态 | 计时器 | 照料按钮 |
|---|---|---|---|
| ``now0930``（2026-09-30 上午） | 三行全在倒计时 | ``00:00:00`` | **亮**（绿药丸 + 左上红点） |
| ``claim__00``（2026-09-29 晚） | 第 1/2 行可领 | ``00:22:10`` | 灰（暗药丸、无红点） |

⇒ 那是**冷却计时**：到 00:00:00 就是可照料。``(1/3)`` 数字**两态都是 1/3**
（实测），所以它**不是**可用信号 —— 也正因如此，模板按纪律把数字与红点**都切掉**。

### 照料亮灰判据

按钮半透明且受昼夜背景影响；亮/灰均值113.8/56.6，
同状态背景参照变化42.3，不能用整块均值证明可点。
采用文字自身近白占比。

``TM_CCOEFF_NORMED`` 是**对比度归一化**的 ⇒ 对「形状一样、明度不同」的差别
**天然失明**（实测两态都 0.95~1.00，分不出来）。但文字**自身的颜色**是状态给的：

| 状态 | 「照料」文字峰值灰度 | 框内 >235 的像素占比 | 均值 |
|---|---|---|---|
| 亮（可照料） | **255**（纯白，饱和） | **15.92%** | 113.8 |
| 灰（冷却中） | **147**（灰） | **0.00%** | 56.6 |

⇒ 判据 = **框内近白像素占比**（``CARE_TEXT_WHITE_LEVEL`` / ``CARE_TEXT_WHITE_MIN_RATIO``）。
它与背景昼夜无关（说的是文字自己白不白），全库 293 张夹具扫下来**只有森林页亮态那一帧**
给出非零占比（其余 292 张全 0.00%）。

### 验收边界

照料亮态标定仅1帧 now0930，灰态10+帧；不据此推定双端覆盖。
照料后的实际覆盖层及转场仍待现行候选复验，见维护手册与 TODO。
"""

from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.battle_supervisor import valid_game_frame_content
from auto_game_unified.core.matcher import (
    InvalidVisualMeasurement, Match, scan_repeated_with_fallback,
    scan_unique_template,
)
from auto_game_unified.core.recognition_trace import trace_reference_window
from auto_game_unified.core.visual_geometry import gray_fraction_above

from auto_game_unified.core.visual_evidence import VisualKind
from auto_game_unified.games.epic7.shared_text import read_text_backed_atom, scan_repeated_by_literal
from .common import AtomEvidence, EvidenceProfile, PageEvidence

REFERENCE_SIZE = (1982, 1132)

DEFAULT_THRESHOLD = 0.80

REGIONS = {
    # 圣域主页右侧第一行「精灵之森」。**身兼两职**：该页的页面判据 + 进入精灵之森页的点击目标。
    # ⚠️ 区域罩住三行入口的纵向范围（后续「欧勒毕斯之心」「炼金术师之塔」两条路线可复用本锚点，
    # 届时按各自的行再各裁一张）。本轮只认第一行，见 ``FOREST_ROW_Y``。
    "forest_row": (1650, 280, 280, 70),
    # 精灵之森页左上标题。
    "forest_title": (60, 55, 300, 95),
    # 三行材料「领取奖励」的整条带子。y 从 418 起（第 1 行文字带 430..461 之上留 12px），
    # 到 818 止（第 3 行文字带 776..807 之下留 11px）。
    "claim_text": (1470, 418, 430, 400),
    # 领取完成弹窗底部「点击关闭」。
    "popup_close": (840, 800, 300, 70),
    # 第三行「魔罗戈拉种植地」右下方的「照料」按钮：**区域罩住整颗药丸 + 余量**。
    # ⚠️ 它只当「这颗按钮在不在」的锚点；**「能不能点」另有一道判据**（近白占比），
    # 因为冷却中它仍然是同一颗按钮、只有变暗 —— 见 ``CARE_TEXT_WHITE_MIN_RATIO``。
    "care_text": (1540, 840, 400, 110),
}

THRESHOLDS = {key: DEFAULT_THRESHOLD for key in REGIONS}

_TEMPLATE_PATHS = {key: f"{key}.png" for key in REGIONS}

_PAGES = (
    # ⚠️ 弹窗必须排在 forest **之前**：它盖在精灵之森页上，而 forest_title 在弹窗下
    # 仍然命中（实测 0.9998），顺序反了会把弹窗那一帧判成精灵之森页。
    PageEvidence("sanctuary.claim_popup", required=("popup_close",)),
    PageEvidence("sanctuary.forest", required=("forest_title",), forbidden=("popup_close",)),
    # 圣域主页：**锚点在右侧第一行上，不在标题上**（标题「圣域」不排他，见模块 docstring）。
    PageEvidence("sanctuary.home", required=("forest_row",), forbidden=("popup_close", "forest_title")),
)

# ⚠️ 这里**故意不放**「页面键 -> 中文名」的对照表：日志用的页面名由
# ``games/epic7/sanctuary.py::STATE_LABELS`` 独家所有，状态机的 ``source_page`` /
# ``target_pages`` 全部从它派生（``state_label``）。主循环的转场对账只做**字符串相等**，
# 两处各留一张表迟早会漂移 —— 漂移的表现是「转场永远验收不通过」而不是报错。

# ---- 三行材料的行中心（基准画布 y）------------------------------------------------
#
# 由「领取奖励」文字带的实测值推出（第 1/2/3 行文字带中心 445 / 618.5 / 791）。
#
# ⚠️ 这是**归行用的名义中心**，不是模板命中框中心的逐像素值：模板裁的是第 1 行
# 430..461 那 31px，命中框中心实测 445 / **619** / …（第 2 行比名义值多 1px，
# 是「文字带中心 618.5 取整方向」与「模板边框」的差异）。差 1px 无所谓，
# 因为归行容差是 80（见 ``CLAIM_ROW_TOLERANCE``），而**点击点一律用模板命中的
# ``match.center``，不用这里的值** —— 这里只服务于日志里的「第几行」。
#
# ⚠️ 这三行**位置固定、不会重排**（与骑士团捐赠的支援列表不同 —— 那个每支援一次
# 就重排、只能每轮重新认）。所以按 y 归行是安全的，日志里也据此写出「第 N 行」。
CLAIM_ROW_CENTERS = (445, 618, 791)
# 「这个命中属于哪一行」的纵向容差。取 80（< 行距 173 的一半 86.5），
# 既不会把相邻行并进来，也容得下模板自身的纵向浮动。
CLAIM_ROW_TOLERANCE = 80
# ``find_all_templates`` 的非极大值抑制半径（基准画布像素）。
# 模板 110×31、行距 173 ⇒ 60 既不会把同一次命中报两次，也不会把相邻两行并成一个。
CLAIM_MIN_GAP = 60

# ---- 可领行的身份判据 ------------------------------------------------------------
#
# 像素给位置、按钮文字给身份：没过阈的候选要读出「领取奖励」才算这一行。
#
# 候选门槛 **0.70** 由全目录夹具实测定（``epic7_sanctuary`` 19 张，0.40 起扫）：
# - 真行：0.9733 ~ 1.0000，全部读出「领取奖励」（OCR 置信度 0.795~0.797）；
# - 非本行最高：**0.550**（``popup_penguin``，弹窗把底页压暗），读不出字；
# - 其余噪声 0.242 ~ 0.355。
# ⇒ 0.70 对噪声余量 0.15、对真行余量 0.27。**改这个数前先重跑那个扫描。**
CLAIM_ROW_LABEL = "领取奖励"
CLAIM_CANDIDATE_PROBE = 0.70

CLAIM_ROW_NAMES = ("第1行·企鹅巢穴", "第2行·精灵之泉", "第3行·魔罗戈拉种植地")

# ---- 「照料」按钮的可用判据 --------------------------------------------------------
#
# ⚠️ 为什么不用「按钮区域平均灰度 ≥ 某值」：实测亮 113.8 / 灰 56.6 看着能分，但圣域是
# 3D 昼夜场景、药丸半透明，同状态参照物（第 3 行药丸）自己就随背景差了 42.3 ⇒
# 那 57 点里背景能解释 42 点。**绝对亮度会把「白天 + 冷却中」误判成可点**，
# 而那是会真点下去的。完整推导见模块 docstring「照料按钮」一节。
#
# 改用「文字自己白不白」：亮态文字纯白（峰值 255，饱和），灰态是灰的（峰值 147）。
# 与 ``care_text`` 模板**同一块框**（x1622..1750 / y871..914，= x,y,w,h）；
# 模板切片见 ``runtime_logs/_sanctuary_cut_templates.py``。
CARE_BOX = (1622, 871, 128, 43)
CARE_TEXT_WHITE_LEVEL = 235
# 实测：亮 15.92% / 灰 0.00%（全库 293 张夹具里只有森林页亮态那一帧非零）。
CARE_TEXT_WHITE_MIN_RATIO = 0.02


SANCTUARY_FOREST_ROW = AtomEvidence(
    key="forest_row",
    template_path=_TEMPLATE_PATHS["forest_row"],
    region=REGIONS["forest_row"],
    threshold=THRESHOLDS["forest_row"],
    reference_size=REFERENCE_SIZE,
    visual_kind=VisualKind.TEXT,
    text_fallback=True,
    title_literal="精灵之森",
    prefer_content_view=True,
)


def sanctuary_home_score_content(render: np.ndarray, forest_row: np.ndarray) -> float | None:
    """原图上的主页锚点分数。未命中仅表示未知，不能据此授权输入或排除覆盖层。"""
    if not valid_game_frame_content(render):
        return None
    # 右端 10 列属于画布补边。只读可见部分，保留原尺寸模板及同位置文字佐证。
    visible = frame_geometry.clip_legacy_region_to_render(SANCTUARY_FOREST_ROW.region)
    if visible is None:
        return None
    atom = replace(
        SANCTUARY_FOREST_ROW, region=visible, reference_size=frame_geometry.RENDER_SIZE,
        prefer_content_view=False,
    )
    match = read_text_backed_atom(render, atom, forest_row).candidate
    return match.score if match is not None else None


# 圣域收菜与企鹅购买共用唯一森林标题证据；PC 同帧共享0.9339，独立裁图低通0.7966。
SANCTUARY_FOREST_TITLE = AtomEvidence(
    key="forest_title",
    template_path=_TEMPLATE_PATHS["forest_title"],
    region=REGIONS["forest_title"],
    threshold=THRESHOLDS["forest_title"],
    reference_size=REFERENCE_SIZE,
    visual_kind=VisualKind.TEXT,
    text_fallback=True,
    prefer_content_view=True,
)


_VISUAL_KINDS = {
    "forest_title": VisualKind.TEXT,
    "claim_text": VisualKind.TEXT,
    "popup_close": VisualKind.TEXT,
    "care_text": VisualKind.COMPOSITE,
}

_TEXT_FALLBACK_ATOMS = frozenset({
    "forest_title",
    "claim_text",
    "popup_close",
})


def build_sanctuary_evidence(template_dir: Path) -> EvidenceProfile:
    atoms = {
        key: SANCTUARY_FOREST_ROW if key == "forest_row"
        else SANCTUARY_FOREST_TITLE if key == "forest_title"
        else AtomEvidence(
            key=key,
            template_path=relative_path,
            region=REGIONS[key],
            threshold=THRESHOLDS[key],
            reference_size=REFERENCE_SIZE,
            cardinality="repeated" if key == "claim_text" else "single",
            visual_kind=_VISUAL_KINDS[key],
            text_fallback=key in _TEXT_FALLBACK_ATOMS,
            prefer_content_view=key == "popup_close",
        )
        for key, relative_path in _TEMPLATE_PATHS.items()
    }
    return EvidenceProfile(
        atoms=atoms,
        pages=_PAGES,
        config_path=str(Path(__file__).resolve()),
        template_root=template_dir,
        strict_native=True,
    )


def claim_row_label(y: int) -> str:
    """把一个命中点 / 点击点的画布 y 归到「第几行」，用于日志。"""
    index = min(
        range(len(CLAIM_ROW_CENTERS)),
        key=lambda i: abs(CLAIM_ROW_CENTERS[i] - y),
    )
    return CLAIM_ROW_NAMES[index]


def claimable_rows(
    screen: np.ndarray,
    template: np.ndarray,
    *,
    region: tuple[int, int, int, int] = REGIONS["claim_text"],
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    threshold: float = DEFAULT_THRESHOLD,
    content_pixels: bool = False,
) -> list[Match]:
    """精灵之森页上**所有**还能领的行，按**从上到下**排序（业务上就是人点过去的顺序）。

    为什么不能只用 ``find_template``（永远只给最高分那一个）：
    一屏可能同时有两三行可领，而业务要一行一行点过去；而且各行的分数只差
    0.001~0.01、帧间还会抖动（实测第 1/2 行在 0.9733~1.0000 之间互相反超），
    按分数排会**在几行之间来回跳**。所以这里按 y 排序 —— 位置是恒定的。

    ⚠️ 返回的是**点击点**（模板命中框中心），直接可用于 ``runtime.click``。

    像素未过阈的候选须读出「领取奖励」才能确认身份。无法确认时抛
    ``InvalidVisualMeasurement``，由路线停止并留证，不视为没有可领奖励。
    """
    if content_pixels:
        if reference_size != REFERENCE_SIZE or region != REGIONS["claim_text"]:
            raise ValueError("original claim rows require the registered search window")
        with trace_reference_window(screen, screen, region) as patch:
            size = (patch.shape[1], patch.shape[0])
            return _measure_claimable_rows(patch, template, (0, 0, *size), size, threshold, region[:2])
    return _measure_claimable_rows(screen, template, region, reference_size, threshold, (0, 0))


def _measure_claimable_rows(
    screen: np.ndarray, template: np.ndarray, region: tuple[int, int, int, int],
    reference_size: tuple[int, int], threshold: float, origin: tuple[int, int],
) -> list[Match]:
    def at_reference(match: Match) -> Match:
        x, y = match.center
        return replace(match, center=(x + origin[0], y + origin[1])) if origin != (0, 0) else match

    measured = scan_repeated_with_fallback(
        "claim_text", screen, template, threshold, region=region,
        reference_size=reference_size,
        min_gap=CLAIM_MIN_GAP, max_matches=len(CLAIM_ROW_CENTERS), text=True,
        prefer_content_view=True,
    )
    if measured.rejection is not None:
        raise InvalidVisualMeasurement(f"Claim rows: {measured.rejection}")
    rows = scan_repeated_by_literal(
        screen, template, region=region, reference_size=reference_size,
        passed=measured.matches, probe_threshold=CLAIM_CANDIDATE_PROBE,
        min_gap=CLAIM_MIN_GAP, accept=CLAIM_ROW_LABEL,
        max_matches=len(CLAIM_ROW_CENTERS), prefer_content_view=True,
    )
    if rows.rejection is not None:
        raise InvalidVisualMeasurement(f"Claim rows: {rows.rejection}")
    if rows.unconfirmed:
        where = "、".join(f"{at_reference(match).center} 分 {match.score:.2f}" for match in rows.unconfirmed[:3])
        raise InvalidVisualMeasurement(
            f"圣域可领行身份未确认 {len(rows.unconfirmed)} 处（{where}）："
            "既不点也不当作没有，停止留证"
        )
    return sorted(map(at_reference, rows.candidates), key=lambda match: (match.center[1], match.center[0]))


def find_claim_row(
    screen: np.ndarray,
    template: np.ndarray,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    threshold: float = DEFAULT_THRESHOLD,
) -> Match | None:
    """只要**最上面那一行**可领的（``claimable_rows`` 的便捷包装）。"""
    rows = claimable_rows(
        screen,
        template,
        reference_size=reference_size,
        threshold=threshold,
    )
    return rows[0] if rows else None


def locate(
    screen: np.ndarray,
    template: np.ndarray,
    key: str,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    threshold: float | None = None,
) -> Match | None:
    """按 ``REGIONS[key]`` 定位一个单点锚点（页面判据 / 点击目标）。"""
    limit = THRESHOLDS[key] if threshold is None else threshold
    scan = scan_unique_template(
        screen, template, limit, region=REGIONS[key], reference_size=reference_size,
    )
    if scan.rejection is not None:
        raise InvalidVisualMeasurement(f"{key}: {scan.rejection}")
    return scan.best if scan.best is not None and scan.best.score >= limit else None


# ---- 「照料」按钮：在不在 + 能不能点 ------------------------------------------------


@dataclass(frozen=True)
class CareProbe:
    """某一帧上「照料」按钮的实测结果。

    ``match`` 是按钮的存在性（模板命中框，命中了就直接拿它的中心当点击点）；
    ``white_ratio`` 是「文字是不是白的」——**能不能点由它决定，不由模板分决定**
    （模板分是对比度归一化的，两态都 0.95~1.00，分不出来）。
    """

    match: Match | None
    white_ratio: float
    white_min: float = CARE_TEXT_WHITE_MIN_RATIO

    @property
    def present(self) -> bool:
        """按钮在不在（不看亮灰）。"""
        return self.match is not None

    @property
    def ready(self) -> bool:
        """能不能点：按钮在 **且** 文字是白的（不在冷却中）。"""
        return self.match is not None and self.white_ratio >= self.white_min


def care_text_white_ratio(
    screen: np.ndarray,
    *,
    box: tuple[int, int, int, int] = CARE_BOX,
    level: int = CARE_TEXT_WHITE_LEVEL,
    reference_size: tuple[int, int] | None = REFERENCE_SIZE,
) -> float:
    """「照料」按钮框内**近白像素的占比**（0.0~1.0）。亮态 ≈0.16、冷却中 0.0。"""
    ratio = gray_fraction_above(screen, box, level=level, reference_size=reference_size)
    if ratio is None:
        raise InvalidVisualMeasurement("Care text region not fully observed")
    return ratio


def probe_care(
    screen: np.ndarray,
    template: np.ndarray,
    *,
    region: tuple[int, int, int, int] | None = None,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    threshold: float = DEFAULT_THRESHOLD,
    white_min: float = CARE_TEXT_WHITE_MIN_RATIO,
    box: tuple[int, int, int, int] = CARE_BOX,
) -> CareProbe:
    """一帧上量全「照料」按钮：有没有 + 能不能点。"""
    search = REGIONS["care_text"] if region is None else region
    legacy_dy = 0
    if reference_size == frame_geometry.REFERENCE_SIZE:
        search_content = frame_geometry.clip_legacy_region_to_render(search)
        box_content = frame_geometry.clip_legacy_region_to_render(box)
        if (search_content is not None and search_content[2:] == search[2:]
                and box_content is not None and box_content[2:] == box[2:]):
            try:
                content = frame_geometry.render_view(screen)
            except ValueError:
                pass
            else:
                legacy_dy = search[1] - search_content[1]
                screen, search, box = content, search_content, box_content
                reference_size = frame_geometry.RENDER_SIZE
    scan = scan_unique_template(
        screen, template, threshold, region=search, reference_size=reference_size,
    )
    if scan.rejection is not None:
        raise InvalidVisualMeasurement(f"Care button: {scan.rejection}")
    match = scan.best if scan.best is not None and scan.best.score >= threshold else None
    if match is not None and legacy_dy:
        x, y = match.center
        match = replace(match, center=(x, y + legacy_dy))
    ratio = care_text_white_ratio(screen, box=box, reference_size=reference_size)
    return CareProbe(match=match, white_ratio=ratio, white_min=white_min)


def probe_care_content(render: np.ndarray, template: np.ndarray) -> CareProbe:
    """Measure the same physical care control and return the route's reference point."""
    region = REGIONS["care_text"]
    left, top = region[:2]
    bx, by, bw, bh = CARE_BOX
    with trace_reference_window(render, render, region) as patch:
        size = (patch.shape[1], patch.shape[0])
        result = probe_care(patch, template, region=(0, 0, *size), reference_size=size,
                            box=(bx - left, by - top, bw, bh))
    if result.match is None:
        return result
    x, y = result.match.center
    return replace(result, match=replace(result.match, center=(left + x, top + y)))
