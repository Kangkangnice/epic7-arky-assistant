"""竞技场对手行「积分」的读数，供「对手偏好」排序使用。

## 为什么读积分

对手行上能读的东西只有四类：头像与名字、积分、四名英雄的头像与等级角标、
可挑战状态。名字没有业务含义；英雄头像需要图鉴库才能识别；这一页**没有总战力**，对手详情页也没有。
⇒ 积分是唯一既读得出、又直接对应玩家决策的字段：赢积分高的对手得更多。

## 口径（两张真帧实测）

- 三行「积分N」在画布上是**同一列**，行距 **192 px**，文字基线 y = 419 / 611 / 803。
- 整列一条区域 `(560, 396, 260, 440)` 一次 OCR 就能拿三行（约 **0.35~0.45 秒**）；
  分三块单独 OCR 反而更慢（约 1.5 秒）且第三行会被切成两段。
- 放大 **2 倍**再喂 OCR：原尺寸只有约 20 px 高，召回率低。
  实测两张真帧六个数字全对：`list.png` → 0 / 102 / 154；`selected.png` → 50 / 75 / 998。
- 只认**以「积分」开头**的框（``匹配`` 而非 ``搜索``）：玩家昵称里也可能出现「积分」，
  再叠加「垂直位置必须贴近某一行的基线（±40 px）」这一条，昵称整行都会被排除。

## 三态

读不出的那一行返回 ``None``，**不拿 0 顶替**。调用方按「这一行不参与排序」处理；
三行都读不出时整条偏好本轮不生效，并在动作依据里写明原因。
``rapidocr-onnxruntime`` 已列入项目运行依赖；若导入失败，本模块返回空读数，
调用方按「本轮积分偏好不生效」处理，而不是把未知积分当作零。
"""

from __future__ import annotations

import re
from typing import Any, Optional

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.vision_ocr import get_ocr_engine, run_ocr
from auto_game_unified.core.recognition_trace import recognition_active, record_observation


# 整列一条：三行「积分N」都在这一条里，一次 OCR 拿全。
_CONTENT_POINTS_STRIP = frame_geometry.ContentSearchRegion((560, 344, 260, 440))
_CONTENT_ROW_BASELINES = (367, 559, 751)
# Compatibility reference for archives and diagnostics that use the old canvas.
_CONTENT_X, _CONTENT_Y, _CONTENT_W, _CONTENT_H = _CONTENT_POINTS_STRIP.rect
_POINTS_STRIP = (_CONTENT_X, _CONTENT_Y + frame_geometry.LEGACY_TOP, _CONTENT_W, _CONTENT_H)
_ROW_BASELINES = tuple(y + frame_geometry.LEGACY_TOP for y in _CONTENT_ROW_BASELINES)
# 匹配时允许的垂直偏差。取 40：不到半个行距，昵称行（约 +130）进不来。
_ROW_TOLERANCE = 40
# 放大倍数。2 倍实测够用；再大只是更慢。
_SCALE = 2
# ⚠️ ``match`` 不是 ``search``：只认以「积分」开头的框，昵称里的「积分」不算。
_PATTERN = re.compile(r"积分\s*([0-9]{1,6})")
_OCR_ENGINE: Any = None


def _ocr_engine() -> Any:
    """懒加载 OCR 引擎（首次建模型约 1~2 秒，之后复用同一实例）。

    运行依赖导入失败时返回 None，调用方按「这次读不到」处理。
    """
    if _OCR_ENGINE is not None:
        return _OCR_ENGINE
    return get_ocr_engine()


def _scaled_strip(
    screen: np.ndarray, reference_size: tuple[int, int]
) -> tuple[int, int, int, int]:
    """把画布坐标的区域按实际帧尺寸缩放（运行期恒为 1982x1132，测试会喂其它尺寸）。"""
    scale_x = screen.shape[1] / reference_size[0]
    scale_y = screen.shape[0] / reference_size[1]
    x, y, width, height = _POINTS_STRIP
    return (
        round(x * scale_x),
        round(y * scale_y),
        round(width * scale_x),
        round(height * scale_y),
    )


def read_opponent_points(
    screen: np.ndarray,
    reference_size: tuple[int, int] = frame_geometry.REFERENCE_SIZE,
    *, content_pixels: bool = False,
) -> tuple[Optional[int], Optional[int], Optional[int]]:
    """读出三行对手的积分；读不出的位置为 ``None``。

    返回顺序与 ``ArenaStateMachine.opponent_availability`` 一致（第 0 行在最上）。
    """
    engine = _ocr_engine()
    if engine is None or screen is None or screen.size == 0:
        record_observation("arena_points", "ocr", "unavailable", frame=screen,
                           details={"engine_available": engine is not None,
                                    "frame_available": screen is not None and bool(screen.size)})
        return (None, None, None)
    if content_pixels:
        if reference_size != frame_geometry.REFERENCE_SIZE:
            raise ValueError("original Arena points require declared reference geometry")
        frame_geometry.require_render_frame(screen)
        x, origin_y, width, height = _CONTENT_POINTS_STRIP.rect
        y = origin_y
        crop = screen[y:y + height, x:x + width]
        baselines = _CONTENT_ROW_BASELINES
        tolerance = _ROW_TOLERANCE
    elif reference_size == frame_geometry.REFERENCE_SIZE and screen.shape[:2] == reference_size[::-1]:
        _, origin_y, width, height = _CONTENT_POINTS_STRIP.rect
        crop, (x, y) = frame_geometry.crop_at_content_region(screen, _CONTENT_POINTS_STRIP.rect)
        baselines = _CONTENT_ROW_BASELINES
        tolerance = _ROW_TOLERANCE
    else:
        x, y, width, height = _scaled_strip(screen, reference_size)
        crop = screen[y : y + height, x : x + width]
        scale_y = screen.shape[0] / reference_size[1]
        origin_y = y
        baselines = tuple(round(value * scale_y) for value in _ROW_BASELINES)
        tolerance = round(_ROW_TOLERANCE * scale_y)
    if crop.size == 0:
        record_observation("arena_points", "ocr", "invalid_region", frame=screen,
                           region=(x, y, width, height), details={})
        return (None, None, None)
    crop = cv2.resize(
        crop, (width * _SCALE, height * _SCALE), interpolation=cv2.INTER_CUBIC
    )
    try:
        result, _elapse = run_ocr(engine, crop)
    except Exception as error:  # noqa: BLE001 - OCR failure yields no reading
        record_observation("arena_points", "ocr", "unavailable", frame=screen,
                           region=(x, y, width, height),
                           details={"error_type": type(error).__name__, "error": str(error)[:200]})
        return (None, None, None)

    found: dict[int, tuple[float, int]] = {}
    for item in result or []:
        text = str(item[1]).strip()
        match = _PATTERN.match(text)
        if match is None:
            continue
        top = min(point[1] for point in item[0]) / _SCALE + origin_y
        row = min(
            range(len(baselines)),
            key=lambda index: abs(baselines[index] - top),
        )
        if abs(baselines[row] - top) > tolerance:
            continue
        offset = abs(baselines[row] - top)
        # 同一行出现两个候选时取更靠近基线的那个。
        if row not in found or offset < found[row][0]:
            found[row] = (offset, int(match.group(1)))
    values = (found[0][1] if 0 in found else None,
              found[1][1] if 1 in found else None,
              found[2][1] if 2 in found else None)
    if recognition_active():
        record_observation("arena_points", "ocr", "read" if found else "not_accepted",
                           frame=screen, region=(x, y, width, height),
                           details={"values": values, "ocr_line_count": len(result or []),
                                    "row_offsets": {row: item[0] for row, item in found.items()}})
    return values
