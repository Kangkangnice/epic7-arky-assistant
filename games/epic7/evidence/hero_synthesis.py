"""Hero synthesis visual evidence profile.

Business safety decisions remain in ``hero_synthesis.py``; this file only owns
template paths, search regions and thresholds that are likely to change with UI.
"""

from pathlib import Path

from auto_game_unified.core.frame_geometry import RENDER_SIZE
from auto_game_unified.core.visual_evidence import VisualKind
from .common import AtomEvidence, EvidenceProfile, PageEvidence
from ..template_paths import is_pc


REFERENCE_SIZE = RENDER_SIZE
# 刻印页箭头右侧的目标评级，复用 rating_sss 字形及其 0.90 阈值。
IMPRINT_PREVIEW_SSS_REGION = (270, 350, 195, 125)
IMPRINT_PREVIEW_SSS_SCALE = 1.10
REGIONS = {
    "filter_button": (1450, 108, 200, 60),
    "filter_level_label": (600, 448, 200, 120),
    "filter_attribute_label": (630, 198, 220, 90),
    "filter_star3_selected": (1050, 538, 180, 90),
    "filter_star3_unselected": (1050, 538, 180, 90),
    "filter_sort_grade_selected": (1390, 193, 460, 85),
    "filter_sort_grade_unselected": (1390, 193, 460, 85),
    "auto_select_label": (780, 938, 260, 100),
    "story_back": (0, 0, 120, 148),
    "imprint_button": (1000, 848, 250, 200),
    "rating_sss": (130, 383, 180, 130),
    "sss_material": (1750, 298, 170, 650),
    "sss_material_warning_title": (500, 368, 1000, 250),
    "sss_material_warning_close": (700, 598, 550, 220),
    "imprint_result_title": (650, 128, 700, 300),
    "imprint_result_close": (650, 678, 700, 300),
    "transmit_reward_title": (760, 168, 460, 170),
    "transmit_reward_close": (760, 688, 460, 230),
}

THRESHOLDS = {
    "filter_button": 0.80,
    "filter_level_label": 0.75,
    "filter_attribute_label": 0.75,
    "filter_star3_selected": 0.90,
    "filter_star3_unselected": 0.86,
    "filter_sort_grade_selected": 0.86,
    "filter_sort_grade_unselected": 0.86,
    "auto_select_label": 0.85,
    "story_back": 0.90,
    "sss_material": 0.80,
    "rating_sss": 0.90,
    "sss_material_warning_title": 0.82,
    "sss_material_warning_close": 0.82,
    "imprint_result_title": 0.82,
    "imprint_result_close": 0.78,
    "transmit_reward_title": 0.90,
    "transmit_reward_close": 0.92,
}

DEFAULT_THRESHOLD = 0.80

_TEMPLATE_PATHS = {
    "filter_button": "hero/filter_button.png",
    "filter_level_label": "hero/filter_level_label.png",
    "filter_star3_selected": "hero/filter_star3_selected.png",
    "imprint_normal": "hero/imprint_button_normal.png",
    "imprint_grey": "hero/imprint_button_grey.png",
    "auto_select_label": "hero/auto_select_label.png",
    "story_back": "navigation/story_back.png",
    "rating_sss": "hero/rating_sss.png",
    "filter_attribute_label": "hero/filter_attribute_label.png",
    "filter_star3_unselected": "hero/filter_star3_unselected.png",
    "filter_sort_grade_selected": "hero/filter_sort_grade_selected.png",
    "filter_sort_grade_unselected": "hero/filter_sort_grade_unselected.png",
    "sss_material": "hero/sss_material.png",
    "sss_material_warning_title": "hero/sss_material_warning_title.png",
    "sss_material_warning_close": "hero/sss_material_warning_close.png",
    "imprint_result_title": "hero/imprint_result_title.png",
    "imprint_result_close": "hero/imprint_result_close.png",
    "transmit_reward_title": "hero/transmit_reward_title.png",
    "transmit_reward_close": "hero/transmit_reward_close.png",
}

_VISUAL_KINDS = {
    "filter_button": VisualKind.ICON,
    "filter_level_label": VisualKind.TEXT,
    "filter_star3_selected": VisualKind.STATE,
    "filter_sort_grade_selected": VisualKind.STATE,
    "filter_sort_grade_unselected": VisualKind.STATE,
    "imprint_normal": VisualKind.STATE,
    "imprint_grey": VisualKind.STATE,
    "auto_select_label": VisualKind.TEXT,
    "story_back": VisualKind.WHITE_GLYPH,
    "rating_sss": VisualKind.STATE,
    "filter_attribute_label": VisualKind.TEXT,
    "filter_star3_unselected": VisualKind.STATE,
    "sss_material": VisualKind.STATE,
    "sss_material_warning_title": VisualKind.TEXT,
    "sss_material_warning_close": VisualKind.COMPOSITE,
    "imprint_result_title": VisualKind.TEXT,
    "imprint_result_close": VisualKind.COMPOSITE,
    "transmit_reward_title": VisualKind.TEXT,
    "transmit_reward_close": VisualKind.COMPOSITE,
}

# PC 与已确认外服按登记候选使用共享低通及近原生尺度补测；国服及未知保持原样。
# 筛选标签和结果标题须保留对应文字语义。
_TEXT_FALLBACK_ATOMS = frozenset({
    "filter_level_label",
    "filter_attribute_label",
    "auto_select_label",
    "sss_material_warning_title",
    "imprint_result_title",
    "transmit_reward_title",
    "transmit_reward_close",
})

_REGION_FOR_TEMPLATE = {
    "imprint_normal": "imprint_button",
    "imprint_grey": "imprint_button",
}

# PC 满 SSS 徽章位置可从 x=45 起，模拟器最佳落点约 x=261。
# PC 使用独立搜索区覆盖完整徽章；窄框裁切时标定仅 0.216（阈 0.90）。
# 模拟器继续使用共享基线区域，见 test_hero_evidence.py。
_PC_REGIONS = {
    "rating_sss": (30, 328, 400, 250),
}
# 当前英雄评级按画像适用区域读取；刻印目标预览只复用共享字形和原阈值，
# 使用 hero_vision.IMPRINT_PREVIEW_SSS_REGION 独立区域。

# SSS 材料徽记前排大卡与压暗后排小卡为必需候选；后者约为 90% 尺度。
# 单用大卡模板匹配后排徽记仅 0.5957（灰区 0.55~0.80）。
# 任一候选过阈可提供 SSS 保护证据，取最高有效分；不得因缺候选而静默降级。
SSS_MATERIAL_ALT_TEMPLATES = ("hero/sss_material_behind_card.png",)

# 判据模板必需：validate_profile、build_hero_templates、_assert_anchor_templates
# 分别在配置验证、加载、构造阶段检查完整性；不得维护可选判据旁路。


def build_hero_evidence(template_root: Path) -> EvidenceProfile:
    """英雄合成证据画像。

    ⚠️ 只有「满 SSS」区域仍按平台取：模拟器基线框由 `test_hero_evidence.py` 钉住，
    PC 上那块要放宽（见上面 `_PC_REGIONS` 的实测记录）。
    """
    regions = dict(REGIONS)
    if is_pc(template_root):
        regions.update(_PC_REGIONS)
    thresholds = dict(THRESHOLDS)
    template_paths = dict(_TEMPLATE_PATHS)
    default_threshold = DEFAULT_THRESHOLD
    atoms: dict[str, AtomEvidence] = {}
    for key, relative_path in template_paths.items():
        region_key = _REGION_FOR_TEMPLATE.get(key, key)
        atoms[key] = AtomEvidence(
            key=key,
            template_path=relative_path,
            region=regions[region_key],
            threshold=thresholds.get(key, default_threshold),
            # 全部必需：判据型模板缺一张就不该悄悄跑（见上面那段说明）。
            required=True,
            reference_size=REFERENCE_SIZE,
            visual_kind=_VISUAL_KINDS[key],
            text_fallback=key in _TEXT_FALLBACK_ATOMS,
            # 「SSS 材料」徽记还有「后排小卡」那种长相（约 90%），见上面那段说明。
            alt_template_paths=(
                SSS_MATERIAL_ALT_TEMPLATES if key == "sss_material" else ()
            ),
        )
    return EvidenceProfile(
        atoms=atoms,
        pages=(
            PageEvidence("hero.list", required=("filter_button",)),
            PageEvidence(
                "hero.detail",
                required=("rating_sss",),
                any_of=(("imprint_normal", "imprint_grey"),),
            ),
            PageEvidence("hero.synthesis_result", required=("imprint_result_title",)),
            PageEvidence("hero.transmit_result", required=("transmit_reward_title",)),
        ),
        config_path=str(Path(__file__).resolve()),
        template_root=template_root,
    )
