"""Explicitly confirmed update dialog; the modal lifetime excludes new game tasks."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
from time import monotonic

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout

from auto_game_unified.desktop.update_install import (
    CNB_RELEASES_PAGE, HELPER, Release, UpdateCancelled, clean_env, fetch_release, prepare,
)


def blocked_reason(
    *,
    checking: bool,
    worker_running: bool,
    autoclicker_running: bool,
    shutdown_scheduled: bool,
    shutdown_waiting: bool,
) -> str | None:
    """有任务、连点或关机流程在进行时，返回禁止更新的原因；否则 ``None``。"""
    if checking or worker_running or autoclicker_running or shutdown_scheduled or shutdown_waiting:
        return "任务、连点器或自动关机流程进行中，更新暂不可用。"
    return None


class UpdateDialog(QDialog):
    checked = Signal(object, object)
    downloaded = Signal(object, object)
    progress = Signal(object, object)

    def __init__(self, parent, current: str, data_root: Path):
        super().__init__(parent)
        self.current = current
        self.data_root = data_root
        self.release: Release | None = None
        self.work: Path | None = None
        self.busy = False
        self._cancel_event: threading.Event | None = None
        self._close_after_cancel = False
        self._checking = False
        self.setWindowTitle("亚卡助手 · 软件更新")
        self.resize(520, 380)
        layout = QVBoxLayout(self)
        self.status = QLabel("正在检查更新…", self)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        trust = QLabel(
            "版本、大小和 SHA-256 来自官方 GitHub 正式发行；优先从 "
            f'<a href="{CNB_RELEASES_PAGE}">CNB 国内镜像</a> 下载，失败回退 GitHub。'
            "这不是独立代码签名。",
            self,
        )
        trust.setWordWrap(True)
        trust.setOpenExternalLinks(True)
        layout.addWidget(trust)
        self.notes = QPlainTextEdit(self)
        self.notes.setReadOnly(True)
        layout.addWidget(self.notes)
        self.bar = QProgressBar(self)
        self.bar.setRange(0, 100)
        layout.addWidget(self.bar)
        actions = QHBoxLayout()
        self.cancel = QPushButton("关闭", self)
        self.install = QPushButton("立即更新", self)
        self.install.setEnabled(False)
        actions.addWidget(self.cancel)
        actions.addWidget(self.install)
        layout.addLayout(actions)
        self.cancel.clicked.connect(self._cancel_button)
        self.install.clicked.connect(self._download)
        self.checked.connect(self._checked)
        self.downloaded.connect(self._downloaded)
        self.progress.connect(self._progress)
        self._check()

    def _begin(self, *, checking: bool) -> threading.Event:
        self.busy = True
        self._checking = checking
        self._close_after_cancel = False
        cancel = threading.Event()
        self._cancel_event = cancel
        self.cancel.setText("取消检查" if checking else "取消下载")
        self.cancel.setEnabled(True)
        self.install.setEnabled(False)
        return cancel

    def _finish(self) -> None:
        self.busy = False
        self._checking = False
        self._cancel_event = None
        self.cancel.setText("关闭")
        self.cancel.setEnabled(True)
        self.install.setEnabled(self.release is not None and getattr(sys, "frozen", False))

    def _request_cancel(self, *, close: bool) -> None:
        cancel = self._cancel_event
        if not self.busy or cancel is None:
            super().reject()
            return
        self._close_after_cancel |= close or self._checking
        if not cancel.is_set():
            cancel.set()
            self.status.setText("正在取消，请等待当前网络操作或临时文件清理结束…")
            self.cancel.setEnabled(False)

    def _cancel_button(self) -> None:
        self._request_cancel(close=False)

    def _check(self) -> None:
        cancel = self._begin(checking=True)
        def job():
            try:
                self.checked.emit(fetch_release(self.current, cancel=cancel), None)
            except Exception as error:
                self.checked.emit(None, error)
        threading.Thread(target=job, daemon=True, name="arky-update-check").start()

    def _checked(self, release, error):
        cancelled = self._cancel_event is not None and self._cancel_event.is_set()
        self.release = release if not cancelled else None
        self._finish()
        if cancelled:
            super().reject()
            return
        if error is not None:
            self.status.setText(f"检查失败：{error}。可在 CNB 或 GitHub 发行页面手动下载。")
        elif release is None:
            self.status.setText(f"当前版本 {self.current} 已是最新正式版。")
        else:
            self.status.setText(f"当前版本 {self.current} → {release.tag}（{release.size / 1024**2:.1f} MB）")
            self.notes.setPlainText(release.notes or "本次发行未提供更新说明。")
            if not getattr(sys, "frozen", False):
                self.status.setText(self.status.text() + "；源码运行不支持一键替换。")

    def _download(self):
        if self.release is None or self.busy or not getattr(sys, "frozen", False):
            return
        cancel = self._begin(checking=False)
        self.bar.setValue(0)
        self.status.setText("正在下载并校验更新包…")
        release = self.release
        def job():
            # Small socket reads should not flood the GUI event queue.
            last_report: float | None = None

            def report(received: int, total: int) -> None:
                nonlocal last_report
                now = monotonic()
                if received in (0, total) or last_report is None or now - last_report >= 0.1:
                    self.progress.emit(received, total)
                    last_report = now

            try:
                work = prepare(
                    release, self.current, Path(sys.executable), self.data_root, report, cancel=cancel,
                )
                self.downloaded.emit(work, None)
            except Exception as error:
                self.downloaded.emit(None, error)
        threading.Thread(target=job, daemon=True, name="arky-update-download").start()

    def _progress(self, received, total):
        if not self.busy or self._cancel_event is None or self._cancel_event.is_set():
            return
        self.bar.setValue(int(received * 100 / total))
        self.status.setText(f"已下载 {received / 1024**2:.1f} / {total / 1024**2:.1f} MB；下载完成后校验并解压。")

    def _downloaded(self, work, error):
        if work is not None and self._cancel_event is not None and self._cancel_event.is_set():
            # The worker may have finished while the queued result was waiting for
            # the GUI thread. Never hand that candidate to the update helper.
            def discard():
                try:
                    shutil.rmtree(work)
                except OSError as cleanup_error:
                    self.downloaded.emit(None, cleanup_error)
                else:
                    self.downloaded.emit(None, UpdateCancelled())
            threading.Thread(target=discard, daemon=True, name="arky-update-discard").start()
            return

        close = self._close_after_cancel
        self._finish()
        if isinstance(error, UpdateCancelled):
            self.bar.setValue(0)
            self.status.setText("已取消更新，原程序未修改。可重新点击「立即更新」。")
            if close:
                super().reject()
            return
        if error is not None:
            self.status.setText(f"更新准备失败，原程序未修改：{error}")
            return
        self.work = work
        self.accept()

    def reject(self):
        self._request_cancel(close=True)

    def closeEvent(self, event):  # noqa: N802
        if self.busy:
            event.ignore()
            self._request_cancel(close=True)
        else:
            super().closeEvent(event)


def start_helper(work: Path) -> None:
    try:
        subprocess.Popen([str(work / HELPER)], cwd=str(work), env=clean_env())
    except OSError:
        shutil.rmtree(work, ignore_errors=True)
        raise


def acknowledge_startup() -> None:
    raw = os.environ.pop("ARKY_UPDATE_READY", "")
    if raw:
        path = Path(raw)
        if path.parent.name.startswith(".arky-update-") and path.name.startswith("ready-"):
            path.write_text("ready", encoding="utf-8")
