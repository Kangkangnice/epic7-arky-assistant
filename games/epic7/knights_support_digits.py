"""骑士团资源支援同行持有量与需求量识别。

两端唯一生产数字读取入口为 read_row_numbers_ocr；依赖当前行完整文字，而非单字形。
不足/充足绿色 BGR 标定 (98,174,27)/(98,175,27)，不能靠颜色判材料不足。
两侧有效才比较：verdict=True 表示不足，False 表示不低于需求，None 表示未知。
与声明的原图尺寸不一致时返回双 None；主流程不得因读数未知而支援。
同行区域相对按钮中心，原图和颜色掩膜用于限定的整串 OCR；证据不足不支援。
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
from typing import Optional

import cv2
import numpy as np

from auto_game_unified.core.recognition_trace import record_observation
from auto_game_unified.games.epic7.shared_text import _read_region

# 与 matcher 同口径的原图尺寸（所有区域常量均为物理像素）。
REFERENCE_SIZE = (1920, 1080)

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


def _patches(
    screen: np.ndarray,
    button_center: tuple[int, int],
) -> tuple[np.ndarray, np.ndarray]:
    """按按钮中心裁出「持有」文字带与按钮文字盒。"""
    bx, by = button_center

    def crop(dy: tuple[int, int], dx: tuple[int, int]) -> np.ndarray:
        return screen[by + dy[0] : by + dy[1], bx + dx[0] : bx + dx[1]]

    return crop(HOLDINGS_DY, HOLDINGS_DX), crop(REQUIRED_DY, REQUIRED_DX)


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
                if not math.isfinite(confidence) or confidence < OCR_MIN_CONFIDENCE:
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
    if screen.shape != (*reference_size[::-1], 3) or screen.dtype != np.uint8:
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
