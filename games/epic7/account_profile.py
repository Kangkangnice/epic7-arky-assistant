"""从大厅画面读出「这次登录的是谁」。

## 位置与依据（2026-11-23 实测）

大厅左上角固定是「圆形头像 + 昵称 + 账号等级」两行字。在 1920×1080 原图上裁剪
``(150, 10, 470, 93)`` 放大 3 倍后交给 rapidocr，一次读回：

    玩家昵称     置信度 0.814
    S.Rank.20    置信度 0.855

耗时约 0.66 秒（不含模型加载）。

## 判据为什么要求「两行都在」

只读到一行就采信，会把**别的页面左上角的文字**当成昵称 —— 那会凭空造出一个账号，
并且是静默的。所以这里用第二行当身份证：

- 等级行的格式是 ``Rank.NN``（PC / 部分模拟器）或 ``X.Rank.NN``（带服务器前缀），别处不会出现；
- 昵称行必须紧挨在等级行上方，且左边缘与等级行对齐，不取右侧按钮上的文字。

两行凑不齐就返回 ``None``，调用方按「未识别」处理（落共用账本）。**绝不猜。**

## 等级不参与分号

等级会随升级变化，所以它只用于显示，不进目录名、不进任何判据。
"""

from __future__ import annotations

import re
from typing import Any

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.vision_ocr import get_ocr_engine, run_ocr

# 昵称与等级所在区域：左上角头像右边。上缘放到 y=10，避免裁断昵称上半部分；
# 宽度留到 470，够长昵称用，右侧独立按钮靠几何对齐排除，不靠裁掉。
_ACCOUNT_CONTENT_REGION = frame_geometry.ContentSearchRegion((150, 10, 470, 93))
_ACCOUNT_X, _ACCOUNT_Y, _ACCOUNT_W, _ACCOUNT_H = _ACCOUNT_CONTENT_REGION.rect
_ACCOUNT_REGION = (_ACCOUNT_X, _ACCOUNT_Y + frame_geometry.LEGACY_TOP, _ACCOUNT_W, _ACCOUNT_H)
_ZOOM = 3
# 实测值形如 ``Rank.70``（PC）或 ``S.Rank.20``（带服务器前缀）。
_RANK_PATTERN = re.compile(r"^(?:[A-Z]{1,3}\.)?Rank\.\d{1,3}$", re.IGNORECASE)
# 昵称与等级两行的左边缘对齐容差、纵向相邻距离上限（内容像素）。
_NAME_ALIGN_TOLERANCE = 24
_NAME_VERTICAL_GAP = 45
_ENGINE: Any = None


def _engine() -> Any:
    """懒加载 OCR 引擎；没装 ``rapidocr-onnxruntime`` 返回 None（按读不到处理）。"""

    if _ENGINE is not None:
        return _ENGINE
    return get_ocr_engine(account_defaults=True)


def read_account(screen: Any) -> dict[str, str] | None:
    """读回 ``{"name": "康康626", "rank": "S.Rank.20"}``；认不出返回 ``None``。"""

    # 先判帧、后加载引擎：没画面时连模型都不该建（测试与失败路径都不必付这 1~2 秒）。
    if screen is None or getattr(screen, "size", 0) == 0:
        return None
    if (isinstance(screen, np.ndarray) and screen.dtype == np.uint8
            and screen.shape == (*frame_geometry.REFERENCE_SIZE[::-1], 3)):
        return read_account_content(frame_geometry.render_view(screen))
    x, y, width, height = _ACCOUNT_REGION
    if screen.shape[0] < y + height or screen.shape[1] < x + width:
        return None
    return _read_account_crop(screen[y:y + height, x:x + width])


def read_account_content(render: np.ndarray) -> dict[str, str] | None:
    """Read a positively identified lobby from original game pixels."""
    frame_geometry.require_content_search(render, _ACCOUNT_CONTENT_REGION)
    x, y, width, height = _ACCOUNT_CONTENT_REGION.rect
    return _read_account_crop(render[y:y + height, x:x + width])


def _read_account_crop(crop: np.ndarray) -> dict[str, str] | None:
    engine = _engine()
    if engine is None:
        return None
    # 放大后再识别：这两行字在 1982 画布上只有 ~28px 高，原尺寸召回率低。
    crop = cv2.resize(crop, None, fx=_ZOOM, fy=_ZOOM, interpolation=cv2.INTER_CUBIC)
    try:
        result, _elapse = run_ocr(engine, crop)
    except Exception:  # noqa: BLE001 - OCR 内部错误不该把整轮任务打挂
        return None
    items = _ordered(result)
    if not items:
        return None

    # 情况一：两行分开（实测形态）。
    for index, (text, box) in enumerate(items):
        if not _RANK_PATTERN.match(text):
            continue
        name = _neighbor_name(items[:index], box)
        if _plausible_name(name):
            return {"name": name, "rank": text}

    # 情况二：OCR 把两行并成一条（不同字号/缩放下会这样）。只认「名字 + 空格 +
    # 等级」这一种切法，切出来的名字仍要过同一道校验。
    for text, _box in items:
        match = _RANK_PATTERN.search(text)
        if match is None:
            continue
        name = text[: match.start()].strip()
        if _plausible_name(name):
            return {"name": name, "rank": match.group(0)}
    return None


def _neighbor_name(
    above: list[tuple[str, tuple[float, float, float, float]]],
    rank_box: tuple[float, float, float, float],
) -> str:
    """在等级行上方找与它左对齐、纵向相邻的那一行；找不到返回空串。

    右侧独立按钮上的文字虽然可能夹在昵称与等级之间，但左边缘远在右侧，
    不会满足左对齐条件，因此不会被误当成昵称。
    """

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
    """把 OCR 结果整理成「按纵向位置排序的（文本, 内容坐标框）」，滤掉空串。"""

    items: list[tuple[str, tuple[float, float, float, float]]] = []
    for item in result or []:
        text = str(item[1]).strip()
        if not text:
            continue
        box = item[0]
        try:
            xs = [float(point[0]) / _ZOOM for point in box]
            ys = [float(point[1]) / _ZOOM for point in box]
            rect = (min(xs), min(ys), max(xs), max(ys))
        except (IndexError, TypeError, ValueError):
            rect = (0.0, 0.0, 0.0, 0.0)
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
