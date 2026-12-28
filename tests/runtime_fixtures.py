"""Shared real Runtime assembly at the mocked window boundary."""

from unittest.mock import Mock

from auto_game_unified import main


def native_runtime(monkeypatch, tmp_path, backend, raw):
    window = Mock()
    window.capture_content.return_value = raw
    window.capture.side_effect = AssertionError("unexpected alternate capture channel")
    factory = "Epic7PcWindow" if backend == "pc" else "Epic7Window"
    monkeypatch.setattr(main, factory, lambda: window)
    monkeypatch.setattr(main, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(main, "_make_stop_requested", lambda *_args: None)
    return main._build_runtime("sanctuary", dry_run=False, window_backend=backend), window
