"""Shared lobby calibration anchors, with no platform-dependent parameters.

This module supplies calibration evidence after a caller independently identifies
the foreground as lobby. It does not navigate, click, or authorize an action.
Until the retrospective and real-session tests pass, callers use it only in
read-only calibration experiments.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from auto_game_unified.core import frame_geometry, matcher
from auto_game_unified.core.vision_session import Anchor, ViewportProfile, calibrate
from .navigation import Epic7Navigator, NavigationTemplates, REFERENCE_SIZE


@dataclass(frozen=True)
class LobbyCalibration:
    story: Anchor
    story_white: Anchor
    arena: Anchor
    battle: Anchor
    menu: Anchor

    @classmethod
    def load(cls, template_root: Path) -> LobbyCalibration:
        directory = template_root / "navigation"

        def anchor(name: str, threshold: float, mode: str = matcher.MATCH_MODE_RAW) -> Anchor:
            return Anchor(
                matcher.load_template(str(directory / f"{name}.png")),
                Epic7Navigator._REGIONS[name], threshold, REFERENCE_SIZE, mode,
            )

        # Reuse the existing lobby identity's thresholds. The menu icon is
        # independent of the two lobby labels, and is never white-masked.
        return cls(
            anchor("lobby_story", 0.80),
            anchor("lobby_story_tight_white", 0.90, matcher.MATCH_MODE_WHITE_MASK),
            anchor("lobby_arena", 0.82),
            anchor("lobby_battle", 0.82),
            anchor("lobby_quick_menu_button", 0.82),
        )

    @classmethod
    def from_navigation(cls, templates: NavigationTemplates) -> LobbyCalibration:
        """Reuse the already loaded shared templates, without extra file I/O."""
        def anchor(name: str, threshold: float, mode: str = matcher.MATCH_MODE_RAW) -> Anchor:
            return Anchor(getattr(templates, name), Epic7Navigator._REGIONS[name],
                          threshold, REFERENCE_SIZE, mode)
        return cls(
            anchor("lobby_story", 0.80),
            anchor("lobby_story_tight_white", 0.90, matcher.MATCH_MODE_WHITE_MASK),
            anchor("lobby_arena", 0.82),
            anchor("lobby_battle", 0.82),
            anchor("lobby_quick_menu_button", 0.82),
        )

    def _visible(self, screen: np.ndarray, anchor: Anchor) -> bool:
        scan = matcher.scan_unique_template(
            screen, anchor.template, anchor.threshold, anchor.region,
            anchor.reference_size, mode=anchor.mode,
        )
        return (
            scan.rejection is None and scan.best is not None
            and scan.best.score >= anchor.threshold
        )

    def measure(
        self, screen: np.ndarray, *, foreground_is_lobby: bool,
    ) -> ViewportProfile | None:
        if not foreground_is_lobby:
            return None
        if screen.ndim != 3 or screen.shape[2] != 3 or screen.size == 0:
            return None
        def for_frame(anchor: Anchor) -> Anchor:
            if screen.shape[:2] != frame_geometry.RENDER_SIZE[::-1]:
                return anchor
            x, y, w, h = frame_geometry.visible_reference_region(anchor.region)
            return replace(anchor, region=(x, y - frame_geometry.LEGACY_TOP, w, h),
                           reference_size=frame_geometry.RENDER_SIZE)

        menu = for_frame(self.menu)
        width, height = menu.reference_size
        if abs(screen.shape[1] / width - screen.shape[0] / height) > 0.02:
            return None
        # A known foreground does not establish native-scale visibility.
        # Measure every independent anchor set at the existing bounded steps;
        # a failed native attempt must not preclude measuring local UI scale.
        profiles = [
            profile
            for story in (for_frame(self.story), for_frame(self.story_white))
            for secondary in (for_frame(self.arena), for_frame(self.battle))
            if (profile := calibrate(screen, (story, secondary, menu))) is not None
        ]
        if not profiles or max(p.scale for p in profiles) - min(p.scale for p in profiles) > 0.0100001:
            return None
        return profiles[0]
