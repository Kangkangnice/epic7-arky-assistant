"""The inspection tool must not start a route or send game input."""

from types import SimpleNamespace

import numpy as np
import pytest

from auto_game_unified.tools import frame_geometry_check as check


@pytest.fixture
def original_frame():
    frame = np.empty((1080, 1920, 3), dtype=np.uint8)
    frame[:] = (170, 33, 4)
    frame[0, 0] = (2, 5, 7)
    return frame


def test_original_frame_keeps_one_observation_and_original_rgb(original_frame):
    report = check.inspect_original_frame(original_frame, source="fixture")
    assert report["observations"] == 1
    assert report["source"] == "fixture"
    assert report["coordinate_size"] == [1920, 1080]
    assert report["anchor_points"] == {
        "content_origin": [0, 0], "content_bottom_right": [1919, 1079],
    }
    assert report["mode"] == "read_only" and report["dispatch"] == "forbidden"
    assert tuple(original_frame[0, 0]) == (2, 5, 7)


@pytest.mark.parametrize("shape", [(1080, 1919, 3), (1920, 1080, 3), (1132, 1982, 4), (1080, 1920, 4)])
def test_unknown_or_wrong_coordinate_domain_is_rejected(shape):
    with pytest.raises(ValueError):
        check.inspect_original_frame(np.zeros(shape, dtype=np.uint8), source="fixture")


def test_oversized_frame_is_rejected_even_with_blank_or_nonblank_boundary():
    for value in (0, 1):
        frame = np.zeros((1132, 1982, 3), dtype=np.uint8)
        frame[12, 23] = value
        with pytest.raises(ValueError):
            check.inspect_original_frame(frame, source="fixture")


def test_lobby_ocr_observes_one_literal_without_issuing_an_action(original_frame, monkeypatch):
    calls = []

    def read(image, region, literal, reference_size):
        calls.append((image.shape, region, literal, reference_size))
        return SimpleNamespace(center=(1818, 486), score=0.66058)

    monkeypatch.setattr(check, "_read_text", read)
    report = check.inspect_original_frame(original_frame, source="fixture", lobby_battle_text=True)
    assert calls == [((1080, 1920, 3), (1650, 378, 270, 220), "战斗", (1920, 1080))]
    evidence = report["lobby_battle_text"]
    assert evidence["match"] == {"point_in_content": [1818, 486], "score": 0.66058}
    assert evidence["status"] == "literal_confirmed"
    assert report["observations"] == 1 and report["dispatch"] == "forbidden"
    monkeypatch.setattr(check, "_read_text", lambda *_: None)
    negative = check.inspect_original_frame(original_frame, source="fixture", lobby_battle_text=True)
    assert negative["lobby_battle_text"]["status"] == "no_literal_confirmed"
    assert negative["lobby_battle_text"]["match"] is None


def test_live_cli_reads_once_and_cannot_accept_live_route_flags(original_frame, monkeypatch, capsys):
    calls = []

    def capture(backend):
        calls.append(backend)
        return original_frame

    monkeypatch.setattr(check, "_capture_once", capture)
    assert check.main(["--backend", "pc"]) == 0
    assert calls == ["pc"]
    assert '"source": "pc"' in capsys.readouterr().out
    with pytest.raises(SystemExit, match="2"):
        check.main(["--backend", "pc", "--live", "--mode", "arena"])
    assert calls == ["pc"]


def test_read_failure_reports_only_exception_type_not_local_details(monkeypatch, capsys):
    def failed(_):
        raise RuntimeError("personal name and path must not go in the report")

    monkeypatch.setattr(check, "_capture_once", failed)
    assert check.main(["--backend", "emulator"]) == 1
    stdout = capsys.readouterr().out
    assert '"error": "RuntimeError"' in stdout and "personal name" not in stdout


def test_fixture_cli_uses_unicode_paths_and_does_not_call_capture(original_frame, monkeypatch, tmp_path, capsys):
    from auto_game_unified.core.image_io import imwrite

    fixture = tmp_path / "本地大厅.png"
    assert imwrite(fixture, original_frame[:, :, ::-1])

    def must_not_capture(_):
        pytest.fail("fixture inspection must not capture from a device")

    monkeypatch.setattr(check, "_capture_once", must_not_capture)
    assert check.main(["--fixture", str(fixture)]) == 0
    out = capsys.readouterr().out
    assert '"source": "fixture"' in out and '"dispatch": "forbidden"' in out
    assert str(fixture) not in out


@pytest.mark.parametrize(
    ("backend", "window_name"),
    [("pc", "Epic7PcWindow"), ("emulator", "Epic7Window")],
)
def test_capture_facade_uses_only_backend_capture(backend, window_name, original_frame, monkeypatch):
    from auto_game_unified.core import pc_window, window

    calls = []

    class ParkedGame:
        def capture_content(self):
            calls.append("capture_content")
            return original_frame

    for module, cls in ((pc_window, "Epic7PcWindow"), (window, "Epic7Window")):
        def factory(factory_name=cls):
            assert factory_name == window_name
            calls.append(factory_name)
            return ParkedGame()

        monkeypatch.setattr(module, cls, factory)
    np.testing.assert_array_equal(check._capture_once(backend), original_frame)
    assert calls == [window_name, "capture_content"]


def test_ocr_consumers_get_read_only_views_and_cannot_change_original(original_frame, monkeypatch):
    before = original_frame.copy()

    def read(image, *_):
        with pytest.raises(ValueError, match="read-only"):
            image[0, 0] = [255, 255, 255]
        return None

    monkeypatch.setattr(check, "_read_text", read)
    check.inspect_original_frame(original_frame, source="fixture", lobby_battle_text=True)
    assert original_frame.flags.writeable
    np.testing.assert_array_equal(original_frame, before)


def test_real_lobby_battle_candidate_uses_original_region():
    frame = _navigation_frame("lobby_bright_illustration_live_20261215")
    report = check.inspect_original_frame(frame, source="fixture", lobby_battle_candidate=True)
    evidence = report["lobby_battle_candidate"]
    assert evidence["point_in_content"] == [1818, 486]
    assert evidence["score"] >= 0.82
    assert report["dispatch"] == "forbidden"


def test_real_lobby_wrong_dimensions_do_not_reach_recognition():
    frame = _navigation_frame("lobby_bright_illustration_live_20261215")
    for wrong in (np.concatenate((frame, np.zeros((1080, 1, 3), np.uint8)), axis=1),
                  np.concatenate((np.ones((1, 1920, 3), np.uint8), frame), axis=0)):
        with pytest.raises(ValueError):
            check.inspect_original_frame(wrong, source="fixture", lobby_battle_candidate=True)


@pytest.mark.parametrize("name", ["lobby_spectator_live_20261122", "quick_menu_over_lobby", "arena_mode", "arena_mode_regular_rank_20261005"])
def test_lobby_battle_probe_does_not_invent_positive_in_other_scenes(name):
    frame = _navigation_frame(name)
    evidence = check.inspect_native_lobby_battle(frame, backend="pc")
    if name == "arena_mode":
        assert evidence["status"] == "invalid_original_frame"
    else:
        assert evidence["native_evidence"] is None
    assert evidence["verified_point_in_content"] is None


def _navigation_frame(name):
    from pathlib import Path

    import cv2
    from auto_game_unified.core.image_io import imread

    frame = imread(Path(__file__).parent / "fixtures/epic7_navigation" / f"{name}.png")
    assert frame is not None
    return cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_lobby_battle_navigation_keeps_page_and_point_on_real_bright_frame(backend, monkeypatch, capsys):
    import json

    from auto_game_unified.core.matcher import active_backend, matching_backend

    frame = _navigation_frame("lobby_bright_illustration_live_20261215")
    captured = []

    def capture(name):
        captured.append(name)
        return frame

    monkeypatch.setattr(check, "_capture_once", capture)
    other = "pc" if backend == "emulator" else "emulator"
    with matching_backend(other):
        assert check.main(["--backend", backend, "--lobby-battle-navigation"]) == 0
        assert active_backend() == other
    assert captured == [backend]
    result = json.loads(capsys.readouterr().out)
    assert result["recognition_backend"] == backend
    plan = result["lobby_battle_navigation"]
    assert plan["observed_page"] == "lobby"
    assert plan["verified_point_in_content"] == plan["production_point_in_content"] == [1818, 486]
    assert plan["status"] == "same_fallback_and_point"


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("name", "expected_status"), [
    ("arena_mode", "invalid_original_frame"),
    ("arena_mode_regular_rank_20261005", "not_on_lobby"),
    ("quick_menu_over_lobby", "not_on_lobby"),
    ("lobby_spectator_live_20261122", "not_on_lobby"),
])
def test_actual_navigation_does_not_offer_battle_point_on_other_pages(backend, name, expected_status):
    frame = _navigation_frame(name)
    navigation = check.inspect_native_lobby_battle(frame, backend=backend)
    assert navigation["status"] == expected_status
    assert navigation["verified_point_in_content"] is None
    assert navigation.get("production_point_in_content") is None


def test_battle_like_region_on_wrong_page_is_not_enough_for_navigation():
    from auto_game_unified.games.epic7.lobby_text_evidence import battle_content_region

    # Constructed negative: transport only the actual localized patch to a
    # different original page; this never represents a real capture.
    frame = _navigation_frame("arena_mode_regular_rank_20261005")
    lobby = _navigation_frame("lobby_bright_illustration_live_20261215")
    x, y, w, h = battle_content_region()
    frame[y:y + h, x:x + w] = lobby[y:y + h, x:x + w]
    report = check.inspect_original_frame(frame, source="fixture", lobby_battle_navigation=True)
    assert report["lobby_battle_candidate"]["point_in_content"] == [1818, 486]
    navigation = report["lobby_battle_navigation"]
    assert navigation["status"] == "not_on_lobby"
    assert navigation["verified_point_in_content"] is None


def test_candidate_disappearance_does_not_pass_navigation_check(monkeypatch):
    from auto_game_unified.games.epic7 import navigation

    frame = _navigation_frame("lobby_bright_illustration_live_20261215")
    original = navigation.Epic7Navigator._locate

    def hide_production_candidate(self, screen, name, *a, **kw):
        if name == "lobby_battle" and kw.get("lobby_text_fallback"):
            return None
        return original(self, screen, name, *a, **kw)

    # Keep independent lobby evidence established, then force the actual
    # decision path to lose the candidate.
    from auto_game_unified.core.matcher import matching_backend

    with matching_backend("emulator"):
        navigator = check._read_only_navigator("emulator")
        page = navigator.observe(frame)
        score = navigator.observe_lobby_anchors_content(frame)
    monkeypatch.setattr(navigation.Epic7Navigator, "observe", lambda *_: page)
    monkeypatch.setattr(navigation.Epic7Navigator, "observe_lobby_anchors_content", lambda *_: score)
    monkeypatch.setattr(navigation.Epic7Navigator, "_locate", hide_production_candidate)
    plan = check.inspect_native_lobby_battle(frame, backend="emulator")
    assert plan["native_evidence"]["point_in_content"] == [1818, 486]
    assert plan["production_point_in_content"] is None
    assert plan["status"] == "native_disagrees"
    assert plan["verified_point_in_content"] is None


def test_pc_event_badge_uses_standard_anchor_not_text_fallback():
    frame = _navigation_frame("lobby_battle_event_badge_pc_live_20261203")
    plan = check.inspect_native_lobby_battle(frame, backend="pc")
    assert plan["status"] == "same_standard_anchor"
    assert plan["standard_comparison_point"] == [1818, 486]
    assert plan["verified_point_in_content"] is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("mode", "destination", "expected_page"), [
    ("expedition", "expedition_battle_menu", "battle_menu"),
    ("tower", "expedition_season_menu_live_20260917", "season_menu"),
    ("labyrinth_stone", "battle_menu_third_tab_20261012", "battle_other_menu"),
])
def test_original_navigation_replays_actual_first_hop(backend, mode, destination, expected_page):
    from pathlib import Path

    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.modes import MODE_SPECS
    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    lobby = _navigation_frame("lobby_bright_illustration_live_20261215")
    arrival = _navigation_frame(destination)
    root = resolve_template_dir(Path(__file__).resolve().parents[1] / "games/epic7/templates", backend)
    templates = build_navigation_templates(root)
    step = MODE_SPECS[mode].navigation_plan.steps[0]
    assert step.source == "lobby" and step.anchor == "lobby_battle"
    assert expected_page in step.targets
    clicks = []
    frames = iter([lobby, lobby, lobby, arrival, arrival])

    def forbidden(*_):
        pytest.fail("unexpected recovery input in first-hop replay")

    runtime = Runtime(lambda: next(frames), clicks.append, back=forbidden, wake=forbidden,
                      swipe=forbidden, emit=lambda _: None)
    navigator = Epic7Navigator(templates, runtime, sleep=lambda _: None, template_root=root,
                               transition_frames=5)
    with matching_backend(backend):
        result = navigator._transition(step.source, step.targets, step.anchor, step.label)
        assert result is arrival
        assert navigator.observe(result).name == expected_page
    assert clicks == [(1818, 486)]


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_original_navigation_wrong_page_cannot_enter_via_matching_battle_patch(backend):
    from pathlib import Path

    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.lobby_text_evidence import battle_content_region, locate_lobby_battle
    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    lobby = _navigation_frame("lobby_bright_illustration_live_20261215")
    wrong = _navigation_frame("arena_mode_regular_rank_20261005")
    x, y, width, height = battle_content_region()
    wrong[y:y+height, x:x+width] = lobby[y:y+height, x:x+width]
    root = resolve_template_dir(Path(__file__).resolve().parents[1] / "games/epic7/templates", backend)
    templates = build_navigation_templates(root)

    def forbidden(*_):
        pytest.fail("wrong page must not send a game input")

    runtime = Runtime(lambda: wrong, forbidden, back=forbidden, wake=forbidden,
                      swipe=forbidden, emit=lambda _: None)
    navigator = Epic7Navigator(templates, runtime, sleep=lambda _: None, template_root=root,
                               transition_frames=2)
    with matching_backend(backend):
        assert locate_lobby_battle(wrong, templates.lobby_battle) is not None
        with pytest.raises(RuntimeError, match="导航开始前"):
            navigator._transition("lobby", ("battle_menu", "season_menu", "battle_other_menu"),
                                  "lobby_battle", "进入战斗菜单")


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_default_navigator_uses_original_frame_for_every_text_anchor(backend, monkeypatch):
    from pathlib import Path

    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7 import navigation

    lobby = _navigation_frame("lobby_bright_illustration_live_20261215")
    templates = navigation.build_navigation_templates(
        Path(__file__).resolve().parents[1] / "games/epic7/templates"
    )
    clicks = []
    runtime = Runtime(lambda: lobby, clicks.append)
    navigator = navigation.Epic7Navigator(templates, runtime)
    seen = []
    direct = navigation.locate_lobby_battle
    other = navigation.locate_lobby_text_anchor

    def tracked_direct(screen, template):
        assert screen is lobby
        seen.append("battle")
        return direct(screen, template)

    def tracked_other(screen, anchor, *a, **kw):
        assert screen is lobby
        seen.append(anchor)
        return other(screen, anchor, *a, **kw)

    monkeypatch.setattr(navigation, "locate_lobby_battle", tracked_direct)
    monkeypatch.setattr(navigation, "locate_lobby_text_anchor", tracked_other)
    with matching_backend(backend):
        battle = navigator._locate_lobby_text(lobby, "lobby_battle")
        arena = navigator._locate_lobby_text(lobby, "lobby_arena")
        assert battle is not None and arena is not None
        assert battle.center == (1818, 486)
    assert seen == ["battle", "lobby_arena"]
    assert not clicks


def _list_frame(group, name):
    from pathlib import Path

    import cv2
    from auto_game_unified.core.image_io import imread

    image = imread(Path(__file__).parent / "fixtures" / group / f"{name}.png")
    assert image is not None
    return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)


@pytest.mark.parametrize("suffix", ["a", "b", "c"])
def test_shop_local_window_preserves_real_scroll_and_settle_evidence(suffix):
    from auto_game_unified.games.epic7.evidence.shop_refresh import (
        LIST_FINGERPRINT_CHANGE_BITS,
        ShopRefreshObserver,
        list_fingerprint,
        shop_fingerprint_distance,
    )

    hashes = []
    for phase in ("top", "peak", "bottom"):
        frame = _list_frame("epic7_shop_refresh", f"shop_scroll_{phase}_live_20260914_{suffix}")
        candidate = ShopRefreshObserver._fingerprint(frame)
        assert candidate == list_fingerprint(frame, (650, 88, 1270, 992))
        hashes.append(candidate)
    top, peak, bottom = hashes
    assert shop_fingerprint_distance(top, bottom) >= LIST_FINGERPRINT_CHANGE_BITS
    assert shop_fingerprint_distance(peak, bottom) < LIST_FINGERPRINT_CHANGE_BITS


@pytest.mark.parametrize("name", ["shop", "shop_clipped_bottom_row_live_20261019", "shop_mostly_bought"])
def test_maze_local_window_matches_each_static_list_without_claiming_movement(name):
    from auto_game_unified.games.epic7.evidence.shop_refresh import list_fingerprint
    from auto_game_unified.games.epic7.labyrinth_stone import LabyrinthStoneStateMachine

    # Independent real pages can verify per-frame equality, not a swipe transition.
    frame = _list_frame("epic7_labyrinth_stone", name)
    assert LabyrinthStoneStateMachine._shop_list_fingerprint(frame) == list_fingerprint(
        frame, (833, 68, 447, 940),
    )


def test_noncanonical_frames_rejected_by_both_list_readers():
    from auto_game_unified.games.epic7.evidence.shop_refresh import ShopRefreshObserver
    from auto_game_unified.games.epic7.labyrinth_stone import LabyrinthStoneStateMachine

    shop = _list_frame("epic7_shop_refresh", "shop_scroll_bottom_live_20260914_a")[:1060, :1900]
    maze = _list_frame("epic7_labyrinth_stone", "shop")[:1000, :1250]
    with pytest.raises(ValueError):
        ShopRefreshObserver._fingerprint(shop)
    with pytest.raises(ValueError):
        LabyrinthStoneStateMachine._shop_list_fingerprint(maze)


@pytest.mark.parametrize("truncate", [False, True])
def test_shop_fixed_original_windows_keep_pixels_and_origins(truncate):
    from auto_game_unified.games.epic7.evidence.shop_refresh import (
        LIST_ROW_CONTENT_REGION, ShopRefreshObserver, _raw_content_crop,
    )

    frame = _list_frame("epic7_shop_refresh", "refresh_source_20261106")
    if truncate:
        frame = frame[:1000, :1450]
    for region, width, height in (
        (LIST_ROW_CONTENT_REGION, 850, 940),
        (ShopRefreshObserver._ITEM_CONTENT_REGION, 380, 992),
    ):
        assert tuple(region[:2]) == (650, 88)
        if truncate:
            with pytest.raises(ValueError):
                _raw_content_crop(frame, region)
        else:
            crop = _raw_content_crop(frame, region)
            np.testing.assert_array_equal(crop, frame[88:88 + height, 650:650 + width])
            assert np.shares_memory(crop, frame)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_lobby_content_fallback_preserves_original_capture_and_ocr_coordinates(backend):
    from pathlib import Path

    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.recognition_trace import note_frame, recognition_scope
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    lobby = _navigation_frame("lobby_bright_illustration_live_20261215")
    root = resolve_template_dir(Path(__file__).resolve().parents[1] / "games/epic7/templates", backend)
    templates = build_navigation_templates(root)
    navigator = Epic7Navigator(templates, Runtime(lambda: lobby, lambda _: None))
    with matching_backend(backend), recognition_scope() as trace:
        note_frame(lobby)
        match = navigator._locate_lobby_text(lobby, "lobby_battle")
        assert match is not None and match.center == (1818, 486)
        results = [event for event in trace.events if event["name"] == "literal_text"]
    assert results and results[0]["frame"] == 1
    assert results[0]["region"] == (1650, 378, 270, 220)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_original_lobby_battle_reader_reaches_expected_target_from_real_pixels(backend, monkeypatch):
    from auto_game_unified.games.epic7 import lobby_text_evidence as lobby

    rendered = _navigation_frame("lobby_bright_illustration_live_20261215")
    read = lobby.locate_lobby_battle

    def read_original(content, template):
        assert content.shape == (1080, 1920, 3)
        assert not content.flags.writeable and np.shares_memory(content, rendered)
        return read(content, template)

    monkeypatch.setattr(lobby, "locate_lobby_battle", read_original)
    result = check.inspect_native_lobby_battle(rendered, backend=backend)
    assert result["status"] == "same_fallback_and_point"
    assert result["observed_page"] == "lobby"
    actual, production = result["native_evidence"], result["production_evidence"]
    assert actual["point_in_content"] == production["point_in_content"] == [1818, 486]
    assert actual["scale"] == production["scale"]
    assert actual["score"] >= 0.82
    assert actual["score"] == pytest.approx(production["score"], abs=1e-6)
    assert result["verified_point_in_content"] == [1818, 486]


def test_native_evidence_under_wrong_page_never_yields_a_verified_point(monkeypatch):
    from auto_game_unified.games.epic7 import lobby_text_evidence as lobby

    frame = _navigation_frame("quick_menu_over_lobby")
    # Negative control: force only the local evidence to hit; the actual
    # production page guard must still reject this quick menu frame.
    from auto_game_unified.core.matcher import Match

    monkeypatch.setattr(lobby, "locate_lobby_battle", lambda *_: Match((1818, 486), 0.9))
    result = check.inspect_native_lobby_battle(frame, backend="pc")
    assert result["observed_page"] == "quick_menu"
    assert result["native_evidence"]["point_in_content"] == [1818, 486]
    assert result["status"] == "not_on_lobby"
    assert result["verified_point_in_content"] is None


def test_native_fixture_option_declines_wrong_dimensions(monkeypatch, tmp_path):
    from auto_game_unified.core.image_io import imwrite

    def forbidden(*_args, **_kwargs):
        pytest.fail("unsupported input must not capture or start navigation")

    monkeypatch.setattr(check, "_capture_once", forbidden)
    monkeypatch.setattr(check, "_read_only_navigator", forbidden)
    wrong = np.zeros((1132, 1982, 3), dtype=np.uint8)
    wrong[0, 0] = (1, 2, 3)
    path = tmp_path / "有补边颜色.png"
    assert imwrite(path, wrong[:, :, ::-1])
    assert check.main(["--fixture", str(path), "--native-lobby-battle"]) == 2



@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_native_probe_reads_device_once_without_other_capture(backend, monkeypatch, capsys):
    import json
    from auto_game_unified.core import pc_window, window

    source = _navigation_frame("lobby_bright_illustration_live_20261215").copy()
    calls = []

    class ParkedRawGame:
        def capture_content(self):
            calls.append(backend)
            return source

        def capture(self):
            pytest.fail("live original inspection must not call another capture")

        def click(self, *_args):
            pytest.fail("read-only raw inspection must not click")

    module, name = (pc_window, "Epic7PcWindow") if backend == "pc" else (window, "Epic7Window")
    monkeypatch.setattr(module, name, ParkedRawGame)
    assert check.main(["--backend", backend, "--native-lobby-battle"]) == 0
    assert calls == [backend]
    result = json.loads(capsys.readouterr().out)
    assert result["source"] == result["recognition_backend"] == backend
    assert result["input_domain"] == "content_capture"
    assert result["status"] == "same_fallback_and_point"
    assert result["verified_point_in_content"] == [1818, 486]


def test_native_live_probe_rejects_a_backend_returning_wrong_dimensions(monkeypatch, capsys):
    monkeypatch.setattr(check, "_capture_once", lambda *_args, **_kwargs: np.zeros((1132, 1982, 3), np.uint8))
    assert check.main(["--backend", "pc", "--native-lobby-battle"]) == 1
    assert '"error": "ValueError"' in capsys.readouterr().out


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("fixture", "page"), [
    ("exit_dialog", "exit_dialog"),
    ("exit_dialog_updated", "exit_dialog"),
    ("quick_menu_over_lobby", "quick_menu"),
    ("quick_menu_over_arena_live_20261030", "quick_menu"),
])
def test_raw_foreground_replay_preserves_real_overlays_before_admitting_lobby(fixture, page, backend):

    frame = _navigation_frame(fixture)
    report = check.inspect_native_lobby_battle(frame, backend=backend)
    assert report["status"] != "invalid_original_frame", f"缺少真实原图样本：{fixture}"
    assert report["observed_page"] == page
    assert report["status"] == "not_on_lobby"
    assert report["verified_point_in_content"] is None


def test_original_upper_layer_veto_cannot_confirm_battle_point(monkeypatch):
    from auto_game_unified.games.epic7 import navigation

    original = navigation.Epic7Navigator._locate

    def conflicting(self, screen, name, *args, **kwargs):
        if name in {"exit_title", "exit_cancel"}:
            return navigation.Match((995, 600), 0.99, 1.0)
        return original(self, screen, name, *args, **kwargs)

    monkeypatch.setattr(navigation.Epic7Navigator, "_locate", conflicting)
    frame = _navigation_frame("lobby_bright_illustration_live_20261215")
    report = check.inspect_native_lobby_battle(frame, backend="pc")
    assert report["observed_page"] == "exit_dialog"
    assert report["native_evidence"]["point_in_content"] == [1818, 486]
    assert report["status"] == "not_on_lobby"
    assert report["verified_point_in_content"] is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("fixture", ["lobby_battle_event_badge_pc_live_20261203", "lobby_animated_updated"])
def test_native_lobby_page_preserves_standard_battle_anchor(backend, fixture):

    frame = _navigation_frame(fixture)
    report = check.inspect_native_lobby_battle(frame, backend=backend)
    assert report["observed_page"] == "lobby"
    assert report["status"] == "same_standard_anchor"
    previous, current = report["production_evidence"], report["standard_evidence"]
    assert current["point_in_content"] == previous["point_in_content"]
    assert current["scale"] == previous["scale"]
    assert current["score"] >= 0.82
    assert current["score"] == pytest.approx(previous["score"], abs=1e-6)
    assert report["verified_point_in_content"] is None  # No new ability to dispatch input.


def test_native_page_reads_lobby_identity_not_only_the_battle_button(monkeypatch):
    from auto_game_unified.games.epic7 import navigation

    original = navigation.Epic7Navigator._locate

    def without_main_anchor(self, screen, name, *args, **kwargs):
        if name in {"lobby_story", "lobby_story_tight_white"}:
            return None
        return original(self, screen, name, *args, **kwargs)

    monkeypatch.setattr(navigation.Epic7Navigator, "_locate", without_main_anchor)
    frame = _navigation_frame("lobby_bright_illustration_live_20261215")
    report = check.inspect_native_lobby_battle(frame, backend="pc")
    assert report["observed_page"] != "lobby"
    assert report["native_evidence"]["point_in_content"] == [1818, 486]
    assert report["status"] == "not_on_lobby"
    assert report["verified_point_in_content"] is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("fixture", "page"), [
    ("expedition_battle_menu", "battle_menu"),
    ("battle_menu_season_tab_glow_live_20261210", "battle_menu"),
    ("expedition_season_menu_live_20260917", "season_menu"),
    ("battle_menu_third_tab_20261012", "battle_other_menu"),
    ("arena_mode", "arena_mode"),
    ("arena_mode_regular_rank_20261005", "arena_mode"),
])
def test_raw_battle_menu_and_arena_are_distinct_on_real_pixels(backend, fixture, page):
    raw = _navigation_frame(fixture)
    report = check.inspect_native_lobby_battle(raw, backend=backend)
    assert report["status"] != "invalid_original_frame", f"缺少真实原图样本：{fixture}"
    assert report["observed_page"] == page
    assert report["status"] == "not_on_lobby"
    assert report["verified_point_in_content"] is None


def test_original_missing_selected_tab_is_not_verified_arrival(monkeypatch):
    from auto_game_unified.games.epic7 import navigation

    original = navigation.Epic7Navigator._locate

    def hide_general_selection(self, screen, name, *args, **kwargs):
        if name == "battle_general_active":
            return None
        return original(self, screen, name, *args, **kwargs)

    monkeypatch.setattr(navigation.Epic7Navigator, "_locate", hide_general_selection)
    frame = _navigation_frame("expedition_battle_menu")
    report = check.inspect_native_lobby_battle(frame, backend="pc")
    assert report["observed_page"] != "battle_menu"
    assert report["status"] == "not_on_lobby"
    assert report["verified_point_in_content"] is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("group", "fixture", "page"), [
    ("epic7_story", "friendship_points_popup", "friendship_points_popup"),
    ("epic7_world_boss", "knights_signin_popup", "knights_signin_popup"),
    ("epic7_world_boss", "gift_support_popup", "gift_support_popup"),
    ("epic7_world_boss", "knights_weekly_reward_popup", "knights_weekly_reward_popup"),
    ("epic7_world_boss", "worldboss_support_reward_live_20261019", "worldboss_support_reward_popup"),
])
def test_raw_priority_popups_keep_their_real_page_ahead_of_lower_evidence(backend, group, fixture, page):

    screenshot = _list_frame(group, fixture)
    report = check.inspect_native_lobby_battle(screenshot, backend=backend)
    assert report["observed_page"] == page
    assert report["status"] == "not_on_lobby"
    assert report["verified_point_in_content"] is None


@pytest.mark.parametrize(("group", "name", "state"), [
    ("epic7_arena", "battle_auto_dead_one_live_20260814", "auto_controls"),
    ("epic7_tower", "battle_manual_auto_icon_dead_zone", "transition"),
    ("epic7_story", "battle_manual_skill_variant_live_20260815", "transition"),
])
def test_raw_battle_probe_reports_exact_state_and_never_confers_input(group, name, state):
    frame = _list_frame(group, name)
    report = check.inspect_native_battle_controls(frame, backend="pc")
    assert report["status"] == "original_observation"
    assert report["native_controls"] == state
    assert report["mode"] == "read_only"
    assert report["dispatch"] == "forbidden"
    assert "verified_point_in_content" not in report


@pytest.mark.parametrize(("backend", "group", "fixture", "page"), [
    ("emulator", "epic7_arena", "rank_promotion_master", "arena_rank_promotion"),
    ("pc", "epic7_arena", "rank_promotion_pc_live_20261103", "arena_rank_promotion"),
    ("emulator", "epic7_global", "arena_rank_reward_live_20261020", "arena_rank_reward_popup"),
    ("pc", "epic7_global", "arena_rank_reward_pc_live_20261106", "arena_rank_reward_popup"),
    ("emulator", "epic7_navigation", "story_playing_live_20260813", "story_playing"),
    ("pc", "epic7_story", "skip_confirm_persisted_live_20260813", "story_skip_confirm"),
])
def test_raw_rank_and_story_modals_keep_precedence_in_full_observer(backend, group, fixture, page):

    report = check.inspect_native_lobby_battle(_list_frame(group, fixture), backend=backend)
    assert report["observed_page"] == page
    assert report["status"] == "not_on_lobby"
    assert report["verified_point_in_content"] is None
