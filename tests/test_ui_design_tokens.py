"""Check actual semantic foreground/background pairs, not just individual colors."""
from auto_game_unified.desktop_qt import design_tokens as t


def test_text_roles_on_dark_surfaces():
    for surface in (t.BG, t.DEEP, t.PANEL, t.TILE, t.DIALOG):
        for foreground in (t.INK, t.MUTED, t.HEADING, t.INFO, t.SUCCESS,
                           t.WARNING, t.DANGER_TEXT, t.LINK):
            assert t.contrast_ratio(foreground, surface) >= 4.5, (foreground, surface)


def test_button_states():
    for background in (t.BUTTON, t.BUTTON_HOVER, t.BUTTON_PRESSED,
                       t.PRIMARY, t.PRIMARY_HOVER, t.PRIMARY_PRESSED,
                       t.DANGER, t.DANGER_HOVER, t.DANGER_PRESSED):
        assert t.contrast_ratio(t.INK, background) >= 4.5, background
    for background in (t.SELECTED, "#e2b75f", "#efc674"):
        assert t.contrast_ratio(t.SELECTED_INK, background) >= 4.5
    assert t.contrast_ratio(t.DISABLED_INK, t.DISABLED) >= 4.5


def test_contrast_reference_and_regression():
    assert t.contrast_ratio("#000000", "#ffffff") == 21
    assert t.contrast_ratio("#000000", t.DIALOG) < 4.5
    assert t.contrast_ratio(t.INK, "#36965b") < 4.5
