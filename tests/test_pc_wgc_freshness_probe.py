from collections import deque

import numpy as np
import pytest

from auto_game_unified.core.pc_capture_wgc import WgcCaptureError, WgcFrame
from auto_game_unified.core.pc_wgc_freshness_probe import FreshFrameProbe


class _Clock:
    ns_ticks = 1000
    elapsed = 0.0

    def source(self):
        return self.ns_ticks

    def monotonic(self):
        return self.elapsed


class _Session:
    def __init__(self, clock, *frames):
        self.clock = clock
        self.frames = deque(frames)
        self.requests = []
        self.closed = 0

    def read_after(self, minimum_timespan, timeout):
        self.requests.append((minimum_timespan, timeout))
        if not self.frames:
            self.clock.elapsed += timeout
            raise WgcCaptureError("NO_NEW_FRAME")
        value = self.frames.popleft()
        if isinstance(value, Exception):
            raise value
        return WgcFrame(np.zeros((1, 1, 4), dtype=np.uint8), value, 1, 0)

    def close(self):
        self.closed += 1


def _open(*sessions):
    pending = deque(sessions)
    return pending.popleft


def _probe(clock, *sessions):
    return FreshFrameProbe(
        _open(*sessions), clock.source, max_age_ticks=20,
        monotonic_now=clock.monotonic,
    )


def test_rejects_pre_input_boundary_old_and_future_frames():
    clock = _Clock()
    session = _Session(clock, 970, 975, 977, 1001, 995)
    with _probe(clock, session) as probe:
        frame = probe.read(after_input_ticks=975, timeout=1, initial_wait=0.2)
        assert frame.native_timespan == 995
        assert [request[0] for request in session.requests] == [975] * 5
        assert probe.rebuilds == 0
    assert session.closed == 1


def test_normal_static_content_can_have_a_fresh_timestamp():
    clock = _Clock()
    session = _Session(clock, 992, 993)
    with _probe(clock, session) as probe:
        one = probe.read(after_input_ticks=991, timeout=1, initial_wait=0.2)
        two = probe.read(after_input_ticks=991, timeout=1, initial_wait=0.2)
    assert np.array_equal(one.bgra, two.bgra)
    assert one.native_timespan < two.native_timespan
    assert session.requests[-1][0] == 992


def test_move_timeout_rebuilds_once_with_remaining_budget():
    clock = _Clock()
    first, replacement = _Session(clock), _Session(clock, 995)
    with _probe(clock, first, replacement) as probe:
        frame = probe.read(
            after_input_ticks=991, timeout=1, initial_wait=0.25, expect_change=True,
        )
        assert frame.native_timespan == 995
        assert probe.rebuilds == 1
        assert first.requests == [(991, 0.25)]
        assert replacement.requests == [(991, 0.75)]
    assert first.closed == replacement.closed == 1


def test_static_timeout_does_not_rebuild():
    clock = _Clock()
    session = _Session(clock)
    with _probe(clock, session) as probe:
        with pytest.raises(WgcCaptureError, match="NO_FRESH_FRAME"):
            probe.read(after_input_ticks=990, timeout=1, initial_wait=0.2)
        assert probe.rebuilds == 0
        assert session.requests == [(990, 1.0)]


def test_failed_rebuild_cannot_extend_request_or_reset_quota():
    clock = _Clock()
    first, second = _Session(clock), _Session(clock)
    with _probe(clock, first, second) as probe:
        with pytest.raises(WgcCaptureError, match="NO_FRESH_FRAME"):
            probe.read(after_input_ticks=990, timeout=1, initial_wait=0.2, expect_change=True)
        assert clock.elapsed == 1.0
        with pytest.raises(WgcCaptureError, match="NO_FRESH_FRAME"):
            probe.read(after_input_ticks=990, timeout=1, initial_wait=0.2, expect_change=True)
        assert probe.rebuilds == 1


def test_format_failure_never_rebuilds_or_returns_cache():
    clock = _Clock()
    session = _Session(clock, WgcCaptureError("INVALID_FRAME_FORMAT"))
    with _probe(clock, session) as probe:
        with pytest.raises(WgcCaptureError, match="INVALID_FRAME_FORMAT"):
            probe.read(after_input_ticks=990, timeout=1, initial_wait=0.2, expect_change=True)
        assert probe.rebuilds == 0


def test_closed_probe_cannot_open_a_new_session():
    clock = _Clock()
    with _probe(clock) as probe:
        pass
    with pytest.raises(WgcCaptureError, match="PROBE_CLOSED"):
        probe.read(after_input_ticks=990, timeout=1, initial_wait=0.2)
