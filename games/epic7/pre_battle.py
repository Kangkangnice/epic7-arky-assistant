from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path

import numpy as np

from auto_game_unified.core.frame_geometry import to_render_point, visible_reference_region
from auto_game_unified.core.recognition_trace import trace_reference_window
from auto_game_unified.core.matcher import (
    Match,
    load_template,
    locate_with_fallback,
)
from auto_game_unified.games.epic7.evidence.pre_battle import (
    QUICK_BUTTON_THRESHOLD,
    QUICK_SWITCH_THRESHOLD,
    REFERENCE_SIZE,
    REGION,
    PreBattleEvidenceState,
    classify_pre_battle_evidence,
)


class PreBattleMode(Enum):
    NORMAL = "normal"
    QUICK = "quick"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class QuickBattleTemplates:
    quick_button: np.ndarray
    quick_switch: np.ndarray


@dataclass(frozen=True)
class PreBattleObservation:
    mode: PreBattleMode
    normal_score: float = 0.0
    quick_score: float = 0.0
    switch_score: float = 0.0
    switch_point: tuple[int, int] | None = None
    # 快速战斗宽按钮的点击中心。只有按钮模板过阈才有值；模拟器上主线那版宽按钮
    # 不达阈（见下方注释），PC 由共享文字兜底定位到同一按钮；未匹配时为 None，
    # 调用方应退回切换动作。
    quick_point: tuple[int, int] | None = None


def load_quick_battle_templates(template_dir: Path) -> QuickBattleTemplates:
    return QuickBattleTemplates(
        quick_button=load_template(str(template_dir / "quick_battle_button.png")),
        quick_switch=load_template(str(template_dir / "quick_battle_switch.png")),
    )


def load_simulator_quick_battle_detector(
    template_dir: Path,
) -> "QuickBattleDetector | None":
    template_root = (
        template_dir.parent
        if template_dir.name in {"story", "repeat", "expedition"}
        else template_dir
    )
    if template_root.name != "templates":
        return None
    return QuickBattleDetector(
        load_quick_battle_templates(template_root / "global")
    )


class QuickBattleDetector:
    """Classify a simulator pre-battle page without inspecting animated heroes."""

    _REFERENCE_SIZE = REFERENCE_SIZE
    _REGION = REGION
    _BUTTON_THRESHOLD = QUICK_BUTTON_THRESHOLD
    _SWITCH_THRESHOLD = QUICK_SWITCH_THRESHOLD

    def __init__(self, templates: QuickBattleTemplates) -> None:
        self.templates = templates

    def _locate(
        self,
        screen: np.ndarray,
        name: str,
        template: np.ndarray,
        threshold: float,
        *,
        text: bool = False,
        content_pixels: bool = False,
    ):
        # 与路线共用同一套兜底口径：模拟器仍是原样比对；PC 文字类锚点按
        # AtomEvidence.text_fallback 的方式走低通 + 近原生尺度，阈值不放宽。
        if content_pixels:
            x, y, w, h = visible_reference_region(self._REGION)
            with trace_reference_window(screen, screen, self._REGION) as roi:
                match = locate_with_fallback(
                    name, roi, template, threshold,
                    region=(0, 0, w, h), reference_size=(w, h), text=text,
                )
            if match is None:
                return None
            point = (match.center[0] + x, match.center[1] + y)
            if to_render_point(point) is None:
                return None
            return replace(match, center=point)
        return locate_with_fallback(
            name,
            screen,
            template,
            threshold,
            region=self._REGION,
            reference_size=self._REFERENCE_SIZE,
            text=text,
        )

    def observe(
        self,
        screen: np.ndarray,
        *,
        normal_start: Match | None,
        content_pixels: bool = False,
    ) -> PreBattleObservation:
        geometry = {"content_pixels": True} if content_pixels else {}
        quick = self._locate(
            screen,
            "quick_battle_button",
            self.templates.quick_button,
            self._BUTTON_THRESHOLD,
            text=True,
            **geometry,
        )
        switch = self._locate(
            screen,
            "quick_battle_switch",
            self.templates.quick_switch,
            self._SWITCH_THRESHOLD,
            **geometry,
        )
        state = classify_pre_battle_evidence(
            normal_observed=normal_start is not None,
            quick_observed=quick is not None,
            switch_observed=switch is not None,
        )
        if state is PreBattleEvidenceState.NORMAL:
            return PreBattleObservation(
                PreBattleMode.NORMAL,
                normal_score=normal_start.score,
            )
        if state is PreBattleEvidenceState.QUICK:
            # QUICK 只由「切换控件」保证（见 classify_pre_battle_evidence）。
            # 按钮模板不参与判定：模拟器主线宽按钮只有 0.7341，PC 靠文字兜底
            # 才认得出（0.9141）；没认出来时 quick_point 为 None，退回切换动作。
            return PreBattleObservation(
                PreBattleMode.QUICK,
                quick_score=quick.score if quick is not None else 0.0,
                switch_score=switch.score if switch is not None else 0.0,
                switch_point=switch.center if switch is not None else None,
                quick_point=quick.center if quick is not None else None,
            )
        return PreBattleObservation(PreBattleMode.UNKNOWN)


def observe_pre_battle(
    detector: QuickBattleDetector | None,
    screen: np.ndarray,
    *,
    normal_start: Match | None,
) -> PreBattleObservation:
    if detector is not None:
        return detector.observe(screen, normal_start=normal_start)
    if normal_start is not None:
        return PreBattleObservation(
            PreBattleMode.NORMAL,
            normal_score=normal_start.score,
        )
    return PreBattleObservation(PreBattleMode.UNKNOWN)
