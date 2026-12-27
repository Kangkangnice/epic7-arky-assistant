# -*- coding: utf-8 -*-
"""成就领取的共享视觉证据。

## 共享素材

两端均载入共享成就模板；已有 PC 实拍夹具用于回归。
页面、颜色与动作判据不再以独立 PC 素材作为前提。

## 页面顺序：弹窗必须排在成就页前面

奖励弹窗是**半透明遮罩**，底下的成就页元素照样能匹配到高分实测：
``page_title`` 在弹窗帧上 **0.9999**、``claim_all`` **0.9987**。
所以判定顺序只能是「先弹窗、后整页」，否则状态机会对着被盖住的按钮点。

## 「全部领取」不能靠模板分亮/灰

绿态与灰态**形状完全相同**，只差颜色与亮度，实测互相命中 0.96~1.00。
TM_CCOEFF_NORMED 是去均值归一化，本来就不看绝对亮度 ⇒ 两态必须用**颜色比例**
区分（`claim_all_green_ratio`），与骑士团「请求支援按钮灰/亮」同一套做法。
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.visual_evidence import VisualKind
from auto_game_unified.core.visual_geometry import hsv_fraction
from auto_game_unified.games.epic7.evidence.common import (
    AtomEvidence,
    EvidenceProfile,
    PageEvidence,
)

REFERENCE_SIZE = frame_geometry.REFERENCE_SIZE
DEFAULT_THRESHOLD = 0.80

CONTENT_REGIONS: dict[str, tuple[int, int, int, int]] = {
    # 成就页左上「成就」两个字。
    "page_title": (55, 0, 210, 93),
    # 右下「全部领取」按钮（只用来定位与判在不在，亮/灰由颜色比例决定）。
    # ⚠️ 搜索区**紧贴按钮**（330x62）：放宽到 420x120 会把周围的暗背景算进分母，
    # 亮态占比从 0.2643 掉到 0.1427，阈值余量只剩 0.04 —— 那是自找的脆弱。
    "claim_all": (1548, 970, 330, 62),
    # 左下「持续效果上升」金色按钮。
    "effect_upgrade": (555, 933, 360, 130),
    # 「获得成就奖励」六字标题。
    "reward_title": (760, 148, 460, 120),
    # 奖励弹窗底部「点击关闭」。
    "popup_close_reward": (860, 788, 280, 100),
    # 效果升级弹窗底部「点击关闭」（比奖励弹窗右移约 148px，实测两模板互不命中）。
    "popup_close_effect": (1010, 803, 280, 100),
}
REGIONS = {key: (x, y + frame_geometry.LEGACY_TOP, w, h)
           for key, (x, y, w, h) in CONTENT_REGIONS.items()}
REGIONS["page_title"] = (55, 50, 210, 95)  # 旧归档包含两行边带。


THRESHOLDS = {key: DEFAULT_THRESHOLD for key in REGIONS}

# 共享图在 PC 夹具上的这三处字形需要低通；同一区域的精确文本负责排除近似控件。
SHARED_TEXT_ANCHORS = {
    "claim_all": "全部领取",
    "reward_title": "获得成就奖励",
    "popup_close_reward": "点击关闭",
}

_TEMPLATE_PATHS = {key: f"{key}.png" for key in REGIONS}
_VISUAL_KINDS = {
    "page_title": VisualKind.TEXT,
    "claim_all": VisualKind.COMPOSITE,
    "effect_upgrade": VisualKind.COMPOSITE,
    "reward_title": VisualKind.TEXT,
    "popup_close_reward": VisualKind.COMPOSITE,
    "popup_close_effect": VisualKind.TEXT,
}

_PAGES = (
    # 弹窗在前：半透明遮罩下成就页元素仍是 0.99+（见模块 docstring）。
    PageEvidence("achievement.reward_popup", required=("reward_title",)),
    PageEvidence("achievement.effect_popup", required=("popup_close_effect",)),
    PageEvidence("achievement.page", required=("page_title",)),
)

# ---- 左列 4 个分类 ---------------------------------------------------------
#
# 成就页右栏是 5 个分类图标，只处理前 4 个（第 5 个要解锁、领取形式也不同）。
# 位置实测：第 1 个中心 y=168，其后每个 +120；图标中心 x=91。
# ⚠️ 分类名（记忆之根管理院 / 元老院 / …）**不参与识别** —— 全项目只按位置办事，
# 免得换个账号分类名不同就又认不出。
CLASS_COUNT = 4
CONTENT_CLASS_POINTS = tuple((91, 168 + 120 * index) for index in range(CLASS_COUNT))
CLASS_ICON_POINTS = tuple((x, y + frame_geometry.LEGACY_TOP) for x, y in CONTENT_CLASS_POINTS)

# 每个分类图标**左上角角标**的搜索区（基准画布）。红点中心实测 (41, 图标y-30)。
CLASS_DOT_ZONES: tuple[tuple[int, int, int, int], ...] = tuple(
    (16, point[1] - 52, 54, 56) for point in CLASS_ICON_POINTS
)

# 角标 = 橙红实心圆。阈值取自实测：本页 3 颗红点面积 654~666 / 边长 31px；
# 卡片上的金色装饰饱和更低（hue 在 15~20 但 S<120），不会落进来。
DOT_HUE = (4, 30)
DOT_SAT_MIN = 130
DOT_VAL_MIN = 130
DOT_MIN_AREA = 200
DOT_MIN_FILL_RATIO = 0.55
DOT_SIZE_RANGE = (18, 46)

# 全部领取的可用性由紧贴按钮区域的绿色亮像素占比确定。
# 四帧标定：亮态 0.2643、灰态 0.0000；门槛 0.10。
CLAIM_ALL_GREEN_MIN = 0.10
CLAIM_ALL_GREEN_HSV = ((35, 90, 90), (85, 255, 255))


def build_achievement_evidence(template_dir: Path) -> EvidenceProfile:
    atoms = {
        key: AtomEvidence(
            key=key,
            template_path=relative_path,
            region=REGIONS[key],
            threshold=THRESHOLDS[key],
            reference_size=REFERENCE_SIZE,
            visual_kind=_VISUAL_KINDS[key],
            text_fallback=key in SHARED_TEXT_ANCHORS,
        )
        for key, relative_path in _TEMPLATE_PATHS.items()
    }
    return EvidenceProfile(
        atoms=atoms,
        pages=_PAGES,
        config_path=str(Path(__file__).resolve()),
        template_root=template_dir,
    )


def claim_all_green_ratio(
    screen: np.ndarray,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    content_pixels: bool = False,
) -> float | None:
    """「全部领取」绿亮像素占比；未知区域不得当成灰态。"""
    low, high = CLAIM_ALL_GREEN_HSV
    region = REGIONS["claim_all"]
    if content_pixels:
        frame_geometry.require_render_frame(screen)
        region, reference_size = CONTENT_REGIONS["claim_all"], frame_geometry.RENDER_SIZE
    return hsv_fraction(
        screen, region, reference_size, lower=low, upper=high,
        round_endpoints=True,
    )


def selected_class_index(screen: np.ndarray, *, content_pixels: bool = False) -> int | None:
    """Require a single blue highlighted category in the four supported rows."""
    selected = []
    if content_pixels:
        frame_geometry.require_render_frame(screen)
    for index, (_, y) in enumerate(CONTENT_CLASS_POINTS if content_pixels else CLASS_ICON_POINTS):
        region = (37, y - 32, 97, 65)
        fraction = hsv_fraction(
            screen, region,
            frame_geometry.RENDER_SIZE if content_pixels else REFERENCE_SIZE,
            lower=(85, 70, 80), upper=(135, 255, 255),
        )
        if fraction is not None and fraction >= 0.35:
            selected.append(index)
    return selected[0] if len(selected) == 1 else None


def find_class_dot(
    screen: np.ndarray,
    index: int,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    content_pixels: bool = False,
) -> tuple[int, int] | None:
    """第 ``index``（0 起）个分类图标左上角那颗橙红角标的中心；没有就返回 None。"""
    if not 0 <= index < CLASS_COUNT:
        raise ValueError(f"分类下标越界：{index}")
    region = CLASS_DOT_ZONES[index]
    if content_pixels:
        frame_geometry.require_render_frame(screen)
        x, y = CONTENT_CLASS_POINTS[index]
        region, reference_size = (x - 75, y - 52, 54, 56), frame_geometry.RENDER_SIZE
    x, y, width, height = region
    scale_x = screen.shape[1] / reference_size[0]
    scale_y = screen.shape[0] / reference_size[1]
    left = round(x * scale_x)
    top = round(y * scale_y)
    patch = screen[top : top + round(height * scale_y), left : left + round(width * scale_x)]
    if patch.size == 0:
        return None
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    mask = cv2.inRange(
        hsv,
        np.array([DOT_HUE[0], DOT_SAT_MIN, DOT_VAL_MIN]),
        np.array([DOT_HUE[1], 255, 255]),
    )
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    count, _labels, stats, centroids = cv2.connectedComponentsWithStats(mask, 8)
    for blob in range(1, count):
        blob_w, blob_h, area = stats[blob][2], stats[blob][3], stats[blob][4]
        if area < DOT_MIN_AREA:
            continue
        if not (
            DOT_SIZE_RANGE[0] <= blob_w <= DOT_SIZE_RANGE[1]
            and DOT_SIZE_RANGE[0] <= blob_h <= DOT_SIZE_RANGE[1]
        ):
            continue
        if area / float(blob_w * blob_h) < DOT_MIN_FILL_RATIO:
            continue
        return (
            round(left + centroids[blob][0]),
            round(top + centroids[blob][1]),
        )
    return None


def class_dots(
    screen: np.ndarray,
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    content_pixels: bool = False,
) -> dict[int, tuple[int, int]]:
    """4 个分类里哪些还挂着角标 -> ``{下标: 角标中心}``。"""
    found: dict[int, tuple[int, int]] = {}
    for index in range(CLASS_COUNT):
        dot = find_class_dot(screen, index, reference_size=reference_size, content_pixels=content_pixels)
        if dot is not None:
            found[index] = dot
    return found
