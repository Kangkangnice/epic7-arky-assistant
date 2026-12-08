"""The experimental replay observer registers decoded fixture pixels, not paths."""

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from auto_game_unified.tests.business_replay import RecordedFrame, ReplayFrames
from auto_game_unified.tools import vision_policy_replay as policy


def test_trial_registers_the_actual_lazy_frame_before_matching(monkeypatch):
    frame = np.arange(18, dtype=np.uint8).reshape(2, 3, 3)
    monkeypatch.setattr(RecordedFrame, "load", lambda self: frame.copy())
    registered = []
    original = policy.Trial.register_fixture

    def register(self, group, name, pixels):
        registered.append((group, name, pixels.copy()))
        return original(self, group, name, pixels)

    monkeypatch.setattr(policy.Trial, "register_fixture", register)
    plugin = policy.TrialPlugin(bounded=True)
    hook = plugin.pytest_runtest_call(SimpleNamespace(nodeid="sample"))
    next(hook)
    try:
        source = RecordedFrame(Path("fixtures/route/scene.png"))
        assert not registered
        actual = ReplayFrames().capture(source)
        assert np.array_equal(actual, frame)
        assert [(g, n) for g, n, _ in registered] == [("route", "scene")]
        assert np.array_equal(registered[0][2], actual)
    finally:
        with pytest.raises(StopIteration):
            next(hook)
    assert "sample" in plugin.reports
