import numpy as np
import pytest

from auto_game_unified.tools.pc_capture_compare import (
    Rect,
    _mark_timing,
    _take,
    annotate_prior_reference,
    client_rgb,
    main,
    reference_comparison,
)


def test_known_outer_bounds_are_cropped_and_bgra_is_converted():
    outer = Rect(-100, -20, 5, 4)
    client = Rect(-99, -19, 2, 2)
    raw = np.zeros((4, 5, 4), dtype=np.uint8)
    raw[1:3, 1:3] = (3, 7, 11, 255)
    image = client_rgb(raw, client, outer)
    assert image.shape == (2, 2, 3)
    assert np.all(image == [11, 7, 3])
    assert image.flags.c_contiguous


def test_client_only_frames_are_not_recropped():
    client = Rect(100, 200, 2, 2)
    raw = np.full((2, 2, 4), 40, dtype=np.uint8)
    assert np.all(client_rgb(raw, client, Rect(99, 199, 4, 4)) == 40)


def test_unrecognized_size_or_outside_geometry_is_not_guessed():
    raw = np.zeros((4, 5, 4), dtype=np.uint8)
    with pytest.raises(ValueError, match="WGC_CROP_UNCONFIRMED"):
        client_rgb(raw, Rect(99, 99, 2, 2), Rect(0, 0, 5, 4))
    with pytest.raises(ValueError, match="WGC_CROP_UNCONFIRMED"):
        client_rgb(raw, Rect(0, 0, 2, 2), Rect(0, 0, 6, 4))


def test_reference_has_to_bracket_the_same_pixels():
    page_a = np.zeros((2, 2, 3), dtype=np.uint8)
    page_b = np.ones((2, 2, 3), dtype=np.uint8)
    assert reference_comparison(page_a, page_a, page_a) == "matches_reference"
    assert reference_comparison(page_a, page_b, page_a) == "pixel_disagreement"
    assert reference_comparison(page_a, page_a, page_b) == "reference_changed"
    assert reference_comparison(None, page_a, page_a) == "not_compared"


def test_backend_error_is_visible_in_summary_and_not_a_usable_frame():
    def capture():
        raise RuntimeError("NO_NEW_FRAME")

    bad, _ = _take(capture, None)
    pixels = np.zeros((1, 1, 3), dtype=np.uint8)
    good, _ = _take(lambda: pixels, None)
    summary = _mark_timing([{"wgc": bad, "gdi": good}])
    assert bad["error"] == "RuntimeError: NO_NEW_FRAME"
    assert summary["wgc"]["requests"] == 1
    assert summary["wgc"]["usable"] == 0
    assert summary["wgc"]["elapsed_ms_usable"] is None
    assert summary["gdi"]["usable"] == 1


def test_non_windows_refuses_before_creating_output(monkeypatch, tmp_path):
    monkeypatch.setattr("auto_game_unified.tools.pc_capture_compare.sys.platform", "linux")
    report = tmp_path / "result.json"
    with pytest.raises(SystemExit) as exc:
        main(["--out", str(report)])
    assert exc.value.code == 2
    assert not report.exists()


def test_exact_prior_page_matches_are_distinguished_from_generic_disagreement():
    def record(before, after, result, pixels):
        return {
            "reference_before_hash": before, "reference_after_hash": after,
            "reference": result, "hash": pixels,
        }

    rows = [
        {"order": ["gdi", "wgc"], "gdi": record("A", "A", "matches_reference", "A"),
         "wgc": record("A", "B", "reference_changed", "A")},
        {"order": ["wgc", "gdi"], "wgc": record("B", "B", "pixel_disagreement", "A"),
         "gdi": record("B", "B", "pixel_disagreement", "C")},
    ]
    annotate_prior_reference(rows)
    assert rows[0]["wgc"]["reference"] == "reference_changed"
    assert rows[1]["wgc"]["reference"] == "matches_prior_reference"
    assert rows[1]["gdi"]["reference"] == "pixel_disagreement"
