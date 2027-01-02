# -*- coding: utf-8 -*-
"""铁匠之路视觉证据。

## 判页顺序（顺序即优先级）

成功弹窗 → 升级挑战面板 → 技能面板 → 保管箱 → 挑战中 → 活动主页。

主页放最后：它最好认，也最容易被背景元素带偏。技能面板打开时不遮挡主页上半部
（实测面板帧上 ``challenge_bar`` 0.9839、``home_title`` 1.0000），所以「主页」必须
``forbidden`` 技能面板与各弹窗，否则永远命中。

## 状态判据不进模板

挑战条下方 4 个菱形的绿/灰、狂热火焰的亮灭、保管箱「已满」标签都是**状态**，
按区域取色判定，不做模板。模板一旦混入会变内容（菱形颜色），同一张图在不同状态下
分数就会掉，等于把状态焊进页面判据。``challenge_bar`` 采用 460×62 裁图，只留挑战条本体。

## 数值一律不进模板

LEVEL 分值、银币金币、箱数、狂热百分比、锻造进度、挑战大进度都不进模板；
挑战面板取「升级奖励」文字而非 260/260。

## 跨端

所有锚点直接使用游戏原图坐标。PC 与已确认国际服模拟器对登记的文字候选及明确复合例外沿用公共受限多尺度匹配和原阈值；国服及未知模拟器保持原样。

## 已知缺口

六个证据画像页面不含失败结算；进入战斗后由状态机独立核对失败标题和结算区重试文字。该失败判据仅有模拟文字框回归，真实失败连续帧待验证。
"""
from __future__ import annotations

from pathlib import Path

from auto_game_unified.core.visual_evidence import VisualKind
from auto_game_unified.games.epic7.evidence.common import (
    AtomEvidence,
    EvidenceProfile,
    PageEvidence,
)

REFERENCE_SIZE = (1920, 1080)
DEFAULT_THRESHOLD = 0.85

REGIONS: dict[str, tuple[int, int, int, int]] = {
    # 左上「阿蒂娜的铁匠之路」。
    "home_title": (60, 0, 460, 98),
    # 主页「挑战」按钮本体，**不含下方 4 个菱形**。
    "challenge_bar": (700, 128, 540, 120),
    # 只取面板内「升级」二字，排除上方仍可见的炉砖。
    "skill_panel_title": (860, 373, 200, 115),
    # 升级挑战面板「升级奖励」。
    "challenge_panel_reward": (660, 148, 680, 150),
    # 成功弹窗顶部的红发人物，避开下方标题。
    "challenge_win_portrait": (890, 108, 256, 190),
    # 保管箱底部「一键出售」。避开上方 1.72M 与下方「轻触后关闭」。
    "storage_sell_all": (700, 828, 540, 150),
    # 挑战界面左下「重新挑战」圆钮与文字。**只作页面证据，不作点击目标**。
    "battle_retry_button": (60, 868, 250, 210),
}

THRESHOLDS = {key: DEFAULT_THRESHOLD for key in REGIONS}
# 「升级」二字裁图的历史实帧标定：PC 0.9705，模拟器 1.0，路线非面板样本最高 0.344。
THRESHOLDS["skill_panel_title"] = 0.95
# 挑战条含按钮边框纹理，主页帧之间最高 0.9839（同为主页，属预期）。
THRESHOLDS["challenge_bar"] = 0.90

_TEMPLATE_PATHS = {key: f"{key}.png" for key in REGIONS}

# 顺序即判定顺序。
_PAGES = (
    PageEvidence(
        "blacksmith.challenge_win",
        required=("challenge_win_portrait",),
        forbidden=("challenge_panel_reward",),
    ),
    PageEvidence(
        "blacksmith.challenge_panel",
        required=("challenge_panel_reward",),
        forbidden=("challenge_win_portrait",),
    ),
    PageEvidence(
        "blacksmith.skill_panel",
        required=("skill_panel_title",),
        forbidden=(
            "challenge_win_portrait",
            "challenge_panel_reward",
            "storage_sell_all",
            "battle_retry_button",
        ),
    ),
    PageEvidence(
        "blacksmith.storage",
        required=("storage_sell_all",),
        forbidden=(
            "skill_panel_title",
            "challenge_win_portrait",
            "challenge_panel_reward",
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
            "challenge_win_portrait",
            "challenge_panel_reward",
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
    "challenge_win_portrait": VisualKind.ICON,
    "storage_sell_all": VisualKind.TEXT,
    "battle_retry_button": VisualKind.COMPOSITE,
}

# 已登记文字候选及 challenge_bar 复合例外：PC/已确认外服按公共闸门补测。
_TEXT_FALLBACK_ATOMS = frozenset({
    "home_title",
    "challenge_bar",
    "skill_panel_title",
    "challenge_panel_reward",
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
