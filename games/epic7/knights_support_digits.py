"""骑士团资源支援同行持有量与需求量识别。

模拟器与 PC 业务统一调用 read_row_numbers_ocr；字模 0~5 路径供回归兼容。
不足/充足绿色 BGR 标定 (98,174,27)/(98,175,27)，不能靠颜色判材料不足。
两侧有效才比较：verdict=True 表示不足，False 表示不低于需求，None 表示未知。
非基准尺寸超过容差返回双 None；主流程不得因读数未知而支援。
同行区域相对按钮中心，字模宽高过滤及 18x24 归一化用于兼容读数。
留一验证 17/17、整行重读 5/5，不代表全数字及全客户端覆盖。
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import re
from typing import Optional

import cv2
import numpy as np

from auto_game_unified.core.matcher import best_match, load_template
from auto_game_unified.core.recognition_trace import record_observation
from auto_game_unified.games.epic7.shared_text import _read_region

# 与 matcher 同口径的基准画布（所有区域常量都按这个口径量）。
REFERENCE_SIZE = (1982, 1132)

# 「持有：N」文字带：**相对按钮匹配中心**的偏移。
# 实测（基准口径）：字形顶边在 中心-101、高 21~24 ⇒ 占 中心-101 .. 中心-79。
HOLDINGS_DY = (-118, -58)
HOLDINGS_DX = (-175, 175)

# 按钮内文字「支援 M 个」：实测字形顶边在 中心-39、高 25~26 ⇒ 占 中心-39 .. 中心-13。
REQUIRED_DY = (-58, 14)
REQUIRED_DX = (-140, 140)

# 字形掩膜：只看「高饱和 + 够亮」的绿色文字（色相限在绿段，避免把白字/灰字算进来）。
GREEN_HUE_MIN = 30
GREEN_HUE_MAX = 80
GREEN_SATURATION_MIN = 120
GREEN_VALUE_MIN = 140
# 按钮上的白字：低饱和 + 很亮。
WHITE_SATURATION_MAX = 60
WHITE_VALUE_MIN = 200

# 连通域筛成「一个数字字形」的条件（基准口径，会按画面缩放）：
# - 宽 4~20：剔掉「持有」两个字（宽 23~24）与「支援」（宽 29~30）；
# - 高 ≥ 15：剔掉冒号、千分位逗号（高 3~8）与「个」的碎块（高 9~12）；
#   同时把「个」的竖笔（宽 3）也剔掉。
GLYPH_MIN_WIDTH = 4
GLYPH_MAX_WIDTH = 20
GLYPH_MIN_HEIGHT = 15
GLYPH_MIN_AREA = 30
# 一行最多认几个字形（持有 5 位数 + 余量）；超过就说明切歪了，直接判「不知道」。
GLYPH_MAX_COUNT = 6

# 归一化画布（宽 x 高）。
GLYPH_CANVAS = (18, 24)
# 匹配分数下限。实测同一数字的正确匹配 ≥ 0.83；最容易混的一对是 2/3
# （正确 0.87~0.92、错配 0.57~0.63），而实心色块那种「根本不是数字」的形状最高 0.35
# ⇒ 0.70 左右两边都留了余量。
GLYPH_MATCH_MIN_SCORE = 0.70

# ⚠️ **判据只在基准画布（1982x1132）上生效**。实测把基准帧放大到 2 倍之后，
# 绿色文字那一侧就读不出来了（重采样把字缘的色相拉走、掩膜碎掉），
# 而项目里**没有**其它分辨率的真帧可以验证。与其发布一条没验证过的缩放逻辑
# （读错比读不出更糟），不如在别的尺寸上**整条判据弃权**，无法用它授权支援。
# 这也与模块 docstring 的口径一致：换客户端/换分辨率时判据必须重采。
SIZE_TOLERANCE = 0.02

# 必须齐备的字模。缺一个就在**构建期**报错：宁可加载不动，也不要安静地退回「照旧点」。
REQUIRED_DIGITS = (0, 1, 2, 3, 4, 5)
DIGITS_DIRNAME = "digits"

# 双端 OCR 置信度门槛 0.70；最低正确标定 0.7189（模拟器，2 倍）。
# PC 持有2 原图 0.6468，绿掩膜 4 倍 0.7637。原图优先，失败再试掩膜及各倍率。
OCR_MIN_CONFIDENCE = 0.70
OCR_SCALES = (2.0, 3.0, 4.0)
HOLDINGS_PATTERN = r"持有[:：]?([0-9]{1,5}|[0-9]{1,2},[0-9]{3})"
REQUIRED_PATTERN = r"支援([0-9]{1,2})个"


@dataclass(frozen=True)
class RowNumbers:
    """一行的「持有 N」与「需求 M」。读不出来的那一侧是 ``None``。"""

    holdings: Optional[int]
    required: Optional[int]

    @property
    def verdict(self) -> Optional[bool]:
        """``True`` = 材料不足；``False`` = 够；``None`` = 读不全，**别据此下判断**。"""
        if self.holdings is None or self.required is None:
            return None
        return self.holdings < self.required

    def describe(self) -> str:
        holdings = "?" if self.holdings is None else str(self.holdings)
        required = "?" if self.required is None else str(self.required)
        return f"持有 {holdings} / 需求 {required}"


def load_digit_glyphs(template_dir: Path) -> dict[int, np.ndarray]:
    """读 ``<template_dir>/digits/<数字>.png`` 里的字模（单通道二值，18x24）。

    ``template_dir`` 是路线模板根（``templates/knights_donation``）。
    缺文件直接抛：字模是判据的一部分，缺了会让「不足就跳过」安静地失效。
    """
    directory = template_dir / DIGITS_DIRNAME
    glyphs: dict[int, np.ndarray] = {}
    for digit in REQUIRED_DIGITS:
        path = directory / f"{digit}.png"
        if not path.exists():
            raise FileNotFoundError(
                f"缺数字字模 {path}；骑士团支援列表的「材料不足就跳过」判据依赖它，"
                "请按 docs/maintenance/knights_donation.md 重新生成"
            )
        image = load_template(str(path))
        glyphs[digit] = (_to_gray(image) >= 128).astype(np.uint8) * 255
    return glyphs


def _to_gray(image: np.ndarray) -> np.ndarray:
    if image.ndim == 3:
        return image[:, :, 0]
    return image


def green_mask(patch: np.ndarray) -> np.ndarray:
    """「持有：N」那种绿色文字的掩膜（``patch`` 必须与画面同口径 = RGB）。"""
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    return (
        (hsv[:, :, 0] >= GREEN_HUE_MIN)
        & (hsv[:, :, 0] <= GREEN_HUE_MAX)
        & (hsv[:, :, 1] >= GREEN_SATURATION_MIN)
        & (hsv[:, :, 2] >= GREEN_VALUE_MIN)
    )


def white_mask(patch: np.ndarray) -> np.ndarray:
    """按钮上「支援 M 个」那种白字的掩膜。"""
    hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
    return (hsv[:, :, 1] <= WHITE_SATURATION_MAX) & (hsv[:, :, 2] >= WHITE_VALUE_MIN)


def glyph_boxes(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
    """把掩膜里像「一个数字」的连通域挑出来，按 x 排序。

    两个样式共用同一套筛子（实测量到的边界见常量注释）。只在基准画布上调用 ——
    别的分辨率由 ``read_row_numbers`` 提前弃权，所以这里不需要缩放。
    """
    count, _, stats, _ = cv2.connectedComponentsWithStats(
        mask.astype(np.uint8), connectivity=8
    )
    found = [
        (int(stats[i, 0]), int(stats[i, 1]), int(stats[i, 2]), int(stats[i, 3]))
        for i in range(1, count)
        if GLYPH_MIN_WIDTH <= stats[i, 2] <= GLYPH_MAX_WIDTH
        and stats[i, 3] >= GLYPH_MIN_HEIGHT
        and stats[i, 4] >= GLYPH_MIN_AREA
    ]
    found.sort()
    return found


def normalize_glyph(mask: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    """裁出字形、按高度缩放到 ``GLYPH_CANVAS``、水平居中放进固定画布（二值 0/255）。"""
    x, y, width, height = box
    crop = mask[y : y + height, x : x + width]
    canvas_width, canvas_height = GLYPH_CANVAS
    scaled_width = max(1, int(round(width * canvas_height / height)))
    resized = cv2.resize(
        crop.astype(np.uint8) * 255,
        (scaled_width, canvas_height),
        interpolation=cv2.INTER_NEAREST,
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
    # 走共享的 best_match 而不是直接调 cv2：同一个字形会被反复比对（数字 0~9 × 多套
    # 模板），离线测试里重复率很高。语义不变 —— 结果图是 1x1 时 minMaxLoc 的最大值
    # 就是原来那个 result[0, 0]。
    score, _location = best_match(
        glyph.astype(np.float32), template.astype(np.float32)
    )
    value = float(score)
    if not np.isfinite(value):
        return 0.0
    return value


def _read_digits(mask: np.ndarray, glyphs: dict[int, np.ndarray]) -> Optional[int]:
    """把掩膜里的数字读成整数；任何一个字形认不出就返回 None。"""
    boxes = glyph_boxes(mask)
    if not boxes or len(boxes) > GLYPH_MAX_COUNT:
        return None
    text = ""
    for box in boxes:
        glyph = normalize_glyph(mask, box)
        best_digit, best_score = None, -1.0
        for digit, template in glyphs.items():
            score = glyph_score(glyph, template)
            if score > best_score:
                best_digit, best_score = digit, score
        if best_digit is None or best_score < GLYPH_MATCH_MIN_SCORE:
            return None
        text += str(best_digit)
    return int(text)


def _read_digits_pc(mask: np.ndarray, glyphs: dict[int, np.ndarray]) -> Optional[int]:
    """按 PC 字形粗细变体匹配，每个数字候选都必须通过。"""
    boxes = glyph_boxes(mask)
    if not boxes or len(boxes) > GLYPH_MAX_COUNT:
        return None
    kernel = np.ones((2, 2), np.uint8)
    text = ""
    for box in boxes:
        glyph = normalize_glyph(mask, box)
        best_score = -1.0
        best_digit: Optional[int] = None
        for digit, template in glyphs.items():
            for variant in (
                template,
                cv2.dilate(template, kernel, iterations=1),
                cv2.erode(template, kernel, iterations=1),
            ):
                score = glyph_score(glyph, variant)
                if score > best_score:
                    best_digit, best_score = digit, score
        if best_digit is None or best_score < GLYPH_MATCH_MIN_SCORE:
            return None
        text += str(best_digit)
    if not text:
        return None
    return int(text)


def _read_pc_row_text(patch: np.ndarray, pattern: str, digits: int | None) -> int | None:
    """接受裁剪区内唯一且完整的「持有:N」或「支援N个」。"""
    try:
        lines = _read_region(patch.tobytes(), patch.shape)
    except Exception:  # noqa: BLE001 - OCR failure yields no evidence
        return None
    if len(lines) != 1:
        return None
    text, confidence, _center = lines[0]
    min_confidence = 0.74 if digits is None else 0.62
    if not confidence >= min_confidence:
        return None
    match = re.fullmatch(pattern, text)
    if match is None:
        return None
    value = int(match[1].replace(",", ""))
    return value if digits is None or digits == value else None


def _patches(
    screen: np.ndarray,
    button_center: tuple[int, int],
) -> tuple[np.ndarray, np.ndarray]:
    """按按钮中心裁出「持有」文字带与按钮文字盒。"""
    bx, by = button_center

    def crop(dy: tuple[int, int], dx: tuple[int, int]) -> np.ndarray:
        return screen[by + dy[0] : by + dy[1], bx + dx[0] : bx + dx[1]]

    return crop(HOLDINGS_DY, HOLDINGS_DX), crop(REQUIRED_DY, REQUIRED_DX)


def read_row_numbers(
    screen: np.ndarray,
    button_center: tuple[int, int],
    glyphs: dict[int, np.ndarray],
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
    pc: bool = False,
) -> RowNumbers:
    """读一行「持有：N」与按钮「支援 M 个」。

    ``screen`` 必须是 RGB（与 ``runtime.capture()`` / ``load_template`` 同口径）。

    ⚠️ 只能在基准画布上判：``screen`` 尺寸偏离 ``reference_size`` 超过
    ``SIZE_TOLERANCE`` 时**整条判据弃权**（返回两侧都是 ``None``）——
    理由见 ``SIZE_TOLERANCE`` 的注释。
    """
    if abs(screen.shape[1] / reference_size[0] - 1) > SIZE_TOLERANCE or abs(
        screen.shape[0] / reference_size[1] - 1
    ) > SIZE_TOLERANCE:
        return RowNumbers(None, None)
    holdings_patch, required_patch = _patches(screen, button_center)
    if holdings_patch.size == 0 or required_patch.size == 0:
        return RowNumbers(None, None)
    if pc:
        # 完整文字锚定数字的起点和终点，并排除「本人」及文字碎片。
        return RowNumbers(
            _read_pc_row_text(
                holdings_patch,
                r"持有[:：]([0-9]{1,5}|[0-9]{1,2},[0-9]{3})",
                _read_digits_pc(green_mask(holdings_patch), glyphs),
            ),
            _read_pc_row_text(
                required_patch,
                r"支援([1-5])个",
                _read_digits_pc(white_mask(required_patch), glyphs),
            ),
        )
    return RowNumbers(
        _read_digits(green_mask(holdings_patch), glyphs),
        _read_digits(white_mask(required_patch), glyphs),
    )


def _ocr_number(
    patch: np.ndarray,
    pattern: str,
    *,
    masks: tuple[np.ndarray, ...] = (),
    frame: np.ndarray | None = None,
    region: tuple[int, int, int, int] | None = None,
    field: str = "number",
) -> Optional[int]:
    """在小块画面中遍历原图、颜色掩膜与配置的放大倍率。

    每个候选都要同时满足「整串匹配」与置信度门槛；任一步抛错都算读不出。
    多个候选读到不同数字时取**置信度最高**的，不取最大数值。
    """
    best: Optional[tuple[float, int]] = None
    selected_representation: int | None = None
    selected_scale: float | None = None
    attempts = 0
    errors = 0
    candidates: tuple[np.ndarray, ...] = (patch,) + masks
    for representation, data in enumerate(candidates):
        for scale in OCR_SCALES:
            attempts += 1
            try:
                lines = _read_region(data.tobytes(), data.shape, scale)
            except Exception:  # noqa: BLE001 - OCR 失败 ⇒ 这条候选没有读数
                errors += 1
                continue
            for text, confidence, _center in lines:
                if confidence < OCR_MIN_CONFIDENCE:
                    continue
                match = re.fullmatch(pattern, text)
                if match is None:
                    continue
                value = int(match[1].replace(",", ""))
                if best is None or confidence > best[0]:
                    best = (confidence, value)
                    selected_representation = representation
                    selected_scale = scale
    if frame is not None:
        record_observation(
            f"knights_{field}", "ocr", "accepted" if best is not None else
            "unavailable" if errors == attempts else "not_accepted",
            frame=frame, region=region, threshold=OCR_MIN_CONFIDENCE,
            score=None if best is None else best[0], scale=selected_scale,
            details={"value": None if best is None else best[1],
                     "representation_index": selected_representation,
                     "confidence_is_finite": None if best is None else math.isfinite(best[0]),
                     "attempts": attempts, "exception_count": errors},
        )
    return None if best is None else best[1]


def read_row_numbers_ocr(
    screen: np.ndarray,
    button_center: tuple[int, int],
    *,
    reference_size: tuple[int, int] = REFERENCE_SIZE,
) -> RowNumbers:
    """用 OCR 读一行「持有：N」与「支援 M 个」；模拟器与 PC 共用这一条。

    两种后端共用 OCR 判据，不依赖数字模板。读不出的一侧返回 ``None``，
    调用方跳过该行。
    """
    if abs(screen.shape[1] / reference_size[0] - 1) > SIZE_TOLERANCE or abs(
        screen.shape[0] / reference_size[1] - 1
    ) > SIZE_TOLERANCE:
        return RowNumbers(None, None)
    holdings_patch, required_patch = _patches(screen, button_center)
    if holdings_patch.size == 0 or required_patch.size == 0:
        return RowNumbers(None, None)

    def to_rgb(mask: np.ndarray) -> np.ndarray:
        return cv2.cvtColor(mask.astype(np.uint8) * 255, cv2.COLOR_GRAY2RGB)

    bx, by = button_center
    return RowNumbers(
        _ocr_number(
            holdings_patch,
            HOLDINGS_PATTERN,
            masks=(to_rgb(green_mask(holdings_patch)),),
            frame=screen, field="holdings",
            region=(bx + HOLDINGS_DX[0], by + HOLDINGS_DY[0],
                    HOLDINGS_DX[1] - HOLDINGS_DX[0], HOLDINGS_DY[1] - HOLDINGS_DY[0]),
        ),
        _ocr_number(
            required_patch,
            REQUIRED_PATTERN,
            masks=(to_rgb(white_mask(required_patch)),),
            frame=screen, field="required",
            region=(bx + REQUIRED_DX[0], by + REQUIRED_DY[0],
                    REQUIRED_DX[1] - REQUIRED_DX[0], REQUIRED_DY[1] - REQUIRED_DY[0]),
        ),
    )
