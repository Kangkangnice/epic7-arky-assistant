"""公共动态数字识别。用确定的 OCR 返回值验证映射、回退与拒绝条件。"""
import numpy as np
import pytest

from auto_game_unified.core import vision_numbers as numbers


@pytest.fixture
def engine(monkeypatch):
    numbers._recognize.cache_clear()
    monkeypatch.setattr(numbers, "get_ocr_engine", lambda **kw: object())
    calls = []
    results = []

    def infer(_, image, **options):
        calls.append(image)
        return results.pop(0), None

    monkeypatch.setattr(numbers, "run_ocr", infer)
    yield calls, results
    numbers._recognize.cache_clear()


def test_mapped_crop_zoom_fallback_and_cache(engine):
    calls, results = engine
    frame = np.zeros((40, 80, 3), dtype=np.uint8)
    frame[6:16, 10:30] = (1, 2, 3)
    results.extend([[("38/38", 0.64)], [("38/38", 0.78)]])
    for _ in range(2):
        assert numbers.read_fraction(frame, (5, 3, 10, 5), (40, 20)) == (38, 38)
    assert [img.shape for img in calls] == [(20, 40, 3), (10, 20, 3)]
    assert np.all(calls[1] == (3, 2, 1))
    frame[6, 10] = 0
    results.append([("9/38", 0.9)])
    assert numbers.read_fraction(frame, (5, 3, 10, 5), (40, 20)) == (9, 38)
    assert len(calls) == 3


@pytest.mark.parametrize("first,second", [
    ([("38/38", 0.69)], [("38/38", 0.69)]),
    ([("37/38", 0.69)], [("38/38", 0.97)]),
    ([("38/38", float("nan"))], None),
    ([("1/1", 0.94), ("0/1", 0.97)], None),
    ([("0/0", 0.9)], [("39/38", 0.99)]),
    (None, [("3?/38", 0.99)]),
])
def test_unclear_fraction_does_not_authorize_action(engine, first, second):
    engine[1].extend([first, second])
    assert numbers.read_fraction(np.zeros((8, 12, 3), np.uint8), (0, 0, 12, 8), (12, 8)) is None


@pytest.mark.parametrize("text,expected", [("0%", 0), ("99%", 99), ("100%", 100),
                                            ("101%", None), ("100", None), ("-1%", None)])
def test_percentage_requires_valid_unit_and_range(engine, text, expected):
    engine[1].extend([[(text, 0.95)]] * 2)
    assert numbers.read_percentage(np.zeros((8, 12, 3), np.uint8), (0, 0, 12, 8), (12, 8)) == expected


@pytest.mark.parametrize(("method", "text", "expected"), [
    ("fraction", "38/38", (38, 38)),
    ("percentage", "100%", 100),
])
def test_original_coordinates_use_exact_ocr_image(engine, method, text, expected):
    import cv2
    calls, results = engine
    frame = np.indices((1080, 1920, 3), sparse=True)
    rgb = ((frame[0] * 11 + frame[1] * 7 + frame[2] * 29) % 251).astype(np.uint8)
    reader = getattr(numbers, f"read_{method}")
    results.append([(text, 0.95)])
    assert reader(rgb, (851, 192, 218, 48), (1920, 1080)) == expected
    assert len(calls) == 1
    crop = cv2.cvtColor(rgb[192:240, 851:1069], cv2.COLOR_RGB2BGR)
    np.testing.assert_array_equal(calls[0], cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))


@pytest.mark.parametrize("shape", [(1132, 1982, 3), (815, 1426, 3)])
@pytest.mark.parametrize("method", ["fraction", "percentage"])
def test_non_original_frame_is_not_resized_into_a_number(engine, shape, method):
    reader = getattr(numbers, f"read_{method}")
    assert reader(np.zeros(shape, np.uint8), (851, 192, 218, 48), (1920, 1080)) is None
    assert not engine[0]


@pytest.mark.parametrize("region", [
    (-1, 10, 10, 10), (0, -1, 20, 10), (0, 0, 10, 0),
    (1916, 10, 20, 10), (10, 1072, 40, 10),
])
def test_original_reader_rejects_out_of_bounds_number_region(engine, region):
    assert numbers.read_fraction(np.zeros((1080, 1920, 3), np.uint8), region, (1920, 1080)) is None
    assert not engine[0]


@pytest.mark.parametrize("method", ["fraction", "percentage"])
def test_portrait_number_reader_rejects_almost_native_size(engine, method):
    reader = getattr(numbers, f"read_{method}")
    assert reader(np.zeros((1904, 1071, 3), np.uint8), (400, 300, 40, 30), (1080, 1920)) is None
    assert not engine[0]
