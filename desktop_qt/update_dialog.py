"""Explicitly confirmed update dialog; the modal lifetime excludes new game tasks."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout

from auto_game_unified.desktop.update_install import CNB_RELEASES_PAGE, HELPER, Release, clean_env, fetch_release, prepare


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
        self.cancel.clicked.connect(self.reject)
        self.install.clicked.connect(self._download)
        self.checked.connect(self._checked)
        self.downloaded.connect(self._downloaded)
        self.progress.connect(self._progress)
        self._check()

    def _busy(self, busy: bool) -> None:
        self.busy = busy
        self.cancel.setEnabled(not busy)
        self.install.setEnabled(not busy and self.release is not None and getattr(sys, "frozen", False))

    def _check(self) -> None:
        self._busy(True)
        def job():
            try:
                self.checked.emit(fetch_release(self.current), None)
            except Exception as error:
                self.checked.emit(None, error)
        threading.Thread(target=job, daemon=True, name="arky-update-check").start()

    def _checked(self, release, error):
        self.release = release
        self._busy(False)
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
        self._busy(True)
        self.status.setText("正在下载并校验更新包…")
        release = self.release
        def job():
            try:
                work = prepare(release, self.current, Path(sys.executable), self.data_root, self.progress.emit)
                self.downloaded.emit(work, None)
            except Exception as error:
                self.downloaded.emit(None, error)
        threading.Thread(target=job, daemon=True, name="arky-update-download").start()

    def _progress(self, received, total):
        self.bar.setValue(int(received * 100 / total))
        self.status.setText(f"已下载 {received / 1024**2:.1f} / {total / 1024**2:.1f} MB；下载完成后校验并解压。")

    def _downloaded(self, work, error):
        self._busy(False)
        if error is not None:
            self.status.setText(f"更新准备失败，原程序未修改：{error}")
            return
        self.work = work
        self.accept()

    def reject(self):
        if not self.busy:
            super().reject()

    def closeEvent(self, event):  # noqa: N802
        if self.busy:
            event.ignore()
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
