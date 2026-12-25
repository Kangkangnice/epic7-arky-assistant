"""Lossless ADB PNG recovery, called only after the ordinary decoder fails."""

from __future__ import annotations

import struct
import zlib

import cv2
import numpy as np

_PNG = b"\x89PNG\r\n\x1a\n"
_MAX_BYTES = 16 * 1024 * 1024
_MAX_PREFIX = 4096
_SIGNATURES = tuple(_PNG.replace(b"\n", b"\r" * n + b"\n") for n in range(3))
# These warning families have been observed in public Android capture clients.
# Never accept arbitrary text or display-routing warnings.
_KNOWN_PREFIXES = (
    b"WARNING: linker:", b"Failed to create //.cache for shader cache",
    b"long long=8 fun*=10", b"amdgpu:", b"If they do, bad things may happen!",
)


def decode_verified_png(data: bytes) -> np.ndarray | None:
    """Verify one entire PNG, including chunk CRCs, before using repaired bytes."""
    if len(data) > _MAX_BYTES or not data.startswith(_PNG):
        return None
    view = memoryview(data)
    pos = 8
    size: tuple[int, int] | None = None
    seen_idat = idat_closed = False
    for count in range(4096):
        if pos + 12 > len(view):
            return None
        n, tag = struct.unpack_from(">I4s", view, pos)
        start, end = pos + 8, pos + 8 + n
        if end + 4 > len(view) or not all(65 <= c <= 90 or 97 <= c <= 122 for c in tag):
            return None
        if zlib.crc32(view[pos + 4:end]) != struct.unpack_from(">I", view, end)[0]:
            return None
        if count == 0:
            if tag != b"IHDR" or n != 13:
                return None
            width, height, depth, color, comp, filt, inter = struct.unpack_from(">IIBBBBB", view, start)
            size = width, height
            if size not in {(1920, 1080), (1080, 1920)} or comp or filt or inter not in (0, 1):
                return None
            if color not in {0, 2, 3, 4, 6} or depth not in {1, 2, 4, 8, 16}:
                return None
        elif tag == b"IHDR":
            return None
        if tag == b"IDAT":
            if idat_closed:
                return None
            seen_idat = True
        elif seen_idat:
            idat_closed = True
        if tag == b"IEND":
            if n or not seen_idat or end + 4 != len(view):
                return None
            try:
                frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
            except cv2.error:
                return None
            if frame is None or tuple(frame.shape[1::-1]) != size:
                return None
            return frame
        pos = end + 4
    return None


def recover_png(data: bytes) -> tuple[np.ndarray, str] | None:
    """Recover only a recognized warning prefix or uniform newline expansion.

    A canonical PNG signature that failed decoding is not rewritten.
    """
    if not data or len(data) > _MAX_BYTES or data.startswith(_PNG):
        return None
    matches = [(index, n) for n, sig in enumerate(_SIGNATURES)
               if 0 <= (index := data.find(sig, 0, _MAX_PREFIX + len(sig))) <= _MAX_PREFIX]
    if not matches:
        return None
    index, n = min(matches)
    prefix = data[:index]
    if prefix and (
        not prefix.endswith(b"\n")
        or any(c < 32 and c not in (9, 10, 13) or c > 126 for c in prefix)
        or not all(line.startswith(_KNOWN_PREFIXES) for line in prefix.splitlines())
        or b"display" in prefix.lower()
    ):
        return None
    candidate = data[index:]
    if n:
        candidate = candidate.replace(b"\r" * n + b"\n", b"\n")
    frame = decode_verified_png(candidate)
    if frame is None:
        return None
    return frame, ("prefix_" if index else "") + (f"cr{n}_lf" if n else "png")
