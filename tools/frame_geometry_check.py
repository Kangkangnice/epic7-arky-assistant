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

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry as geometry
from auto_game_unified.core.image_io import imread
from auto_game_unified.core.matcher import matching_backend


def _capture_once(backend: str) -> np.ndarray:
    if backend == "pc":
        from auto_game_unified.core.pc_window import Epic7PcWindow

        return Epic7PcWindow().capture()
    if backend == "emulator":
        from auto_game_unified.core.window import Epic7Window

        return Epic7Window().capture()
    raise ValueError("Unknown capture backend")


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
    region = lobby._BATTLE_REGION
    x, y, width, height = region
    top = y - geometry.LEGACY_TOP
    # This probe only models the right padding of the battle-anchor ROI;
    # refuse a future ROI change outside those assumptions rather than silently scale.
    render_w, render_h = geometry.RENDER_SIZE
    if not (
        0 <= x < render_w and 0 <= top < render_h and width > 0 and height > 0
        and x + width <= geometry.REFERENCE_SIZE[0] and top + height <= render_h
    ):
        raise ValueError("lobby battle region no longer fits the probe geometry")
    raw_width = min(width, render_w - x)
    clipped_region = (x, top, raw_width, height)
    patch = np.zeros((height, width, 3), dtype=np.uint8)
    patch[:, :raw_width] = content[top : top + height, x : x + raw_width]
    patch.setflags(write=False)
    exact_patch = bool(np.array_equal(patch, legacy[y : y + height, x : x + width]))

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
    compatible = raw_confirmation(patch, (0, 0, width, height), (width, height)) if exact_patch else None
    legacy_value = report(original, dy=-geometry.LEGACY_TOP)
    compat_value = report(compatible, dx=x, dy=top)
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


def _lobby_battle_navigation(legacy: np.ndarray, evidence: dict, backend: str) -> dict:
    """Shadow the real navigator; only the Battle text fallback can differ."""
    from auto_game_unified.core.matcher import Match
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
    from auto_game_unified.games.epic7.template_paths import resolve_template_dir

    result = evidence["compatible_roi"]

    class ShadowBattleNavigator(Epic7Navigator):
        def _locate_lobby_text(self, screen, anchor):
            if anchor != "lobby_battle":
                return super()._locate_lobby_text(screen, anchor)
            if screen is not legacy or result is None or result["point_in_content"] is None:
                return None
            x, y = result["point_in_content"]
            return Match((x, y + geometry.LEGACY_TOP), result["score"], result["scale"])

    def forbidden(*_args):
        raise RuntimeError("navigation inspection must not capture or issue input")

    root = Path(__file__).resolve().parents[1] / "games/epic7/templates"
    templates = resolve_template_dir(root, backend)
    loaded = build_navigation_templates(templates)
    runtime = Runtime(forbidden, forbidden, swipe=forbidden, wake=forbidden,
                      back=forbidden, emit=lambda _: None)
    baseline = Epic7Navigator(loaded, runtime, template_root=templates)
    shadow = ShadowBattleNavigator(loaded, runtime, template_root=templates)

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
    content = legacy[top : top + height, :width]
    rebuilt = geometry.embed_render_frame(content)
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
        "exact_round_trip": np.array_equal(rebuilt, legacy),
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
    args = parser.parse_args(argv)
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
