"""共享数字 OCR。调用方指定基准画布上的区域，并自行判断业务条件。"""
from collections.abc import Callable
from functools import lru_cache
import re
from typing import TypeVar

import cv2
import numpy as np

from . import frame_geometry
from .vision_ocr import get_ocr_engine, run_ocr

Region = tuple[int, int, int, int]
Size = tuple[int, int]
T = TypeVar("T")


def parse_fraction(text: str) -> tuple[int, int] | None:
    if not re.fullmatch(r"[0-9]{1,5}/[0-9]{1,5}", text):
        return None
    current, limit = map(int, text.split("/"))
    return (current, limit) if limit > 0 and current <= limit else None


def _percentage(text: str) -> int | None:
    return int(text[:-1]) if re.fullmatch(r"(?:100|[0-9]{1,2})%", text) else None


@lru_cache(maxsize=8)
def _recognize(pixels: bytes, width: int, parse: Callable[[str], T | None]) -> T | None:
    engine = get_ocr_engine(single_threaded=True)
    if engine is None:
        raise RuntimeError("数字识别不可用")
    rgb = np.frombuffer(pixels, dtype=np.uint8).reshape(-1, width, 3)
    image = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    enlarged = cv2.resize(image, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    previous = None
    for candidate in (enlarged, image):
        rows, _ = run_ocr(engine, candidate, use_det=False, use_cls=False)
        if not rows or len(rows) != 1:
            continue
        value = parse(rows[0][-2].strip())
        if value is None:
            continue
        # 同一画面若出现两种有效读数，不能挑分数高的一个替用户决定。
        if previous is not None and value != previous:
            return None
        if 0.70 <= float(rows[0][-1]) <= 1.0:
            return value
        previous = value
    return None


def _read(screen: np.ndarray, region: Region, reference_size: Size,
          parse: Callable[[str], T | None]) -> T | None:
    x, y, w, h = region
    rw, rh = reference_size
    if screen.ndim != 3 or screen.shape[2] != 3 or screen.dtype != np.uint8:
        return None
    if min(x, y) < 0 or min(w, h) <= 0 or x + w > rw or y + h > rh:
        return None
    sx, sy = screen.shape[1] / rw, screen.shape[0] / rh
    crop = screen[round(y * sy):round((y + h) * sy), round(x * sx):round((x + w) * sx)]
    if not crop.size:
        return None
    return _recognize(crop.tobytes(), crop.shape[1], parse)


def _read_in_content(legacy_screen: np.ndarray, region: Region,
                     parse: Callable[[str], T | None]) -> T | None:
    x, y, width, height = region
    legacy_origin = frame_geometry.to_legacy_point((x, y))
    render_w, render_h = frame_geometry.RENDER_SIZE
    if (legacy_origin is None or min(width, height) <= 0
            or x + width > render_w or y + height > render_h):
        return None
    try:
        content = frame_geometry.render_view(legacy_screen)
    except ValueError:
        # Off-size legacy archives preserve the original scaled OCR crop.
        return _read(legacy_screen, (*legacy_origin, width, height),
                     frame_geometry.REFERENCE_SIZE, parse)
    return _read(content, region, frame_geometry.RENDER_SIZE, parse)


def read_fraction_in_content(legacy_screen: np.ndarray, region: Region) -> tuple[int, int] | None:
    """Read a fraction at a game-content rectangle in a legacy RGB frame."""
    return _read_in_content(legacy_screen, region, parse_fraction)


def read_percentage_in_content(legacy_screen: np.ndarray, region: Region) -> int | None:
    """Read an integer percent at a game-content rectangle in a legacy RGB frame."""
    return _read_in_content(legacy_screen, region, _percentage)


def read_fraction(screen: np.ndarray, region: Region, reference_size: Size) -> tuple[int, int] | None:
    """读取 RGB 画面中的当前值/上限，读不准返回 None。"""
    return _read(screen, region, reference_size, parse_fraction)


def read_percentage(screen: np.ndarray, region: Region, reference_size: Size) -> int | None:
    """读取 RGB 画面中的整数百分比，读不准返回 None。"""
    return _read(screen, region, reference_size, _percentage)
