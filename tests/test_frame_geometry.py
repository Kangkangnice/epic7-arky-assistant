"""One fixed geometry contract for both PC and ADB capture/input."""
import numpy as np
import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.pc_window import Epic7PcWindow
from auto_game_unified.core.window import Epic7Window


def test_both_backends_preserve_identical_pixels_and_padding():
    source = np.zeros((1080, 1920, 3), dtype=np.uint8)
    source[0, 0] = (11, 22, 33)
    source[-1, -1] = (44, 55, 66)
    source[200:240, 300:350] = (91, 117, 203)
    expected = np.zeros((1132, 1982, 3), dtype=np.uint8)
    expected[52:, :1920] = source
    for backend in (Epic7Window, Epic7PcWindow):
        result = backend._legacy_canvas(source)
        np.testing.assert_array_equal(result, expected)
        assert not np.shares_memory(result, source)


@pytest.mark.parametrize("point,expected", [
    ((0, 52), (0, 0)),
    ((1919, 52), (1919, 0)),
    ((0, 1131), (0, 1079)),
    ((1919, 1131), (1919, 1079)),
])
def test_inclusive_render_corners(point, expected):
    for area in ("安卓渲染区", " PC 游戏渲染区"):
        assert frame_geometry.to_render_point(point, render_area=area, action="点击") == expected
    assert Epic7Window._to_render(object(), point, "点击") == expected


@pytest.mark.parametrize("point", [
    (-1, 52), (0, 51), (1920, 52), (0, 1132), (1981, 1131), (0, -1),
])
@pytest.mark.parametrize("action", ["点击", "滑动", "滚动"])
def test_padding_and_outside_are_rejected(point, action):
    for area in ("安卓渲染区", " PC 游戏渲染区"):
        with pytest.raises(RuntimeError) as exc:
            frame_geometry.to_render_point(point, render_area=area, action=action)
        assert str(exc.value) == f"拒绝在{area}外{action}：{point}"


def test_capture_size_errors_keep_backend_context():
    source = np.zeros((720, 1280, 3), dtype=np.uint8)
    for backend, expected in (
        (Epic7Window, "模拟器画面尺寸异常：1280x720；应为 1920x1080"),
        (Epic7PcWindow, "PC 游戏截图尺寸异常：1280x720；预期 1920x1080"),
    ):
        with pytest.raises(RuntimeError) as exc:
            backend._legacy_canvas(source)
        assert str(exc.value) == expected
