from enum import Enum
from typing import Callable

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.battle_supervisor import valid_game_frame, valid_game_frame_content
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.failure_history import operation_basis
from auto_game_unified.core.runtime import Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.core.supervisor import meaningful_change, meaningful_change_content
from auto_game_unified.games.epic7.battle_controls import (
    BattleControls,
    battle_scene_visible,
    battle_scene_visible_content,
    observe_battle_controls,
    observe_battle_controls_content,
)


_CANVAS_SIZE = frame_geometry.REFERENCE_SIZE[::-1]
_RENDER_TOP = frame_geometry.LEGACY_TOP
_RENDER_RIGHT = frame_geometry.RENDER_SIZE[0]


# 大厅观赏模式没有固定英雄背景；恢复条件为有效帧、相邻帧变化、无恢复否决。
# 实拍相邻帧平均差14~15。仅调用方在等大厅且页面未知时启用。
# 还需符合画布、非干跑及恢复权限约束，点击后由调用方验收大厅身份。


def _artwork_wake_veto(screen: np.ndarray) -> bool:
    """Keep the ordinary navigation wake's existing exclusion boundary.

    Bright edge artwork can occur on many pages. This veto limits recovery
    input only; it is neither a battle identity nor a skill-animation signal.
    """
    content = screen.shape == (frame_geometry.RENDER_SIZE[1], frame_geometry.RENDER_SIZE[0], 3)
    if not content and screen.shape[:2] != frame_geometry.REFERENCE_SIZE[::-1]:
        screen = cv2.resize(screen, frame_geometry.REFERENCE_SIZE, interpolation=cv2.INTER_AREA)

    def bright_ratio(region: tuple[int, int, int, int]) -> float:
        if content:
            roi = frame_geometry.render_roi_for_legacy_region(screen, region)
            if roi is None:
                raise ValueError("wake veto region has no game content")
            patch = roi.pixels
        else:
            patch = frame_geometry.crop_at_legacy_region(screen, region)
        hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
        bright = (hsv[:, :, 1] <= 60) & (hsv[:, :, 2] >= 160)
        return float(np.mean(bright))

    upper = bright_ratio((1780, 45, 140, 120))
    left = bright_ratio((0, 120, 140, 780))
    return left >= 0.12 and 0.08 <= upper <= 0.85


def is_lobby_spectator(
    screen: np.ndarray, previous: np.ndarray | None = None
) -> bool:
    """这一帧像不像「大厅观赏模式」——只做画面级判断，不认具体背景。

    ``previous`` 是相邻上一帧，用来确认立绘确实在动；首次调用传 None 时返回 False，
    等下一帧有了对比再说（宁可晚一帧，不在单帧上下结论）。
    """
    if not valid_game_frame(screen):
        return False
    if battle_scene_visible(screen) or _artwork_wake_veto(screen):
        return False
    return meaningful_change(previous, screen)


def _valid_render_canvas(screen: np.ndarray) -> bool:
    if screen.shape[:2] != _CANVAS_SIZE:
        return False
    return (
        float(np.mean(screen[:_RENDER_TOP])) <= 2.0
        and float(np.mean(screen[:, _RENDER_RIGHT:])) <= 2.0
    )


def _valid_content_shape(render: np.ndarray) -> bool:
    try:
        frame_geometry.require_render_frame(render)
    except ValueError:
        return False
    return True


class UnrecognizedScreen(RuntimeError):
    """The current mode cannot recognize the page required by its state."""


class UnknownPage(UnrecognizedScreen):
    """All route page candidates were rejected, not merely a missing control.

    A known page with an uncertain receipt, action point or value must continue
    to use its existing business error. Generic recovery is not a substitute
    for a complete page recognizer.
    """


class UnknownPopupRecovery:
    """One bounded recovery episode, strictly after route page recognition."""

    WAIT_SECONDS = 10.0
    RETRY_SECONDS = 5.0
    MAX_ATTEMPTS = 2

    def __init__(self, *, now: Callable[[], float], find_close, retain, click):
        self.now = now
        self.find_close = find_close
        self.retain = retain
        self.click = click
        self.reset()

    def reset(self) -> None:
        self._context: str | None = None
        self._started: float | None = None
        self._last_point: tuple[int, int] | None = None
        self._last_click: float | None = None
        self._attempts = 0

    def handle(self, screen: np.ndarray, *, context: str, eligible: bool) -> bool:
        """Return true only after a real, evidence-backed close was submitted."""
        if not eligible:
            self.reset()
            return False
        current = self.now()
        if context != self._context or self._started is None:
            self.reset()
            self._context, self._started = context, current
            return False
        if current - self._started < self.WAIT_SECONDS:
            return False
        if self._attempts >= self.MAX_ATTEMPTS:
            return False
        if self._last_click is not None and current - self._last_click < self.RETRY_SECONDS:
            return False
        point = self.find_close(screen)
        if point is None:
            self._last_point = None
            return False
        # Two independent, current UNKNOWN observations must agree on the close
        # location. No capture or business decision is made inside this helper.
        if self._last_point != point:
            self._last_point = point
            return False
        self._last_point = None
        if not self.retain(context, screen):
            return False
        self._attempts += 1
        self._last_click = current
        self.click(point, "dismiss-unknown-popup")
        return True


class UnknownPopupObserver:
    """Route-side wiring: recognize first, then consider a bounded recovery."""

    def __init__(self, runtime: Runtime, recovery_gate: RecoveryGate | None = None):
        self.runtime = runtime
        self.recovery_gate = recovery_gate
        self.recovery = UnknownPopupRecovery(
            now=lambda: runtime.now(),
            find_close=lambda screen: runtime.find_unknown_popup(screen),
            retain=lambda context, screen: runtime.retain_unknown_popup(context, screen),
            click=lambda point, action: runtime.click(
                point, action,
                **({"content_pixels": True} if runtime.raw_landscape_capture else {}),
            ),
        )

    def reset(self) -> None:
        self.recovery.reset()

    def handle(self, screen: np.ndarray, *, context: str) -> bool:
        runtime = self.runtime
        if (not isinstance(runtime, Runtime) or runtime.dry_run
                or (self.recovery_gate is not None and self.recovery_gate.locked)):
            self.reset()
            return False
        if runtime.raw_landscape_capture:
            eligible = (_valid_content_shape(screen) and valid_game_frame_content(screen)
                        and observe_battle_controls_content(
                            screen, dark_manual_corroboration=lambda: True,
                        ) is BattleControls.TRANSITION)
        else:
            eligible = (_valid_render_canvas(screen) and valid_game_frame(screen)
                        and observe_battle_controls(screen) is BattleControls.TRANSITION)
        with operation_basis(runtime, screen):
            return self.recovery.handle(screen, context=context, eligible=eligible)


class UnknownWakeResult(Enum):
    WAITING = "waiting"
    SKIPPED = "skipped"
    EXHAUSTED = "exhausted"
    # 普通未知画面只观察并留证，不授权任何输入。


class SpectatorWakeResult(Enum):
    SKIPPED = "skipped"     # 上下文不对 / 干跑 / 锁定 / 判据没过 —— 不点
    WAITING = "waiting"     # 还在攒「确实在动」的两帧证据，下一帧再看
    CLICKED = "clicked"     # 刚点了一次中心，交还调用方重新认页面
    EXHAUSTED = "exhausted"  # 点满次数仍未恢复 UI —— 不再点，交上层超时收尾


class LobbySpectatorWake:
    """在等大厅上下文内有界唤醒可能的观赏模式。

    有效画布、恢复权限、非干跑及相邻帧证据全部通过才点击安全区。
    最多两次；调用方重新识别大厅才算成功，不以点击发出作为成功。
    """

    # 安全区：1920×1080 原图内容坐标下落在角色立绘中央、没有任何按钮；
    # 与远征唤醒的实际落点一致，旧归档只在发送前转换。
    CENTER = (1000, 548)
    MAX_ATTEMPTS = 2  # 与远征 wake-campfire-ui 一致

    def __init__(
        self,
        runtime: Runtime,
        *,
        recovery_gate: RecoveryGate | None = None,
        max_attempts: int = MAX_ATTEMPTS,
    ) -> None:
        self.runtime = runtime
        self.recovery_gate = recovery_gate
        self.max_attempts = max_attempts
        self.reset()

    def reset(self) -> None:
        self._context: str | None = None
        self._previous: np.ndarray | None = None
        self._attempts = 0

    def handle(self, screen: np.ndarray, *, context: str) -> SpectatorWakeResult:
        """每帧调一次；``context`` 非约定的等大厅字面量时直接跳过。"""
        if context != "等大厅":
            return SpectatorWakeResult.SKIPPED
        if context != self._context:
            self.reset()
            self._context = context

        content = getattr(self.runtime, "raw_landscape_capture", False) is True
        eligible = _valid_content_shape if content else _valid_render_canvas
        if (
            self.runtime.dry_run
            or (self.recovery_gate is not None and self.recovery_gate.locked)
            or not eligible(screen)
        ):
            return SpectatorWakeResult.SKIPPED

        if self._attempts >= self.max_attempts:
            return SpectatorWakeResult.EXHAUSTED

        if content:
            # A dark manual layout is a veto for recovery, not proof of a battle
            # state and never a reason to interact with a battle control.
            if (
                not valid_game_frame_content(screen)
                or observe_battle_controls_content(
                    screen, dark_manual_corroboration=lambda: True,
                ) is not BattleControls.TRANSITION
                or battle_scene_visible_content(screen)
                or _artwork_wake_veto(screen)
            ):
                self._previous = None
                return SpectatorWakeResult.SKIPPED
            is_spectator = meaningful_change_content(self._previous, screen)
        else:
            is_spectator = is_lobby_spectator(screen, self._previous)
        self._previous = screen.copy()
        if not is_spectator:
            return SpectatorWakeResult.WAITING

        self._attempts += 1
        # 诊断目录未配置时不能让兜底点击一起失败（与 UnknownScreenWake 同口径）。
        if self.runtime.diagnostic_dir is not None:
            self.runtime.save_diagnostic(
                f"lobby_spectator_before_click_{self._attempts}", screen
            )
        point = self.CENTER if content else frame_geometry.to_legacy_point(self.CENTER)
        if point is None:
            raise SceneEvidenceUnconfirmed("观赏模式唤醒点超出游戏内容")
        self.runtime.click(point, "唤醒大厅观赏模式", **({"content_pixels": True} if content else {}))
        self.runtime.log(
            f"页面=大厅观赏模式 状态=点击中心安全区退出展示 "
            f"次数={self._attempts}/{self.max_attempts} 坐标={point} "
            "说明=点完将重新认页面，认出大厅才算成功"
        )
        return SpectatorWakeResult.CLICKED


class UnknownScreenWake:
    """未知画面只观察、不输入。

    动画帧有界等待；静止仍未知或超过等待上限时留证并交上层处理。
    """

    def __init__(
        self,
        runtime: Runtime,
        *,
        recovery_gate: RecoveryGate | None = None,
        max_waiting_frames: int = 15,
    ) -> None:
        self.runtime = runtime
        self.recovery_gate = recovery_gate
        # 带动画的页面（如英雄详情立绘）画面永远在变，若无限等待 WAITING
        # 会卡死上层循环；超过该帧数按未知画面交给上层按超时收尾。
        self.max_waiting_frames = max_waiting_frames
        self.reset()

    def reset(self) -> None:
        self._context: str | None = None
        self._content = False
        self._previous: np.ndarray | None = None
        self._waiting_frames = 0
        self._exhausted_reported = False

    def handle(self, screen: np.ndarray, *, context: str) -> UnknownWakeResult:
        """Use the explicit Runtime capture contract, never infer it from frame size."""
        if getattr(self.runtime, "raw_landscape_capture", False) is True:
            return self.handle_content(screen, context=context)
        return self._handle(
            screen, context=context, content=False, eligible=_valid_render_canvas,
            valid=valid_game_frame, controls=observe_battle_controls, change=meaningful_change,
        )

    def handle_content(self, render: np.ndarray, *, context: str) -> UnknownWakeResult:
        """Observe an original RGB capture; never grant recovery input permission."""
        return self._handle(
            render, context=context, content=True, eligible=_valid_content_shape,
            valid=valid_game_frame_content, controls=observe_battle_controls_content,
            change=meaningful_change_content,
        )

    def _handle(
        self, screen: np.ndarray, *, context: str, content: bool,
        eligible: Callable[[np.ndarray], bool], valid: Callable[[np.ndarray], bool],
        controls: Callable[[np.ndarray], BattleControls],
        change: Callable[[np.ndarray | None, np.ndarray], bool],
    ) -> UnknownWakeResult:
        if context != self._context or content != self._content:
            self.reset()
            self._context = context
            self._content = content

        if (
            self.runtime.dry_run
            or (self.recovery_gate is not None and self.recovery_gate.locked)
            or not eligible(screen)
            or not valid(screen)
            or controls(screen) is not BattleControls.TRANSITION
        ):
            self._previous = None
            self._waiting_frames = 0
            return UnknownWakeResult.SKIPPED

        if self._previous is None:
            self._previous = screen.copy()
            return self._waiting(screen)

        if self._previous.shape != screen.shape or change(self._previous, screen):
            self._previous = screen.copy()
            return self._waiting(screen)

        # 静止仍未知时只留证；保持耗尽状态，直至上层换页或显式 reset。
        if not self._exhausted_reported:
            self._save_diagnostic("unknown_screen_unresolved", screen)
            self.runtime.log(
                f"页面={context} 状态=相邻画面未检测到明显变化，仍未识别页面 "
                "动作=不点任何地方，交给上层超时收尾"
            )
            self._exhausted_reported = True
        return UnknownWakeResult.EXHAUSTED

    def _waiting(self, screen: np.ndarray) -> UnknownWakeResult:
        """画面仍在变化：先等待稳定，超过上限则放弃等待（页面本身带动画）。

        EXHAUSTED 后保持状态不重置，让上层一直报 EXHAUSTED，由上层按超时收尾。
        """
        self._waiting_frames += 1
        if self._waiting_frames < self.max_waiting_frames:
            return UnknownWakeResult.WAITING
        if not self._exhausted_reported:
            self._save_diagnostic("unknown_animated_page", screen)
            self.runtime.log(
                f"页面={self._context} 未知画面等待达到{self.max_waiting_frames}帧 "
                "动作=交给上层按超时收尾"
            )
            self._exhausted_reported = True
        return UnknownWakeResult.EXHAUSTED

    def _save_diagnostic(self, label: str, screen: np.ndarray) -> None:
        if self.runtime.diagnostic_dir is not None:
            self.runtime.save_diagnostic(label, screen)
