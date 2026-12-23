"""Shared lazy OCR engine lifecycle; no route-specific parsing or permissions.

Preserve the three existing constructor configurations. Numeric readings use
the max detector limit, short literals also use one inference thread, and
account identity retains the library defaults. Installation self-checks use
a fresh real constructor and propagate the actual dependency error.
"""
from __future__ import annotations

from threading import RLock, get_ident
from typing import Any

import numpy as np


_LOCK = RLock()
_ENGINES: dict[tuple[bool, bool, bool], tuple[Any, Any]] = {}


def _literal_engine(factory: Any, options: dict[str, Any]) -> Any:
    # RapidOCR 1.2.3 ignores constructor thread options. Only override the
    # options created on this thread while holding the engine construction lock.
    try:
        from rapidocr_onnxruntime import utils
        original = utils.SessionOptions
    except (ImportError, AttributeError):
        return factory(**options)

    owner = get_ident()

    def session_options():
        config = original()
        if get_ident() == owner:
            config.intra_op_num_threads = 1
            config.inter_op_num_threads = 1
        return config

    utils.SessionOptions = session_options
    try:
        return factory(**options)
    finally:
        utils.SessionOptions = original


def get_ocr_engine(
    *, single_threaded: bool = False, account_defaults: bool = False,
    fresh: bool = False, strict: bool = False, shop_fast_literal: bool = False,
) -> Any:
    """Reuse the same profile; never cache a failed or self-check construction."""
    if account_defaults and single_threaded:
        raise ValueError("Conflicting OCR profiles")
    if shop_fast_literal and not single_threaded:
        raise ValueError("Shop literal profile requires single_threaded")
    key = (single_threaded, account_defaults, shop_fast_literal)
    with _LOCK:
        try:
            from rapidocr_onnxruntime import RapidOCR

            cached = _ENGINES.get(key)
            if not fresh and cached is not None and cached[0] is RapidOCR:
                return cached[1]
            options: dict[str, Any] = {}
            if not account_defaults:
                options.update(det_limit_type="max", det_model_path=None)
            if single_threaded:
                options.update(intra_op_num_threads=1, inter_op_num_threads=1)
            engine = _literal_engine(RapidOCR, options) if shop_fast_literal else RapidOCR(**options)
        except Exception:  # noqa: BLE001 - unavailable OCR is not readable evidence
            if strict:
                raise
            return None
        if not fresh:
            _ENGINES[key] = (RapidOCR, engine)
        return engine


def verify_ocr_installation() -> None:
    """Construct the existing numeric profile even if a cached engine exists."""
    get_ocr_engine(fresh=True, strict=True)


def run_ocr(engine: Any, image: np.ndarray, **options: Any) -> Any:
    """Serialize inference on reused engines; preserve caller input and options."""
    with _LOCK:
        return engine(image, **options)
