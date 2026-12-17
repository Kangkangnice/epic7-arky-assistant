"""Fresh, one-use content snapshots; backend identity is checked again at dispatch."""

from dataclasses import dataclass
from time import perf_counter
from typing import Callable, Generic, TypeVar

import numpy as np

from .frame_geometry import require_render_frame
from .runtime import SceneEvidenceUnconfirmed


_Target = TypeVar("_Target")
_MAX_AGE_SECONDS = 5.0


@dataclass(frozen=True, slots=True, eq=False)
class BoundContentFrame:
    """Pixel evidence returned by the capture backend, never by route logic."""

    rgb: np.ndarray


@dataclass(frozen=True, slots=True, eq=False)
class ContentObservationPair:
    """Two fresh read-only captures of one target; neither is input authority."""

    first: BoundContentFrame
    second: BoundContentFrame


def _freeze_content(rgb: np.ndarray) -> BoundContentFrame:
    require_render_frame(rgb)
    return BoundContentFrame(np.frombuffer(rgb.tobytes(), dtype=np.uint8).reshape(rgb.shape))


def _check_frame_age(captured_at: float) -> None:
    if not 0 <= perf_counter() - captured_at <= _MAX_AGE_SECONDS:
        raise SceneEvidenceUnconfirmed("内容截图已过期")


def _read_same_target_pair(
    capture: Callable[[], tuple[np.ndarray, _Target, float]],
) -> tuple[ContentObservationPair, _Target, float]:
    """Compare backend-bound identities, not identical pixels or page labels."""
    rgb, first_target, first_started = capture()
    _check_frame_age(first_started)
    # Freeze now, because the backend may reuse the same buffer on its next capture.
    first = _freeze_content(rgb)
    rgb, second_target, second_started = capture()
    if second_started <= first_started or first_target != second_target:
        raise SceneEvidenceUnconfirmed("内容观察的目标已变化或未取得第二次抓图")
    second = _freeze_content(rgb)
    _check_frame_age(first_started)
    _check_frame_age(second_started)
    return ContentObservationPair(first, second), second_target, first_started


def observe_content_pair(
    capture: Callable[[], tuple[np.ndarray, _Target, float]],
) -> ContentObservationPair:
    """Two samples for inspection only; neither can be dispatched."""
    pair, _, _ = _read_same_target_pair(capture)
    return pair


class ContentFrameSlot(Generic[_Target]):
    """A per-backend single-use slot, not authorization to click an arbitrary page."""

    def __init__(self) -> None:
        self._pending: tuple[BoundContentFrame, _Target, float] | None = None
        self._generation = 0

    def clear(self) -> None:
        self._generation += 1
        self._pending = None

    def capture(self, rgb: np.ndarray, target: _Target, captured_at: float) -> BoundContentFrame:
        frame = _freeze_content(rgb)
        self._generation += 1
        self._pending = (frame, target, captured_at)
        return frame

    def click_after_review(
        self,
        capture: Callable[[], tuple[np.ndarray, _Target, float]],
        review: Callable[[np.ndarray, np.ndarray], tuple[int, int] | None],
        dispatch: Callable[[BoundContentFrame, tuple[int, int]], None],
    ) -> None:
        """Capture, review, then dispatch the exact second sample once.

        The caller must positively establish page and target evidence. A pair
        from the read-only API cannot be used here; review receives only pixels.
        """
        self.clear()
        generation = self._generation
        try:
            pair, target, first_started = _read_same_target_pair(capture)
            point = review(pair.first.rgb, pair.second.rgb)
            if point is None:
                raise SceneEvidenceUnconfirmed("两次原图未确认同一点击目标")
            if self._generation != generation:
                raise SceneEvidenceUnconfirmed("原图判定期间已有其他取图或输入操作")
            # Both observations must still be fresh at the actual send, not
            # just the second. No third capture can substitute for this frame.
            self.check_age(first_started)
            self._pending = (pair.second, target, first_started)
            dispatch(pair.second, point)
        finally:
            self.clear()

    def claim(self, frame: BoundContentFrame) -> tuple[_Target, float]:
        pending = self._pending
        self.clear()
        if pending is None or pending[0] is not frame:
            raise SceneEvidenceUnconfirmed("内容输入没有同一后端的新鲜截图")
        self.check_age(pending[2])
        return pending[1], pending[2]

    @staticmethod
    def check_age(captured_at: float) -> None:
        _check_frame_age(captured_at)
