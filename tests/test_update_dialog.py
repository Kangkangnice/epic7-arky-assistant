from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from auto_game_unified.desktop.update_install import CNB_RELEASES_PAGE, Release  # noqa: E402
from auto_game_unified.desktop_qt import update_dialog as dialog_module  # noqa: E402


def test_only_explicit_click_in_frozen_app_starts_preparing(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(dialog_module.UpdateDialog, "_check", lambda self: None)
    calls = []
    monkeypatch.setattr(dialog_module, "prepare", lambda *args: calls.append(args) or tmp_path)

    class ImmediateThread:
        def __init__(self, *, target, **kwargs):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(dialog_module.threading, "Thread", ImmediateThread)
    dlg = dialog_module.UpdateDialog(None, "0.1.6", tmp_path)
    release = Release("v0.1.7", "0.1.7", "<p>pure text</p>", "https://github.com/", 12, "a" * 64)
    monkeypatch.setattr(dialog_module.sys, "frozen", False, raising=False)
    dlg._checked(release, None)
    assert dlg.notes.toPlainText() == "<p>pure text</p>"
    assert not dlg.install.isEnabled()
    dlg._download()
    assert not calls
    monkeypatch.setattr(dialog_module.sys, "frozen", True)
    dlg._checked(release, None)
    assert dlg.install.isEnabled() and not calls
    dlg.install.click()
    app.processEvents()
    assert calls[0][:4] == (release, "0.1.6", Path(dialog_module.sys.executable), tmp_path)
    assert dlg.work == tmp_path
    dlg.close()


def test_trust_label_offers_manual_cnb_but_explains_github_verification(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(dialog_module.UpdateDialog, "_check", lambda self: None)
    dlg = dialog_module.UpdateDialog(None, "0.1.9", tmp_path)
    trust = next(label for label in dlg.findChildren(QLabel) if CNB_RELEASES_PAGE in label.text())
    assert trust.openExternalLinks()
    assert "SHA-256" in trust.text() and "GitHub" in trust.text()
    dlg._checked(None, TimeoutError())
    assert "CNB" in dlg.status.text()
    app.processEvents()
    dlg.close()
