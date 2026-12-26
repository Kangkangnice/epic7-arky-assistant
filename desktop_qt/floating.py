"""Native, non-activating companion for the current desktop run."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Iterable, Sequence

from PySide6.QtCore import (
    QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTime, QTimer, QVariantAnimation, Signal,
)
from PySide6.QtGui import QColor, QCursor, QPainter, QPen, QScreen, QTextBlockFormat, QTextCursor, QTextOption
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTextEdit, QWidget

from auto_game_unified.desktop.run_progress import (
    FAILURE,
    IDLE,
    OUTCOME_LABELS,
    RUNNING,
    STOPPED,
    STOPPING,
    SUCCESS,
    RunProgress,
)
from auto_game_unified.desktop_qt import brand
from auto_game_unified.desktop_qt.mascot import ArkyAnimation, ArkyMascot

STRIP_WIDTH = 130
STRIP_HEIGHT = 164
_RIGHT_GAP = 88
_BOTTOM_GAP = 26
_BUBBLE_WIDTH = 102
_BUBBLE_HEIGHT = 105
_LOG_WIDTH = 328
# 固定高度：五条短记录的可视空间。记录完整换行，内容超出时在固定气泡内滚动。
_LOG_HEIGHT = 132
_LOG_ROW_HEIGHT = 16
_LOG_TAIL = 12
_LOG_GAP = 6
_LOG_ROWS = 5
_LOG_TIMESTAMP = re.compile(r"^(?:\d{4}-\d{2}-\d{2}[ T])?(\d{2}:\d{2}:\d{2})\s+(.+)$")
_ART_SIZE = 122
_ART_TOP = -24
_ART_X = (STRIP_WIDTH - _ART_SIZE) // 2
_WINDOW_FLAGS = (
    Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
)

_DEFAULT_PALETTE = ("#81a8d0", "#eac272", "#f3f6ff", "#e2b964", "#ffe4a1")
_PALETTES = {
    SUCCESS: ("#84b995", "#a8db9e", "#a4e3a4", "#79c77c", "#c6efb7"),
    FAILURE: ("#b77c87", "#daa1a2", "#f4aaa4", "#bc6975", "#bc6975"),
    STOPPED: ("#b2917b", "#e4b485", "#f0bd88", "#d4a569", "#ffe1aa"),
}

_FRAME_ART = """
<defs>
  <linearGradient id="edge" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#f1f8ff"/>
    <stop offset=".18" stop-color="{rim}"/>
    <stop offset=".52" stop-color="#d3e6fc"/>
    <stop offset=".84" stop-color="{rim}"/>
    <stop offset="1" stop-color="#537299"/>
  </linearGradient>
  <linearGradient id="face" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#354e76"/>
    <stop offset=".45" stop-color="#223b60"/>
    <stop offset="1" stop-color="#142742"/>
  </linearGradient>
</defs>
<g stroke-linejoin="round" fill="none">
  <path d="{outline}" stroke="#09172f" stroke-width="8"/>
  <path d="{outline}" stroke="url(#edge)" stroke-width="5.5"/>
  <path d="{outline}" stroke="#355074" stroke-width="2.5"/>
  <path d="{outline}" stroke="{rim}" stroke-width=".8" fill="url(#face)"/>
</g>
"""
_PLAQUE_OUTLINE = "M31 5H99Q124 5 124 30V101Q124 126 99 126H31Q6 126 6 101V30Q6 5 31 5Z"
_PLAQUE_TRIM = """
<g fill="{accent}" stroke="#604c40" stroke-width=".65">
  <path d="M6 24L10 30L6 36L2 30Z M124 24L128 30L124 36L120 30Z"/>
  <path d="M44 126H59L65 122L71 126H86L71 127L65 130L59 127Z"/>
</g>
<path fill="#fff6d0" d="M6 26L7 30L6 32L4 30Z M124 26L125 30L124 32L122 30Z"/>
<path fill="none" stroke="{accent}" stroke-width="1.5" stroke-linecap="round" d="M11 104Q13 119 29 121M119 104Q117 119 101 121"/>
<path fill="none" stroke="#b9d3e8" stroke-opacity="0.84" stroke-width="2.6" stroke-linecap="round" d="M110.26 12.89Q114.70 15.28 116.75 20.05"/>
<circle cx="118.06" cy="24.59" r="1.65" fill="#b9d3e8" fill-opacity="0.8"/>
"""
_BUBBLE_QSS = """
QPushButton {
    background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #fff0be,stop:1 #e6b363); color: #182a45; border: 1px solid;
    border-color: #ffe2a0 #9b7438 #9b7438 #ffe2a0;
    border-radius: 8px; padding-left: 6px; text-align: left; font-size: 11px; font-weight: 600;
}
QPushButton:hover { background: #ffe3a4; border-color: #fff0bf; }
QPushButton#runStripMinimize {
    background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #c8edce,stop:1 #80bd93); color: #22452d;
    border-color: #e0f6e4 #4b875e #4b875e #e0f6e4;
}
QPushButton#runStripMinimize:hover { background: #d2f1d7; }
QPushButton#runStripStop {
    background: qlineargradient(x1:0,y1:0,x2:0,y2:1,stop:0 #aa5c68,stop:1 #7c394d); color: #fff8f1;
    border-color: #e0a2a0 #6b3948 #6b3948 #e0a2a0;
}
QPushButton#runStripStop:hover:enabled { background: #bd6b70; }
QPushButton#runStripStop:disabled {
    background: #382f41; color: #d8c9ce; border-color: #6c5769 #403548 #403548 #6c5769;
}
"""


def _svg(view_box: str, paths: str) -> QSvgRenderer:
    return QSvgRenderer(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view_box}">{paths}</svg>'.encode()
    )


def _prepare_window(widget: QWidget) -> None:
    widget.setAttribute(Qt.WA_TranslucentBackground)
    widget.setAttribute(Qt.WA_ShowWithoutActivating)
    widget.setFocusPolicy(Qt.NoFocus)


class _HoverBubble(QWidget):
    """A transient tool window keeps the companion's position and hit area stable."""

    pointer_entered = Signal()
    pointer_left = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, _WINDOW_FLAGS)
        _prepare_window(self)
        self._opening = False
        self._frame = QRectF(1, 1, 0, 0)
        self._settled = QRectF(0, 0, 1, 1)
        self._animation = QVariantAnimation(self)
        self._animation.valueChanged.connect(self._set_frame)
        self._animation.finished.connect(self._finish_motion)

    def open(self) -> None:
        if self._opening:
            return
        start_frame = self._frame if self.isVisible() else None
        self._opening = True
        self.show()
        self._play_motion(start_frame)

    def dismiss(self, *, immediate: bool = False) -> None:
        if immediate:
            self._opening = False
            self._animation.stop()
            self.hide()
        elif self._opening:
            self._opening = False
            self._play_motion()

    def _play_motion(self, start_frame: QRectF | None = None) -> None:
        self._animation.stop()
        if not brand.motion_enabled():
            self._finish_motion()
            return
        self._animation.setDuration(210 if self._opening else 140)
        self._show_content(0)
        folded = QRectF(0, 2, .97, .97)
        if self._opening:
            frames = [(0.0, start_frame if start_frame is not None else folded), (1.0, self._settled)]
        else:
            frames = [(0.0, self._frame), (1.0, folded)]
        self._animation.setKeyValues(frames)
        self._animation.setCurrentTime(0)
        self._frame = frames[0][1]
        self._animation.start()

    def _set_frame(self, frame: QRectF) -> None:
        self._frame = frame
        if self._opening:
            self._show_content(self._animation.currentTime())
        self.update()

    def _finish_motion(self) -> None:
        if self._opening:
            self._frame = self._settled
            self._show_content(210)
            self.update()
        else:
            self.hide()

    def enterEvent(self, event) -> None:  # noqa: N802
        self.pointer_entered.emit()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.pointer_left.emit()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        if self._animation.state() == QVariantAnimation.Running:
            elapsed = self._animation.currentTime()
            opacity = min(1.0, elapsed / 120) if self._opening else max(0.0, 1 - elapsed / 140)
            painter.setOpacity(opacity)
        self._paint_frame(painter, self._frame)

    @staticmethod
    def _scale_frame(painter: QPainter, frame: QRectF, anchor: QPointF) -> None:
        painter.translate(anchor + frame.topLeft())
        painter.scale(frame.width(), frame.height())
        painter.translate(-anchor)


class _ActionBubble(_HoverBubble):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("runStripBubble")
        self.setFixedSize(_BUBBLE_WIDTH, _BUBBLE_HEIGHT)
        self.setStyleSheet(_BUBBLE_QSS)
        body = self.rect().adjusted(9, 0, 0, 0)
        self._art = _svg(f"0 0 {_BUBBLE_WIDTH} {_BUBBLE_HEIGHT}", _bubble_art(body, "left", 48))
        self._left = False
        self.minimize_button = self._button("runStripMinimize", "最小化", "collapse")
        self.restore_button = self._button("runStripRestore", "返回主窗", "nav-logs")
        self.stop_button = self._button("runStripStop", "安全停止", "stop")

    def _button(self, name: str, label: str, icon: str) -> QPushButton:
        button = QPushButton(brand.icon(icon, 12), label, self)
        button.setObjectName(name)
        button.setFocusPolicy(Qt.NoFocus)
        button.setCursor(Qt.PointingHandCursor)
        button.setIconSize(QSize(12, 12))
        return button

    def open_at(self, plaque: QRect, area: QRect) -> None:
        left = plaque.x() + plaque.width() - 20
        self._left = left + self.width() > area.right() + 1
        if self._left:
            left = plaque.x() - self.width() + 20
        top = plaque.y() + (-18 if plaque.y() - area.top() >= 26 else 7)
        self.move(
            max(area.left(), min(left, area.right() - self.width() + 1)),
            max(area.top(), min(top, area.bottom() - self.height() + 1)),
        )
        self.open()

    def _show_content(self, elapsed: int) -> None:
        x = 10 if self._left else 18
        for index, button in enumerate((self.minimize_button, self.restore_button, self.stop_button)):
            button.setGeometry(x, 11 + index * 29, 74, 25)
            button.setVisible(elapsed >= 120)

    def _paint_frame(self, painter: QPainter, frame: QRectF) -> None:
        if self._left:
            painter.translate(self.width(), 0)
            painter.scale(-1, 1)
        self._scale_frame(painter, frame, QPointF(8, self.height() * .48))
        self._art.render(painter, QRectF(0, 0, self.width(), self.height()))


def _bubble_art(body: QRect, side: str, tail: int) -> str:
    left, top, right, bottom = body.adjusted(5, 5, -5, -5).getCoords()
    top_tip = f"H{tail - 10} l10 -11 10 11" if side == "top" else ""
    right_tip = f"V{tail - 10} l11 10 -11 10" if side == "right" else ""
    bottom_tip = f"H{tail + 10} l-10 11 -10 -11" if side == "bottom" else ""
    left_tip = f"V{tail + 10} l-10 -10 10 -10" if side == "left" else ""
    radius = 14
    outline = (
        f"M{left+radius} {top} {top_tip}"
        f"H{right-radius} Q{right} {top} {right} {top+radius} {right_tip}"
        f"V{bottom-radius} Q{right} {bottom} {right-radius} {bottom} {bottom_tip}"
        f"H{left+radius} Q{left} {bottom} {left} {bottom-radius} {left_tip}"
        f"V{top+radius} Q{left} {top} {left+radius} {top}Z"
    )
    return _FRAME_ART.format(outline=outline, rim=_DEFAULT_PALETTE[0])


class _LogBubble(_HoverBubble):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("runStripLogBubble")
        self.setAccessibleName("实时日志")
        self._heading = QLabel("实时日志", self)
        self._heading.setStyleSheet("color: #ffe2a0; font-size: 12px; font-weight: 700;")
        self._scroll = QTextEdit(self, objectName="runStripLogText")
        self._scroll.setReadOnly(True)
        self._scroll.setAcceptRichText(False)
        self._scroll.setFocusPolicy(Qt.NoFocus)
        self._scroll.setFrameShape(QTextEdit.NoFrame)
        self._scroll.setLineWrapMode(QTextEdit.WidgetWidth)
        self._scroll.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.document().setDocumentMargin(0)
        self._scroll.setStyleSheet("""
            QTextEdit { background: transparent; color: #eef4ff; font-size: 11px; border: none; }
            QScrollBar:vertical { background: transparent; width: 6px; margin: 0; }
            QScrollBar::handle:vertical {
                background: #6b88ad; min-height: 14px; border-radius: 3px;
            }
            QScrollBar::handle:vertical:hover { background: #9ebcdb; }
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
        """)
        self._heading.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._follow_timer = QTimer(self, interval=0, singleShot=True)
        self._follow_timer.timeout.connect(self._scroll_to_latest)
        self._lines: tuple[str, ...] = ()
        self._shape: tuple[str, int, int, int] | None = None
        self._placement: tuple[QRect, QRect, QRect, QRect] | None = None

    def _scroll_to_latest(self) -> None:
        bar = self._scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _render_rows(self) -> None:
        """Keep all retained plain text; wrap even unbroken words and scroll."""
        bar = self._scroll.verticalScrollBar()
        follow = self._follow_timer.isActive() or bar.value() >= bar.maximum()
        position = bar.value()
        text = "\n".join(self._lines[-_LOG_ROWS:])
        if self._scroll.toPlainText() != text:
            self._scroll.setPlainText(text)
            cursor = QTextCursor(self._scroll.document())
            cursor.select(QTextCursor.Document)
            block = QTextBlockFormat()
            block.setLineHeight(_LOG_ROW_HEIGHT, QTextBlockFormat.MinimumHeight.value)
            cursor.mergeBlockFormat(block)
        if follow:
            # The scroll range may settle on the subsequent layout event.
            self._scroll_to_latest()
            self._follow_timer.start()
        else:
            bar.setValue(position)

    def open_at(self, plaque: QRect, overhang: QRect, action: QRect, area: QRect) -> None:
        self._placement = (plaque, overhang, action, area)
        width = min(_LOG_WIDTH, area.width())
        x = max(area.left(), min(plaque.center().x() - width // 2, area.right() - width + 1))
        above = overhang.top() if overhang.isValid() else plaque.top()
        left = plaque.left() - _LOG_GAP
        right = plaque.right() + _LOG_GAP + 1
        left_width = min(width, left - area.left())
        right_width = min(width, area.right() - right + 1)
        center_y = plaque.center().y()
        candidates = (
            ("top", QRect(x, plaque.bottom() + _LOG_GAP + 1, width, _LOG_HEIGHT)),
            ("bottom", QRect(x, above - _LOG_GAP - _LOG_HEIGHT, width, _LOG_HEIGHT)),
            ("right", QRect(left - left_width, center_y - _LOG_HEIGHT // 2, left_width, _LOG_HEIGHT)),
            ("left", QRect(right, center_y - _LOG_HEIGHT // 2, right_width, _LOG_HEIGHT)),
        )
        for side, bounds in candidates:
            if bounds.width() < 148 or not area.contains(bounds) or bounds.intersects(action):
                continue
            vertical = side in {"top", "bottom"}
            if vertical:
                tail = plaque.center().x() - bounds.x()
            else:
                tail = center_y - bounds.y()
            tail = max(34, min(tail, (bounds.width() if vertical else bounds.height()) - 34))
            self._place(bounds, side, tail)
            self.open()
            return
        self.dismiss(immediate=True)

    def _place(self, bounds: QRect, side: str, tail: int) -> None:
        shape = (side, tail, bounds.width(), bounds.height())
        changed = shape != self._shape
        self.setGeometry(bounds)
        self._shape = shape
        if not changed:
            return
        body = self.rect().adjusted(
            _LOG_TAIL if side == "left" else 0,
            _LOG_TAIL if side == "top" else 0,
            -_LOG_TAIL if side == "right" else 0,
            -_LOG_TAIL if side == "bottom" else 0,
        )
        self._art = _svg(f"0 0 {self.width()} {self.height()}", _bubble_art(body, side, tail))
        self._anchor = {
            "top": QPointF(tail, 5),
            "bottom": QPointF(tail, self.height() - 6),
            "left": QPointF(5, tail),
            "right": QPointF(self.width() - 6, tail),
        }[side]
        self._heading.setGeometry(body.x() + 16, body.y() + 10, body.width() - 32, 17)
        self._layout_rows()

    def _layout_rows(self) -> None:
        if self._shape is None:
            return
        side = self._shape[0]
        body = self.rect().adjusted(
            _LOG_TAIL if side == "left" else 0,
            _LOG_TAIL if side == "top" else 0,
            -_LOG_TAIL if side == "right" else 0,
            -_LOG_TAIL if side == "bottom" else 0,
        )
        self._scroll.setGeometry(body.x() + 16, body.y() + 28, body.width() - 32,
                                 body.height() - 38)
        self._render_rows()

    def set_lines(self, lines: Iterable[str]) -> None:
        self._lines = tuple(lines)
        self._render_rows()

    def _show_content(self, elapsed: int) -> None:
        visible = elapsed >= 120
        self._heading.setVisible(visible)
        was_visible = self._scroll.isVisible()
        self._scroll.setVisible(visible)
        if visible and not was_visible:
            self._follow_timer.start()

    def _paint_frame(self, painter: QPainter, frame: QRectF) -> None:
        self._scale_frame(painter, frame, self._anchor)
        self._art.render(painter, QRectF(self.rect()))


class _MascotOverhang(QWidget):
    """Complete the sprite above the plaque while leaving desktop input untouched."""

    def __init__(self, parent: QWidget, animation: ArkyAnimation) -> None:
        super().__init__(parent, _WINDOW_FLAGS | Qt.WindowTransparentForInput)
        _prepare_window(self)
        self.setObjectName("runStripMascotOverhang")
        self._animation = animation
        animation.frame_changed.connect(self.update)

    def paintEvent(self, event) -> None:  # noqa: N802
        art = self._animation.pixmap(round(_ART_SIZE * self.devicePixelRatioF()))
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        target = QRectF(0, self.height() + _ART_TOP, _ART_SIZE, _ART_SIZE)
        painter.drawPixmap(target.translated(self._animation.offset(_ART_SIZE)), art, QRectF(art.rect()))


class _ProgressRing(QWidget):
    """A fixed-size gauge. Unknown progress is rendered as an indeterminate arc."""
    def __init__(self, parent: QWidget, diameter: int, name: str) -> None:
        super().__init__(parent)
        self.setFixedSize(diameter, diameter)
        self.setAccessibleName(name)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._fraction: float | None = 0
        self._label = ""
        self._color = QColor("#eac272")
        self._angle = 0.0
        self._moving = False
        # Qt shares a time-based animation clock with the mascot and hover
        # bubbles. Keep the 1.3 s revolution while drawing interpolated angles.
        self._spin = QVariantAnimation(self, duration=1300)
        self._spin.setStartValue(0.0)
        self._spin.setEndValue(360.0)
        self._spin.setLoopCount(-1)
        self._spin.valueChanged.connect(self._advance)

    def set_value(self, label: str, fraction: float | None, color: str, *, moving: bool = False) -> None:
        self._label, self._fraction, self._color = label, fraction, QColor(color)
        self.setAccessibleDescription(label)
        self._moving = moving and fraction is None
        self._sync_animation()
        self.update()

    def _sync_animation(self) -> None:
        if self._moving and self.isVisible() and brand.motion_enabled():
            if self._spin.state() != QVariantAnimation.Running:
                self._spin.start()
        else:
            self._spin.stop()

    def _advance(self, angle: float) -> None:
        self._angle = angle
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_animation()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._spin.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        pen = QPen(QColor("#13253b"), 4)
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        painter.drawEllipse(rect)
        pen.setColor(self._color)
        painter.setPen(pen)
        if self._fraction is None:
            painter.drawArc(rect, round((90 - self._angle) * 16), -108 * 16)
        elif self._fraction > 0:
            painter.drawArc(rect, 90 * 16, -round(min(1, self._fraction) * 5760))
        font = self.font()
        font.setPixelSize(10 if self.width() < 45 else 12)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#f3f6ff"))
        painter.drawText(self.rect(), Qt.AlignCenter, self._label)


class RunPanel(QWidget):
    """Always-on-top plaque with a shared mascot, route progress and hover bubbles."""

    open_main_requested = Signal()
    minimize_requested = Signal()
    stop_clicked = Signal()
    drag_moved = Signal(QPoint, QPoint)
    drag_finished = Signal()

    def __init__(self, animation: ArkyAnimation) -> None:
        super().__init__(None, _WINDOW_FLAGS)
        _prepare_window(self)
        self.setObjectName("runStrip")
        self.setAccessibleName("任务运行浮窗")
        self.setAccessibleDescription("悬停展开操作和实时日志，拖动调整位置")
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.setFixedSize(STRIP_WIDTH, STRIP_HEIGHT)
        self._press: QPoint | None = None
        self._offset = QPoint()
        self._dragged = False
        self._route_mode = "pending"
        self._palette = None
        self._plaque = QSvgRenderer(self)
        self._close_timer = QTimer(self, interval=160, singleShot=True)
        self._close_timer.timeout.connect(self._dismiss_when_clear)

        self._mascot = ArkyMascot(self, height=_ART_SIZE, animation=animation)
        self._mascot.setGeometry(_ART_X, _ART_TOP, _ART_SIZE, _ART_SIZE)
        self._overhang = _MascotOverhang(self, animation)
        self._icon = QLabel(self, objectName="runStripIcon")
        self._icon.setFixedSize(22, 22)
        self._title = QLabel(self, objectName="runStripTitle", textFormat=Qt.PlainText)
        self._current_ring = _ProgressRing(self, 38, "当前任务进度")
        self._current_ring.move(19, 109)
        self._total_ring = _ProgressRing(self, 50, "总路线处理进度")
        self._total_ring.move(66, 101)
        for widget in (self._mascot, self._icon, self._title):
            widget.setAttribute(Qt.WA_TransparentForMouseEvents)

        self._bubble = _ActionBubble(self)
        self._bubble.pointer_entered.connect(self._show_actions)
        self._bubble.pointer_left.connect(self._close_timer.start)
        self._bubble.minimize_button.clicked.connect(self.minimize_requested.emit)
        self._bubble.restore_button.clicked.connect(self.open_main_requested.emit)
        self._bubble.stop_button.clicked.connect(self.stop_clicked.emit)
        self._log_bubble = _LogBubble(self)
        self._log_bubble.pointer_entered.connect(self._show_actions)
        self._log_bubble.pointer_left.connect(self._close_timer.start)

    def set_presentation(self, progress: RunProgress, outcome: str, notice: str = "") -> None:
        palette = _PALETTES.get(STOPPED if outcome == STOPPING else outcome, _DEFAULT_PALETTE)
        rim, accent, title, bar, highlight = palette
        if palette != self._palette:
            self._palette = palette
            paths = _FRAME_ART.format(outline=_PLAQUE_OUTLINE, rim=rim) + _PLAQUE_TRIM.format(accent=accent)
            self._plaque = _svg(f"0 0 {STRIP_WIDTH} 132", paths)
            self._title.setStyleSheet(f"color: {title}; font-size: 12px; font-weight: 700;")

        if progress.active_mode:
            self._route_mode = progress.active_mode
        elif not progress.total_count:
            self._route_mode = "pending"
        self._icon.setProperty("routeMode", self._route_mode)
        self._icon.setPixmap(
            brand.icon_pixmap(self._route_mode, 22, device_pixel_ratio=self.devicePixelRatioF())
        )
        line = notice or (progress.active_label if outcome == RUNNING else "") or OUTCOME_LABELS[outcome]
        self._title.setAccessibleName(line)
        self._title.setToolTip(notice)
        self._icon.setVisible(not notice)
        icon_width = 0 if notice else 26
        line = self._title.fontMetrics().elidedText(line, Qt.ElideLeft if notice else Qt.ElideRight, STRIP_WIDTH - 16 - icon_width)
        label_width = self._title.fontMetrics().horizontalAdvance(line)
        x = (STRIP_WIDTH - icon_width - label_width) // 2
        self._icon.move(x, 73)
        self._title.setGeometry(x + icon_width, 73, label_width + 2, 22)
        self._title.setText(line)
        count, total = progress.processed_count, progress.total_count
        fraction = progress.current_fraction
        # 无固定目标量的路线只在确认正常完成后显示满环，不能猜测运行中的比例。
        terminal_completion = fraction is None and progress.current_completed
        if terminal_completion:
            fraction = 1.0
        current_label = "运行" if fraction is None and outcome == RUNNING else (
            "—" if fraction is None else f"{int(fraction * 100 + 1e-8)}%"
        )
        self._current_ring.setAccessibleName("当前任务时间进度" if progress.current_is_elapsed else "当前任务进度")
        tooltip = "当前路线已确认完成（无固定总量）" if terminal_completion else (
            "已用时间 / 设定时长（非业务完成量）" if progress.current_is_elapsed else "已确认完成量 / 目标量"
        )
        self._current_ring.setToolTip(tooltip)
        self._current_ring.set_value(current_label, fraction if fraction is not None else (None if outcome == RUNNING else 0),
                                     bar, moving=outcome == RUNNING)
        self._total_ring.set_value(f"{count}/{total}", count / total if total else 0, rim)
        self._bubble.stop_button.setEnabled(outcome == RUNNING)
        self.update()

    def set_log_lines(self, lines: Iterable[str]) -> None:
        self._log_bubble.set_lines(lines)

    def _show_actions(self) -> None:
        if self._press is None and self.isVisible():
            self._close_timer.stop()
            plaque = self.frameGeometry()
            screen = QApplication.screenAt(plaque.center()) or self.screen()
            area = screen.availableGeometry()
            self._bubble.open_at(plaque, area)
            overhang = self._overhang.frameGeometry() if self._overhang.isVisible() else QRect()
            self._log_bubble.open_at(plaque, overhang, self._bubble.frameGeometry(), area)

    def _dismiss_when_clear(self) -> None:
        if not self._bubble.isVisible():
            return
        pointer = QCursor.pos()
        # The expanded edges cover the gaps between the plaque and the tails.
        if any(
            widget.isVisible() and widget.frameGeometry().adjusted(-8, -8, 8, 8).contains(pointer)
            for widget in (self, self._bubble, self._log_bubble, self._overhang)
        ):
            self._close_timer.start()
        else:
            self._dismiss_bubbles()

    def _dismiss_bubbles(self, *, immediate: bool = False) -> None:
        self._bubble.dismiss(immediate=immediate)
        self._log_bubble.dismiss(immediate=immediate)

    def _place_overhang(self) -> None:
        bounds = self.frameGeometry()
        screen = QApplication.screenAt(bounds.center()) or self.screen()
        height = min(-_ART_TOP, bounds.top() - screen.availableGeometry().top())
        if height <= 0:
            self._overhang.hide()
            return
        self._overhang.setGeometry(bounds.x() + _ART_X, bounds.y() - height, _ART_SIZE, height)
        self._overhang.show()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        self._plaque.render(painter, QRectF(0, 32, self.width(), self.height() - 32))

    def enterEvent(self, event) -> None:  # noqa: N802
        self._show_actions()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._bubble.isVisible():
            self._close_timer.start()
        super().leaveEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        self._place_overhang()
        super().showEvent(event)

    def moveEvent(self, event) -> None:  # noqa: N802
        if self.isVisible():
            self._place_overhang()
        super().moveEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._dismiss_bubbles(immediate=True)
        self._overhang.hide()
        self._close_timer.stop()
        super().hideEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        self._press = event.globalPosition().toPoint()
        self._offset = self._press - self.pos()
        self._dragged = False
        event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._press is None:
            self._show_actions()
            super().mouseMoveEvent(event)
            return
        point = event.globalPosition().toPoint()
        if not self._dragged and (point - self._press).manhattanLength() >= QApplication.startDragDistance():
            self._dragged = True
            self._dismiss_bubbles(immediate=True)
            self._close_timer.stop()
        if self._dragged:
            self.drag_moved.emit(point - self._offset, point)
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton or self._press is None:
            super().mouseReleaseEvent(event)
            return
        self._press = None
        if self._dragged:
            self.drag_finished.emit()
        if self.rect().contains(event.position().toPoint()):
            self._show_actions()
        event.accept()


class FloatingRunner(QObject):
    """Own the shared run presentation and companion placement."""

    presentation_changed = Signal()
    stop_clicked = Signal()
    open_main_requested = Signal()
    minimize_requested = Signal()
    position_changed = Signal(object)

    def __init__(
        self,
        position: tuple[int, int] | None = None,
        *,
        animation: ArkyAnimation | None = None,
    ) -> None:
        super().__init__()
        self.animation = animation if animation is not None else ArkyAnimation(self)
        self.panel = RunPanel(self.animation)
        self.panel.open_main_requested.connect(self.open_main_requested.emit)
        self.panel.minimize_requested.connect(self.minimize_requested.emit)
        self.panel.stop_clicked.connect(self.stop_clicked.emit)
        self.panel.drag_moved.connect(self._move_on_drag)
        self.panel.drag_finished.connect(self._remember_position)
        self._position = position
        self._progress = RunProgress(())
        self._log_lines: deque[str] = deque(maxlen=_LOG_ROWS)
        self._outcome = IDLE
        self._notice = ""
        self._refresh()

    @property
    def progress(self) -> RunProgress:
        return self._progress

    @property
    def outcome(self) -> str:
        return self._outcome

    @property
    def status_text(self) -> str:
        if self._notice:
            return self._notice
        if self.outcome == RUNNING:
            if self.progress.active_label:
                return f"执行中 · {self.progress.active_label}"
            return "正在确认运行结果"
        return OUTCOME_LABELS[self.outcome]

    def start_run(self, routes: Sequence[tuple[str, str]]) -> None:
        self._progress = RunProgress(routes, legacy_mode_lines=False)
        self._log_lines.clear()
        self.panel.set_log_lines(self._log_lines)
        self._notice = ""
        self.animation.set_state(IDLE)
        self._outcome = RUNNING if routes else IDLE
        self._refresh()

    def note_line(self, line: str) -> None:
        self._progress.note_line(line)
        self._refresh()

    def append_log(self, line: str) -> None:
        for received in line.splitlines():
            received = received.strip()
            if not received:
                continue
            timestamped = _LOG_TIMESTAMP.match(received)
            if timestamped:
                stamp, message = timestamped.groups()
            else:
                stamp, message = QTime.currentTime().toString("HH:mm:ss"), received
            self._log_lines.append(f"{stamp}  {message}")
        self.panel.set_log_lines(self._log_lines)

    def finish(self, exit_code: int | None = 0) -> None:
        stopped = self.outcome in {STOPPING, STOPPED} or exit_code == 130
        self._progress.finish(complete_current=not stopped and exit_code == 0)
        self._outcome = STOPPED if stopped else self._progress.outcome(exit_code)
        self._refresh()

    def stop_requested(self) -> None:
        if self.outcome == RUNNING:
            self._outcome = STOPPING
            self._refresh()

    def set_status_notice(self, text: str) -> None:
        self._notice = text
        self._refresh()

    def show_strip(self) -> None:
        position = QPoint(*self._position) if self._position is not None else None
        screen = None
        if position is not None:
            center = position + QPoint(STRIP_WIDTH // 2, STRIP_HEIGHT // 2)
            screen = QApplication.screenAt(center) or QApplication.screenAt(position)
        self._place(position, screen or QApplication.primaryScreen())
        if self._position is not None and self.panel.pos().toTuple() != self._position:
            self._remember_position()
        self.panel.show()

    def hide_all(self) -> None:
        self.panel.hide()

    def _refresh(self) -> None:
        animation_state = {
            RUNNING: RUNNING,
            SUCCESS: SUCCESS,
            FAILURE: FAILURE,
            STOPPING: STOPPED,
            STOPPED: STOPPED,
        }.get(self.outcome, IDLE)
        self.animation.set_state(animation_state)
        self.panel.set_presentation(self.progress, self.outcome, self._notice)
        self.presentation_changed.emit()

    def _move_on_drag(self, position: QPoint, pointer: QPoint) -> None:
        screen = QApplication.screenAt(pointer) or self.panel.screen()
        self._place(position, screen)

    def _place(self, position: QPoint | None, screen: QScreen | None) -> None:
        if screen is None:
            return
        area = screen.availableGeometry()
        max_x = max(area.left(), area.right() - self.panel.width() + 1)
        max_y = max(area.top(), area.bottom() - self.panel.height() + 1)
        if position is None:
            position = QPoint(max_x - _RIGHT_GAP, max_y - _BOTTOM_GAP)
        x = max(area.left(), min(position.x(), max_x))
        y = max(area.top(), min(position.y(), max_y))
        self.panel.move(x, y)

    def _remember_position(self) -> None:
        self._position = self.panel.pos().toTuple()
        self.position_changed.emit(self._position)
