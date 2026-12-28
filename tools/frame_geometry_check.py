"""Inspect one original RGB game frame without dispatching input.

Developer-only. No Runner, game input, image output, or network reporting.
The live backend uses existing capture and validation; PC capture may restore
a minimized window and emulator discovery may connect ADB.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry as geometry
from auto_game_unified.core.image_io import imread
from auto_game_unified.core.matcher import matching_backend

if TYPE_CHECKING:
    from auto_game_unified.core.content_target import ContentObservationPair
    from auto_game_unified.games.epic7.global_popups import Epic7GlobalPopupGuard


def _capture_once(backend: str) -> np.ndarray:
    if backend == "pc":
        from auto_game_unified.core.pc_window import Epic7PcWindow

        window = Epic7PcWindow()
    elif backend == "emulator":
        from auto_game_unified.core.window import Epic7Window

        window = Epic7Window()
    else:
        raise ValueError("Unknown capture backend")
    frame = window.capture_content()
    geometry.require_render_frame(frame)
    return frame


def _read_text(screen, region, literal, reference_size):
    from auto_game_unified.games.epic7.shared_text import find_exact_text

    return find_exact_text(screen, region, literal, reference_size)


def _readonly_original(frame: np.ndarray) -> np.ndarray:
    geometry.require_render_frame(frame)
    view = frame.view()
    view.setflags(write=False)
    return view


def _lobby_text(frame: np.ndarray) -> dict:
    from auto_game_unified.games.epic7.lobby_text_evidence import battle_content_region

    region = battle_content_region()
    match = _read_text(frame, region, "战斗", geometry.RENDER_SIZE)
    return {
        "region": list(region),
        "match": (
            {"point_in_content": list(match.center), "score": match.score}
            if match is not None else None
        ),
        "status": "literal_confirmed" if match is not None else "no_literal_confirmed",
    }


def _read_only_navigator(backend: str):
    """Use production navigation without a capture or an input channel."""
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    def forbidden(*_args):
        raise RuntimeError("navigation inspection must not capture or issue input")

    root = Path(__file__).resolve().parents[1] / "games/epic7/templates"
    templates = resolve_template_dir(root, backend)
    loaded = build_navigation_templates(templates)
    runtime = Runtime(forbidden, forbidden, swipe=forbidden, wake=forbidden,
                      back=forbidden, emit=lambda _: None)
    return Epic7Navigator(loaded, runtime, template_root=templates)


def inspect_native_battle_controls(frame: np.ndarray, *, backend: str) -> dict:
    """Read original control state and battle structure without allowing input."""
    from auto_game_unified.games.epic7 import battle_controls as controls

    report = {"mode": "read_only", "input_domain": "content_fixture",
              "recognition_backend": backend, "dispatch": "forbidden"}
    try:
        render = _readonly_original(frame)
    except ValueError:
        return {**report, "status": "invalid_original_frame"}
    with matching_backend(backend):
        state = controls.observe_battle_controls(render).value
        visible = controls.battle_scene_visible(render)
    return {**report, "status": "original_observation", "observations": 1,
            "native_controls": state, "native_battle_visible": visible}


def inspect_native_tower_battle(frame: np.ndarray, *, backend: str) -> dict:
    """Inspect production evidence in an already-committed battle without input."""
    from auto_game_unified.core.recovery import RecoveryGate
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7 import tower
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.games.epic7.unknown_screen import LobbySpectatorWake, UnknownScreenWake

    report = {
        "mode": "read_only", "input_domain": "content_fixture", "recognition_backend": backend,
        "assumed_phase": "tower_battle_already_committed", "retirement_ready": False,
        "remaining_evidence": ["same_run_adjacent_frames_and_freshness", "pc_and_adb_live_acceptance"],
    }
    try:
        frame = _readonly_original(frame)
    except ValueError:
        return {**report, "status": "invalid_original_frame"}
    root = Path(__file__).resolve().parents[1] / "games/epic7/templates/tower"
    machine = tower.TowerStateMachine(
        resolve_template_dir(root, backend), initial_state=tower.TowerState.BATTLE,
    )

    def forbidden(*_args):
        raise AssertionError("tower replay must not capture or dispatch input")

    gate = RecoveryGate()
    gate.lock(mode="tower", cycle=1)
    runtime = Runtime(forbidden, forbidden, swipe=forbidden, wake=forbidden,
                      back=forbidden, emit=lambda _: None)
    with matching_backend(backend):
        observation = machine.observe_battle(frame, None)
        unknown = UnknownScreenWake(runtime, recovery_gate=gate).handle(frame, context="战斗中")
        spectator = LobbySpectatorWake(runtime, recovery_gate=gate).handle(frame, context="等大厅")
    native = {
        "evidence": observation.auto_evidence, "terminal": observation.result_visible,
        "frame_valid": observation.frame_valid, "battle_visible": observation.battle_visible,
        "auto_state": observation.auto_state.value, "auto_point_content": observation.auto_point,
        "allowed_action": observation.allowed_action,
    }
    return {
        **report, "status": "original_observation", "observations": 1,
        "has_adjacent_capture": False, "native": native,
        "recovery": {"unknown_while_battle_locked": unknown.value,
                     "spectator_while_battle_locked": spectator.value, "dispatch": "forbidden"},
    }


def inspect_native_lobby_battle(frame: np.ndarray, *, backend: str) -> dict:
    """Cross-check the complete page and independently read a local Battle anchor."""
    from auto_game_unified.games.epic7.lobby_text_evidence import locate_lobby_battle

    report = {"mode": "read_only", "recognition_backend": backend,
              "input_domain": "content_fixture", "dispatch": "forbidden"}
    try:
        render = _readonly_original(frame)
    except ValueError:
        return {**report, "status": "invalid_original_frame",
                "verified_point_in_content": None}
    with matching_backend(backend):
        navigator = _read_only_navigator(backend)
        page = navigator.observe(render)
        native = locate_lobby_battle(render, navigator.templates.lobby_battle)
        standard = production = score = None
        if page.name == "lobby":
            score = navigator.observe_lobby_anchors_content(render)
            standard = navigator._locate(render, "lobby_battle")
            production = navigator._locate(render, "lobby_battle", lobby_text_fallback=True)

    def summarize(match):
        if match is None:
            return None
        point = match.center if geometry.is_content_point(match.center) else None
        return {"point_in_content": list(point) if point is not None else None,
                "score": match.score, "scale": match.scale}

    def comparison_point(evidence):
        if evidence is None or evidence["point_in_content"] is None:
            return None
        x, y = evidence["point_in_content"]
        dx, dy = navigator._click_offset("lobby_battle")
        point = (x + dx, y + dy)
        return list(point) if geometry.is_content_point(point) else None

    def same_candidate(first, second):
        if first is None or second is None:
            return first is second
        return (
            first["point_in_content"] is not None
            and first["point_in_content"] == second["point_in_content"]
            and first["scale"] == second["scale"]
            and min(first["score"], second["score"]) >= 0.82
            and abs(first["score"] - second["score"]) <= 1e-6
        )

    evidence = summarize(native)
    standard_evidence = summarize(standard)
    production_evidence = summarize(production)
    production_point = comparison_point(production_evidence)
    verified = standard_point = None
    if page.name != "lobby":
        status = "not_on_lobby"
    elif score != page.confidence:
        status = "native_lobby_anchors_disagree"
    elif standard is not None:
        if not same_candidate(standard_evidence, production_evidence):
            status = "native_standard_disagrees"
        else:
            standard_point = comparison_point(standard_evidence)
            status = "same_standard_anchor" if standard_point is not None else "no_confirmed_target"
    elif not same_candidate(evidence, production_evidence):
        status = "native_disagrees"
    else:
        verified = comparison_point(evidence)
        status = "same_fallback_and_point" if verified is not None else "no_confirmed_target"
    return {
        **report, "status": status, "observations": 1, "observed_page": page.name,
        "lobby_anchor_score": score, "production_evidence": production_evidence,
        "production_point_in_content": production_point,
        "native_evidence": evidence, "standard_evidence": standard_evidence,
        "verified_point_in_content": verified,
        "standard_comparison_point": standard_point,
    }


def find_navigation_blocker_in_pair(navigator, frames, foreground: list[dict]) -> bool:
    """Record the first confirmed blocker without clearing any unverified frame."""
    for index, frame in enumerate(frames):
        evidence = navigator.observe_navigation_blocker_content(frame)
        if evidence is not None:
            foreground[index] = {"status": "confirmed", "name": evidence.name, "reason": None}
            return True
    return False


def inspect_native_lobby_pair(
    pair: ContentObservationPair, *, backend: str, foreground_guard: Epic7GlobalPopupGuard,
) -> dict:
    """Compare two backend-bound observations without issuing a route action."""
    from auto_game_unified.core.content_target import ContentObservationPair

    if not isinstance(pair, ContentObservationPair):
        raise TypeError("expected a backend content observation pair")
    report = {"mode": "read_only", "dispatch": "forbidden", "retirement_ready": False}
    frames = (pair.first.rgb, pair.second.rgb)
    with matching_backend(backend):
        foreground = [foreground_guard.inspect_original(frame) for frame in frames]
    report["foreground"] = [
        {"status": item.status, "name": item.name, "reason": item.reason} for item in foreground
    ]
    if any(item.status != "not_covered" for item in foreground):
        return {**report, "status": "foreground_blocks_comparison"}
    if any(item.reason != "unverified-foreground" for item in foreground):
        return {**report, "status": "foreground_reader_not_supported"}

    with matching_backend(backend):
        navigator = _read_only_navigator(backend)
        if find_navigation_blocker_in_pair(navigator, frames, report["foreground"]):
            return {**report, "status": "foreground_blocks_comparison"}

    readings = [inspect_native_lobby_battle(frame, backend=backend) for frame in frames]
    report["observed_pages"] = [item.get("observed_page") for item in readings]
    statuses = [item["status"] for item in readings]
    if statuses == ["same_standard_anchor"] * 2:
        key, success = "standard_comparison_point", "same_standard_lobby_point_for_comparison"
    elif statuses == ["same_fallback_and_point"] * 2:
        key, success = "verified_point_in_content", "same_lobby_point_for_comparison"
    else:
        return {**report, "status": "same_lobby_anchor_not_confirmed_on_both"}
    first, second = (item[key] for item in readings)
    if first is None or second is None:
        return {**report, "status": "same_lobby_anchor_not_confirmed_on_both"}
    if first != second:
        return {**report, "status": "point_changed_between_captures"}
    return {**report, "status": success, "comparison_point": second,
            "foreground_fully_verified": False}


def inspect_original_frame(
    frame: np.ndarray, *, source: str, lobby_battle_text: bool = False,
    lobby_battle_candidate: bool = False, lobby_battle_navigation: bool = False,
    fixture_backend: str = "pc",
) -> dict:
    """Inspect one raw game image. Reported coordinates do not authorize input."""
    render = _readonly_original(frame)
    width, height = geometry.RENDER_SIZE
    backend = fixture_backend if source == "fixture" else source
    report = {
        "mode": "read_only", "source": source, "dispatch": "forbidden",
        "observations": 1, "input_domain": "content_fixture" if source == "fixture" else "content_capture",
        "coordinate_size": [width, height],
        "anchor_points": {"content_origin": [0, 0], "content_bottom_right": [width - 1, height - 1]},
    }
    with matching_backend(backend):
        if lobby_battle_text:
            report["lobby_battle_text"] = _lobby_text(render)
        if lobby_battle_candidate or lobby_battle_navigation:
            evidence = inspect_native_lobby_battle(render, backend=backend)
            report["lobby_battle_candidate"] = evidence["native_evidence"]
            report["recognition_backend"] = backend
            if lobby_battle_navigation:
                report["lobby_battle_navigation"] = evidence
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--backend", choices=("pc", "emulator"))
    sources.add_argument("--fixture", type=Path, help="a local original 1920×1080 PNG")
    parser.add_argument(
        "--lobby-battle-text", action="store_true",
        help="read the '战斗' literal only when the observed screen is a lobby fixture or lobby",
    )
    parser.add_argument(
        "--lobby-battle-candidate", action="store_true",
        help="read the battle visual+OCR candidate on the original lobby frame; no page or input decision",
    )
    parser.add_argument(
        "--lobby-battle-navigation", action="store_true",
        help="also check lobby admission and the proposed Battle point; no game input",
    )
    parser.add_argument(
        "--fixture-backend", choices=("pc", "emulator"),
        help="matching profile for a saved PNG; proves no device behavior",
    )
    parser.add_argument(
        "--native-lobby-battle", action="store_true",
        help="read one original frame and cross-check the Battle evidence with production navigation",
    )
    parser.add_argument(
        "--native-battle-controls", action="store_true",
        help="inspect battle controls without issuing input",
    )
    parser.add_argument(
        "--native-tower-battle", action="store_true",
        help="inspect a saved Tower battle frame under the recovery lock; no input",
    )
    args = parser.parse_args(argv)
    if args.native_tower_battle and args.backend:
        parser.error("--native-tower-battle requires --fixture")
    raw_probes = (args.native_lobby_battle, args.native_battle_controls, args.native_tower_battle)
    raw_probe = any(raw_probes)
    if raw_probe and (
        args.lobby_battle_text or args.lobby_battle_candidate or args.lobby_battle_navigation
        or sum(raw_probes) > 1
    ):
        parser.error("raw probes cannot be combined with another probe")
    if args.backend and args.fixture_backend:
        parser.error("--fixture-backend requires --fixture")
    source = args.backend or "fixture"
    try:
        if args.backend:
            frame = _capture_once(args.backend)
        else:
            frame_bgr = imread(args.fixture)
            if frame_bgr is None:
                raise ValueError("invalid fixture")
            frame = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        if raw_probe:
            backend = args.backend or args.fixture_backend or "pc"
            if args.backend:
                geometry.require_render_frame(frame)
            if args.native_tower_battle:
                probe = inspect_native_tower_battle
            elif args.native_lobby_battle:
                probe = inspect_native_lobby_battle
            else:
                probe = inspect_native_battle_controls
            report = probe(frame, backend=backend)
            report["source"] = source
            if args.backend:
                report["input_domain"] = "content_capture"
            print(json.dumps(report, ensure_ascii=True, indent=2))
            return 2 if report["status"] in {
                "invalid_original_frame", "native_disagrees", "native_standard_disagrees",
                "native_lobby_anchors_disagree",
            } else 0
        report = inspect_original_frame(
            frame, source=source, lobby_battle_text=args.lobby_battle_text,
            lobby_battle_candidate=args.lobby_battle_candidate,
            lobby_battle_navigation=args.lobby_battle_navigation,
            fixture_backend=args.fixture_backend or "pc",
        )
    except Exception as error:  # tool boundary: no absolute paths or raw OCR text in the report
        print(json.dumps({"mode": "read_only", "source": source, "error": type(error).__name__}))
        return 1
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
