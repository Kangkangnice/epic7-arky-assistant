"""Geometry and outcome accounting for offline stamina ROI audit."""
import pytest

from auto_game_unified.core.matcher import Match
from auto_game_unified.tools.audit_stamina_roi import candidate_region, relation


def test_bounds_include_all_extents_and_clip_to_old_roi():
    assert candidate_region((400, 200, 1200, 700),
                            [(450, 240, 650, 300), (900, 310, 1100, 370)], 96) == (
                                400, 200, 796, 266)
    with pytest.raises(ValueError, match="No measured"):
        candidate_region((400, 200, 1200, 700), [])


def test_outcome_differences_remain_separate():
    hit = Match((900, 300), 0.9, 1.0)
    assert relation(None, None) == "both_absent"
    assert relation(hit, None) == "lost_positive"
    assert relation(None, hit) == "new_positive"
    assert relation(hit, Match((900, 301), 0.9)) == "changed_location_or_scale"
    assert relation(hit, Match((900, 300), 0.91)) == "changed_score"
    assert relation(hit, hit) == "exact_positive"
