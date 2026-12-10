"""Guided discovery and optional advanced connection configuration."""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import ComboBox, LineEdit, PrimaryPushButton, PushButton

from auto_game_unified.core.adb_connection import AdbConnection
from auto_game_unified.core.emulator_rules import EMULATOR_BRANDS
from auto_game_unified.desktop_qt import brand
from auto_game_unified.desktop_qt.typography import CaptionLabel, StrongBodyLabel


class AdbConnectionDialog(QDialog):
    def __init__(self, parent, connection: AdbConnection) -> None:
        super().__init__(parent)
        self.connection = connection
        self.setWindowTitle("模拟器连接助手")
        self.setWindowIcon(brand.app_icon())
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        intro = CaptionLabel("默认自动检测。连接失败时，可选择模拟器品牌或安装目录。仅保留一个运行中的游戏实例。", self)
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.guided_panel = QWidget(self)
        guided = QVBoxLayout(self.guided_panel)
        guided.setContentsMargins(0, 0, 0, 0)
        guided.addWidget(StrongBodyLabel("模拟器品牌", self.guided_panel))
        self.brand_combo = ComboBox(self.guided_panel)
        self.brand_combo.addItem("自动查找 / 其他模拟器", userData="")
        for key, (label, _) in EMULATOR_BRANDS.items():
            self.brand_combo.addItem(label, userData=key)
        self.brand_combo.setCurrentIndex(max(0, self.brand_combo.findData(connection.discovery_brand)))
        guided.addWidget(self.brand_combo)
        guided.addWidget(StrongBodyLabel("模拟器安装目录（可选）", self.guided_panel))
        folder_row = QHBoxLayout()
        self.directory_edit = LineEdit(self.guided_panel)
        self.directory_edit.setText(connection.install_directory)
        self.directory_edit.setPlaceholderText("未找到连接工具时选择安装文件夹")
        self.directory_edit.setAccessibleName("模拟器安装目录")
        folder_browse = PushButton("浏览", self.guided_panel)
        folder_browse.clicked.connect(self._browse_directory)
        folder_row.addWidget(self.directory_edit, 1)
        folder_row.addWidget(folder_browse)
        guided.addLayout(folder_row)
        guide = CaptionLabel("安装目录可通过模拟器快捷方式的「打开文件所在的位置」查找。品牌与目录仅用于发现连接工具，检测仍会确认唯一游戏实例及画面。", self.guided_panel)
        guide.setWordWrap(True)
        guided.addWidget(guide)
        layout.addWidget(self.guided_panel)

        self.advanced_toggle = PushButton("高级连接设置", self)
        self.advanced_toggle.setCheckable(True)
        self.advanced_toggle.toggled.connect(self._set_advanced)
        layout.addWidget(self.advanced_toggle)
        self.advanced_panel = QWidget(self)
        advanced = QVBoxLayout(self.advanced_panel)
        advanced.setContentsMargins(0, 0, 0, 0)
        advanced.addWidget(StrongBodyLabel("ADB 程序路径", self.advanced_panel))
        row = QHBoxLayout()
        self.path_edit = LineEdit(self.advanced_panel)
        self.path_edit.setText(connection.adb_path)
        self.path_edit.setPlaceholderText("留空：自动发现")
        self.path_edit.setAccessibleName("ADB 程序路径")
        browse = PushButton("浏览", self.advanced_panel)
        browse.clicked.connect(self._browse)
        row.addWidget(self.path_edit, 1)
        row.addWidget(browse)
        advanced.addLayout(row)

        advanced.addWidget(StrongBodyLabel("设备地址", self.advanced_panel))
        self.serial_edit = LineEdit(self.advanced_panel)
        self.serial_edit.setText(connection.serial)
        self.serial_edit.setPlaceholderText("127.0.0.1:5555 或 emulator-5554")
        self.serial_edit.setAccessibleName("ADB 设备地址")
        advanced.addWidget(self.serial_edit)

        advanced.addWidget(StrongBodyLabel("独立 ADB 服务端口（可选）", self.advanced_panel))
        self.port_edit = LineEdit(self.advanced_panel)
        self.port_edit.setText(str(connection.server_port) if connection.server_port is not None else "")
        self.port_edit.setPlaceholderText("留空：默认 ADB 服务")
        self.port_edit.setAccessibleName("ADB 服务端口")
        advanced.addWidget(self.port_edit)
        layout.addWidget(self.advanced_panel)

        self.error = CaptionLabel("", self)
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        actions = QHBoxLayout()
        automatic = PushButton("恢复自动检测", self)
        automatic.clicked.connect(self._automatic)
        actions.addWidget(automatic)
        actions.addStretch(1)
        cancel = PushButton("取消", self)
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        save = PrimaryPushButton("检测并连接", self)
        save.clicked.connect(self._save)
        actions.addWidget(save)
        layout.addLayout(actions)
        advanced_selected = bool(connection.adb_path or connection.serial or connection.server_port is not None)
        self.advanced_toggle.setChecked(advanced_selected)
        self._set_advanced(advanced_selected)

    def _set_advanced(self, enabled: bool) -> None:
        self.guided_panel.setVisible(not enabled)
        self.advanced_panel.setVisible(enabled)
        self.advanced_toggle.setText("返回引导式连接" if enabled else "高级连接设置")
        self.error.clear()
        self.error.hide()
        self.adjustSize()

    def _browse_directory(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "选择模拟器安装文件夹", self.directory_edit.text())
        if path:
            self.directory_edit.setText(path)

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 ADB 程序", self.path_edit.text(), "程序 (*.exe)")
        if path:
            self.path_edit.setText(path)

    def _automatic(self) -> None:
        self.brand_combo.setCurrentIndex(0)
        self.directory_edit.clear()
        self.path_edit.clear()
        self.serial_edit.clear()
        self.port_edit.clear()
        self.advanced_toggle.setChecked(False)
        self.error.clear()
        self.error.hide()

    def _save(self) -> None:
        try:
            if self.advanced_toggle.isChecked():
                raw = self.port_edit.text().strip()
                port = int(raw) if raw else None
                self.connection = AdbConnection.manual(self.path_edit.text(), self.serial_edit.text(), port)
            else:
                self.connection = AdbConnection.guided(self.brand_combo.currentData() or "", self.directory_edit.text())
        except ValueError as error:
            self.error.setText(str(error))
            self.error.show()
            self.adjustSize()
            return
        self.accept()
