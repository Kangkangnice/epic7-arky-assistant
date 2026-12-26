"""Popup matching measures the same pixels while attributing trace coordinates."""

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import Match, matching_backend
from auto_game_unified.core.recognition_trace import (
    CONTENT_PIXELS,
    frame_id,
    note_frame,
    recognition_scope,
    record_match,
    trace_reference_window,
)
from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.games.epic7.template_paths import TemplateDir

ROOT = Path(__file__).resolve().parents[1]
GLOBAL = ROOT / "games" / "epic7" / "templates" / "global"
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_global"


@pytest.mark.parametrize("native", [False, True])
def test_tutorial_dispatch_projects_evidence_not_action(native: bool) -> None:
    legacy = np.asarray(Image.open(FIXTURES / "tutorial_skip_pc_live_20261106.png").convert("RGB"))
    render = frame_geometry.render_view(legacy)
    screen = render if native else legacy
    assets = TemplateDir(GLOBAL, "pc")
    guard = popups.Epic7GlobalPopupGuard(
        popups.load_network_reconnect_templates(assets),
        tutorial_skip_templates=popups.load_tutorial_skip_templates(assets),
    )
    with matching_backend("pc"), recognition_scope() as baseline_trace:
        note_frame(legacy)
        baseline = guard._find_popup(legacy)
    with matching_backend("pc"), recognition_scope() as trace:
        note_frame(screen)
        result = guard._find_popup(screen, content_render=render)
    # The tutorial-skip control now searches its visible content intersection,
    # so the OCR fallback score moves within 1e-5 while center and decision stay.
    assert result[0].center == baseline[0].center
    assert abs(result[0].score - baseline[0].score) < 1e-5
    assert result[1:] == baseline[1:]
    assert result[1] == "tutorial_skip"
    assert result[0].center == (1873, 104)
    hits = [event for event in trace.events if event["center"] == (1873, 52 if native else 104)]
    assert hits and all(event["frame"] == 1 for event in hits)
    event = hits[-1]
    if native:
        assert event["coordinate_space"] == CONTENT_PIXELS
        assert event["frame_size"] == (1920, 1080)
        assert event["region"] == (1580, 0, 340, 128)
    else:
        assert "coordinate_space" not in event
        assert event["region"] == (1580, 52, 340, 128)
    baseline_hit = next(event for event in baseline_trace.events if event["center"] == (1873, 104))
    assert event["threshold"] == baseline_hit["threshold"]
    assert abs(event["score"] - baseline_hit["score"]) < 1e-5


def test_trace_projection_is_scoped_and_refuses_alternate_pixels() -> None:
    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    legacy = legacy_frame_archive.embed_render_frame(raw)
    with recognition_scope() as trace:
        note_frame(legacy)
        with pytest.raises(ValueError, match="does not own"):
            with trace_reference_window(legacy, raw, (100, 60, 4, 4)):
                pytest.fail("unrelated copies cannot be attributed")
        with trace_reference_window(legacy, frame_geometry.render_view(legacy), (100, 60, 4, 4)) as patch:
            assert frame_id(patch) is None  # Projection does not register the patch.
            record_match("test", "raw", .8, None, Match((2, 2), 1.0), frame=patch)
        assert trace.events[-1]["frame"] == 1
        assert trace.events[-1]["center"] == (102, 62)
        record_match("test", "raw", .8, None, Match((2, 2), 1.0), frame=patch)
        assert trace.events[-1]["frame"] is None
        assert trace.events[-1]["center"] == (2, 2)


def test_network_literal_events_keep_archived_coordinates_on_both_paths() -> None:
    legacy = np.asarray(
        Image.open(FIXTURES / "network_reconnect_pc_live_20261101.png").convert("RGB"),
    )
    render = frame_geometry.render_view(legacy)
    guard = popups.Epic7GlobalPopupGuard(
        popups.load_network_reconnect_templates(TemplateDir(GLOBAL, "pc")),
    )
    with matching_backend("pc"), recognition_scope() as original_trace:
        note_frame(legacy)
        original = guard._find_popup(legacy)
    assert original[1] == "network"
    before = [event for event in original_trace.events if event["name"] == "literal_text"]
    assert before, "the archived network fallback must exercise literal OCR"
    with matching_backend("pc"), recognition_scope() as legacy_view_trace:
        note_frame(legacy)
        assert guard._find_popup(legacy, content_render=render) == original
    assert [event for event in legacy_view_trace.events if event["name"] == "literal_text"] == before
    with matching_backend("pc"), recognition_scope() as raw_trace:
        note_frame(render)
        assert guard._find_popup(render, content_render=render) == original
    after = [event for event in raw_trace.events if event["name"] == "literal_text"]
    assert len(after) == len(before)
    for old, new in zip(before, after, strict=True):
        assert old["result"] == new["result"]
        assert old["score"] == new["score"]
        assert new["frame"] == 1
        assert new["coordinate_space"] == CONTENT_PIXELS
        x, y, w, h = old["region"]
        assert new["region"] == (x, y - frame_geometry.LEGACY_TOP, w, h)
        if old["center"] is not None:
            assert new["center"] == frame_geometry.to_render_point(old["center"])
