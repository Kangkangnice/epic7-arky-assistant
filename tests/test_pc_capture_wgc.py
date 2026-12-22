"""Pure fake-callback tests; these do not claim WGC native compatibility."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from auto_game_unified.core.pc_capture_wgc import WgcCaptureError, WgcSession


class _FakeCapture:
    def __init__(self):
        self.control = MagicMock()
        self.control.is_finished.return_value = False
        self.handlers = {}

    def event(self, handler):
        self.handlers[handler.__name__] = handler
        return handler

    def start_free_threaded(self):
        return self.control

    def emit(self, timespan, array):
        self.handlers["on_frame_arrived"](
            SimpleNamespace(timespan=timespan, frame_buffer=array,
                            height=array.shape[0], width=array.shape[1]),
            None,
        )


def _session():
    native = _FakeCapture()
    factory = MagicMock(return_value=native)
    return WgcSession(123, factory), native, factory


def _wait_pending(session):
    with session._condition:
        assert session._condition.wait_for(lambda: session._pending, timeout=2)


def test_wgc_never_returns_pre_request_frame_on_timeout():
    session, native, factory = _session()
    with session:
        factory.assert_called_once_with(window_hwnd=123, cursor_capture=False)
        native.emit(10, np.zeros((2, 2, 4), dtype=np.uint8))
        with pytest.raises(WgcCaptureError, match="NO_NEW_FRAME"):
            session.read_after(-1, 0.01)
    native.control.stop.assert_called_once()


def test_wgc_discards_old_native_timestamps_and_owns_frame():
    session, native, _factory = _session()
    data = np.full((2, 2, 4), 7, dtype=np.uint8)
    with session, ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(session.read_after, 20, 2)
        _wait_pending(session)
        native.emit(19, data)
        assert not future.done()
        native.emit(20, data)
        assert not future.done()
        native.emit(21, data)
        frame = future.result(timeout=2)
        data[:] = 255
        assert frame.native_timespan == 21
        assert np.all(frame.bgra == 7)


def test_wgc_close_invalidates_pending_request():
    session, native, _factory = _session()
    with session, ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(session.read_after, -1, 2)
        _wait_pending(session)
        native.handlers["on_closed"]()
        with pytest.raises(WgcCaptureError, match="SESSION_LOST"):
            future.result(timeout=2)


def test_wgc_rejects_invalid_format():
    session, native, _factory = _session()
    with session, ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(session.read_after, -1, 2)
        _wait_pending(session)
        native.emit(1, np.zeros((2, 2, 3), dtype=np.uint8))
        with pytest.raises(WgcCaptureError, match="INVALID_FRAME_FORMAT"):
            future.result(timeout=2)


def test_wgc_client_crop_uses_visible_frame_origin_and_preserves_rgb():
    from auto_game_unified.core.pc_capture_wgc import client_rgb

    frame = np.zeros((1119, 1922, 4), np.uint8)
    frame[38, 1] = (11, 33, 66, 255)
    bounds = (433, 164, 2355, 1283)
    rgb = client_rgb(frame, bounds, (434, 202), (1920, 1080))
    assert rgb.shape == (1080, 1920, 3)
    assert tuple(rgb[0, 0]) == (66, 33, 11)
    with pytest.raises(WgcCaptureError):
        client_rgb(frame, (425, 164, 2363, 1291), (434, 202), (1920, 1080))
    with pytest.raises(WgcCaptureError):
        client_rgb(frame, bounds, (435, 205), (1920, 1080))


def test_wgc_rejects_queued_callback_but_accepts_identical_pixels_from_new_frame(monkeypatch):
    from auto_game_unified.core import pc_capture_wgc

    # Timestamps in the callback's queue and the native frame are separate:
    # an event which entered before the second request may still have a new
    # native timestamp, but cannot attest to that second capture.
    ticks = iter((100, 110, 200, 190, 210))
    monkeypatch.setattr(pc_capture_wgc, "perf_counter_ns", lambda: next(ticks))
    session, native, _factory = _session()
    pixels = np.full((2, 2, 4), 7, dtype=np.uint8)
    with session, ThreadPoolExecutor(max_workers=1) as executor:
        assert session.active
        first = executor.submit(session.read_after, -1, 2)
        _wait_pending(session)
        native.emit(10, pixels)
        first_frame = first.result(timeout=2)
        second = executor.submit(session.read_after, -1, 2)
        _wait_pending(session)
        native.emit(11, pixels)
        assert not second.done()
        native.emit(12, pixels)
        second_frame = second.result(timeout=2)
        assert second_frame.native_timespan == 12
        assert second_frame.sequence > first_frame.sequence
        assert np.array_equal(first_frame.bgra, second_frame.bgra)
    assert not session.active

@pytest.mark.parametrize("where", ["construct", "register", "native_start"])
def test_startup_failure_closes_unpublished_session_and_preserves_original(where):
    from auto_game_unified.core.pc_capture_wgc import WgcStartupError

    error = Exception("Windows API error (0xC000000D)")
    session, native, factory = _session()
    native.release = MagicMock()
    if where == "construct":
        factory.side_effect = error
    elif where == "register":
        native.event = MagicMock(side_effect=error)
    else:
        native.start_free_threaded = MagicMock(side_effect=error)
    with pytest.raises(WgcStartupError) as caught:
        session.start()
    assert caught.value.__cause__ is error
    assert caught.value.phase == where and caught.value.native_status == "0xC000000D"
    assert not session.active
    session.close()
    assert native.release.call_count == int(where != "construct")
    native.control.stop.assert_not_called()  # No control was returned.
    with pytest.raises(WgcCaptureError, match="SESSION_STATE"):
        session.start()


def test_close_callback_while_starting_releases_newly_returned_control_once():
    session, native, _factory = _session()
    native.release = MagicMock()
    def start():
        native.handlers["on_closed"]()
        return native.control
    native.start_free_threaded = start
    with pytest.raises(WgcCaptureError, match="SESSION_LOST"):
        session.start()
    session.close()
    native.control.stop.assert_called_once()
    native.release.assert_called_once()
    assert not session.active


@pytest.mark.parametrize(("errors", "passed", "starts"), [
    (["0xC000000D"], False, 1), (["0x80070005"], False, 1),
    (["unclassified"], False, 1), (["0x887A0005", "0x887A0007"], False, 2),
    (["0x887A0007", None], True, 2), (["0x887A0007", "no_frame"], False, 2),
])
def test_preflight_wgc_start_uses_bounded_recovery_and_a_real_fresh_frame(monkeypatch, errors, passed, starts):
    from auto_game_unified.core import pc_window
    from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment
    from auto_game_unified.desktop.preflight import preflight_failure_hint, run_preflight

    game = pc_window.Epic7PcWindow()
    rect = pc_window.WindowRect(0, 0, 1920, 1080)
    game._user32 = MagicMock()
    game._user32.SetThreadDpiAwarenessContext.return_value = 123
    game._sleep = MagicMock()
    game._find_window = MagicMock(return_value=10)
    game._content_owner = MagicMock(return_value=(123, 456, 7.0))
    game._validated_rect = game._rect = MagicMock(return_value=rect)
    game._wgc_bounds = MagicMock(return_value=(0, 0, 1920, 1080))
    game.ensure_render_size = MagicMock(return_value=SimpleNamespace(before=rect, after=rect))
    game.finish_window_probe = MagicMock()
    game._capture_foreground = MagicMock(side_effect=AssertionError("foreground not allowed"))
    captures = []
    delivery_threads = []
    def factory(hwnd):
        import threading
        n = _FakeCapture()
        n.release = MagicMock()
        s = WgcSession(hwnd, lambda **_kw: n)
        if (status := errors[len(captures)]) == "no_frame":
            s.read_after = MagicMock(side_effect=WgcCaptureError("NO_NEW_FRAME"))
        elif status is not None:
            n.start_free_threaded = MagicMock(side_effect=Exception(f"Windows API error ({status})"))
        else:
            def emit_requested():
                _wait_pending(s)
                a = np.full((1080, 1920, 4), 120, np.uint8)
                a[100:300, 200:500] = 230
                n.emit(77, a)
            worker = threading.Thread(target=emit_requested)
            worker.start()
            delivery_threads.append(worker)
        captures.append(n)
        return s
    monkeypatch.setattr(pc_window, "WgcSession", factory)
    trace = EnvironmentTrace("pc", "manual")
    with collect_environment(trace):
        report = run_preflight(window_backend="pc", platform_name="Windows", pc_window_factory=lambda: game)
    for worker in delivery_threads:
        worker.join(2)
    assert report.can_start is passed
    game.finish_window_probe.assert_called_once_with(passed=passed)
    assert len(captures) == starts
    assert all(n.release.call_count == 1 for n in captures)
    if not passed:
        assert report.error_code == ("ENV-CAP-001" if errors[-1] == "no_frame" else "ENV-CAP-005")
        if report.error_code == "ENV-CAP-005":
            assert "最小化" not in preflight_failure_hint(report.message, error_code=report.error_code)
    records = [e for e in trace.events if e["event"] == "pc_wgc_start" and e["result"] == "failed"]
    assert [e["attempt"] for e in records] == list(range(1, len(records) + 1))
    assert [e["native_status"] for e in records] == [
        c if c.startswith("0x") else None for c in errors if c is not None and c != "no_frame"
    ]
    assert len([e for e in trace.events if e["event"] == "pc_capture_attempt" and e["result"] == "frame"]) == int(passed)
    game._capture_foreground.assert_not_called()


def test_retry_refuses_same_hwnd_owned_by_a_restarted_process(monkeypatch):
    from auto_game_unified.core import pc_window
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed

    game = pc_window.Epic7PcWindow()
    game._sleep = MagicMock()
    game._find_window = MagicMock(return_value=10)
    game._validated_rect = MagicMock()
    game._content_owner = MagicMock(side_effect=[(8, 1, 0.5), (8, 1, 1.5)])
    native = _FakeCapture()
    native.start_free_threaded = MagicMock(side_effect=Exception("Windows API error (0x887A0005)"))
    monkeypatch.setattr(pc_window, "WgcSession", lambda hwnd: WgcSession(hwnd, lambda **_kw: native))
    with pytest.raises(SceneEvidenceUnconfirmed, match="窗口"):
        game._start_wgc(10)
    native.start_free_threaded.assert_called_once()
    assert game._wgc is None


def test_native_wrapper_drops_handle_reference_after_failed_start(monkeypatch):
    from auto_game_unified.core import pc_capture_wgc as wgc

    native_error = Exception("Capture session threw an exception: Graphics capture error: "
                             "Windows API error: 无法找到与此错误代码关联的文本。 (0xC000000D)")
    backend = _FakeCapture()
    backend.capture = SimpleNamespace(on_closed=backend.event)  # Mirrors the pinned wrapper/native cycle.
    backend.start_free_threaded = MagicMock(side_effect=native_error)
    module = SimpleNamespace(WindowsCapture=MagicMock(return_value=backend))
    monkeypatch.setattr(wgc.importlib.metadata, "version", lambda _: "2.0.1")
    monkeypatch.setattr(wgc.importlib, "import_module", lambda _: module)
    session = WgcSession(107)
    with pytest.raises(wgc.WgcStartupError) as caught:
        session.start()
    assert caught.value.native_status == "0xC000000D"
    assert caught.value.native_source
    assert backend.capture is None and not session.active
    backend.handlers["on_closed"]()
    backend.emit(99, np.ones((1, 1, 4), np.uint8))
    assert not session.active
    module.WindowsCapture.assert_called_once_with(window_hwnd=107, cursor_capture=False)
    backend.control.stop.assert_not_called()


def test_stop_during_recreate_wait_prevents_second_start(monkeypatch):
    from auto_game_unified.core import pc_window
    from auto_game_unified.core.runtime import ManualStop

    game = pc_window.Epic7PcWindow()
    game._content_owner = MagicMock(return_value=(1, 2, 3.0))
    game._wait_capture_retry = MagicMock(side_effect=ManualStop())
    native = _FakeCapture()
    native.start_free_threaded = MagicMock(side_effect=Exception("Windows API error (0x887A0007)"))
    monkeypatch.setattr(pc_window, "WgcSession", lambda hwnd: WgcSession(hwnd, lambda **_kw: native))
    with pytest.raises(ManualStop):
        game._start_wgc(42)
    native.start_free_threaded.assert_called_once()
    assert game._wgc_cleanup is None and game._wgc is None


def test_cleanup_error_invalidates_window_and_session_without_double_stopping():
    import weakref
    from auto_game_unified.core import pc_window

    session, native, _ = _session()
    native.release = MagicMock()
    session.start()
    game = pc_window.Epic7PcWindow()
    game._wgc = session
    game._wgc_cleanup = weakref.finalize(game, session.close)
    native.control.stop.side_effect = RuntimeError("stop failed")
    with pytest.raises(RuntimeError, match="stop failed"):
        game.close()
    game.close()
    session.close()
    assert game._wgc is None and game._wgc_cleanup is None and not session.active
    native.release.assert_called_once()
    native.control.stop.assert_called_once()
