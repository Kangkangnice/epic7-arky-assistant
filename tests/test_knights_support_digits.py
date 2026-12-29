"""现行骑士团同行 OCR 契约；真实正反样本已由 test_knights_donation_ocr_reading 覆盖。"""
from pathlib import Path

import numpy as np
import pytest

from auto_game_unified.games.epic7 import knights_support_digits as digits
from auto_game_unified.games.epic7.knights_donation import build_knights_donation_templates
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates" / "knights_donation"


@pytest.mark.parametrize("backend", ("emulator", "pc"))
def test_production_has_no_retired_glyph_dependency(backend):
    templates = build_knights_donation_templates(resolve_template_dir(TEMPLATES, backend))
    assert not hasattr(templates, "digit_glyphs")
    assert not (TEMPLATES / "digits").exists()


@pytest.mark.parametrize("text,expected", [
    ("支援10个", 10),
    ("支援0", None),
    ("本人", None),
    ("10个", None),
    ("支援X10个", None),
])
def test_ocr_requires_whole_label_without_dropping_leading_digit(monkeypatch, text, expected):
    monkeypatch.setattr(digits, "_read_region", lambda *_: ((text, 0.95, (4, 4)),))
    patch = np.zeros((26, 40, 3), dtype=np.uint8)
    assert digits._ocr_number(patch, digits.REQUIRED_PATTERN) == expected


@pytest.mark.parametrize("confidence", [float("nan"), float("inf"), float("-inf"), 0.69])
def test_unreliable_confidence_cannot_supply_numbers(monkeypatch, confidence):
    from auto_game_unified.core.recognition_trace import recognition_scope, recognition_snapshot

    patch = np.zeros((18, 24, 3), dtype=np.uint8)
    monkeypatch.setattr(digits, "_read_region", lambda *_: (("17", confidence, (4, 4)),))
    with recognition_scope():
        assert digits._ocr_number(patch, r"(\d+)", frame=patch) is None
        event, = recognition_snapshot()
    assert event["result"] == "not_accepted"
    assert event["details"]["value"] is None


def test_ocr_trace_reports_selected_value_and_confidence(monkeypatch):
    from auto_game_unified.core.recognition_trace import recognition_scope, recognition_snapshot
    from auto_game_unified.games.epic7 import knights_support_digits as digits

    frame = np.zeros((20, 20, 3), dtype=np.uint8)
    monkeypatch.setattr(digits, "_read_region",
                        lambda *args: (("持有:17", 0.91, (2, 3)),))
    with recognition_scope():
        value = digits._ocr_number(frame, r"持有:([0-9]+)", frame=frame, field="holdings")
        event = recognition_snapshot()[-1]
    assert value == event["details"]["value"] == 17
    assert event["score"] == 0.91
    assert event["threshold"] == digits.OCR_MIN_CONFIDENCE
    assert event["result"] == "accepted"
    assert event["details"]["exception_count"] == 0
