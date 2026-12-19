# -*- coding: utf-8 -*-
"""宠物领养视觉证据：免费标记、覆盖层、用品及购买确认。

免费按钮文字与额度提示须同时成立；券图标两态共有，不独立证明额度耗尽。
仅双免费证据明确缺失且券图标命中时关闭；未知或冲突不授权领养。
券图标本页1.0000、117张其他帧最高0.1572，仅为身份参考。
半透明领养覆盖层下小屋标题仍0.9996，覆盖层须优先；商店与小屋标题交叉0.6472。

标题、入口图标和券图标排除 FPS、角标与可变数量。
冷却统一裁「后可购买」，不含可变小时/天数；宽区域吸收文字平移。
三行天冷却标定1.0000/0.9474/0.9962，小时0.9622/0.9190/0.9625，亮态0命中。
底部用品为一般饲料一行、玩具两行；逐行证据及授权由路线复核。
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np

from auto_game_unified.core.recognition_trace import trace_reference_window

from auto_game_unified.core.matcher import (
    MATCH_MODE_SMOOTH,
    MATCH_MODE_WHITE_MASK,
    InvalidVisualMeasurement,
    Match,
    scan_repeated_templates,
)
from auto_game_unified.core.visual_evidence import VisualKind
from auto_game_unified.games.epic7.shared_text import scan_repeated_by_literal
from auto_game_unified.games.epic7.evidence.common import (
    AtomEvidence,
    EvidenceProfile,
    PageEvidence,
)
REFERENCE_SIZE = (1982, 1132)
DEFAULT_THRESHOLD = 0.80

REGIONS: dict[str, tuple[int, int, int, int]] = {
    # 宠物小屋左上「宠物小屋」四字。
    "house_title": (60, 45, 240, 100),
    # 宠物小屋底部绿色「领养」按钮（页面判据 + 点击目标）。
    "house_adopt_button": (1150, 990, 380, 120),
    # 宠物小屋左下蓝色「宠物商店」按钮（页面判据 + 点击目标）。
    "house_shop_button": (20, 985, 370, 120),
    # 领养弹窗「领养宠物」四字。
    "adopt_modal_title": (290, 130, 240, 100),
    # 领养弹窗左按钮上的紫色券图标 = 今日免费已用完的正向证据（只判不点）。
    "paid_ticket_icon": (545, 910, 110, 110),
    # 领养弹窗底部「点击关闭」。
    "adopt_modal_close": (850, 1040, 300, 80),
    # 免费文字与额度提示为独立证据；券图标两态都有，不单独判断耗尽。
    "free_adopt_text": (580, 920, 320, 100),
    "free_adopt_hint": (650, 850, 260, 80),
    # 领养结果弹窗顶部紫色横幅「领养结果」。
    "adopt_result_title": (820, 160, 280, 90),
    # 商店左上「宠物商店」四字。
    "shop_title": (60, 45, 240, 100),
    # 底部用品区域须覆盖滚动位置变化；窄框偏移帧0.2797，宽框底部/偏移/未滑
    # 标定1.0000/0.9878/0.4242（阈0.80）。
    "shop_supplies_section": (950, 200, 400, 900),
    # 灰态冷却文字；三行共用一个宽区域逐行检出。模板只裁两态共有的「后可购买」
    # （日刷新「N小时后」/ 周用尽「N天后」前缀不同，见模块 docstring）。
    # 同理放宽到整列，避免滚动位置变化后漏检某几行。
    "shop_cooldown": (720, 200, 320, 920),
    # 商品名定位用品行，避开也有购买按钮的领养券行；搜索区域覆盖滚动变化。
    "supply_food_name": (1020, 500, 210, 620),
    "supply_toy_name": (1020, 500, 210, 620),
    # 购买确认须使用本路线正文；与企鹅数量弹窗外观不同。
# 两种布局标题y242/287、问句337/392、购买按钮921/801，搜索区域同时覆盖。
# 479帧扫描中共12张购买按钮过阈，均为通用确认控件，靠宠物商店底页排他。
    "confirm_title": (780, 180, 420, 190),
    "confirm_buy": (1140, 740, 180, 230),
    # 「确定要购买该商品吗？」固定提示，与标题一起证伪「相似但不同」的弹窗。
    "confirm_question": (720, 280, 460, 180),
}

THRESHOLDS = {key: DEFAULT_THRESHOLD for key in REGIONS}
# 12-03 PC 帧的标题原样约 0.64，低通为 0.816；加载遮罩下低通仍有 0.809，
# 因此必须同时看底部领养按钮的白字。两张完整小屋帧的按钮白掩膜为 0.893，
# 加载帧为 0，领养弹窗最高 0.115。导航和业务页共用这两条判据。
THRESHOLDS["house_title"] = 0.80
THRESHOLDS["house_adopt_button"] = 0.85

HOUSE_TITLE = AtomEvidence(
    key="house_title", template_path="house_title.png", region=REGIONS["house_title"],
    threshold=THRESHOLDS["house_title"], reference_size=REFERENCE_SIZE,
    match_mode=MATCH_MODE_SMOOTH, visual_kind=VisualKind.TEXT, text_fallback=True,
)
HOUSE_ADOPT_BUTTON = AtomEvidence(
    key="house_adopt_button", template_path="house_adopt_button.png",
    region=REGIONS["house_adopt_button"], threshold=THRESHOLDS["house_adopt_button"],
    reference_size=REFERENCE_SIZE, match_mode=MATCH_MODE_WHITE_MASK,
    visual_kind=VisualKind.COMPOSITE, text_fallback=True,
)

# 「点击关闭」是全局通用控件，跨页同形分数可到 0.9971。它只在
# ``adopt_modal_title`` 已确认的弹窗里使用，靠页面判据排他，不靠自己排他。
THRESHOLDS["adopt_modal_close"] = 0.80

_TEMPLATE_PATHS = {key: f"{key}.png" for key in REGIONS}
# 三行冷却共用同一张模板；逐行检出用 ``cooldown_rows``，不走页面组合。
_TEMPLATE_PATHS["shop_cooldown"] = "shop_cooldown.png"

# 两种确认框外观任一过阈；各自在对应帧1.0000、交叉0.7897/0.6048。
# 通用弹窗跨路线不排他；商店底页标题本路线0.9998、其他最高0.7514。
_ALT_TEMPLATES = {
    "confirm_title": ("confirm_title_v2.png",),
    "confirm_question": ("confirm_question_v2.png",),
}

_PAGES = (
    # 领养结果弹窗在最前：它盖在领养弹窗上，领养弹窗标题在这帧掉到 0.7815，
    # 顺序反了就会把结果页当成"还可以领"的弹窗。
    PageEvidence("pet_adoption.adopt_result", required=("adopt_result_title",)),
    # 购买确认需标题、问句、购买按钮与宠物商店底页证据共同成立。
    PageEvidence(
        "pet_adoption.purchase",
        # 底页标题本路线0.9998，其他同款弹窗最高0.7514（阈0.80）。
        required=("confirm_title", "confirm_question", "confirm_buy", "shop_title"),
        forbidden=("adopt_result_title",),
    ),
    # 弹窗在前：半透明遮罩下小屋标题仍是 0.9996（见模块 docstring）。
    PageEvidence("pet_adoption.adopt_popup", required=("adopt_modal_title",),
                 forbidden=("adopt_result_title",)),
    # 商店滑到底：标题 + 三件用品区同时出现。
    PageEvidence(
        "pet_adoption.shop_bottom",
        required=("shop_title", "shop_supplies_section"),
        forbidden=("confirm_title", "adopt_result_title", "adopt_modal_title"),
    ),
    # 商店上半部：只有标题，用品区还没进视口。
    PageEvidence(
        "pet_adoption.shop_top",
        required=("shop_title",),
        forbidden=("shop_supplies_section", "confirm_title", "adopt_result_title", "adopt_modal_title"),
    ),
    # 宠物小屋：标题 + 底部可见的白字「领养」，排除加载遮罩和商店页。
    PageEvidence(
        "pet_adoption.house",
        required=("house_title", "house_adopt_button"),
        forbidden=("adopt_modal_title", "adopt_result_title"),
    ),
)

# 三行「小时后可购买」的逐行检出参数。min_gap=120 小于行间距约 218，
# 大于模板高 40，三个真实实例不会被互相抑制。
COOLDOWN_ROW_MIN_GAP = 120
COOLDOWN_ROW_COUNT = 3

# ---- 冷却行的身份判据 ------------------------------------------------------------
#
# 像素给位置、文字给身份：没过阈的候选要读出「后可购买」才算冷却行。
#
# 候选门槛 **0.75** 由全目录夹具实测定（``epic7_pet_adoption`` 19 张，0.40 起扫）：
# - 真行：0.919 ~ 1.000，全部读出「后可购买」（OCR 置信度 0.706~0.796）；
# - 商店页内噪声 0.333 ~ 0.344（``shop_top`` / ``shop_bottom_bright``，本页没有冷却行）；
# - **跨页**最高 0.681（``purchase_modal``，购买确认弹窗，读出「定要购买」）。
# ⇒ 0.75 对跨页噪声余量 0.07、对真行余量 0.17。门槛取在跨页噪声之上，是因为
# 弹窗淡入时页面判定可能还停在商店页。**改这个数前先重跑那个扫描。**
COOLDOWN_ROW_LABEL = "后可购买"
COOLDOWN_CANDIDATE_PROBE = 0.75


_VISUAL_KINDS = {
    "house_shop_button": VisualKind.COMPOSITE,
    "adopt_modal_title": VisualKind.TEXT,
    "paid_ticket_icon": VisualKind.ICON,
    "adopt_modal_close": VisualKind.COMPOSITE,
    "free_adopt_text": VisualKind.STATE,
    "free_adopt_hint": VisualKind.STATE,
    "adopt_result_title": VisualKind.TEXT,
    "shop_title": VisualKind.TEXT,
    "shop_supplies_section": VisualKind.TEXT,
    "shop_cooldown": VisualKind.STATE,
    "supply_food_name": VisualKind.TEXT,
    "supply_toy_name": VisualKind.TEXT,
    "confirm_title": VisualKind.TEXT,
    "confirm_buy": VisualKind.TEXT,
    "confirm_question": VisualKind.TEXT,
}

# 文案佐证（0009 第二条通道）：视觉分只当位置提示，最终由**限区内唯一且一字不差**
# 的文字确认。用于「原样认不出、但画面上的字是确定的」这类锚点 —— 不碰阈值、不换口径。
#
# 问句位置会随数量滑条布局移动；标题的半透明背景随列表滚动变化。
# 两者均由限区唯一文案确认身份，模板候选只用于位置，不调整阈值。
_TITLE_LITERALS = {
    "adopt_modal_title": "领养宠物",
    "confirm_title": "购买商品",
    "confirm_question": "确定要购买该商品吗？",
}

_TEXT_FALLBACK_ATOMS = frozenset({
    "house_shop_button",
    "adopt_modal_title",
    "adopt_modal_close",
    "adopt_result_title",
    "shop_title",
    "shop_supplies_section",
    "supply_food_name",
    "supply_toy_name",
    "confirm_title",
    "confirm_buy",
    "confirm_question",
})


def build_pet_adoption_evidence(template_dir: Path) -> EvidenceProfile:
    house_atoms = {atom.key: atom for atom in (HOUSE_TITLE, HOUSE_ADOPT_BUTTON)}
    atoms = {
        key: house_atoms[key] if key in house_atoms else AtomEvidence(
            key=key,
            template_path=relative_path,
            region=REGIONS[key],
            threshold=THRESHOLDS[key],
            reference_size=REFERENCE_SIZE,
            title_literal=_TITLE_LITERALS.get(key, ""),
            alt_template_paths=_ALT_TEMPLATES.get(key, ()),
            cardinality=("repeated" if key in ("shop_cooldown", "supply_toy_name") else "single"),
            visual_kind=_VISUAL_KINDS[key],
            text_fallback=key in _TEXT_FALLBACK_ATOMS,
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


def cooldown_rows(
    screen: np.ndarray,
    template: np.ndarray,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    content_pixels: bool = False,
) -> list[Match]:
    """逐行检出「小时后可购买」，按 y 从小到大返回。

    三行是同一种固定文字，只靠 ``find_template`` 永远只能看到分数最高的那一个。
    宽区域 + 非极大值抑制把三行都找出来，业务才能回答「三件是不是都买不了」。

    像素未过阈的候选须读出「后可购买」才能确认身份。无法确认时抛
    ``InvalidVisualMeasurement``，由路线停止并留证，不视为可购买。
    """
    region = REGIONS["shop_cooldown"]
    if content_pixels:
        with trace_reference_window(screen, screen, region) as pixels:
            size = (pixels.shape[1], pixels.shape[0])
            matches = _scan_cooldowns(pixels, template, (0, 0, *size), size)
        x, y = region[:2]
        return [replace(m, center=(m.center[0] + x, m.center[1] + y)) for m in matches]
    return _scan_cooldowns(screen, template, region, reference_size)


def _scan_cooldowns(screen, template, region, reference_size) -> list[Match]:
    scale_y = screen.shape[0] / reference_size[1]
    gap = max(1, round(COOLDOWN_ROW_MIN_GAP * scale_y))
    scan = scan_repeated_templates(
        screen,
        template,
        DEFAULT_THRESHOLD,
        region=region,
        reference_size=reference_size,
        min_gap=round(gap / scale_y),
        max_matches=COOLDOWN_ROW_COUNT, prefer_content_view=True,
    )
    if scan.rejection is not None:
        raise InvalidVisualMeasurement(f"Pet cooldown rows: {scan.rejection}")
    rows = scan_repeated_by_literal(
        screen, template, region=region,
        reference_size=reference_size, passed=scan.matches,
        probe_threshold=COOLDOWN_CANDIDATE_PROBE, min_gap=round(gap / scale_y),
        accept=COOLDOWN_ROW_LABEL, max_matches=COOLDOWN_ROW_COUNT,
        prefer_content_view=True,
    )
    if rows.rejection is not None:
        raise InvalidVisualMeasurement(f"Pet cooldown rows: {rows.rejection}")
    if rows.unconfirmed:
        where = "、".join(f"{match.center} 分 {match.score:.2f}" for match in rows.unconfirmed[:3])
        raise InvalidVisualMeasurement(
            f"宠物冷却行身份未确认 {len(rows.unconfirmed)} 处（{where}）："
            "既不当作可买也不当作没有，停止留证"
        )
    return sorted(rows.candidates, key=lambda match: match.center[1])
