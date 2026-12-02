"""Shared lobby calibration anchors, with no platform-dependent parameters.

This module supplies calibration evidence after a caller independently identifies
the foreground as lobby. It does not navigate, click, or authorize an action.
Until the retrospective and real-session tests pass, callers use it only in
read-only calibration experiments.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from auto_game_unified.core import matcher
from auto_game_unified.core.vision_session import Anchor, ViewportProfile, calibrate
from .navigation import Epic7Navigator, REFERENCE_SIZE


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
        if abs(screen.shape[1] / REFERENCE_SIZE[0] - screen.shape[0] / REFERENCE_SIZE[1]) > 0.02:
            return None
        story = self.story if self._visible(screen, self.story) else self.story_white
        if not self._visible(screen, story) or not self._visible(screen, self.menu):
            return None
        # Arena and battle search regions overlap. They are alternatives, not
        # two independent calibration votes. A conflicting estimate is rejected.
        profiles = [
            profile for secondary in (self.arena, self.battle)
            if self._visible(screen, secondary)
            if (profile := calibrate(screen, (story, secondary, self.menu))) is not None
        ]
        if not profiles or max(p.scale for p in profiles) - min(p.scale for p in profiles) > 0.0100001:
            return None
        return profiles[0]
