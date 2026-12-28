"""Prove every cached RGB fixture returned to the measured tests equals the fresh decode."""
from collections import Counter
from functools import wraps
import json
import os
from pathlib import Path
import cv2
import numpy as np
import pytest
from auto_game_unified.tests import fixture_images

CHECKED=Counter()
ORIGINAL=None

@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    global ORIGINAL
    ORIGINAL=fixture_images.read_rgb_fixture
    @wraps(ORIGINAL)
    def verify(path):
        actual=ORIGINAL(path)
        bgr=fixture_images._IMREAD(str(path),cv2.IMREAD_COLOR)
        assert bgr is not None,path
        fresh=cv2.cvtColor(bgr,cv2.COLOR_BGR2RGB)
        assert actual.dtype==fresh.dtype and actual.shape==fresh.shape
        np.testing.assert_array_equal(actual,fresh)
        assert not np.shares_memory(actual,fresh)
        CHECKED[str(Path(path).name)]+=1
        return actual
    fixture_images.read_rgb_fixture=verify

def pytest_unconfigure(config):
    fixture_images.read_rgb_fixture=ORIGINAL
    Path(os.environ["ARKY_FIXTURE_AUDIT"]).write_text(json.dumps({"verified":sum(CHECKED.values()),"by_fixture":dict(CHECKED)},indent=2),encoding="utf-8")
