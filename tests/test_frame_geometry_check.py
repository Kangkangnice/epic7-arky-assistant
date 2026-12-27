"""The inspection tool must not start a route or send game input."""

from types import SimpleNamespace

import numpy as np
import pytest

from auto_game_unified.tests import legacy_frame_archive
from auto_game_unified.tools import frame_geometry_check as check


@pytest.fixture
def canvas():
    frame = np.zeros((1132, 1982, 3), dtype=np.uint8)
    frame[52:, :1920] = (170, 33, 4)
    frame[52, 0] = (2, 5, 7)
    return frame


def test_both_views_share_one_observation_and_keep_rgb(canvas):
    report = check.inspect_canvas(canvas, source="fixture")
    assert report["observations"] == 1
    assert report["source"] == "fixture"
    assert report["coordinate_domains"] == {"legacy": [1982, 1132], "content": [1920, 1080]}
    assert report["padding_is_zero"] and report["exact_round_trip"]
    assert report["anchor_points"] == {
        "content_origin": [0, 0], "content_bottom_right": [1919, 1079],
        "top_padding": None, "right_padding": None,
    }
    assert report["mode"] == "read_only"


@pytest.mark.parametrize("shape", [(1080, 1920, 3), (1920, 1080, 3), (1132, 1982, 4)])
def test_unknown_or_wrong_coordinate_domain_is_rejected(shape):
    with pytest.raises(ValueError, match="1982×1132"):
        check.inspect_canvas(np.zeros(shape, dtype=np.uint8), source="fixture")


def test_nonzero_historical_padding_cannot_pass_equivalence(canvas):
    canvas[12, 23] = (1, 1, 1)
    report = check.inspect_canvas(canvas, source="fixture")
    assert not report["padding_is_zero"]
    assert not report["exact_round_trip"]


def test_lobby_ocr_disagreement_retains_evidence_without_issuing_an_action(canvas, monkeypatch):
    calls = []

    def read(image, region, literal, reference_size):
        calls.append((image.shape, region, literal, reference_size))
        if image.shape[:2] == (1132, 1982):
            return SimpleNamespace(center=(1818, 538), score=0.66058)
        return None

    monkeypatch.setattr(check, "_read_text", read)
    report = check.inspect_canvas(canvas, source="fixture", lobby_battle_text=True)
    assert calls == [
        ((1132, 1982, 3), (1650, 430, 332, 220), "战斗", (1982, 1132)),
        ((1080, 1920, 3), (1650, 378, 270, 220), "战斗", (1920, 1080)),
    ]
    evidence = report["lobby_battle_text"]
    assert evidence["legacy"] == {"point_in_content": [1818, 486], "score": 0.66058}
    assert evidence["clipped"] is None
    assert evidence["status"] == "different"
    assert report["observations"] == 1


def test_live_cli_reads_once_and_cannot_accept_live_route_flags(canvas, monkeypatch, capsys):
    calls = []

    def capture(backend):
        calls.append(backend)
        return check.geometry.render_view(canvas)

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


def test_fixture_cli_uses_unicode_paths_and_does_not_call_capture(canvas, monkeypatch, tmp_path, capsys):
    from auto_game_unified.core.image_io import imwrite

    fixture = tmp_path / "本地大厅.png"
    assert imwrite(fixture, canvas[:, :, ::-1])

    def must_not_capture(_):
        pytest.fail("fixture inspection must not capture from a device")

    monkeypatch.setattr(check, "_capture_once", must_not_capture)
    assert check.main(["--fixture", str(fixture)]) == 0
    out = capsys.readouterr().out
    assert '"source": "fixture"' in out and '"exact_round_trip": true' in out
    assert str(fixture) not in out


@pytest.mark.parametrize(
    ("backend", "window_name"),
    [("pc", "Epic7PcWindow"), ("emulator", "Epic7Window")],
)
def test_capture_facade_uses_only_backend_capture(backend, window_name, canvas, monkeypatch):
    from auto_game_unified.core import pc_window, window

    calls = []

    class ParkedGame:
        def capture_content(self):
            calls.append("capture_content")
            return check.geometry.render_view(canvas)

    for module, cls in ((pc_window, "Epic7PcWindow"), (window, "Epic7Window")):
        def factory(factory_name=cls):
            assert factory_name == window_name
            calls.append(factory_name)
            return ParkedGame()

        monkeypatch.setattr(module, cls, factory)
    np.testing.assert_array_equal(check._capture_once(backend), check.geometry.render_view(canvas))
    assert calls == [window_name, "capture_content"]


def test_ocr_consumers_get_read_only_views_and_cannot_change_original(canvas, monkeypatch):
    before = canvas.copy()

    def read(image, *_):
        with pytest.raises(ValueError, match="read-only"):
            image[0, 0] = [255, 255, 255]
        return None

    monkeypatch.setattr(check, "_read_text", read)
    check.inspect_canvas(canvas, source="fixture", lobby_battle_text=True)
    assert canvas.flags.writeable
    np.testing.assert_array_equal(canvas, before)


def test_real_lobby_anchor_needs_compatible_roi_not_simple_crop():
    from pathlib import Path

    import cv2

    from auto_game_unified.core.image_io import imread

    frame = imread(
        Path(__file__).parent / "fixtures/epic7_navigation/lobby_bright_illustration_live_20261215.png"
    )
    assert frame is not None
    legacy = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    found = check.inspect_canvas(legacy, source="fixture", lobby_battle_candidate=True)
    evidence = found["lobby_battle_candidate"]
    assert evidence["compatibility_status"] == "same_candidate"
    assert evidence["legacy"]["point_in_content"] == [1818, 486]
    assert evidence["legacy"] == evidence["compatible_roi"]
    assert evidence["clipped"] is None


def test_real_lobby_anchor_masks_out_non_reconstructible_history():
    from pathlib import Path

    import cv2

    from auto_game_unified.core.image_io import imread

    frame = imread(
        Path(__file__).parent / "fixtures/epic7_navigation/lobby_bright_illustration_live_20261215.png"
    )
    assert frame is not None
    legacy = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    # A changed pixel outside the only probe ROI is not a replacement for
    # the distinct failure case where the ROI itself cannot be regenerated.
    legacy[0, 0] = 1
    outside = check.inspect_canvas(legacy, source="fixture", lobby_battle_candidate=True)
    assert not outside["exact_round_trip"]
    assert outside["lobby_battle_candidate"]["compatible_roi_exact_pixels"]
    legacy[500, 1940] = 1
    inside = check.inspect_canvas(legacy, source="fixture", lobby_battle_candidate=True)
    evidence = inside["lobby_battle_candidate"]
    assert evidence["compatible_roi"] is None
    assert not evidence["compatible_roi_exact_pixels"]
    assert evidence["compatibility_status"] == "incompatible_historical_padding"


@pytest.mark.parametrize("name", ["lobby_spectator_live_20261122", "quick_menu_over_lobby", "arena_mode"])
def test_lobby_battle_probe_does_not_invent_positive_in_other_scenes(name):
    from pathlib import Path

    import cv2

    from auto_game_unified.core.image_io import imread

    frame = imread(Path(__file__).parent / "fixtures/epic7_navigation" / f"{name}.png")
    assert frame is not None
    result = check.inspect_canvas(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), source="fixture",
                                  lobby_battle_candidate=True)
    evidence = result["lobby_battle_candidate"]
    assert evidence["legacy"] is None
    assert evidence["clipped"] is None
    assert evidence["compatible_roi"] is None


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
        return check.geometry.render_view(frame)

    monkeypatch.setattr(check, "_capture_once", capture)
    other = "pc" if backend == "emulator" else "emulator"
    with matching_backend(other):
        assert check.main(["--backend", backend, "--lobby-battle-navigation"]) == 0
        assert active_backend() == other
    assert captured == [backend]
    result = json.loads(capsys.readouterr().out)
    assert result["recognition_backend"] == backend
    plan = result["lobby_battle_navigation"]
    assert plan["reference_source"] == "original"
    assert plan["reference_page"] == plan["default_raw_page"] == "lobby"
    assert plan["verified_point_in_content"] == plan["default_raw_point_in_content"] == [1818, 486]
    assert plan["status"] == "same_fallback_and_point"


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("name", "expected_status"), [
    ("arena_mode", "incompatible_historical_padding"),
    ("quick_menu_over_lobby", "not_on_lobby"),
    ("lobby_spectator_live_20261122", "not_on_lobby"),
])
def test_actual_navigation_does_not_offer_battle_point_on_other_pages(backend, name, expected_status):
    frame = _navigation_frame(name)
    report = check.inspect_canvas(frame, source="fixture", fixture_backend=backend,
                                  lobby_battle_navigation=True)
    navigation = report["lobby_battle_navigation"]
    assert navigation["status"] == expected_status
    assert navigation["legacy"] == navigation["compatible_roi"]
    assert navigation["legacy"]["battle_point_in_content"] is None


def test_battle_like_region_on_wrong_page_is_not_enough_for_navigation():
    from auto_game_unified.games.epic7.lobby_text_evidence import _BATTLE_REGION

    # Deliberately hostile input: transplant only the evidence patch from an actual
    # lobby into an actual different page; the complete frame is a constructed negative.
    frame = _navigation_frame("arena_mode")
    lobby = _navigation_frame("lobby_bright_illustration_live_20261215")
    x, y, w, h = _BATTLE_REGION
    frame[y:y + h, x:x + w] = lobby[y:y + h, x:x + w]
    report = check.inspect_canvas(frame, source="fixture", lobby_battle_navigation=True)
    assert report["lobby_battle_candidate"]["compatibility_status"] == "same_candidate"
    navigation = report["lobby_battle_navigation"]
    assert navigation["status"] == "not_on_lobby"
    assert navigation["legacy"] == navigation["compatible_roi"]
    assert navigation["legacy"]["battle_point_in_content"] is None


def test_candidate_disappearance_does_not_pass_navigation_check(monkeypatch):
    from auto_game_unified.core import frame_geometry
    from auto_game_unified.games.epic7 import navigation

    frame = _navigation_frame("lobby_bright_illustration_live_20261215")
    w, h = frame_geometry.RENDER_SIZE
    y = frame_geometry.LEGACY_TOP
    evidence = check._lobby_battle_candidate(frame, frame[y:y + h, :w])
    monkeypatch.setattr(navigation, "locate_battle_on_content", lambda *_: (None, True))
    plan = check._lobby_battle_navigation(frame, evidence, "emulator")
    assert plan["legacy"]["battle_point_in_content"] == [1818, 486]
    assert plan["compatible_roi"]["battle_point_in_content"] is None
    assert plan["status"] == "navigation_disagrees"


def test_pc_event_badge_ordinary_path_is_not_counted_as_pilot_success():
    frame = _navigation_frame("lobby_battle_event_badge_pc_live_20261203")
    report = check.inspect_canvas(frame, source="fixture", fixture_backend="pc",
                                  lobby_battle_navigation=True)
    plan = report["lobby_battle_navigation"]
    assert plan["status"] == "standard_anchor_not_pilot"
    assert plan["legacy"] == plan["compatible_roi"]
    assert plan["legacy"]["battle_point_in_content"] == [1818, 486]

@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("mode", "destination", "expected_page"), [
    ("expedition", "expedition_battle_menu", "battle_menu"),
    ("tower", "expedition_season_menu_live_20260917", "season_menu"),
    ("labyrinth_stone", "battle_menu_third_tab_20261012", "battle_other_menu"),
])
def test_content_pilot_replays_actual_first_hop_and_compares_baseline(
    backend, mode, destination, expected_page,
):
    from pathlib import Path

    from auto_game_unified.core.frame_geometry import LEGACY_TOP, RENDER_SIZE, render_view, to_legacy_point, to_render_point
    from auto_game_unified.core.matcher import Match, matching_backend
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.lobby_text_evidence import locate_battle_in_render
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

    native_reads = []

    class RawBattleTrial(Epic7Navigator):
        def _observe_page(self, screen, *, content_render=None):
            # The shadow uses native source and destination reads through the
            # real transition. Archived pixels must be exactly reconstructible.
            raw = render_view(screen)
            assert not screen[:LEGACY_TOP].any() and not screen[:, RENDER_SIZE[0]:].any()
            return super()._observe_page(screen, content_render=raw)

        def _locate_lobby_text(self, screen, anchor):
            if anchor != step.anchor:
                return super()._locate_lobby_text(screen, anchor)
            render = render_view(screen)
            native_reads.append(render.shape)
            match = locate_battle_in_render(render, self.templates.lobby_battle)
            if match is None:
                return None
            point = to_legacy_point(match.center)
            return Match(point, match.score, match.scale) if point is not None else None

    def replay(pilot, navigator_type=Epic7Navigator):
        clicks = []
        frames = iter([lobby, lobby, lobby, arrival, arrival])

        def forbidden(*_):
            pytest.fail("unexpected recovery input in first-hop replay")

        runtime = Runtime(lambda: next(frames), clicks.append, back=forbidden, wake=forbidden,
                          swipe=forbidden, emit=lambda _: None)
        navigator = navigator_type(templates, runtime, sleep=lambda _: None, template_root=root,
                                   transition_frames=5, battle_content_pilot=pilot)
        # Do not supply a source frame: the real transition must establish stable lobby itself.
        result = navigator._transition(step.source, step.targets, step.anchor, step.label)
        assert result is arrival
        return clicks, navigator.observe(result).name

    with matching_backend(backend):
        baseline = replay(False)
        proposed = replay(True)
        native = replay(False, RawBattleTrial)
    assert native_reads and set(native_reads) == {(1080, 1920, 3)}
    assert baseline == proposed == native == ([(1818, 538)], expected_page)
    assert to_render_point(proposed[0][0]) == (1818, 486)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_content_pilot_wrong_page_cannot_enter_via_matching_battle_patch(backend):
    from pathlib import Path

    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.lobby_text_evidence import _BATTLE_REGION, locate_battle_on_content
    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    lobby = _navigation_frame("lobby_bright_illustration_live_20261215")
    wrong = _navigation_frame("arena_mode")
    x, y, width, height = _BATTLE_REGION
    wrong[y:y+height, x:x+width] = lobby[y:y+height, x:x+width]
    root = resolve_template_dir(Path(__file__).resolve().parents[1] / "games/epic7/templates", backend)
    templates = build_navigation_templates(root)

    def forbidden(*_):
        pytest.fail("wrong page must not send a game input")

    runtime = Runtime(lambda: wrong, forbidden, back=forbidden, wake=forbidden,
                      swipe=forbidden, emit=lambda _: None)
    navigator = Epic7Navigator(templates, runtime, sleep=lambda _: None, template_root=root,
                               transition_frames=2, battle_content_pilot=True)
    with matching_backend(backend):
        match, compatible = locate_battle_on_content(wrong, templates.lobby_battle)
        assert compatible and match is not None
        with pytest.raises(RuntimeError, match="导航开始前"):
            navigator._transition("lobby", ("battle_menu", "season_menu", "battle_other_menu"),
                                  "lobby_battle", "进入战斗菜单")



@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_default_navigator_uses_content_for_battle_only_and_keeps_unproven_legacy(
    backend, monkeypatch,
):
    from pathlib import Path

    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7 import navigation

    lobby = _navigation_frame("lobby_bright_illustration_live_20261215")
    historic = lobby.copy()
    historic[500, 1940] = (1, 0, 0)
    templates = navigation.build_navigation_templates(
        Path(__file__).resolve().parents[1] / "games/epic7/templates"
    )
    clicks = []
    runtime = Runtime(lambda: lobby, clicks.append)
    baseline = navigation.Epic7Navigator(templates, runtime, battle_content_pilot=False)
    candidate = navigation.Epic7Navigator(templates, runtime)
    candidate_frames = []
    legacy_anchors = []
    old_impl = navigation.locate_lobby_text_anchor
    content_impl = navigation.locate_battle_on_content

    def tracked_old(screen, anchor, *a, **kw):
        legacy_anchors.append(anchor)
        return old_impl(screen, anchor, *a, **kw)

    def tracked_content(screen, template):
        result = content_impl(screen, template)
        candidate_frames.append(result[1])
        return result

    with matching_backend(backend):
        old_battle = baseline._locate_lobby_text(lobby, "lobby_battle")
        old_historic = baseline._locate_lobby_text(historic, "lobby_battle")
        old_arena = baseline._locate_lobby_text(lobby, "lobby_arena")
        assert old_battle is not None and old_historic is not None and old_arena is not None
        monkeypatch.setattr(navigation, "locate_lobby_text_anchor", tracked_old)
        monkeypatch.setattr(navigation, "locate_battle_on_content", tracked_content)
        assert candidate._locate_lobby_text(lobby, "lobby_battle") == old_battle
        assert legacy_anchors == [] and candidate_frames == [True]
        assert candidate._locate_lobby_text(historic, "lobby_battle") == old_historic
        assert candidate._locate_lobby_text(lobby, "lobby_arena") == old_arena
        assert legacy_anchors == ["lobby_battle", "lobby_arena"]
        assert candidate_frames == [True, False]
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
        assert candidate == list_fingerprint(frame, (650, 140, 1270, 992))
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


def test_noncanonical_legacy_frames_preserve_old_list_crop():
    from auto_game_unified.games.epic7.evidence.shop_refresh import ShopRefreshObserver, list_fingerprint
    from auto_game_unified.games.epic7.labyrinth_stone import LabyrinthStoneStateMachine

    shop = _list_frame("epic7_shop_refresh", "shop_scroll_bottom_live_20260914_a")[:1060, :1900]
    maze = _list_frame("epic7_labyrinth_stone", "shop")[:1000, :1250]
    assert ShopRefreshObserver._fingerprint(shop) == list_fingerprint(shop, (650, 140, 1270, 992))
    with pytest.raises(ValueError):
        LabyrinthStoneStateMachine._shop_list_fingerprint(maze)

@pytest.mark.parametrize("truncate", [False, True])
def test_shop_fixed_content_windows_preserve_legacy_pixels_and_origins(truncate):
    from auto_game_unified.core.frame_geometry import crop_at_content_region
    from auto_game_unified.games.epic7.evidence.shop_refresh import (
        LIST_ROW_CONTENT_REGION,
        ShopRefreshObserver,
    )

    frame = _list_frame("epic7_shop_refresh", "refresh_source_20261106")
    if truncate:
        frame = frame[:1000, :1450]
    # Independent old-frame rectangles; not derived from the implementation.
    for region, width, height in (
        (LIST_ROW_CONTENT_REGION, 850, 940),
        (ShopRefreshObserver._ITEM_CONTENT_REGION, 380, 992),
    ):
        crop, origin = crop_at_content_region(frame, region)
        assert origin == (650, 140)
        np.testing.assert_array_equal(crop, frame[140:140 + height, 650:650 + width])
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

    def read(pilot):
        navigator = Epic7Navigator(templates, Runtime(lambda: lobby, lambda _: None),
                                   battle_content_pilot=pilot)
        with recognition_scope() as trace:
            note_frame(lobby)
            match = navigator._locate_lobby_text(lobby, "lobby_battle")
            assert match is not None
            results = [event for event in trace.events if event["name"] == "literal_text"]
        assert results and results[0]["frame"] == 1
        assert results[0]["region"] == (1650, 430, 332, 220)
        return match, results

    with matching_backend(backend):
        assert read(True) == read(False)


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_raw_lobby_battle_reader_reaches_same_target_from_real_pixels(backend, monkeypatch):
    from auto_game_unified.core import frame_geometry as geometry
    from auto_game_unified.games.epic7 import lobby_text_evidence as lobby

    frame = _navigation_frame("lobby_bright_illustration_live_20261215")
    rendered = geometry.render_view(frame).copy()
    padded = False
    embed = legacy_frame_archive.embed_render_frame
    read = lobby.locate_battle_in_render

    def read_without_legacy(content, template):
        assert content.shape == (1080, 1920, 3)
        assert not content.flags.writeable and not padded
        return read(content, template)

    def make_reference(content):
        nonlocal padded
        padded = True
        return embed(content)

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", make_reference)
    monkeypatch.setattr(lobby, "locate_battle_in_render", read_without_legacy)
    result = check.inspect_native_lobby_battle(rendered, backend=backend)
    assert not padded
    assert result["status"] == "same_fallback_and_point"
    assert result["reference_page"] == "lobby"
    previous, current = result["reference_candidate"], result["native_evidence"]
    assert current["point_in_content"] == previous["point_in_content"]
    assert current["scale"] == previous["scale"]
    assert current["score"] >= 0.82
    assert current["score"] == pytest.approx(previous["score"], abs=1e-6)
    assert result["verified_point_in_content"] == [1818, 486]


def test_native_evidence_under_wrong_page_never_yields_a_verified_point(monkeypatch):
    from auto_game_unified.core import frame_geometry as geometry
    from auto_game_unified.games.epic7 import lobby_text_evidence as lobby

    frame = _navigation_frame("quick_menu_over_lobby")
    # Negative control: force only the local evidence to hit; the actual
    # production page guard must still reject this quick menu frame.
    from auto_game_unified.core.matcher import Match

    monkeypatch.setattr(lobby, "locate_battle_in_render", lambda *_: Match((1818, 486), 0.9))
    result = check.inspect_native_lobby_battle(geometry.render_view(frame), backend="pc")
    assert result["reference_page"] == "quick_menu"
    assert result["native_evidence"]["point_in_content"] == [1818, 486]
    assert result["status"] == "not_on_lobby"
    assert result["verified_point_in_content"] is None


def test_native_fixture_option_declines_nonzero_archive(monkeypatch, canvas, tmp_path):
    from auto_game_unified.core.image_io import imwrite

    def forbidden(*_args, **_kwargs):
        pytest.fail("unsupported input must not capture or start navigation")

    monkeypatch.setattr(check, "_capture_once", forbidden)
    monkeypatch.setattr(check, "_read_only_navigator", forbidden)
    canvas[0, 0] = (1, 2, 3)
    path = tmp_path / "有补边颜色.png"
    assert imwrite(path, canvas[:, :, ::-1])
    assert check.main(["--fixture", str(path), "--native-lobby-battle"]) == 2



@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_native_probe_reads_device_once_without_calling_legacy_capture(backend, monkeypatch, capsys):
    import json
    from auto_game_unified.core.frame_geometry import render_view
    from auto_game_unified.core import pc_window, window

    source = render_view(_navigation_frame("lobby_bright_illustration_live_20261215")).copy()
    calls = []

    class ParkedRawGame:
        def capture_content(self):
            calls.append(backend)
            return source

        def capture(self):
            pytest.fail("live raw inspection must not call compatibility capture")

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


def test_native_live_probe_rejects_a_backend_returning_legacy_pixels(canvas, monkeypatch, capsys):
    monkeypatch.setattr(check, "_capture_once", lambda *_args, **_kwargs: canvas)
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
    from auto_game_unified.core.frame_geometry import render_view

    frame = _navigation_frame(fixture)
    report = check.inspect_native_lobby_battle(render_view(frame), backend=backend)
    assert report["reference_page"] == report["shadow_page"] == page
    assert report["page_matches_reference"]
    assert report["status"] == "not_on_lobby"
    assert report["verified_point_in_content"] is None


def test_raw_upper_layer_disagreement_cannot_confirm_battle_point(monkeypatch):
    from auto_game_unified.games.epic7 import navigation

    original = navigation.Epic7Navigator._locate

    def conflicting(self, screen, name, *args, **kwargs):
        if kwargs.get("content_render") is not None and name in {"exit_title", "exit_cancel"}:
            return navigation.Match((995, 600), 0.99, 1.0)
        return original(self, screen, name, *args, **kwargs)

    monkeypatch.setattr(navigation.Epic7Navigator, "_locate", conflicting)
    frame = _navigation_frame("lobby_bright_illustration_live_20261215")
    report = check.inspect_native_lobby_battle(frame, backend="pc")
    assert report["reference_page"] == "lobby"
    assert report["shadow_page"] == "exit_dialog"
    assert report["native_evidence"]["point_in_content"] == [1818, 486]
    assert report["status"] == "native_page_disagrees"
    assert report["verified_point_in_content"] is None


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("fixture", ["lobby_battle_event_badge_pc_live_20261203", "lobby_animated_updated"])
def test_native_lobby_page_preserves_standard_battle_anchor(backend, fixture):
    from auto_game_unified.core.frame_geometry import render_view

    frame = _navigation_frame(fixture)
    report = check.inspect_native_lobby_battle(render_view(frame), backend=backend)
    assert report["reference_page"] == report["shadow_page"] == "lobby"
    assert report["page_matches_reference"]
    assert report["status"] == "same_standard_anchor"
    previous, current = report["reference_candidate"], report["native_standard_evidence"]
    assert current["point_in_content"] == previous["point_in_content"]
    assert current["scale"] == previous["scale"]
    assert current["score"] >= 0.82
    assert current["score"] == pytest.approx(previous["score"], abs=1e-6)
    assert report["verified_point_in_content"] is None  # No new ability to dispatch input.


def test_native_page_reads_lobby_identity_not_only_the_battle_button(monkeypatch):
    from auto_game_unified.games.epic7 import navigation

    original = navigation.Epic7Navigator._locate

    def without_main_anchor(self, screen, name, *args, **kwargs):
        if kwargs.get("content_render") is not None and name in {"lobby_story", "lobby_story_tight_white"}:
            return None
        return original(self, screen, name, *args, **kwargs)

    monkeypatch.setattr(navigation.Epic7Navigator, "_locate", without_main_anchor)
    frame = _navigation_frame("lobby_bright_illustration_live_20261215")
    report = check.inspect_native_lobby_battle(frame, backend="pc")
    assert report["reference_page"] == "lobby"
    assert report["shadow_page"] != "lobby"
    assert report["native_evidence"]["point_in_content"] == [1818, 486]
    assert report["status"] == "native_page_disagrees"
    assert report["verified_point_in_content"] is None



@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("fixture", "page"), [
    ("expedition_battle_menu", "battle_menu"),
    ("battle_menu_season_tab_glow_live_20261210", "battle_menu"),
    ("expedition_season_menu_live_20260917", "season_menu"),
    ("battle_menu_third_tab_20261012", "battle_other_menu"),
    ("arena_mode", "arena_mode"),
])
def test_raw_battle_menu_and_arena_are_distinct_on_real_pixels(backend, fixture, page):
    from auto_game_unified.core.frame_geometry import render_view

    raw = render_view(_navigation_frame(fixture))
    report = check.inspect_native_lobby_battle(raw, backend=backend)
    assert report["reference_page"] == report["shadow_page"] == page
    assert report["page_matches_reference"]
    assert report["status"] == "not_on_lobby"
    assert report["verified_point_in_content"] is None


def test_raw_missing_selected_tab_is_disagreement_not_verified_arrival(monkeypatch):
    from auto_game_unified.games.epic7 import navigation

    original = navigation.Epic7Navigator._locate

    def hide_general_selection(self, screen, name, *args, **kwargs):
        if kwargs.get("content_render") is not None and name == "battle_general_active":
            return None
        return original(self, screen, name, *args, **kwargs)

    monkeypatch.setattr(navigation.Epic7Navigator, "_locate", hide_general_selection)
    archive = _navigation_frame("expedition_battle_menu")
    report = check.inspect_native_lobby_battle(archive, backend="pc")
    assert report["reference_page"] == "battle_menu"
    assert report["shadow_page"] != "battle_menu"
    assert report["status"] == "native_page_disagrees"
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
    from auto_game_unified.core.frame_geometry import render_view

    screenshot = _list_frame(group, fixture)
    report = check.inspect_native_lobby_battle(screenshot if screenshot.shape == (1080, 1920, 3) else render_view(screenshot), backend=backend)
    assert report["reference_page"] == report["shadow_page"] == page
    assert report["page_matches_reference"]
    assert report["status"] == "not_on_lobby"
    assert report["verified_point_in_content"] is None


@pytest.mark.parametrize(("group", "name", "old", "raw", "status"), [
    ("epic7_arena", "battle_auto_dead_one_live_20260814", "auto_controls", "auto_controls", "same_battle_observation"),
    ("epic7_tower", "battle_manual_auto_icon_dead_zone", None, "transition", "native_only"),
    ("epic7_story", "battle_manual_skill_variant_live_20260815", "manual_controls", "transition", "native_battle_disagrees"),
])
def test_raw_battle_probe_reports_exact_state_and_never_confers_input(group, name, old, raw, status):
    from auto_game_unified.core.frame_geometry import render_view

    archive = _list_frame(group, name)
    raw_report = check.inspect_native_battle_controls(archive if old is None else render_view(archive), backend="pc")
    assert raw_report["status"] == "native_only" and "legacy_controls" not in raw_report
    assert raw_report["native_controls"] == raw
    report = check.inspect_native_battle_controls(archive, backend="pc")
    assert report["status"] == status
    assert report.get("legacy_controls") == old
    assert report["native_controls"] == raw
    assert report["mode"] == "read_only"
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
    from auto_game_unified.core.frame_geometry import render_view

    report = check.inspect_native_lobby_battle(render_view(_list_frame(group, fixture)), backend=backend)
    assert report["reference_page"] == report["shadow_page"] == page
    assert report["page_matches_reference"]
    assert report["status"] == "not_on_lobby"
    assert report["verified_point_in_content"] is None
