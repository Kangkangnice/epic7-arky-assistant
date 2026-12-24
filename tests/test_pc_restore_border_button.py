"""恢复窗口边框按钮：显示条件、位置样式与恢复行为。"""
import os

import pytest


@pytest.fixture
def qt_app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM") or "offscreen")
    pytest.importorskip("PySide6")
    pytest.importorskip("qfluentwidgets")
    from PySide6.QtWidgets import QApplication

    from auto_game_unified.desktop_qt.app import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    return app


def _make_window(qt_app, monkeypatch, tmp_path):
    from auto_game_unified.desktop.controller import DesktopController
    from auto_game_unified.desktop.worker import WorkerController
    from auto_game_unified.desktop_qt.app import QtDesktopWindow

    monkeypatch.setattr(QtDesktopWindow, "_ensure_consent", lambda self: None)
    monkeypatch.setattr(QtDesktopWindow, "_start_update_check", lambda self: None)
    worker = WorkerController(repo_parent=tmp_path, data_root=tmp_path)
    return QtDesktopWindow(
        controller=DesktopController(worker=worker),
        worker=worker,
        data_root=tmp_path,
        template_root=tmp_path,
    )


class _Session:
    def __init__(self, record=None, owns=True):
        self._record = record
        self.owns_window = owns

    def read(self):
        return self._record


class _Api:
    def __init__(self, marker=True):
        self.marker = marker

    def IsWindow(self, hwnd):
        return 1

    def GetPropW(self, hwnd, name):
        return 1 if self.marker else 0


def _record(fitted_style=0x16000000):
    from auto_game_unified.core.pc_window_fit import Binding, Placement, Recovery, Rect

    binding = Binding(7, 123, 9, 42.0, "stove", Rect(0, 0, 1920, 1080), "display1")
    return Recovery(
        "owner", "marker", binding,
        Placement(0, 1, (0, 0), (0, 0), (0, 0, 1920, 1080)),
        0x16CF0000, 0x40110, fitted_style, 0x40010 if fitted_style else None, "ready",
    )


def test_can_restore_fitted_window_requires_fitted_record_and_marker(monkeypatch):
    from auto_game_unified.core import pc_window
    from auto_game_unified.core.pc_window import Epic7PcWindow

    game = Epic7PcWindow.__new__(Epic7PcWindow)
    game._user32 = _Api()
    monkeypatch.setattr(pc_window, "current_session", lambda: _Session(_record()))
    assert game.can_restore_fitted_window() is True

    monkeypatch.setattr(pc_window, "current_session", lambda: _Session(_record(fitted_style=None)))
    assert game.can_restore_fitted_window() is False

    monkeypatch.setattr(pc_window, "current_session", lambda: _Session(_record(), owns=False))
    assert game.can_restore_fitted_window() is False

    game._user32 = _Api(marker=False)
    monkeypatch.setattr(pc_window, "current_session", lambda: _Session(_record()))
    assert game.can_restore_fitted_window() is False

    monkeypatch.setattr(pc_window, "current_session", lambda: None)
    assert game.can_restore_fitted_window() is False


def test_restore_button_hidden_unless_pc_fitted_window(qt_app, monkeypatch, tmp_path):
    from auto_game_unified.core.pc_window import Epic7PcWindow

    window = _make_window(qt_app, monkeypatch, tmp_path)
    try:
        window.controller.select_backend("pc")
        monkeypatch.setattr(Epic7PcWindow, "can_restore_fitted_window", lambda self: False)
        window._refresh_actions()
        assert window.restore_border_button.isHidden()

        monkeypatch.setattr(Epic7PcWindow, "can_restore_fitted_window", lambda self: True)
        window.controller.select_backend("emulator")
        window._refresh_actions()
        assert window.restore_border_button.isHidden()
    finally:
        window.close()
        window.deleteLater()


def test_restore_button_sits_left_of_check_button_like_existing_controls(
    qt_app, monkeypatch, tmp_path,
):
    from auto_game_unified.core.pc_window import Epic7PcWindow

    window = _make_window(qt_app, monkeypatch, tmp_path)
    try:
        monkeypatch.setattr(Epic7PcWindow, "can_restore_fitted_window", lambda self: True)
        window.controller.select_backend("pc")
        window._refresh_actions()
        window.show()
        qt_app.processEvents()
        restore, check = window.restore_border_button, window.check_button
        assert not restore.isHidden() and not check.isHidden()
        assert type(restore) is type(check)
        assert restore.parentWidget() is check.parentWidget()
        assert restore.font() == check.font()
        restore_pos = restore.mapTo(window, restore.rect().topLeft())
        check_pos = check.mapTo(window, check.rect().topLeft())
        assert restore_pos.x() < check_pos.x()
        assert abs(restore_pos.y() - check_pos.y()) <= 2
    finally:
        window.close()
        window.deleteLater()


def test_restore_button_restores_and_clears_preflight(qt_app, monkeypatch, tmp_path):
    from auto_game_unified.core.pc_window import Epic7PcWindow
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    state = {"fitted": True, "calls": 0}

    def can_restore(self):
        return state["fitted"]

    def restore(self):
        state["calls"] += 1
        state["fitted"] = False

    window = _make_window(qt_app, monkeypatch, tmp_path)
    try:
        window.controller.select_backend("pc")
        window.controller.apply_preflight(PreflightReport(PreflightStatus.PASS, "通过"))
        monkeypatch.setattr(Epic7PcWindow, "can_restore_fitted_window", can_restore)
        monkeypatch.setattr(Epic7PcWindow, "restore_desktop_window", restore)
        window._refresh_actions()
        window.show()
        qt_app.processEvents()
        assert not window.restore_border_button.isHidden()

        window.restore_border_button.click()

        assert state["calls"] == 1
        assert window.controller.preflight_report is None
        assert window.controller.can_start is False
        assert window.status_label.text() == "等待环境检测"
        assert window.restore_border_button.isHidden()
    finally:
        window.close()
        window.deleteLater()


def test_restore_button_failure_keeps_state(qt_app, monkeypatch, tmp_path):
    from auto_game_unified.core.pc_window import Epic7PcWindow
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    def restore(self):
        raise RuntimeError("游戏窗口样式已被修改，未覆盖当前窗口设置")

    window = _make_window(qt_app, monkeypatch, tmp_path)
    try:
        window.controller.select_backend("pc")
        report = PreflightReport(PreflightStatus.PASS, "通过")
        window.controller.apply_preflight(report)
        monkeypatch.setattr(Epic7PcWindow, "can_restore_fitted_window", lambda self: True)
        monkeypatch.setattr(Epic7PcWindow, "restore_desktop_window", restore)
        window._refresh_actions()
        window.show()
        qt_app.processEvents()

        window.restore_border_button.click()

        assert window.controller.preflight_report is report
        assert not window.restore_border_button.isHidden()
    finally:
        window.close()
        window.deleteLater()
