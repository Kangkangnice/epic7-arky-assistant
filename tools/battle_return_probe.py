"""Opt-in two-hop return probe; no normal-route or CLI wiring."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import matching_backend
from auto_game_unified.core.runtime import Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7.global_popups import Epic7GlobalPopupGuard, find_season_commission_close
from auto_game_unified.games.epic7.modes import MODE_SPECS
from auto_game_unified.games.epic7.navigation import Epic7Navigator, PageObservation, build_navigation_templates
from auto_game_unified.games.epic7.template_paths import resolve_template_dir
from auto_game_unified.tools.lobby_battle_acceptance import _complete_guard


_BATTLE_PAGES = frozenset(("battle_menu", "season_menu", "battle_other_menu"))
_RETURN_STEPS = (("open-quick-menu", "quick_menu"), ("go-tavern", "lobby"))


class _ProposedClick(Exception):
    """Stop the inert planner at its first attempted click."""

    def __init__(self, point: tuple[int, int], action: str) -> None:
        self.point = point
        self.action = action


class _PlanningRuntime(Runtime):
    def click(self, point: tuple[int, int], action: str) -> None:
        raise _ProposedClick(point, action)


def _deny(*_args: object) -> None:
    raise SceneEvidenceUnconfirmed("返回试点不接受这一输入或取图路径")


def _propose(
    navigator: Epic7Navigator, frame: np.ndarray, observation: PageObservation, template_root: Path,
) -> _ProposedClick:
    reads = 0

    def capture() -> np.ndarray:
        nonlocal reads
        reads += 1
        # One frozen frame selects a proposal, never stability. Independent observations
        # must agree before the caller can authorize the input.
        if reads > 3:
            raise SceneEvidenceUnconfirmed("生产返回没有从当前画面提出允许的点击")
        return frame

    class FrozenNavigator(Epic7Navigator):
        def observe(self, screen: np.ndarray) -> PageObservation:
            if screen is not frame:
                raise SceneEvidenceUnconfirmed("返回试点拟操作的截图已变化")
            return observation

    runtime = _PlanningRuntime(capture, _deny, swipe=_deny, wake=_deny, back=_deny, emit=lambda _: None)
    planner = FrozenNavigator(
        navigator.templates, runtime, template_root=template_root,
        sleep=lambda _: None, battle_content_pilot=False,
    )
    try:
        planner.return_home()
    except _ProposedClick as click:
        return click
    raise SceneEvidenceUnconfirmed("生产返回没有在当前页提出下一步点击")


def _checked_page(
    navigator: Epic7Navigator, guard: Epic7GlobalPopupGuard, raw: np.ndarray,
) -> tuple[PageObservation, np.ndarray]:
    foreground = guard.inspect_original(raw)
    if (foreground.status, foreground.reason) != ("not_covered", "unverified-foreground"):
        raise SceneEvidenceUnconfirmed("原图前景阻止返回试点")
    frame = frame_geometry.embed_render_frame(raw)
    if guard.legacy_navigation_is_blocked(frame) or find_season_commission_close(raw, content_render=raw):
        raise SceneEvidenceUnconfirmed("前景阻止返回试点")

    observation = navigator.observe(frame)
    page = observation.name
    blocker = navigator.observe_navigation_blocker_content(raw)
    if page in _BATTLE_PAGES:
        original = navigator.observe_battle_menu_anchors_content(raw).name
        accepted = blocker is None and original == page
    elif page == "quick_menu":
        accepted = blocker is not None and blocker.name == page
    elif page == "lobby":
        accepted = blocker is None and navigator.observe_lobby_anchors_content(raw) is not None
    else:
        accepted = False
    if not accepted:
        raise SceneEvidenceUnconfirmed("原图与完整判页未共同确认允许的返回页面")
    return observation, frame


def verify_battle_return(
    backend: str, window: Any, *, check_stop: Callable[[], None], settle: Callable[[], None],
) -> tuple[str, ...]:
    """Run two guarded clicks on a dedicated window/ADB instance and the same target."""
    if backend not in {"pc", "emulator"}:
        raise ValueError("unsupported backend")
    if backend == "pc":
        from auto_game_unified.core.pc_window import PC_INPUT_BACKGROUND

        window.set_capture_stop_check(check_stop)

    def check_ready() -> None:
        check_stop()
        if backend == "pc" and window.input_mode != PC_INPUT_BACKGROUND:
            raise SceneEvidenceUnconfirmed("返回试点要求 PC 后台通道")

    root = Path(__file__).resolve().parents[1] / "games/epic7/templates"
    template_root = resolve_template_dir(root, backend)
    guard = _complete_guard(backend, MODE_SPECS["expedition"])
    navigator = Epic7Navigator(
        build_navigation_templates(template_root), Runtime(_deny, _deny, emit=lambda _: None),
        template_root=template_root, battle_content_pilot=False,
    )
    unset = object()
    original_target = unset
    reached = []

    def capture():
        nonlocal original_target
        check_ready()
        frame, target, started = window._read_bound_content()
        if original_target is unset:
            original_target = target
        elif original_target != target:
            raise SceneEvidenceUnconfirmed("返回途中原窗口或设备已变化")
        return frame, target, started

    def send(frame, point):
        check_ready()
        if backend == "emulator":
            window.click_bound_content(frame, point, check_stop=check_stop)
        else:
            window.click_bound_content(frame, point)

    def review(first, second, *, expected, action):
        # Capture/identity/age are checked twice by the slot, even for identical
        # pixels. Only deterministic recognition of identical bytes can be reused.
        first_checked = _checked_page(navigator, guard, first)
        identical = np.array_equal(first, second)
        second_checked = first_checked if identical else _checked_page(navigator, guard, second)
        first_page, second_page = first_checked[0].name, second_checked[0].name
        if first_page != second_page or first_page not in expected:
            return None
        first_proposal = _propose(navigator, first_checked[1], first_checked[0], template_root)
        second_proposal = first_proposal if identical else _propose(
            navigator, second_checked[1], second_checked[0], template_root,
        )
        if (first_proposal.action != action or second_proposal.action != action
                or first_proposal.point != second_proposal.point):
            return None
        return frame_geometry.to_render_point(first_proposal.point)

    with matching_backend(backend):
        expected = _BATTLE_PAGES
        for action, destination in _RETURN_STEPS:
            arrival = window._bound_content.click_after_review(
                capture,
                lambda first, second, expected=expected, action=action: review(
                    first, second, expected=expected, action=action,
                ),
                send,
            )
            settle()
            pair = arrival()
            landed = [_checked_page(navigator, guard, item.rgb)[0].name for item in (pair.first, pair.second)]
            if landed != [destination, destination]:
                raise SceneEvidenceUnconfirmed("返回动作未确认到达预期页，不重试")
            reached.append(destination)
            expected = frozenset((destination,))
    return tuple(reached)
