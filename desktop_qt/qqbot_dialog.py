"""QQ 通知设置：填写三项凭证、测试发送、加密保存。

界面只负责收集与展示；加密存储与发送分别复用 ``core/qqbot_config`` 与
``core/qqbot``。测试发送放到后台线程，避免网络卡住时把界面一起冻住。
"""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLineEdit, QVBoxLayout
from qfluentwidgets import (
    LineEdit,
    PrimaryPushButton,
    PushButton,
)
from auto_game_unified.desktop_qt.typography import (
    CaptionLabel,
    StrongBodyLabel,
)

from auto_game_unified.core import qqbot, qqbot_config
from auto_game_unified.desktop_qt import brand, design_tokens as t
from auto_game_unified.desktop_qt.typography import set_label_color
from auto_game_unified.desktop_qt.style import (
    GOLD,
    GREEN,
    HEADING,
    MUTED,
    RED,
    PixelCheckBox,
    PixelPanel,
    apply_pixel_style,
)

_DIALOG_QSS = "QDialog { background-color: #192e4b; }"
_FIELD_LIMIT = qqbot_config.MAX_FIELD_CHARS


class _TestBridge(QObject):
    finished = Signal(bool, str)


class QQNotifyDialog(QDialog):
    def __init__(
        self,
        parent,
        *,
        data_root: Path,
        config: qqbot_config.QQBotConfig,
        on_saved: Callable[[qqbot_config.QQBotConfig], None],
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("QQ 通知（可选）")
        self.setWindowIcon(brand.app_icon())
        self.setStyleSheet(_DIALOG_QSS)
        self.setMinimumWidth(560)
        self._data_root = Path(data_root)
        self._on_saved = on_saved
        self._testing = False
        self._bridge = _TestBridge(self)
        self._bridge.finished.connect(self._on_test_finished)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(t.SPACE_LG, t.SPACE_LG, t.SPACE_LG, t.SPACE_LG)
        layout.setSpacing(t.SPACE_MD)

        title = StrongBodyLabel("QQ 通知 · 可选功能", self)
        set_label_color(title, HEADING)
        font = title.font()
        font.setPixelSize(t.FONT_SECTION)
        title.setFont(font)
        layout.addWidget(title)
        intro = CaptionLabel(
            "配置生效后，每日任务结束会把结果私聊发送到接收者 QQ。"
            "每个使用者都需要在 "
            '<a style="color:#a6d9ff" href="https://q.qq.com/">QQ 开放平台</a>'
            " 创建自己的机器人。",
            self,
        )
        intro.setWordWrap(True)
        intro.setOpenExternalLinks(True)
        layout.addWidget(intro)

        panel = PixelPanel(self)
        panel_layout = QVBoxLayout(panel)
        panel_layout.setContentsMargins(t.SPACE_MD, t.SPACE_MD, t.SPACE_MD, t.SPACE_MD)
        panel_layout.setSpacing(t.SPACE_SM)

        self.app_id_edit = LineEdit(panel)
        self.app_id_edit.setPlaceholderText("机器人的 AppID")
        self.app_id_edit.setAccessibleName("QQ 机器人 AppID")
        self._add_field(
            panel_layout, panel, "AppID",
            "QQ 开放平台 → 机器人 → 开发设置里查看。", self.app_id_edit,
        )

        self.secret_edit = LineEdit(panel)
        self.secret_edit.setPlaceholderText("机器人的 AppSecret")
        self.secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.secret_edit.setAccessibleName("QQ 机器人 AppSecret")
        secret_row = QHBoxLayout()
        secret_row.setSpacing(6)
        secret_row.addWidget(self.secret_edit, 1)
        self._secret_toggle = PushButton("显示", panel)
        self._secret_toggle.setCheckable(True)
        self._secret_toggle.setFixedWidth(58)
        self._secret_toggle.toggled.connect(self._on_secret_toggle)
        secret_row.addWidget(self._secret_toggle)
        self._add_field(
            panel_layout, panel, "AppSecret",
            "相当于密码：只保存在本机、用 Windows 账户加密，不会写进日志或诊断包。",
            secret_row,
        )

        self.openid_edit = LineEdit(panel)
        self.openid_edit.setPlaceholderText("接收通知的 QQ 账号 OpenID")
        self.openid_edit.setAccessibleName("QQ 接收者 OpenID")
        self._add_field(
            panel_layout, panel, "接收者 OpenID",
            "不是 QQ 号，而且每个机器人都不一样；获取方法见 QQ 通知教程。",
            self.openid_edit,
        )

        self.sandbox_check = PixelCheckBox("使用沙箱环境（仅开发测试）", panel)
        panel_layout.addWidget(self.sandbox_check)
        layout.addWidget(panel)

        self.env_note = CaptionLabel("", self)
        self.env_note.setWordWrap(True)
        self.env_note.setStyleSheet(f"color: {GOLD};")
        self.env_note.setVisible(False)
        layout.addWidget(self.env_note)

        self.status_label = CaptionLabel("", self)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.result_label = CaptionLabel("", self)
        self.result_label.setWordWrap(True)
        self.result_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.result_label)

        footer = QHBoxLayout()
        footer.setSpacing(t.SPACE_SM)
        footer.addStretch(1)
        self.cancel_button = PushButton("取消", self)
        self.cancel_button.clicked.connect(self.reject)
        footer.addWidget(self.cancel_button)
        self.test_button = PushButton("发送测试消息", self)
        self.test_button.clicked.connect(self._on_test_clicked)
        footer.addWidget(self.test_button)
        self.save_button = PrimaryPushButton("保存", self)
        self.save_button.clicked.connect(self._on_save_clicked)
        footer.addWidget(self.save_button)
        layout.addLayout(footer)

        self._fill(config)
        apply_pixel_style(self)

    # ── 构建与展示 ──────────────────────────────────────────────────────────

    @staticmethod
    def _add_field(column: QVBoxLayout, parent, title: str, hint: str, field) -> None:
        column.addWidget(StrongBodyLabel(title, parent))
        if isinstance(field, QHBoxLayout):
            column.addLayout(field)
        else:
            column.addWidget(field)
        caption = CaptionLabel(hint, parent)
        caption.setWordWrap(True)
        caption.setStyleSheet(f"color: {MUTED};")
        column.addWidget(caption)

    def _fill(self, config: qqbot_config.QQBotConfig) -> None:
        self.app_id_edit.setText(config.app_id)
        self.secret_edit.setText(config.client_secret)
        self.openid_edit.setText(config.user_openid)
        self.sandbox_check.setChecked(config.sandbox)
        notice = qqbot_config.effective(self._data_root)
        self.status_label.setText(notice.status_line())
        self.status_label.setStyleSheet(
            f"color: {GREEN if notice.enabled else MUTED};"
        )
        # 本机没存、但系统配置生效时，把「为什么留空也会发」讲清楚。
        using_system = notice.source == qqbot_config.SOURCE_SYSTEM
        self.env_note.setText(
            "系统配置正在生效：本机留空即继续使用该配置；"
            "这里填写并保存后，改为按本机配置发送。" if using_system else ""
        )
        self.env_note.setVisible(using_system)

    def _on_secret_toggle(self, shown: bool) -> None:
        self.secret_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password
        )
        self._secret_toggle.setText("隐藏" if shown else "显示")

    def _collect(self) -> qqbot_config.QQBotConfig:
        return qqbot_config.QQBotConfig(
            app_id=self.app_id_edit.text().strip()[:_FIELD_LIMIT],
            client_secret=self.secret_edit.text().strip()[:_FIELD_LIMIT],
            user_openid=self.openid_edit.text().strip()[:_FIELD_LIMIT],
            sandbox=self.sandbox_check.isChecked(),
        )

    def _show_result(self, text: str, color: str) -> None:
        self.result_label.setText(text)
        self.result_label.setStyleSheet(f"color: {color};")

    # ── 动作 ────────────────────────────────────────────────────────────────

    def _on_test_clicked(self) -> None:
        if self._testing:
            return
        config = self._collect()
        if not config.complete:
            self._show_result("三项都填好之后才能发送测试。", RED)
            return
        self._testing = True
        self.test_button.setEnabled(False)
        self.save_button.setEnabled(False)
        self._show_result("正在发送测试消息……", GOLD)
        environ = config.environ()
        lines: list[str] = []

        def run() -> None:
            ok = False
            try:
                ok = qqbot.send_qqbot_c2c(
                    f"{brand.APP_NAME}：QQ 通知测试",
                    "收到这条说明通知配置可用。",
                    environ=environ,
                    output=lines.append,
                )
            except Exception as error:  # noqa: BLE001 —— 后台线程不能让异常逃出去
                lines.append(f"发送异常：{type(error).__name__}")
            self._bridge.finished.emit(ok, "\n".join(lines))

        threading.Thread(target=run, name="qqbot-test-send", daemon=True).start()

    def _on_test_finished(self, ok: bool, detail: str) -> None:
        self._testing = False
        self.test_button.setEnabled(True)
        self.save_button.setEnabled(True)
        if ok:
            self._show_result("测试消息已发出，到 QQ 私聊中确认。", GREEN)
            self.result_label.setToolTip("")
        else:
            self._show_result(f"发送失败：{detail}", RED)
            self.result_label.setToolTip(detail)

    def _on_save_clicked(self) -> None:
        config = self._collect()
        filled = sum(bool(value) for value in (
            config.app_id, config.client_secret, config.user_openid,
        ))
        if 0 < filled < 3:
            self._show_result("三项要么都填写，要么都留空（留空＝关闭通知）。", RED)
            return
        try:
            if config.complete:
                qqbot_config.save(self._data_root, config)
            else:
                qqbot_config.clear(self._data_root)
        except OSError as error:
            self._show_result(f"保存失败：{error}", RED)
            return
        self._on_saved(config)
        self.accept()
