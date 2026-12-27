"""PC display-mode checks must depend on the game window, not shell notification state."""

import ctypes
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize("notification_state", [2, 3, 4])
@pytest.mark.parametrize("decorated", [True, False])
def test_window_mode_ignores_global_shell_notification_state(
    monkeypatch, notification_state, decorated,
):
    from auto_game_unified.core import pc_window
    from auto_game_unified.core.pc_window import Epic7PcWindow

    def query_state(ref):
        ctypes.cast(ref, ctypes.POINTER(ctypes.c_int)).contents.value = notification_state
        return 0

    shell_query = Mock(side_effect=query_state)
    monkeypatch.setattr(pc_window.ctypes, "windll",
                        SimpleNamespace(shell32=SimpleNamespace(
                            SHQueryUserNotificationState=shell_query)), raising=False)
    monkeypatch.setattr(pc_window, "current_session", lambda: None)
    game = Epic7PcWindow.__new__(Epic7PcWindow)
    game._user32 = SimpleNamespace(
        GetWindowLongW=lambda *_: 0x16CF0000 if decorated else 0x16000000,
    )

    if decorated:
        assert game._check_display_mode(1) is None
    else:
        with pytest.raises(RuntimeError, match="全屏"):
            game._check_display_mode(1)
    assert game.can_restore_fitted_window() is False
    game.restore_desktop_window()
    shell_query.assert_not_called()
