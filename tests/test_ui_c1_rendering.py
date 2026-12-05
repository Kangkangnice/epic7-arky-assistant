"""C1 视觉治理的 Qt 离屏**实际渲染**回归。

只量像素，不看 ``styleSheet()`` 里有没有色值：真实背景可能是图片、透明层或
第三方 QSS，写进样式表不等于最终显示正确。全部用例只驱动显示层，不启动任务、
不发 QQ、不触发关机、不点击业务按钮。
"""

from __future__ import annotations

import os

import numpy as np
import pytest


MIN_RATIO = 4.5
# 背景占比低于此值说明测到的是插画/渐变而不是纯色面，色值对比度没有意义。
FLAT_SHARE = 0.40
STATES = ("default", "running", "stopping", "stopped", "success", "failure", "awaiting_confirmation")


# ── 像素测量 ────────────────────────────────────────────────────────────────
def _luminance(rgb: tuple[int, int, int]) -> float:
    def linear(value: float) -> float:
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(channel / 255) for channel in rgb)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _hex(color: str) -> tuple[int, int, int]:
    color = color.lstrip("#")
    return int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)


def contrast_ratio(foreground: str, background: str) -> float:
    low, high = sorted((_luminance(_hex(foreground)), _luminance(_hex(background))))
    return (high + 0.05) / (low + 0.05)


def _to_hex(value: int) -> str:
    return "#%02x%02x%02x" % ((value >> 16) & 255, (value >> 8) & 255, value & 255)


def measure(image, rect):
    """返回 (背景, 文字, 对比度, 背景占比)；测不到文字时返回 None。"""
    from PySide6.QtGui import QImage

    rect = rect.intersected(image.rect())
    if rect.width() < 4 or rect.height() < 4:
        return None
    sub = image.copy(rect).convertToFormat(QImage.Format.Format_RGB888)
    width, height, stride = sub.width(), sub.height(), sub.bytesPerLine()
    buffer = np.frombuffer(sub.constBits(), dtype=np.uint8, count=stride * height)
    pixels = buffer.reshape(height, stride)[:, : width * 3].reshape(-1, 3)
    packed = (
        pixels[:, 0].astype(np.int64) << 16
        | pixels[:, 1].astype(np.int64) << 8
        | pixels[:, 2].astype(np.int64)
    )
    values, counts = np.unique(packed, return_counts=True)
    order = np.argsort(-counts)
    total = int(counts.sum())
    background = _to_hex(int(values[order[0]]))
    share = int(counts[order[0]]) / total
    floor = max(3, int(total * 0.002))
    best, best_ratio = None, 0.0
    for index in order[1:]:
        if counts[index] < floor:
            break
        candidate = _to_hex(int(values[index]))
        ratio = contrast_ratio(candidate, background)
        if ratio > best_ratio:
            best, best_ratio = candidate, ratio
    if best is None:
        return None
    return background, best, best_ratio, share


def _device_rect(root, logical):
    ratio = root.devicePixelRatioF()
    if abs(ratio - 1.0) < 1e-6:
        return logical
    from PySide6.QtCore import QRect

    return QRect(
        round(logical.x() * ratio), round(logical.y() * ratio),
        round(logical.width() * ratio), round(logical.height() * ratio),
    )


def _text_rect(widget, root):
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QPushButton, QStyle, QStyleOptionButton, QToolButton

    if isinstance(widget, QCheckBox):
        option = QStyleOptionButton()
        widget.initStyleOption(option)
        contents = widget.style().subElementRect(QStyle.SubElement.SE_CheckBoxContents, option, widget)
        if contents.width() < 4:
            return None
        return QRect(widget.mapTo(root, contents.topLeft()), contents.size())
    rect = QRect(widget.mapTo(root, QPoint(0, 0)), widget.size())
    if isinstance(widget, (QPushButton, QToolButton, QLineEdit, QComboBox)):
        # 像素边框会污染文字测量，内缩掉。
        rect = rect.adjusted(4, 4, -4, -4)
    return rect


def _fully_inside_clip_chain(widget, root):
    """控件是否完整落在窗口和每一层滚动视口里；被裁掉一半的像素不属于它自己。"""
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QAbstractScrollArea

    if not root.rect().contains(QRect(widget.mapTo(root, QPoint(0, 0)), widget.size())):
        return False
    node = widget.parentWidget()
    while node is not None and node is not root:
        if isinstance(node, QAbstractScrollArea):
            viewport = node.viewport()
            mapped = QRect(widget.mapTo(viewport, QPoint(0, 0)), widget.size())
            if not viewport.rect().contains(mapped):
                return False
        node = node.parentWidget()
    return True


def sweep(root, image):
    """量出所有可见文字控件的最终前景/背景；返回未达标的条目。"""
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import (
        QCheckBox, QComboBox, QLabel, QLineEdit, QListWidget, QPushButton, QToolButton, QWidget,
    )

    targets = []
    for widget in root.findChildren(QWidget):
        if not isinstance(widget, (QLabel, QPushButton, QToolButton, QLineEdit, QComboBox, QCheckBox)):
            continue
        if not widget.isVisible():
            continue
        # 被滚动区裁掉或被别的层盖住的控件，量到的只会是别人的像素；只量完整可见的。
        if not _fully_inside_clip_chain(widget, root) or widget.visibleRegion().isEmpty():
            continue
        if not isinstance(widget, QLineEdit) and not widget.text():
            continue
        rect = _text_rect(widget, root)
        if rect is not None:
            targets.append((rect, f"{type(widget).__name__} {widget.text()[:16]!r}"))
    for widget in root.findChildren(QListWidget):
        if not widget.isVisible():
            continue
        viewport = widget.viewport().rect()
        for row in range(widget.count()):
            item = widget.item(row)
            item_rect = widget.visualItemRect(item)
            if item_rect.isValid() and item.text() and viewport.contains(item_rect):
                top_left = widget.mapTo(root, item_rect.topLeft())
                targets.append((QRect(top_left, item_rect.size()), f"list item {item.text()[:16]!r}"))

    violations = []
    for logical, label in targets:
        measured = measure(image, _device_rect(root, logical))
        if measured is None:
            continue
        background, text, ratio, share = measured
        if share < FLAT_SHARE:
            continue
        if ratio < MIN_RATIO:
            violations.append(f"{label}: {text} on {background} = {ratio:.2f}")
    return violations


# ── 夹具 ────────────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def c1_window(tmp_path_factory, monkeypatch_module):
    monkeypatch_module.setenv("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM") or "offscreen")
    pytest.importorskip("PySide6")
    pytest.importorskip("qfluentwidgets")
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    from auto_game_unified.desktop.controller import DesktopController
    from auto_game_unified.desktop.worker import WorkerController
    from auto_game_unified.desktop_qt.app import QtDesktopWindow, apply_theme, configure_qt

    configure_qt()
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    monkeypatch_module.setattr(QtDesktopWindow, "_ensure_consent", lambda self: None)
    monkeypatch_module.setattr(QtDesktopWindow, "_start_update_check", lambda self: None)
    root = tmp_path_factory.mktemp("c1")
    worker = WorkerController(repo_parent=root, data_root=root)
    window = QtDesktopWindow(
        controller=DesktopController(worker=worker),
        worker=worker,
        data_root=root,
        template_root=root,
    )
    window.show()
    app.processEvents()
    try:
        yield window, root
    finally:
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()


@pytest.fixture(scope="module")
def monkeypatch_module():
    from _pytest.monkeypatch import MonkeyPatch

    patcher = MonkeyPatch()
    try:
        yield patcher
    finally:
        patcher.undo()


def _drive(window, state: str) -> None:
    """只改显示层：悬浮条的呈现状态 + 结论带，不碰 worker。"""
    floating = window.floating
    if state == "default":
        window._render_run()
        return
    floating.start_run([("arena", "竞技场"), ("world_boss", "世界首领战")])
    floating.note_line("竞技场")
    floating.append_log("开始执行 竞技场")
    if state == "stopping":
        floating.stop_requested()
    elif state == "stopped":
        floating.stop_requested()
        floating.finish(130)
    elif state == "success":
        floating.finish(0)
    elif state == "failure":
        floating.finish(1)
    elif state == "awaiting_confirmation":
        floating._outcome = "awaiting_confirmation"
        floating._refresh()
    window._render_run()
    if state in {"success", "failure", "stopped", "awaiting_confirmation"}:
        window._show_verdict(
            "2026-12-04 21:00:00",
            "每日任务结果：完成 1 项",
            ("已中止：手动停止",),
            0 if state == "success" else 1,
        )


# ── 用例 ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("state", STATES)
def test_no_low_contrast_text_in_any_run_state(c1_window, state):
    from PySide6.QtWidgets import QApplication

    window, _ = c1_window
    window.resize(1180, 800)
    _drive(window, state)
    QApplication.processEvents()
    assert sweep(window, window.grab().toImage()) == []


def test_theme_reload_keeps_explicit_foreground(c1_window):
    """系统主题切到浅色后，C1 深蓝底上不能出现黑字。"""
    from PySide6.QtWidgets import QApplication
    from qfluentwidgets import Theme, setTheme

    window, _ = c1_window
    window.resize(1180, 800)
    _drive(window, "default")
    setTheme(Theme.LIGHT)
    QApplication.processEvents()
    try:
        assert sweep(window, window.grab().toImage()) == []
    finally:
        setTheme(Theme.DARK)
        QApplication.processEvents()


def test_qq_dialog_title_is_legible(c1_window):
    from PySide6.QtCore import QCoreApplication, QEvent
    from PySide6.QtWidgets import QApplication

    from auto_game_unified.core import qqbot_config
    from auto_game_unified.desktop_qt.qqbot_dialog import QQNotifyDialog

    window, root = c1_window
    dialog = QQNotifyDialog(
        window, data_root=root, config=qqbot_config.QQBotConfig(), on_saved=lambda config: None
    )
    dialog.show()
    QApplication.processEvents()
    try:
        assert sweep(dialog, dialog.grab().toImage()) == []
    finally:
        dialog.close()
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QApplication.processEvents()


def test_caption_and_body_labels_keep_their_roles(c1_window):
    """普通 Caption / Body 不是靠主题默认色，量出来必须达标。"""
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QApplication

    window, _ = c1_window
    window.resize(1180, 800)
    _drive(window, "default")
    QApplication.processEvents()
    image = window.grab().toImage()
    # The old persistent hint label is now an info button; cover the actual
    # replacement caption here and verify the full startup hint separately.
    assert window.hint_label.isVisible()
    assert window.hint_label.toolTip()
    for name in ("run_state_label", "status_label", "selection_summary"):
        widget = getattr(window, name)
        measured = measure(image, _device_rect(window, QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())))
        assert measured is not None, name
        background, text, ratio, share = measured
        assert share >= FLAT_SHARE, f"{name} 背景不是纯色面，无法判定"
        assert ratio >= MIN_RATIO, f"{name}: {text} on {background} = {ratio:.2f}"


@pytest.mark.parametrize("kind", ("push", "primary", "pill"))
def test_button_states_are_legible(c1_window, kind):
    """真实样式表下的 normal / hover / pressed / disabled；不点业务按钮。"""
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QGridLayout, QWidget
    from qfluentwidgets import PillPushButton, PrimaryPushButton, PushButton

    from auto_game_unified.desktop_qt import style as style_module

    factory = {"push": PushButton, "primary": PrimaryPushButton, "pill": PillPushButton}[kind]
    host = QWidget()
    grid = QGridLayout(host)
    buttons = {}
    for row, state in enumerate(("normal", "hover", "pressed", "disabled")):
        button = factory("开始任务")
        if kind == "primary":
            button.setProperty("pixelRole", "primary")
        grid.addWidget(button, row, 0)
        buttons[state] = button
    buttons["disabled"].setEnabled(False)
    style_module.apply_pixel_style(host)
    host.show()
    QApplication.processEvents()
    try:
        for state, button in buttons.items():
            if state == "hover":
                QTest.mouseMove(button, button.rect().center())
                QApplication.processEvents()
            elif state == "pressed":
                button.setDown(True)
                QApplication.processEvents()
            image = host.grab().toImage()
            logical = QRect(button.mapTo(host, QPoint(0, 0)), button.size()).adjusted(4, 4, -4, -4)
            measured = measure(image, _device_rect(host, logical))
            assert measured is not None, f"{kind}/{state}"
            background, text, ratio, share = measured
            assert ratio >= MIN_RATIO, f"{kind}/{state}: {text} on {background} = {ratio:.2f}"
            if state == "pressed":
                button.setDown(False)
    finally:
        host.close()
        host.deleteLater()
        QApplication.processEvents()


@pytest.mark.parametrize("cancel_shutdown", (False, True))
def test_footer_actions_stay_visible_at_minimum_size(c1_window, cancel_shutdown):
    """860×560 下主操作与安全停止都不能出界或互相遮挡；取消关机出现时也一样。"""
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtWidgets import QApplication

    window, _ = c1_window
    window.resize(860, 560)
    window.cancel_shutdown_button.setVisible(cancel_shutdown)
    window.resize(860, 560)  # 触发一次 resizeEvent，让底栏重排
    QApplication.processEvents()

    names = (
        "cancel_shutdown_button", "qqbot_button",
        "stop_button", "start_button", "run_state_label",
        "shutdown_switch", "reminder_switch", "reminder_label",
    )
    rects = {}
    for name in names:
        widget = getattr(window, name)
        if not widget.isVisible():
            continue
        rect = QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())
        assert window.rect().contains(rect), f"{name} 超出窗口: {rect}"
        rects[name] = rect
    assert "stop_button" in rects, "安全停止按钮不可见"
    assert "start_button" in rects, "开始任务按钮不可见"
    for name in ("qqbot_button", "shutdown_switch", "reminder_switch", "run_state_label"):
        assert name in rects, f"{name} 不可见"
    assert ("cancel_shutdown_button" in rects) == cancel_shutdown
    assert not window.export_button.isVisible(), "手动导出应仅在运行日志出现"
    items = list(rects.items())
    for index, (first, rect_a) in enumerate(items):
        for second, rect_b in items[index + 1:]:
            assert not rect_a.intersects(rect_b), f"{first} 与 {second} 重叠"


def test_log_bubble_rows_are_legible(c1_window):
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    window, _ = c1_window
    floating = window.floating
    for line in ("开始执行 竞技场", "竞技场 完成", "世界首领战 失败：网络超时"):
        floating.append_log(line)
    panel = floating.panel
    panel.show()
    QApplication.processEvents()
    panel._show_actions()
    QApplication.processEvents()
    QTest.qWait(500)
    try:
        for name in ("_bubble", "_log_bubble"):
            bubble = getattr(panel, name)
            assert bubble.isVisible(), f"{name} 未打开"
            assert sweep(bubble, bubble.grab().toImage()) == [], name
    finally:
        panel._dismiss_bubbles(immediate=True)
        panel.hide()
        QApplication.processEvents()
