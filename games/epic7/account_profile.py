"""从已确认的大厅原图读取昵称和账号等级，供账号显示与账本选择使用。"""

from __future__ import annotations

import re
from typing import Any

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.vision_ocr import get_ocr_engine, run_ocr

# 昵称与等级所在区域：左上角头像右边。宽度留到 470，够长昵称用；
# 再往右是「图表」按钮，不属于这一段。
_ACCOUNT_CONTENT_REGION = frame_geometry.ContentSearchRegion((150, 33, 470, 70))
_ZOOM = 3
# 实测值形如 ``S.Rank.20``；放宽到 1~3 个大写字母 + 1~3 位数字。
_RANK_PATTERN = re.compile(r"^[A-Z]{1,3}\.Rank\.\d{1,3}$", re.IGNORECASE)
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

    # 情况一：两行分开（实测形态）。
    for index, (text, _top) in enumerate(items):
        if not _RANK_PATTERN.match(text):
            continue
        name = items[index - 1][0] if index > 0 else ""
        if _plausible_name(name):
            return {"name": name, "rank": text}

    # 情况二：OCR 把两行并成一条（不同字号/缩放下会这样）。只认「名字 + 空格 +
    # 等级」这一种切法，切出来的名字仍要过同一道校验。
    for text, _top in items:
        match = _RANK_PATTERN.search(text)
        if match is None:
            continue
        name = text[: match.start()].strip()
        if _plausible_name(name):
            return {"name": name, "rank": match.group(0)}
    return None


def _ordered(result: Any) -> list[tuple[str, float]]:
    """把 OCR 结果整理成「按纵向位置排序的（文本, 顶边 y）」，滤掉空串。"""

    items: list[tuple[str, float]] = []
    for item in result or []:
        text = str(item[1]).strip()
        if not text:
            continue
        box = item[0]
        try:
            top = float(box[0][1])
        except (IndexError, TypeError, ValueError):
            top = 0.0
        items.append((text, top))
    items.sort(key=lambda entry: entry[1])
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
