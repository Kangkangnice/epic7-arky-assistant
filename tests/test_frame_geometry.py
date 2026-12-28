"""Original game frame shape, physical ROI and input-coordinate contracts."""

import numpy as np
import pytest

from auto_game_unified.core import frame_geometry as geometry


@pytest.mark.parametrize("noncontiguous", [False, True])
def test_original_frame_preserves_rgb_without_resizing(noncontiguous):
    frame = np.full((1080, 1920, 3), (3, 49, 221), np.uint8)
    frame[0, 0] = (211, 7, 35)
    frame[-1, -1] = (15, 199, 2)
    if noncontiguous:
        frame = frame[:, ::-1]
        assert not frame.flags.c_contiguous
    before = frame.copy()
    geometry.require_render_frame(frame)
    roi = geometry.read_content_roi(frame, geometry.ContentSearchRegion((0, 0, 1920, 1080)))
    assert roi.origin == (0, 0)
    np.testing.assert_array_equal(roi.pixels, before)
    assert np.shares_memory(roi.pixels, frame) and frame.flags.writeable
    assert not roi.pixels.flags.writeable


@pytest.mark.parametrize(("shape", "dtype"), [
    ((1080, 1920, 1), np.uint8), ((1080, 1, 3), np.uint8),
    ((1080, 1920, 3), np.float32), ((1080, 1920, 3), np.uint16),
    ((1132, 1982, 3), np.uint8), ((1132, 1982, 4), np.uint8),
    ((540, 960, 3), np.uint8), ((1920, 1080, 3), np.uint8),
    ((1080, 1920), np.uint8),
])
def test_horizontal_frame_refuses_broadcast_padding_or_implicit_conversion(shape, dtype):
    with pytest.raises(ValueError, match="raw game RGB frame"):
        geometry.require_render_frame(np.zeros(shape, dtype=dtype))


@pytest.mark.parametrize(("point", "expected"), [
    ((0, 0), True), ((1919, 0), True), ((0, 1079), True), ((1919, 1079), True),
    ((1857, 745), True), ((1818, 486), True), ((-1, 0), False),
    ((1, -1), False), ((1920, 0), False), ((1981, 1079), False), ((0, 1080), False),
    ((0.0, 0), False), ((True, 1), False), ((0,), False), ([1, 1], False),
])
def test_original_point_validation_keeps_physical_boundaries(point, expected):
    assert geometry.is_content_point(point) is expected


@pytest.mark.parametrize("point", [(0, 0), (1919, 0), (0, 1079), (1919, 1079), (1818, 486)])
def test_single_pixel_roi_has_exact_original_point(point):
    frame = np.zeros((1080, 1920, 3), np.uint8)
    x,y = point
    frame[y,x] = (11,83,221)
    roi = geometry.read_content_roi(frame, geometry.ContentSearchRegion((x,y,1,1)))
    assert roi.content_point((0,0)) == point
    assert tuple(roi.pixels[0,0]) == (11,83,221)
    for invalid in ((-1,0),(0,-1),(1,0),(0,1)):
        with pytest.raises(ValueError):
            roi.content_point(invalid)


@pytest.mark.parametrize("region", [
    (20, 28, 12, 7), (20,0,12,13), (1914,28,6,7), (1914,0,6,6),
    (1919,1079,1,1), (0,0,1920,1080), (650,88,850,170),
])
def test_original_window_reads_exact_visible_pixels_and_origin(region):
    rng = np.random.default_rng(171)
    frame = rng.integers(0,256,(1080,1920,3),np.uint8)
    roi = geometry.read_content_roi(frame, geometry.ContentSearchRegion(region))
    x,y,w,h = region
    assert roi.origin == (x,y)
    np.testing.assert_array_equal(roi.pixels, frame[y:y+h,x:x+w])
    assert not roi.pixels.flags.writeable and frame.flags.writeable
    assert np.shares_memory(roi.pixels,frame)
    assert roi.content_point((w-1,h-1)) == (x+w-1,y+h-1)


@pytest.mark.parametrize("region", [
    (-1,0,10,10), (0,-1,10,10), (0,0,10,0), (1920,0,1,1),
    (1914,0,15,13), (1919,1079,8,3), (1900,0,100,20),
    (690,1028,800,53), (0,0,1982,1132), (0,0,10,1.0),
])
def test_original_window_rejects_any_outside_region_before_reading(region):
    with pytest.raises(ValueError):
        geometry.ContentSearchRegion(region)


@pytest.mark.parametrize("shape", [(1049,1832,3), (1132,1982,3), (1920,1080,3)])
def test_original_window_requires_compatible_frame(shape):
    frame = np.zeros(shape,np.uint8)
    with pytest.raises(ValueError):
        geometry.read_content_roi(frame, geometry.ContentSearchRegion((10,10,20,20)))


def test_original_roi_requires_explicit_region_type():
    frame = np.zeros((1080,1920,3),np.uint8)
    with pytest.raises(TypeError):
        geometry.read_content_roi(frame, (10,10,20,20))


def test_portrait_is_valid_only_in_its_own_direction():
    portrait = np.zeros((1920,1080,3),np.uint8)
    geometry.require_portrait_frame(portrait)
    with pytest.raises(ValueError):
        geometry.require_render_frame(portrait)
    with pytest.raises(ValueError):
        geometry.require_portrait_frame(np.zeros((1080,1920,3),np.uint8))

@pytest.mark.parametrize("reader", ["story_skip", "artwork_wake_veto"])
def test_top_edge_readers_use_only_game_pixels(monkeypatch, reader):
    from auto_game_unified.games.epic7 import battle_controls, story, unknown_screen

    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    native_read = geometry.read_content_roi

    def check_pixels(*args, **kwargs):
        roi = native_read(*args, **kwargs)
        assert np.shares_memory(roi.pixels, raw)
        return roi

    monkeypatch.setattr(geometry, "read_content_roi", check_pixels)
    if reader == "story_skip":
        glyph = np.zeros((24, 30, 3), dtype=np.uint8)
        glyph[2:21, 6:18] = 250
        raw[:24, 1890:] = glyph
        match = story.find_story_skip_button(raw, glyph)
        assert match is not None and match.center == (1905, 12)
    else:
        raw[68:848, :140] = 255
        band = raw[:113, 1780:].reshape(-1, 3)
        # Only 113 × 140 visible pixels contribute to the 8%–85% wake veto.
        # Bright artwork alone cannot confirm battle controls.
        for count, expected in [(1265, False), (1266, True), (13447, True), (13448, False)]:
            band[:count] = 255
            raw[:113, 1780:] = band.reshape(113, 140, 3)
            assert unknown_screen._artwork_wake_veto(raw) is expected
            assert not battle_controls.battle_scene_visible(raw)



def test_blank_original_frame_does_not_confirm_battle_controls():
    from auto_game_unified.games.epic7 import battle_controls

    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    assert battle_controls.observe_battle_controls(raw) == battle_controls.BattleControls.TRANSITION
    assert not battle_controls.battle_scene_visible(raw)
