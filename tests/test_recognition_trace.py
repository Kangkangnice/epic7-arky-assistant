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
