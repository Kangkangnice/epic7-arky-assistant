"""Strict parsing for AOSP screencap's opaque RGBA8888/sRGB wire format."""

from struct import Struct

import cv2
import numpy as np


_RAW_HEADER = Struct("<IIII")


class RawFrameError(ValueError):
    """The payload does not establish an opaque unrotated RGB image."""


def decode_opaque_rgba_bgr(payload: bytes, size: tuple[int, int]) -> np.ndarray:
    """Decode only the 16-byte, tightly packed RGBA format; don't infer variants."""
    width, height = size
    if len(payload) != _RAW_HEADER.size + width * height * 4:
        raise RawFrameError("raw frame size")
    if _RAW_HEADER.unpack_from(payload) != (width, height, 1, 1):
        raise RawFrameError("raw dimensions, pixel format or color space")
    rgba = np.frombuffer(payload, dtype=np.uint8, offset=_RAW_HEADER.size).reshape(height, width, 4)
    if np.any(rgba[:, :, 3] != 255):
        raise RawFrameError("raw alpha is not opaque")
    return cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGR)
