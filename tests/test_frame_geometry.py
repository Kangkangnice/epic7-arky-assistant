"""双端旧画布的像素与输入坐标契约。"""

import numpy as np
import pytest

from auto_game_unified.core import frame_geometry


@pytest.mark.parametrize("noncontiguous", [False, True])
def test_embedded_frame_preserves_rgb_without_resizing(noncontiguous):
    frame = np.empty((1080, 1920, 3), dtype=np.uint8)
    frame[:] = (3, 49, 221)
    frame[0, 0] = (211, 7, 35)
    frame[-1, -1] = (15, 199, 2)
    if noncontiguous:
        frame = frame[:, ::-1]
        assert not frame.flags.c_contiguous

    canvas = frame_geometry.embed_render_frame(frame)

    assert canvas.shape == (1132, 1982, 3)
    assert canvas.dtype == np.uint8
    np.testing.assert_array_equal(canvas[52:, :1920], frame)
    assert not np.any(canvas[:52])
    assert not np.any(canvas[:, 1920:])
    assert not np.shares_memory(canvas, frame)


@pytest.mark.parametrize(
    ("point", "expected"),
    [
        ((0, 52), (0, 0)),
        ((1919, 52), (1919, 0)),
        ((0, 1131), (0, 1079)),
        ((1919, 1131), (1919, 1079)),
        ((1857, 797), (1857, 745)),
        ((-1, 52), None),
        ((1, -1), None),
        ((0, 51), None),
        ((1920, 52), None),
        ((1981, 1131), None),
        ((0, 1132), None),
    ],
)
def test_render_point_translates_only_the_legacy_top_and_rejects_padding(point, expected):
    assert frame_geometry.to_render_point(point) == expected
