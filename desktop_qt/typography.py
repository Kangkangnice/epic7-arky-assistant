"""Fluent labels with explicit C1 roles, independent of the OS light/dark setting."""
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication
from qfluentwidgets import (
    BodyLabel as _BodyLabel,
    CaptionLabel as _CaptionLabel,
    StrongBodyLabel as _StrongBodyLabel,
    SubtitleLabel as _SubtitleLabel,
    TitleLabel as _TitleLabel,
)
from auto_game_unified.desktop_qt import design_tokens as t


def set_label_color(label, color: str) -> None:
    """Use Fluent's public API; never clear its stylesheet to restore a state."""
    if label.property("arkyTextColor") == color:
        return
    label.setTextColor(QColor(color), QColor(color))
    label.setProperty("arkyTextColor", color)


def _apply_type(label, color: str, size: int) -> None:
    set_label_color(label, color)
    font = label.font()
    font.setFamily(QApplication.font().family())
    font.setPixelSize(size)
    label.setFont(font)


class BodyLabel(_BodyLabel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_type(self, t.INK, t.FONT_BODY)


class CaptionLabel(_CaptionLabel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_type(self, t.MUTED, t.FONT_CAPTION)


class StrongBodyLabel(_StrongBodyLabel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_type(self, t.INK, t.FONT_BODY)


class SubtitleLabel(_SubtitleLabel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_type(self, t.INK, t.FONT_SUBTITLE)


class TitleLabel(_TitleLabel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _apply_type(self, t.HEADING, t.FONT_TITLE)
