"""Hero synthesis visual evidence profile.

Business safety decisions remain in ``hero_synthesis.py``; this file only owns
template paths, search regions and thresholds that are likely to change with UI.
"""

from pathlib import Path

from auto_game_unified.core.visual_evidence import VisualKind
from .common import AtomEvidence, EvidenceProfile, PageEvidence
from ..template_paths import is_pc


REFERENCE_SIZE = (1982, 1132)
REGIONS = {
    "filter_button": (1450, 160, 200, 60),
    "filter_level_label": (600, 500, 200, 120),
    "filter_attribute_label": (630, 250, 220, 90),
    "filter_star3_selected": (1050, 590, 180, 90),
    "filter_star3_unselected": (1050, 590, 180, 90),
    "auto_select_label": (780, 990, 260, 100),
    "story_back": (0, 40, 120, 160),
    "imprint_button": (1000, 900, 250, 200),
    "rating_sss": (130, 435, 180, 130),
    "rating_d": (205, 489, 67, 71),
    "sss_material": (1750, 350, 230, 650),
    "sss_material_warning_title": (500, 420, 1000, 250),
    "sss_material_warning_close": (700, 650, 550, 220),
    "imprint_result_title": (650, 180, 700, 300),
    "imprint_result_close": (650, 730, 700, 300),
    "transmit_reward_title": (760, 220, 460, 170),
    "transmit_reward_close": (760, 740, 460, 230),
}

THRESHOLDS = {
    "filter_button": 0.80,
    "filter_level_label": 0.75,
    "filter_attribute_label": 0.75,
    "filter_star3_selected": 0.90,
    "filter_star3_unselected": 0.86,
    "auto_select_label": 0.85,
    "story_back": 0.90,
    "sss_material": 0.80,
    "rating_sss": 0.90,
    "rating_d": 0.90,
    "sss_material_warning_title": 0.82,
    "sss_material_warning_close": 0.82,
    "imprint_result_title": 0.82,
    "imprint_result_close": 0.78,
    "transmit_reward_title": 0.90,
    "transmit_reward_close": 0.92,
}

DEFAULT_THRESHOLD = 0.80
FILTER_ATTRIBUTE_SMALL_THRESHOLD = 0.75

_TEMPLATE_PATHS = {
    "filter_button": "hero/filter_button.png",
    "filter_level_label": "hero/filter_level_label.png",
    "filter_star3_selected": "hero/filter_star3_selected.png",
    "imprint_normal": "hero/imprint_button_normal.png",
    "imprint_grey": "hero/imprint_button_grey.png",
    "auto_select_label": "hero/auto_select_label.png",
    "story_back": "navigation/story_back.png",
    "rating_sss": "hero/rating_sss.png",
    "rating_d": "hero/rating_d.png",
    "filter_attribute_label": "hero/filter_attribute_label.png",
    "filter_star3_unselected": "hero/filter_star3_unselected.png",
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
    "imprint_normal": VisualKind.STATE,
    "imprint_grey": VisualKind.STATE,
    "auto_select_label": VisualKind.TEXT,
    "story_back": VisualKind.WHITE_GLYPH,
    "rating_sss": VisualKind.STATE,
    "rating_d": VisualKind.STATE,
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

# 文字类锚点 → 允许 PC 近失后走公共低通 + 近原生尺度兜底（2026-12-06 补齐）。
#
# 这条路线在 12-05 的显式登记迁移里整条漏掉。分类：筛选区标签（等级/属性/自动选择）
# 与三个结果弹窗的标题（SSS 材料提醒、印记结果、传送奖励）。
_TEXT_FALLBACK_ATOMS = frozenset({
    "filter_level_label",
    "filter_attribute_label",
    "auto_select_label",
    "sss_material_warning_title",
    "imprint_result_title",
    "transmit_reward_title",
})

_REGION_FOR_TEMPLATE = {
    "imprint_normal": "imprint_button",
    "imprint_grey": "imprint_button",
}

# PC 客户端专属覆盖：这里登记的量和只在 PC 画像里生效，模拟器画像用的是上面的
# 共享基线（见 build_hero_evidence）。
# 「满 SSS」印记区。2026-11-03 PC 实测放宽：PC 上这块在 x=45 起（模拟器模板的
# 最佳落点是 x≈261），原 (130,435,180,130) 把左边 85 px 裁掉了 ⇒ 满 SSS 的英雄
# 只量到 0.216（阈 0.90）⇒ 判成「非 SSS」⇒ 进去加材料、加不动、死循环
# （16:51 的穆卡察就是这么卡住的）。放宽后两端的落点都在框内。
# 「满 SSS」印记区。⚠️ 这段是 PC 专属：模拟器基线区域另有取值，`test_hero_evidence.py`
# 钉住了它（2026-12-02 试过两端共用一个框，那条用例立刻红）。
_PC_REGIONS = {
    "rating_sss": (30, 380, 400, 250),
}
# 列表页的「满 SSS」印记原本也有一套 PC 专属区域与阈值（0.90），2026-12-01 随
# ``hero/pc/`` 整体清理一起删掉；列表页现在直接量共享 ``rating_sss``（见
# `hero_vision._rating_score`）。这里不再登记列表页条目，也不再登记任何 PC 专属
# 路径 —— 没有对应原子，留着只会让人以为列表页还有一层 PC 判据。

# 「SSS 材料」徽记在材料页有**两种画法**，同屏可能同时出现：
#   - 前排那张展开的大卡：徽记按 100% 画  → ``hero/sss_material.png``
#   - 排在它后面、被压暗的小卡：整张卡连同徽记被缩到约 **90%**
#                                          → ``hero/sss_material_behind_card.png``
# 只登记前排那张时，徽记落在「后排小卡」上只量得到 **0.5957** —— 高于「明确排除」
# 线 0.55、低于门槛 0.80，正好掉进 0.55~0.80 的不确定带。后果不是「点错」而是
# 「沉默」：`next_action()` 直接返回 None，不打分、不报警；转场验收要靠「下一个
# 动作」的观察值比对，拿不到 ⇒ 90 秒转场超时 ⇒ 回大厅又认不出页面 ⇒ 整条流程停在
# 刻印页。2026-10-04 07:22 现场就是这个形态；同形态最早见 2026-09-03 14:05。
#
# 语义与大厅「秘密商店」入口一致：**任一候选过阈即算命中**，取过阈候选里的最高分。
# 候选模板与主模板**同等必需** —— 少一张同样是判据静默降级（三道关都盯它）。
SSS_MATERIAL_ALT_TEMPLATES = ("hero/sss_material_behind_card.png",)

# ⚠️ **这里不许再出现「可选模板」名单。**
# 本路线曾经有一份 `_OPTIONAL_TEMPLATES`（9 个），与 `hero_synthesis.build_hero_templates`
# 里那些 `if path.exists() else None` **并行维护**，两处都在说「这几张缺了也没关系」。
# 2026-10-03 结论：判据型模板缺一张就是配置故障，一律 `required=True`。
#   - 好处 1：`validate_profile()` 会把它报成 error（工具/测试侧兜住）
#   - 好处 2：`build_hero_templates()` 直接 `load_template`，缺文件当场 FileNotFoundError
#   - 好处 3：`HeroSynthStateMachine._assert_anchor_templates()` 在构造期再兜一层
# 三处口径一致，不会再出现「一处说可选、另一处说必需」的漂移。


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
