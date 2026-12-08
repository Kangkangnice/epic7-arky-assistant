"""Recorded-frame business replay at the real Runtime window boundary.

Route tests declare frames and expected input. The harness validates action
order, coordinates, waiting stages, shared template reads and closeout without
substituting production navigation, state machines or business receipts.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import re

import cv2
import numpy as np
import pytest

from auto_game_unified import main
from auto_game_unified.core import matcher
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.tests.fixture_images import read_rgb_fixture


TEMPLATES = (main.ROOT / "games" / "epic7" / "templates").resolve()


class EndOfRecordedFrames(BaseException):
    """The next real transition has no recorded frame in this repository."""


@dataclass(frozen=True)
class InputEvent:
    kind: str
    action: str
    region: tuple[int, int, int, int] | None = None
    start: tuple[int, int] | None = None
    end: tuple[int, int] | None = None
    duration_ms: int | None = None


@dataclass(frozen=True)
class RecordedFrame:
    """Immutable fixture reference; pixels are loaded only when a stage needs them."""

    path: Path
    crop_to_reference: bool = True

    def load(self) -> np.ndarray:
        if os.environ.get("EPIC7_REPLAY_READONLY_SOURCE") == "1":
            return read_rgb_fixture(
                self.path, crop_to_reference=self.crop_to_reference, readonly=True,
            )
        return read_rgb_fixture(self.path, crop_to_reference=self.crop_to_reference)


def _validate_frame(frame: np.ndarray) -> None:
    assert frame.ndim == 3 and frame.shape[2] == 3


class ReplayFrames:
    """Keep one active decoded reference; the shared fixture LRU owns reuse."""

    def __init__(self):
        self._source: RecordedFrame | None = None
        self._frame: np.ndarray | None = None
        self._seen: set[RecordedFrame] = set()

    def capture(self, source: RecordedFrame | np.ndarray) -> np.ndarray:
        if isinstance(source, np.ndarray):
            self._source = None
            self._frame = None
            _validate_frame(source)
            return source.copy()
        if self._source != source or self._frame is None:
            self._source = None
            self._frame = None
            frame = source.load()
            _validate_frame(frame)
            self._frame = frame
            self._source = source
            self._seen.add(source)
        return self._frame.copy()

    def validate_unused(self, stages: tuple[Stage, ...]) -> None:
        # A terminal stage can be reached without another capture. Missing or
        # malformed declared input must still fail instead of being hidden.
        self._source = None
        self._frame = None
        for stage in stages:
            source = stage.frame
            if isinstance(source, RecordedFrame) and source not in self._seen:
                _validate_frame(source.load())
                self._seen.add(source)


@dataclass(frozen=True)
class Stage:
    name: str
    frame: RecordedFrame | np.ndarray
    events: tuple[InputEvent, ...] = ()
    # Waiting stages advance only after the declared capture count, never by input.
    wait_captures: int = 0


def run_replay(
    monkeypatch,
    tmp_path,
    route: str,
    stages: tuple[Stage, ...],
    *,
    backend: str,
    max_cycles=1,
    expect_closeout: bool = True,
    require_closeout_log: bool = False,
    verify_virtual_sleep: bool = False,
    strip_action_fingerprint: bool = False,
    capture_limit: int = 2500,
):
    # Recorded inputs use the shared fixture reader, independent of the
    # production template-read spy; synthetic arrays are checked immediately.
    frames = ReplayFrames()
    for stage in stages:
        if isinstance(stage.frame, np.ndarray):
            _validate_frame(stage.frame)
        assert not (stage.wait_captures and stage.events), (
            f"{route}: 等待型分段 {stage.name} 不许声明窗口输入"
        )

    logs: list[str] = []
    observed: list[tuple[str, str]] = []
    reads: list[Path] = []
    ticks = 0
    stage_index = 0
    event_index = 0
    waits: dict[str, int] = {}

    def capture() -> np.ndarray:
        nonlocal ticks, stage_index, event_index
        ticks += 1
        if stage_index >= len(stages):
            raise EndOfRecordedFrames(
                f"{route}: missing frame after {stages[-1].name}"
            )
        assert ticks < capture_limit, (
            f"{route}: replay stalled at {stages[stage_index].name}; "
            f"last logs={logs[-12:]}"
        )
        stage = stages[stage_index]
        frame = frames.capture(stage.frame)
        if stage.wait_captures:
            waits[stage.name] = waits.get(stage.name, 0) + 1
            if waits[stage.name] >= stage.wait_captures:
                stage_index += 1
                event_index = 0
        return frame

    def consume(kind: str, action: str, **payload) -> None:
        nonlocal stage_index, event_index
        if strip_action_fingerprint:
            action = action.split("#", 1)[0]
        if stage_index >= len(stages):
            raise EndOfRecordedFrames(
                f"{route}: unexpected {kind} {action} after {stages[-1].name}"
            )
        stage = stages[stage_index]
        if event_index >= len(stage.events):
            note = "等待型分段（合同=不点只等）" if stage.wait_captures else "终点页"
            pytest.fail(
                f"{route}: {note} {stage.name} 收到窗口输入 {kind}/{action}; "
                f"logs={logs[-8:]}"
            )
        expected = stage.events[event_index]
        assert (kind, action) == (expected.kind, expected.action), (
            f"{route}: action order mismatch on {stage.name}: "
            f"got {kind}/{action}, expected {expected.kind}/{expected.action}; "
            f"logs={logs[-20:]}"
        )
        if kind == "click":
            point = payload["point"]
            assert expected.region is not None
            left, top, right, bottom = expected.region
            assert left <= point[0] <= right and top <= point[1] <= bottom, (
                f"{route}: {action} clicked {point}, outside {expected.region} "
                f"on {stage.name}"
            )
        elif kind == "swipe":
            assert payload["start"] == expected.start
            assert payload["end"] == expected.end
            assert payload["duration_ms"] == expected.duration_ms
        observed.append((stage.name, action))
        event_index += 1
        if event_index == len(stage.events):
            stage_index += 1
            event_index = 0

    def action_from_log() -> str:
        match = re.search(r"动作=(\S+)", logs[-1])
        assert match is not None, logs[-1]
        return match.group(1)

    def click(point):
        consume("click", action_from_log(), point=point)

    def back():
        consume("back", action_from_log())

    def swipe(start, end, duration_ms):
        consume(
            "swipe", action_from_log(), start=start, end=end,
            duration_ms=duration_ms,
        )

    def wheel(point, notches):
        consume("wheel", action_from_log(), point=point, notches=notches)

    runtime = Runtime(
        capture=capture,
        click=click,
        back=back,
        swipe=swipe,
        wheel=wheel,
        emit=logs.append,
        monotonic=lambda: ticks / 4,
        diagnostic_dir=tmp_path,
    )
    monkeypatch.setattr(runtime, "_write_image", lambda path, frame: None)

    imread = cv2.imread

    def track_read(filename, *args, **kwargs):
        path = Path(filename).absolute()
        if path.is_relative_to(TEMPLATES):
            reads.append(path.relative_to(TEMPLATES))
        return imread(filename, *args, **kwargs)

    monkeypatch.setattr(cv2, "imread", track_read)
    monkeypatch.setattr(matcher, "_TEMPLATE_CACHE", {})
    monkeypatch.setattr(main, "_build_runtime", lambda *args, **kwargs: runtime)

    def virtual_sleep(_seconds: float) -> None:
        return None

    navigator_sleeps: list[object] = []
    if verify_virtual_sleep:
        real_navigator = main.Epic7Navigator

        class RecordingNavigator(real_navigator):  # type: ignore[misc, valid-type]
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                navigator_sleeps.append(self.sleep)

        monkeypatch.setattr(main, "Epic7Navigator", RecordingNavigator)

    spec = get_mode(route)
    result = main.run_mode(
        spec=spec,
        dry_run=False,
        max_cycles=max_cycles,
        start_state=spec.default_state,
        window_backend=backend,
        # 回放不花真实时间等待：虚拟时钟由帧数推进，sleep 不参与任何判断。
        sleep=virtual_sleep,
    )
    if verify_virtual_sleep:
        assert navigator_sleeps, f"{route}: no navigator was constructed"
        assert all(entry is virtual_sleep for entry in navigator_sleeps), (
            f"{route}: navigator did not receive the virtual sleep"
        )
    expected_index = len(stages) - (0 if stages[-1].events else 1)
    assert stage_index == expected_index, (
        f"{route}: replay stopped at {stages[stage_index].name}, "
        f"before all recorded inputs were consumed; result={result}; logs={logs[-20:]}"
    )
    assert reads, f"{route}: production read no templates"
    overlays = [
        path for path in reads
        if "pc" in {part.casefold() for part in path.parts}
    ]
    assert overlays == [], f"{route}: PC run read pc/ overlays: {overlays}"
    if expect_closeout:
        assert result.closeout_warning is None
    if require_closeout_log:
        assert any("收尾=已回到首页" in line for line in logs)
    frames.validate_unused(stages)
    return result, logs, observed, reads
