"""Independently frozen original home-return evidence from actual game frames."""
import json
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import home_return as home
from auto_game_unified.games.epic7.navigation import build_navigation_templates
from auto_game_unified.games.epic7.template_paths import resolve_template_dir

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


@pytest.mark.parametrize("backend", ("pc", "emulator"))
def test_home_return_original_anchors_and_foreground_replay(backend):
    data = json.loads((FIXTURES / "epic7_navigation" / "home_return_original_expectations.json").read_text(encoding="utf-8"))
    cases = {key.split("/", 1)[1]: value for key, value in data.items() if key.startswith(backend + "/")}
    assert len(cases) == 55
    with matching_backend(backend):
        root = resolve_template_dir(TEMPLATES, backend)
        templates = home.build_home_return_templates(root, build_navigation_templates(root))
        for name, expected in cases.items():
            frame = np.asarray(Image.open(FIXTURES / name).convert("RGB"))
            frame_geometry.require_render_frame(frame)
            assert home._at_lobby(frame, templates) == expected["lobby"], name
            observed = {key: home._locate(frame, getattr(templates, key), key) for key in home._REGIONS}
            for key, match in observed.items():
                _assert_match(match, expected["anchors"][key], (name, key))
            for key, match in (
                ("activity", home._activity_close_point(frame, templates)),
                ("notice", home._notice_close_point(frame, templates)),
                ("menu_visible", home._visible_quick_menu_button(frame, templates.quick_menu_button)),
            ):
                _assert_match(match, expected[key], (name, key))


def _assert_match(match, expected, label):
    assert (match is None) == (expected is None), label
    if match is not None:
        actual = asdict(match)
        assert list(actual["center"]) == expected["center"], label
        assert actual["score"] == pytest.approx(expected["score"], abs=1e-5), label
        assert actual["scale"] == pytest.approx(expected["scale"], abs=1e-6), label


@pytest.mark.parametrize("backend", ("pc", "emulator"))
def test_shared_knights_activity_can_close_only_foreground_during_home_return(backend):
    with matching_backend(backend):
        root = resolve_template_dir(TEMPLATES, backend)
        templates = home.build_home_return_templates(root, build_navigation_templates(root))
        positives = (
            FIXTURES / "epic7_knights_donation" / "weekly_tasks_claimable.png",
            FIXTURES / "epic7_knights_donation_pc" / "resource_support_pc_live_20261102.png",
        )
        for fixture in positives:
            frame = np.asarray(Image.open(fixture).convert("RGB"))
            match = home._activity_close_point(frame, templates)
            assert match is not None
            assert 950 <= match.center[0] <= 1000 and 1025 <= match.center[1] <= 1055
            blocked = frame.copy()
            blocked[988:1068, 820:1220] = 0
            assert home._activity_close_point(blocked, templates) is None
        for folder, name in (
            ("epic7_knights_donation", "reward_popup.png"),
            ("epic7_knights_donation_pc", "weekly_reward_popup_pc_live_20261204.png"),
        ):
            frame = np.asarray(Image.open(FIXTURES / folder / name).convert("RGB"))
            assert home._activity_close_point(frame, templates) is None
