"""Shared lazy OCR engine lifecycle; no route-specific parsing or permissions.

公共短文字和数字使用单线程，按游戏画面原方向识别。秘密商店的独立配置
保留方向分类并单独缓存。账号、竞技场积分和支线倒计时使用各自的默认配置。
安装自检使用新构造并传播实际依赖错误。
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
    """按配置复用引擎；shop_fast_literal 仅用于秘密商店显式调用。失败或安装自检不缓存。"""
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
                # RapidOCR 1.2.3 only reads the angle switch at construction.
                if not shop_fast_literal:
                    options["use_angle_cls"] = False
                engine = _literal_engine(RapidOCR, options)
            else:
                engine = RapidOCR(**options)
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
