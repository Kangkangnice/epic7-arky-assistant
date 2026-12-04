"""C1 semantic design tokens; no Qt dependency, testable offline."""
INK = "#f1f5ff"
MUTED = "#adbed4"
HEADING = "#f8deb0"
INFO = "#a7c4e2"
SUCCESS = "#8edb89"
WARNING = "#f3c86d"
DANGER_TEXT = "#f4aaa4"
DISABLED_INK = "#9eb3cc"
BG = "#152640"
DEEP = "#101e34"
PANEL = "#213b60"
TILE = "#2b496f"
DIALOG = "#192e4b"
BUTTON = "#315577"
BUTTON_HOVER = "#41698f"
BUTTON_PRESSED = "#223e61"
PRIMARY = "#297b49"
PRIMARY_HOVER = "#2d784a"
PRIMARY_PRESSED = "#205c37"
DANGER = "#87464d"
DANGER_HOVER = "#994e55"
DANGER_PRESSED = "#703940"
SELECTED = "#e0b45e"
SELECTED_INK = "#182840"
DISABLED = "#263b55"
LINK = "#a6d9ff"

# Logical pixels: user-facing content remains a readable CJK font, not pixel glyphs.
FONT_CAPTION = 13
FONT_BODY = 14
FONT_SECTION = 16
FONT_SUBTITLE = 18
FONT_TITLE = 22
SPACE_XS = 4
SPACE_SM = 8
SPACE_MD = 12
SPACE_LG = 16
SPACE_XL = 24
ROW_HEIGHT = 36
CONTROL_HEIGHT = 32

TONE_COLORS = {
    "success": SUCCESS,
    "warning": WARNING,
    "danger": DANGER_TEXT,
    "info": INFO,
    "muted": MUTED,
}


def contrast_ratio(foreground: str, background: str) -> float:
    def luminance(hex_color: str) -> float:
        def linear(x: float) -> float:
            return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
        values = [linear(int(hex_color[i:i + 2], 16) / 255) for i in (1, 3, 5)]
        return sum(a * b for a, b in zip(values, (0.2126, 0.7152, 0.0722), strict=True))
    a, b = sorted((luminance(foreground), luminance(background)))
    return (b + 0.05) / (a + 0.05)
