"""Fixed-point tool: select a bound game pixel, configure interval, start and stop."""

from __future__ import annotations

from typing import Callable
import threading

from PySide6.QtCore import QAbstractNativeEventFilter, QTimer, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QHBoxLayout, QLabel, QSpinBox, QVBoxLayout, QWidget
from qfluentwidgets import (
    InfoBar,
    InfoBarPosition,
    PrimaryPushButton,
    PushButton,
)
from auto_game_unified.desktop_qt.typography import (
    BodyLabel,
    CaptionLabel,
    StrongBodyLabel,
    TitleLabel,
)

from auto_game_unified.core.autoclicker import (
    MAX_INTERVAL_MS,
    MIN_INTERVAL_MS,
    AutoClicker,
    ClickPlan,
    FixedPointBinding,
    cursor_position,
)
from auto_game_unified.core.hotkey import START_HOTKEY_LABEL, WindowsClickerStartHotkey
from auto_game_unified.desktop_qt import brand, design_tokens as t
from auto_game_unified.desktop_qt.mascot import ArkyMascot
from auto_game_unified.desktop_qt.style import HEADING, INK, MUTED, SPIN_BOX_QSS, PixelPanel, apply_pixel_style

# 取点倒计时：给用户时间把鼠标移到目标上。3 秒是「来得及、又不至于等烦」的值。
PICK_COUNTDOWN_SECONDS = 3
# 状态刷新间隔。连点次数是给人看个大概，200 毫秒够用，也不占 CPU。
_REFRESH_MS = 200
# 坐标框的范围。副屏可能在主屏左边/上边（负数），所以要允许负值；
# 上下限给得比任何真实桌面都宽，具体越界由系统自己钳制。
_COORD_LIMIT = 100_000
_DEFAULT_INTERVAL_MS = 500


class _ContentPreview(QLabel):
    """The picker displays only the actual bound game frame, never the desktop."""

    picked = Signal(int, int)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() != Qt.LeftButton:
            return
        point = event.position()
        if 0 <= point.x() < self.width() and 0 <= point.y() < self.height():
            self.picked.emit(int(point.x() * 1920 / self.width()), int(point.y() * 1080 / self.height()))


def _pick_content(parent: QWidget, binding: FixedPointBinding) -> tuple[int, int] | None:
    dialog = QDialog(parent)
    dialog.setWindowTitle("选择游戏内固定点")
    layout = QVBoxLayout(dialog)
    layout.addWidget(BodyLabel(f"{binding.description}：点击画面中的目标位置", dialog))
    screen = parent.screen().availableGeometry()
    width = max(320, min(960, screen.width() - 100, int((screen.height() - 160) * 16 / 9)))
    height = width * 9 // 16
    image = QImage(binding.pixels.data, 1920, 1080, int(binding.pixels.strides[0]), QImage.Format_RGB888).copy()
    preview = _ContentPreview(dialog)
    preview.setFixedSize(width, height)
    preview.setPixmap(QPixmap.fromImage(image).scaled(width, height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
    preview.setCursor(Qt.CrossCursor)
    layout.addWidget(preview)
    chosen: list[tuple[int, int]] = []

    def choose(x: int, y: int) -> None:
        chosen.append((x, y))
        dialog.accept()

    preview.picked.connect(choose)
    dialog.exec()
    return chosen[0] if chosen else None


class _StartEventFilter(QAbstractNativeEventFilter):
    def __init__(self, hotkey: WindowsClickerStartHotkey, start: Callable[[], None]) -> None:
        super().__init__()
        self.hotkey = hotkey
        self.start = start

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        if bytes(event_type) not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            return False, 0
        from ctypes.wintypes import MSG
        event = MSG.from_address(int(message))
        if self.hotkey.matches(int(event.hwnd or 0), event.message, event.wParam):
            self.start()
            return True, 0
        return False, 0


class AutoClickerPage(QWidget):
    """连点器页面。

    ``busy_reason`` 是「现在能不能开」的唯一判据：返回非空字符串就拒绝启动，
    那句话直接显示给用户。页面不去问 worker —— 两套点击同时发会互相干扰，
    但「谁在跑」这件事只有主窗口知道。
    """

    binding_ready = Signal(object, int)

    def __init__(
        self,
        *,
        clicker: AutoClicker,
        busy_reason: Callable[[], str | None],
        bind_target: Callable[[], FixedPointBinding] | None = None,
        parent: QWidget | None = None,
        compact: bool = False,
    ) -> None:
        super().__init__(parent)
        self._clicker = clicker
        self._busy_reason = busy_reason
        self._compact = compact
        self._bind_target = bind_target
        self._binding: FixedPointBinding | None = None
        self._binding_pending = False
        self._binding_generation = 0
        self._binding_error_handled = False
        self.binding_ready.connect(self._complete_binding)
        # 没取过点就不许开始：默认坐标是 (0, 0)，也就是屏幕左上角，
        # 手一抖点下去就会去点开始菜单。
        self._has_position = False
        self._countdown = 0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(t.SPACE_LG, t.SPACE_MD, t.SPACE_LG, t.SPACE_MD)
        outer.setSpacing(t.SPACE_MD)
        if not compact:
            heading = QHBoxLayout()
            emblem = QLabel(self)
            emblem.setPixmap(brand.icon_pixmap("nav-tools", 24, device_pixel_ratio=self.devicePixelRatioF()))
            heading.addWidget(emblem)
            heading.addWidget(TitleLabel("实用工具", self), 1)
            outer.addLayout(heading)

        intro = PixelPanel(self)
        intro_layout = QHBoxLayout(intro)
        intro_layout.setContentsMargins(14, 12, 14, 12)
        intro_text = QVBoxLayout()
        intro_text.setSpacing(2)
        title = StrongBodyLabel("固定点连点器", intro)
        title.setStyleSheet(f"color: {HEADING}; font-size: 16px;")
        intro_text.addWidget(title)
        description = CaptionLabel("独立运行 · 与任务中心互斥", intro)
        description.setStyleSheet(f"color: {MUTED};")
        intro_text.addWidget(description)
        intro_layout.addLayout(intro_text, 1)
        mascot = ArkyMascot(intro, height=68, pose="tools")
        mascot.setFixedWidth(68)
        intro_layout.addWidget(mascot)
        outer.addWidget(intro)

        settings = QVBoxLayout() if compact else QHBoxLayout()
        settings.setSpacing(t.SPACE_MD)
        settings.addWidget(self._build_target_card(), 0 if compact else 1)
        settings.addWidget(self._build_interval_card(), 0 if compact else 1)
        outer.addLayout(settings)
        outer.addWidget(self._build_control_card())
        note = CaptionLabel(
            f"后台模式可按 {START_HOTKEY_LABEL} 启动，长按 P 或点击停止结束。"
            "固定点不会识别页面或判断点击结果，启动前请确认目标及资源安全。",
            self,
        )
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {MUTED};")
        outer.addWidget(note)
        self.hotkey_note = CaptionLabel("", self)
        self.hotkey_note.setWordWrap(True)
        self.hotkey_note.setStyleSheet(f"color: {MUTED};")
        outer.addWidget(self.hotkey_note)
        if not compact:
            outer.addStretch(1)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self._refresh)
        self._refresh_timer.start(_REFRESH_MS)
        self._pick_timer = QTimer(self)
        self._pick_timer.setSingleShot(True)
        self._pick_timer.timeout.connect(self._tick_countdown)

        self._refresh()

    # ── 界面 ────────────────────────────────────────────────────────────────

    def _make_spin(self, low: int, high: int, value: int, *, width: int) -> QSpinBox:
        spin = QSpinBox(self)
        spin.setStyleSheet(SPIN_BOX_QSS)
        spin.setRange(low, high)
        spin.setValue(value)
        spin.setFixedWidth(width)
        return spin

    def _build_target_card(self) -> PixelPanel:
        card = PixelPanel(self)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        title = StrongBodyLabel("目标位置", card)
        title.setStyleSheet(f"color: {HEADING};")
        layout.addWidget(title)
        self.target_mode = QComboBox(card)
        self.target_mode.addItem("所选游戏客户端（后台）", "background")
        self.target_mode.addItem("桌面屏幕（前台，占用鼠标）", "foreground")
        self.target_mode.currentIndexChanged.connect(self._on_target_mode)
        layout.addWidget(self.target_mode)
        hint = CaptionLabel(
            "后台模式从所选游戏的原图拾取坐标，前台模式使用三秒倒计时取点。",
            card,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color: {MUTED};")
        layout.addWidget(hint)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(BodyLabel("X", card))
        self.x_spin = self._make_spin(0, 1919, 0, width=97)
        self.x_spin.valueChanged.connect(self._on_position_edited)
        row.addWidget(self.x_spin)
        row.addSpacing(8)
        row.addWidget(BodyLabel("Y", card))
        self.y_spin = self._make_spin(0, 1079, 0, width=97)
        self.y_spin.valueChanged.connect(self._on_position_edited)
        row.addWidget(self.y_spin)
        row.addStretch(1)
        layout.addLayout(row)
        self.pick_button = PushButton(brand.icon("crosshair"), "拾取游戏位置", card)
        self.pick_button.setMinimumHeight(32)
        self.pick_button.clicked.connect(self._begin_pick)
        layout.addWidget(self.pick_button)

        self.position_note = CaptionLabel("尚未绑定：请先检测游戏环境，再拾取游戏位置。", card)
        self.position_note.setWordWrap(True)
        self.position_note.setStyleSheet(f"color: {MUTED};")
        layout.addWidget(self.position_note)
        return card

    def _build_interval_card(self) -> PixelPanel:
        card = PixelPanel(self)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        title = StrongBodyLabel("点击间隔", card)
        title.setStyleSheet(f"color: {HEADING};")
        layout.addWidget(title)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(BodyLabel("间隔", card))
        self.interval_spin = self._make_spin(
            MIN_INTERVAL_MS, MAX_INTERVAL_MS, _DEFAULT_INTERVAL_MS, width=140
        )
        self.interval_spin.setSingleStep(10)
        self.interval_spin.valueChanged.connect(self._on_interval_edited)
        row.addWidget(self.interval_spin)
        row.addWidget(BodyLabel("毫秒", card))
        row.addStretch(1)
        layout.addLayout(row)

        self.interval_note = CaptionLabel("", card)
        self.interval_note.setWordWrap(True)
        self.interval_note.setStyleSheet(f"color: {MUTED};")
        layout.addWidget(self.interval_note)
        self._on_interval_edited(self.interval_spin.value())
        return card

    def _build_control_card(self) -> PixelPanel:
        card = PixelPanel(self)
        stats = QVBoxLayout(card) if self._compact else QHBoxLayout(card)
        stats.setContentsMargins(16, 12, 16, 12)
        stats.setSpacing(12)
        self.count_label = StrongBodyLabel("0", card)
        self.status_label = StrongBodyLabel("已停止", card)
        self.count_label.setStyleSheet(f"color: {INK}; font-size: 25px; font-weight: 700;")
        self.status_label.setStyleSheet(f"color: {HEADING};")
        self.status_label.setWordWrap(True)
        values = QHBoxLayout() if self._compact else stats
        for title, value in (("累计点击", self.count_label), ("当前状态", self.status_label)):
            column = QVBoxLayout()
            column.setSpacing(2)
            caption = CaptionLabel(title, card)
            caption.setStyleSheet(f"color: {MUTED};")
            column.addWidget(caption)
            column.addWidget(value)
            values.addLayout(column, 1)
        if self._compact:
            stats.addLayout(values)
        buttons = QHBoxLayout() if self._compact else stats
        self.start_button = PrimaryPushButton(brand.icon("play"), "开始连点", card)
        self.start_button.clicked.connect(self._start)
        buttons.addWidget(self.start_button)
        self.stop_button = PushButton(brand.icon("stop"), "停止", card)
        self.stop_button.setProperty("pixelRole", "danger")
        self.stop_button.clicked.connect(self._stop)
        buttons.addWidget(self.stop_button)
        if self._compact:
            stats.addLayout(buttons)
        return card

    # ── 取点 ────────────────────────────────────────────────────────────────

    def _begin_pick(self) -> None:
        if self._clicker.running or self._pick_timer.isActive() or self._countdown > 0:
            return
        if self._binding_pending:
            return
        reason = self._busy_reason()
        if reason:
            self._warn("当前无法取点", reason)
            return
        if self.target_mode.currentData() == "background":
            self._begin_binding()
            return
        self._countdown = PICK_COUNTDOWN_SECONDS
        self.pick_button.setEnabled(False)
        self._tick_countdown()
        self._refresh()

    def _on_target_mode(self, _index: int) -> None:
        self.invalidate_binding()
        background = self.target_mode.currentData() == "background"
        for spin, maximum in ((self.x_spin, 1919), (self.y_spin, 1079)):
            spin.blockSignals(True)
            spin.setRange(0 if background else -_COORD_LIMIT, maximum if background else _COORD_LIMIT)
            spin.setValue(0)
            spin.blockSignals(False)
        self.pick_button.setText("拾取游戏位置" if background else "拾取位置（3 秒）")
        self.position_note.setText("尚未绑定：请拾取游戏位置。" if background else "尚未拾取桌面位置。")
        self._refresh()

    def invalidate_binding(self) -> None:
        self._binding_generation += 1
        self._binding_pending = False
        self._binding = None
        self._has_position = False

    def _begin_binding(self) -> None:
        bind_target = self._bind_target
        if bind_target is None:
            self._warn("无法绑定游戏", "请先检测游戏环境")
            return
        self.invalidate_binding()
        self._binding_pending = True
        generation = self._binding_generation
        self.pick_button.setText("正在获取游戏原图…")
        self._refresh()

        def job() -> None:
            try:
                result: FixedPointBinding | Exception = bind_target()
            except Exception as error:  # noqa: BLE001
                result = error
            try:
                self.binding_ready.emit(result, generation)
            except RuntimeError:
                # The application may have closed; the job never sends input.
                pass

        threading.Thread(target=job, name="fixed-point-preview", daemon=True).start()

    def _complete_binding(self, result, generation: int) -> None:
        if generation != self._binding_generation or not self.isVisible():
            return
        self._binding_pending = False
        self.pick_button.setText("拾取游戏位置")
        reason = self._busy_reason()
        if reason or isinstance(result, Exception):
            self.position_note.setText(f"绑定失败：{reason or result}")
            self._refresh()
            return
        try:
            position = _pick_content(self, result)
        except Exception as error:  # noqa: BLE001
            self.position_note.setText(f"取点失败：{error}")
            self._refresh()
            return
        if position is not None and generation == self._binding_generation:
            self._binding = result
            self.x_spin.setValue(position[0])
            self.y_spin.setValue(position[1])
            self._has_position = True
            self.position_note.setText(f"已绑定：{result.description} · 游戏坐标 {position[0]}, {position[1]}")
        self._refresh()

    def _tick_countdown(self) -> None:
        if self._countdown <= 0:
            self._finish_pick()
            return
        self.pick_button.setText(f"{self._countdown} 秒后取点…")
        self._countdown -= 1
        self._pick_timer.start(1000)

    def _finish_pick(self) -> None:
        self.pick_button.setText("拾取位置")
        try:
            x, y = cursor_position()
        except Exception as error:  # noqa: BLE001 —— 取点失败只是这一次没取到
            self.position_note.setText(f"取点失败：{error}")
            self._refresh()
            return
        self.x_spin.setValue(x)
        self.y_spin.setValue(y)
        self._has_position = True
        self.position_note.setText(f"已取点：（{x}, {y}）")
        self._refresh()

    def _on_position_edited(self, _value: int) -> None:
        """手改坐标也算「取过点」——否则用户明知坐标、却还得空等一下倒计时。"""
        if not self._has_position and (self.target_mode.currentData() == "foreground" or self._binding is not None):
            self._has_position = True
            self.position_note.setText("已手动填写坐标。")
        self._refresh()

    def _on_interval_edited(self, value: int) -> None:
        self.interval_note.setText(
            f"目标间隔 {value / 1000:.2f} 秒（最小 {MIN_INTERVAL_MS} 毫秒）。"
            "后台校验或投递较慢时不补点，实际次数以计数为准。"
        )

    # ── 启停 ────────────────────────────────────────────────────────────────

    def _start(self, *, from_hotkey: bool = False) -> None:
        background = self.target_mode.currentData() == "background"
        if (
            self._clicker.running or self._pick_timer.isActive() or self._binding_pending
            or not self.isVisible() or (from_hotkey and not background)
        ):
            return
        reason = self._busy_reason()
        if reason:
            self._warn("当前无法启动连点器", reason)
            return
        if not self._has_position or (background and self._binding is None):
            self._warn("尚未取点", "需先绑定并拾取目标位置。")
            return
        try:
            plan = ClickPlan(
                x=self.x_spin.value(),
                y=self.y_spin.value(),
                interval_ms=self.interval_spin.value(),
            )
            self._binding_error_handled = False
            self._clicker.start(plan, binding=self._binding if background else None)
        except Exception as error:  # noqa: BLE001 —— 报进状态行，别静默失败
            self._warn("无法启动连点", str(error))
            return
        self.status_label.setText("连点进行中 · 已执行 0 次（长按 P 停止）")
        self._refresh()

    def _stop(self) -> None:
        self._clicker.stop()
        self.status_label.setText("正在停止……")

    # ── 状态 ────────────────────────────────────────────────────────────────

    def _refresh(self) -> None:
        running = self._clicker.running
        if not running and self._clicker.last_error and self._binding is not None and not self._binding_error_handled:
            self._binding_error_handled = True
            self.invalidate_binding()
            self.position_note.setText("后台输入已停止，请重新检测或拾取目标。")
        self.count_label.setText(str(self._clicker.count))
        background = self.target_mode.currentData() == "background"
        ready = not background or self._binding is not None
        editable = not running and not self._binding_pending and not self._pick_timer.isActive()
        self.target_mode.setEnabled(editable)
        self.x_spin.setEnabled(editable and ready)
        self.y_spin.setEnabled(editable and ready)
        self.interval_spin.setEnabled(editable)
        self.start_button.setEnabled(editable and ready and self._has_position)
        self.stop_button.setEnabled(running)
        # 倒计时期间按钮由倒计时自己管，别在这里抢回来。
        if self._countdown == 0 and not self._pick_timer.isActive():
            self.pick_button.setEnabled(editable)
        if running:
            self.status_label.setText(
                f"连点进行中 · 已执行 {self._clicker.count} 次（长按 P 停止）"
            )
        elif self._clicker.last_error:
            self.status_label.setText(f"已停止：{self._clicker.last_error}")
        else:
            self.status_label.setText("已停止")

    def _warn(self, title: str, content: str) -> None:
        """InfoBar 的版本间签名有差异；挂了就写进状态行，绝不让提示把界面弄崩。"""
        try:
            InfoBar.warning(
                title=title,
                content=content,
                parent=self,
                duration=4000,
                position=InfoBarPosition.TOP,
            )
        except Exception:  # noqa: BLE001
            self.status_label.setText(f"{title}：{content}")


class AutoClickerDialog(QDialog):
    """One modeless tool window; closing it removes all pending input."""

    def __init__(self, *, clicker: AutoClicker, busy_reason: Callable[[], str | None],
                 bind_target: Callable[[], FixedPointBinding] | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("固定点连点器")
        self.setWindowIcon(brand.app_icon())
        self.setModal(False)
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tool = AutoClickerPage(
            clicker=clicker, busy_reason=busy_reason, bind_target=bind_target, parent=self, compact=True,
        )
        layout.addWidget(self.tool)
        self.hotkey_note = self.tool.hotkey_note
        self._start_hotkey = WindowsClickerStartHotkey()
        self._hotkey_filter = _StartEventFilter(
            self._start_hotkey, lambda: self.tool._start(from_hotkey=True),
        )
        self._hotkey_installed = False
        apply_pixel_style(self)
        self.setMinimumHeight(self.tool.heightForWidth(self.minimumWidth()))

    def done(self, result: int) -> None:
        # Escape, title-bar close and reject all share the same stop path.
        self.tool._clicker.stop()
        self.tool._pick_timer.stop()
        self.tool._countdown = 0
        self.tool.invalidate_binding()
        self.tool.position_note.setText("工具已关闭，再次使用需重新拾取目标。")
        self.tool.pick_button.setText("拾取游戏位置" if self.tool.target_mode.currentData() == "background" else "拾取位置（3 秒）")
        self._start_hotkey.unregister()
        if self._hotkey_installed:
            QApplication.instance().removeNativeEventFilter(self._hotkey_filter)
            self._hotkey_installed = False
        self.tool._refresh()
        self.tool._refresh_timer.stop()
        super().done(result)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.tool._refresh()
        self.tool._refresh_timer.start(_REFRESH_MS)
        if not self._hotkey_installed:
            if self._start_hotkey.register(int(self.winId())):
                QApplication.instance().installNativeEventFilter(self._hotkey_filter)
                self._hotkey_installed = True
                self.hotkey_note.setText(f"后台快捷键：{START_HOTKEY_LABEL}")
            else:
                self.hotkey_note.setText("快捷键不可用（系统注册失败），仍可点击按钮启动。")
