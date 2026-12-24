"""Actual popup classifier replay without any action or Runtime."""
from dataclasses import replace
from pathlib import Path
from time import perf_counter

import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.content_target import observe_content_pair
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.games.epic7 import global_popups as popups
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tests.fixture_images import read_rgb_fixture
from auto_game_unified.tools.frame_geometry_check import inspect_native_lobby_pair

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_global"
TEMPLATES = ROOT / "games" / "epic7" / "templates"


def _guard(profile):
    root = resolve_template_dir(TEMPLATES, profile)
    g, n = root / "global", root / "navigation"
    # The date and login captures are PC disclosures; exercise their real
    # shared literal evidence on both matcher profiles without pretending
    # their inactive simulator template slots can classify these notices.
    pc = resolve_template_dir(TEMPLATES, "pc") / "global"
    return popups.Epic7GlobalPopupGuard(
        popups.load_network_reconnect_templates(g),
        equipment_bag_full_templates=popups.load_equipment_bag_full_templates(g),
        web_network_error_templates=popups.load_web_network_error_templates(n),
        worldboss_support_reward_templates=popups.load_worldboss_support_reward_templates(n),
        date_change_templates=popups.load_date_change_templates(pc),
        login_reward_templates=popups.load_login_reward_templates(pc),
        arena_rank_reward_templates=popups.load_arena_rank_reward_templates(n),
    )


def _screen(name):
    return read_rgb_fixture(FIXTURES / name, crop_to_reference=False)


@pytest.mark.parametrize("profile", ["pc", "emulator"])
@pytest.mark.parametrize(("name", "page"), [
    ("network_reconnect.png", "network"),
    ("network_reconnect_pc_live_20261101.png", "network"),
    ("equipment_bag_full_emulator_live_20261118.png", "equipment_bag_full"),
    ("web_network_error_live_20261007.png", "web_network_error"),
    ("date_change_pc_live_20261103.png", "date_change"),
    ("login_reward_pc_live_20261103.png", "login_reward"),
    ("arena_rank_reward_pc_live_20261106.png", "arena_rank_reward"),
    ("equipment_bag_full_dismissed_emulator_live_20261118.png", None),
    ("unregistered_click_close_with_arrow_second_live_20261122.png", "unknown_popup"),
])
def test_original_foreground_only_reports_confirmed_evidence(profile, name, page, monkeypatch):
    screen = _screen(name)
    render = frame_geometry.render_view(screen).copy()
    guard = _guard(profile)

    def forbid_canvas(*_args):
        pytest.fail("cannot reconstruct a canvas inside the read-only detector")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_canvas)
    with matching_backend(profile):
        original = guard.inspect_original(render)
        match, observed, _, _, _ = guard._find_popup(
            screen, allow_battle_start=False,
        )
        if page == "unknown_popup":
            assert observed is None and match is None
            assert original == popups.OriginalPopupEvidence("unsafe", "unknown_popup", "untyped-close-label")
            assert not hasattr(original, "action") and not hasattr(original, "center")
            return
        assert original.name == observed
        if page is None:
            assert original.status == "not_covered" and match is None
        elif observed is not None:
            assert original.status == "confirmed" and observed == page and match is not None
        else:
            # Legacy detector profile may not recognize the other backend's capture.
            assert page == "arena_rank_reward" and profile == "emulator"
            assert original.status == "not_covered"
        assert not hasattr(original, "action") and not hasattr(original, "center")


def test_original_foreground_guard_does_not_clear_when_legacy_unknown_can_match():
    screen = _screen("unregistered_click_close_with_arrow_second_live_20261122.png")
    guard = _guard("emulator")
    # Even though the full legacy guard can interpret the generic gray label
    # when explicitly permitted, it is never a pass or action in the read-only gate.
    with matching_backend("emulator"):
        assert guard._find_popup(screen)[1] is None
        assert guard.find_unknown_close(screen, original_pixels=False) is not None
        assert guard.inspect_original(frame_geometry.render_view(screen)) == popups.OriginalPopupEvidence(
            "unsafe", "unknown_popup", "untyped-close-label",
        )


def test_original_foreground_guard_unsafe_title_and_uncovered_modes():
    screen = _screen("date_change_pc_live_20261103.png")
    x, y, w, h = popups._DATE_CHANGE_CLOSE_REGION
    screen[y:y + h, x:x + w] = 0
    raw = frame_geometry.render_view(screen).copy()
    guard = _guard("pc")
    with matching_backend("pc"):
        assert guard.inspect_original(raw) == popups.OriginalPopupEvidence(
            "unsafe", "date_change", "close-not-confirmed",
        )
    assert guard.inspect_original(screen).reason == "invalid-original-frame"
    guard.templates = replace(guard.templates, retry_button=guard.templates.message)
    assert guard.inspect_original(raw) == popups.OriginalPopupEvidence(
        "not_covered", "network", "whole-frame-retry-template",
    )


@pytest.mark.parametrize("second_is_popup", [False, True])
def test_same_target_still_requires_two_page_reads_and_foreground_priority(second_is_popup):
    lobby = read_rgb_fixture(
        FIXTURES.parent / "epic7_navigation" / "lobby_bright_illustration_live_20261215.png",
        crop_to_reference=False,
    )
    second = _screen("web_network_error_live_20261007.png") if second_is_popup else lobby
    frames = iter((lobby, second))
    pair = observe_content_pair(lambda: (
        frame_geometry.render_view(next(frames)), "test-only: same PC window", perf_counter(),
    ))
    report = inspect_native_lobby_pair(pair, backend="pc", foreground_guard=_guard("pc"))
    assert report["dispatch"] == "forbidden" and not report["retirement_ready"]
    if second_is_popup:
        assert report["status"] == "foreground_blocks_comparison"
        assert report["foreground"][1]["name"] == "web_network_error"
        assert "comparison_point" not in report
    else:
        assert report["observed_pages"] == ["lobby", "lobby"]
        assert report["status"] == "same_lobby_point_for_comparison"
        assert report["comparison_point"] == [1818, 486]
        assert not report["foreground_fully_verified"]
