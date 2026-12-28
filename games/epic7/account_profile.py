"""从已确认的大厅原图读取昵称和账号等级，供账号显示与账本选择使用。"""

from __future__ import annotations

import re
from typing import Any

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.vision_ocr import get_ocr_engine, run_ocr

# 昵称与等级在左上角头像右边；上缘为 y=10，完整保留昵称。
# 长昵称和右侧按钮可能同处裁剪区，按两行左对齐及相邻距离排除按钮。
_ACCOUNT_CONTENT_REGION = frame_geometry.ContentSearchRegion((150, 10, 470, 93))
_ZOOM = 3
# 等级形如 Rank.70（PC / 部分模拟器）或 S.Rank.20（带服务器前缀）。
_RANK_PATTERN = re.compile(r"^(?:[A-Z]{1,3}\.)?Rank\.\d{1,3}$", re.IGNORECASE)
_NAME_ALIGN_TOLERANCE = 24
_NAME_VERTICAL_GAP = 45
_ENGINE: Any = None


def _engine() -> Any:
    """懒加载 OCR 引擎；没装 ``rapidocr-onnxruntime`` 返回 None（按读不到处理）。"""

    if _ENGINE is not None:
        return _ENGINE
    return get_ocr_engine(account_defaults=True)


def read_account(screen: np.ndarray | None) -> dict[str, str] | None:
    """读取已确认的 1920×1080 大厅画面；空帧或未识别到账号返回 None。"""
    # 没画面时不初始化 OCR；非空但尺寸或类型不合规的屏幕不得进入识别。
    if screen is None or screen.size == 0:
        return None
    frame_geometry.require_content_search(screen, _ACCOUNT_CONTENT_REGION)
    x, y, width, height = _ACCOUNT_CONTENT_REGION.rect
    return _read_account_crop(screen[y:y + height, x:x + width])


def _read_account_crop(crop: np.ndarray) -> dict[str, str] | None:
    engine = _engine()
    if engine is None:
        return None
    # 放大后再识别：这两行字在原图上只有约 28px 高，原尺寸召回率低。
    crop = cv2.resize(crop, None, fx=_ZOOM, fy=_ZOOM, interpolation=cv2.INTER_CUBIC)
    try:
        result, _elapse = run_ocr(engine, crop)
    except Exception:  # noqa: BLE001 - OCR 内部错误不该把整轮任务打挂
        return None
    items = _ordered(result)
    if not items:
        return None

    # 只接受两个独立且有相邻几何证据的 OCR 结果。
    for index, (text, box) in enumerate(items):
        if not _RANK_PATTERN.match(text):
            continue
        name = _neighbor_name(items[:index], box)
        if _plausible_name(name):
            return {"name": name, "rank": text}
    return None


def _neighbor_name(
    above: list[tuple[str, tuple[float, float, float, float]]],
    rank_box: tuple[float, float, float, float],
) -> str:
    """找到等级上方最近、左边缘对齐的昵称行，找不到则留空。"""

    rank_left, rank_top, _, _ = rank_box
    best: tuple[float, str] | None = None
    for text, (left, top, _right, _bottom) in above:
        if not _plausible_name(text):
            continue
        if top >= rank_top or rank_top - top > _NAME_VERTICAL_GAP:
            continue
        if abs(left - rank_left) > _NAME_ALIGN_TOLERANCE:
            continue
        if best is None or top > best[0]:
            best = (top, text)
    return "" if best is None else best[1]


def _ordered(result: Any) -> list[tuple[str, tuple[float, float, float, float]]]:
    """输出按纵向排序的 OCR 文本和原图 ROI 内的有效坐标框。"""

    items: list[tuple[str, tuple[float, float, float, float]]] = []
    for item in result or []:
        try:
            text = str(item[1]).strip()
            box = item[0]
            xs = [float(point[0]) / _ZOOM for point in box]
            ys = [float(point[1]) / _ZOOM for point in box]
            rect = (min(xs), min(ys), max(xs), max(ys))
        except (IndexError, TypeError, ValueError):
            continue
        # 缺少有效坐标不能作为身份几何证据。
        if not text or not rect[0] < rect[2] or not rect[1] < rect[3]:
            continue
        items.append((text, rect))
    items.sort(key=lambda entry: entry[1][1])
    return items


def _plausible_name(text: str) -> bool:
    """名字的最低门槛：非空、不太长、不是纯符号、本身不是等级行。

    刻意**不**做「只允许中英文数字」这类白名单：玩家的昵称什么字符都可能有，
    收窄只会让正常账号读不出来。这里只排除明显不是昵称的形态。
    """

    if not text or len(text) > 32:
        return False
    if _RANK_PATTERN.match(text):
        return False
    return any(ch.isalnum() for ch in text)
