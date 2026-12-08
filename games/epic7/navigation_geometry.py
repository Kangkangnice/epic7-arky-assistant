"""Reference geometry shared by navigation and read-only lobby calibration.

These regions do not establish page identity or action permission.
"""

REFERENCE_SIZE = (1982, 1132)

LOBBY_ANCHOR_REGIONS: dict[str, tuple[int, int, int, int]] = {
    "lobby_story": (1450, 220, 480, 200),
    "lobby_story_tight_white": (1450, 220, 480, 200),
    "lobby_arena": (1600, 520, 330, 220),
    "lobby_battle": (1650, 430, 332, 220),
    "lobby_quick_menu_button": (1795, 55, 190, 110),
}
