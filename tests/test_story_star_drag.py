"""验证暂停路线的输入接线，不依赖已经下线的实机模板。"""
from unittest.mock import Mock

import numpy as np
import pytest

from auto_game_unified.core.runtime import ManualStop, Runtime
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.story_star import StoryStarRunner


@pytest.mark.parametrize(
    ("action", "start", "end"),
    [
        ("scroll-chapters", (1100, 760), (750, 760)),
        ("scroll-chapters-left", (830, 760), (1530, 760)),
        ("scroll-stages", (200, 700), (200, 580)),
    ],
)
def test_story_star_lists_use_drag_in_the_correct_direction(action, start, end):
    click, swipe = Mock(), Mock()
    runner = StoryStarRunner.__new__(StoryStarRunner)
    runner.runtime = Runtime(lambda: np.zeros((1132, 1982, 3), dtype=np.uint8), click, swipe=swipe)
    runner._actions = 0
    runner._perform_action(RouteAction(action, start))
    swipe.assert_called_once_with(start, end, 500)
    click.assert_not_called()


def test_requested_stop_prevents_story_star_drag():
    swipe = Mock()
    runner = StoryStarRunner.__new__(StoryStarRunner)
    runner.runtime = Runtime(
        lambda: np.zeros((1132, 1982, 3), dtype=np.uint8), Mock(), swipe=swipe, stop_requested=lambda: True,
    )
    runner._actions = 0
    with pytest.raises(ManualStop):
        runner._perform_action(RouteAction("scroll-chapters", (1100, 760)))
    swipe.assert_not_called()
