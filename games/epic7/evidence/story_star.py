# -*- coding: utf-8 -*-
"""主线补星视觉证据；两端路线当前暂缓，素材和恢复缺口见 STATUS/TODO。

篇章星数用斜杠左右的字形对比，不依赖具体数值识别。
先按行投影取最长连续非零行段再切块，避免下方高光污染（同字形分数0.99→0.59）。
标定满星0.987/0.988/0.963/0.982/1.000/0.829；未满0.322/0.418/0.137/0.761。
现行门槛0.75与所记未满最高0.761存在重叠；不能据此宣称可靠分离。
恢复路线前须回放原始帧核实该反例及阈值，暂不改现行常量。
字符块数量为偶数时判左右位数不同；最弱字符相似度决定同串判定。

小节绿勾表示满3星，而非仅通关；一帧23→24星的实战可见绿勾出现。
绿勾标定正1.0000、反最高0.5376；现行两候选门槛为0.85。
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from auto_game_unified.core.matcher import measure_template_score
from auto_game_unified.core.visual_evidence import VisualKind
from auto_game_unified.games.epic7.evidence.common import (
    AtomEvidence,
    EvidenceProfile,
    PageEvidence,
)

REFERENCE_SIZE = (1982, 1132)
DEFAULT_THRESHOLD = 0.80

REGIONS: dict[str, tuple[int, int, int, int]] = {
    # 左上「选取Episode」六字标题 —— Episode 面板的标识。
    "episode_title": (60, 60, 420, 110),
    # 左上那颗圆形「?」帮助按钮 —— 关卡列表页的标识（Episode 编号会变，它不变）。
    "stage_help": (340, 60, 120, 90),
    # 底部左起第三个图标（蓝色树状）—— 从关卡页打开时间轴面板的入口。
    "timeline_icon": (1355, 1005, 110, 90),
    # 队伍页右下「战斗开始」。⚠️ 与关卡页的「准备战斗」同一位置、只差文字，
    # 主线的 ``start_mission_updated`` 在这页只有 0.8011（阈 0.80，擦边）——
    # 所以补星当时自带一张专用图（实测 1.0000，关卡页最高 0.5842）；该图
    # 已随 PC 素材清理删除，路线暂停中。
    "battle_start": (1500, 950, 420, 180),
    # 战斗画面右上角 HUD 的帮助与倍速图标。裁图框是
    # (1370,55,250,95)，这里的搜索区四周各留 30~60 px，容纳客户端把 UI 画小
    # 约 3% 时的位移。只在共享战斗判据失手时用它补一句「这确实是战斗画面」。
    "battle_hud": (1310, 25, 370, 165),
}

THRESHOLDS = {
    "episode_title": 0.85,
    # Episode 1 的关卡页上实测 0.9687（换 Episode 会有细微渲染差），0.90 仍有余量。
    "stage_help": 0.90,
    "timeline_icon": 0.90,
    # 自身 1.0000 / 关卡页最高 0.5842。
    "battle_start": 0.85,
    # 白掩膜 + 尺寸扫描：真战斗帧最低 0.9596，补星链路的非战斗页最高 0.3137，
    # 全库 410 张可比夹具审计零冒牌（命中的都是同样带这组 HUD 的战斗/场景页）。
    "battle_hud": 0.85,
}

_TEMPLATE_PATHS = {key: f"{key}.png" for key in REGIONS}

_PAGES = (
    # Episode 面板与关卡页是两页不同的东西：前者按篇章排版，后者按小节排版。
    PageEvidence("story_star.episode", required=("episode_title",)),
    PageEvidence(
        "story_star.stage_list", required=("stage_help", "timeline_icon")
    ),
)

# ---- 篇章卡片：星标定位 + 数字区形状比对 -----------------------------------
#
# 星标（卡片左上角的金色菱形）用模板定位，实测六张卡片全部 1.0000、
# 其他位置最高 0.738。数字区 = 星标中心 + 下面这组偏移（从真机帧量的）。
STAR_MARKER_OFFSET = (14, -16, 70, 38)  # (dx, dy, 宽, 高)
# 二值化门槛：数字是纯白（>=200），背景是深色半透明（<=120）。
DIGIT_BINARY_MIN = 190
# 切成字符块时，一列至少要有这么多白点才算「有内容」——抗锯齿会在字缝里留下
# 1 像素的噪声列，不滤掉会把同一字形切出不同宽度。
DIGIT_COLUMN_MIN_PIXELS = 2
# 字符块的合理尺寸（基准画布像素）：数字 7~13 宽、16~17 高；斜杠 7 宽、20 高。
DIGIT_BLOCK_WIDTH = (4, 14)
DIGIT_BLOCK_HEIGHT = (12, 26)
# 字形最低相似度门槛；记录的未满反例0.761高于0.75，待恢复前重新标定。
DIGIT_SIMILARITY_MIN = 0.75
# 块内归一化到多大再比：够大能保留笔画差异，又不至于对 1 像素抖动过敏。
DIGIT_SIGNATURE_SIZE = (20, 32)

# 小节绿勾有两种尺寸；选中行较大，其余较小，逐行扫描两候选。
STAGE_CHECK_THRESHOLD = 0.85
# 两张候选互不命中：大勾在小勾页 0.50、小勾在大勾页 0.48，同为 1.0 只能命中自己那种。
STAGE_CHECK_TEMPLATES = ("stage_check", "stage_check_small")
# 两个候选点相距小于这个值就当同一个勾（去重用）。
STAGE_CHECK_MERGE_GAP = 24
# 小节列表区域：左侧一列徽章 + 右侧文字，只关心徽章那一竖条。
# 收窄到 x 95~150 是为了把「右侧故事栏的绿色元素」挡在外面（实测放宽会误命中）。
STAGE_LIST_REGION = (95, 330, 60, 690)
# 勾的搜索半径：同一行相邻小节竖直间距 150 px，取一半以下避免串行。
STAGE_ROW_MIN_GAP = 70
# 行网格：首行勾在 y=432、行距 150（04 图与 13 图实测一致，与「这一章几个小节」无关）。
STAGE_ROW_FIRST_FALLBACK = 432
STAGE_ROW_PITCH = 150
# 一行判定为「已满」的 y 容差。行距 150、行高约 100，给 45 足够容住自适应误差。
STAGE_ROW_TOLERANCE = 45


_VISUAL_KINDS = {
    "episode_title": VisualKind.TEXT,
    "stage_help": VisualKind.ICON,
    "timeline_icon": VisualKind.ICON,
    "battle_start": VisualKind.TEXT,
    "battle_hud": VisualKind.COMPOSITE,
}

# 期次标题与开战按钮为允许文字兜底的锚点。
_TEXT_FALLBACK_ATOMS = frozenset({"episode_title", "battle_start"})


def build_story_star_evidence(template_dir: Path) -> EvidenceProfile:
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
    )


def _scale_region(
    screen: np.ndarray,
    box: tuple[int, int, int, int],
    reference_size: tuple[int, int] = REFERENCE_SIZE,
) -> tuple[int, int, int, int]:
    x, y, width, height = box
    scale_x = screen.shape[1] / reference_size[0]
    scale_y = screen.shape[0] / reference_size[1]
    return (
        round(x * scale_x),
        round(y * scale_y),
        max(1, round(width * scale_x)),
        max(1, round(height * scale_y)),
    )


def _blocks(binary: np.ndarray) -> list[tuple[int, int, int, int]]:
    """按列投影切出字符块 -> ``[(x1, x2, y1, y2), ...]``（相对传入的 band）。"""
    columns = (binary > 0).sum(axis=0)
    active = columns >= DIGIT_COLUMN_MIN_PIXELS
    spans: list[tuple[int, int]] = []
    inside = False
    start = 0
    for index, value in enumerate(active):
        if value and not inside:
            inside = True
            start = index
        elif not value and inside:
            inside = False
            spans.append((start, index))
    if inside:
        spans.append((start, len(columns)))

    result: list[tuple[int, int, int, int]] = []
    for start, end in spans:
        patch = binary[:, start:end]
        rows = (patch > 0).sum(axis=1)
        nz = np.nonzero(rows)[0]
        if len(nz) == 0:
            continue
        result.append((start, end, int(nz[0]), int(nz[-1]) + 1))
    return result


def _signature(band: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    start, end, top, bottom = box
    patch = band[top:bottom, start:end]
    resized = cv2.resize(
        patch, DIGIT_SIGNATURE_SIZE, interpolation=cv2.INTER_AREA
    )
    return (resized > 110).astype(np.float32)


def _similarity(a: np.ndarray, b: np.ndarray) -> float:
    """归一化互相关 —— 比「像素一致率」宽容，单像素抗锯齿差异不会把同字形判成不同。"""
    value = measure_template_score(a, b)
    return max(0.0, value) if value is not None else 0.0


def chapter_is_full(
    screen: np.ndarray,
    marker_center: tuple[int, int],
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
) -> tuple[bool, str]:
    """这张篇章卡片是否满星。返回 ``(是否满星, 说明)``。

    ``marker_center`` 是左上角星标的中心（画布坐标）。
    """
    dx, dy, width, height = STAR_MARKER_OFFSET
    box = _scale_region(
        screen,
        (marker_center[0] + dx, marker_center[1] + dy, width, height),
        reference_size,
    )
    x, y, w, h = box
    if x < 0 or y < 0 or x + w > screen.shape[1] or y + h > screen.shape[0]:
        return False, "数字区越界"
    patch = screen[y : y + h, x : x + w]
    if patch.size == 0:
        return False, "数字区为空"
    gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
    _, binary = cv2.threshold(gray, DIGIT_BINARY_MIN, 255, cv2.THRESH_BINARY)

    # 先取「最长的连续非零行段」= 数字所在那一行。不这么做时卡片下方的高光会被
    # 算进最右那个字符（见模块 docstring 的实测）。
    rows = (binary > 0).sum(axis=1)
    segments: list[tuple[int, int]] = []
    inside = False
    start = 0
    for index, value in enumerate(rows):
        if value > 0 and not inside:
            inside = True
            start = index
        elif value == 0 and inside:
            inside = False
            segments.append((start, index))
    if inside:
        segments.append((start, len(rows)))
    if not segments:
        return False, "数字区一片空白"
    top, bottom = max(segments, key=lambda item: item[1] - item[0])
    band = binary[top:bottom, :]

    raw = _blocks(band)
    blocks = [
        block
        for block in raw
        if DIGIT_BLOCK_WIDTH[0] <= block[1] - block[0] <= DIGIT_BLOCK_WIDTH[1]
        and DIGIT_BLOCK_HEIGHT[0] <= block[3] - block[2] <= DIGIT_BLOCK_HEIGHT[1]
    ]
    if len(blocks) < 3:
        return False, f"切不出足够字符块（原 {len(raw)}）"
    if len(blocks) % 2 == 0:
        # 位数不同 ⇒ 必然写不成 A/A ⇒ 一定不满，不用再比形状。
        return False, f"左右位数不同（{len(blocks)} 块）"

    half = (len(blocks) - 1) // 2
    scores = [
        _similarity(_signature(band, left), _signature(band, right))
        for left, right in zip(blocks[:half], blocks[half + 1 :], strict=False)
    ]
    worst = min(scores)
    detail = " ".join(f"{value:.3f}" for value in scores)
    if worst >= DIGIT_SIMILARITY_MIN:
        return True, f"满星 相似度={detail}"
    return False, f"未满 相似度={detail}"


def stage_is_full(
    screen: np.ndarray,
    check_points: list[tuple[int, int]],
    row_y: int,
    *,
    row_tolerance: int = 30,
) -> bool:
    """第 ``row_y`` 这一行的小节是否满星。

    ``check_points`` 是这一屏所有绿勾的中心（``find_all_templates`` 的结果），
    只要有一个落在这一行的 ``row_tolerance`` 范围内就算满。
    """
    for _x, y in check_points:
        if abs(y - row_y) <= row_tolerance:
            return True
    return False
