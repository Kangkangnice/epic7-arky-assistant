"""Expedition route visual evidence profile."""

from pathlib import Path

from auto_game_unified.core.visual_evidence import VisualKind
from .common import AtomEvidence, EvidenceProfile, PageEvidence
from .story import battle_auto_glyph


REFERENCE_SIZE = (1982, 1132)
POSTERS_TITLE_REGION = (310, 190, 310, 68)
POSTERS_TITLE = "我的通缉传单"
REGIONS = {
    "home": (1350, 850, 632, 282),
    "poster_embark": (250, 280, 1400, 570),
    "empty_posters": (550, 250, 900, 550),
    "difficulty_title": (650, 120, 700, 300),
    "difficulty_3_selected": (900, 580, 450, 300),
    "difficulty_confirm": (800, 780, 500, 300),
    "prepare_battle": (1450, 850, 532, 282),
    "battle_start": (1300, 900, 682, 232),
    "auto_off": (1550, 0, 300, 200),
    # 战斗身份由共享 battle_scene_visible 判定，见 docs/decisions/0015。
    "result_confirm": (1450, 850, 532, 282),
    "victory_title": (750, 250, 500, 250),
    "victory_close": (700, 650, 600, 300),
    "public_recruit": (800, 900, 500, 232),
    "public_title": (700, 250, 600, 300),
    "public_confirm": (650, 650, 700, 482),
    "public_recruited": (750, 850, 650, 282),
    "campfire_idle": (650, 80, 700, 420),
    "expedition_list": (1100, 100, 500, 260),
    "back": (0, 0, 220, 230),
}

THRESHOLDS = {"campfire_idle": 0.82, "auto_off": 0.80, "public_recruit": 0.85}

_VISUAL_KINDS = {
    "home": VisualKind.COMPOSITE,
    "poster_embark": VisualKind.TEXT,
    "empty_posters": VisualKind.TEXT,
    "difficulty_title": VisualKind.TEXT,
    "difficulty_3_selected": VisualKind.STATE,
    "difficulty_confirm": VisualKind.TEXT,
    "prepare_battle": VisualKind.COMPOSITE,
    "battle_start": VisualKind.COMPOSITE,
    "result_confirm": VisualKind.TEXT,
    "victory_title": VisualKind.TEXT,
    "victory_close": VisualKind.COMPOSITE,
    "public_recruit": VisualKind.STATE,
    "public_title": VisualKind.TEXT,
    "public_confirm": VisualKind.TEXT,
    "public_recruited": VisualKind.STATE,
    "campfire_idle": VisualKind.STATE,
    "expedition_list": VisualKind.COMPOSITE,
    "back": VisualKind.WHITE_GLYPH,
}

# 所有远征判据模板均必需；empty_posters 是传单耗尽的独立终止证据。
# 远征按伤害结算，不设置独立战败页。
_OPTIONAL_TEMPLATES: frozenset[str] = frozenset()


# 传单卡片按钮用标题确认前景；开战按钮保留独立判据，避免低通命中遮罩底层。
# 以下为可使用文字补救的锚点。
_TEXT_FALLBACK_ATOMS = frozenset({
    "home", "poster_embark",
    "empty_posters", "difficulty_title",
    "result_confirm", "victory_title", "public_title", "public_confirm",
})


def build_expedition_evidence(template_dir: Path) -> EvidenceProfile:
    """远征证据画像。阈值只有模拟器基线一套；平台差异收敛到图片。"""
    thresholds = THRESHOLDS
    atoms = {
        name: AtomEvidence(
            key=name,
            template_path="../navigation/expedition_home.png" if name == "home" else f"{name}.png",
            region=REGIONS[name],
            threshold=thresholds.get(name, 0.88),
            required=name not in _OPTIONAL_TEMPLATES,
            reference_size=REFERENCE_SIZE,
            visual_kind=visual_kind,
            text_fallback=name in _TEXT_FALLBACK_ATOMS,
            title_literal="远征队出发" if name == "poster_embark" else "",
            cardinality="repeated" if name == "poster_embark" else "single",
        )
        for name, visual_kind in _VISUAL_KINDS.items()
    }
    atoms["auto_off"] = battle_auto_glyph("auto_off", "../story/auto_off.png")
    return EvidenceProfile(
        atoms=atoms,
        pages=(
            PageEvidence("expedition.home", required=("home",)),
            PageEvidence("expedition.posters", required=("poster_embark",), forbidden=("difficulty_title",)),
            PageEvidence(
                "expedition.posters_fallback",
                required=("expedition_list", "back"),
                forbidden=("difficulty_title",),
            ),
            PageEvidence(
                "expedition.difficulty",
                required=("difficulty_title", "difficulty_confirm"),
            ),
            PageEvidence("expedition.prepare", required=("prepare_battle",)),
            PageEvidence("expedition.team", required=("battle_start",)),
            PageEvidence("expedition.battle", required=("auto_off",)),
            PageEvidence("expedition.result", required=("result_confirm",)),
            PageEvidence(
                "expedition.public_recruit",
                required=("public_title", "public_confirm"),
            ),
            PageEvidence("expedition.campfire", required=("campfire_idle",)),
        ),
        config_path=str(Path(__file__).resolve()),
        template_root=template_dir,
    )
