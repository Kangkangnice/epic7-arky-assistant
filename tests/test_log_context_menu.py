"""The read-only log's actual Qt context menu must remain readable."""
from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
pytest.importorskip("qfluentwidgets")

from PySide6.QtWidgets import QApplication, QPlainTextEdit, QWidget  # noqa: E402

from auto_game_unified.desktop_qt import design_tokens as t  # noqa: E402
from auto_game_unified.desktop_qt.style import apply_c1_palette, apply_pixel_style  # noqa: E402


def test_readonly_log_menu_has_visible_action_text():
    app = QApplication.instance() or QApplication([])
    root = QWidget()
    editor = QPlainTextEdit(root)
    editor.setReadOnly(True)
    editor.setPlainText("log entry")
    editor.selectAll()
    apply_c1_palette(root)
    apply_pixel_style(root)
    menu = editor.createStandardContextMenu()
    try:
        menu.show()
        app.processEvents()
        menu.setActiveAction(None)
        app.processEvents()
        image = menu.grab().toImage()
        scale = image.devicePixelRatio()
        actions = [action for action in menu.actions()
                   if not action.isSeparator() and action.isEnabled()]
        assert len(actions) >= 2
        for action in actions:
            rect = menu.actionGeometry(action)
            # Inspect the real painted row rather than only the stylesheet string.
            pixels = [
                image.pixelColor(x, y).name()
                for y in range(int(rect.top() * scale), int((rect.bottom() + 1) * scale))
                for x in range(int(rect.left() * scale), int((rect.right() + 1) * scale))
            ]
            assert t.DEEP in pixels, action.text()
            assert any(t.contrast_ratio(color, t.DEEP) >= 4.5 for color in pixels), action.text()
    finally:
        menu.close()
        root.close()
