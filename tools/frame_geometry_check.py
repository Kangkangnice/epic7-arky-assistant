"""Inspect one accepted frame in the legacy and content coordinate systems.

Developer-only. No Runner, game input, image output, or network reporting.
The live backend uses existing capture and validation; PC capture may restore
a minimized window and emulator discovery may connect ADB.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace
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


def _lobby_text(legacy: np.ndarray, content: np.ndarray) -> dict:
    from auto_game_unified.games.epic7.lobby_text_evidence import _BATTLE_REGION

    x, y, w, h = _BATTLE_REGION
    render_w, render_h = geometry.RENDER_SIZE
    y0 = max(0, y - geometry.LEGACY_TOP)
    x1 = min(render_w, x + w)
    y1 = min(render_h, y + h - geometry.LEGACY_TOP)
    clipped_region = (x, y0, x1 - x, y1 - y0)
    old_match = _read_text(legacy, _BATTLE_REGION, "战斗", geometry.REFERENCE_SIZE)
    new_match = _read_text(content, clipped_region, "战斗", geometry.RENDER_SIZE)
    old_point = geometry.to_render_point(old_match.center) if old_match is not None else None
    new_point = new_match.center if new_match is not None else None

    if old_match is None and new_match is None:
        status = "no_literal_confirmed"
    elif old_point is not None and old_point == new_point:
        status = "same_literal_and_point"
    else:
        status = "different"
    return {
        "legacy_roi_width": w,
        "clipped_roi_width": clipped_region[2],
        "legacy": (
            {"point_in_content": list(old_point) if old_point is not None else None,
             "score": old_match.score}
            if old_match is not None else None
        ),
        "clipped": (
            {"point_in_content": list(new_point), "score": new_match.score}
            if new_match is not None else None
        ),
        "status": status,
    }


def _lobby_battle_candidate(legacy: np.ndarray, content: np.ndarray) -> dict:
    """Compare a single visual candidate, never lobby admission or input authorization."""
    from auto_game_unified.core.matcher import load_template
    from auto_game_unified.games.epic7 import lobby_text_evidence as lobby
    from auto_game_unified.games.epic7.shared_text import confirm_text_template

    path = Path(__file__).resolve().parents[1] / "games/epic7/templates/navigation/lobby_battle.png"
    template = load_template(str(path))
    clipped_region = lobby.battle_content_region()
    render_w, render_h = geometry.RENDER_SIZE

    def raw_confirmation(screen, roi, reference_size):
        return confirm_text_template(
            screen, template, roi, "战斗", reference_size, threshold=lobby._BATTLE_THRESHOLD,
        )

    def report(match, dx=0, dy=0):
        if match is None:
            return None
        point = (match.center[0] + dx, match.center[1] + dy)
        return {
            "point_in_content": list(point) if 0 <= point[0] < render_w and 0 <= point[1] < render_h else None,
            "score": match.score,
            "scale": match.scale,
        }

    original = lobby.locate_lobby_text_anchor(
        legacy, "lobby_battle", SimpleNamespace(lobby_battle=template),
        reference_size=geometry.REFERENCE_SIZE,
    )
    direct = raw_confirmation(content, clipped_region, geometry.RENDER_SIZE)
    compatible, exact_patch = lobby.locate_battle_on_content(legacy, template)
    legacy_value = report(original, dy=-geometry.LEGACY_TOP)
    compat_value = report(compatible)
    if not exact_patch:
        status = "incompatible_historical_padding"
    elif legacy_value != compat_value:
        status = "compatibility_disagrees"
    elif legacy_value is None:
        status = "no_candidate_on_either"
    elif legacy_value["point_in_content"] is None:
        status = "candidate_outside_content"
    else:
        status = "same_candidate"
    return {
        "legacy": legacy_value,
        "clipped": report(direct),
        "compatible_roi": compat_value,
        "compatible_roi_exact_pixels": exact_patch,
        "compatibility_status": status,
    }


def _read_only_navigator(backend: str, *, battle_content_pilot: bool, raw: bool = False):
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
                      back=forbidden, emit=lambda _: None,
                      raw_landscape_capture=raw, landscape_input_is_content=raw)
    return Epic7Navigator(
        loaded, runtime, template_root=templates, battle_content_pilot=battle_content_pilot,
    )


def _lobby_battle_navigation(legacy: np.ndarray, evidence: dict, backend: str) -> dict:
    """Shadow the real navigator; only the Battle text fallback can differ."""
    baseline = _read_only_navigator(backend, battle_content_pilot=False)
    shadow = _read_only_navigator(backend, battle_content_pilot=True)

    def inspect(navigator):
        page = navigator.observe(legacy).name
        point = None
        if page == "lobby":
            match = navigator._locate(legacy, "lobby_battle", lobby_text_fallback=True)
            if match is not None:
                dx, dy = navigator._click_offset("lobby_battle")
                point = geometry.to_render_point((match.center[0] + dx, match.center[1] + dy))
        return {"page": page, "battle_point_in_content": list(point) if point is not None else None}

    current = inspect(baseline)
    proposed = inspect(shadow)
    if not evidence["compatible_roi_exact_pixels"]:
        status = "incompatible_historical_padding"
    elif current != proposed:
        status = "navigation_disagrees"
    elif current["page"] != "lobby":
        status = "not_on_lobby"
    elif current["battle_point_in_content"] is None:
        status = "no_battle_point"
    elif baseline._locate(legacy, "lobby_battle") is not None:
        status = "standard_anchor_not_pilot"
    elif evidence["compatibility_status"] != "same_candidate":
        status = "candidate_disagrees"
    else:
        status = "same_lobby_and_battle_point"
    return {"legacy": current, "compatible_roi": proposed, "status": status}


def _native_probe_views(frame: np.ndarray):
    """Return one read-only raw observation and an optional historical reference."""
    if frame.shape == geometry.REFERENCE_SIZE[::-1] + (3,):
        render = geometry.render_view(frame)
        render_w, _ = geometry.RENDER_SIZE
        if frame[:geometry.LEGACY_TOP].any() or frame[:, render_w:].any():
            return None, None, "legacy_fixture"
        legacy = frame
        input_domain = "legacy_fixture"
    else:
        geometry.require_render_frame(frame)
        render = frame
        legacy = None
        input_domain = "content_fixture"
    render = render.view()
    render.setflags(write=False)
    return render, legacy, input_domain


def inspect_native_battle_controls(frame: np.ndarray, *, backend: str) -> dict:
    """Compare exact control state and broader battle structure without allowing input."""
    from auto_game_unified.games.epic7 import battle_controls as controls

    render, legacy, domain = _native_probe_views(frame)
    report = {"mode": "read_only", "input_domain": domain, "recognition_backend": backend}
    if render is None:
        return {**report, "status": "incompatible_historical_padding"}
    with matching_backend(backend):
        raw = (controls.observe_battle_controls_content(render).value,
               controls.battle_scene_visible_content(render))
        if legacy is None:
            return {
                **report, "observations": 1, "status": "native_only",
                "native_controls": raw[0], "native_battle_visible": raw[1],
            }
        old = (controls.observe_battle_controls(legacy).value,
               controls.battle_scene_visible(legacy))
    return {
        **report, "observations": 1,
        "status": "same_battle_observation" if old == raw else "native_battle_disagrees",
        "legacy_controls": old[0], "legacy_battle_visible": old[1],
        "native_controls": raw[0], "native_battle_visible": raw[1],
    }


def inspect_native_tower_battle(frame: np.ndarray, *, backend: str) -> dict:
    """Compare one archived frame in the already-committed Tower battle phase."""
    from auto_game_unified.core.battle_supervisor import valid_game_frame_content
    from auto_game_unified.core.recovery import RecoveryGate
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7 import tower
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir
    from auto_game_unified.games.epic7.unknown_screen import LobbySpectatorWake, UnknownScreenWake

    render, legacy, domain = _native_probe_views(frame)
    report = {
        "mode": "read_only", "input_domain": domain, "recognition_backend": backend,
        "assumed_phase": "tower_battle_already_committed",
        "retirement_ready": False,
        "remaining_evidence": [
            "same_run_adjacent_frames_and_freshness",
            "native_auto_point_and_next_action_parity",
            "battle_entry_and_supervisor_replay",
            "recovery_and_foreground_guard_end_to_end",
            "pc_and_adb_live_acceptance",
        ],
    }
    if render is None:
        return {**report, "status": "incompatible_historical_padding"}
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
        new = machine.observe_battle_content(render)
        raw_valid = valid_game_frame_content(render)
        raw_unknown = UnknownScreenWake(runtime, recovery_gate=gate).handle_content(render, context="战斗中")
        if legacy is not None:
            old = machine.observe_battle(legacy, None)
            unknown = UnknownScreenWake(runtime, recovery_gate=gate).handle(legacy, context="战斗中")
            spectator = LobbySpectatorWake(runtime, recovery_gate=gate).handle(legacy, context="等大厅")

    evidence = tower.TowerContentBattleEvidence
    terminal = new in (evidence.FAILED, evidence.CLEAR, evidence.CARD)
    raw_phase = {
        evidence.FAILED: "result", evidence.CLEAR: "result", evidence.CARD: "result",
        evidence.MANUAL_HUD: "manual", evidence.AUTO_HUD: "auto",
        evidence.INCONCLUSIVE: "inconclusive",
    }[new]
    native = {
        "evidence": new.value, "terminal": terminal, "frame_valid": raw_valid, "phase": raw_phase,
        "auto_point_and_next_action": "not_observed",
    }
    report.update(observations=1, has_adjacent_capture=False, native=native)
    if legacy is None:
        return {
            **report, "legacy_reference": None, "status": "native_only",
            "recovery": {"native_unknown_while_battle_locked": raw_unknown.value, "dispatch": "forbidden"},
        }
    old_phase = (
        "result" if old.result_visible else (
            old.auto_state.value if old.battle_visible and old.auto_state.value != "unknown"
            else "inconclusive"
        )
    )
    return {
        **report, "legacy_reference": "recorded",
        "status": (
            "same_tower_frame_evidence"
            if old_phase == raw_phase and old.frame_valid == raw_valid
            and unknown.value == spectator.value == raw_unknown.value == "skipped"
            else "native_tower_frame_disagrees"
        ),
        "legacy": {
            "phase": old_phase, "result_visible": old.result_visible,
            "battle_visible": old.battle_visible, "frame_valid": old.frame_valid,
            "auto_state": old.auto_state.value,
            "auto_point_content": (
                geometry.to_render_point(old.auto_point) if old.auto_point is not None else None
            ),
            "allowed_action": old.allowed_action[0] if old.allowed_action is not None else None,
        },
        "recovery": {
            "legacy_unknown_while_battle_locked": unknown.value,
            "legacy_spectator_while_battle_locked": spectator.value,
            "native_unknown_while_battle_locked": raw_unknown.value,
            "native_spectator": "not_connected", "dispatch": "forbidden",
        },
    }


def inspect_native_lobby_battle(frame: np.ndarray, *, backend: str) -> dict:
    """Compare a raw-frame evidence reader to production; never run a route.

    Replays page ordering with selected foreground, lobby and battle menu
    anchors reading native content. Other page gates retain their legacy reader.
    """
    from auto_game_unified.games.epic7.lobby_text_evidence import locate_battle_in_render, locate_battle_in_unpadded_render

    render, legacy, input_domain = _native_probe_views(frame)
    if render is None:
        return {"mode": "read_only", "status": "incompatible_historical_padding",
                "recognition_backend": backend, "verified_point_in_content": None}
    with matching_backend(backend):
        archived = legacy is not None
        navigator = _read_only_navigator(backend, battle_content_pilot=False, raw=not archived)
        production = _read_only_navigator(backend, battle_content_pilot=True, raw=True)
        production_page = production.observe(render)
        production_match = (
            production._locate(render, "lobby_battle", lobby_text_fallback=True)
            if production_page.name == "lobby" else None
        )
        native = locate_battle_in_render(render, navigator.templates.lobby_battle)
        source = legacy if archived else render
        normal_page = navigator._observe_page(source)
        shadow_page = navigator._observe_page(source, content_render=render)
        page = normal_page.name
        reference = standard = native_standard = None
        raw_lobby_anchor_score = None
        if page == shadow_page.name == "lobby":
            raw_lobby_anchor_score = navigator.observe_lobby_anchors_content(render)
            standard = navigator._locate(source, "lobby_battle")
            native_standard = navigator._locate(source, "lobby_battle", content_render=render)
            reference = standard or (
                navigator._locate(source, "lobby_battle", lobby_text_fallback=True) if archived
                else locate_battle_in_unpadded_render(render, navigator.templates.lobby_battle)
            )

    def summarize(match, *, is_legacy):
        if match is None:
            return None
        point = geometry.to_render_point(match.center) if is_legacy else match.center
        if point is not None and geometry.to_legacy_point(point) is None:
            point = None
        return {"point_in_content": list(point) if point is not None else None,
                "score": match.score, "scale": match.scale}

    old = summarize(reference, is_legacy=archived)
    trial = summarize(native, is_legacy=False)
    verified = standard_point = None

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
        # Removing blank columns changes OpenCV accumulation by a few ULPs.
        # Both scores must independently pass the original decision threshold.
        return (
            first["point_in_content"] is not None
            and first["point_in_content"] == second["point_in_content"]
            and first["scale"] == second["scale"]
            and min(first["score"], second["score"]) >= 0.82
            and abs(first["score"] - second["score"]) <= 1e-6
        )

    production_point = comparison_point(summarize(production_match, is_legacy=False))
    page_agrees = (
        normal_page.name == shadow_page.name
        and abs(normal_page.confidence - shadow_page.confidence) <= 1e-6
    )
    if not page_agrees:
        status = "native_page_disagrees"
    elif page != "lobby":
        status = "not_on_lobby"
    elif raw_lobby_anchor_score != shadow_page.confidence:
        status = "native_lobby_anchors_disagree"
    elif not same_candidate(summarize(standard, is_legacy=archived), summarize(native_standard, is_legacy=archived)):
        status = "native_standard_disagrees"
    elif standard is not None:
        standard_point = comparison_point(old)
        status = "same_standard_anchor" if standard_point is not None else "no_confirmed_target"
    elif not same_candidate(old, trial):
        status = "native_disagrees"
    else:
        verified = comparison_point(old)
        status = "same_fallback_and_point" if verified is not None else "no_confirmed_target"
    # Preserve previous diagnostics, but never present a verified coordinate
    # if the actual default route reader classifies the page or point differently.
    if status in (
        "same_standard_anchor", "same_fallback_and_point", "not_on_lobby", "no_confirmed_target",
    ) and (
        production_page.name != page or production_point != (verified or standard_point)
    ):
        status = "default_raw_disagrees"
        verified = standard_point = None
    return {
        "mode": "read_only", "status": status, "input_domain": input_domain,
        "observations": 1, "recognition_backend": backend, "reference_page": page,
        "reference_source": "archive" if archived else "original",
        "shadow_page": shadow_page.name, "page_matches_reference": page_agrees,
        "default_raw_page": production_page.name, "default_raw_point_in_content": production_point,
        "raw_lobby_anchor_score": raw_lobby_anchor_score,
        "reference_candidate": old, "native_evidence": trial,
        "native_standard_evidence": summarize(native_standard, is_legacy=archived),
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
        navigator = _read_only_navigator(backend, battle_content_pilot=False)
        if find_navigation_blocker_in_pair(navigator, frames, report["foreground"]):
            return {**report, "status": "foreground_blocks_comparison"}

    readings = [inspect_native_lobby_battle(frame, backend=backend) for frame in frames]
    report["observed_pages"] = [item.get("shadow_page") for item in readings]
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


def inspect_canvas(
    legacy: np.ndarray, *, source: str, lobby_battle_text: bool = False,
    lobby_battle_candidate: bool = False, lobby_battle_navigation: bool = False,
    fixture_backend: str = "pc",
) -> dict:
    """One observed image, two views. Points in the report are never sent to a backend."""
    ref_w, ref_h = geometry.REFERENCE_SIZE
    width, height = geometry.RENDER_SIZE
    top = geometry.LEGACY_TOP
    if legacy.shape != (ref_h, ref_w, 3) or legacy.dtype != np.uint8:
        raise ValueError("需要 1982×1132 的旧画布 RGB 图；不猜测坐标域或进行缩放")
    # Do not feed either view back into observation/retry state or let readers modify it.
    legacy = legacy.view()
    legacy.setflags(write=False)
    content = geometry.render_view(legacy)
    padding_is_zero = not (np.any(legacy[:top]) or np.any(legacy[:, width:]))
    probe = {
        "content_origin": (0, top),
        "content_bottom_right": (width - 1, top + height - 1),
        "top_padding": (0, top - 1),
        "right_padding": (width, top),
    }
    points = {name: geometry.to_render_point(point) for name, point in probe.items()}
    report = {
        "mode": "read_only",
        "source": source,
        "observations": 1,
        "coordinate_domains": {
            "legacy": list(geometry.REFERENCE_SIZE),
            "content": list(geometry.RENDER_SIZE),
        },
        "padding_is_zero": padding_is_zero,
        "exact_round_trip": padding_is_zero,
        "anchor_points": {name: list(point) if point is not None else None for name, point in points.items()},
    }
    backend = fixture_backend if source == "fixture" else source
    with matching_backend(backend):
        if lobby_battle_text:
            report["lobby_battle_text"] = _lobby_text(legacy, content)
        if lobby_battle_candidate or lobby_battle_navigation:
            evidence = _lobby_battle_candidate(legacy, content)
            report["lobby_battle_candidate"] = evidence
            report["recognition_backend"] = backend
            if lobby_battle_navigation:
                report["lobby_battle_navigation"] = _lobby_battle_navigation(legacy, evidence, backend)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--backend", choices=("pc", "emulator"))
    sources.add_argument("--fixture", type=Path, help="a local legacy 1982×1132 PNG")
    parser.add_argument(
        "--lobby-battle-text", action="store_true",
        help="compare the '战斗' literal only when the observed screen is a lobby fixture or lobby",
    )
    parser.add_argument(
        "--lobby-battle-candidate", action="store_true",
        help="compare the battle visual+OCR candidate on the same lobby frame; no page or input decision",
    )
    parser.add_argument(
        "--lobby-battle-navigation", action="store_true",
        help="also compare real lobby admission and the proposed Battle point; no game input",
    )
    parser.add_argument(
        "--fixture-backend", choices=("pc", "emulator"),
        help="matching profile for a saved PNG; proves no device behavior",
    )
    parser.add_argument(
        "--native-lobby-battle", action="store_true",
        help="read one raw frame and compare Battle evidence against the legacy navigator",
    )
    parser.add_argument(
        "--native-battle-controls", action="store_true",
        help="compare native and legacy battle controls without issuing input",
    )
    parser.add_argument(
        "--native-tower-battle", action="store_true",
        help="compare a saved Tower battle frame under the recovery lock; no input",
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
            # Never accept a compatibility frame as a successful raw backend capture.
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
                "incompatible_historical_padding", "native_disagrees",
                "native_page_disagrees", "native_standard_disagrees", "native_battle_disagrees",
                "default_raw_disagrees",
                "native_lobby_anchors_disagree",
                "native_tower_frame_disagrees",
            } else 0
        if args.backend:
            geometry.require_render_frame(frame)
            report = {
                "mode": "read_only", "source": source, "observations": 1,
                "input_domain": "content_capture", "coordinate_domains": {"content": list(geometry.RENDER_SIZE)},
            }
            if args.lobby_battle_text:
                from auto_game_unified.games.epic7.lobby_text_evidence import battle_content_region
                with matching_backend(args.backend):
                    match = _read_text(frame, battle_content_region(), "战斗", geometry.RENDER_SIZE)
                report["lobby_battle_text"] = list(match.center) if match is not None else None
            if args.lobby_battle_candidate or args.lobby_battle_navigation:
                report["recognition_backend"] = args.backend
                evidence = inspect_native_lobby_battle(frame, backend=args.backend)
                report["lobby_battle_candidate"] = evidence["native_evidence"]
                if args.lobby_battle_navigation:
                    report["lobby_battle_navigation"] = evidence
            print(json.dumps(report, ensure_ascii=True, indent=2))
            return 0
        report = inspect_canvas(
            frame, source=source, lobby_battle_text=args.lobby_battle_text,
            lobby_battle_candidate=args.lobby_battle_candidate,
            lobby_battle_navigation=args.lobby_battle_navigation,
            fixture_backend=args.fixture_backend or "pc",
        )
    except Exception as error:  # tool boundary: no absolute paths or raw OCR text in the report
        print(json.dumps({"mode": "read_only", "source": source, "error": type(error).__name__}))
        return 1
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["exact_round_trip"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
