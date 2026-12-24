"""游戏内全屏（系统全屏应用状态）必须拦住检测与恢复，避免恢复后黑边与点击偏移。"""
import ctypes

import pytest


def test_shell_fullscreen_running_reads_shell_state(monkeypatch):
    from auto_game_unified.core import pc_window

    class FakeShell:
        def __init__(self, value):
            self.value = value

        def SHQueryUserNotificationState(self, ref):
            ctypes.cast(ref, ctypes.POINTER(ctypes.c_int)).contents.value = self.value
            return 0

    monkeypatch.setattr(pc_window.platform, "system", lambda: "Windows")
    for value, expected in ((2, True), (3, True), (4, True), (5, False), (1, False)):
        fake = type("Windll", (), {"shell32": FakeShell(value)})()
        monkeypatch.setattr(pc_window.ctypes, "windll", fake)
        assert pc_window._shell_fullscreen_running() is expected

    monkeypatch.setattr(pc_window.platform, "system", lambda: "Linux")
    assert pc_window._shell_fullscreen_running() is False


def test_check_display_mode_rejects_shell_fullscreen(monkeypatch):
    from auto_game_unified.core import pc_window
    from auto_game_unified.core.pc_window import Epic7PcWindow

    monkeypatch.setattr(pc_window, "_shell_fullscreen_running", lambda: True)
    game = Epic7PcWindow.__new__(Epic7PcWindow)
    with pytest.raises(RuntimeError, match="游戏内全屏"):
        game._check_display_mode(1)


def test_can_restore_fitted_window_false_during_shell_fullscreen(monkeypatch):
    from auto_game_unified.core import pc_window
    from auto_game_unified.core.pc_window import Epic7PcWindow

    monkeypatch.setattr(pc_window, "_shell_fullscreen_running", lambda: True)
    game = Epic7PcWindow.__new__(Epic7PcWindow)
    assert game.can_restore_fitted_window() is False


def test_restore_desktop_window_refuses_shell_fullscreen(monkeypatch):
    from auto_game_unified.core import pc_window
    from auto_game_unified.core.pc_window import Epic7PcWindow

    monkeypatch.setattr(pc_window, "_shell_fullscreen_running", lambda: True)
    game = Epic7PcWindow.__new__(Epic7PcWindow)
    with pytest.raises(RuntimeError, match="全屏"):
        game.restore_desktop_window()
