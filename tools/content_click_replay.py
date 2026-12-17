"""Read-only replay of a content-coordinate click; no live input API."""
from dataclasses import dataclass
import math
from time import monotonic as default_monotonic
from typing import Callable

import numpy as np

from auto_game_unified.core.frame_geometry import is_content_point, require_render_frame
from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed


@dataclass(frozen=True, slots=True)
class ContentReplayFrame:
    """An archived content frame, not a live input credential.

    The replay source assigns a target ID and strictly increasing sample sequence.
    """

    target: str
    sequence: int
    rgb: np.ndarray


@dataclass(frozen=True, slots=True)
class ContentReplayClick:
    """Only a recorded result of the offline click simulation."""

    page: str
    point: tuple[int, int]


def replay_content_click(
    capture: Callable[[], ContentReplayFrame],
    locate: Callable[[np.ndarray], ContentReplayClick | None],
    *,
    target: str,
    page: str,
    max_age_seconds: float,
    monotonic: Callable[[], float] = default_monotonic,
    check_stop: Callable[[], None] | None = None,
) -> ContentReplayClick:
    """Simulate one content click; reobserve page and point before recording it.

    This deliberately has no effectful input callback. Live input needs a backend
    that binds the capture identity to dispatch on the same target.
    """
    if not math.isfinite(max_age_seconds) or max_age_seconds <= 0:
        raise ValueError("content replay freshness budget must be positive and finite")
    if not target or not page:
        raise ValueError("content replay requires target and page identities")

    def stop_if_requested() -> None:
        if check_stop is not None:
            check_stop()

    def read(previous_sequence: int) -> tuple[ContentReplayFrame, ContentReplayClick]:
        stop_if_requested()
        sample = capture()
        stop_if_requested()
        if not isinstance(sample, ContentReplayFrame) or sample.target != target:
            raise SceneEvidenceUnconfirmed("内容回放帧不属于预期目标或坐标域")
        if type(sample.sequence) is not int or sample.sequence <= previous_sequence:
            raise SceneEvidenceUnconfirmed("内容回放未取得更新的帧")
        try:
            require_render_frame(sample.rgb)
        except (AttributeError, ValueError) as error:
            raise SceneEvidenceUnconfirmed("内容回放帧尺寸或类型不符") from error
        # Bytes isolate the reader from mutation of a borrowed/reused capture buffer.
        immutable_rgb = np.frombuffer(sample.rgb.tobytes(), dtype=np.uint8).reshape(sample.rgb.shape)
        hit = locate(immutable_rgb)
        if not isinstance(hit, ContentReplayClick) or hit.page != page:
            raise SceneEvidenceUnconfirmed("内容回放未确认预期页面")
        if not is_content_point(hit.point):
            raise SceneEvidenceUnconfirmed("内容回放点击点超出游戏范围")
        return sample, hit

    started = monotonic()
    initial, hit = read(-1)
    _, confirmed = read(initial.sequence)
    stop_if_requested()
    if not 0 <= monotonic() - started <= max_age_seconds:
        raise SceneEvidenceUnconfirmed("内容回放证据已经过时")
    if confirmed != hit:
        raise SceneEvidenceUnconfirmed("内容回放第二帧的点击点已变化")
    return confirmed
