from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from auto_game_unified.desktop.update_install import Release  # noqa: E402
from auto_game_unified.desktop_qt import update_dialog as dialog_module  # noqa: E402


def test_only_explicit_click_in_frozen_app_starts_preparing(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(dialog_module.UpdateDialog, "_check", lambda self: None)
    calls = []
    monkeypatch.setattr(dialog_module, "prepare", lambda *args, **kwargs: calls.append(args) or tmp_path)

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


def test_update_source_label_uses_generic_name_and_no_mirror_link(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(dialog_module.UpdateDialog, "_check", lambda self: None)
    dlg = dialog_module.UpdateDialog(None, "0.1.9", tmp_path)
    trust = next(label for label in dlg.findChildren(QLabel) if "国内下载源" in label.text())
    assert not trust.openExternalLinks()
    assert "GitHub" in trust.text() and "校验" in trust.text()
    assert "CNB" not in trust.text() and "href=" not in trust.text()
    dlg._checked(None, TimeoutError())
    assert "GitHub" in dlg.status.text() and "百度网盘" in dlg.status.text()
    assert "CNB" not in dlg.status.text()
    app.processEvents()
    dlg.close()


@pytest.mark.parametrize("scenario", ["address", "redirect"])
def test_update_source_failure_keeps_generic_name_and_real_rejection(monkeypatch, tmp_path, scenario):
    from types import SimpleNamespace

    from auto_game_unified.desktop import update_install as u

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(dialog_module.UpdateDialog, "_check", lambda self: None)
    if scenario == "address":
        monkeypatch.setattr(u, "CNB_MANIFEST_URL", "https://evil.example/manifest")
    else:
        def build(_proxy, redirect):
            def connect(request, timeout):
                return redirect.redirect_request(
                    request, None, 302, "found", {}, "https://evil.example/manifest"
                )
            return SimpleNamespace(open=connect)

        monkeypatch.setattr(u, "build_opener", build)

    def github(_):
        raise TimeoutError()

    monkeypatch.setattr(u, "_open", github)
    dlg = dialog_module.UpdateDialog(None, "0.1.9", tmp_path)
    try:
        with pytest.raises(u.UpdateError) as raised:
            u.fetch_release("0.1.9")
        dlg._checked(None, raised.value)
        status = dlg.status.text()
        assert "国内版本查询失败" in status and "受信任" in status
        assert "GitHub 版本查询失败" in status and "超时" in status
        assert "GitHub 或百度网盘" in status
        assert "CNB" not in status and "cnb.cool" not in status
        assert not dlg.install.isEnabled() and dlg.release is None
    finally:
        dlg.close()
        app.processEvents()


def wait_for(app, predicate):
    import time

    end = time.monotonic() + 3
    while not predicate() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    assert predicate()


@pytest.mark.parametrize("action", ["button", "window", "escape"])
def test_running_download_can_cancel_or_close_and_never_accept(monkeypatch, tmp_path, action):
    from threading import Event

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(dialog_module.UpdateDialog, "_check", lambda self: None)
    monkeypatch.setattr(dialog_module.sys, "frozen", True, raising=False)
    started = Event()
    finished = Event()
    may_finish = Event()

    def prepare(*_args, cancel):
        started.set()
        assert cancel.wait(2)
        assert may_finish.wait(2)
        finished.set()
        raise dialog_module.UpdateCancelled()

    monkeypatch.setattr(dialog_module, "prepare", prepare)
    dlg = dialog_module.UpdateDialog(None, "0.1.6", tmp_path)
    dlg.show()
    release = Release("v0.1.7", "0.1.7", "", "https://github.com/", 12, "a" * 64)
    dlg._checked(release, None)
    dlg.install.click()
    assert started.wait(2)
    assert dlg.cancel.text() == "取消下载" and dlg.cancel.isEnabled()
    if action == "button":
        dlg.cancel.click()
    elif action == "window":
        dlg.close()
    else:
        dlg.reject()
    assert "取消" in dlg.status.text() and not dlg.install.isEnabled()
    label = dlg.status.text()
    dlg._progress(3, 12)  # queued progress must not overwrite cancelling state
    assert dlg.status.text() == label
    may_finish.set()
    wait_for(app, lambda: finished.is_set() and not dlg.busy)
    assert dlg.work is None and dlg.result() != dlg.DialogCode.Accepted
    if action == "button":
        assert dlg.isVisible() and dlg.install.isEnabled()
        assert dlg.bar.value() == 0
        dlg.close()
    else:
        assert not dlg.isVisible()


def test_cancel_check_closes_without_waiting_for_release_result(monkeypatch, tmp_path):
    from threading import Event

    app = QApplication.instance() or QApplication([])
    started = Event()

    def fetch(_current, *, cancel):
        started.set()
        assert cancel.wait(2)
        raise dialog_module.UpdateCancelled()

    monkeypatch.setattr(dialog_module, "fetch_release", fetch)
    dlg = dialog_module.UpdateDialog(None, "0.1.6", tmp_path)
    dlg.show()
    assert started.wait(2)
    assert dlg.cancel.isEnabled() and dlg.cancel.text() == "取消检查"
    dlg.cancel.click()
    wait_for(app, lambda: not dlg.busy)
    assert not dlg.isVisible() and dlg.work is None


def test_cancelled_queued_success_discards_prepared_directory(monkeypatch, tmp_path):
    from threading import Event

    app = QApplication.instance() or QApplication([])
    worker_returned = Event()
    monkeypatch.setattr(dialog_module.UpdateDialog, "_check", lambda self: None)
    monkeypatch.setattr(dialog_module.sys, "frozen", True, raising=False)
    work = tmp_path / ".arky-update-ready"
    work.mkdir()
    (work / "plan.json").write_text("test", encoding="utf-8")

    def prepare(*_args, **_kwargs):
        worker_returned.set()
        return work

    monkeypatch.setattr(dialog_module, "prepare", prepare)
    dlg = dialog_module.UpdateDialog(None, "0.1.6", tmp_path)
    dlg._checked(Release("v0.1.7", "0.1.7", "", "https://github.com/", 12, "a" * 64), None)
    dlg.show()
    dlg.install.click()
    # Do not process queued Qt results until the user has cancelled.
    assert worker_returned.wait(2)
    dlg.cancel.click()
    wait_for(app, lambda: not dlg.busy)
    assert dlg.work is None and dlg.result() != dlg.DialogCode.Accepted
    assert not work.exists() and dlg.install.isEnabled()
    dlg.close()


@pytest.mark.parametrize("source", ["cnb", "github"])
def test_dialog_real_prepare_cancel_then_retry(monkeypatch, tmp_path, source):
    import io
    import zipfile
    from threading import Event

    from auto_game_unified.desktop import update_install as u
    from auto_game_unified.tests.test_update_install import fake_install, release_payload

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(dialog_module.UpdateDialog, "_check", lambda self: None)
    monkeypatch.setattr(dialog_module.sys, "frozen", True, raising=False)
    old = fake_install(tmp_path / "installed", "0.1.2")
    new = fake_install(tmp_path / "new", "0.1.3")
    monkeypatch.setattr(dialog_module.sys, "executable", str(old / u.EXE))
    data = tmp_path / "settings"
    data.mkdir()
    (data / "user").write_bytes(b"personal")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        for file in new.rglob("*"):
            if file.is_file():
                z.write(file, "ArkyAssistant/" + file.relative_to(new).as_posix())
    payload = archive.getvalue()
    release = u.release_from_payload(release_payload(digest_of=payload), "0.1.2")
    stalled = Event()
    unblock = Event()
    calls = []

    class StalledStream(io.BytesIO):
        def read1(self, size):
            if self.tell():
                stalled.set()
                if not unblock.wait(2):
                    raise TimeoutError()
            return self.read(min(size, 1))

    stream = StalledStream(payload)

    def opener(url, **_kwargs):
        calls.append(url)
        if source == "github" and url.startswith("https://cnb.cool/"):
            raise TimeoutError()
        if stalled.is_set():
            return io.BytesIO(payload)
        return stream

    monkeypatch.setattr(u, "_open_cnb", opener)
    monkeypatch.setattr(u, "_open", opener)
    dlg = dialog_module.UpdateDialog(None, "0.1.2", data)
    dlg._checked(release, None)
    dlg.show()
    dlg.install.click()
    assert stalled.wait(2)
    app.processEvents()
    assert dlg.cancel.isEnabled()
    dlg.cancel.click()
    unblock.set()
    wait_for(app, lambda: not dlg.busy)
    assert stream.closed and dlg.work is None and not list(tmp_path.glob(".arky-update-*"))
    assert dlg.install.isEnabled()
    assert len(calls) == (1 if source == "cnb" else 2)
    u.verify_install(old, "0.1.2")
    assert (data / "user").read_bytes() == b"personal"

    dlg.install.click()
    wait_for(app, lambda: not dlg.busy)
    assert dlg.result() == dlg.DialogCode.Accepted and dlg.work is not None
    u.verify_install(dlg.work / "stage" / "ArkyAssistant", "0.1.3")
    u.verify_install(old, "0.1.2")
    assert (dlg.work / "plan.json").is_file()
    assert (data / "user").read_bytes() == b"personal"


def test_dialog_reports_latest_cnb_version_without_github(monkeypatch, tmp_path):
    import io
    import json

    from auto_game_unified.desktop import update_install as u
    from auto_game_unified.tests.test_update_install import release_payload

    app = QApplication.instance() or QApplication([])
    manifest = json.dumps({
        "schema": 1, "repository": u.REPO, "release": release_payload(),
    }).encode("utf-8")
    monkeypatch.setattr(u, "_open_cnb", lambda _url, **_kwargs: io.BytesIO(manifest))
    monkeypatch.setattr(u, "_open", lambda _url: pytest.fail("GitHub not needed for latest CNB"))
    dlg = dialog_module.UpdateDialog(None, "0.1.3", tmp_path)
    dlg.show()
    wait_for(app, lambda: not dlg.busy)
    assert "当前版本 0.1.3 已是最新正式版" in dlg.status.text()
    assert not dlg.install.isEnabled() and dlg.release is None
    dlg.close()


def test_modal_download_window_close_restores_parent_event_loop(monkeypatch, tmp_path):
    from threading import Event
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMainWindow

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(dialog_module.UpdateDialog, "_check", lambda self: None)
    monkeypatch.setattr(dialog_module.sys, "frozen", True, raising=False)
    cancelled = Event()

    def prepare(*_args, cancel):
        if not cancel.wait(2):
            raise AssertionError("modal close did not reach the download worker")
        cancelled.set()
        raise dialog_module.UpdateCancelled()

    monkeypatch.setattr(dialog_module, "prepare", prepare)
    parent = QMainWindow()
    parent.show()
    dlg = dialog_module.UpdateDialog(parent, "0.1.2", tmp_path)
    dlg._checked(Release("v0.1.3", "0.1.3", "", "https://github.com/", 12, "a" * 64), None)
    QTimer.singleShot(0, dlg.install.click)
    QTimer.singleShot(20, dlg.close)
    assert dlg.exec() == dlg.DialogCode.Rejected
    assert cancelled.is_set() and not dlg.busy and dlg.work is None
    # No handoff to the updater; the parent is once again usable and closeable.
    assert parent.isVisible() and app.activeModalWidget() is None
    assert parent.close()
