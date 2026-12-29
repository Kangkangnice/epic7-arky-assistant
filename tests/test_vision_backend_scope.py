"""Production route context and historical standalone matching isolation."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import numpy as np
import pytest

from auto_game_unified.core import matcher


def test_nested_backend_scope_restores_outer_even_after_failure(monkeypatch):
    monkeypatch.setattr(matcher, "ACTIVE_BACKEND", "pc")
    with matcher.matching_backend("emulator"):
        assert matcher.active_backend() == "emulator"
        with pytest.raises(RuntimeError):
            with matcher.matching_backend("pc"):
                assert matcher.active_backend() == "pc"
                raise RuntimeError("route failed")
        assert matcher.active_backend() == "emulator"
    assert matcher.active_backend() == "pc"


def test_backend_scope_isolated_across_concurrent_matching(monkeypatch):
    rng = np.random.default_rng(32)
    image = rng.integers(0, 256, (70, 80, 3), dtype=np.uint8)
    template = rng.integers(0, 256, (16, 18, 3), dtype=np.uint8)
    barrier = Barrier(2)
    calls = {"pc": [], "emulator": []}

    def locate(*args, mode=matcher.MATCH_MODE_RAW, **kwargs):
        calls[matcher.active_backend()].append(mode)
        return matcher.Match((20, 20), 0.2)

    monkeypatch.setattr(matcher, "find_best_template", locate)

    def worker(backend):
        with matcher.matching_backend(backend):
            barrier.wait(timeout=5)
            matcher.best_match_with_fallback("arena_ready", image, template, 0.9)
            return matcher.active_backend()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, ("pc", "emulator")))
    assert results == ["pc", "emulator"]
    assert calls["emulator"] == [matcher.MATCH_MODE_RAW]
    assert matcher.MATCH_MODE_SMOOTH in calls["pc"]


def test_keyword_route_scope_preserves_result_and_default(monkeypatch):
    monkeypatch.setattr(matcher, "ACTIVE_BACKEND", "pc")

    @matcher.route_matching_backend
    def route(*, window_backend="emulator"):
        assert matcher.active_backend() == window_backend
        return 7

    assert route() == 7
    assert route(window_backend="pc") == 7
    assert matcher.active_backend() == "pc"
    assert route.__name__ == "route"


def test_overseas_profile_is_scoped_and_does_not_change_backend(monkeypatch):
    from auto_game_unified.core.vision_session import vision_execution

    monkeypatch.setattr(matcher, "ACTIVE_BACKEND", "emulator")
    matcher.configure_overseas_text(True)  # outside an actual scope
    assert not matcher.overseas_text_enabled()
    with vision_execution("emulator"):
        assert matcher.text_fallback_scales() == ()
        assert not matcher.render_compensation_enabled(False)
        assert matcher.render_compensation_enabled(True)
        matcher.configure_overseas_text(True)
        assert matcher.active_backend() == "emulator"
        assert matcher.render_compensation_enabled(False)
        assert matcher.text_fallback_scales() == matcher.TEXT_FALLBACK_SCALES
        with pytest.raises(RuntimeError), vision_execution("emulator"):
            assert not matcher.overseas_text_enabled()
            raise RuntimeError("nested route")
        assert matcher.overseas_text_enabled()
        with vision_execution("pc"):
            matcher.configure_overseas_text(True)
            assert not matcher.overseas_text_enabled()
            assert matcher.text_fallback_scales() == matcher.TEXT_FALLBACK_SCALES
        assert matcher.overseas_text_enabled()
    assert not matcher.overseas_text_enabled()


@pytest.mark.parametrize("backend,overseas,expected", [
    ("emulator", False, []),
    ("emulator", True, [1.01, 1.02, 1.03, .99, .98]),
    ("pc", False, [1.01, 1.02, 1.03, .99, .98]),
])
def test_existing_single_match_ladder_only_changes_overseas(monkeypatch, backend, overseas, expected):
    from auto_game_unified.core.vision_session import vision_execution

    calls = []
    def locate(*args, mode=matcher.MATCH_MODE_RAW, template_scale=1.0, **kwargs):
        calls.append((mode, template_scale))
        return matcher.Match((20, 20), .70 if mode == matcher.MATCH_MODE_RAW else .91, template_scale)
    monkeypatch.setattr(matcher, "find_best_template", locate)
    frame = np.zeros((80, 90, 3), np.uint8)
    template = np.zeros((10, 12, 3), np.uint8)
    with vision_execution(backend):
        matcher.configure_overseas_text(overseas)
        result = matcher.locate_with_fallback("title", frame, template, .85, text=True)
    assert calls == [(matcher.MATCH_MODE_RAW, 1.0)] + [(matcher.MATCH_MODE_SMOOTH, v) for v in expected]
    assert (result is not None) == bool(expected)


@pytest.mark.parametrize("name,mode,text,raw_score,retries", [
    ("arena_ready", matcher.MATCH_MODE_RAW, False, .84, [1.0, 1.01]),
    ("list_ready", matcher.MATCH_MODE_RAW, False, .84, [1.0, 1.01]),
    ("challenge", matcher.MATCH_MODE_RAW, False, .84, [1.0, 1.01]),
    ("confirm", matcher.MATCH_MODE_RAW, False, .84, [1.0]),
    ("lobby_arena", matcher.MATCH_MODE_RAW, False, .84, [1.0]),
    ("require_confirm", matcher.MATCH_MODE_RAW, False, .75, []),
    ("title", matcher.MATCH_MODE_WHITE_MASK, True, .75, []),
    ("title", matcher.MATCH_MODE_RAW, True, .95, []),
    ("title", matcher.MATCH_MODE_RAW, True, .20, []),
])
def test_overseas_near_miss_and_approved_named_gate(monkeypatch, name, mode, text, raw_score, retries):
    from auto_game_unified.core.vision_session import vision_execution

    calls = []
    def locate(*args, mode=matcher.MATCH_MODE_RAW, template_scale=1.0, **kwargs):
        calls.append((mode, template_scale))
        return matcher.Match((20, 20), raw_score if len(calls) == 1 else .95, template_scale)
    monkeypatch.setattr(matcher, "find_best_template", locate)
    image = np.zeros((80, 90, 3), np.uint8)
    template = np.zeros((10, 12, 3), np.uint8)
    with vision_execution("emulator"):
        matcher.configure_overseas_text(True)
        matcher.locate_with_fallback(name, image, template, .88, mode=mode, text=text)
    assert calls == [(mode, 1.0)] + [(matcher.MATCH_MODE_SMOOTH, scale) for scale in retries]


@pytest.mark.parametrize("backend,overseas,scales", [
    ("emulator", False, []),
    ("emulator", True, [1.01, 1.02, 1.03, .99, .98]),
    ("pc", False, [1.01, 1.02, 1.03, .99, .98]),
])
def test_repeated_text_uses_same_scoped_ladder(monkeypatch, backend, overseas, scales):
    from auto_game_unified.core.vision_session import vision_execution

    calls = []
    def scan(*args, mode=matcher.MATCH_MODE_RAW, template_scale=1.0, **kwargs):
        calls.append((mode, template_scale))
        if mode == matcher.MATCH_MODE_RAW:
            return matcher.RepeatedScan(best_score=.70)
        return matcher.RepeatedScan(matches=(matcher.Match((20, 20), .91, template_scale),))
    monkeypatch.setattr(matcher, "scan_repeated_templates", scan)
    frame = np.zeros((80, 90, 3), np.uint8)
    template = np.zeros((10, 12, 3), np.uint8)
    with vision_execution(backend):
        matcher.configure_overseas_text(overseas)
        result = matcher.scan_repeated_with_fallback("label", frame, template, .85, text=True)
    assert calls == [(matcher.MATCH_MODE_RAW, 1.0)] + [(matcher.MATCH_MODE_SMOOTH, v) for v in scales]
    assert bool(result.matches) == bool(scales)


@pytest.mark.parametrize("name", sorted(
    matcher.SMOOTH_FALLBACK_ANCHORS | matcher.SCALE_FALLBACK_ANCHORS
))
def test_overseas_named_compat_only_mirrors_registered_chinese_text(monkeypatch, name):
    from auto_game_unified.core.vision_session import vision_execution

    calls = []
    def locate(*args, mode=matcher.MATCH_MODE_RAW, template_scale=1.0, **kwargs):
        calls.append((mode, template_scale))
        return matcher.Match((20, 20), .70, template_scale)

    monkeypatch.setattr(matcher, "find_best_template", locate)
    frame = np.zeros((80, 90, 3), np.uint8)
    template = np.zeros((10, 12, 3), np.uint8)

    def probe(backend, overseas):
        calls.clear()
        with vision_execution(backend):
            matcher.configure_overseas_text(overseas)
            matcher.locate_with_fallback(name, frame, template, .85)
        return tuple(calls)

    pc = probe("pc", False)
    domestic = probe("emulator", False)
    foreign = probe("emulator", True)
    assert domestic == ((matcher.MATCH_MODE_RAW, 1.0),)
    excluded = {
        "stamina_material", "battle_turn_bar", "lobby_episode_menu", "battle_clear",
        "entry_card", "auto_off", "battle_failed", "lobby_story",
    }
    if name in excluded:
        assert foreign == domestic
    elif name in {"arena_ready", "list_ready", "challenge"}:
        assert foreign == pc + ((matcher.MATCH_MODE_SMOOTH, 1.01),)
    else:
        assert foreign == pc


def test_overseas_maze_exact_text_uses_pc_predicate_but_retains_emulator_backend(monkeypatch):
    from pathlib import Path
    from auto_game_unified.core.vision_session import vision_execution
    from auto_game_unified.games.epic7 import labyrinth_stone
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    templates = Path(__file__).resolve().parents[1] / "games" / "epic7" / "templates" / "labyrinth_stone"
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    monkeypatch.setattr(labyrinth_stone, "locate_with_fallback", lambda *a, **k: None)
    seen = []

    def confirm(screen, template, region, literal, size):
        seen.append(literal)
        return matcher.Match((region[0] + region[2] // 2, region[1] + region[3] // 2), .96)

    monkeypatch.setattr(labyrinth_stone, "confirm_text_template", confirm)
    for backend, overseas, expected in (("pc", False, True), ("emulator", False, False), ("emulator", True, True)):
        with vision_execution(backend):
            matcher.configure_overseas_text(overseas)
            machine = labyrinth_stone.LabyrinthStoneStateMachine(
                resolve_template_dir(templates, backend),
            )
            seen.clear()
            result = machine._locate(screen, "select_team_button")
            assert (result is not None) is expected
            assert seen == (["选择队伍"] if expected else [])
            assert matcher.active_backend() == backend


@pytest.mark.parametrize("fixture,loader,reader", [
    ("date_change_pc_live_20261103.png", "load_date_change_recognition", "find_date_change_close"),
    ("login_reward_pc_live_20261103.png", "load_login_reward_recognition", "find_login_reward_close"),
])
def test_named_notice_preserves_existing_emulator_recognition_scope(fixture, loader, reader):
    from pathlib import Path
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.core.vision_session import vision_execution
    from auto_game_unified.games.epic7 import global_popups
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = Path(__file__).resolve().parents[1]
    templates = root / "games" / "epic7" / "templates" / "global"
    screen = read_rgb_fixture(
        root / "tests" / "fixtures" / "epic7_global" / fixture,
    ).copy()
    frame_geometry.require_render_frame(screen)
    negative = np.zeros_like(screen)
    result = {}
    for backend, overseas in (("pc", False), ("emulator", True), ("emulator", False)):
        with vision_execution(backend):
            matcher.configure_overseas_text(overseas)
            loaded = getattr(global_popups, loader)(resolve_template_dir(templates, backend))
            observe = getattr(global_popups, reader)
            result[backend, overseas] = observe(screen, loaded)
            if backend == "emulator" and not overseas:
                assert result[backend, overseas] is None
                continue
            assert result[backend, overseas] is not None
            assert observe(negative, loaded) is None
            hidden_close = screen.copy()
            region = global_popups._DATE_CHANGE_CLOSE_REGION if "date_change" in fixture else global_popups._LOGIN_REWARD_CLOSE_REGION
            x, y, width, height = region
            hidden_close[y:y + height, x:x + width] = 0
            with pytest.raises(global_popups.SharedNoticeCloseUnconfirmed):
                observe(hidden_close, loaded)
    assert result["emulator", True] == result["pc", False]


def test_native_notice_does_not_start_new_ocr_path(monkeypatch):
    from pathlib import Path
    from auto_game_unified.core.vision_session import vision_execution
    from auto_game_unified.games.epic7 import global_popups as popups
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.tests.fixture_images import read_rgb_fixture

    root = Path(__file__).resolve().parents[1]
    assets = root / "games" / "epic7" / "templates" / "global"
    fixtures = root / "tests" / "fixtures" / "epic7_shop_refresh"
    with vision_execution("emulator"):
        matcher.configure_overseas_text(False)
        templates = resolve_template_dir(assets, "emulator")
        date = popups.load_date_change_recognition(templates)
        login = popups.load_login_reward_recognition(templates)
        monkeypatch.setattr(popups._PopupRegionReader, "exact",
                            lambda *_a, **_kw: pytest.fail("国服原有画像不得新增 OCR 路径"))
        for name in ("current_probe.png", "refresh_confirm_live.png",
                     "friendship_purchase_confirm_live_20261031.png"):
            screen = read_rgb_fixture(fixtures / name)
            assert popups.find_date_change_close(screen, date) is None
            assert popups.find_login_reward_close(screen, login) is None


@pytest.mark.parametrize(("name", "threshold"), [("tower_home", 0.82), ("home_enter", 0.88)])
@pytest.mark.parametrize(("backend", "overseas", "expected"), [
    ("pc", False, True), ("emulator", True, True), ("emulator", False, False),
])
def test_tower_home_text_aliases_share_existing_smooth_policy(monkeypatch, name, threshold, backend, overseas, expected):
    """实际两端入场原样约 0.811，原尺寸低通约 0.942；国服保持原样。"""
    calls = []

    def locate(*args, mode=matcher.MATCH_MODE_RAW, template_scale=1.0, **kwargs):
        calls.append((mode, template_scale))
        score = 0.811 if mode == matcher.MATCH_MODE_RAW else 0.942
        return matcher.Match((20, 20), score, template_scale)

    monkeypatch.setattr(matcher, "find_best_template", locate)
    frame = np.zeros((80, 90, 3), np.uint8)
    template = np.zeros((10, 12, 3), np.uint8)
    with matcher.matching_backend(backend), matcher.overseas_text_scope():
        matcher.configure_overseas_text(overseas)
        result = matcher.locate_with_fallback(name, frame, template, threshold)
    assert (result is not None) is expected
    assert calls == [(matcher.MATCH_MODE_RAW, 1.0)] + (
        [(matcher.MATCH_MODE_SMOOTH, 1.0)] if expected else []
    )
