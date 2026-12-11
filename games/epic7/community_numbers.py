"""社区竖屏数字读数：1080x1920 画布，业务统一使用逐字字形模板。

积分余额读取非负整数；任务进度和每日限购用 read_pair 读取 x/y。
读数失败返回 None，不猜数或据未知值提交兑换。
网页亚像素栅格化使原尺寸整串匹配波动；标定整串 11/13、归一化字形 19/19。
read_string / load_string_templates 仅保留供回归与兼容，不进入业务读数。
现行暗字亮底采用灰度与 Otsu 反相，三处灰度标定 142/132/124~255；
light_on_dark 用于显式指定相反极性。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from auto_game_unified.core.matcher import best_match, load_template
from auto_game_unified.core.recognition_trace import record_observation

# 竖屏基准画布（宽, 高）—— 与 ``core.portrait.PORTRAIT_CANVAS`` 同值。
# 不直接 import 是为了让本模块能脱离模拟器环境单独测试；改一处要改两处，
# 所以下面有一条守卫测试钉着等值关系。
PORTRAIT_SIZE = (1080, 1920)

# 字形归一化画布（宽, 高）。与 ``knights_support_digits.GLYPH_CANVAS`` 规格不同，
# 但**不能共用模板文件**：两边字体不同（游戏内 vs 网页），实测跨用分数极低。
#
# ⚠️ 高度必须 **≥ 源字高**。社区数字最大 26px，早期用 24 高（=下采样）时
# 同一串字在跨帧匹配上只有 0.60~0.70；改成 30 高（=上采样）后同批样本全部 ≥0.73。
# 下采样会把笔画宽度的亚像素差异放大成整像素差异，跨帧就不认了。
GLYPH_CANVAS = (22, 30)

# 连通域筛子。实测三处数字：余额/进度 17x25~26，限购角标 6x16~11x17。
# 高度下限取 12（罩住最小的角标数字），上限 34（把两侧的括号 h=39 挡在外面 ——
# 放进来会让「切出 3 个」变成「切出 5 个」，读数直接弃权）。
GLYPH_MIN_HEIGHT = 12
GLYPH_MAX_HEIGHT = 34
# 宽度上限：挡住「每日限购」四个汉字（21x21 见方）。
GLYPH_MAX_WIDTH = 30
GLYPH_MIN_AREA = 20
GLYPH_MAX_COUNT = 12

# 单字命中门槛。0.70 与骑士团那套同值；画布 22x30 下实测最优组的命中余量都在
# 0.73 以上，所以这个门槛留了余量又不至于放进「像但不对」的字形。
GLYPH_MATCH_MIN_SCORE = 0.70

# 整串命中门槛与领先优势。整串之间**前缀高度重合**（``0/1`` 与 ``0/2`` 只差最后一位），
# 所以除了绝对分，还要看**和次高分的差**，否则「0/1」的模板能在「0/2」的图上拿到
# 不低的分。两个数都由 ``_probe_community_numbers.py`` 在真机帧上实测得出。
STRING_MIN_SCORE = 0.90
STRING_MIN_MARGIN = 0.04

REQUIRED_DIGITS = tuple(range(10))
DIGITS_DIRNAME = "digits"
STRINGS_DIRNAME = "strings"


@dataclass(frozen=True)
class Readout:
    """一次读数结果。``value is None`` 表示**认不出**，不是 0。"""

    value: Optional[object]
    score: float
    source: str

    def describe(self) -> str:
        if self.value is None:
            return f"读不出（{self.source}）"
        return f"{self.value}（{self.source}，{self.score:.3f}）"


# ---------------------------------------------------------------- 掩膜与字形


def binarize(patch: np.ndarray, *, light_on_dark: bool = False) -> np.ndarray:
    """灰度 + Otsu 二值化，输出 0/255 的单通道掩膜（文字为 255）。

    ``light_on_dark=False``（默认）表示**文字比底暗** —— 社区三处数字都是这一种。
    """
    gray = patch
    if gray.ndim == 3:
        gray = cv2.cvtColor(gray, cv2.COLOR_RGB2GRAY)
    mode = cv2.THRESH_BINARY if light_on_dark else cv2.THRESH_BINARY_INV
    _, mask = cv2.threshold(gray, 0, 255, mode + cv2.THRESH_OTSU)
    return mask


def glyph_boxes(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
    """把掩膜里「像一个字符」的连通域挑出来，按 x 从左到右排序。"""
    count, _, stats, _ = cv2.connectedComponentsWithStats(
        mask.astype(np.uint8), connectivity=8
    )
    found = [
        (int(stats[i, 0]), int(stats[i, 1]), int(stats[i, 2]), int(stats[i, 3]))
        for i in range(1, count)
        if GLYPH_MIN_HEIGHT <= stats[i, 3] <= GLYPH_MAX_HEIGHT
        and stats[i, 2] <= GLYPH_MAX_WIDTH
        and stats[i, 4] >= GLYPH_MIN_AREA
    ]
    found.sort()
    return found


def normalize_glyph(mask: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    """裁出字形、按高度缩放到 ``GLYPH_CANVAS``、水平居中放进固定画布（0/255）。

    高度归一让**同一字体的不同字号**共用一套模板 —— 社区页上余额是 26px、限购角标
    是 16px，切出来都进同一张 22x30 画布。
    """
    x, y, width, height = box
    crop = mask[y : y + height, x : x + width]
    canvas_width, canvas_height = GLYPH_CANVAS
    scaled_width = max(1, int(round(width * canvas_height / height)))
    # INTER_AREA 上采样减小亚像素笔画差；匹配标定 0.73~0.82，19 个验证点均命中。
    resized = cv2.resize(
        crop.astype(np.uint8),
        (scaled_width, canvas_height),
        interpolation=cv2.INTER_AREA,
    )
    canvas = np.zeros((canvas_height, canvas_width), np.uint8)
    if scaled_width >= canvas_width:
        canvas[:, :] = resized[:, :canvas_width]
        return canvas
    left = (canvas_width - scaled_width) // 2
    canvas[:, left : left + scaled_width] = resized
    return canvas


def glyph_score(glyph: np.ndarray, template: np.ndarray) -> float:
    """同尺寸两图的归一化互相关（与 ``cv2.TM_CCOEFF_NORMED`` 同义）。"""
    score, _location = best_match(
        glyph.astype(np.float32), template.astype(np.float32)
    )
    value = float(score)
    if not np.isfinite(value):
        return 0.0
    return value


def load_digit_glyphs(template_dir: Path) -> dict[int, np.ndarray]:
    """读取 0~9 二值字模；任一必需文件缺失直接报错，不静默降级。"""
    directory = template_dir / DIGITS_DIRNAME
    glyphs: dict[int, np.ndarray] = {}
    for digit in REQUIRED_DIGITS:
        path = directory / f"{digit}.png"
        if not path.exists():
            raise FileNotFoundError(
                f"缺社区数字字模 {path}；积分余额读数依赖它，"
                "请按 docs/maintenance/community_checkin.md 重新生成"
            )
        image = load_template(str(path))
        if image.ndim == 3:
            image = image[:, :, 0]
        glyphs[digit] = (image >= 128).astype(np.uint8) * 255
    return glyphs


def load_string_templates(template_dir: Path, group: str) -> dict[str, np.ndarray]:
    """读 ``<template_dir>/strings/<group>/<名字>.png`` 的整串模板。

    文件名 = 该串本身（``1/2`` 写成 ``1_2.png``，因为 ``/`` 不能做文件名），
    下划线还原成斜杠。

    ⚠️ ``group`` 是**必需的**，不是可选：整串模板走**原尺寸**比对（不做高度归一），
    所以 26px 的任务进度字与 16px 的限购角标字**不能混在一个目录里** ——
    混了就会拿错尺子去量（实测两档差 1.6 倍，分数会掉到 0.5 上下）。
    """
    directory = template_dir / STRINGS_DIRNAME / group
    templates: dict[str, np.ndarray] = {}
    if not directory.is_dir():
        return templates
    for path in sorted(directory.glob("*.png")):
        text = path.stem.replace("_", "/")
        image = load_template(str(path))
        if image.ndim == 3:
            image = image[:, :, 0]
        templates[text] = (image >= 128).astype(np.uint8) * 255
    return templates


# ---------------------------------------------------------------- 读数


def read_digits(
    screen: np.ndarray,
    box: tuple[int, int, int, int],
    glyphs: dict[int, np.ndarray],
    *,
    light_on_dark: bool = False,
    min_score: float = GLYPH_MATCH_MIN_SCORE,
) -> Readout:
    """在 ``box`` 里逐字识别一个非负整数；任一位认不出就整串弃权。

    ``box`` 是 ``(x, y, w, h)``，用**竖屏 1080x1920** 口径。
    """
    x, y, width, height = box
    patch = screen[y : y + height, x : x + width]
    if patch.size == 0:
        return Readout(None, 0.0, "空区域")

    mask = binarize(patch, light_on_dark=light_on_dark)
    found = glyph_boxes(mask)
    if not found:
        record_observation("community_number", "normalized_glyph", "unavailable",
                           frame=screen, region=box, threshold=min_score,
                           details={"component_count": 0, "reason": "no_glyphs"})
        return Readout(None, 0.0, "没切到字形")
    if len(found) > GLYPH_MAX_COUNT:
        record_observation("community_number", "normalized_glyph", "unavailable",
                           frame=screen, region=box, threshold=min_score,
                           details={"component_count": len(found), "reason": "component_limit"})
        return Readout(None, 0.0, f"字形过多({len(found)})")

    text = ""
    worst = 1.0
    for glyph_box in found:
        glyph = normalize_glyph(mask, glyph_box)
        best_digit, best_score = None, -1.0
        for digit, template in glyphs.items():
            score = glyph_score(glyph, template)
            if score > best_score:
                best_digit, best_score = digit, score
        record_observation(
            "community_digit", "normalized_glyph",
            "accepted" if best_digit is not None and best_score >= min_score else "not_accepted",
            frame=screen, region=box, threshold=min_score,
            score=best_score if best_digit is not None else None,
            details={"position": len(text) + 1, "candidate_digit": best_digit,
                     "glyph_box": glyph_box},
        )
        if best_digit is None or best_score < min_score:
            return Readout(None, max(best_score, 0.0), f"第{len(text) + 1}位认不出")
        text += str(best_digit)
        worst = min(worst, best_score)

    value = int(text)
    record_observation("community_number", "normalized_glyph", "read", frame=screen,
                       region=box, threshold=min_score, score=worst,
                       details={"value": value, "score_kind": "minimum_digit_score"})
    return Readout(value, worst, f"{len(found)} 位")


def read_pair(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
    glyphs: dict[int, np.ndarray],
    *,
    light_on_dark: bool = False,
    min_score: float = GLYPH_MATCH_MIN_SCORE,
) -> Readout:
    """读取 x/y：恰好三个组件，识别首尾数字，斜杠按位置跳过。

    采用归一化逐字匹配；不符合组件或评分条件时返回未知。
    """
    x, y, width, height = region
    patch = screen[y : y + height, x : x + width]
    if patch.size == 0:
        return Readout(None, 0.0, "空区域")

    mask = binarize(patch, light_on_dark=light_on_dark)
    found = glyph_boxes(mask)
    if len(found) != 3:
        record_observation("community_pair", "normalized_glyph", "unavailable",
                           frame=screen, region=region, threshold=min_score,
                           details={"component_count": len(found), "expected_components": 3})
        return Readout(None, 0.0, f"应当切出 3 个组件，实际 {len(found)} 个")

    digits: list[int] = []
    worst = 1.0
    for index, glyph_box in enumerate((found[0], found[2])):
        glyph = normalize_glyph(mask, glyph_box)
        best_digit, best_score = None, -1.0
        for digit, template in glyphs.items():
            score = glyph_score(glyph, template)
            if score > best_score:
                best_digit, best_score = digit, score
        record_observation(
            "community_pair_digit", "normalized_glyph",
            "accepted" if best_digit is not None and best_score >= min_score else "not_accepted",
            frame=screen, region=region, threshold=min_score,
            score=best_score if best_digit is not None else None,
            details={"position": index + 1, "candidate_digit": best_digit,
                     "glyph_box": glyph_box},
        )
        if best_digit is None or best_score < min_score:
            return Readout(
                None,
                max(best_score, 0.0),
                f"{'前' if index == 0 else '后'}一个数字认不出（{best_score:.3f}）",
            )
        digits.append(best_digit)
        worst = min(worst, best_score)

    value = (digits[0], digits[1])
    record_observation("community_pair", "normalized_glyph", "read", frame=screen,
                       region=region, threshold=min_score, score=worst,
                       details={"value": value, "score_kind": "minimum_digit_score"})
    return Readout(value, worst, "字形×2")


def read_string(
    screen: np.ndarray,
    region: tuple[int, int, int, int],
    templates: dict[str, np.ndarray],
    *,
    light_on_dark: bool = False,
    min_score: float = STRING_MIN_SCORE,
    min_margin: float = STRING_MIN_MARGIN,
) -> Readout:
    """**备用路径**（不在生产上）：在 ``region`` 里找**整串**模板（如 ``1/2``、``3/3``）。

    取「最高分且过阈、且比次高分领先 ``min_margin``」的那一串；否则弃权。
    ⚠️ 领先优势是必需的：``0/1`` 与 ``0/2`` 只差最后一位，光看绝对分两者都会过阈。

    ⚠️ 之所以闲置：原尺寸逐像素比对对**网页重新栅格化**（排版位置的半像素差异）
    很敏感，跨帧实测 11/13。它唯一的长处是**不需要字模**，所以保留 —— 万一将来
    某个页面出现「排版完全固定、连续多帧一模一样」的场景，它可以顶上。
    """
    if not templates:
        return Readout(None, 0.0, "没有整串模板")

    x, y, width, height = region
    patch = screen[y : y + height, x : x + width]
    if patch.size == 0:
        return Readout(None, 0.0, "空区域")
    mask = binarize(patch, light_on_dark=light_on_dark).astype(np.float32)

    scored: list[tuple[float, str]] = []
    for text, template in templates.items():
        if template.shape[0] > mask.shape[0] or template.shape[1] > mask.shape[1]:
            continue
        score, _location = best_match(mask, template.astype(np.float32))
        value = float(score)
        if np.isfinite(value):
            scored.append((value, text))
    if not scored:
        return Readout(None, 0.0, "模板比区域还大")

    scored.sort(reverse=True)
    best_score, best_text = scored[0]
    runner_up = scored[1][0] if len(scored) > 1 else 0.0
    if best_score < min_score:
        return Readout(None, best_score, "最高分没过阈")
    if best_score - runner_up < min_margin:
        return Readout(None, best_score, f"和次高「{scored[1][1]}」分不开")
    return Readout(best_text, best_score, f"整串(次高 {runner_up:.3f})")
