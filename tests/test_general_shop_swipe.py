from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from auto_game_unified.games.epic7 import general_shop_swipe as shop
from auto_game_unified.tests.fixture_images import read_rgb_fixture


ROOT = Path(__file__).parent / "fixtures" / "epic7_general_shop"
START, END = (1380, 447), (710, 447)


def test_shop_scroll_requires_two_matching_receipts_from_separate_frames():
    before, after = (read_rgb_fixture(ROOT / f"{name}.png") for name in ("start", "shifted"))
    window = Mock(input_mode="background")
    window.capture.side_effect = [before, before, after, after]
    shop.swipe(window, START, END, 480)
    window.drag_background.assert_called_once_with(START, END, 480)
    window.log_shop_displacement.assert_called_once_with(-39)
    window.swipe.assert_not_called()


def test_overlay_and_missing_receipt_never_fall_back_to_foreground(monkeypatch):
    frame = read_rgb_fixture(ROOT / "start.png")
    window = Mock(input_mode="background")
    masked = frame.copy()
    masked[165:263, 468:723] = 0
    window.capture.return_value = masked
    with pytest.raises(RuntimeError, match="来源"):
        shop.swipe(window, START, END, 480)
    window.drag_background.assert_not_called()
    window.capture.return_value = frame
    ticks = iter((0, 1, 3))
    monkeypatch.setattr(shop, "monotonic", lambda: next(ticks))
    with pytest.raises(RuntimeError, match="位移"):
        shop.swipe(window, START, END, 480)
    window.drag_background.assert_called_once()
    window.swipe.assert_not_called()


def test_other_pages_and_foreground_keep_the_original_gesture():
    window = Mock(input_mode="background")
    window.capture.return_value = np.zeros((1132, 1982, 3), dtype=np.uint8)
    shop.swipe(window, START, END, 480)
    window.swipe.assert_called_once_with(START, END, 480)
    window.input_mode = "foreground"
    shop.swipe(window, START, END, 480)
    assert window.capture.call_count == 1 and window.swipe.call_count == 2
