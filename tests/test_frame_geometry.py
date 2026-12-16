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


def test_render_view_recovers_exact_pixels_without_copy_or_interpolation():
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    frame[0, 0], frame[-1, -1] = (1, 137, 224), (44, 52, 62)
    canvas = frame_geometry.embed_render_frame(frame)
    canvas.setflags(write=False)
    view = frame_geometry.render_view(canvas)
    np.testing.assert_array_equal(view, frame)
    assert np.shares_memory(view, canvas)
    assert not view.flags.writeable


@pytest.mark.parametrize(("shape", "dtype"), [
    ((1080, 1920, 3), np.uint8),
    ((1132, 1982, 4), np.uint8),
    ((1132, 1982, 3), np.float32),
])
def test_render_view_does_not_coerce_another_coordinate_space(shape, dtype):
    with pytest.raises(ValueError, match="legacy RGB canvas"):
        frame_geometry.render_view(np.zeros(shape, dtype=dtype))


@pytest.mark.parametrize("point", [(0, 0), (1919, 0), (0, 1079), (1919, 1079), (1818, 486)])
def test_content_point_projection_is_an_exact_inverse(point):
    legacy_point = frame_geometry.to_legacy_point(point)
    assert legacy_point is not None
    assert frame_geometry.to_render_point(legacy_point) == point


@pytest.mark.parametrize("point", [(-1, 0), (1920, 486), (12, -1), (12, 1080)])
def test_outside_content_cannot_project_into_legacy_padding(point):
    assert frame_geometry.to_legacy_point(point) is None
