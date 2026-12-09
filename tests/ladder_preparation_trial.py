"""Per-request transform sharing, with exact bytes and fresh verification.

A single search representation and a few effective template resize outputs
live only during a synchronous ladder. No score or business result is cached.
"""
from collections import Counter
from contextlib import contextmanager
import json
import os
from pathlib import Path
from threading import get_ident

import cv2
import numpy as np

from auto_game_unified.core import matcher, vision_session


MIB = 1024**2
MIN_SEARCH = 16 * 1024
SEARCH_LIMIT = 2 * MIB
RESIZE_LIMIT = 2 * MIB


def native_functions():
    return (
        matcher._prepare, matcher.white_mask, matcher._template_search,
        matcher._prepare_search, matcher._resize_template, matcher.best_match,
        matcher.find_best_template, matcher._strict_scan_response,
        matcher.scan_unique_template, matcher.scan_repeated_templates,
        vision_session._locate, cv2.GaussianBlur, cv2.inRange,
        cv2.resize, cv2.matchTemplate, cv2.minMaxLoc, np.array_equal,
    )


def valid(image):
    return (
        type(image) is np.ndarray and image.dtype == np.uint8
        and image.ndim in (2, 3)
        and (image.ndim == 2 or image.shape[2] == 3)
        and image.size > 0 and all(s > 0 for s in image.strides)
    )


def shape_key(image):
    return image.shape, image.dtype.str, image.strides


def parameters():
    return (
        matcher.SMOOTH_SIGMA, matcher.white_mask.__defaults__,
        cv2.getNumThreads(), cv2.useOptimized(), cv2.ocl.useOpenCL(),
    )


class Ladder:
    def __init__(self, trial):
        self.trial = trial
        self.search = None
        self.template = None
        self.resizes = {}
        self.resize_bytes = 0

    def safe(self):
        return (
            get_ident() == self.trial.thread
            and native_functions() == self.trial.functions
            and matcher._MATCH_ENTRIES.get() is None
            and matcher._MATCH_POLICY.get() is None
            and matcher._MATCH_OBSERVER.get() is None
            and matcher._DIRECT_MATCH_OBSERVER.get() is None
        )

    def prepare_search(self, image, mode):
        stats = self.trial.stats
        stats["prepare_calls"] += 1
        if not (
            self.safe() and valid(image)
            and MIN_SEARCH <= image.nbytes <= SEARCH_LIMIT
            and mode in (matcher.MATCH_MODE_SMOOTH, matcher.MATCH_MODE_WHITE_MASK)
        ):
            stats["prepare_bypass"] += 1
            return matcher._prepare(image, mode)
        key = (shape_key(image), mode, parameters())
        prior = self.search
        if prior is not None and prior[0] == key and np.array_equal(prior[1], image):
            stats["prepare_hits"] += 1
            result = prior[2]
            if self.trial.verify:
                fresh = matcher._prepare(image, mode)
                assert np.array_equal(fresh, result), "ladder search transform differs"
                stats["prepare_verified"] += 1
            return result
        result = matcher._prepare(image, mode)
        self.search = (key, image.copy(), result)
        stats["prepare_misses"] += 1
        return result

    def resize(self, image, size, interpolation):
        stats = self.trial.stats
        stats["resize_calls"] += 1
        if not (
            self.safe() and valid(image) and image.nbytes <= RESIZE_LIMIT
            and type(size) is tuple and len(size) == 2
            and all(type(n) is int and n > 0 for n in size)
            and interpolation in (cv2.INTER_AREA, cv2.INTER_CUBIC)
        ):
            stats["resize_bypass"] += 1
            return cv2.resize(image, size, interpolation=interpolation)
        key = (shape_key(image), parameters())
        prior = self.template
        if prior is None or prior[0] != key or not np.array_equal(prior[1], image):
            self.template = (key, image.copy())
            self.resizes.clear()
            self.resize_bytes = image.nbytes
        variant = (size, interpolation)
        result = self.resizes.get(variant)
        if result is not None:
            stats["resize_hits"] += 1
            if self.trial.verify:
                fresh = cv2.resize(image, size, interpolation=interpolation)
                assert np.array_equal(fresh, result), "ladder resize differs"
                stats["resize_verified"] += 1
            return result
        result = cv2.resize(image, size, interpolation=interpolation)
        stats["resize_misses"] += 1
        if self.resize_bytes + result.nbytes <= RESIZE_LIMIT and len(self.resizes) < 16:
            self.resizes[variant] = result
            self.resize_bytes += result.nbytes
        return result


class LadderTrial:
    def __init__(self, *, verify=False):
        self.verify = verify
        self.thread = get_ident()
        self.functions = native_functions()
        self.stats = Counter()

    @contextmanager
    def scope(self):
        if (
            get_ident() != self.thread or native_functions() != self.functions
            or matcher._MATCH_ENTRIES.get() is not None
            or matcher._MATCH_POLICY.get() is not None
            or matcher._MATCH_OBSERVER.get() is not None
            or matcher._DIRECT_MATCH_OBSERVER.get() is not None
        ):
            yield
            return
        self.stats["scopes"] += 1
        ladder = Ladder(self)
        prep = matcher._LADDER_PREPARE_SEARCH.set(ladder.prepare_search)
        resize = matcher._LADDER_RESIZE.set(ladder.resize)
        try:
            yield
        finally:
            matcher._LADDER_RESIZE.reset(resize)
            matcher._LADDER_PREPARE_SEARCH.reset(prep)


def pytest_addoption(parser):
    parser.addoption("--ladder-preparation", choices=("off", "verify", "reuse"), default="off")


def pytest_configure(config):
    mode = config.getoption("--ladder-preparation")
    config._ladder_preparation_trial = None
    if mode != "off":
        trial = LadderTrial(verify=mode == "verify")
        config._ladder_preparation_trial = (
            trial, matcher._LADDER_FACTORY.set(trial.scope),
        )


def pytest_unconfigure(config):
    state = config._ladder_preparation_trial
    if state is None:
        return
    trial, token = state
    matcher._LADDER_FACTORY.reset(token)
    payload = {"mode": config.getoption("--ladder-preparation"), "stats": dict(trial.stats)}
    output = os.environ.get("EPIC7_LADDER_PREPARATION_STATS")
    if output:
        Path(output).write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print("[ladder-preparation] " + json.dumps(payload), flush=True)
