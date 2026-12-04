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
    assert "清除本机配置" in dialog.result_label.text()


def test_dialog_secret_toggle_switches_echo_mode(dialog_env):
    from PySide6.QtWidgets import QLineEdit

    dialog, _, _, _ = dialog_env
    assert dialog.secret_edit.echoMode() == QLineEdit.EchoMode.Password
    dialog._secret_toggle.setChecked(True)
    assert dialog.secret_edit.echoMode() == QLineEdit.EchoMode.Normal


def test_dialog_states_the_effective_source_when_only_system_config_exists(
    dialog_env, monkeypatch
):
    dialog, _, _, _ = dialog_env
    from auto_game_unified.core import qqbot

    monkeypatch.setenv(qqbot.APP_ID_ENV, "ENV-APPID")
    monkeypatch.setenv(qqbot.CLIENT_SECRET_ENV, "ENV-SECRET")
    monkeypatch.setenv(qqbot.USER_OPENID_ENV, "ENV-1234567890")

    dialog._fill(dialog._collect())

    text = dialog.status_label.text()
    assert "已启用" in text
    assert "系统配置" in text
    assert "ENV-1234567890" not in text
    assert "ENV-***7890" in text
    assert "系统配置正在生效" in dialog.env_note.text()


def test_dialog_states_local_source_when_saved_config_exists(dialog_env, monkeypatch):
    dialog, _, root, qqbot_config = dialog_env
    from auto_game_unified.core import qqbot

    qqbot_config.save(
        root,
        qqbot_config.QQBotConfig(
            app_id="LOCAL-APPID",
            client_secret="LOCAL-SECRET",
            user_openid="LOCAL-1234567890",
        ),
    )
    monkeypatch.setenv(qqbot.APP_ID_ENV, "ENV-APPID")
    monkeypatch.setenv(qqbot.CLIENT_SECRET_ENV, "ENV-SECRET")
    monkeypatch.setenv(qqbot.USER_OPENID_ENV, "ENV-1234567890")

    cached_config = qqbot_config.load(root)
    qqbot_config.clear(root)
    dialog._fill(cached_config)

    text = dialog.status_label.text()
    assert "已启用" in text
    assert "本机保存" in text
    assert "LOCA***7890" in text
    assert "系统配置正在生效" not in dialog.env_note.text()
