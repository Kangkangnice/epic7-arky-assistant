"""The replay source boundary stays lazy, bounded and mutation-isolated."""

from pathlib import Path
import weakref

import numpy as np
import pytest

from auto_game_unified.tests.business_replay import RecordedFrame, ReplayFrames, Stage


def test_replay_retains_only_current_source_and_copies_each_capture(monkeypatch):
    calls = []
    refs = []

    def load(source):
        calls.append(source.path.name)
        frame = np.full((2, 3, 3), len(calls), dtype=np.uint8)
        refs.append(weakref.ref(frame))
        return frame

    monkeypatch.setattr(RecordedFrame, "load", load)
    first = RecordedFrame(Path("first.png"))
    second = RecordedFrame(Path("second.png"), crop_to_reference=False)
    stages = (Stage("first", first), Stage("second", second))
    frames = ReplayFrames()
    assert calls == []
    capture = frames.capture(stages[0].frame)
    capture[:] = 0
    assert np.all(frames.capture(first) == 1)
    assert calls == ["first.png"]
    assert np.all(frames.capture(second) == 2)
    assert calls == ["first.png", "second.png"]
    assert refs[0]() is None
    frames.validate_unused(stages)
    assert refs[1]() is None
    assert calls == ["first.png", "second.png"]


def test_unused_declared_terminal_frame_is_not_silently_ignored(monkeypatch):
    first = RecordedFrame(Path("first.png"))
    missing = RecordedFrame(Path("missing.png"))

    def load(source):
        if source == missing:
            raise FileNotFoundError(source.path)
        return np.zeros((2, 3, 3), dtype=np.uint8)

    monkeypatch.setattr(RecordedFrame, "load", load)
    frames = ReplayFrames()
    frames.capture(first)
    with pytest.raises(FileNotFoundError):
        frames.validate_unused((Stage("first", first), Stage("terminal", missing)))


def test_recorded_frame_passes_original_canvas_policy(monkeypatch):
    calls = []
    monkeypatch.delenv("EPIC7_REPLAY_READONLY_SOURCE", raising=False)

    def read(path, *, crop_to_reference):
        calls.append((path, crop_to_reference))
        return np.zeros((1, 1, 3), dtype=np.uint8)

    monkeypatch.setattr("auto_game_unified.tests.business_replay.read_rgb_fixture", read)
    path = Path("sample.png")
    RecordedFrame(path).load()
    RecordedFrame(path, crop_to_reference=False).load()
    assert calls == [(path, True), (path, False)]


def test_invalid_frame_is_rejected(monkeypatch):
    monkeypatch.setattr(RecordedFrame, "load", lambda self: np.zeros((2, 3)))
    with pytest.raises(AssertionError):
        ReplayFrames().capture(RecordedFrame(Path("invalid.png")))


def test_readonly_replay_only_borrows_internal_source(monkeypatch, tmp_path):
    from PIL import Image
    from auto_game_unified.tests.fixture_images import FixtureImageCache

    path = tmp_path / "frame.png"
    Image.new("RGB", (3, 2), (1, 2, 3)).save(path)
    cache = FixtureImageCache(tmp_path, 1024)
    monkeypatch.setenv("EPIC7_REPLAY_READONLY_SOURCE", "1")
    monkeypatch.setattr("auto_game_unified.tests.business_replay.read_rgb_fixture",
                        cache.read_rgb_fixture)
    source = RecordedFrame(path)
    assert not source.load().flags.writeable
    frames = ReplayFrames()
    captured = frames.capture(source)
    assert captured.flags.writeable
    captured[:] = 0
    assert frames.capture(source)[0, 0].tolist() == [1, 2, 3]
