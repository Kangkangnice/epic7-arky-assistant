"""The production popup dispatch reads bounded controls without a full canvas."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.recognition_trace import recognition_scope
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7 import global_popups
from auto_game_unified.games.epic7.global_popups_pc import install_pc_only_popups
from auto_game_unified.games.epic7.template_paths import TemplateDir

ROOT = Path(__file__).resolve().parents[1]
GLOBAL = ROOT / "games" / "epic7" / "templates" / "global"
NAVIGATION = GLOBAL.parent / "navigation"
FIXTURES = ROOT / "tests" / "fixtures" / "epic7_global"


def _screen(name: str) -> np.ndarray:
    return np.asarray(Image.open(FIXTURES / name).convert("RGB"))


def _guard(backend: str) -> global_popups.Epic7GlobalPopupGuard:
    assets = TemplateDir(GLOBAL, backend)
    guard = global_popups.Epic7GlobalPopupGuard(
        global_popups.load_network_reconnect_templates(assets),
        intimacy_templates=global_popups.load_intimacy_level_up_templates(assets),
        tutorial_skip_templates=global_popups.load_tutorial_skip_templates(assets),
        account_rank_up_templates=global_popups.load_account_rank_up_templates(assets),
        worldboss_support_reward_templates=global_popups.load_worldboss_support_reward_templates(
            TemplateDir(NAVIGATION, backend),
        ),
        equipment_bag_full_templates=global_popups.load_equipment_bag_full_templates(assets),
        battle_start_confirm_templates=global_popups.load_battle_start_confirm_templates(assets),
    )
    return install_pc_only_popups(guard, assets)


@pytest.mark.parametrize(
    ("backend", "fixture", "expected"),
    [
        ("pc", "tutorial_skip_pc_live_20261106.png", "tutorial_skip"),
        ("emulator", "tutorial_skip_emulator_live_20261122.png", "tutorial_skip"),
        ("pc", "relationship_unlock_pc_live_20261107.png", "relationship_unlock"),
        ("emulator", "relationship_unlock_emulator_live_20261122.png", "relationship_unlock"),
        ("pc", "account_rank_up_pc_live_20261102.png", "account_rank_up"),
        ("pc", "network_reconnect_pc_live_20261101.png", "network"),
        ("emulator", "equipment_bag_full_emulator_live_20261118.png", "equipment_bag_full"),
        ("emulator", "equipment_bag_full_dismissed_emulator_live_20261118.png", None),
    ],
)
def test_actual_dispatch_matches_archived_full_frame(
    backend: str, fixture: str, expected: str | None, monkeypatch: pytest.MonkeyPatch,
) -> None:
    legacy = _screen(fixture)
    raw = frame_geometry.render_view(legacy)
    assert not legacy[:frame_geometry.LEGACY_TOP].any()
    assert not legacy[:, frame_geometry.RENDER_SIZE[0]:].any()
    guard = _guard(backend)
    baseline = guard._find_popup(legacy)
    assert baseline[1] == expected

    def no_full_frame(_):
        pytest.fail("bounded dispatch must not materialize the legacy canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", no_full_frame)
    assert guard._find_popup(raw, content_render=raw) == baseline
    assert guard._find_popup(legacy, content_render=raw) == baseline


def test_bound_dispatch_does_not_inherit_battle_start_permission() -> None:
    legacy = _screen("battle_start_confirm_emulator_live_20261129.png")
    raw = frame_geometry.render_view(legacy)
    guard = _guard("emulator")
    assert guard._find_popup(raw, content_render=raw, allow_battle_start=True)[1] == "battle_start_confirm"
    assert guard._find_popup(raw, content_render=raw, allow_battle_start=False)[1] is None


def test_full_search_without_legacy_input_stops_instead_of_silently_cropping() -> None:
    legacy = _screen("equipment_bag_full_dismissed_emulator_live_20261118.png")
    raw = frame_geometry.render_view(legacy)
    guard = _guard("emulator")
    with pytest.raises(ValueError, match="generic close requires legacy"):
        guard._find_popup(raw, content_render=raw, allow_unknown_popup=True)
    assert (
        guard._find_popup(legacy, content_render=raw, allow_unknown_popup=True)
        == guard._find_popup(legacy, allow_unknown_popup=True)
    )
    assert guard.templates.message is not None
    guard.templates = replace(guard.templates, retry_button=guard.templates.message)
    with pytest.raises(ValueError, match="custom network retry requires legacy"):
        guard._find_popup(raw, content_render=raw)
    assert guard._find_popup(legacy, content_render=raw) == guard._find_popup(legacy)


def test_runtime_guard_binds_each_retry_to_its_own_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    first = _screen("tutorial_skip_pc_live_20261106.png")
    second = first.copy()
    cleared = _screen("equipment_bag_full_dismissed_emulator_live_20261118.png")
    assert not first[:frame_geometry.LEGACY_TOP].any()
    assert not first[:, frame_geometry.RENDER_SIZE[0]:].any()
    inputs = iter((first, second, cleared))
    clicks: list[tuple[int, int]] = []
    guard = _guard("pc")
    guard.sleep = lambda _: None
    runtime = Runtime(lambda: next(inputs), clicks.append, emit=lambda _: None)
    runtime.set_capture_guard(guard)
    observed = []
    dispatch = guard._find_popup

    def check_source(screen, **kwargs):
        raw = kwargs["content_render"]
        if screen is first or screen is second:
            assert raw is not None and np.shares_memory(screen, raw)
        observed.append(screen)
        return dispatch(screen, **kwargs)

    monkeypatch.setattr(guard, "_find_popup", check_source)
    with matching_backend("pc"), recognition_scope() as trace:
        assert runtime.capture() is cleared
    assert len(observed) == 3
    assert observed[0] is first and observed[1] is second
    assert clicks == [(1873, 104)]
    assert {event["frame"] for event in trace.events if event["center"] == (1873, 104)} == {1, 2}


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_original_guard_is_runtime_entrypoint_and_uses_its_own_recaptures(backend, monkeypatch):
    first = frame_geometry.render_view(_screen("tutorial_skip_pc_live_20261106.png")).copy()
    second = first.copy()
    cleared = frame_geometry.render_view(
        _screen("equipment_bag_full_dismissed_emulator_live_20261118.png"),
    ).copy()
    captures = iter((first, second, cleared))
    points = []
    runtime = Runtime(lambda: next(captures), points.append, emit=lambda _: None)
    guard = _guard(backend)
    guard.sleep = lambda _: None
    runtime.set_capture_guard(guard.handle_original)

    def forbidden(*_args, **_kwargs):
        pytest.fail("original-frame popup guard must not generate a full canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbidden)
    with matching_backend(backend), recognition_scope() as trace:
        assert runtime.capture() is cleared
    assert points == [(1873, 104)]
    hits = [e for e in trace.events if e["center"] == (1873, 52)]
    assert {e["frame"] for e in hits} == {1, 2}
    assert all(e["coordinate_space"] == "game_content_px" for e in hits)


@pytest.mark.parametrize("failure", ["legacy_recap", "unknown", "custom"])
def test_original_guard_rejects_unsupported_capture_or_roi_without_input(failure):
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed

    legacy = _screen("tutorial_skip_pc_live_20261106.png")
    original = frame_geometry.render_view(legacy)
    captured = iter((original, legacy))
    points = []
    runtime = Runtime(lambda: next(captured), points.append, emit=lambda _: None)
    guard = _guard("pc")
    guard.sleep = lambda _: None
    runtime.set_capture_guard(guard.handle_original)
    if failure == "unknown":
        runtime.note_unknown_popup_allowed(True)
    if failure == "custom":
        guard.templates = replace(guard.templates, retry_button=guard.templates.message)
    with matching_backend("pc"), pytest.raises(SceneEvidenceUnconfirmed):
        runtime.capture()
    assert points == []


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_configured_bounded_guard_parity_on_global_archive(backend, monkeypatch):
    from auto_game_unified.games.epic7.modes import get_mode
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.main import build_route_popup_guard

    def forbid_embed(*_args, **_kwargs):
        pytest.fail("bounded popup decisions must not allocate a complete canvas")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_embed)
    templates = resolve_template_dir(GLOBAL.parent, backend)
    guard = build_route_popup_guard(get_mode("sanctuary"), {}, templates, allow_battle_start_confirm=True)
    checked = 0
    with matching_backend(backend):
        for path in sorted(FIXTURES.glob("*.png")):
            legacy = _screen(path.name)
            view = frame_geometry.canonical_render_view(legacy)
            if view is None:
                continue
            raw = view.copy()
            try:
                expected = guard._find_popup(legacy, allow_battle_start=False)
            except global_popups.SharedNoticeCloseUnconfirmed:
                with pytest.raises(global_popups.SharedNoticeCloseUnconfirmed):
                    guard._find_popup(raw, content_render=raw, allow_battle_start=False)
            else:
                actual = guard._find_popup(raw, content_render=raw, allow_battle_start=False)
                assert actual == expected, path.name
            checked += 1
    assert checked >= 30
