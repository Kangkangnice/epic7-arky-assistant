from collections.abc import Callable
from enum import Enum
from pathlib import Path

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.battle_supervisor import BattleUiPresence
from auto_game_unified.core.matcher import MATCH_MODE_WHITE_MASK, load_template, measure_template_score
from auto_game_unified.games.epic7.evidence import labyrinth_stone as labyrinth_evidence
from auto_game_unified.games.epic7.evidence import story as story_evidence


def visible_auto_glyph(template: np.ndarray) -> np.ndarray:
    """Keep the control centre while removing margins above the physical screen."""
    # Story / Tower / Expedition share a 97 px glyph centred at y=44..46.
    # The Arena glyph is 110 px tall and can be centred at y=38.
    if template.shape[:2] == (97, 100):
        return template[4:-4]
    if template.shape[:2] == (110, 105):
        return template[17:-17]
    return template


class BattleControls(Enum):
    AUTO_CONTROLS = "auto_controls"
    MANUAL_CONTROLS = "manual_controls"
    TRANSITION = "transition"


_REFERENCE_SIZE = frame_geometry.REFERENCE_SIZE
_CONTROL_ROI = frame_geometry.ContentSearchRegion((1400, 888, 520, 192))
_AUTO_CONTROL_CENTERS = (1505, 1623, 1740, 1858)
_MANUAL_CONTROL_CENTERS = (1534, 1683, 1834)

# 双端共用一套布局及基准画布；同模板双端实帧落点相差约 1 像素。
# PC 识别异常先核对截图画布口径（docs/PC_TEMPLATE_MIGRATION.md），不得盲加专用坐标。


def _reference_frame(screen: np.ndarray) -> np.ndarray:
    if screen.shape[:2] == (_REFERENCE_SIZE[1], _REFERENCE_SIZE[0]):
        return screen
    return cv2.resize(screen, _REFERENCE_SIZE, interpolation=cv2.INTER_AREA)


def observe_battle_controls(screen: np.ndarray) -> BattleControls:
    """Classify stable lower-right battle controls, ignoring scene artwork."""
    if screen.shape == (frame_geometry.RENDER_SIZE[1], frame_geometry.RENDER_SIZE[0], 3):
        return observe_battle_controls_content(screen)
    frame = _reference_frame(screen)

    roi = frame_geometry.read_content_roi(frame_geometry.render_view(frame), _CONTROL_ROI).pixels

    def has_legacy_padding() -> bool:
        return (
            not frame[:frame_geometry.LEGACY_TOP].any()
            and not frame[:, frame_geometry.RENDER_SIZE[0]:].any()
        )

    return _classify_controls(roi, has_legacy_padding)


def observe_battle_controls_content(
    render: np.ndarray, *, dark_manual_corroboration: Callable[[], bool] | None = None,
) -> BattleControls:
    """Classify raw game RGB without resizing or granting the legacy padding waiver.

    An unpadded buffer carries no evidence about the former full-frame margins.
    Three manual circles alone are insufficient: require bright borders or
    independent same-frame route evidence (auto-off glyph and foreground/result
    vetoes). The callback is evaluated only for an aligned dark manual layout.
    """
    return _classify_controls(
        frame_geometry.read_content_roi(render, _CONTROL_ROI).pixels,
        dark_manual_corroboration=dark_manual_corroboration,
    )


def _classify_controls(
    roi: np.ndarray, has_legacy_padding: Callable[[], bool] | None = None, *,
    dark_manual_corroboration: Callable[[], bool] | None = None,
) -> BattleControls:
    roi_x, roi_y = _CONTROL_ROI.rect[:2]
    gray = cv2.cvtColor(roi, cv2.COLOR_RGB2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 1)
    detected = cv2.HoughCircles(
        gray,
        cv2.HOUGH_GRADIENT,
        dp=1.2,
        minDist=80,
        param1=120,
        param2=40,
        minRadius=40,
        maxRadius=82,
    )
    circles: list[tuple[int, int, int]] = []
    if detected is not None:
        circles = [
            (int(round(x)) + roi_x, int(round(y)) + roi_y, int(round(radius)))
            for x, y, radius in detected[0]
        ]
    if len(circles) > 8:
        return BattleControls.TRANSITION

    def aligned_count(
        expected_xs: tuple[int, ...],
        expected_y: int,
        radius_range: tuple[int, int],
        tolerance: int,
    ) -> int:
        return sum(
            1
            for expected_x in expected_xs
            if any(
                abs(x - expected_x) <= tolerance
                and abs(y - expected_y) <= tolerance
                and radius_range[0] <= radius <= radius_range[1]
                for x, y, radius in circles
            )
        )

    hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)

    def has_auto_layout(expected_xs: tuple[int, ...], expected_y: int) -> bool:
        """自动布局由底座环与颜色共同确认。

        蓝色表示存活，红色表示阵亡；红色不能计为活人。
        阵亡底座变暗时仍可通过固定槽位圆环确认布局。
        两组判据取或：活人 >=1 且圆环 >=3；亮底座 >=3 且圆环 >=2。
        后者允许阵亡底座参与布局证据，并覆盖圆环被技能特效遮挡的情况。
        标定夹具：battle_auto_dead_three_live（活1亡3、圆4）；
        story/battle_auto_skill_cooldown（圆2）。
        """
        alive_bases, lit_bases = 0, 0
        for center_x in expected_xs:
            local_x = center_x - roi_x
            slot = hsv[1008 - roi_y :, local_x - 50 : local_x + 50]
            blue = (
                (slot[:, :, 0] >= 85)
                & (slot[:, :, 0] <= 135)
                & (slot[:, :, 1] >= 100)
                & (slot[:, :, 2] >= 70)
            )
            red = (
                ((slot[:, :, 0] <= 10) | (slot[:, :, 0] >= 170))
                & (slot[:, :, 1] >= 100)
                & (slot[:, :, 2] >= 45)
            )
            blue_hit = float(np.mean(blue)) >= 0.40
            red_hit = float(np.mean(red)) >= 0.25
            alive_bases += int(blue_hit)
            lit_bases += int(blue_hit or red_hit)
        aligned_rings = aligned_count(expected_xs, expected_y, (40, 60), 30)
        return (alive_bases >= 1 and aligned_rings >= 3) or (
            lit_bases >= 3 and aligned_rings >= 2
        )

    # 「圆 >= 3」本身就是手动布局的排他证据：手动 3 钮在 x 1440~1982 上最多
    # 只能擦到 2 个自动槽位（1534→1505、1834→1858，另有 2 个按钮落在槽位窗口外），
    # 所以放宽「亮 >= 1」不会被手动布局误命中；全库 176 张夹具 + 187 张实跑
    # 诊断图上，「圆 >= 3」只出现在真实战斗画面里。
    if has_auto_layout(_AUTO_CONTROL_CENTERS, 995):
        return BattleControls.AUTO_CONTROLS

    manual_circle_count = aligned_count(
        _MANUAL_CONTROL_CENTERS, 988, (55, 82), 38
    )
    if manual_circle_count != len(_MANUAL_CONTROL_CENTERS):
        return BattleControls.TRANSITION

    # The original full-frame mask only included this annulus at each center.
    yy, xx = np.ogrid[-75:76, -75:76]
    distance_squared = xx**2 + yy**2
    border = (distance_squared >= 55**2) & (distance_squared <= 75**2)
    local_y = 988 - roi_y
    manual_border_hits = []
    for center_x in _MANUAL_CONTROL_CENTERS:
        local_x = center_x - roi_x
        brightness = hsv[local_y - 75 : local_y + 76, local_x - 75 : local_x + 76, 2]
        manual_border_hits.append(float(np.mean(brightness[border] > 120)) >= 0.35)

    if (
        all(manual_border_hits)
        or (has_legacy_padding is not None and has_legacy_padding())
        or (dark_manual_corroboration is not None and dark_manual_corroboration())
    ):
        return BattleControls.MANUAL_CONTROLS
    return BattleControls.TRANSITION


def resolve_auto_state(
    controls: BattleControls, auto_icon_hit: bool
) -> BattleControls:
    """合并布局强证据与自动关闭图标弱证据。

    AUTO_CONTROLS / MANUAL_CONTROLS 直接采用布局结论；
    仅 TRANSITION 且图标命中时推为手动，其余仍未知。
    四格底座布局标定：自动 0.83/0.85/0.80/0.67，手动 0.08/0.18/0.17/0.16。
    auto_off.png 在深色背景上可在0.77~0.81波动（标定门槛0.80），不能推翻强证据。
    """
    if controls is BattleControls.TRANSITION and auto_icon_hit:
        return BattleControls.MANUAL_CONTROLS
    return controls


def battle_scene_visible(screen: np.ndarray) -> bool:
    """Recognize present battle-control UI; missing UI is inconclusive.

    Auto bases or manual skill controls provide positive layout evidence.
    Scene artwork and skill effects do not prove that a battle has started.
    """
    if screen.shape == (frame_geometry.RENDER_SIZE[1], frame_geometry.RENDER_SIZE[0], 3):
        return battle_scene_visible_content(screen)
    return observe_battle_controls(screen) is not BattleControls.TRANSITION


def battle_scene_visible_content(render: np.ndarray) -> bool:
    """Recognize battle-control UI on raw game RGB.

    Missing controls are not evidence that a battle ended or that navigation
    input is safe. Route-specific HUD and settlement evidence remains separate.
    """
    return observe_battle_controls_content(render) is not BattleControls.TRANSITION


def probe_partial_battle_ui(screen: np.ndarray, content_pixels: bool) -> BattleUiPresence:
    """Veto hudless observation with existing independent UI glyphs.

    Called only after confirmed battle context and the ordinary HUD, results,
    pre-battle and business observations all miss. A match is an observation
    of visible UI, not battle identity, permission to click or progress.
    """
    render: np.ndarray | None
    if content_pixels:
        try:
            frame_geometry.require_render_frame(screen)
        except ValueError:
            return BattleUiPresence.UNAVAILABLE
        render = screen
    else:
        render = frame_geometry.canonical_render_view(screen)
        if render is None:
            return BattleUiPresence.UNAVAILABLE

    templates = Path(__file__).with_name("templates")
    anchors = (
        ("labyrinth_stone/pause_icon.png", labyrinth_evidence.REGIONS["pause_icon"],
         labyrinth_evidence.THRESHOLDS["pause_icon"]),
        ("story/auto_on.png", frame_geometry.clip_legacy_region_to_render(story_evidence.REGIONS["auto_on"]),
         story_evidence.THRESHOLDS["auto_on"]),
        ("story/auto_off.png", frame_geometry.clip_legacy_region_to_render(story_evidence.REGIONS["auto_off"]),
         story_evidence.THRESHOLDS["auto_off"]),
    )
    for path, region, threshold in anchors:
        if region is None:
            return BattleUiPresence.UNAVAILABLE
        try:
            roi = frame_geometry.read_content_roi(render, frame_geometry.ContentSearchRegion(region))
        except ValueError:
            return BattleUiPresence.UNAVAILABLE
        template = load_template(str(templates / path))
        if path.startswith("story/"):
            template = visible_auto_glyph(template)
        score = measure_template_score(roi.pixels, template, mode=MATCH_MODE_WHITE_MASK)
        if score is None:
            return BattleUiPresence.UNAVAILABLE
        if score >= threshold:
            return BattleUiPresence.PRESENT
    # The changing character portraits/left turn-order bar are not a universal
    # independent anchor. Missing all known glyphs is not proof of zero UI.
    return BattleUiPresence.NOT_RECOGNIZED
