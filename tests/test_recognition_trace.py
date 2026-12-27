from auto_game_unified.core.matcher import Match
from auto_game_unified.core.recognition_trace import (
    MAX_EVENTS, note_frame, recognition_scope, recognition_snapshot, record_match,
)


def test_trace_preserves_miss_and_method_and_scope():
    frame = object()
    with recognition_scope():
        note_frame(frame)
        record_match("entry", "raw", .82, (1, 2, 3, 4), Match((2, 3), .71), frame=frame)
        record_match("entry", "smooth", .82, None, Match((2, 3), .93, .98), frame=frame)
        record_match("missing", "raw", .82, None, None, frame=object())
        events = recognition_snapshot()
        assert [e["result"] for e in events] == ["below_threshold", "hit", "unavailable"]
        assert events[0]["score"] == .71
        assert events[1]["method"] == "smooth"
        assert events[1]["scale"] == .98
        assert events[0]["frame"] == 1
        assert events[2]["frame"] is None
        with recognition_scope():
            assert recognition_snapshot() == []
        assert recognition_snapshot() == events
    assert recognition_snapshot() == []


def test_trace_is_bounded():
    frame = object()
    with recognition_scope():
        for _ in range(MAX_EVENTS + 10):
            record_match("entry", "raw", .82, None, None, frame=frame)
        assert len(recognition_snapshot()) == MAX_EVENTS



def test_trace_associates_reused_capture_without_pinning_frames():
    import gc
    from weakref import ref

    import numpy as np

    from auto_game_unified.core.recognition_trace import frame_id

    with recognition_scope():
        first = np.zeros((2, 2, 3), dtype=np.uint8)
        note_frame(first)
        second = first.copy()
        note_frame(second)
        record_match("entry", "raw", .8, None, Match((1, 1), .9), frame=first)
        assert recognition_snapshot()[-1]["frame"] == 1
        assert frame_id(second) == 2
        assert frame_id(first.copy()) is None
        weak = ref(first)
        del first
        gc.collect()
        assert weak() is None


def test_non_template_observation_preserves_real_details_without_fabricated_score():
    from auto_game_unified.core.recognition_trace import record_observation

    frame = object()
    with recognition_scope():
        note_frame(frame)
        record_observation("shop_quota", "ocr_and_glyph", "conflict", frame=frame,
                           region=(1, 2, 3, 4), details={"ocr": (1, 1), "glyph": (0, 1)})
        event = recognition_snapshot()[0]
        assert event["frame"] == 1
        assert event["score"] is None
        assert event["threshold"] is None
        assert event["result"] == "conflict"
        assert event["details"] == {"ocr": (1, 1), "glyph": (0, 1)}
        assert "coordinate_space" not in event


def test_original_shop_trace_records_the_visible_row_on_the_capture():
    import numpy as np
    from auto_game_unified.games.epic7.evidence.shop_purchase import _record_shop

    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    with recognition_scope():
        note_frame(frame)
        _record_shop("shop_row", "combined", "quota_unavailable", frame=frame,
                     details={"row_y": 260})
        event = recognition_snapshot()[0]
        assert event["coordinate_space"] == "game_content_px"
        assert event["details"] == {"row_y": 260, "row_coordinate_space": "game_content_px"}


def test_content_trace_and_operation_image_refer_to_the_same_capture(tmp_path, monkeypatch):
    import json
    from zipfile import ZipFile

    import cv2
    import numpy as np
    import pytest

    from auto_game_unified.core.failure_history import FAILURE_WINDOW_ENV, operation_basis
    from auto_game_unified.core.recognition_trace import CONTENT_PIXELS, record_observation
    from auto_game_unified.core.runtime import Runtime, SceneEvidenceUnconfirmed

    monkeypatch.delenv(FAILURE_WINDOW_ENV, raising=False)
    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    raw[50:56, 100:108] = (200, 50, 20)
    wrong_size = np.zeros((1132, 1982, 3), dtype=np.uint8)
    fresh = raw.copy()
    frames = iter((raw, wrong_size, fresh))
    clicks = []
    runtime = Runtime(lambda: next(frames), clicks.append, diagnostic_dir=tmp_path)

    def observe(frame, region=(100, 50, 8, 6), center=(104, 53)):
        record_observation("anchor", "raw", "hit", frame=frame, details={}, region=region,
                           center=center, coordinate_space=CONTENT_PIXELS)

    with recognition_scope():
        captured = runtime.capture()
        with pytest.raises(SceneEvidenceUnconfirmed):
            runtime.capture()
        for invalid in (wrong_size, captured.copy(), captured[50:56, 100:108]):
            with pytest.raises(ValueError):
                observe(invalid)
        with pytest.raises(ValueError):
            observe(captured, (1919, 1079, 2, 2))
        with pytest.raises(ValueError):
            observe(captured, center=(1920, 1080))
        with pytest.raises(SceneEvidenceUnconfirmed):
            runtime.click((104, 53), "must not click after failed capture")
        assert runtime.capture() is fresh
        observe(fresh)
        assert len(recognition_snapshot()) == 1
        with operation_basis(runtime, fresh):
            runtime.click((104, 53), "fixture click")
        runtime.record_failure(RuntimeError("fixture"))

    assert clicks == [(104, 53)]
    with ZipFile(tmp_path / "last_failure.zip") as archive:
        manifest = json.loads(archive.read("incident.json"))
        [action] = manifest["operations"]
        [measurement] = action["same_frame_measurements"]
        assert action["frame"] == measurement["frame"] == 2
        assert measurement["coordinate_space"] == CONTENT_PIXELS
        assert measurement["frame_size"] == [1920, 1080]
        assert measurement["region"] == [100, 50, 8, 6]
        assert measurement["center"] == [104, 53]
        png = np.frombuffer(archive.read(action["image"]), dtype=np.uint8)
        image = cv2.cvtColor(cv2.imdecode(png, cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
        assert np.array_equal(image, raw)


def test_strict_original_window_has_registered_physical_trace():
    import numpy as np

    from auto_game_unified.core import recognition_trace
    from auto_game_unified.core.frame_geometry import ContentSearchRegion

    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    with recognition_scope():
        note_frame(frame)
        region = ContentSearchRegion((1912, 1074, 8, 6))
        with recognition_trace.trace_content_search(frame, region) as patch:
            assert patch.shape == (6, 8, 3)
            assert np.shares_memory(frame, patch)
            record_match("edge", "raw", .8, (0, 0, 8, 6), Match((7, 5), .9), frame=patch)
        [measurement] = recognition_snapshot()
        assert measurement["coordinate_space"] == "game_content_px"
        assert measurement["frame"] == 1
        assert measurement["region"] == (1912, 1074, 8, 6)
        assert measurement["center"] == (1919, 1079)


def test_original_and_portrait_trace_requires_exact_source_view():
    import numpy as np
    import pytest
    from auto_game_unified.core import recognition_trace as trace

    for size, domain in (((1920,1080), "game_content_px"), ((1080,1920), "community_portrait_px")):
        w,h = size
        frame = np.zeros((h,w,3), np.uint8)
        patch = frame[10:20,30:40]
        with recognition_scope():
            note_frame(frame)
            with pytest.raises(ValueError):
                with trace._trace_window(frame, patch.copy(), (30,10), size):
                    pass
            with pytest.raises(ValueError):
                with trace._trace_window(frame, patch, (31,10), size):
                    pass
            with trace._trace_window(frame, patch, (30,10), size):
                record_match("local", "raw", .8, None, Match((1,2), .9), frame=patch)
            record_match("whole", "raw", .8, (30,10,10,10), Match((31,12),.9), frame=frame)
            for event in recognition_snapshot():
                assert event["frame_size"] == size and event["coordinate_space"] == domain
                assert event["center"] == (31,12)
