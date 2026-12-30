"""Decision-frame and stop checks without any device."""
from types import SimpleNamespace

import numpy as np
import pytest

from auto_game_unified.tools.maa_control_probe import ControlProbe


@pytest.fixture
def rig():
    frame = np.full((1080, 1920, 3), [4, 30, 200], np.uint8)
    job = SimpleNamespace(job_id=1, done=True, succeeded=True, get=lambda: frame)
    state = SimpleNamespace(job=job, calls=[], stopped=False, target=tuple(range(10)))
    def send(*args):
        state.calls.append(args)
        return job
    controller = SimpleNamespace(set_screenshot_use_raw_size=lambda flag: flag,
                                 post_screencap=lambda: job, post_click=send,
                                 post_swipe=send, post_click_key=send)
    state.probe = ControlProbe(controller, lambda: state.target, lambda: state.stopped)
    state.rt = state.probe.runtime
    return state


def arm(rig):
    frame = rig.rt.capture()
    rig.rt.bind_operation_basis(frame)
    return frame


@pytest.mark.parametrize("field", "service serial transport boot package process task display window permission".split())
def test_change(rig, field):
    arm(rig)
    index = "service serial transport boot package process task display window permission".split().index(field)
    rig.target = rig.target[:index] + (None,) + rig.target[index + 1:]
    with pytest.raises(RuntimeError):
        rig.rt.back()
    assert not rig.calls


@pytest.mark.parametrize("bad", [
    np.zeros((1080, 1920, 3), np.uint8), np.ones((720, 1280, 3), np.uint8),
    np.ones((1080, 1920, 4), np.uint8), np.ones((1080, 1920, 3), np.float32),
    np.ones((1080, 1921, 3), np.uint8)[:, :1920],
])
def test_bad_frame(rig, bad):
    rig.job.get = lambda: bad
    with pytest.raises(ValueError):
        rig.rt.capture()


def test_failed_job_never_reads_cache(rig):
    arm(rig)
    rig.job.get = lambda: pytest.fail("stale cache")
    rig.job.succeeded = False
    with pytest.raises(RuntimeError):
        rig.rt.capture()
    with pytest.raises(RuntimeError):
        rig.rt.back()
    assert not rig.calls


def test_old_basis_and_duplicate(rig):
    arm(rig)
    rig.rt.capture()
    with pytest.raises(RuntimeError):
        rig.rt.back()
    assert not rig.calls


def test_unchanged_and_duplicate(rig):
    frame = arm(rig)
    assert tuple(frame[0, 0]) == (200, 30, 4)
    rig.rt.click((1800, 900), "probe")
    assert not rig.probe.confirm(lambda rgb: rgb[0, 0, 0] == 0)
    arm(rig)
    with pytest.raises(RuntimeError):
        rig.rt.click((1800, 900), "probe")
    assert rig.calls == [(1800, 900)]
    assert rig.probe.result == "unknown"


@pytest.mark.parametrize("mode", ["failure", "stop", "timeout"])
def test_swipe_uncertain(rig, mode, monkeypatch):
    arm(rig)
    if mode == "failure":
        rig.job.succeeded = False
    else:
        rig.job.done = False
        def wait(_):
            if mode == "stop":
                rig.stopped = True
            else:
                monkeypatch.setattr("auto_game_unified.tools.maa_control_probe.monotonic", lambda: 1e20)
        monkeypatch.setattr("auto_game_unified.tools.maa_control_probe.sleep", wait)
    with pytest.raises(RuntimeError):
        rig.rt.swipe((100, 900), (100, 300), 350, "probe")
    assert rig.probe.result == "unknown"
    rig.stopped = False
    with pytest.raises(RuntimeError):
        rig.rt.capture()
    assert rig.calls == [(100, 900, 100, 300, 350)]


def test_stop_during_capture(rig):
    def late():
        rig.stopped = True
        return np.full((1080, 1920, 3), [4, 30, 200], np.uint8)
    rig.job.get = late
    with pytest.raises(RuntimeError):
        arm(rig)
    assert not rig.calls




def test_rejected_submission(rig):
    arm(rig)
    rig.job.job_id = 0
    with pytest.raises(RuntimeError):
        rig.rt.back()
    assert rig.probe.result == "failed"


def test_expired_and_out_of_bounds(rig, monkeypatch):
    arm(rig)
    with pytest.raises(RuntimeError):
        rig.rt.click((1920, 1), "outside")
    monkeypatch.setattr("auto_game_unified.tools.maa_control_probe.monotonic", lambda: rig.probe.started + 1.8)
    with pytest.raises(RuntimeError):
        rig.rt.back()
    assert rig.probe.result == "unsent" and not rig.calls


def test_stop_between_validation_and_submit(rig):
    arm(rig)
    def validate():
        rig.stopped = True
        return rig.target
    rig.probe.identity = validate
    with pytest.raises(RuntimeError):
        rig.rt.back()
    assert not rig.calls


def test_stop_while_awaiting_arrival(rig):
    arm(rig)
    rig.rt.back()
    rig.stopped = True
    with pytest.raises(RuntimeError):
        rig.probe.confirm(lambda frame: True)
    assert rig.probe.result == "unknown" and rig.calls == [(4,)]


def test_timeout_never_authorizes_late_capture(rig, monkeypatch):
    rig.job.done = False
    def late(_):
        rig.job.done = True
        monkeypatch.setattr("auto_game_unified.tools.maa_control_probe.monotonic", lambda: 1e20)
    monkeypatch.setattr("auto_game_unified.tools.maa_control_probe.sleep", late)
    with pytest.raises(RuntimeError):
        arm(rig)
    with pytest.raises(RuntimeError):
        rig.rt.back()
    assert not rig.calls


def test_disconnect_while_reading_identity_is_terminal(rig):
    arm(rig)
    def disconnected():
        raise OSError("offline")
    rig.probe.identity = disconnected
    with pytest.raises(OSError):
        rig.rt.back()
    rig.probe.identity = lambda: rig.target
    with pytest.raises(RuntimeError):
        arm(rig)
    assert not rig.calls


def test_receipt_cannot_outlive_frame(rig, monkeypatch):
    arm(rig)
    rig.rt.back()
    def slow(_):
        monkeypatch.setattr("auto_game_unified.tools.maa_control_probe.monotonic", lambda: 1e20)
        return True
    with pytest.raises(RuntimeError):
        rig.probe.confirm(slow)
    assert rig.probe.result == "unknown"
