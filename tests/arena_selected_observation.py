"""Local selected-opponent evidence, and explicit decision-test observations.

The archived recording contains a window border and incomplete game pixels.
Only intact, unscaled regions are retained; these are not complete game frames.
Full-frame state-machine tests use genuine original list frames merely as a
transport carrier and explicitly inject the two measured anchor observations.
"""
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from auto_game_unified.games.epic7.arena import ArenaStateMachine


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
LOCAL = FIXTURES / "epic7_arena_selected"


def selected_roi(name):
    return np.asarray(Image.open(LOCAL / f"selected_{name}_roi.png").convert("RGB"))


def selected_carrier():
    """Genuine list original, not a photograph of a selected opponent."""
    return np.asarray(Image.open(
        FIXTURES / "epic7_arena" / "failed_first_opponent.png"
    ).convert("RGB"))


def selected_anchor(machine, key):
    pixels = selected_roi("bottom")
    assert pixels.shape == (229, 520, 3)
    left, top, width, height = machine._REGIONS[key]
    assert left == 700 and width == 520
    assert top + height == 1080
    # The source stops three rows before the nominal bottom edge. The intact
    # matched controls are inside the region, so no replacement pixels are made.
    crop = pixels[top - 848:]
    size = (crop.shape[1], crop.shape[0])
    match = machine._locate_window(crop, key, (0, 0, *size), size)
    assert match is not None
    return replace(match, center=(left + match.center[0], top + match.center[1]))


def selected_observation(carrier):
    """Explicit controlled anchor observations, only for this exact carrier object."""
    actual = ArenaStateMachine._locate
    readings = {}

    def locate(machine, screen, key):
        if screen is carrier and key in ("challenge", "list_ready"):
            cache_key = (id(machine), key)
            if cache_key not in readings:
                readings[cache_key] = selected_anchor(machine, key)
            return readings[cache_key]
        return actual(machine, screen, key)

    return patch.object(ArenaStateMachine, "_locate", locate)


def controlled_selected_screen(test_case):
    carrier = selected_carrier()
    observation = selected_observation(carrier)
    observation.start()
    test_case.addCleanup(observation.stop)
    return carrier
