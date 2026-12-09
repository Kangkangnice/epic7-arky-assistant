"""Optional manual connection settings; no game commands are sent here."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QVBoxLayout
from qfluentwidgets import LineEdit, PrimaryPushButton, PushButton

from auto_game_unified.core.adb_connection import AdbConnection
from auto_game_unified.desktop_qt import brand
from auto_game_unified.desktop_qt.typography import CaptionLabel, StrongBodyLabel


class AdbConnectionDialog(QDialog):
    def __init__(self, parent, connection: AdbConnection) -> None:
        super().__init__(parent)
        self.connection = connection
        self.setWindowTitle("模拟器高级连接设置")
        self.setWindowIcon(brand.app_icon())
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        intro = CaptionLabel("默认自动检测。仅在自动连接失败或使用独立 ADB 服务时填写。保存后需重新检测环境。", self)
        intro.setWordWrap(True)
        layout.addWidget(intro)

        layout.addWidget(StrongBodyLabel("ADB 程序路径", self))
        row = QHBoxLayout()
        self.path_edit = LineEdit(self)
        self.path_edit.setText(connection.adb_path)
        self.path_edit.setPlaceholderText("留空：自动发现")
        self.path_edit.setAccessibleName("ADB 程序路径")
        browse = PushButton("浏览", self)
        browse.clicked.connect(self._browse)
        row.addWidget(self.path_edit, 1)
        row.addWidget(browse)
        layout.addLayout(row)

        layout.addWidget(StrongBodyLabel("设备地址", self))
        self.serial_edit = LineEdit(self)
        self.serial_edit.setText(connection.serial)
        self.serial_edit.setPlaceholderText("127.0.0.1:5555 或 emulator-5554")
        self.serial_edit.setAccessibleName("ADB 设备地址")
        layout.addWidget(self.serial_edit)

        layout.addWidget(StrongBodyLabel("独立 ADB 服务端口（可选）", self))
        self.port_edit = LineEdit(self)
        self.port_edit.setText(str(connection.server_port) if connection.server_port is not None else "")
        self.port_edit.setPlaceholderText("留空：默认 ADB 服务")
        self.port_edit.setAccessibleName("ADB 服务端口")
        layout.addWidget(self.port_edit)

        self.error = CaptionLabel("", self)
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        actions = QHBoxLayout()
        automatic = PushButton("恢复自动检测", self)
        automatic.clicked.connect(self._automatic)
        actions.addWidget(automatic)
        actions.addStretch(1)
        cancel = PushButton("取消", self)
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        save = PrimaryPushButton("保存", self)
        save.clicked.connect(self._save)
        actions.addWidget(save)
        layout.addLayout(actions)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 ADB 程序", self.path_edit.text(), "程序 (*.exe)")
        if path:
            self.path_edit.setText(path)

    def _automatic(self) -> None:
        self.path_edit.clear()
        self.serial_edit.clear()
        self.port_edit.clear()
        self.error.clear()

    def _save(self) -> None:
        try:
            raw = self.port_edit.text().strip()
            port = int(raw) if raw else None
            self.connection = AdbConnection.manual(self.path_edit.text(), self.serial_edit.text(), port)
        except ValueError as error:
            self.error.setText(str(error))
            return
        self.accept()
