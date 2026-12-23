import subprocess
from struct import pack
import zlib

import cv2
import numpy as np
import pytest


from auto_game_unified.tools import benchmark_shop_adb_capture as diagnostic


@pytest.fixture(autouse=True)
def _small_frame(monkeypatch):
    monkeypatch.setattr(diagnostic, "WIDTH", 3)
    monkeypatch.setattr(diagnostic, "HEIGHT", 2)
    monkeypatch.setattr(diagnostic, "_RAW_BYTES", 16 + 3 * 2 * 4)


def _raw(*, size=(3, 2), pixel_format=1, color_space=1, alpha=255):
    return pack("<IIII", *size, pixel_format, color_space) + bytes((17, 23, 200, alpha)) * 6


def _gzip(data):
    return zlib.compress(data, wbits=31)


def _png(bgr):
    ok, data = cv2.imencode(".png", np.full((2, 3, 3), bgr, dtype=np.uint8))
    assert ok
    return data.tobytes()


@pytest.mark.parametrize("transport", ["raw", "gzip"])
def test_lossless_candidate_matches_png_rgb(transport):
    raw = _raw()
    payload = _gzip(raw) if transport == "gzip" else raw
    result = diagnostic._decode_rgb(payload, transport)
    assert result.shape == (2, 3, 3) and result.dtype == np.uint8
    assert result.flags.c_contiguous
    assert np.array_equal(result, diagnostic._decode_rgb(_png((200, 23, 17)), "png"))


@pytest.mark.parametrize(
    "payload",
    [
        _raw(size=(2, 3)),
        _raw(pixel_format=2),
        _raw(color_space=0),
        _raw(color_space=2),
        _raw(alpha=254),
        _raw()[:12] + _raw()[16:],
        _raw()[:-1],
        _raw() + b"\0",
        b"Failure",
    ],
    ids=["rotated", "rgbx", "unknown", "display-p3", "alpha", "old-header", "short", "long", "text"],
)
def test_unsupported_raw_never_becomes_an_image(payload):
    with pytest.raises(diagnostic.CaptureFailure):
        diagnostic._decode_rgb(payload, "raw")


@pytest.mark.parametrize("payload", [_gzip(_raw())[:-1], _gzip(_raw()) + _gzip(b""), _gzip(_raw() * 2), b"not gzip"])
def test_gzip_requires_one_complete_stream_with_exact_bounded_output(payload):
    with pytest.raises(diagnostic.CaptureFailure):
        diagnostic._decode_rgb(payload, "gzip")


@pytest.mark.parametrize("failure", ["malformed", "command", "stderr", "timeout"])
def test_fallback_is_a_fresh_png_on_same_target_and_not_a_candidate_success(failure):
    calls = []
    encoded = _png((70, 60, 50))

    def runner(command, **kwargs):
        calls.append(command)
        assert kwargs["timeout"] == 5.0
        if len(calls) == 2:
            return subprocess.CompletedProcess(command, 0, encoded, b"")
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        if failure == "command":
            return subprocess.CompletedProcess(command, 1, b"", b"missing gzip")
        if failure == "stderr":
            return subprocess.CompletedProcess(command, 0, _gzip(_raw()), b"multiple displays")
        return subprocess.CompletedProcess(command, 0, _gzip(_raw(color_space=2)), b"")

    sample = diagnostic.capture_sample("adb", "emulator-5554", "0008", "gzip", runner=runner)
    assert [c[:4] for c in calls] == [["adb", "-s", "emulator-5554", "exec-out"]] * 2
    assert calls[0][4:] == ["set -o pipefail; screencap -d 8 | gzip -1"]
    assert calls[1][4:] == ["screencap", "-d", "8", "-p"]
    assert sample.transport == "png" and sample.fallback_reason
    assert tuple(sample.pixels[0, 0]) == (50, 60, 70)


def test_invalid_target_never_reaches_adb():
    for serial, display in [("", "1"), ("-e", "1"), ("emu", "7; echo bad"), ("emu", str(2**64))]:
        with pytest.raises(ValueError):
            diagnostic.capture_sample("adb", serial, display, "raw", runner=lambda *a, **k: pytest.fail())


def test_failed_fallback_propagates_without_alternate_device_or_cached_frame():
    calls = []

    def runner(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 1, b"", b"device does not exist")

    with pytest.raises(diagnostic.CaptureFailure, match="command failed"):
        diagnostic.capture_sample("adb", "emulator-5554", "8", "raw", runner=runner)
    assert len(calls) == 2
    assert all(c[:4] == ["adb", "-s", "emulator-5554", "exec-out"] for c in calls)
    assert calls[0][4:] == ["screencap", "-d", "8"]
    assert calls[1][4:] == ["screencap", "-d", "8", "-p"]

@pytest.mark.parametrize(("rgb", "fallback_reason", "exit_code"), [
    ((17, 23, 200), None, 0),
    ((18, 23, 200), None, 3),
    ((17, 23, 200), "raw frame size", 2),
])
def test_report_distinguishes_matching_pixels_unproven_equivalence_and_fallback(
    monkeypatch, capsys, rgb, fallback_reason, exit_code,
):
    def capture(_adb, _serial, _display, transport):
        if transport == "png":
            pixels, elapsed = (17, 23, 200), .9
            return diagnostic.CaptureSample(np.full((2, 3, 3), pixels), "png", elapsed, .8, .1)
        pixels = np.full((2, 3, 3), rgb)
        if fallback_reason:
            return diagnostic.CaptureSample(pixels, "png", 1.2, .8, .1, fallback_reason)
        return diagnostic.CaptureSample(pixels, "raw", .3, .28, .02)

    monkeypatch.setattr(diagnostic, "capture_sample", capture)
    assert diagnostic.main(
        ["--serial", "test-device", "--display-id", "8", "--candidate", "raw", "--samples", "2"]
    ) == exit_code
    result = capsys.readouterr().out
    if fallback_reason:
        assert "failed candidate + fresh PNG" in result
        assert "raw / total" not in result
    else:
        assert "raw / total" in result
        assert f"Exact RGB pairs: {2 if exit_code == 0 else 0}/2" in result
