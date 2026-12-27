"""真实整帧只读回放。不调用输入或动作规划。"""

from pathlib import Path

import cv2
import numpy as np
import pytest

from auto_game_unified.core import image_io
from auto_game_unified.core.frame_geometry import require_render_frame
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.core.vision_session import read_profile_atom
from auto_game_unified.games.epic7.evidence.pet_adoption import HOUSE_ADOPT_BUTTON, HOUSE_TITLE
from auto_game_unified.games.epic7.evidence.pet_house_content import observe_pet_house_anchors_content
from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    image = image_io.imread(ROOT / "tests" / "fixtures" / "epic7_pet_adoption" / f"{name}.png")
    assert image is not None
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    require_render_frame(rgb)
    return rgb


@pytest.fixture(scope="module")
def templates():
    return build_navigation_templates(ROOT / "games" / "epic7" / "templates")


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("name, expected", [
    ("house", True),
    ("house_after_adopt", True),
    ("house_pc_live_20261203", True),
    ("house_loading_pc_live_20261203", False),
    ("lobby", False),
    ("quick_menu", False),
    ("adopt_popup_free", False),
    ("adopt_popup_paid", False),
    ("adopt_result", False),
    ("shop_top", False),
])
def test_house_anchors_against_navigation(backend, name, expected, templates):
    frame = load(name)
    nav = Epic7Navigator(templates, Runtime(lambda: frame, lambda _: pytest.fail("unexpected input")))
    with matching_backend(backend):
        page = nav.observe(frame)
        title = read_profile_atom(frame, HOUSE_TITLE, templates.pet_house_page_title).candidate
        button = read_profile_atom(frame, HOUSE_ADOPT_BUTTON, templates.pet_house_adopt_button).candidate
        score = observe_pet_house_anchors_content(
            frame, templates.pet_house_page_title, templates.pet_house_adopt_button,
        )
    assert (page.name == "pet_house") is expected
    assert (title is not None and button is not None) is expected
    assert (score is not None) is expected
    if expected:
        assert score == pytest.approx(title.score, abs=1e-5)


@pytest.mark.parametrize("missing", [HOUSE_TITLE, HOUSE_ADOPT_BUTTON])
def test_masking_either_anchor_prevents_hit(missing, templates):
    frame = load("house").copy()
    x, y, width, height = missing.region
    frame[y:y + height, x:x + width] = 0
    assert observe_pet_house_anchors_content(
        frame, templates.pet_house_page_title, templates.pet_house_adopt_button,
    ) is None


def test_invalid_or_blank_frame(templates):
    args = templates.pet_house_page_title, templates.pet_house_adopt_button
    with pytest.raises(ValueError):
        observe_pet_house_anchors_content(load("house")[:-1], *args)
    assert observe_pet_house_anchors_content(np.zeros((1080, 1920, 3), np.uint8), *args) is None
