"""Physical-frame contracts for guild dot, support limit and row-number readers."""
import cv2
import numpy as np
import pytest

from auto_game_unified.games.epic7 import knights_donation, knights_support_digits
from auto_game_unified.games.epic7.evidence import knights_donation as evidence


@pytest.mark.parametrize("shape,dtype", [
    ((1071, 1904, 3), np.uint8),
    ((1080, 1920, 3), np.float32),
    ((1080, 1920), np.uint8),
    ((1080, 1920, 4), np.uint8),
])
def test_invalid_original_frame_is_neither_measured_nor_used(monkeypatch, shape, dtype):
    def forbidden(*args, **kwargs):
        pytest.fail("invalid frame must not reach visual scoring or OCR")

    monkeypatch.setattr(evidence, "_dot_mask", forbidden)
    monkeypatch.setattr(knights_donation, "_read_region", forbidden)
    monkeypatch.setattr(knights_support_digits, "_patches", forbidden)
    frame = np.zeros(shape, dtype=dtype)
    assert evidence.find_dot(frame, "milestone") is None
    assert knights_donation.read_support_limit_used(frame) is None
    assert knights_support_digits.read_row_numbers_ocr(frame, (1681, 517)) == knights_support_digits.RowNumbers(None, None)


def test_guild_dot_uses_exact_declared_physical_region():
    # Controlled red dot, not a real screenshot: validate the geometry boundary.
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    cv2.circle(frame, (45, 35), 7, (255, 0, 0), -1)
    assert evidence.find_dot(frame, "milestone", region=(20, 10, 80, 60)) == (45, 35)
    local = frame[10:70, 20:100]
    assert evidence.find_dot(local, "milestone", reference_size=(80, 60),
                             region=(0, 0, 80, 60)) == (25, 25)
    assert evidence.find_dot(local, "milestone", reference_size=(80, 60),
                             region=(0, 0, 81, 60)) is None


def test_support_limit_reader_uses_original_pixel_region(monkeypatch):
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    pattern = np.indices((20, 40, 3), sparse=True)
    frame[40:60, 60:100] = ((pattern[0] + pattern[1] * 2 + pattern[2] * 3) % 251).astype(np.uint8)

    calls = []

    def read(pixels, shape, scale):
        calls.append((pixels, shape))
        return [("170/200", 0.95, (20, 10))]

    monkeypatch.setattr(knights_donation, "_read_region", read)
    assert knights_donation.read_support_limit_used(frame, region=(60, 40, 40, 20)) == 170
    assert calls and all(shape == (20, 40, 3) and pixels == frame[40:60, 60:100].tobytes()
                         for pixels, shape in calls)
    calls.clear()
    assert knights_donation.read_support_limit_used(frame, region=(1900, 1030, 40, 20)) is None
    assert not calls


@pytest.mark.parametrize("confidence", (float("nan"), float("inf"), float("-inf"), 0.69))
def test_support_limit_requires_finite_confidence(monkeypatch, confidence):
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    monkeypatch.setattr(knights_donation, "_read_region", lambda *_: [("0/200", confidence, (0, 0))])
    assert knights_donation.read_support_limit_used(frame) is None
