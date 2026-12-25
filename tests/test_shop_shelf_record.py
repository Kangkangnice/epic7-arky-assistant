"""Read-only shelf capture contract: no dispatch and no inferred endpoints."""
from io import BytesIO
import hashlib
import sys
from types import SimpleNamespace

import numpy as np
from PIL import Image
import pytest

from auto_game_unified.tools import shop_shelf_record as record


class Clock:
    def __init__(self):
        self.time = 100.

    def now(self):
        return self.time

    def wait(self, seconds):
        self.time += seconds


def _run(reader, clock):
    rows, files = [], {}

    def save(name, data):
        assert name not in files
        files[name] = data

    complete = record.record_sequence(
        reader, rows.append, save, duration=1., interval=.25,
        backend="emulator", now=clock.now, wait=clock.wait,
    )
    return complete, rows, files


@pytest.fixture
def frame():
    rgb = np.empty((1080, 1920, 3), dtype=np.uint8)
    rgb[:] = [31, 79, 211]
    return rgb


def test_all_frames_lossless_even_when_pixels_identical(frame):
    clock = Clock()
    complete, rows, files = _run(lambda: (frame, ("device", 1), clock.now()), clock)
    assert complete
    assert len(files) == 4
    captures = rows[1:-1]
    assert [r["started_s"] for r in captures] == [0., .25, .5, .75]
    assert rows[-1]["max_sample_gap_s"] == .25
    assert rows[-1]["endpoint"] == "not_evaluated"
    for row in captures:
        data = files[row["file"]]
        assert row["sha256"] == hashlib.sha256(data).hexdigest()
        assert np.array_equal(np.array(Image.open(BytesIO(data))), frame)


@pytest.mark.parametrize("change", ["target", "clock", "shape", "failure", "interrupt", "age"])
def test_discontinuity_stops_without_saving_invalid_frame(frame, change):
    clock = Clock()
    calls = 0

    def read():
        nonlocal calls
        calls += 1
        start = clock.now()
        if calls == 1:
            return frame, "target", start
        if change == "target":
            return frame, "different", start
        if change == "clock":
            return frame, "target", 100.
        if change == "shape":
            return frame[:300], "target", start
        if change == "failure":
            raise RuntimeError("read failure")
        if change == "interrupt":
            raise KeyboardInterrupt
        clock.wait(5.1)
        return frame, "target", start

    complete, rows, files = _run(read, clock)
    assert not complete and calls == 2
    assert len(files) == 1
    assert rows[-1]["failure"]
    assert rows[-1]["endpoint"] == "not_evaluated"


@pytest.mark.parametrize("backend, module, classname", [
    ("pc", "auto_game_unified.core.pc_window", "Epic7PcWindow"),
    ("emulator", "auto_game_unified.core.window", "Epic7Window"),
])
def test_backend_factory_only_returns_read_method(monkeypatch, backend, module, classname, frame):
    class Window:
        _user32 = SimpleNamespace(IsIconic=lambda _hwnd: True)

        def _read_bound_content(self):
            return frame, "identity", 100.

        def __getattr__(self, name):
            raise AssertionError(f"unexpected action: {name}")

    monkeypatch.setitem(sys.modules, module, SimpleNamespace(**{classname: Window}))
    reader = record._capture_reader(backend)
    assert reader()[1:] == ("identity", 100.)
    if backend == "pc":
        reader.__self__._user32 = SimpleNamespace(IsIconic=lambda _hwnd: False)
        reader.__self__._restore_if_minimized(123)
        reader.__self__._user32 = SimpleNamespace(IsIconic=lambda _hwnd: True)
        with pytest.raises(RuntimeError, match="minimized"):
            reader.__self__._restore_if_minimized(123)
