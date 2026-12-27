import json
from pathlib import Path
from time import perf_counter

import pytest

from auto_game_unified.tests import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.content_target import observe_content_pair
from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
from auto_game_unified.tests.fixture_images import read_rgb_fixture
from auto_game_unified.tools.frame_geometry_pair import main


FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("obstruction", [False, True])
def test_cli_reads_only_one_same_target_pair_from_the_selected_backend(backend, obstruction, monkeypatch, capsys):
    from auto_game_unified.core import pc_window, window

    def original(group, name):
        return frame_geometry.render_view(read_rgb_fixture(FIXTURES / group / name, crop_to_reference=False))

    lobby = original("epic7_navigation", "lobby_bright_illustration_live_20261215.png")
    second = original("epic7_global", "web_network_error_live_20261007.png") if obstruction else lobby
    frames = iter((lobby, second))
    calls = []

    class OnlyRead:
        def capture_matching_content_pair(self):
            calls.append(backend)
            return observe_content_pair(lambda: (next(frames), "offline target", perf_counter()))

        def __getattr__(self, name):
            pytest.fail(f"CLI must not access device operation {name}")

    owner, name = (pc_window, "Epic7PcWindow") if backend == "pc" else (window, "Epic7Window")
    monkeypatch.setattr(owner, name, OnlyRead)
    assert main(["--backend", backend]) == (2 if obstruction else 0)
    report = json.loads(capsys.readouterr().out)
    assert calls == [backend]
    assert report["mode"] == "read_only" and report["dispatch"] == "forbidden"
    assert report["capture_pair"] == "same_target"
    assert not report["retirement_ready"]
    if obstruction:
        assert report["foreground"][1]["name"] == "web_network_error"
        assert "comparison_point" not in report
    else:
        assert report["comparison_point"] == [1818, 486]
        assert not report["foreground_fully_verified"]


def test_cli_does_not_claim_same_target_if_the_backend_rejects_the_pair(monkeypatch, capsys):
    from auto_game_unified.core import window

    class ChangedTarget:
        def capture_matching_content_pair(self):
            raise SceneEvidenceUnconfirmed("different mocked device")

    monkeypatch.setattr(window, "Epic7Window", ChangedTarget)
    assert main(["--backend", "emulator"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report == {"mode": "read_only", "dispatch": "forbidden", "backend": "emulator",
                      "error": "SceneEvidenceUnconfirmed"}


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("second_path", "expected_result", "pages"), [
    ("epic7_navigation/battle_menu_season_tab_glow_live_20261210.png", 0, ["battle_menu", "battle_menu"]),
    ("epic7_navigation/expedition_season_menu.png", 2, ["battle_menu", "season_menu"]),
    ("epic7_navigation/quick_menu_over_lobby.png", 2, None),
    ("epic7_navigation/exit_dialog_updated.png", 2, None),
    ("epic7_global/web_network_error_live_20261007.png", 2, None),
])
def test_cli_reads_battle_menu_anchors_without_full_padding(
    backend, second_path, expected_result, pages, monkeypatch, capsys,
):
    from auto_game_unified.tools import frame_geometry_pair

    def original(name):
        return frame_geometry.render_view(read_rgb_fixture(FIXTURES / name, crop_to_reference=False))

    first = original("epic7_navigation/expedition_battle_menu.png")
    next_frames = iter((first, original(second_path)))
    calls = []

    def capture_pair(selected):
        calls.append(selected)
        return observe_content_pair(lambda: (next(next_frames), "offline one target", perf_counter()))

    def forbidden(_pixels):
        pytest.fail("battle-menu evidence must not allocate the legacy canvas")

    monkeypatch.setattr(frame_geometry_pair, "_capture_pair", capture_pair)
    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbidden)
    assert main(["--backend", backend, "--expected-battle-page", "battle_menu"]) == expected_result
    report = json.loads(capsys.readouterr().out)
    assert calls == [backend]
    assert report["dispatch"] == "forbidden" and not report["retirement_ready"]
    assert not report["foreground_fully_verified"]
    assert "comparison_point" not in report
    assert report.get("observed_pages") == pages
    if pages is None:
        assert report["status"] == "foreground_blocks_comparison"


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("overlay", "name"), [
    ("quick_menu_over_lobby.png", "quick_menu"),
    ("exit_dialog.png", "exit_dialog"),
    ("exit_dialog_updated.png", "exit_dialog"),
])
def test_lobby_pair_blocks_navigation_overlays_before_legacy_compare(backend, overlay, name, monkeypatch, capsys):
    from auto_game_unified.tools import frame_geometry_pair

    frames = iter([
        frame_geometry.render_view(read_rgb_fixture(FIXTURES / "epic7_navigation" / fixture, crop_to_reference=False))
        for fixture in ("lobby_bright_illustration_live_20261215.png", overlay)
    ])
    monkeypatch.setattr(frame_geometry_pair, "_capture_pair", lambda _backend: observe_content_pair(
        lambda: (next(frames), "offline target", perf_counter()),
    ))

    def forbidden(*_args, **_kwargs):
        pytest.fail("a real navigation blocker must stop comparison before embedding")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbidden)
    assert main(["--backend", backend]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "foreground_blocks_comparison"
    assert report["foreground"][1]["name"] == name
    assert report["dispatch"] == "forbidden"
    assert "comparison_point" not in report and "observed_pages" not in report


def test_pc_lobby_pair_rejects_archived_tutorial_overlay_with_visible_lobby(monkeypatch, capsys):
    from auto_game_unified.tools import frame_geometry_pair

    sources = (
        ("epic7_navigation", "lobby_bright_illustration_live_20261215.png"),
        ("epic7_global", "tutorial_skip_pc_live_20261106.png"),
    )
    frames = iter([
        frame_geometry.render_view(read_rgb_fixture(FIXTURES / group / name, crop_to_reference=False))
        for group, name in sources
    ])
    monkeypatch.setattr(frame_geometry_pair, "_capture_pair", lambda _backend: observe_content_pair(
        lambda: (next(frames), "offline PC", perf_counter()),
    ))

    def forbidden(*_args, **_kwargs):
        pytest.fail("known foreground must block before comparing the underlying lobby")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbidden)
    assert main(["--backend", "pc"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "foreground_blocks_comparison"
    assert report["foreground"][1]["name"] == "tutorial_skip"
    assert report["dispatch"] == "forbidden"
    assert "comparison_point" not in report


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("mixed_evidence", [False, True])
def test_cli_distinguishes_standard_lobby_anchors_from_text_fallback(
    backend, mixed_evidence, monkeypatch, capsys,
):
    from auto_game_unified.tools import frame_geometry_pair

    names = (
        "lobby_battle_event_badge_pc_live_20261203.png",
        "lobby_bright_illustration_live_20261215.png" if mixed_evidence else "lobby_animated_updated.png",
    )
    frames = iter([
        frame_geometry.render_view(read_rgb_fixture(
            FIXTURES / "epic7_navigation" / name, crop_to_reference=False,
        ))
        for name in names
    ])
    monkeypatch.setattr(frame_geometry_pair, "_capture_pair", lambda _backend: observe_content_pair(
        lambda: (next(frames), "offline same target", perf_counter()),
    ))
    assert main(["--backend", backend]) == (2 if mixed_evidence else 0)
    report = json.loads(capsys.readouterr().out)
    assert report["dispatch"] == "forbidden" and not report["retirement_ready"]
    if mixed_evidence:
        assert report["status"] == "same_lobby_anchor_not_confirmed_on_both"
        assert "comparison_point" not in report
    else:
        assert report["status"] == "same_standard_lobby_point_for_comparison"
        assert frame_geometry.is_content_point(tuple(report["comparison_point"]))
        assert not report["foreground_fully_verified"]


def test_standard_lobby_pair_refuses_point_motion_even_when_both_pages_match(monkeypatch, capsys):
    import numpy as np

    from auto_game_unified.tools import frame_geometry_pair

    legacy = read_rgb_fixture(
        FIXTURES / "epic7_navigation" / "lobby_battle_event_badge_pc_live_20261203.png",
        crop_to_reference=False,
    )
    original = frame_geometry.render_view(legacy)
    shifted = np.zeros_like(original)
    shifted[:, 7:] = original[:, :-7]  # Constructed displacement, not a second live capture.
    frames = iter((original, shifted))
    monkeypatch.setattr(frame_geometry_pair, "_capture_pair", lambda _backend: observe_content_pair(
        lambda: (next(frames), "offline same target", perf_counter()),
    ))
    assert main(["--backend", "pc"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["observed_pages"] == ["lobby", "lobby"]
    assert report["status"] == "point_changed_between_captures"
    assert "comparison_point" not in report


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("hide_close", [False, True])
def test_season_commission_archive_blocks_even_when_close_is_unreadable(
    backend, hide_close, monkeypatch, capsys,
):
    from auto_game_unified.core.matcher import matching_backend
    from auto_game_unified.games.epic7 import global_popups
    from auto_game_unified.tools import frame_geometry_pair

    def archived(name):
        return read_rgb_fixture(FIXTURES / "epic7_navigation" / name, crop_to_reference=False)

    clean = frame_geometry.render_view(archived("expedition_season_menu.png"))
    notice = archived("season_commission_notice_pc_live_20261203.png")
    raw = frame_geometry.render_view(notice).copy()

    def forbidden(*_args, **_kwargs):
        pytest.fail("season notice observation must not create the legacy canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbidden)
    with matching_backend(backend):
        original_match = global_popups.find_season_commission_close(notice)
        assert original_match is not None
        assert global_popups.find_season_commission_close(raw, content_render=raw) == original_match
    if hide_close:
        raw[870 - 52:970 - 52, 810:1110] = 0  # Constructed close-label failure, not a recorded frame.
    frames = iter((clean, raw))
    monkeypatch.setattr(frame_geometry_pair, "_capture_pair", lambda _backend: observe_content_pair(
        lambda: (next(frames), "offline season target", perf_counter()),
    ))
    assert main(["--backend", backend, "--expected-battle-page", "season_menu"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "foreground_blocks_comparison"
    assert report["foreground"][0]["status"] == "not_covered"
    assert report["foreground"][1]["name"] == "season_commission"
    assert report["foreground"][1]["status"] == ("unsafe" if hide_close else "confirmed")
    assert report["dispatch"] == "forbidden"
    assert "observed_pages" not in report


def test_untyped_archive_close_still_blocks_expected_page(monkeypatch, capsys):
    from auto_game_unified.tools import frame_geometry_pair

    def original(path):
        return frame_geometry.render_view(read_rgb_fixture(FIXTURES / path, crop_to_reference=False))

    frames = iter((
        original("epic7_navigation/expedition_season_menu.png"),
        original("epic7_global/unregistered_click_close_live_20261122.png"),
    ))
    monkeypatch.setattr(frame_geometry_pair, "_capture_pair", lambda _backend: observe_content_pair(
        lambda: (next(frames), "offline popup target", perf_counter()),
    ))
    assert main(["--backend", "pc", "--expected-battle-page", "season_menu"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "foreground_blocks_comparison"
    assert report["foreground"][1] == {
        "status": "unsafe", "name": "unknown_popup", "reason": "untyped-close-label",
    }
    assert report["dispatch"] == "forbidden"
    assert "observed_pages" not in report


@pytest.mark.parametrize(("backend", "archive", "overlay"), [
    ("pc", "epic7_global/account_rank_up_pc_live_20261102.png", "account_rank_up"),
    ("emulator", "epic7_global/account_level_up_emulator_live_20261122.png", "account_level_up"),
])
def test_account_overlay_archive_blocks_before_comparing_underlying_lobby(backend, archive, overlay, monkeypatch, capsys):
    from auto_game_unified.tools import frame_geometry_pair

    names = (
        "epic7_navigation/lobby_bright_illustration_live_20261215.png",
        archive,
    )
    frames = iter([
        frame_geometry.render_view(read_rgb_fixture(FIXTURES / name, crop_to_reference=False))
        for name in names
    ])
    monkeypatch.setattr(frame_geometry_pair, "_capture_pair", lambda _backend: observe_content_pair(
        lambda: (next(frames), "offline target", perf_counter()),
    ))

    def forbidden(*_args, **_kwargs):
        pytest.fail("the known account overlay must block before legacy lobby comparison")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbidden)
    assert main(["--backend", backend]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "foreground_blocks_comparison"
    assert report["foreground"][1]["name"] == overlay
    assert report["dispatch"] == "forbidden"
    assert "comparison_point" not in report


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("expected", "first", "second", "code"), [
    ("tower_home", "epic7_tower/home.png", "epic7_tower/home_2.png", 0),
    ("expedition_home", "epic7_expedition/home.png", "epic7_expedition/home_changed_badge.png", 0),
    ("tower_home", "epic7_tower/home.png", "epic7_expedition/home.png", 2),
    ("expedition_home", "epic7_expedition/home.png", "epic7_global/web_network_error_live_20261007.png", 2),
])
def test_route_home_pair_uses_only_original_landing_evidence(backend, expected, first, second, code, monkeypatch, capsys):
    from auto_game_unified.tools import frame_geometry_pair

    def raw_view(name):
        frame = read_rgb_fixture(FIXTURES / name, crop_to_reference=False)
        if frame.shape[:2] == (frame_geometry.RENDER_SIZE[1], frame_geometry.RENDER_SIZE[0]):
            return frame
        return frame_geometry.render_view(frame)

    frames = iter([raw_view(name) for name in (first, second)])
    monkeypatch.setattr(frame_geometry_pair, "_capture_pair", lambda _backend: observe_content_pair(
        lambda: (next(frames), "offline target", perf_counter()),
    ))

    def forbidden(*_args, **_kwargs):
        pytest.fail("the route landing diagnostic must not embed an old canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbidden)
    assert main(["--backend", backend, "--expected-route-home", expected]) == code
    report = json.loads(capsys.readouterr().out)
    assert report["dispatch"] == "forbidden"
    assert report["foreground_fully_verified"] is False
    assert "comparison_point" not in report
    if code == 0:
        assert report["observed_pages"] == [expected, expected]
    elif second.endswith("web_network_error_live_20261007.png"):
        assert report["status"] == "foreground_blocks_comparison"
        assert report["foreground"][1]["name"] == "web_network_error"
        assert "observed_pages" not in report
    else:
        assert report["observed_pages"] == [expected, "unknown"]
