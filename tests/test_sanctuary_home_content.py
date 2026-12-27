"""圣域主页原图证据与导航判页对照。"""
from dataclasses import replace
from pathlib import Path

import pytest

from auto_game_unified.tests import legacy_frame_archive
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
    pytest.fail("原图判页不得抓帧、输入或补边")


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
def test_archived_arrival(navigator, path, monkeypatch):
    full = read_rgb_fixture(path, crop_to_reference=False)[:1132, :1982]
    raw = full if full.shape == (1080, 1920, 3) else frame_geometry.render_view(full).copy()
    page = navigator._observe_page(raw, content_render=raw)
    home = path.stem in {"home", "home_before_leaving", "home_from_forest", "sanctuary_home"}
    assert (page.name == "sanctuary_home") is home
    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", _forbidden)
    monkeypatch.setattr(frame_geometry, "render_roi_for_legacy_region", _forbidden)
    score = sanctuary_home_score_content(raw, navigator.templates.sanctuary_forest_row)
    if home:
        assert score == pytest.approx(page.confidence, abs=1e-6)
    else:
        assert score is None


@pytest.mark.parametrize("offset", [0, 120, None])
def test_literal_requires_visual_agreement(navigator, monkeypatch, offset):
    full = read_rgb_fixture(FIXTURES / "epic7_sanctuary/home.png", crop_to_reference=False)
    raw = frame_geometry.render_view(full).copy()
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
    """模拟旧窗口右侧十列含模板像素；默认原图不得接纳屏幕外证据。"""
    full = read_rgb_fixture(FIXTURES / "epic7_sanctuary/lobby_entry.png", crop_to_reference=False).copy()
    template = navigator.templates.sanctuary_forest_row
    height, width = template.shape[:2]
    full[300:300 + height, 1930 - width:1930] = template
    assert navigator.observe(full).name != "sanctuary_home"
    assert sanctuary_home_score_content(frame_geometry.render_view(full).copy(), template) is None


def test_default_sanctuary_arrival_retains_archive_decision_and_trace(navigator, monkeypatch):
    from auto_game_unified.core.recognition_trace import note_frame, recognition_scope

    archived = read_rgb_fixture(FIXTURES / "epic7_sanctuary/home.png", crop_to_reference=False)
    render = frame_geometry.render_view(archived).copy()
    canvas = legacy_frame_archive.embed_render_frame(render)

    def observe():
        with recognition_scope() as trace:
            note_frame(canvas)
            page = navigator.observe(canvas)
        forest = [event for event in trace.events if event["name"] == "forest_row"]
        assert page.name == "sanctuary_home"
        assert len(forest) == 1
        assert forest[0]["details"]["candidate"] == forest[0]["center"]
        assert forest[0]["frame"] == 1
        return page, forest

    with monkeypatch.context() as legacy:
        legacy.setattr(frame_geometry, "canonical_render_view", lambda _: None)
        expected = observe()
    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", _forbidden)
    assert observe() == expected


@pytest.mark.parametrize(("fixture", "expected"), [
    ("worldboss_home.png", "worldboss_home"),
    ("knights_home.png", "knights_home"),
    ("worldboss_support_reward_live_20261019.png", "worldboss_support_reward_popup"),
    ("worldboss_home_manage_support_team.png", "worldboss_home"),
])
def test_default_worldboss_arrival_preserves_priority(navigator, monkeypatch, fixture, expected):
    archived = read_rgb_fixture(FIXTURES / "epic7_world_boss" / fixture, crop_to_reference=False)
    canvas = legacy_frame_archive.embed_render_frame(frame_geometry.render_view(archived))
    with monkeypatch.context() as legacy:
        legacy.setattr(frame_geometry, "canonical_render_view", lambda _: None)
        baseline = navigator.observe(canvas)
    assert baseline.name == expected
    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", _forbidden)
    assert navigator.observe(canvas) == baseline
