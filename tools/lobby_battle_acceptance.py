"""Opt-in, single-click acceptance of the Expedition lobby → battle-menu hop."""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
from time import sleep
from typing import Callable, TypeVar

import numpy as np

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import FrameTemplateMeasurements, matching_backend, matching_extensions_active
from auto_game_unified.core.recognition_trace import recognition_active
from auto_game_unified.core.vision_session import current_tracker
from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7.global_popups import SharedNoticeCloseUnconfirmed, find_season_commission_close
from auto_game_unified.games.epic7.global_popups import Epic7GlobalPopupGuard
from auto_game_unified.games.epic7.lobby_text_evidence import locate_battle_in_unpadded_render
from auto_game_unified.games.epic7.modes import MODE_SPECS
from auto_game_unified.games.epic7.navigation import Epic7Navigator
from auto_game_unified.games.epic7.navigation_plan import NavigationStep
from auto_game_unified.games.epic7.shared_text import prepare_literal_ocr
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tools.frame_geometry_check import _read_only_navigator


_CONFIRM = "LOBBY-BATTLE-ONLY"
_ReadResult = TypeVar("_ReadResult")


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
    """Build a narrow read-only source check; it grants no input permission.

    Deliberately retains the configured legacy guard and full-page observer as
    vetoes. Native-only foreground has incomplete coverage.
    """
    if (
        step.source != "lobby" or step.anchor != "lobby_battle"
        or step.fixed_point is not None or step.scroll_before_retry is not None
        or not step.targets or not set(step.targets) <= {"battle_menu", "season_menu", "battle_other_menu"}
    ):
        raise ValueError("不是支持双帧复核的大厅战斗入口")
    prepare_literal_ocr()

    def foreground_clear(render: np.ndarray) -> bool:
        front = foreground.inspect_original(render)
        return (front.status, front.reason) == ("not_covered", "unverified-foreground")

    def lobby_context_clear(render: np.ndarray) -> bool:
        return (
            navigator.observe_navigation_blocker_content(render) is None
            and navigator.observe_lobby_anchors_content(render) is not None
        )

    def locate_original(render: np.ndarray) -> tuple[str, tuple[int, int]] | None:
        raw = navigator._locate(render, step.anchor, content_render=render)
        if raw is not None:
            return ("template", raw.center)
        native = locate_battle_in_unpadded_render(render, navigator.templates.lobby_battle)
        return ("text", native.center) if native is not None else None

    def observe_original(render: np.ndarray) -> tuple[str, tuple[int, int]] | None:
        if not foreground_clear(render) or not lobby_context_clear(render):
            return None
        return locate_original(render)

    def legacy_evidence(render: np.ndarray):
        legacy = legacy_frame_archive.embed_render_frame(render)
        blocked = foreground.legacy_navigation_is_blocked(legacy)
        page = navigator._observe_page(legacy).name
        old = navigator._locate(legacy, step.anchor)
        fallback = None
        if old is None:
            fallback = navigator._locate(legacy, step.anchor, lobby_text_fallback=True)
        return blocked, page, old, fallback

    def agrees_with_legacy(evidence, candidate: tuple[str, tuple[int, int]]) -> bool:
        blocked, page, old, fallback = evidence
        if blocked or page != step.source:
            return False

        kind, center = candidate
        if (old is not None) != (kind == "template"):
            return False
        match = old if old is not None else fallback
        return match is not None and frame_geometry.to_render_point(match.center) == center

    def review(first: np.ndarray, second: np.ndarray) -> tuple[int, int] | None:
        # Stateful trace, vision and experimental matcher contexts stay serial.
        serial = recognition_active() or current_tracker() is not None or matching_extensions_active()
        frames = (first, second)
        try:
            if serial:
                originals = [observe_original(frame) for frame in frames]
                candidate = originals[0]
                if candidate is None or candidate != originals[1]:
                    return None
                if not all(agrees_with_legacy(legacy_evidence(frame), candidate) for frame in frames):
                    return None
            else:
                with ThreadPoolExecutor(max_workers=len(frames) * 2) as pool:
                    caches = tuple(FrameTemplateMeasurements() for _ in range(8))

                    def measured(
                        cache: FrameTemplateMeasurements, reader: Callable[[np.ndarray], _ReadResult],
                        frame: np.ndarray,
                    ) -> _ReadResult:
                        with cache.use():
                            return reader(frame)

                    def submit(reader, cache, frame):
                        return pool.submit(copy_context().run, measured, cache, reader, frame)

                    # Speculative read-only legacy evidence runs alongside native
                    # reads to stay within the 5s frame budget; it never grants input.
                    legacy_jobs = [
                        submit(legacy_evidence, caches[4 + index], frame)
                        for index, frame in enumerate(frames)
                    ]
                    # Identical pixel content has identical read-only native
                    # evidence; share that measurement between the two frames.
                    native_jobs = {}
                    for frame in frames:
                        key = frame.tobytes()
                        if key not in native_jobs:
                            native_jobs[key] = (
                                submit(foreground_clear, caches[0], frame),
                                submit(locate_original, caches[0], frame),
                                submit(lobby_context_clear, caches[1], frame),
                            )
                    originals = []
                    for frame in frames:
                        foreground_job, locate_job, context_job = native_jobs[frame.tobytes()]
                        if not foreground_job.result() or not context_job.result():
                            originals.append(None)
                        else:
                            originals.append(locate_job.result())
                    candidate = originals[0]
                    if candidate is None or candidate != originals[1]:
                        return None
                    evidences = [job.result() for job in legacy_jobs]
                if not all(agrees_with_legacy(evidence, candidate) for evidence in evidences):
                    return None
            center = candidate[1]
            dx, dy = navigator._click_offset(step.anchor)
            point = (center[0] + dx, center[1] + dy)
            if not frame_geometry.is_content_point(point):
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
