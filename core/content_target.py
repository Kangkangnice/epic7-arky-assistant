"""Fresh, one-use content snapshots; backend identity is checked again at dispatch."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from time import perf_counter
from typing import Callable, Generic, TypeVar
from weakref import ReferenceType, ref

import numpy as np

from .frame_geometry import require_render_frame
from .runtime import SceneEvidenceUnconfirmed


_Target = TypeVar("_Target")
_Decision = TypeVar("_Decision")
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
        self._task_stop: Callable[[], None] | None = None
        self._source: tuple[_Target, float] | None = None
        self._frame_ref: ReferenceType[np.ndarray] | None = None
        # The enclosing operation owns this expectation, even across a capture.
        self._expected_frame: ReferenceType[np.ndarray] | None = None

    def clear(self) -> None:
        self.discard_review()
        self._source = None
        self._frame_ref = None

    def expect_source(self, frame: np.ndarray | None) -> None:
        """Bind the exact decision frame; a newer capture cannot authorize a stale action."""
        self._expected_frame = ref(frame) if frame is not None else None

    def discard_review(self) -> None:
        """Even an invalid input attempt supersedes any explicit one-use review."""
        self._generation += 1
        self._pending = None

    def bind_task(self, check_stop: Callable[[], None]) -> None:
        self.clear()
        self._task_stop = check_stop

    @property
    def task_bound(self) -> bool:
        return self._task_stop is not None

    def begin_legacy_input(self) -> None:
        self.clear()
        if self.task_bound:
            raise SceneEvidenceUnconfirmed("任务输入必须经过原图目标核验")

    def record_source(
        self, target: _Target, started: float, frame: np.ndarray | None = None,
    ) -> None:
        self._source = (target, started)
        self._frame_ref = ref(frame) if frame is not None else None

    @contextmanager
    def task_action(self) -> Iterator[tuple[_Target, Callable[[], None]] | None]:
        """Each action rechecks the source. A double tap shares only identity and age."""
        source = self._source
        frame_ref = self._frame_ref
        expected = self._expected_frame
        self.clear()
        stop = self._task_stop
        if stop is None:
            yield None
            return
        if source is None:
            raise SceneEvidenceUnconfirmed("没有可用的任务截图，请重新判页")
        if expected is not None and (frame_ref is None or expected() is None or expected() is not frame_ref()):
            raise SceneEvidenceUnconfirmed("动作依据不是当前授权截图，请重新判页")
        target, started = source
        generation = self._generation

        def check() -> None:
            stop()
            if generation != self._generation:
                raise SceneEvidenceUnconfirmed("输入期间已有其他取图或输入操作")
            self.check_age(started)

        check()
        yield target, check
        # Do not rearm after a partial send, failed check or intervening capture.
        if generation == self._generation:
            self._source = source
            self._frame_ref = frame_ref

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
    ) -> Callable[[], ContentObservationPair]:
        """Capture, review, then dispatch the exact second sample once.

        The caller must positively establish page and target evidence. A pair
        from the read-only API cannot be used here; review receives only pixels.
        The returned one-use reader can only observe the original dispatch target.
        """
        return self._dispatch_after_review(
            capture, review, dispatch, refusal="两次原图未确认同一点击目标", action="点击",
        )

    def back_after_review(
        self,
        capture: Callable[[], tuple[np.ndarray, _Target, float]],
        review: Callable[[np.ndarray, np.ndarray], bool],
        dispatch: Callable[[BoundContentFrame], None],
    ) -> Callable[[], ContentObservationPair]:
        """Send one Back only if the caller positively permits it on both frames."""
        def authorize(first: np.ndarray, second: np.ndarray) -> bool | None:
            return True if review(first, second) is True else None

        def send_back(frame: BoundContentFrame, _approved: bool) -> None:
            dispatch(frame)

        return self._dispatch_after_review(
            capture, authorize, send_back, refusal="两次原图未确认可以返回", action="返回",
        )

    def _dispatch_after_review(
        self,
        capture: Callable[[], tuple[np.ndarray, _Target, float]],
        review: Callable[[np.ndarray, np.ndarray], _Decision | None],
        dispatch: Callable[[BoundContentFrame, _Decision], None],
        *,
        refusal: str,
        action: str,
    ) -> Callable[[], ContentObservationPair]:
        self.clear()
        generation = self._generation
        try:
            pair, target, first_started = _read_same_target_pair(capture)
            decision = review(pair.first.rgb, pair.second.rgb)
            if decision is None:
                raise SceneEvidenceUnconfirmed(refusal)
            if self._generation != generation:
                raise SceneEvidenceUnconfirmed("原图判定期间已有其他取图或输入操作")
            # Both observations must still be fresh at the actual send, not
            # just the second. No third capture can substitute for this frame.
            self.check_age(first_started)
            self._pending = (pair.second, target, first_started)
            dispatch(pair.second, decision)
        finally:
            self.clear()

        dispatched_generation = self._generation

        def observe_arrival() -> ContentObservationPair:
            if self._generation != dispatched_generation:
                raise SceneEvidenceUnconfirmed("到达验证已失效：此后已有其他取图或输入")
            # Consume before reading, even when the capture fails. This is
            # observation only; samples from a different target are rejected.
            self.clear()
            arrival_generation = self._generation

            def capture_same_target() -> tuple[np.ndarray, _Target, float]:
                rgb, observed_target, started = capture()
                if observed_target != target:
                    raise SceneEvidenceUnconfirmed(f"到达验证的原{action}目标已变化")
                return rgb, observed_target, started

            arrival, _, _ = _read_same_target_pair(capture_same_target)
            if self._generation != arrival_generation:
                raise SceneEvidenceUnconfirmed("到达验证期间已有其他取图或输入")
            return arrival

        return observe_arrival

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
