"""竞技场对手行「积分」的读数，供「对手偏好」排序使用。

## 为什么读积分

对手行上能读的东西只有四类：头像与名字、积分、四名英雄的头像与等级角标、
可挑战状态。名字没有业务含义；英雄头像需要图鉴库才能识别；这一页**没有总战力**，对手详情页也没有。
⇒ 积分是唯一既读得出、又直接对应玩家决策的字段：赢积分高的对手得更多。

## 口径（真实原图与独立局部读数）

- 三行「积分N」在原图上是**同一列**，行距 **192 px**，文字基线 y = 367 / 559 / 751。
- 整列一条区域 `(560, 344, 260, 440)` 一次 OCR 就能拿三行（约 **0.35~0.45 秒**）；
  分三块单独 OCR 反而更慢（约 1.5 秒）且第三行会被切成两段。
- 放大 **2 倍**再喂 OCR：原尺寸只有约 20 px 高，召回率低。
  两张真实原图读数为 5 / 5 / 5、4 / 4 / 4615；另用真实连续局部积分条
  验证 0 / 102 / 154 的 OCR 识别与三行解析，受控数字用例保留独立解析边界。
- 只认**以「积分」开头**的框（``匹配`` 而非 ``搜索``）：玩家昵称里也可能出现「积分」，
  再叠加「垂直位置必须贴近某一行的基线（±40 px）」这一条，昵称整行都会被排除。

## 三态

读不出的那一行返回 None，不以 0 替代。无名单时，积分偏好只排序有读数的可挑战行；
全部无读数时交回默认选敌策略（默认 random.choice）。启用名单时，名单筛选与分组仍有效，
组内未知积分排在已知行之后并保持组内顺序。rapidocr-onnxruntime 运行依赖不可用时返回空读数，
不改变名单或挑战资格。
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


def read_opponent_points(
    screen: np.ndarray,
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
    frame_geometry.require_render_frame(screen)
    x, origin_y, width, height = _CONTENT_POINTS_STRIP.rect
    y = origin_y
    crop = screen[y:y + height, x:x + width]
    baselines = _CONTENT_ROW_BASELINES
    tolerance = _ROW_TOLERANCE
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
