# -*- coding: utf-8 -*-
"""铁匠之路视觉证据。

## 判页顺序（顺序即优先级）

成功弹窗 → 升级挑战面板 → 铁匠铺升级弹窗 → 技能面板 → 保管箱 → 挑战中 → 活动主页。

主页放最后：它最好认，也最容易被背景元素带偏。技能面板打开时不遮挡主页上半部
（实测面板帧上 ``challenge_bar`` 0.9839、``home_title`` 1.0000），所以「主页」必须
``forbidden`` 技能面板与各弹窗，否则永远命中。

## 状态判据不进模板

挑战条下方 4 个菱形的绿/灰、狂热火焰的亮灭、保管箱「已满」标签都是**状态**，
按区域取色判定，不做模板。模板一旦混入会变内容（菱形颜色），同一张图在不同状态下
分数就会掉，等于把状态焊进页面判据。``challenge_bar`` 首版裁了 460×90 把菱形圈进去，
重裁成 460×62 只留挑战条本体。

## 数值一律不进模板

LEVEL 分值、银币金币、箱数、狂热百分比、锻造进度、挑战大进度都不进模板；
挑战面板取「升级奖励」文字而非 260/260。

## 跨端

全部锚点声明 ``reference_size=(1982, 1132)``；文字类锚点进 ``text_fallback``，
PC 上局部尺寸变化时走受限多尺度档位（``matcher.TEXT_FALLBACK_SCALES``），
沿用各自阈值。路线内不自行缩放、不设第二套阈值。

## 已知缺口

挑战失败页未采到实机帧（交接单第 15 项），失败态暂不登记页面；实机偶遇后补。
"""
from __future__ import annotations

from pathlib import Path

from auto_game_unified.core.visual_evidence import VisualKind
from auto_game_unified.games.epic7.evidence.common import (
    AtomEvidence,
    EvidenceProfile,
    PageEvidence,
)

REFERENCE_SIZE = (1982, 1132)
DEFAULT_THRESHOLD = 0.85

REGIONS: dict[str, tuple[int, int, int, int]] = {
    # 左上「阿蒂娜的铁匠之路」。
    "home_title": (60, 30, 460, 120),
    # 主页「挑战」按钮本体，**不含下方 4 个菱形**。
    "challenge_bar": (700, 180, 540, 120),
    # 技能面板「升级」标题。主页帧上最高 0.965，阈值取 0.98 压住。
    "skill_panel_title": (880, 380, 180, 90),
    # 升级挑战面板「升级奖励」。
    "challenge_panel_reward": (660, 200, 680, 150),
    # 「升级挑战成功」标题。
    "challenge_win_title": (660, 310, 600, 150),
    # 「铁匠铺升级」弹窗标题。
    "smith_upgrade_title": (690, 200, 520, 140),
    # 保管箱底部「一键出售」。避开上方 1.72M 与下方「轻触后关闭」。
    "storage_sell_all": (700, 880, 540, 150),
    # 挑战界面左下「重新挑战」圆钮与文字。**只作页面证据，不作点击目标**。
    "battle_retry_button": (60, 920, 250, 210),
}

THRESHOLDS = {key: DEFAULT_THRESHOLD for key in REGIONS}
# 主页帧上「升级」标题最高 0.965，成功弹窗帧 0.965 但被前面的页面判据挡掉。
THRESHOLDS["skill_panel_title"] = 0.98
# 挑战条含按钮边框纹理，主页帧之间最高 0.9839（同为主页，属预期）。
THRESHOLDS["challenge_bar"] = 0.90

_TEMPLATE_PATHS = {key: f"{key}.png" for key in REGIONS}

# 顺序即判定顺序。
_PAGES = (
    PageEvidence(
        "blacksmith.challenge_win",
        required=("challenge_win_title",),
        forbidden=("challenge_panel_reward", "smith_upgrade_title"),
    ),
    PageEvidence(
        "blacksmith.challenge_panel",
        required=("challenge_panel_reward",),
        forbidden=("challenge_win_title", "smith_upgrade_title"),
    ),
    PageEvidence(
        "blacksmith.smith_upgrade",
        required=("smith_upgrade_title",),
        forbidden=("challenge_win_title", "challenge_panel_reward"),
    ),
    PageEvidence(
        "blacksmith.skill_panel",
        required=("skill_panel_title",),
        forbidden=(
            "challenge_win_title",
            "challenge_panel_reward",
            "smith_upgrade_title",
            "storage_sell_all",
            "battle_retry_button",
        ),
    ),
    PageEvidence(
        "blacksmith.storage",
        required=("storage_sell_all",),
        forbidden=(
            "skill_panel_title",
            "challenge_win_title",
            "challenge_panel_reward",
            "smith_upgrade_title",
        ),
    ),
    PageEvidence(
        "blacksmith.battle",
        required=("battle_retry_button",),
        forbidden=("challenge_bar", "storage_sell_all"),
    ),
    PageEvidence(
        "blacksmith.home",
        # ⚠️ 只用标题做必需证据：挑战条有普通态与高亮态两种外观（4 绿时可高亮发光），
        # 同一张模板在另一张主页帧上会直接掉到阈值以下（实测多张主页 MISS）。
        # 挑战条改为「可挑战」的状态判据与点击定位，不再当页面锚点。
        required=("home_title",),
        forbidden=(
            "skill_panel_title",
            "challenge_win_title",
            "challenge_panel_reward",
            "smith_upgrade_title",
            "storage_sell_all",
            "battle_retry_button",
        ),
    ),
)

_VISUAL_KINDS = {
    "home_title": VisualKind.TEXT,
    "challenge_bar": VisualKind.COMPOSITE,
    "skill_panel_title": VisualKind.TEXT,
    "challenge_panel_reward": VisualKind.TEXT,
    "challenge_win_title": VisualKind.TEXT,
    "smith_upgrade_title": VisualKind.TEXT,
    "storage_sell_all": VisualKind.TEXT,
    "battle_retry_button": VisualKind.COMPOSITE,
}

# 文字类锚点：PC 上局部尺寸变化时靠受限多尺度兜底。
_TEXT_FALLBACK_ATOMS = frozenset({
    "home_title",
    "challenge_bar",
    "skill_panel_title",
    "challenge_panel_reward",
    "challenge_win_title",
    "smith_upgrade_title",
    "storage_sell_all",
})


def build_blacksmith_evidence(template_dir: Path) -> EvidenceProfile:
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
    return EvidenceProfile(
        atoms=atoms,
        pages=_PAGES,
        config_path=str(Path(__file__).resolve()),
        template_root=template_dir,
        strict_native=True,
    )
