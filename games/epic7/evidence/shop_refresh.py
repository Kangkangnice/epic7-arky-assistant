"""Visual evidence for the simulator secret-shop refresh route."""

from dataclasses import dataclass, replace
from enum import Enum
from hashlib import sha1
import math
from pathlib import Path
from typing import Mapping

import cv2
import numpy as np

from auto_game_unified.core.frame_geometry import (
    ContentSearchRegion,
    RENDER_SIZE,
    crop_at_content_region,
    render_view,
    require_render_frame,
    LEGACY_TOP,
    REFERENCE_SIZE,
)
from auto_game_unified.core.matcher import (
    MATCH_MODE_RAW,
    MATCH_MODE_WHITE_MASK,
    InvalidVisualMeasurement,
    Match,
    find_best_template,
    load_template,
    scan_competing_templates,
)
from auto_game_unified.core.recognition_trace import trace_content_search
from auto_game_unified.core.visual_evidence import VisualKind
from auto_game_unified.games.epic7.shared_text import find_exact_content_text, find_exact_text

from .common import AtomEvidence, EvidenceProfile, PageEvidence


ITEM_THRESHOLD = 0.75


def _peaks_key(
    search: np.ndarray,
    covenant: np.ndarray,
    mystic: np.ndarray,
    friendship: np.ndarray,
) -> bytes:
    """(搜索区, 三个候选模板) 的内容指纹，只给 ``_target_peaks`` 的缓存用。

    ⚠️ 形状必须一起进指纹：只喂 ``tobytes()`` 的话 2x3 与 3x2 会撞成同一个键。
    ⚠️ **每个模板都要进指纹**：少喂一张，换掉那张图之后缓存不会失效 ——
    会拿旧模板算出来的峰值当新结果用（静默用错判据）。
    """
    digest = sha1()
    digest.update(
        f"{search.shape}|{covenant.shape}|{mystic.shape}|{friendship.shape}".encode()
    )
    digest.update(search.tobytes())
    digest.update(covenant.tobytes())
    digest.update(mystic.tobytes())
    digest.update(friendship.tobytes())
    return digest.digest()
ITEM_SCORE_MARGIN = 0.05
# 列表指纹：64×64 DCT 的低 16×16 系数，共 256 位，兼顾整体布局与商品变化。
LIST_FINGERPRINT_RESOLUTION = 64
LIST_FINGERPRINT_BLOCK = 16
LIST_FINGERPRINT_BITS = LIST_FINGERPRINT_BLOCK * LIST_FINGERPRINT_BLOCK
# 实测换列表 100~132 位（39%~52%），同列表静帧 8~26 位、同批买掉一行 40~42 位。
# 取 25% 作为阈值，两侧各留约 1.5 倍余量。
LIST_FINGERPRINT_CHANGE_BITS = LIST_FINGERPRINT_BITS // 4
SHOP_LIST_CONTENT_REGION = (650, 88, 1270, 992)
# The runner's historical motion rectangle ends 52 content pixels above the hash.
SHOP_SCROLL_MOTION_REGION = (650, 88, 1270, 940)

# 整体指纹在同布局换货时可能仅差 60 位（阈值 64），画面差 6.68 也小于单行购入的 7.10。
# 逐行指纹补足整体指纹的盲区，每行独立计算 256 位 DCT。
# 标定（七行距离）：静帧 4/4/0/4/4/6/16；誓约购入 26/12/4/44/28/2/22；
# 神秘购入 24/4/34/28/6/4/6；整批换货 56/28/76/34/50/56/40。
# 至少 3 行距离 ≥48 且总和 ≥240 才确认换货；单行购入总和 138/106，换货 340。
# 双条件用于防止多行购买被当成刷新，避免重复支付。
LIST_ROW_COUNT = 7
# 只取「图标 + 商品名」那一段（x 650~1500），右侧的价格/按钮列不进来：
# 买入时那一列会从绿变灰，把它算进来反而会抬高「买掉一行」的分数。
LIST_ROW_CONTENT_REGION = (650, 88, 850, 940)  # 画面内 x, y, 宽, 高
ROW_FINGERPRINT_RESOLUTION = 64
ROW_FINGERPRINT_BLOCK = 16
ROW_FINGERPRINT_BITS = ROW_FINGERPRINT_BLOCK * ROW_FINGERPRINT_BLOCK
ROW_FINGERPRINT_CHANGE_BITS = 48
ROW_FINGERPRINT_CHANGED_ROWS = 3
ROW_FINGERPRINT_TOTAL_BITS = 240
# Live spending stays disabled until both target types have current-client row
# and purchase-price fixtures. Both target transactions are now verified.
MYSTIC_TRANSACTION_VERIFIED = True
COVENANT_TRANSACTION_VERIFIED = True
LIVE_TRANSACTIONS_VERIFIED = bool(
    MYSTIC_TRANSACTION_VERIFIED and COVENANT_TRANSACTION_VERIFIED
)


class ShopItemKind(Enum):
    COVENANT = "covenant"
    MYSTIC = "mystic"
    # 友情点数图标与迷宫流浪商人共享，标定分数分别为 1.0000 / 0.9966。
    FRIENDSHIP = "friendship"
    OTHER = "other"
    UNKNOWN = "unknown"


# 固定商品报价的唯一来源：观察器用于核对确认页，Runner 用于记账。
PURCHASE_PRICES: dict[ShopItemKind, int] = {
    ShopItemKind.COVENANT: 184_000,
    ShopItemKind.MYSTIC: 280_000,
    ShopItemKind.FRIENDSHIP: 18_000,
}

# 每个商品种类对应的「价格条」证据原子：弹窗上先认出商品图标，再用价格条确认一次，
# 两个都对得上才敢点确认（真实花钱，不许只凭图标）。
_PRICE_ATOM_BY_KIND: dict[ShopItemKind, str] = {
    ShopItemKind.COVENANT: "covenant_price_current",
    ShopItemKind.MYSTIC: "mystic_price_current",
    ShopItemKind.FRIENDSHIP: "friendship_price_current",
}


class ShopPage(Enum):
    SHOP = "shop"
    PURCHASE_CONFIRM = "purchase_confirm"
    REFRESH_CONFIRM = "refresh_confirm"
    GOLD_SHORTAGE = "gold_shortage"
    SKYSTONE_SHORTAGE = "skystone_shortage"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ShopRowObservation:
    kind: ShopItemKind
    item_center: tuple[int, int]
    buy_point: tuple[int, int] | None
    item_score: float
    alternate_score: float
    row_key: str
    sold_out: bool = False


@dataclass(frozen=True)
class ShopObservation:
    page: ShopPage
    rows: tuple[ShopRowObservation, ...] = ()
    refresh_point: tuple[int, int] | None = None
    confirm_point: tuple[int, int] | None = None
    cancel_point: tuple[int, int] | None = None
    purchase_kind: ShopItemKind = ShopItemKind.UNKNOWN
    purchase_price: int | None = None
    refresh_price: int | None = None
    list_fingerprint: str = ""
    # 逐行指纹补足整体指纹对相同布局商品变化的识别盲区。
    row_fingerprints: tuple[str, ...] = ()
    scores: Mapping[str, float] | None = None
    # Only true if the bright-title check passed on the very same shelf image.
    shelf_readability_verified: bool = False
    # 商店版面相位：top/bottom 为已标定的两种排列；None 表示无法确认排列。
    layout: str | None = None
    # 四个顶部/五个底部固定槽位都有可买或售罄按钮；供转场回执使用。
    complete_layout: str | None = None


# 同行购买按钮采用白掩膜与独立阈值，不复用原样模板阈值 0.86。
# 可买正例：模拟器 27 张最低 0.7965，PC 4 张最低 0.8458；售罄及弹窗遮挡反例均为 0。
# 原样模板对售罄按钮可达 0.8608，对压暗弹窗底层按钮可达 0.97。
# 售罄数字受鼠标指针遮挡时原样得分 0.7313，去除遮挡后 0.9288。
# 白掩膜阈值 0.70，以分离亮字和压暗按钮；不可用它单独证明扣款成功。
ROW_BUY_WHITE_THRESHOLD = 0.70

# 商店标题白掩膜用于识别不可读帧，不能单独证明购买结果。
# 标定：正常商店 0.843~1.000（6 张），模拟器 0.745，近黑帧 0.275。
# 近黑帧灰度中位数 8、均值 15.8，按钮区最高 77、纯白像素 0。
# 阈值 0.60；低于阈值时不对商品或购买按钮作业务结论。
READABLE_TITLE_SCORE = 0.60

# 双端秘密商店专用：右侧绿色按钮纵向相位区分已标定的顶/底版面。
# 标定（1920x1080 原图坐标，绿色按钮带中心）：顶部 274/490/708/926
# （PC 280/492/704/916），底部 166/382/600/818/1036；行距 217，两组相差 108。
# 只看通用按钮背景，不依赖目标商品，也不新增素材。
SHELF_ROW_PITCH = 217
SHELF_TOP_PHASE = 274 % SHELF_ROW_PITCH
SHELF_BOTTOM_PHASE = 166 % SHELF_ROW_PITCH
SHELF_PHASE_TOLERANCE = 22
SHELF_SLOTS = {
    "top": (274, 490, 708, 926),
    "bottom": (166, 382, 600, 818, 1036),
}


def _shelf_button_bands(screen: np.ndarray, *, content_pixels: bool) -> tuple[np.ndarray | None, list[int]]:
    if content_pixels:
        require_render_frame(screen)
        content = screen
    elif screen.shape[:2] == (RENDER_SIZE[1], RENDER_SIZE[0]):
        content = screen
    else:
        try:
            content = render_view(screen)
        except ValueError:
            return None, []
    roi = content[0:RENDER_SIZE[1], 1500:RENDER_SIZE[0]]
    r = roi[:, :, 0].astype(np.int16)
    g = roi[:, :, 1].astype(np.int16)
    b = roi[:, :, 2].astype(np.int16)
    green = (g > r + 18) & (g > b + 18) & (g > 80)
    counts = green.sum(axis=1)
    centers: list[int] = []
    start: int | None = None
    for y, count in enumerate(counts):
        if count >= 40 and start is None:
            start = y
        elif count < 40 and start is not None:
            if y - start >= 15:
                centers.append((start + y - 1) // 2)
            start = None
    if start is not None and len(counts) - start >= 15:
        centers.append((start + len(counts) - 1) // 2)
    return content, centers


def _shelf_phase(centers: list[int]) -> str | None:
    if len(centers) < 2 or any(
        b - a < SHELF_ROW_PITCH // 2
        for a, b in zip(centers, centers[1:], strict=False)
    ):
        return None
    # 售罄行没有绿色按钮，允许缺行；只要求所有可见按钮落在同一行相位上。
    phases = [y % SHELF_ROW_PITCH for y in centers]
    phase = round(float(np.median(phases)))
    if any(
        min(abs(value - phase), SHELF_ROW_PITCH - abs(value - phase))
        > SHELF_PHASE_TOLERANCE
        for value in phases
    ):
        return None
    if abs(phase - SHELF_TOP_PHASE) <= SHELF_PHASE_TOLERANCE:
        return "top"
    if abs(phase - SHELF_BOTTOM_PHASE) <= SHELF_PHASE_TOLERANCE:
        return "bottom"
    return None


def shelf_layout(screen: np.ndarray, *, content_pixels: bool = False) -> str | None:
    """已标定的绿色按钮相位；允许缺行，不能独立证明端点。"""
    _, centers = _shelf_button_bands(screen, content_pixels=content_pixels)
    return _shelf_phase(centers)


def _complete_shelf_layout(
    content: np.ndarray, centers: list[int], sold_template_mask: np.ndarray,
) -> str | None:
    """每个固定位置均有绿色购买按钮或原有黄色 0/1 售罄证据。"""
    for layout, slots in SHELF_SLOTS.items():
        # 正常绿色按钮必须全部落在该版面固定槽位；拒绝额外/中段按钮。
        if any(not any(abs(center - slot) <= SHELF_PHASE_TOLERANCE for slot in slots)
               for center in centers):
            continue
        complete = True
        for slot in slots:
            if any(abs(center - slot) <= SHELF_PHASE_TOLERANCE for center in centers):
                continue
            # 售罄 0/1 在绿条中心上方；沿用现有掩膜及阈值，仅在固定槽位匹配。
            # 1920x1080 原图：库存框 x≈1662；模板为 125×80。
            patch = yellow_mask(content[slot - 90:slot + 35, 1575:1755])
            height, width = patch.shape
            match = find_best_template(
                patch, sold_template_mask, (0, 0, width, height), (width, height),
            )
            if match is None or match.score < SOLD_OUT_THRESHOLD:
                complete = False
                break
        if complete:
            return layout
    return None


def yellow_mask(image: np.ndarray) -> np.ndarray:
    """提取黄色售罄文字，分离白色可买数字及快捷键提示。

    标定：受空格提示/鼠标遮挡的售罄数字原样 0.5818/0.7313，
    黄色掩膜 0.8590/0.8975；可买 1/1 为 0.5730~0.5744。
    售罄判据阈值见 ``SOLD_OUT_THRESHOLD``。
    """
    hsv = cv2.cvtColor(image, cv2.COLOR_RGB2HSV)
    return (
        (hsv[:, :, 0] >= 15)
        & (hsv[:, :, 0] <= 50)
        & (hsv[:, :, 1] >= 60)
        & (hsv[:, :, 2] >= 60)
    ).astype(np.uint8) * 255


# 售罄 0/1 的黄色掩膜得分阈值：秘密商店与迷宫流浪商人共用同一个控件和模板。
SOLD_OUT_THRESHOLD = 0.72

CONTENT_REGIONS = {
    # 菜单随账号进度移动：商店中心约 (82,521)/(82,428)，扫描整条菜单带。
    # 窄区域 (0,430,220,230) 会截断后者，标定仅 0.2738。
    "lobby_shop_entry": (0, 198, 240, 700),
    "shop_title": (0, 0, 500, 130),
    "refresh_button_3": (0, 878, 650, 202),
    "buy_button": (1500, 88, 420, 992),
    "purchase_title": (700, 158, 600, 180),
    "purchase_cancel": (500, 638, 500, 250),
    "purchase_action": (1000, 638, 500, 250),
    "refresh_prompt": (650, 378, 700, 230),
    "refresh_cancel": (500, 598, 550, 260),
    "refresh_confirm": (900, 598, 550, 260),
    "covenant_candidate": (650, 88, 380, 992),
    "mystic_candidate": (650, 88, 380, 992),
    "friendship_candidate": (650, 88, 380, 992),
    "mystic_price_current": (850, 668, 400, 180),
    "covenant_price_current": (850, 668, 400, 180),
    # 友情点数与书签价格条共用位置和金币图标，按完整报价区分。
    "friendship_price_current": (850, 668, 400, 180),
    "sold_out_0_of_1_current": (1500, 88, 420, 992),
}

# Historical replays and the old lobby menu reader use the archived origin.
REGIONS = {key: (x, y + LEGACY_TOP, w, h) for key, (x, y, w, h) in CONTENT_REGIONS.items()}


THRESHOLDS = {
    "lobby_shop_entry": 0.82,
    "shop_title": 0.88,
    "refresh_button_3": 0.82,
    "buy_button": 0.86,
    "purchase_title": 0.90,
    "purchase_cancel": 0.88,
    "purchase_action": 0.88,
    "refresh_prompt": 0.90,
    "refresh_cancel": 0.88,
    "refresh_confirm": 0.88,
    "covenant_candidate": ITEM_THRESHOLD,
    "mystic_candidate": ITEM_THRESHOLD,
    "friendship_candidate": ITEM_THRESHOLD,
    "mystic_price_current": 0.92,
    "covenant_price_current": 0.92,
    "friendship_price_current": 0.92,
    # ⚠️ 这颗锚点**只按黄色掩膜口径**比对（消费者是 `_sold_for_row` 与迷宫商店），
    # 0.72 也只在这个口径下成立：原样口径下售罄行是 0.58~0.73（被「空格」标签
    # 或鼠标箭头盖住），可买行 0.68 —— 两档贴在一起，原样口径没有安全阈值可用。
    "sold_out_0_of_1_current": SOLD_OUT_THRESHOLD,
}


_VISUAL_KINDS = {
    "lobby_shop_entry": VisualKind.ICON,
    "shop_title": VisualKind.TEXT,
    "refresh_button_3": VisualKind.COMPOSITE,
    "buy_button": VisualKind.COMPOSITE,
    "purchase_title": VisualKind.TEXT,
    "purchase_cancel": VisualKind.TEXT,
    "purchase_action": VisualKind.TEXT,
    "refresh_prompt": VisualKind.TEXT,
    "refresh_cancel": VisualKind.TEXT,
    "refresh_confirm": VisualKind.TEXT,
    "covenant_candidate": VisualKind.ICON,
    "mystic_candidate": VisualKind.ICON,
    "friendship_candidate": VisualKind.ICON,
    "mystic_price_current": VisualKind.NUMERIC,
    "covenant_price_current": VisualKind.NUMERIC,
    "friendship_price_current": VisualKind.NUMERIC,
    "sold_out_0_of_1_current": VisualKind.NUMERIC,
}

# 显式登记可使用公共文字兜底的锚点；商店页另有私有形状与精确文字证据。
_TEXT_FALLBACK_ATOMS = frozenset({
    "shop_title",
    "purchase_title",
    "purchase_cancel",
    "purchase_action",
    "refresh_prompt",
    "refresh_cancel",
    "refresh_confirm",
})


def build_shop_refresh_evidence(template_root: Path) -> EvidenceProfile:
    atoms = {
        key: AtomEvidence(
            key=key,
            template_path=f"shop_refresh/{key}.png",
            region=REGIONS[key],
            threshold=THRESHOLDS[key],
            reference_size=REFERENCE_SIZE,
            visual_kind=_VISUAL_KINDS[key],
            text_fallback=key in _TEXT_FALLBACK_ATOMS,
        )
        for key in REGIONS
    }
    return EvidenceProfile(
        atoms=atoms,
        pages=(
            PageEvidence(
                "shop_refresh.shop",
                required=("shop_title", "refresh_button_3", "buy_button"),
                forbidden=("purchase_title", "refresh_prompt"),
            ),
            PageEvidence(
                "shop_refresh.purchase_confirm",
                required=("purchase_title", "purchase_cancel", "purchase_action"),
            ),
            PageEvidence(
                "shop_refresh.refresh_confirm",
                required=("refresh_prompt", "refresh_cancel", "refresh_confirm"),
            ),
        ),
        config_path=str(Path(__file__).resolve()),
        template_root=template_root,
    )


def classify_item_scores(
    covenant_score: float,
    mystic_score: float,
    friendship_score: float = 0.0,
    *,
    threshold: float = ITEM_THRESHOLD,
    margin: float = ITEM_SCORE_MARGIN,
) -> ShopItemKind:
    """三个候选里挑最高分那个；最高分不够、或冠军与亚军太近 ⇒ 不认。

    ⚠️ ``friendship_score`` 有默认值：老调用方（测试里的两两比较）不用改。
    但**生产路径必须传**，否则友情点数会被当成"两个都不像"的 ``OTHER``。
    """
    scores = {
        ShopItemKind.COVENANT: covenant_score,
        ShopItemKind.MYSTIC: mystic_score,
        ShopItemKind.FRIENDSHIP: friendship_score,
    }
    if not all(math.isfinite(score) for score in scores.values()):
        return ShopItemKind.UNKNOWN
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
    (best_kind, best), (_, second) = ranked[0], ranked[1]
    if best < threshold:
        return ShopItemKind.OTHER
    if best - second < margin:
        return ShopItemKind.UNKNOWN
    return best_kind


def same_shop_row(
    item_y: int, buy_y: int, *, min_delta: int = 15, max_delta: int = 75,
) -> bool:
    """购买按钮或 0/1 售罄标记必须位于图标下方固定间距内才算同行。

    实测 PC 与模拟器真实行：友情点数按钮 +33，誓约/神秘按钮 +50~51，售罄标记 +32；
    行距约 217 像素，上一行/下一行的控件不会落入 +15~+75。按钮在图标上方或
    间距 88 像素（购买完成提示层图标与首行按钮的错配）都不算同行。
    """
    delta = buy_y - item_y
    return min_delta <= delta <= max_delta


def shop_fingerprint_distance(left: str, right: str) -> int:
    if left == right:
        return 0
    try:
        if not left or len(left) != len(right):
            raise ValueError
        return (int(left, 16) ^ int(right, 16)).bit_count()
    except ValueError:
        # 无法比较时按「最大差异」处理：不可解释的指纹不得当成「列表没变」。
        return LIST_FINGERPRINT_BITS


def shop_row_fingerprints(screen: np.ndarray, *, content_pixels: bool = False) -> tuple[str, ...]:
    """把商品列表按固定行数切开，每行单独取一个 DCT 指纹。

    为什么整块指纹不够用、为什么阈值取这两个数，全写在 ``LIST_ROW_COUNT`` 上面
    那张实测表里。这里只强调一点：**行切分必须与抓帧时的滚动位置无关地保持稳定** ——
    判的是「同一轮刷新前后」两张图，滚动位置本来就不变，所以固定网格够用。
    """
    crop = (
        _raw_content_crop(screen, LIST_ROW_CONTENT_REGION) if content_pixels
        else crop_at_content_region(screen, LIST_ROW_CONTENT_REGION)[0]
    )
    if crop.size == 0:
        return ()
    step = crop.shape[0] // LIST_ROW_COUNT
    if step <= 0:
        return ()
    fingerprints: list[str] = []
    for index in range(LIST_ROW_COUNT):
        band = crop[index * step : (index + 1) * step]
        gray = cv2.cvtColor(band, cv2.COLOR_RGB2GRAY)
        reduced = cv2.resize(
            gray,
            (ROW_FINGERPRINT_RESOLUTION, ROW_FINGERPRINT_RESOLUTION),
            interpolation=cv2.INTER_AREA,
        )
        coefficients = cv2.dct(reduced.astype(np.float32))[
            :ROW_FINGERPRINT_BLOCK, :ROW_FINGERPRINT_BLOCK
        ].flatten()
        median = float(np.median(coefficients[1:]))
        bits = (coefficients > median).astype(np.uint8)
        fingerprints.append(np.packbits(bits).tobytes().hex())
    return tuple(fingerprints)


def list_fingerprint(
    screen: np.ndarray, region: tuple[int, int, int, int]
) -> str:
    """列表区域的 DCT 指纹：只判「列表变没变」，不证明滚动了多少。"""
    x, y, width, height = region
    return _list_fingerprint_pixels(screen[y : y + height, x : x + width])


def _list_fingerprint_pixels(crop: np.ndarray) -> str:
    gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
    reduced = cv2.resize(
        gray,
        (LIST_FINGERPRINT_RESOLUTION, LIST_FINGERPRINT_RESOLUTION),
        interpolation=cv2.INTER_AREA,
    )
    coefficients = cv2.dct(reduced.astype(np.float32))[
        :LIST_FINGERPRINT_BLOCK, :LIST_FINGERPRINT_BLOCK
    ].flatten()
    median = float(np.median(coefficients[1:]))
    bits = (coefficients > median).astype(np.uint8)
    return np.packbits(bits).tobytes().hex()


def content_list_fingerprint(
    legacy_frame: np.ndarray, region: tuple[int, int, int, int],
) -> str:
    """Hash a game-content rectangle without changing the runtime frame contract."""
    crop, _ = crop_at_content_region(legacy_frame, region)
    return _list_fingerprint_pixels(crop)


def _raw_content_crop(
    frame: np.ndarray, region: tuple[int, int, int, int],
) -> np.ndarray:
    require_render_frame(frame)
    x, y, width, height = region
    frame_width, frame_height = RENDER_SIZE
    if (
        min(x, y) < 0 or min(width, height) <= 0
        or x + width > frame_width or y + height > frame_height
    ):
        raise ValueError("list region must lie inside canonical game content")
    return frame[y:y + height, x:x + width]


def raw_list_fingerprint(
    frame: np.ndarray, region: tuple[int, int, int, int],
) -> str:
    """Hash exactly the content ROI; no padding, resampling of the frame, or fallback."""
    return _list_fingerprint_pixels(_raw_content_crop(frame, region))


def raw_shop_scroll_difference(before: np.ndarray, after: np.ndarray) -> float:
    """Compare the old runner's physical motion area in two native frames.

    Pixel difference alone does not prove a scroll or a list endpoint.
    """
    a = _raw_content_crop(before, SHOP_SCROLL_MOTION_REGION)
    b = _raw_content_crop(after, SHOP_SCROLL_MOTION_REGION)
    # Raw RGB is uint8: sum absolute channel differences without a full ROI buffer.
    return cv2.norm(a, b, cv2.NORM_L1) / a.size


def changed_shop_rows(
    left: tuple[str, ...], right: tuple[str, ...]
) -> tuple[int, int]:
    """返回（「变了」的行数, 各行距离的总和）。

    拿不到成对的逐行指纹（缺帧、长度不一致）时返回 ``(0, 0)`` ——
    这条只是**附加证据**，取不到就退回原来的整块指纹，不许凭它单方面宣布「换了」。
    """
    if not left or not right or len(left) != len(right):
        return 0, 0
    distances = [
        (int(first, 16) ^ int(second, 16)).bit_count()
        for first, second in zip(left, right, strict=False)
    ]
    return (
        sum(1 for value in distances if value >= ROW_FINGERPRINT_CHANGE_BITS),
        sum(distances),
    )


def _bounded_search(region: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    x, y, width, height = region
    return x, y, min(width, RENDER_SIZE[0] - x), min(height, RENDER_SIZE[1] - y)


def _reference_match(
    screen: np.ndarray, template: np.ndarray, region: tuple[int, int, int, int],
    reference_size: tuple[int, int], *, content_pixels: bool = False,
    mode: str = MATCH_MODE_RAW, sold_mask: bool = False,
) -> Match | None:
    if not content_pixels:
        return find_best_template(screen, template, region=region, reference_size=reference_size, mode=mode)
    if reference_size != RENDER_SIZE:
        raise ValueError("original shop observation requires its declared region references")
    x, y, width, height = _bounded_search(region)
    with trace_content_search(screen, ContentSearchRegion((x, y, width, height))) as patch:
        pixels = yellow_mask(patch) if sold_mask else patch
        match = find_best_template(pixels, template, (0, 0, width, height), (width, height), mode=mode)
    if match is None:
        return None
    return replace(match, center=(x + match.center[0], y + match.center[1]))


def _reference_text(
    screen: np.ndarray, region: tuple[int, int, int, int], literal: str,
    reference_size: tuple[int, int], *, content_pixels: bool,
    prefer_white_mask: bool = False,
) -> Match | None:
    if not content_pixels:
        return find_exact_text(screen, region, literal, reference_size)
    if reference_size != RENDER_SIZE:
        raise ValueError("original shop observation requires its declared region references")
    x, y, width, height = _bounded_search(region)
    with trace_content_search(screen, ContentSearchRegion((x, y, width, height))) as patch:
        match = find_exact_text(
            patch, (0, 0, width, height), literal, (width, height),
            prefer_white_mask=prefer_white_mask,
        )
    if match is None:
        return None
    return replace(match, center=(x + match.center[0], y + match.center[1]))


class ShopRefreshObserver:
    _ITEM_CONTENT_REGION = (650, 88, 380, 992)
    _LIST_CONTENT_REGION = SHOP_LIST_CONTENT_REGION

    def __init__(self, profile: EvidenceProfile, template_root: Path) -> None:
        self.profile = profile
        self.template_root = template_root
        self.shared_only = bool(getattr(template_root, "shared_only", False))
        # 实跑交易验证状态独立于素材来源；购买仍须核对确认页、品类、报价与确认点。
        self.live_transactions_verified = LIVE_TRANSACTIONS_VERIFIED
        self.templates = {
            key: load_template(str(template_root / atom.template_path))
            for key, atom in profile.atoms.items()
        }
        # 售罄标记 `0/1` 只按黄色掩膜比对（见 `yellow_mask` 的注释），模板侧同样预处理一次。
        self._sold_template_mask = yellow_mask(self.templates["sold_out_0_of_1_current"])
        # 可选备选购买按钮模板；未提供时仅使用共享主图。生产根目录为 templates/。
        # 按行渲染差异标定：同帧主图 0.9013/0.6718，备选图 0.5227/1.0000；
        # 另一样本主图 0.4195、备选 0.9715 @ (1729,842)，仅作候选差异依据。
        # 当前仓库未提供备选图，不因此放宽购买确认或按钮判据。
        buy_alt_path = template_root / "shop_refresh" / "buy_button_alt.png"
        self._buy_alt = (
            load_template(str(buy_alt_path)) if buy_alt_path.is_file() else None
        )
        # 同一帧会被反复扫描（观察器等待时按轮询重看同一张画面），而 `_target_peaks`
        # 是本模块最重的一步。缓存只留**最近一帧**的派生结果，理由见 `_target_peaks`。
        self._peaks_key: tuple[int, int, bytes] | None = None
        self._peaks_value: list[tuple[tuple[int, int], float, float, float]] = []

    def _locate(self, screen: np.ndarray, key: str, *, content_pixels: bool = False) -> Match | None:
        atom = self.profile.atom(key)
        return _reference_match(
            screen,
            self.templates[key],
            region=CONTENT_REGIONS[key] if content_pixels else atom.region,
            reference_size=RENDER_SIZE if content_pixels else atom.reference_size,
            content_pixels=content_pixels,
        )

    def _visible(self, screen: np.ndarray, key: str) -> Match | None:
        match = self._locate(screen, key)
        if match is None or match.score < self.profile.atom(key).threshold:
            return None
        return match

    def observe_shop_anchors_content(self, render: np.ndarray) -> float | None:
        """原图货架锚点最低分。不能判定前景、价格或输入许可，缺失也不能排除遮挡。"""
        require_render_frame(render)

        def locate(key: str, mode: str = MATCH_MODE_RAW) -> Match | None:
            region = ContentSearchRegion(CONTENT_REGIONS[key])
            return find_best_template(
                render, self.templates[key], region.rect, RENDER_SIZE, mode=mode,
            )

        try:
            title = locate("shop_title", MATCH_MODE_WHITE_MASK)
            if title is None or not title.score >= READABLE_TITLE_SCORE:
                return None
            scores = []
            for key in ("shop_title", "refresh_button_3", "buy_button"):
                match = locate(key)
                if match is None or not match.score >= self.profile.atom(key).threshold:
                    break
                scores.append(match.score)
            else:
                return min(scores)

            buy = locate("buy_button", MATCH_MODE_WHITE_MASK)
            if buy is None or not buy.score >= ROW_BUY_WHITE_THRESHOLD:
                return None
            scores = [buy.score]
            for key, literal in (("shop_title", "秘密商店"), ("refresh_button_3", "立即更新")):
                region = ContentSearchRegion(CONTENT_REGIONS[key])
                match = find_exact_content_text(render, region, literal)
                if match is None:
                    return None
                scores.append(match.score)
            return min(scores)
        except InvalidVisualMeasurement:
            return None

    def frame_readable(self, screen: np.ndarray, *, content_pixels: bool = False) -> bool:
        """这一帧是不是真的画出来了（标题的白色字能看见）。

        用途只有一个：别在**还没画出来的帧**上下业务结论。PC 端 BitBlt 有竞态，
        断网重连 / 窗口未绘制时会拿到近乎全黑的帧，而页面判据对亮度不敏感 ⇒
        黑帧照样被认成「秘密商店」，随后「找不到购买按钮」被当成「这一行没有按钮」。
        实测数据见 ``READABLE_TITLE_SCORE`` 的注释。
        """
        regions = CONTENT_REGIONS if content_pixels else REGIONS
        match = _reference_match(
            screen,
            self.templates["shop_title"],
            region=regions["shop_title"],
            reference_size=RENDER_SIZE if content_pixels else REFERENCE_SIZE,
            mode=MATCH_MODE_WHITE_MASK, content_pixels=content_pixels,
        )
        return bool(match is not None and match.score >= READABLE_TITLE_SCORE)

    @staticmethod
    def _fingerprint(screen: np.ndarray, *, content_pixels: bool = False) -> str:
        reader = raw_list_fingerprint if content_pixels else content_list_fingerprint
        return reader(screen, ShopRefreshObserver._LIST_CONTENT_REGION)

    @staticmethod
    def _row_key(screen: np.ndarray, center_y: int, *, content_pixels: bool = False) -> str:
        y1 = max(LIST_ROW_CONTENT_REGION[1] if content_pixels else REGIONS["buy_button"][1], center_y - 85)
        y2 = min(screen.shape[0], center_y + 85)
        crop = screen[y1:y2, 650:1500]
        gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
        reduced = cv2.resize(gray, (48, 12), interpolation=cv2.INTER_AREA)
        return sha1(reduced.tobytes()).hexdigest()[:12]

    def _target_peaks(
        self, screen: np.ndarray, *, content_pixels: bool = False
    ) -> list[tuple[tuple[int, int], float, float, float]]:
        if content_pixels:
            search = _raw_content_crop(screen, self._ITEM_CONTENT_REGION)
            x, y = self._ITEM_CONTENT_REGION[:2]
        else:
            search, (x, y) = crop_at_content_region(screen, self._ITEM_CONTENT_REGION)
        covenant = self.templates["covenant_candidate"]
        mystic = self.templates["mystic_candidate"]
        # 三种目标商品共同参与竞争匹配。
        friendship = self.templates["friendship_candidate"]
        # 仅缓存峰值列表，避免保留约 1.5 MB 的模板响应图。
        # 标定：三次匹配约 30~60 ms，指纹约 0.2 ms。
        cache_key = (x, y, _peaks_key(search, covenant, mystic, friendship))
        if cache_key == self._peaks_key:
            return self._peaks_value
        template_height, template_width = covenant.shape[:2]
        peaks = [
            ((x + left + template_width // 2, y + top + template_height // 2),
             covenant_score, mystic_score, friendship_score)
            for (left, top), (covenant_score, mystic_score, friendship_score)
            in scan_competing_templates(
                search, (covenant, mystic, friendship), ITEM_THRESHOLD,
                suppression_radius=(max(20, template_width // 2),
                                    max(20, template_height // 2)),
            )
        ]
        self._peaks_key = cache_key
        self._peaks_value = peaks
        return peaks

    def _buy_for_row(
        self, screen: np.ndarray, item_y: int, *, content_pixels: bool = False
    ) -> tuple[int, int] | None:
        atom = self.profile.atom("buy_button")
        region = CONTENT_REGIONS[atom.key] if content_pixels else atom.region
        row_region = (
            region[0],
            max(region[1], item_y - 95),
            region[2],
            190,
        )
        best = None
        for template in self._buy_candidates():
            match = _reference_match(
                screen,
                template,
                region=row_region,
                reference_size=RENDER_SIZE if content_pixels else REFERENCE_SIZE,
                mode=MATCH_MODE_WHITE_MASK, content_pixels=content_pixels,
            )
            if match is not None and (best is None or match.score > best.score):
                best = match
        if best is None or best.score < ROW_BUY_WHITE_THRESHOLD:
            return None
        return best.center if same_shop_row(item_y, best.center[1]) else None

    def _buy_candidates(self) -> tuple[np.ndarray, ...]:
        """「购买」按钮的候选图：主图 + PC 备选（模拟器没有备选，就只有主图）。"""
        primary = self.templates["buy_button"]
        if self._buy_alt is None:
            return (primary,)
        return (primary, self._buy_alt)

    def _sold_for_row(self, screen: np.ndarray, item_y: int, *, content_pixels: bool = False) -> bool:
        atom = self.profile.atom("sold_out_0_of_1_current")
        region = CONTENT_REGIONS[atom.key] if content_pixels else atom.region
        row_region = (
            region[0],
            max(region[1], item_y - 95),
            region[2],
            190,
        )
        match = _reference_match(
            screen,
            self._sold_template_mask,
            region=row_region,
            reference_size=RENDER_SIZE if content_pixels else REFERENCE_SIZE, content_pixels=content_pixels, sold_mask=True,
        )
        return bool(
            match is not None
            and match.score >= atom.threshold
            and same_shop_row(item_y, match.center[1])
        )

    def _rows(self, screen: np.ndarray, *, content_pixels: bool = False) -> tuple[ShopRowObservation, ...]:
        rows: list[ShopRowObservation] = []
        # 原图只转换该行的精确窗口；兼容帧上的整屏掩膜由各行共用。
        sold_pixels = screen if content_pixels else yellow_mask(screen)
        for center, covenant_score, mystic_score, friendship_score in (
            self._target_peaks(screen, content_pixels=content_pixels)
        ):
            kind = classify_item_scores(
                covenant_score, mystic_score, friendship_score
            )
            sold_out = self._sold_for_row(sold_pixels, center[1], content_pixels=content_pixels)
            buy_point = (
                None if sold_out else self._buy_for_row(screen, center[1], content_pixels=content_pixels)
            )
            ranked = sorted(
                (covenant_score, mystic_score, friendship_score), reverse=True
            )
            rows.append(
                ShopRowObservation(
                    kind=kind,
                    item_center=center,
                    buy_point=buy_point,
                    item_score=ranked[0],
                    alternate_score=ranked[1],
                    row_key=self._row_key(screen, center[1], content_pixels=content_pixels),
                    sold_out=sold_out,
                )
            )
        return tuple(sorted(rows, key=lambda row: row.item_center[1]))

    def _popup_kind(self, screen: np.ndarray, *, content_pixels: bool = False) -> ShopItemKind:
        region = (650, 378 if content_pixels else 430, 380, 260)
        covenant = _reference_match(
            screen,
            self.templates["covenant_candidate"],
            region=region,
            reference_size=RENDER_SIZE if content_pixels else REFERENCE_SIZE, content_pixels=content_pixels,
        )
        mystic = _reference_match(
            screen,
            self.templates["mystic_candidate"],
            region=region,
            reference_size=RENDER_SIZE if content_pixels else REFERENCE_SIZE, content_pixels=content_pixels,
        )
        friendship = _reference_match(
            screen,
            self.templates["friendship_candidate"],
            region=region,
            reference_size=RENDER_SIZE if content_pixels else REFERENCE_SIZE, content_pixels=content_pixels,
        )
        if covenant is None or mystic is None or friendship is None:
            return ShopItemKind.UNKNOWN
        return classify_item_scores(covenant.score, mystic.score, friendship.score)

    def _shelf_layout_evidence(
        self, screen: np.ndarray, *, content_pixels: bool,
    ) -> tuple[str | None, str | None]:
        content, centers = _shelf_button_bands(screen, content_pixels=content_pixels)
        if content is None:
            return None, None
        complete = _complete_shelf_layout(content, centers, self._sold_template_mask)
        return complete or _shelf_phase(centers), complete

    def _observe_shared_shop(
        self, screen: np.ndarray, priced_refresh: Match | None, *, content_pixels: bool,
    ) -> ShopObservation:
        # Black/covered frames still contain readable background text. Require
        # the bright title and the visible shelf before reading semantic labels.
        if not self.frame_readable(screen, content_pixels=content_pixels):
            return ShopObservation(page=ShopPage.UNKNOWN)
        regions = CONTENT_REGIONS if content_pixels else REGIONS
        buy = _reference_match(
            screen, self.templates["buy_button"], regions["buy_button"],
            RENDER_SIZE if content_pixels else REFERENCE_SIZE, mode=MATCH_MODE_WHITE_MASK, content_pixels=content_pixels,
        )
        layout, complete_layout = self._shelf_layout_evidence(screen, content_pixels=content_pixels)
        if (buy is None or buy.score < ROW_BUY_WHITE_THRESHOLD) and complete_layout is None:
            return ShopObservation(page=ShopPage.UNKNOWN)
        # PC shared-only has no template title; white-mask OCR avoids running
        # the detector over busy animated background in both label regions.
        fast_white = content_pixels and self.shared_only
        title = _reference_text(
            screen, regions["shop_title"], "秘密商店", RENDER_SIZE if content_pixels else REFERENCE_SIZE,
            content_pixels=content_pixels, prefer_white_mask=fast_white,
        )
        refresh = _reference_text(
            screen, regions["refresh_button_3"], "立即更新", RENDER_SIZE if content_pixels else REFERENCE_SIZE,
            content_pixels=content_pixels, prefer_white_mask=fast_white,
        )
        if title is None or refresh is None:
            return ShopObservation(page=ShopPage.UNKNOWN)
        # OCR label identifies the page, not the number of skystones. Only the
        # original full-price template at its unchanged threshold supplies price.
        price_verified = (
            priced_refresh is not None
            and priced_refresh.score >= self.profile.atom("refresh_button_3").threshold
        )
        return ShopObservation(
            page=ShopPage.SHOP,
            rows=self._rows(screen, content_pixels=content_pixels),
            refresh_point=priced_refresh.center if price_verified and priced_refresh is not None else None,
            refresh_price=3 if price_verified else None,
            list_fingerprint=self._fingerprint(screen, content_pixels=content_pixels),
            row_fingerprints=shop_row_fingerprints(screen, content_pixels=content_pixels),
            shelf_readability_verified=True,
            layout=layout,
            complete_layout=complete_layout,
            scores={
                "shop_title": title.score,
                "refresh_button_3": refresh.score,
                "buy_button": buy.score if buy is not None else -1.0,
            },
        )

    def observe(self, screen: np.ndarray, *, content_pixels: bool = False) -> ShopObservation:
        if content_pixels:
            require_render_frame(screen)
        try:
            return self._observe(screen, content_pixels=content_pixels)
        except InvalidVisualMeasurement:
            # Do not convert invalid item evidence into an empty, refreshable shelf.
            return ShopObservation(page=ShopPage.UNKNOWN, scores={"item_competition_invalid": -1.0})

    def _observe(self, screen: np.ndarray, *, content_pixels: bool) -> ShopObservation:
        scores: dict[str, float] = {}
        matches: dict[str, Match | None] = {}
        # 页面判据用到的锚点互不依赖，按分支需要逐个匹配一次：提前并行预取
        # 全部锚点在 PC 上并不更快，还会在弹窗分支比对不会用到的按钮。scores
        # 只记录分支实际用到的锚点，未执行不代表未命中。
        def locate(key: str) -> Match | None:
            # Evaluate each anchor at most once for this screen. An omitted
            # score means the branch did not need that anchor, not a miss.
            if key not in matches:
                match = self._locate(screen, key, content_pixels=content_pixels)
                matches[key] = match
                scores[key] = match.score if match is not None else -1.0
            return matches[key]

        def seen(key: str) -> bool:
            match = locate(key)
            return bool(
                match is not None
                and match.score >= self.profile.atom(key).threshold
            )

        regions = CONTENT_REGIONS if content_pixels else REGIONS
        refresh_controls = seen("refresh_cancel") and seen("refresh_confirm")
        refresh_prompt = seen("refresh_prompt") or (
            refresh_controls and any(
                _reference_text(screen, (595, 413 if content_pixels else 465, 815, 135), prompt, RENDER_SIZE if content_pixels else REFERENCE_SIZE, content_pixels=content_pixels)
                for prompt in ("要消耗天空石立即更新吗？", "要消耗天空石立即更新吗?")
            )
        )
        if refresh_prompt and refresh_controls:
            return ShopObservation(
                page=ShopPage.REFRESH_CONFIRM,
                confirm_point=matches["refresh_confirm"].center,
                cancel_point=matches["refresh_cancel"].center,
                scores=scores,
            )
        purchase_controls = seen("purchase_cancel") and seen("purchase_action")
        purchase_title = seen("purchase_title") or (
            purchase_controls
            and _reference_text(screen, regions["purchase_title"], "购买商品", RENDER_SIZE if content_pixels else REFERENCE_SIZE, content_pixels=content_pixels) is not None
        )
        if purchase_title and purchase_controls:
            purchase_kind = self._popup_kind(screen, content_pixels=content_pixels)
            # 价格条要对得上才认：认出「友情点数」图标、但价格条不是那一条 ⇒ 仍然是
            # ``None``（fail-closed），runner 会拒绝购买而不是硬着头皮确认。
            price_atom = _PRICE_ATOM_BY_KIND.get(purchase_kind)
            purchase_price = (
                PURCHASE_PRICES[purchase_kind]
                if price_atom is not None and seen(price_atom)
                else None
            )
            return ShopObservation(
                page=ShopPage.PURCHASE_CONFIRM,
                confirm_point=matches["purchase_action"].center,
                cancel_point=matches["purchase_cancel"].center,
                purchase_kind=purchase_kind,
                purchase_price=purchase_price,
                scores=scores,
            )
        # A visible modal title without its complete controls is not a shelf.
        if seen("purchase_title") or refresh_prompt:
            return ShopObservation(page=ShopPage.UNKNOWN, scores=scores)
        if seen("shop_title") and seen("refresh_button_3"):
            layout, complete_layout = self._shelf_layout_evidence(screen, content_pixels=content_pixels)
            if not seen("buy_button") and complete_layout is None:
                return self._observe_shared_shop(screen, locate("refresh_button_3"), content_pixels=content_pixels)
            if not self.frame_readable(screen, content_pixels=content_pixels):
                # The shared fallback requires this same readability check.
                # Preserve its UNKNOWN result without running the check twice.
                return ShopObservation(page=ShopPage.UNKNOWN)
            return ShopObservation(
                page=ShopPage.SHOP,
                rows=self._rows(screen, content_pixels=content_pixels),
                refresh_point=matches["refresh_button_3"].center,
                refresh_price=3,
                list_fingerprint=self._fingerprint(screen, content_pixels=content_pixels),
                row_fingerprints=shop_row_fingerprints(screen, content_pixels=content_pixels),
                shelf_readability_verified=True,
                layout=layout,
                complete_layout=complete_layout,
                scores=scores,
            )
        # Both clients use the same semantic fallback after the native page and
        # modal contracts. Never promote an OCR-only label to a priced action.
        return self._observe_shared_shop(screen, locate("refresh_button_3"), content_pixels=content_pixels)


def build_shop_refresh_observer(template_root: Path) -> ShopRefreshObserver:
    profile = build_shop_refresh_evidence(template_root)
    return ShopRefreshObserver(profile, template_root)
