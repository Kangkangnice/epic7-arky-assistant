"""Invalid matcher scores must never become action candidates."""
from collections import OrderedDict
from unittest.mock import patch

import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.core.vision_policy import GeometryResult


@pytest.mark.parametrize("color", [(68, 135, 235), (255, 255, 255)])
@pytest.mark.parametrize("cached", [False, True])
def test_uniform_white_mask_cannot_locate_a_control(color, cached, monkeypatch):
    monkeypatch.setattr(matcher, "MATCH_CACHE_ENABLED", cached)
    monkeypatch.setattr(matcher, "_MATCH_CACHE", OrderedDict())
    screen = np.zeros((40, 40, 3), dtype=np.uint8)
    template = np.full((12, 12, 3), color, dtype=np.uint8)
    mode = matcher.MATCH_MODE_WHITE_MASK
    assert matcher.find_template(screen, template, .90, mode=mode) is None
    assert matcher.measure_template_score(screen, template, mode=mode) is None
    assert matcher.locate_with_fallback("watch_button", screen, template, .80, mode=mode) is None
    scan = matcher.scan_repeated_with_fallback("watch_button", screen, template, .80, mode=mode)
    assert scan.rejection == "uninformative_template"
    # 剧情等路线也会先按颜色生成单通道掩膜，再交给原样入口。
    assert matcher.find_best_template(matcher.white_mask(screen), matcher.white_mask(template)) is None


@pytest.mark.parametrize("score", [float("nan"), float("inf"), float("-inf")])
def test_action_locators_fail_closed_on_nonfinite_scores(score):
    image = np.zeros((10, 10, 3), dtype=np.uint8)
    match = matcher.Match((5, 5), score)
    with patch.object(matcher, "find_best_template", return_value=match):
        assert matcher.find_template(image, image, .8) is None
    with matcher.experimental_match_policy(lambda *args: match):
        assert matcher.locate_with_fallback("test", image, image, .8) is None
    assert GeometryResult(match, None, (), "invalid", False).compatibility_score is None
