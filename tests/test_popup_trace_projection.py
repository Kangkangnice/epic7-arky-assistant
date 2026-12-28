"""Popup matching traces physical original-frame evidence without authorizing input."""
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core.frame_geometry import ContentSearchRegion, RENDER_SIZE
from auto_game_unified.core.matcher import Match, matching_backend
from auto_game_unified.core.recognition_trace import (
    CONTENT_PIXELS,
    _trace_window,
    frame_id,
    note_frame,
    recognition_scope,
    record_match,
    trace_content_search,
)
from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.games.epic7.template_paths import TemplateDir

ROOT = Path(__file__).resolve().parents[1]
GLOBAL = ROOT / "games" / "epic7" / "templates" / "global"
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_global"


@pytest.mark.parametrize("profile", ["pc", "emulator"])
def test_tutorial_dispatch_traces_original_evidence_not_action(profile: str) -> None:
    screen = np.asarray(Image.open(FIXTURES / "tutorial_skip_pc_live_20261106.png").convert("RGB"))
    assets = TemplateDir(GLOBAL, profile)
    guard = popups.Epic7GlobalPopupGuard(
        popups.load_network_reconnect_templates(assets),
        tutorial_skip_templates=popups.load_tutorial_skip_templates(assets),
    )
    with matching_backend(profile), recognition_scope() as trace:
        note_frame(screen)
        result = guard._find_popup(screen)
    assert result[1] == "tutorial_skip"
    assert result[0].center == (1873, 52)
    assert result[0].score == pytest.approx(.9452751278877258, abs=1e-5)
    hits = [event for event in trace.events if event["center"] == (1873, 52)]
    assert hits and all(event["frame"] == 1 for event in hits)
    event = hits[-1]
    assert event["coordinate_space"] == CONTENT_PIXELS
    assert event["frame_size"] == RENDER_SIZE
    assert event["region"] == (1580, 0, 340, 128)
    assert event["threshold"] == popups._GAME_NOTICE_CLOSE_THRESHOLD
    assert event["score"] >= result[0].score - 1e-5


def test_trace_projection_is_scoped_and_refuses_alternate_pixels() -> None:
    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    with recognition_scope() as trace:
        note_frame(raw)
        for unrelated in (raw[8:12, 100:104].copy(), raw[9:13, 100:104]):
            with pytest.raises(ValueError, match="does not belong"):
                with _trace_window(raw, unrelated, (100, 8), RENDER_SIZE):
                    pytest.fail("unrelated copies or shifted views cannot be attributed")
        with trace_content_search(raw, ContentSearchRegion((100, 8, 4, 4))) as patch:
            assert frame_id(patch) is None
            record_match("test", "raw", .8, None, Match((2, 2), 1.0), frame=patch)
        assert trace.events[-1]["frame"] == 1
        assert trace.events[-1]["center"] == (102, 10)
        record_match("test", "raw", .8, None, Match((2, 2), 1.0), frame=patch)
        assert trace.events[-1]["frame"] is None
        assert trace.events[-1]["center"] == (2, 2)


def test_network_literal_events_keep_original_coordinates() -> None:
    screen = np.asarray(
        Image.open(FIXTURES / "network_reconnect_pc_live_20261101.png").convert("RGB"),
    )
    guard = popups.Epic7GlobalPopupGuard(
        popups.load_network_reconnect_templates(TemplateDir(GLOBAL, "pc")),
    )
    with matching_backend("pc"), recognition_scope() as trace:
        note_frame(screen)
        outcome = guard._find_popup(screen)
    assert outcome[1] == "network"
    assert outcome[0].center == (961, 666)
    assert outcome[0].score == pytest.approx(.7987167716026307, abs=1e-5)
    events = [event for event in trace.events if event["name"] == "literal_text"]
    assert events, "the original network fallback must exercise literal OCR"
    assert {event["region"] for event in events} == {(700,398,600,180), (700,598,520,140)}
    for event in events:
        assert event["frame"] == 1
        assert event["coordinate_space"] == CONTENT_PIXELS
        assert event["frame_size"] == RENDER_SIZE
        x, y, w, h = event["region"]
        if event["center"] is not None:
            cx, cy = event["center"]
            assert x <= cx < x+w and y <= cy < y+h
    assert any(event["center"] == outcome[0].center for event in events)
