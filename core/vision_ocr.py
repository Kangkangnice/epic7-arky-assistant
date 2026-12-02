"""Shared lazy OCR engine lifecycle; no route-specific parsing or permissions.

Keep the two previously verified constructor profiles distinct. Reuse the
default profile for numeric readings and the single-thread profile for short
literal regions; changing inference parameters requires separate validation.
"""
from __future__ import annotations

from threading import RLock
from typing import Any

import numpy as np


_LOCK = RLock()
_ENGINES: dict[bool, tuple[Any, Any]] = {}


def get_ocr_engine(*, single_threaded: bool = False) -> Any:
    """Reuse an engine for the same constructor profile; retry failed creation."""
    with _LOCK:
        try:
            from rapidocr_onnxruntime import RapidOCR

            cached = _ENGINES.get(single_threaded)
            if cached is not None and cached[0] is RapidOCR:
                return cached[1]
            options = {"intra_op_num_threads": 1, "inter_op_num_threads": 1} if single_threaded else {}
            engine = RapidOCR(det_limit_type="max", det_model_path=None, **options)
        except Exception:  # noqa: BLE001 - unavailable OCR is not readable evidence
            return None
        _ENGINES[single_threaded] = (RapidOCR, engine)
        return engine


def run_ocr(engine: Any, image: np.ndarray, **options: Any) -> Any:
    """Serialize inference on reused engines; preserve caller input and options."""
    with _LOCK:
        return engine(image, **options)
