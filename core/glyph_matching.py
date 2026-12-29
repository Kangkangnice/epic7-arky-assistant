"""物理原图数字字形的提取及比对（18×24 画像）。

当前用于世界首领战次数读数。通用字形算子与骑士团整串 OCR 无关，
不加载任何路线素材，也不判断运行后端。
"""
import cv2
import numpy as np

from .matcher import best_match

GLYPH_MIN_WIDTH = 4
GLYPH_MAX_WIDTH = 20
GLYPH_MIN_HEIGHT = 15
GLYPH_MIN_AREA = 30
GLYPH_CANVAS = (18, 24)


def glyph_boxes(mask: np.ndarray) -> list[tuple[int, int, int, int]]:
    """把掩膜里像「一个数字」的连通域挑出来，按 x 排序。

    按物理像素筛选数字字形；调用方负责使用正确的原图区域。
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
