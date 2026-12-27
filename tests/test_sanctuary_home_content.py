"""圣域主页原图证据与导航判页对照。"""
from dataclasses import replace
from pathlib import Path

import pytest

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import Match, matching_backend
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7 import shared_text
from auto_game_unified.games.epic7.evidence.sanctuary import sanctuary_home_score_content
from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"


def _forbidden(*args, **kwargs):
    pytest.fail("原图判页只读取现有画面，不得重新抓帧、发输入或改动像素")


@pytest.fixture(scope="module", params=["pc", "emulator"])
def navigator(request):
    root = resolve_template_dir(ROOT / "games" / "epic7" / "templates", request.param)
    runtime = Runtime(_forbidden, _forbidden, swipe=_forbidden, wake=_forbidden, back=_forbidden)
    with matching_backend(request.param):
        yield Epic7Navigator(build_navigation_templates(root), runtime, template_root=root)


@pytest.mark.parametrize("path", [
    *sorted((FIXTURES / "epic7_sanctuary").glob("*.png")),
    FIXTURES / "epic7_penguin_purchase" / "sanctuary_home.png",
    *sorted((FIXTURES / "epic7_penguin_purchase").glob("forest_pc_live_2026120*.png")),
], ids=lambda path: path.stem)
def test_archived_arrival(navigator, path):
    raw = read_rgb_fixture(path)
    frame_geometry.require_render_frame(raw)
    page = navigator.observe(raw)
    home = path.stem in {"home", "home_before_leaving", "home_from_forest", "sanctuary_home"}
    assert (page.name == "sanctuary_home") is home
    score = sanctuary_home_score_content(raw, navigator.templates.sanctuary_forest_row)
    if home:
        assert score == pytest.approx(page.confidence, abs=1e-6)
    else:
        assert score is None


@pytest.mark.parametrize("offset", [0, 120, None])
def test_literal_requires_visual_agreement(navigator, monkeypatch, offset):
    full = read_rgb_fixture(FIXTURES / "epic7_sanctuary/home.png")
    raw = full.copy()
    template = navigator.templates.sanctuary_forest_row
    read = shared_text.read_profile_atom

    def miss(screen, atom, image):
        assert atom.region == (1650, 228, 270, 70)
        assert atom.threshold == 0.80 and atom.text_fallback
        reading = read(screen, atom, image)
        return replace(reading, truth=shared_text.EvidenceTruth.ABSENT, candidate=None)

    def literal(screen, region, expected, reference):
        assert screen is raw and reference == frame_geometry.RENDER_SIZE
        assert region == (1650, 228, 270, 70) and expected == "精灵之森"
        return None if offset is None else Match((1750 + offset, 260), 1.0)

    monkeypatch.setattr(shared_text, "read_profile_atom", miss)
    monkeypatch.setattr(shared_text, "find_best_template", lambda *a, **kw: Match((1750, 260), .81))
    monkeypatch.setattr(shared_text, "find_exact_text", literal)
    assert sanctuary_home_score_content(raw, template) == (.81 if offset == 0 else None)


def test_synthetic_straddling_row_is_not_fully_visible(navigator):
    """构造十列不完整的边缘控件；原图判据不得把屏幕外不可见部分当作证据。"""
    full = read_rgb_fixture(FIXTURES / "epic7_sanctuary/lobby_entry.png").copy()
    template = navigator.templates.sanctuary_forest_row
    height, width = template.shape[:2]
    full[248:248 + height, 1930 - width:] = template[:, :-10]
    assert navigator.observe(full).name != "sanctuary_home"
    assert sanctuary_home_score_content(full, template) is None


def test_default_sanctuary_arrival_retains_original_decision_and_trace(navigator):
    from auto_game_unified.core.recognition_trace import note_frame, recognition_scope

    original = read_rgb_fixture(FIXTURES / "epic7_sanctuary/home.png")
    frame_geometry.require_render_frame(original)
    with recognition_scope() as trace:
        note_frame(original)
        page = navigator.observe(original)
    forest = [event for event in trace.events if event["name"] == "forest_row"]
    assert page.name == "sanctuary_home"
    assert len(forest) == 1
    assert forest[0]["details"]["candidate"] == forest[0]["center"]
    assert forest[0]["frame"] == 1
    assert forest[0]["coordinate_space"] == "game_content_px"
    assert forest[0]["frame_size"] == frame_geometry.RENDER_SIZE
    assert sanctuary_home_score_content(original, navigator.templates.sanctuary_forest_row) == pytest.approx(page.confidence)


@pytest.mark.parametrize(("fixture", "expected"), [
    ("worldboss_home.png", "worldboss_home"),
    ("knights_home.png", "knights_home"),
    ("worldboss_support_reward_live_20261019.png", "worldboss_support_reward_popup"),
    ("worldboss_home_manage_support_team.png", "worldboss_home"),
])
def test_default_worldboss_arrival_preserves_priority(navigator, fixture, expected):
    original = read_rgb_fixture(FIXTURES / "epic7_world_boss" / fixture)
    frame_geometry.require_render_frame(original)
    assert navigator.observe(original).name == expected
    if expected == "worldboss_support_reward_popup":
        from auto_game_unified.games.epic7.navigation import find_worldboss_support_reward_close
        assert find_worldboss_support_reward_close(
            original, navigator.templates.worldboss_support_reward_title,
            navigator.templates.worldboss_support_reward_close,
        ) is not None
