"""支持 Unicode 路径的图片读写入口。

Windows OpenCV 的直接文件读写可能因 ANSI 路径编码失败。
文件读取使用 np.fromfile，解码使用 cv2.imdecode；编码使用 cv2.imencode，
落盘使用 Path.write_bytes。保留 flags、编码参数及像素，不改变颜色空间、尺寸或判据。
文件读取失败返回 None，编码或文件写入失败返回 False。
回归依据：tests/test_unicode_paths.py、tests/test_unicode_path_guard.py。
"""

from __future__ import annotations

import os
from pathlib import Path

import cv2
import numpy as np


def imread(path: str | os.PathLike[str], flags: int = cv2.IMREAD_COLOR) -> np.ndarray | None:
    """读一张图；行为与 ``cv2.imread`` 一致，但支持非 ASCII 路径。

    读不到（文件不存在 / 内容损坏 / 权限不足）返回 ``None``，不抛异常 ——
    调用方以 image is None 检查读取失败。
    """
    try:
        data = np.fromfile(os.fspath(path), dtype=np.uint8)
    except OSError:
        return None
    if data.size == 0:
        return None
    return cv2.imdecode(data, flags)


def imwrite(
    path: str | os.PathLike[str],
    image: np.ndarray,
    params: list[int] | None = None,
) -> bool:
    """写一张图；行为与 ``cv2.imwrite`` 一致，但支持非 ASCII 路径。

    编码格式按**文件扩展名**选择（与 ``cv2.imwrite`` 同一条规则，``.png``/``.jpg``/
    ``.bmp``/``.tif`` 等），并保留调用方传入的编码参数（如 JPEG 质量）。
    写不进去返回 ``False``，不抛异常 —— 调用方原有的 ``if not ...`` 分支保持不变。
    """
    suffix = Path(os.fspath(path)).suffix.lower()
    try:
        ok, encoded = cv2.imencode(suffix, image, params or [])
    except cv2.error:
        # 不支持的编码格式按写入失败处理。
        return False
    if not ok:
        return False
    try:
        Path(os.fspath(path)).write_bytes(encoded.tobytes())
    except OSError:
        return False
    return True


__all__ = ["imread", "imwrite"]
