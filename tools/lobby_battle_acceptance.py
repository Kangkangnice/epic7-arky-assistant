"""Opt-in, single-click acceptance of the Expedition lobby → battle-menu hop."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from time import sleep
from typing import Callable

import numpy as np

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7.global_popups import SharedNoticeCloseUnconfirmed, find_season_commission_close
from auto_game_unified.games.epic7.global_popups import Epic7GlobalPopupGuard
from auto_game_unified.games.epic7.lobby_text_evidence import locate_battle_in_render
from auto_game_unified.games.epic7.modes import MODE_SPECS
from auto_game_unified.games.epic7.navigation import Epic7Navigator
from auto_game_unified.games.epic7.navigation_plan import NavigationStep
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tools.frame_geometry_check import _read_only_navigator


_CONFIRM = "LOBBY-BATTLE-ONLY"


def _build_window(backend):
    if backend == "pc":
        from auto_game_unified.core.pc_window import Epic7PcWindow, PC_INPUT_BACKGROUND

        window = Epic7PcWindow()
        window.set_input_mode(PC_INPUT_BACKGROUND)
        return window
    from auto_game_unified.core.window import Epic7Window

    return Epic7Window()


def _complete_guard(backend, spec):
    from auto_game_unified.main import build_route_popup_guard

    root = Path(__file__).resolve().parents[1] / "games/epic7/templates"
    return build_route_popup_guard(
        spec, {}, resolve_template_dir(root, backend), allow_battle_start_confirm=True,
    )


def make_lobby_battle_review(
    navigator: Epic7Navigator, foreground: Epic7GlobalPopupGuard, step: NavigationStep,
) -> Callable[[np.ndarray, np.ndarray], tuple[int, int] | None]:
    """Build the narrow source check; neither a capture path nor permission itnavigator.

    Deliberately retains the configured legacy guard and full-page observer as
    vetoes. Native-only foreground has incomplete coverage.
    """
    if (
        step.source != "lobby" or step.anchor != "lobby_battle"
        or step.fixed_point is not None or step.scroll_before_retry is not None
        or not step.targets or not set(step.targets) <= {"battle_menu", "season_menu", "battle_other_menu"}
    ):
        raise ValueError("不是支持双帧复核的大厅战斗入口")

    def observe_original(render: np.ndarray) -> tuple[str, tuple[int, int]] | None:
        front = foreground.inspect_original(render)
        if (front.status, front.reason) != ("not_covered", "unverified-foreground"):
            return None
        if navigator.observe_navigation_blocker_content(render) is not None:
            return None
        if navigator.observe_lobby_anchors_content(render) is None:
            return None

        raw = navigator._locate(render, step.anchor, content_render=render)
        if raw is not None:
            # The shared locator's compatibility contract returns legacy xy.
            center = frame_geometry.to_render_point(raw.center)
            return ("template", center) if center is not None else None
        native = locate_battle_in_render(render, navigator.templates.lobby_battle)
        return ("text", native.center) if native is not None else None

    def agrees_with_legacy(
        render: np.ndarray, candidate: tuple[str, tuple[int, int]],
    ) -> bool:
        legacy = legacy_frame_archive.embed_render_frame(render)
        if foreground.legacy_navigation_is_blocked(legacy):
            return False
        if navigator._observe_page(legacy).name != step.source:
            return False

        kind, center = candidate
        old = navigator._locate(legacy, step.anchor)
        if (old is not None) != (kind == "template"):
            return False
        if old is None:
            old = navigator._locate(legacy, step.anchor, lobby_text_fallback=True)
        return old is not None and frame_geometry.to_render_point(old.center) == center

    def review(first: np.ndarray, second: np.ndarray) -> tuple[int, int] | None:
        try:
            candidate = observe_original(first)
            if candidate is None or candidate != observe_original(second):
                return None
            center = candidate[1]
            dx, dy = navigator._click_offset(step.anchor)
            point = (center[0] + dx, center[1] + dy)
            if not frame_geometry.is_content_point(point):
                return None
            # Only pairs that survive both original checks need whole-canvas
            # compatibility checks. Both legacy vetoes still apply.
            if not all(agrees_with_legacy(frame, candidate) for frame in (first, second)):
                return None
        except SharedNoticeCloseUnconfirmed:
            return None
        return point

    return review

def verify_first_hop(backend: str) -> dict:
    """One reviewed navigation click, followed by one same-target observation pair."""
    if backend not in {"pc", "emulator"}:
        raise ValueError("unsupported backend")
    if backend == "pc":
        from auto_game_unified.core.pc_window import PC_INPUT_BACKGROUND

    spec = MODE_SPECS["expedition"]
    step = spec.navigation_plan.steps[0]
    guard = _complete_guard(backend, spec)
    if guard is None:
        raise SceneEvidenceUnconfirmed("完整弹窗守卫未装配")
    navigator = _read_only_navigator(backend, battle_content_pilot=False)
    window = _build_window(backend)
    report = {"backend": backend, "scope": "lobby_to_battle_menu", "confirmed": False,
              "dispatch": "not_sent"}

    def strict_pc() -> None:
        if backend == "pc" and window.input_mode != PC_INPUT_BACKGROUND:
            raise SceneEvidenceUnconfirmed("未使用 PC 严格后台通道")

    with matching_backend(backend):
        review = make_lobby_battle_review(navigator, guard, step)

        def reviewed(first, second):
            strict_pc()
            point = review(first, second)
            if point is not None:
                # Backend guards may still reject, or the input may partially
                # dispatch before an exception. Do not claim either outcome.
                report["dispatch"] = "not_confirmed"
            return point

        try:
            strict_pc()
            arrival = window.click_content_after_review(reviewed)
            report["dispatch"] = "sent"
            sleep(0.5)  # settle once; never retry an action or an observation pair
            pair = arrival()
            pages = []
            for frame in (pair.first.rgb, pair.second.rgb):
                front = guard.inspect_original(frame)
                if (front.status, front.reason) != ("not_covered", "unverified-foreground"):
                    return {**report, "status": "arrival_blocked"}
                legacy = legacy_frame_archive.embed_render_frame(frame)
                if (guard.legacy_navigation_is_blocked(legacy)
                        or navigator.observe_navigation_blocker_content(frame) is not None
                        or find_season_commission_close(frame, content_render=frame) is not None):
                    return {**report, "status": "arrival_blocked"}
                original = navigator.observe_battle_menu_anchors_content(frame).name
                if navigator.observe(legacy).name != original:
                    return {**report, "status": "arrival_unconfirmed"}
                pages.append(original)
        except (SceneEvidenceUnconfirmed, SharedNoticeCloseUnconfirmed) as error:
            return {**report, "status": "not_verified", "detail": str(error)}
        except KeyboardInterrupt:
            return {**report, "status": "stopped"}
        except Exception as error:
            return {**report, "status": "not_verified", "error": type(error).__name__}
    if pages[0] != pages[1] or pages[0] not in step.targets:
        return {**report, "status": "arrival_unconfirmed"}
    return {**report, "status": "arrived", "page": pages[0], "confirmed": True}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", required=True, choices=("pc", "emulator"))
    parser.add_argument("--confirm", required=True, choices=(_CONFIRM,))
    args = parser.parse_args(argv)
    try:
        result = verify_first_hop(args.backend)
    except KeyboardInterrupt:
        result = {"backend": args.backend, "status": "stopped", "confirmed": False, "dispatch": "not_sent"}
    except Exception as error:
        result = {"backend": args.backend, "status": "not_verified",
                  "confirmed": False, "dispatch": "not_sent", "error": type(error).__name__}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["confirmed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
