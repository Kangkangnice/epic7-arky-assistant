"""Read-only fixed-point preview and target-pinned dispatch tests."""

from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest


def test_pc_fixed_point_allows_same_client_translation_but_not_owner_change(monkeypatch):
    from auto_game_unified.core import pc_window
    from auto_game_unified.core.pc_window import Epic7PcWindow, _PcContentTarget, WindowRect

    approval = object()
    session = SimpleNamespace(approved=approval)
    monkeypatch.setattr(pc_window, "current_session", lambda: session)
    initial = _PcContentTarget(42, 7, 8, 1.0, WindowRect(5, 10, 1920, 1080), False, None, desktop=None)
    current = [initial]
    sent = []

    def click(point, *, content_coordinates, target, check_target):
        check_target()
        sent.append((point, target.hwnd, content_coordinates))

    window = SimpleNamespace(
        set_input_mode=lambda mode: None,
        _read_bound_content=lambda: (np.zeros((1080, 1920, 3), dtype=np.uint8), initial, 0.0),
        close=lambda: None, _require_content=lambda *args: None, _physical_pixels=nullcontext,
        _find_window=lambda: 42, _content_target=lambda hwnd: current[0],
        _background_click=click,
    )
    binding = Epic7PcWindow.bind_fixed_point(window)
    current[0] = replace(initial, rect=WindowRect(15, 20, 1920, 1080))
    binding.dispatch((50, 60), lambda: None)
    assert sent == [((50, 60), 42, True)]
    current[0] = replace(initial, pid=99)
    with pytest.raises(RuntimeError):
        binding.dispatch((50, 60), lambda: None)
    assert len(sent) == 1
    current[0] = replace(initial, rect=WindowRect(5, 10, 1280, 720))
    with pytest.raises(RuntimeError):
        binding.dispatch((50, 60), lambda: None)
    assert len(sent) == 1
    current[0] = initial
    session.approved = object()
    with pytest.raises(RuntimeError):
        binding.dispatch((50, 60), lambda: None)
    assert len(sent) == 1


def test_emulator_fixed_point_dispatch_reuses_capture_bound_transport():
    from auto_game_unified.core.window import Epic7Window

    target = object()
    captured = object()
    sent = []

    def capture(chosen, *, fixed_point):
        assert chosen is target and fixed_point
        return np.zeros((1080, 1920, 3), dtype=np.uint8), captured

    def click(bound, point, *, after_validation, fixed_point):
        after_validation()
        sent.append((bound, point, fixed_point))

    fake = SimpleNamespace(
        _client=SimpleNamespace(content_target=lambda: target, capture_content_target=capture, click_content_target=click),
        description=lambda: "ADB test",
    )
    binding = Epic7Window.bind_fixed_point(fake)
    binding.dispatch((12, 34), lambda: None)
    assert sent == [(captured, (12, 34), True)]
