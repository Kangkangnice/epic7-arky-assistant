"""QQ 通知弹窗：保存即加密落盘，三项要么全填要么全空。"""

import os

import pytest


@pytest.fixture
def dialog_env(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM") or "offscreen"
    )
    pytest.importorskip("PySide6")
    pytest.importorskip("qfluentwidgets")
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    from auto_game_unified.core import qqbot_config
    from auto_game_unified.desktop_qt.qqbot_dialog import QQNotifyDialog

    app = QApplication.instance() or QApplication([])
    saved = []
    dialog = QQNotifyDialog(
        None,
        data_root=tmp_path,
        config=qqbot_config.QQBotConfig(),
        on_saved=saved.append,
    )

    def _discard():
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    yield dialog, saved, tmp_path, qqbot_config
    _discard()
    app.processEvents()


def test_dialog_saves_full_config_and_clears_fields(dialog_env):
    dialog, saved, root, qqbot_config = dialog_env
    dialog.app_id_edit.setText("APPID")
    dialog.secret_edit.setText("SECRET")
    dialog.openid_edit.setText("OPENID-1234567890")

    dialog._on_save_clicked()

    assert saved and saved[0].complete
    on_disk = qqbot_config.load(root)
    assert on_disk.complete
    assert on_disk.user_openid == "OPENID-1234567890"
    raw = qqbot_config.store_path(root).read_text(encoding="utf-8")
    assert "SECRET" not in raw


def test_dialog_rejects_partial_config_without_saving(dialog_env):
    dialog, saved, root, qqbot_config = dialog_env
    dialog.app_id_edit.setText("APPID")

    dialog._on_save_clicked()

    assert saved == []
    assert not qqbot_config.store_path(root).exists()


def test_dialog_secret_toggle_switches_echo_mode(dialog_env):
    from PySide6.QtWidgets import QLineEdit

    dialog, _, _, _ = dialog_env
    assert dialog.secret_edit.echoMode() == QLineEdit.EchoMode.Password
    dialog._secret_toggle.setChecked(True)
    assert dialog.secret_edit.echoMode() == QLineEdit.EchoMode.Normal
