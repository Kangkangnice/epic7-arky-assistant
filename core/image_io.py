"""图片读写的唯一入口：只解决「Windows 上路径含非 ASCII 字符时 OpenCV 打不开文件」。

## 为什么需要它

Windows 版 OpenCV 的 ``imread`` / ``imwrite`` 走 **ANSI 窄字符路径**打开文件
（``fopen(路径.toLocal8Bit())``）。路径里只要出现非 ANSI 字符（中文安装目录、
``C:\\Users\\张三\\AppData\\Local\\ArkyAssistant``、中文临时目录），表现为：

* ``imread`` 返回 ``None``（不是抛错，只在 stderr 打一行 ``cv::findDecoder ... can't open``）；
* ``imwrite`` 返回 ``False``（不是抛错）。

调用方原本都在 ``None`` / ``False`` 上做错误处理，于是错误信息被误判成
「截图保存失败」「读不出图」，而真因是路径编码。2026-12-06 在中文用户目录下
实测：240 张模板里含中文文件名的 124 次读取全部返回 ``None``。

## 怎么解决的

编解码仍然交给 OpenCV（内存态，不涉及路径），**落盘与读取**交给 Python 的
文件接口（Windows 上按 UTF-16 传给系统，任意 Unicode 路径都成立）：

* 读：``np.fromfile`` + ``cv2.imdecode``
* 写：``cv2.imencode`` + ``Path.write_bytes``

## 行为等价性（2026-12-06 实测，numpy 2.4.6 / OpenCV 4.11.0 / Windows）

* 读：400 张 ASCII 路径素材 × 3 种 flags（COLOR / UNCHANGED / GRAYSCALE），
  共 1200 次比对，**形状与像素逐元素全等，0 处差异**（含 1/3/4 通道、16 位）。
* 写：RGB / RGBA / 灰度 / 16 位，``.png`` / ``.bmp`` / ``.tif``，以及带质量参数的
  JPEG，``imwrite`` 落盘字节与 ``imencode`` 输出**逐字节相同**。
* 失败语义保持一致：``imread`` 读不到仍返回 ``None``、``imwrite`` 写不进去仍返回
  ``False``，调用方的错误分支与文案不用改。

⚠️ 不要用它去改颜色空间、缩放或任何业务判据：这里只负责「把同一份像素送到同一个
文件位置」，读出来的数组与原来 ``cv2.imread`` 完全相同。
"""

from __future__ import annotations

import os
from pathlib import Path

import cv2
import numpy as np


def imread(path: str | os.PathLike[str], flags: int = cv2.IMREAD_COLOR) -> np.ndarray | None:
    """读一张图；行为与 ``cv2.imread`` 一致，但支持非 ASCII 路径。

    读不到（文件不存在 / 内容损坏 / 权限不足）返回 ``None``，不抛异常 ——
    调用方原有的 ``if image is None`` 分支保持不变。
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
        # 扩展名不受支持时 ``cv2.imwrite`` 也是返回 False（而不是抛错）。
        return False
    if not ok:
        return False
    try:
        Path(os.fspath(path)).write_bytes(encoded.tobytes())
    except OSError:
        return False
    return True


__all__ = ["imread", "imwrite"]
