"""Controlled derived fixture pixels are never presented as independent real game captures."""
from hashlib import sha256
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent / "fixtures" / "epic7_hero"
PROVENANCE = json.loads((ROOT / "fixture_provenance.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", sorted(PROVENANCE))
def test_derived_hero_fixture_is_limited_to_declared_game_region(name):
    case = PROVENANCE[name]
    assert case["kind"] == "controlled_derived_fixture"
    image = cv2.cvtColor(cv2.imread(str(ROOT / (name+".png"))),cv2.COLOR_BGR2RGB)
    base = cv2.cvtColor(cv2.imread(str(ROOT / (case["base"]+".png"))),cv2.COLOR_BGR2RGB)
    assert image.shape == base.shape == (1080,1920,3)
    assert sha256(image.tobytes()).hexdigest() == case["sha256_rgb_pixels"]
    delta = np.any(image != base,axis=2)
    assert int(delta.sum()) == case["changed_pixels"]
    x,y,w,h = case["changed_region"]
    delta[y:y+h,x:x+w] = False
    assert not np.any(delta)
