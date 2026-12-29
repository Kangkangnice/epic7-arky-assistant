from dataclasses import replace
from pathlib import Path

import numpy as np

# 应替换实际调用点：英雄评级和材料分档分别调用
# hero_vision.find_template 与 hero_vision.measure_template_score。
import auto_game_unified.games.epic7.hero_vision as vision_module
from auto_game_unified.games.epic7.hero_synthesis import (
    HeroSynthStateMachine,
    build_hero_templates,
)
from auto_game_unified.games.epic7.hero_transition import SafetyClass


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def _machine_with_atom(**atom_changes):
    templates = build_hero_templates(TEMPLATES)
    profile = templates.evidence
    assert profile is not None
    atoms = dict(profile.atoms)
    key = atom_changes.pop("key")
    atoms[key] = replace(atoms[key], **atom_changes)
    return HeroSynthStateMachine(
        replace(templates, evidence=replace(profile, atoms=atoms))
    )


def test_rating_sss_match_uses_profile_region_and_threshold(monkeypatch):
    expected_region = (11, 22, 33, 44)
    machine = _machine_with_atom(
        key="rating_sss", region=expected_region, threshold=0.73
    )
    observed = {}

    def fake_find_template(screen, template, threshold, *, region, reference_size):
        observed.update(threshold=threshold, region=region, dimensions=screen.shape[:2], pixel=tuple(screen[0,0]))
        return None

    monkeypatch.setattr(vision_module, "find_template", fake_find_template)

    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    x,y,w,h = expected_region
    screen[y:y+h,x:x+w] = (21,32,43)
    machine._is_max_rating(screen)

    assert observed == {"threshold":0.73,"region":(0,0,w,h),"dimensions":(h,w),"pixel":(21,32,43)}


def test_material_sss_classification_uses_profile_threshold_and_region(monkeypatch):
    expected_region = (21, 32, 43, 54)
    machine = _machine_with_atom(
        key="sss_material", region=expected_region, threshold=0.61
    )
    observed = {}

    def fake_measure_score(screen, template, *, region, reference_size, mode="raw"):
        observed.update(region=region, mode=mode, dimensions=screen.shape[:2],pixel=tuple(screen[0,0]))
        return 0.62

    monkeypatch.setattr(vision_module, "measure_template_score", fake_measure_score)
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    x,y,w,h = expected_region
    screen[y:y+h,x:x+w] = (11,22,33)

    assert machine._classify_material_page(screen) is SafetyClass.SSS
    assert observed["region"] == (0,0,w,h)
    assert observed["dimensions"] == (h,w) and observed["pixel"] == (11,22,33)
    # A distinct profile threshold must change the classification without
    # altering the measurement or silently falling back to a hardcoded limit.
    higher = _machine_with_atom(
        key="sss_material", region=expected_region, threshold=0.80
    )
    assert higher._classify_material_page(screen) is SafetyClass.UNKNOWN
