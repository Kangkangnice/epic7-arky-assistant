"""Invalid matcher scores must never become action candidates."""
from unittest.mock import patch

import numpy as np
import pytest

from auto_game_unified.core import matcher
from auto_game_unified.core.vision_policy import GeometryResult


@pytest.mark.parametrize("score", [float("nan"), float("inf"), float("-inf")])
def test_action_locators_fail_closed_on_nonfinite_scores(score):
    image = np.zeros((10, 10, 3), dtype=np.uint8)
    match = matcher.Match((5, 5), score)
    with patch.object(matcher, "find_best_template", return_value=match):
        assert matcher.find_template(image, image, .8) is None
    with matcher.experimental_match_policy(lambda *args: match):
        assert matcher.locate_with_fallback("test", image, image, .8) is None
    assert GeometryResult(match, None, (), "invalid", False).compatibility_score is None
