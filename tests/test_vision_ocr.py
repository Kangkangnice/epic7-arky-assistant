"""Independent engine lifecycle and literal evidence regression tests."""
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from auto_game_unified.core import vision_ocr
from auto_game_unified.games.epic7 import account_profile, arena_points, shared_text, side_story


def test_same_profile_reused_without_changing_numeric_or_literal_parameters(monkeypatch):
    calls = []

    def factory(**kwargs):
        calls.append(kwargs)
        return object()

    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", SimpleNamespace(RapidOCR=factory))
    monkeypatch.setattr(vision_ocr, "_ENGINES", {})
    monkeypatch.setattr(arena_points, "_OCR_ENGINE", None)
    monkeypatch.setattr(side_story, "_OCR_ENGINE", None)
    assert arena_points._ocr_engine() is side_story._ocr_engine()
    assert shared_text._engine() is shared_text._engine()
    monkeypatch.setattr(account_profile, "_ENGINE", None)
    assert account_profile._engine() is account_profile._engine()
    assert len(calls) == 3
    assert calls[0] == {"det_limit_type": "max", "det_model_path": None}
    assert calls[1] == {**calls[0], "intra_op_num_threads": 1, "inter_op_num_threads": 1}
    assert calls[2] == {}


def test_failed_initialization_can_retry(monkeypatch):
    attempts = []
    engine = object()

    def factory(**kwargs):
        attempts.append(kwargs)
        if len(attempts) == 1:
            raise RuntimeError("initialization failed")
        return engine

    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", SimpleNamespace(RapidOCR=factory))
    monkeypatch.setattr(vision_ocr, "_ENGINES", {})
    assert vision_ocr.get_ocr_engine() is None
    assert vision_ocr.get_ocr_engine() is engine
    assert vision_ocr.get_ocr_engine() is engine
    assert len(attempts) == 2


def test_literal_failure_is_not_cached_as_absence(monkeypatch):
    frame = np.zeros((50, 60, 3), dtype=np.uint8)
    calls = []

    def engine(image, **options):
        calls.append(options)
        if len(calls) == 1:
            raise RuntimeError("inference failed")
        return ([([(10, 10), (30, 10), (30, 30), (10, 30)], "确认", 0.95)], None)

    monkeypatch.setattr(shared_text, "_engine", lambda: engine)
    shared_text._read_region.cache_clear()
    try:
        assert shared_text.find_exact_text(frame, (0, 0, 60, 50), "确认", (60, 50)) is None
        result = shared_text.find_exact_text(frame, (0, 0, 60, 50), "确认", (60, 50))
        assert result is not None and result.center == (10, 10)
        assert shared_text.find_exact_text(frame, (0, 0, 60, 50), "确认", (60, 50)) == result
        assert calls == [{"use_cls": False}, {"use_cls": False}]
    finally:
        shared_text._read_region.cache_clear()


def test_literal_rejects_ambiguous_low_nonfinite_outside_and_wrong_text(monkeypatch):
    frame = np.zeros((50, 60, 3), dtype=np.uint8)
    def locate(rows):
        monkeypatch.setattr(shared_text, "_read_region", lambda *args: rows)
        return shared_text.find_exact_text(frame, (0, 0, 60, 50), "确认", (60, 50))

    assert locate((("取消", 0.99, (10, 10)),)) is None
    assert locate((("确认", 0.61, (10, 10)),)) is None
    assert locate((("确认", float("inf"), (10, 10)),)) is None
    assert locate((("确认", 0.99, (float("nan"), 10)),)) is None
    assert locate((("确认", 0.99, (61, 10)),)) is None
    assert locate((("确认", 0.99, (10, 10)), ("确认", 0.98, (30, 30)))) is None
    hit = locate((("确认", 0.95, (10, 10)),))
    assert hit is not None and hit.center == (10, 10)

def test_installation_self_check_is_fresh_and_preserves_constructor_error(monkeypatch):
    attempts = []
    engine = object()

    def factory(**kwargs):
        attempts.append(kwargs)
        if len(attempts) > 1:
            raise FileNotFoundError("config.yaml")
        return engine

    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", SimpleNamespace(RapidOCR=factory))
    monkeypatch.setattr(vision_ocr, "_ENGINES", {})
    assert vision_ocr.get_ocr_engine() is engine
    with pytest.raises(FileNotFoundError, match="config.yaml"):
        vision_ocr.verify_ocr_installation()
    assert vision_ocr.get_ocr_engine() is engine
    assert attempts == [{"det_limit_type": "max", "det_model_path": None}] * 2

def test_text_corroboration_never_substitutes_ocr_click_location(monkeypatch):
    from auto_game_unified.core.matcher import Match

    screen = np.zeros((100, 160, 3), dtype=np.uint8)
    template = np.zeros((20, 40, 3), dtype=np.uint8)
    candidate = Match((80, 50), 0.79)
    calls = []

    def measure(_screen, region, expected, size):
        calls.append((region, expected, size))
        return Match((85, 48), 0.99)

    monkeypatch.setattr(shared_text, "find_exact_text", measure)
    result = shared_text.corroborate_text_candidate(
        screen, template, (10, 10, 140, 80), "确认", (160, 100), candidate,
    )
    assert result is candidate
    assert calls == [((10, 10, 140, 80), "确认", (160, 100))]
    monkeypatch.setattr(shared_text, "find_exact_text", lambda *args: Match((120, 50), 0.99))
    assert shared_text.corroborate_text_candidate(
        screen, template, (10, 10, 140, 80), "确认", (160, 100), candidate,
    ) is None
    monkeypatch.setattr(shared_text, "find_exact_text", lambda *args: None)
    assert shared_text.corroborate_text_candidate(
        screen, template, (10, 10, 140, 80), "确认", (160, 100), candidate,
    ) is None


def test_literal_and_color_diagnostics_record_observed_values(monkeypatch):
    from auto_game_unified.core.recognition_trace import (
        note_frame, recognition_scope, recognition_snapshot,
    )

    frame = np.full((50, 60, 3), 140, dtype=np.uint8)
    monkeypatch.setattr(shared_text, "_read_region", lambda *args: (
        ("取消", 0.99, (10, 10)), ("确认", 0.61, (20, 20)),
    ))
    with recognition_scope():
        note_frame(frame)
        assert shared_text.find_exact_text(frame, (0, 0, 60, 50), "确认", (60, 50)) is None
        assert shared_text.foreground_text_is_bright(frame, (30, 25), (60, 50))
        events = recognition_snapshot()
        assert events[0]["frame"] == 1
        assert events[0]["result"] == "not_accepted"
        assert events[0]["details"]["lines"][1] == {
            "text": "确认", "confidence": 0.61, "center": (20, 20), "text_truncated": False,
        }
        assert events[1]["details"]["percentile_99"] == 140
        assert events[1]["threshold"] == 130


def test_literal_ocr_bounds_details_without_hiding_accepted_line(monkeypatch):
    from auto_game_unified.core.recognition_trace import recognition_scope, recognition_snapshot
    from auto_game_unified.games.epic7 import shared_text

    candidates = tuple(("错" * 170, 0.9, (5, 5)) for _ in range(39))
    monkeypatch.setattr(shared_text, "_read_region", lambda *_: (*candidates, ("确认", 0.99, (8, 6))))
    screen = np.zeros((50, 60, 3), dtype=np.uint8)
    with recognition_scope():
        hit = shared_text.find_exact_text(screen, (0, 0, 60, 50), "确认", (60, 50))
        event, = recognition_snapshot()

    assert hit.center == event["center"] == (8, 6)
    assert hit.score == event["score"] == 0.99
    details = event["details"]
    assert details["line_count"] == 40
    assert details["retained_line_count"] == len(details["lines"]) == 32
    assert details["lines"][0]["text_truncated"]
    assert details["accepted_count"] == 1


def test_default_account_crop_matches_the_archived_pixels_and_keeps_two_line_requirement(monkeypatch):
    from pathlib import Path
    import cv2
    import numpy as np
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "epic7_navigation"
    screen = read_rgb_fixture(root / "lobby_battle_event_badge_pc_live_20261203.png", crop_to_reference=False)
    expected = cv2.resize(screen[62:155, 150:620], None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    monkeypatch.setattr(account_profile, "_engine", lambda: object())
    content = []
    results = iter((
        [([[1, 3]], "测试账号", 0.99), ([[1, 10]], "S.Rank.20", 0.99)],
        [([[1, 3]], "测试账号", 0.99)],
        [([[1, 3]], "测试账号", 0.99), ([[1, 10]], "S.Rank.20", 0.99)],
    ))

    def infer(_engine, crop):
        np.testing.assert_array_equal(crop, expected)
        content.append(crop.shape)
        return next(results), 0

    monkeypatch.setattr(account_profile, "run_ocr", infer)
    assert account_profile.read_account(screen) == {"name": "测试账号", "rank": "S.Rank.20"}
    assert account_profile.read_account(screen) is None
    assert account_profile.read_account_content(frame_geometry.render_view(screen)) == {
        "name": "测试账号", "rank": "S.Rank.20",
    }
    with pytest.raises(ValueError, match="raw game RGB"):
        account_profile.read_account_content(screen)
    assert content == [(279, 1410, 3)] * 3


def test_real_literal_sessions_are_single_threaded(monkeypatch):
    pytest.importorskip("rapidocr_onnxruntime")
    from rapidocr_onnxruntime import utils
    from onnxruntime import SessionOptions

    # Undo the test suite's own thread override for this production check.
    monkeypatch.setattr(utils, "SessionOptions", SessionOptions)
    engine = vision_ocr.get_ocr_engine(single_threaded=True, fresh=True, strict=True, shop_fast_literal=True)
    assert utils.SessionOptions is SessionOptions
    for holder in (engine.text_detector.infer, engine.text_cls.infer, engine.text_recognizer.session):
        options = holder.session.get_session_options()
        assert (options.intra_op_num_threads, options.inter_op_num_threads) == (1, 1)


def test_literal_failure_restores_options_and_does_not_cache(monkeypatch):
    original = object()
    utils = SimpleNamespace(SessionOptions=original)

    def fail(**options):
        raise RuntimeError("init failed")

    module = SimpleNamespace(RapidOCR=fail, utils=utils)
    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", module)
    monkeypatch.setattr(vision_ocr, "_ENGINES", {})
    assert vision_ocr.get_ocr_engine(single_threaded=True, shop_fast_literal=True) is None
    assert utils.SessionOptions is original
    del utils.SessionOptions
    module.RapidOCR = lambda **options: original
    assert vision_ocr.get_ocr_engine(single_threaded=True) is original


def test_shop_fast_literal_profile_does_not_replace_public_engine(monkeypatch):
    created = []
    def construct(**kwargs):
        obj = object()
        created.append(obj)
        return obj
    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", SimpleNamespace(RapidOCR=construct))
    monkeypatch.setattr(vision_ocr, "_ENGINES", {})
    original = vision_ocr.get_ocr_engine(single_threaded=True)
    fast = vision_ocr.get_ocr_engine(single_threaded=True, shop_fast_literal=True)
    assert original is not fast
    assert vision_ocr.get_ocr_engine(single_threaded=True) is original
    assert vision_ocr.get_ocr_engine(single_threaded=True, shop_fast_literal=True) is fast
    assert len(created) == 2


def _mock_account_ocr(monkeypatch, lines):
    """lines: [(text, (left, top, right, bottom))] in ROI-relative content pixels."""
    import numpy as np

    monkeypatch.setattr(account_profile, "_engine", lambda: object())

    def infer(_engine, crop):
        result = [
            ([[left * account_profile._ZOOM, top * account_profile._ZOOM],
              [right * account_profile._ZOOM, bottom * account_profile._ZOOM]], text, 0.95)
            for text, (left, top, right, bottom) in lines
        ]
        return result, 0

    monkeypatch.setattr(account_profile, "run_ocr", infer)
    return np.zeros((1080, 1920, 3), dtype=np.uint8)


def test_account_reads_unprefixed_rank_and_ignores_right_button_alias(monkeypatch):
    render = _mock_account_ocr(monkeypatch, [
        ("测试账号", (6, 18, 192, 67)),
        ("数据", (270, 55, 366, 85)),
        ("Rank.70", (11, 63, 121, 89)),
    ])
    assert account_profile.read_account_content(render) == {"name": "测试账号", "rank": "Rank.70"}


def test_account_reads_prefixed_rank(monkeypatch):
    render = _mock_account_ocr(monkeypatch, [
        ("测试账号", (7, 21, 150, 60)),
        ("S.Rank.20", (10, 60, 147, 92)),
    ])
    assert account_profile.read_account_content(render) == {"name": "测试账号", "rank": "S.Rank.20"}


def test_account_rejects_missing_nickname_or_rank(monkeypatch):
    only_rank = _mock_account_ocr(monkeypatch, [("Rank.70", (11, 63, 121, 89))])
    assert account_profile.read_account_content(only_rank) is None

    only_name = _mock_account_ocr(monkeypatch, [("测试账号", (6, 18, 192, 67))])
    assert account_profile.read_account_content(only_name) is None


def test_real_lobby_frames_read_both_rank_formats():
    from pathlib import Path
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
    cases = [
        ("epic7_achievement_pc/lobby_pc_live_20261108.png", "Rank.66"),
        ("epic7_navigation/lobby_bright_illustration_live_20261215.png", "S.Rank.20"),
        ("epic7_navigation/lobby.png", "Rank.64"),
    ]
    for name, expected_rank in cases:
        screen = read_rgb_fixture(root / name, crop_to_reference=False)
        render = (
            frame_geometry.render_view(screen)
            if screen.shape == (*frame_geometry.REFERENCE_SIZE[::-1], 3)
            else screen
        )
        result = account_profile.read_account_content(render)
        assert result is not None, name
        assert result["rank"] == expected_rank
        assert result["name"]

    masked = read_rgb_fixture(
        root / "epic7_navigation/lobby_side_story_current_pc_live_20261203.png",
        crop_to_reference=False,
    )
    if masked.shape == (*frame_geometry.REFERENCE_SIZE[::-1], 3):
        masked = frame_geometry.render_view(masked)
    assert account_profile.read_account_content(masked) is None
