"""The read-only audit cannot mislabel a rescued legacy positive as absence."""
from auto_game_unified.tests.popup_fallback_evidence import classify


def attempt(mode, scale, score):
    return {"mode": mode, "scale": scale,
            "match": {"score": score, "center": (10, 20), "scale": scale}}


def test_classification_keeps_rescues_and_requires_complete_ladder():
    scales = (1.0, 1.01, 1.02)
    raw = attempt("raw", 1.0, 0.2)
    better = attempt("smooth", 1.01, 0.91)
    lower = attempt("smooth", 1.02, 0.7)
    assert classify([raw, better, lower], better["match"], 0.9, scales) == "rescue"
    assert classify([raw, better, lower], None, 0.95, scales) == "ladder_negative"
    assert classify([raw, better], better["match"], 0.9, scales) == "unclassified"
    assert classify([raw, better, lower], None, 0.9, scales) == "unclassified"
    assert classify([better], better["match"], 0.9, scales) == "unclassified"
    native = attempt("raw", 1.0, 0.99)
    assert classify([native], native["match"], 0.9, scales) == "native_positive"
