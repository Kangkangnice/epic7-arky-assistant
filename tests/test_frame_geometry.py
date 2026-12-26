"""双端旧画布的像素与输入坐标契约。"""

import numpy as np
import pytest

from auto_game_unified.tools import legacy_frame_archive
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

    canvas = legacy_frame_archive.embed_render_frame(frame)

    assert canvas.shape == (1132, 1982, 3)
    assert canvas.dtype == np.uint8
    np.testing.assert_array_equal(canvas[52:, :1920], frame)
    assert not np.any(canvas[:52])
    assert not np.any(canvas[:, 1920:])
    assert not np.shares_memory(canvas, frame)


@pytest.mark.parametrize(("shape", "dtype"), [
    ((1080, 1920, 1), np.uint8),
    ((1080, 1, 3), np.uint8),
    ((1080, 1920, 3), np.float32),
    ((1080, 1920, 3), np.uint16),
])
def test_embedding_refuses_broadcast_or_implicit_pixel_conversion(shape, dtype):
    with pytest.raises(ValueError, match="raw game RGB frame"):
        legacy_frame_archive.embed_render_frame(np.zeros(shape, dtype=dtype))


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
    canvas = legacy_frame_archive.embed_render_frame(frame)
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
    assert frame_geometry.point_for_capture(point, content_pixels=True) == point
    assert frame_geometry.point_for_capture(point, content_pixels=False) == (point[0], point[1] + 52)
    legacy_point = frame_geometry.to_legacy_point(point)
    assert legacy_point is not None
    assert frame_geometry.to_render_point(legacy_point) == point


@pytest.mark.parametrize("point", [(-1, 0), (1920, 486), (12, -1), (12, 1080)])
def test_outside_content_cannot_project_into_legacy_padding(point):
    for content in (True, False):
        with pytest.raises(ValueError):
            frame_geometry.point_for_capture(point, content_pixels=content)
    assert frame_geometry.to_legacy_point(point) is None


@pytest.mark.parametrize(("area", "origin", "zero_edge"), [
    ((20, 80, 12, 7), (20, 28), None),
    ((20, 45, 12, 13), (20, -7), "top"),
    ((1914, 80, 15, 7), (1914, 28), "right"),
    ((1914, 45, 15, 13), (1914, -7), "both"),
])
def test_compatible_window_preserves_exact_rgb_and_origin(area, origin, zero_edge):
    source = np.full((1080, 1920, 3), (21, 49, 211), dtype=np.uint8)
    canvas = legacy_frame_archive.embed_render_frame(source)

    roi = frame_geometry.compatible_render_roi(canvas, area)
    assert roi is not None and roi.origin == origin
    assert not roi.pixels.flags.writeable and canvas.flags.writeable
    x, y, w, h = area
    np.testing.assert_array_equal(roi.pixels, canvas[y:y + h, x:x + w])
    assert np.shares_memory(roi.pixels, canvas)
    if zero_edge in ("top", "both"):
        assert not np.any(roi.pixels[:7])
    if zero_edge in ("right", "both"):
        assert not np.any(roi.pixels[:, 6:])


@pytest.mark.parametrize("area", [
    (0, 0, 10, 52), (1920, 52, 62, 20), (1900, 52, 100, 20),
    (0, 1131, 20, 2), (0, -1, 20, 5), (10, 52, 0, 8),
])
def test_compatible_window_requires_supported_bounds_and_some_game_pixels(area):
    source = np.full((1080, 1920, 3), (21, 49, 211), dtype=np.uint8)
    canvas = legacy_frame_archive.embed_render_frame(source)
    assert frame_geometry.compatible_render_roi(canvas, area) is None


def test_compatible_window_refuses_nonzero_historical_padding_and_wrong_frame_shape():
    source = np.zeros((1080, 1920, 3), dtype=np.uint8)
    canvas = legacy_frame_archive.embed_render_frame(source)
    area = (1910, 45, 30, 40)
    assert frame_geometry.compatible_render_roi(canvas, area) is not None
    canvas[56, 1928] = (1, 0, 0)
    assert frame_geometry.compatible_render_roi(canvas, area) is None
    assert frame_geometry.compatible_render_roi(source, area) is None


@pytest.mark.parametrize("area", [
    (650, 140, 850, 170), (1910, 45, 30, 40), (1919, 1131, 8, 3),
    (0, 0, 10, 52), (16, 250, 8, 0), (690, 1080, 800, 52),
])
@pytest.mark.parametrize("truncated", [False, True])
def test_anchored_region_keeps_exact_legacy_pixels_at_content_and_padding_edges(area, truncated):
    canvas = legacy_frame_archive.embed_render_frame(np.zeros((1080, 1920, 3), dtype=np.uint8))
    canvas[45:52] = (31, 64, 128)
    canvas[:, 1920:] = (251, 37, 8)
    canvas[51:53, 1919:1921] = (71, 29, 182)
    canvas[209:215, 661:665] = (17, 213, 181)
    if truncated:
        canvas = canvas[:-31, :-88]
    x, y, w, h = area

    new_crop = frame_geometry.crop_at_legacy_region(canvas, area)

    np.testing.assert_array_equal(new_crop, canvas[y:y + h, x:x + w])
    assert not new_crop.size or np.shares_memory(new_crop, canvas)


@pytest.mark.parametrize(("region", "visible"), [
    ((20, 80, 12, 7), (20, 28, 12, 7)),
    ((1914, 45, 15, 13), (1914, 0, 6, 6)),
    ((1920, 52, 12, 7), None),
    ((1919, 51, 2, 2), (1919, 0, 1, 1)),
    ((0, 0, 1982, 1132), (0, 0, 1920, 1080)),
])
def test_raw_roi_only_exposes_pixels_from_capture(region, visible, monkeypatch):
    source = np.full((1080, 1920, 3), (71, 29, 182), dtype=np.uint8)
    canvas = legacy_frame_archive.embed_render_frame(source)

    def forbid_embed(*_args):
        pytest.fail("a raw region must not allocate a full legacy canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_embed)
    raw = frame_geometry.render_roi_for_legacy_region(source, region)
    if visible is None:
        assert raw is None
    else:
        x, y, w, h = visible
        assert raw is not None and raw.origin == (x, y)
        assert not raw.pixels.flags.writeable and source.flags.writeable
        assert np.shares_memory(raw.pixels, source)
        np.testing.assert_array_equal(raw.pixels, source[y:y + h, x:x + w])
        assert raw.content_point((w - 1, h - 1)) == (x + w - 1, y + h - 1)
    with pytest.raises(ValueError, match="raw game RGB frame"):
        frame_geometry.render_roi_for_legacy_region(canvas, region)


def test_raw_matcher_clips_an_overhanging_search_box_to_the_real_right_edge():
    source = np.full((1080, 1920, 3), (21, 49, 211), dtype=np.uint8)
    region = (1600, 350, 400, 220)
    assert frame_geometry.render_roi_for_legacy_region(source, region) is None
    roi = frame_geometry.render_roi_for_legacy_region(source, region, clip_reference=True)
    assert roi is not None and roi.origin == (1600, 298)
    assert roi.pixels.shape == (220, 320, 3)
    assert np.shares_memory(source, roi.pixels)
    np.testing.assert_array_equal(roi.pixels, source[298:518, 1600:])
