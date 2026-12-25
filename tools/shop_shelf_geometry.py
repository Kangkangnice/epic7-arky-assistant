"""Read-only shelf geometry view for the native shop review pilot.

The validated geometry helpers live in the shared evidence layer; this module
keeps the historical import names used by offline tools and tests.
"""
from auto_game_unified.games.epic7.evidence.shop_refresh import (
    ShelfGeometry,
    admits_stroke,
    covered_slots,
    load_shelf_divider,
    rail_pixels as _rail_pixels,
    read_geometry,
    stroke_corridor_continuous,
)

__all__ = [
    "ShelfGeometry", "_rail_pixels", "admits_stroke", "covered_slots",
    "load_shelf_divider", "read_geometry", "stroke_corridor_continuous",
]
