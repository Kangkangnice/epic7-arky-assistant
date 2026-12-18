"""Opt-in, single-click acceptance of the Expedition lobby → battle-menu hop."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from time import sleep

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7.global_popups import SharedNoticeCloseUnconfirmed, find_season_commission_close
from auto_game_unified.games.epic7.modes import MODE_SPECS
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
        review = navigator.make_lobby_battle_review(guard, step)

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
                legacy = frame_geometry.embed_render_frame(frame)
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
