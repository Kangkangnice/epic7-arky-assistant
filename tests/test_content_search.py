from pathlib import Path

import cv2
import numpy as np
import pytest

from auto_game_unified.core import frame_geometry, matcher
from auto_game_unified.core.image_io import imread
from auto_game_unified.core.recognition_trace import recognition_scope, recognition_snapshot
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7 import shared_text


ROOT = Path(__file__).resolve().parents[1]


def test_original_shop_header_has_frozen_match_and_unique_literal_on_real_capture():
    image = imread(ROOT / "tests/fixtures/epic7_shop_refresh/shop_top_live.png")
    template = imread(ROOT / "games/epic7/templates/shop_refresh/shop_title.png")
    assert image is not None and template is not None
    raw = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    template = cv2.cvtColor(template, cv2.COLOR_BGR2RGB)
    frame_geometry.require_render_frame(raw)
    region = frame_geometry.ContentSearchRegion((0, 0, 500, 130))
    result = matcher.scan_unique_content_template(raw, template, .9, region)
    assert result.rejection is None and result.best is not None
    assert result.best.score == pytest.approx(1.0, abs=1e-5)
    assert result.best.center == (172,48)
    # Real literal OCR retained for the formal run; exact identity and physical ROI.
    text = shared_text.find_exact_content_text(raw, region, "秘密商店")
    assert text is not None and text.score >= .62
    x,y = text.center
    assert 0 <= x < 500 and 0 <= y < 130


def test_original_search_rejects_unlabelled_or_mismatched_coordinates_before_reading(monkeypatch):
    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    wrong_size = np.zeros((1132,1982,3), np.uint8)
    region = frame_geometry.ContentSearchRegion((650, 88, 350, 170))

    def unexpected(*args, **kwargs):
        pytest.fail("invalid coordinates reached matcher or OCR")

    monkeypatch.setattr(matcher, "scan_unique_template", unexpected)
    monkeypatch.setattr(shared_text, "find_exact_text", unexpected)
    for call in (
        lambda frame, roi: matcher.scan_unique_content_template(frame, raw[:30, :120], .9, roi),
        lambda frame, roi: shared_text.find_exact_content_text(frame, roi, "战斗"),
    ):
        with pytest.raises(TypeError):
            call(raw, (650, 140, 350, 170))
        with pytest.raises(ValueError):
            call(wrong_size, region)
        with pytest.raises(ValueError):
            call(raw.astype(np.float32), region)
    for rect in ((650, -1, 350, 170), (1900, 140, 30, 1)):
        with pytest.raises(ValueError):
            frame_geometry.ContentSearchRegion(rect)


def test_native_diagnostic_uses_frame_actually_returned_after_recapture(monkeypatch):
    region = frame_geometry.ContentSearchRegion((1890, 1050, 30, 30))
    first = np.zeros((1080, 1920, 3), dtype=np.uint8)
    second = first.copy()
    second[1052, 1892] = (255, 128, 64)
    frames = iter((first, second))
    runtime = Runtime(lambda: next(frames), lambda _: pytest.fail("read-only"))
    runtime.set_capture_guard(lambda parent, frame: (parent.capture_unguarded(), False))

    monkeypatch.setattr(shared_text, "_read_region", lambda data, shape: (
        ("战斗", .99, (2.0, 2.0)),
    ))
    with recognition_scope():
        returned = runtime.capture()
        assert returned is second
        assert shared_text.find_exact_content_text(returned.copy(), region, "战斗") is not None
        assert recognition_snapshot() == []
        hit = shared_text.find_exact_content_text(returned, region, "战斗")
        assert hit is not None and hit.center == (1892, 1052)
        [trace] = recognition_snapshot()
        assert trace["coordinate_space"] == "game_content_px"
        assert trace["frame"] == 2
        assert trace["frame_size"] == (1920, 1080)
        assert trace["region"] == region.rect
        assert trace["center"] == hit.center


def test_native_ocr_center_must_stay_inside_the_observed_region_after_rounding(monkeypatch):
    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    region = frame_geometry.ContentSearchRegion((1890, 1050, 30, 30))
    runtime = Runtime(lambda: raw, lambda _: pytest.fail("read-only"))
    monkeypatch.setattr(shared_text, "_read_region", lambda data, shape: (
        ("战斗", .99, (29.75, 2.0)),
    ))
    with recognition_scope():
        frame = runtime.capture()
        assert shared_text.find_exact_content_text(frame, region, "战斗") is None
        [trace] = recognition_snapshot()
        assert trace["frame"] == 1
        assert trace["coordinate_space"] == "game_content_px"
        assert trace["result"] == "not_accepted"
        assert trace["center"] is None
        assert trace["details"]["lines"][0]["center"] is None


def test_content_roi_only_exposes_visible_pixels():
    raw = np.zeros((1080, 1920, 3), np.uint8)
    raw[-1, -1] = (1, 2, 3)
    edge = frame_geometry.ContentSearchRegion((1919, 1079, 1, 1))
    roi = frame_geometry.read_content_roi(raw, edge)
    assert roi.origin == (1919, 1079)
    assert np.shares_memory(raw, roi.pixels) and not roi.pixels.flags.writeable
    assert raw.flags.writeable and roi.pixels.tolist() == [[[1, 2, 3]]]
    assert roi.content_point((0, 0)) == (1919, 1079)
    for p in ((0, 1), (-1, 0), (1, 0), (0, -1), (0.0, 0)):
        with pytest.raises(ValueError):
            roi.content_point(p)
    for rect in ((-1, 0, 1, 1), (0, 0, 0, 1), (1919, 0, 2, 2), (0, 1079, 1, 2)):
        with pytest.raises(ValueError):
            frame_geometry.ContentSearchRegion(rect)
    with pytest.raises(TypeError):
        frame_geometry.read_content_roi(raw, edge.rect)
    for bad in (np.zeros((1132,1982,3), np.uint8), raw.transpose(1, 0, 2), raw.astype(float)):
        with pytest.raises(ValueError):
            frame_geometry.read_content_roi(bad, edge)


@pytest.mark.parametrize("backend", ["emulator", "pc"])
def test_content_match_dispatch_and_diagnostic_share_a_single_origin(monkeypatch, tmp_path, backend):
    import json
    from zipfile import ZipFile

    from auto_game_unified.core.failure_history import operation_basis
    from auto_game_unified.games.epic7.route_action import RouteAction
    from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
    from auto_game_unified.tests.test_default_raw_cutover_gate import _runtime

    raw = np.zeros((1080, 1920, 3), np.uint8)
    tile = np.random.default_rng(171).integers(0, 256, (11, 11, 3), dtype=np.uint8)
    raw[235:246, 525:536] = tile
    incident = tmp_path / "coordinates.zip"
    monkeypatch.setenv("EPIC7_FAILURE_WINDOW", str(incident))
    runtime, window = _runtime(monkeypatch, tmp_path, backend, raw)
    frame = runtime.capture()
    region = frame_geometry.ContentSearchRegion((500, 200, 80, 80))
    roi = frame_geometry.read_content_roi(frame, region)
    local = matcher.scan_unique_template(roi.pixels, tile, 0.95)
    assert local.best.center == (30, 40)
    point = roi.content_point(local.best.center)
    direct = matcher.scan_unique_content_template(frame, tile, 0.95, region)
    assert direct.best.center == point == (530, 240)
    with operation_basis(runtime, frame):
        ModeRunnerBase(None, runtime)._perform_action(RouteAction("sample", point))
    window.click_content.assert_called_once_with((530, 240))
    runtime.record_failure(RuntimeError("diagnostic probe"))
    with ZipFile(incident) as archive:
        [op] = json.loads(archive.read("incident.json"))["operations"]
        assert op["image_coordinate_space"] == op["point_coordinate_space"] == "game_content_px"
        x, y = op["parameters"]["point"]
        assert (x, y) == point
        image = cv2.imdecode(np.frombuffer(archive.read(op["image"]), np.uint8), cv2.IMREAD_COLOR)
        assert image.shape == raw.shape
        np.testing.assert_array_equal(image[y, x, ::-1], tile[5, 5])


def test_literal_atom_uses_declared_physical_direction_only(monkeypatch):
    from auto_game_unified.core.visual_evidence import AtomEvidence, EvidenceTruth
    monkeypatch.setattr(shared_text, "_read_region", lambda *_a, **_k: (("战斗", .99, (2., 3.)),))
    for width, height in ((1920, 1080), (1080, 1920)):
        frame = np.zeros((height, width, 3), np.uint8)
        atom = AtomEvidence("label", "", (width-20,height-20,20,20), .8,
                            reference_size=(width,height), ocr_literal="战斗")
        reading = shared_text.read_literal_atom(frame, atom)
        assert reading.truth is EvidenceTruth.PRESENT
        assert reading.candidate.center == (width-18,height-17)
    atom = AtomEvidence("label", "", (10,10,20,20), .8, ocr_literal="战斗")
    monkeypatch.setattr(shared_text, "_read_region", lambda *_a, **_k: pytest.fail("invalid input reached OCR"))
    with pytest.raises(ValueError):
        shared_text.read_literal_atom(np.zeros((540, 960, 3), np.uint8), atom)
    assert shared_text.find_exact_text(np.zeros((540, 960, 3), np.uint8), (10,10,20,20),
                                       "战斗", (1920,1080)) is None


@pytest.mark.parametrize(
    ("first", "second", "pattern", "expected"),
    [
        ((("100", .76),), (("100", .66),), None, "100"),
        ((("100", .76),), (("101", .66),), None, None),
        ((("1,526", .83),), ((",526", .79),), r"[0-9]{1,3}(?:,[0-9]{3})*", "1,526"),
        ((("1,526", .83),), (("526", .79),), r"[0-9]{1,3}(?:,[0-9]{3})*", None),
        ((("100", .51),), (("100", .59),), None, None),
        ((("100", .9), ("200", .9)), (("100", .9),), None, None),
    ],
)
def test_shared_single_field_ocr_requires_unambiguous_valid_literal(monkeypatch, first, second, pattern, expected):
    import re

    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    region = frame_geometry.ContentSearchRegion((500, 500, 100, 50))
    monkeypatch.setattr(shared_text, "_read_region", lambda _, __, scale: tuple(
        (label, score, (40.0, 20.0)) for label, score in (first if scale == 2.0 else second)
    ))
    assert shared_text.read_single_content_literal(
        raw, region, pattern=None if pattern is None else re.compile(pattern),
    ) == expected
