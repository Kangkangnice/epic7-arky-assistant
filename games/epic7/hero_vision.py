"""英雄合成的纯视觉观察层：从画面读出事实，不发输入或决定业务动作。

``FilterObservation`` 描述筛选面板；``HeroVisionMixin`` 使用状态机的模板、观察缓存和
视觉常量。刻印、传送与事务决策留在 ``hero_synthesis``。模块级视觉函数亦供导航使用，
在 ``hero_synthesis`` 保留再导出接口。共用视觉常量由本模块定义，状态机使用别名，
避免同一控件多套判据。mixin 共享状态机实例，修改观察结果须回归其实际消费者。
"""

from __future__ import annotations

from enum import Enum
import math
from typing import Optional

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.matcher import (
    MATCH_MODE_RAW,
    Match,
    best_match,
    find_template,
    locate_with_fallback,
    measure_template_score,
)
from auto_game_unified.core.recognition_trace import trace_reference_window
from auto_game_unified.core.visual_geometry import clipped_round_badge_present
from auto_game_unified.games.epic7.evidence.hero_synthesis import (
    IMPRINT_PREVIEW_SSS_REGION,
    IMPRINT_PREVIEW_SSS_SCALE,
    REFERENCE_SIZE as HERO_REFERENCE_SIZE,
)
from auto_game_unified.games.epic7.hero_transition import SafetyClass
from auto_game_unified.games.epic7.shared_text import find_exact_text


# ---- 视觉常量（唯一来源；HeroSynthStateMachine 里是别名）----
REFERENCE_SIZE = HERO_REFERENCE_SIZE
BUTTON_CENTER = (1098, 995)
BUTTON_DISC_RADIUS = 58
HERO_INFO_TAB_ZONE = (0, 150, 127, 105)
EQUIPMENT_TAB_ZONE = (0, 255, 127, 105)
SELECTED_TAB_BLUE_MIN = 1000
# 合成结果层正文句：标题模板压不住时唯一可用的文字佐证。
# PC 样本的标题模板分数可低于阈值，正文 OCR 仍可确认本页独有内容。
# 「点击关闭」跨页同形，不能作为页面身份判据。
IMPRINT_RESULT_COPY_ZONE = (620, 395, 700, 70)
IMPRINT_RESULT_COPY = "找回了遗失的记忆碎片，献身技能的等级提升了。"


class FilterObservation(Enum):
    HERO_LIST_FILTER_CLOSED = "hero_list_filter_closed"
    FILTER_OPEN_STAR3_SELECTED = "filter_open_star3_selected"
    FILTER_OPEN_STAR3_UNSELECTED = "filter_open_star3_unselected"
    UNKNOWN = "unknown"


class GradeSortObservation(Enum):
    """筛选面板右侧「级别（★）」排序状态；只在面板打开时调用观察。"""

    OTHER = "other"
    GRADE_DESCENDING = "grade_descending"
    GRADE_ASCENDING = "grade_ascending"
    UNKNOWN = "unknown"


# 级别排序选中行与未选行使用公共证据映射里的两张 STATE 模板（文字+选中底色）；
# 模板中心标定为 (1490, 290)，方向开关区域按命中的实际位置平移。
_GRADE_SORT_TEMPLATE_CENTER = (1490, 290)
# 选中行右侧方向开关：高亮圆形所在半边为当前方向（实测亮侧均值约145，暗侧约18）。
_GRADE_SORT_TOGGLE_LEFT_ZONE = (1712, 266, 40, 33)
_GRADE_SORT_TOGGLE_RIGHT_ZONE = (1754, 266, 40, 33)
_GRADE_SORT_DIRECTION_DIFF_MIN = 50.0
# 「级别（★）」两张模板文字相同，仅底色相反（已选白底黑字 / 未选黑底白字）。
# 模板只负责召回位置，选中态由命中框内亮像素占比判定；模拟器与 PC 共用同一口径与阈值。
_GRADE_SORT_RECALL_THRESHOLD = 0.50
_GRADE_SORT_BRIGHT_RATIO = 0.45


def imprint_button_saturation(screen: np.ndarray, *, content_pixels: bool = False) -> float:
    """刻印按钮圆盘的中位饱和度。

    置灰按钮有两种深浅（实测 S=39~73），正常蓝色按钮 S=112~120；
    饱和度不受亮度变化影响，是灰/蓝状态的可靠分类依据。
    英雄合成状态机与导航的页面识别共用。
    """
    if content_pixels:
        frame_geometry.require_render_frame(screen)
        r = BUTTON_DISC_RADIUS
        cx, cy = BUTTON_CENTER
        crop = _hero_content_window(screen, (cx - r, cy - r, 2 * r, 2 * r))
    else:
        scale_x = screen.shape[1] / REFERENCE_SIZE[0]
        scale_y = screen.shape[0] / REFERENCE_SIZE[1]
        cx = round(BUTTON_CENTER[0] * scale_x)
        cy = round(BUTTON_CENTER[1] * scale_y)
        r = max(8, round(BUTTON_DISC_RADIUS * scale_x))
        crop = screen[cy - r : cy + r, cx - r : cx + r]
    hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)
    h, w = crop.shape[:2]
    yy, xx = np.ogrid[:h, :w]
    disc = (xx - w // 2) ** 2 + (yy - h // 2) ** 2 <= r**2
    return float(np.median(hsv[:, :, 1][disc]))


def _hero_content_window(screen: np.ndarray, zone: tuple[int, int, int, int]) -> np.ndarray:
    x, y, width, height = frame_geometry.ContentSearchRegion.from_legacy(zone).rect
    return screen[y:y + height, x:x + width]


def hero_tab_blue_pixel_counts(
    screen: np.ndarray, *, content_pixels: bool = False,
) -> tuple[int, int]:
    """Return blue-pixel evidence for the information and equipment tabs."""
    if content_pixels:
        frame_geometry.require_render_frame(screen)

    def count(zone: tuple[int, int, int, int]) -> int:
        if content_pixels:
            crop = _hero_content_window(screen, zone)
        else:
            reference_width, reference_height = REFERENCE_SIZE
            x, y, width, height = zone
            sx, sy, sw, sh = (
                round(x * screen.shape[1] / reference_width),
                round(y * screen.shape[0] / reference_height),
                round(width * screen.shape[1] / reference_width),
                round(height * screen.shape[0] / reference_height),
            )
            crop = screen[sy : sy + sh, sx : sx + sw]
            if (sw, sh) != (width, height):
                crop = cv2.resize(crop, (width, height), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)
        return int((cv2.inRange(hsv, (90, 80, 80), (130, 255, 255)) > 0).sum())

    return (
        count(HERO_INFO_TAB_ZONE),
        count(EQUIPMENT_TAB_ZONE),
    )


def hero_information_tab_selected(screen: np.ndarray, *, content_pixels: bool = False) -> bool:
    information, equipment = hero_tab_blue_pixel_counts(screen, content_pixels=content_pixels)
    threshold = SELECTED_TAB_BLUE_MIN
    return information >= threshold and equipment < threshold


def hero_equipment_tab_selected(screen: np.ndarray, *, content_pixels: bool = False) -> bool:
    information, equipment = hero_tab_blue_pixel_counts(screen, content_pixels=content_pixels)
    threshold = SELECTED_TAB_BLUE_MIN
    return equipment >= threshold and information < threshold


class HeroVisionMixin:
    """只看画面、不做决策的那一半（`HeroSynthStateMachine` 混入它）。

    方法一律只读画面与实例状态，返回事实（bool / 分数 / 枚举 / 坐标），**不返回动作** ——
    需要「下一步点哪里」的都在 `hero_synthesis.HeroSynthStateMachine` 里。
    """

    _content_pixels = False

    @staticmethod
    def _reference_crop(screen: np.ndarray, zone: tuple[int, int, int, int]) -> np.ndarray:
        window = frame_geometry.render_roi_for_legacy_region(screen, zone, clip_reference=True)
        if window is None:
            raise ValueError("hero ROI does not overlap game content")
        return window.pixels

    def _reference_scale(self, screen: np.ndarray) -> tuple[float, float]:
        if self._content_pixels:
            frame_geometry.require_render_frame(screen)
            return 1.0, 1.0
        width, height = self._REFERENCE_SIZE
        return screen.shape[1] / width, screen.shape[0] / height

    def _measure(
        self, screen: np.ndarray, template: np.ndarray, region: tuple[int, int, int, int],
        *, mode: str = MATCH_MODE_RAW,
    ) -> float | None:
        if not self._content_pixels:
            return measure_template_score(
                screen, template, region=region, reference_size=self._REFERENCE_SIZE, mode=mode,
            )
        with trace_reference_window(screen, screen, region) as crop:
            height, width = crop.shape[:2]
            return measure_template_score(
                crop, template, region=(0, 0, width, height), reference_size=(width, height), mode=mode,
            )

    def _exact_text(
        self, screen: np.ndarray, region: tuple[int, int, int, int],
        literal: str, reference_size: tuple[int, int],
    ) -> Match | None:
        if not self._content_pixels:
            return find_exact_text(screen, region, literal, reference_size)
        with trace_reference_window(screen, screen, region) as crop:
            height, width = crop.shape[:2]
            return find_exact_text(crop, (0, 0, width, height), literal, (width, height))

    def _mask_dot(self, template: np.ndarray) -> np.ndarray:
        """把模板上红点角标区置零，匹配时与画面同区域一起忽略。"""
        masked = template.copy()
        x = self._dot_mask[0] - self._button_tl[0]
        y = self._dot_mask[1] - self._button_tl[1]
        masked[y : y + self._dot_mask[3], x : x + self._dot_mask[2]] = 0
        return masked

    def _locate_button(
        self, screen: np.ndarray, masked_template: np.ndarray, threshold: float
    ) -> Optional[Match]:
        """按钮区模板匹配；红点角标区双向置零，有/无红点均能稳定匹配。

        在屏幕坐标系内匹配（模板随窗口缩放），返回屏幕局部坐标。
        """
        x, y, w, h = self._scaled_zone(screen, self._BUTTON_ZONE)
        crop = (
            self._reference_crop(screen, self._BUTTON_ZONE)
            if self._content_pixels else screen[y : y + h, x : x + w]
        ).copy()
        scale_x, scale_y = self._reference_scale(screen)
        tw = max(1, round(masked_template.shape[1] * scale_x))
        th = max(1, round(masked_template.shape[0] * scale_y))
        interpolation = cv2.INTER_AREA if scale_x < 1 else cv2.INTER_CUBIC
        template = cv2.resize(masked_template, (tw, th), interpolation=interpolation)
        mx = round(self._dot_mask[0] * scale_x) - x
        my = round(self._dot_mask[1] * scale_y) - y
        mw = max(1, round(self._dot_mask[2] * scale_x))
        mh = max(1, round(self._dot_mask[3] * scale_y))
        crop[my : my + mh, mx : mx + mw] = 0
        score, location = best_match(crop, template)
        if score < threshold:
            return None
        return Match(
            (x + location[0] + tw // 2, y + location[1] + th // 2), float(score)
        )

    # ---- 基础工具 ----

    def _locate(
        self,
        screen: np.ndarray,
        name: str,
        threshold: float | None = None,
        *,
        region_override: tuple[int, int, int, int] | None = None,
    ) -> Optional[Match]:
        template = getattr(self.templates, name)
        threshold = self._threshold(name) if threshold is None else threshold
        region = self._region(name) if region_override is None else region_override
        if name in ("transmit_reward_title", "transmit_reward_close"):
            return self._match_reference(screen, template, threshold, region, text_name=name)
        return self._match_reference(screen, template, threshold, region)

    def _match_reference(
        self, screen: np.ndarray, template: np.ndarray, threshold: float,
        region: tuple[int, int, int, int], *, text_name: str | None = None,
    ) -> Match | None:
        def locate(
            pixels: np.ndarray, box: tuple[int, int, int, int], size: tuple[int, int],
        ) -> Match | None:
            if text_name is not None:
                return locate_with_fallback(
                    text_name, pixels, template, threshold, region=box, reference_size=size, text=True,
                )
            return find_template(pixels, template, threshold, region=box, reference_size=size)
        if not self._content_pixels:
            return locate(screen, region, self._REFERENCE_SIZE)
        with trace_reference_window(screen, screen, region) as crop:
            h, w = crop.shape[:2]
            match = locate(crop, (0, 0, w, h), (w, h))
        if match is None:
            return None
        left, top, _, _ = frame_geometry.visible_reference_region(region)
        x, y = match.center[0] + left, match.center[1] + top
        return (
            Match((x, y), match.score, match.scale)
            if frame_geometry.to_render_point((x, y)) is not None else None
        )

    def _region(self, name: str) -> tuple[int, int, int, int]:
        return self._REGIONS[name]

    def _threshold(self, name: str) -> float:
        return self._THRESHOLDS.get(name, self.templates.threshold)

    def _scaled_point(
        self, screen: np.ndarray, point: tuple[int, int]
    ) -> tuple[int, int]:
        if self._content_pixels:
            frame_geometry.require_render_frame(screen)
            return point
        return (
            round(point[0] * screen.shape[1] / self._REFERENCE_SIZE[0]),
            round(point[1] * screen.shape[0] / self._REFERENCE_SIZE[1]),
        )

    def _offset_point(
        self,
        screen: np.ndarray,
        center: tuple[int, int],
        offset: tuple[int, int],
    ) -> tuple[int, int]:
        x, y = self._scaled_point(screen, offset)
        return center[0] + x, center[1] + y

    def _scaled_zone(
        self, screen: np.ndarray, zone: tuple[int, int, int, int]
    ) -> tuple[int, int, int, int]:
        scale_x, scale_y = self._reference_scale(screen)
        x, y, w, h = zone
        return (
            round(x * scale_x),
            round(y * scale_y),
            round(w * scale_x),
            round(h * scale_y),
        )

    def _zone_hsv(
        self, screen: np.ndarray, zone: tuple[int, int, int, int], *,
        content_pixels: bool = False,
    ):
        """按声明的空间读取限定区，保持参考尺寸下的 HSV 判据。"""
        if content_pixels or self._content_pixels:
            return cv2.cvtColor(self._reference_crop(screen, zone), cv2.COLOR_RGB2HSV)
        x, y, w, h = self._scaled_zone(screen, zone)
        crop = screen[y : y + h, x : x + w]
        if (w, h) != (zone[2], zone[3]):
            crop = cv2.resize(crop, (zone[2], zone[3]), interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(crop, cv2.COLOR_RGB2HSV)

    def _zone_gray(self, screen: np.ndarray, zone: tuple[int, int, int, int]):
        if self._content_pixels:
            return cv2.cvtColor(self._reference_crop(screen, zone), cv2.COLOR_RGB2GRAY)
        x, y, w, h = self._scaled_zone(screen, zone)
        crop = screen[y : y + h, x : x + w]
        if (w, h) != (zone[2], zone[3]):
            crop = cv2.resize(crop, (zone[2], zone[3]), interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)

    def _blobs(
        self,
        screen: np.ndarray,
        zone: tuple[int, int, int, int],
        lower,
        upper,
        min_area: int,
        max_area: int = 10**9,
        morph: int = 7,
    ) -> list[tuple[int, int, int, int]]:
        """返回限定区内满足颜色的色块（参考坐标系 x,y,w,h）。"""
        hsv = self._zone_hsv(screen, zone)
        mask = cv2.inRange(hsv, lower, upper)
        mask = cv2.morphologyEx(
            mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (morph, morph))
        )
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        out = []
        for c in cnts:
            x, y, w, h = cv2.boundingRect(c)
            if min_area <= w * h <= max_area:
                out.append((x + zone[0], y + zone[1], w, h))
        return out

    # ---- 视觉判定 ----

    def _is_max_rating(self, screen: np.ndarray) -> bool:
        """判断共享 SSS 徽章是否达到满评级门槛。

        非命中不单独授权合成；安全三态分类由 _classify_current_hero 处理。
        """
        if self.templates.assume_non_max_rating:
            return False
        if self._locate(screen, "rating_sss") is not None:
            return True
        # 未命中共享徽章；本方法不提供独立列表页候选。
        return False

    def _is_max_rating_safe(self) -> bool:
        """给 runner 层日志用的安全包装：无画面返回 False。"""
        if self._last_screen is None:
            return False
        return self._is_max_rating(self._last_screen)

    def _classify_current_hero(self, screen: np.ndarray) -> SafetyClass:
        if self.templates.assume_non_max_rating:
            return SafetyClass.NON_SSS
        # SSS 阈值通过即保护；未知或非有限分数不操作。
        # 未达到 SSS 阈值时，非 SSS 仍需英雄信息页及按钮饱和度证据。
        # 共享徽章标定：模拟器 SSS 0.9999，双端普通英雄 0.36~0.37。
        # 满刻印页提示条饱和度可达 157、徽章分 0.19，故不能用该页饱和度证明非 SSS。
        score = self._rating_score(screen)
        if score is None or not math.isfinite(score):
            return SafetyClass.UNKNOWN
        if score >= self._threshold("rating_sss"):
            return SafetyClass.SSS
        if not self._hero_info_tab_selected(screen):
            return SafetyClass.UNKNOWN
        if imprint_button_saturation(screen, content_pixels=self._content_pixels) < self._NON_SSS_BUTTON_SATURATION_MIN:
            return SafetyClass.UNKNOWN
        return SafetyClass.NON_SSS

    def _rating_score(self, screen: np.ndarray) -> float | None:
        """列表/刻印页上「满 SSS 徽章」的原始分数（不套阈值，供分档用）。

        只用原样匹配：白掩膜在这块区域会把整片压成纯白，分数恒为 1.0000
        （连普通英雄都判成 SSS），实测后弃用。
        """
        return self._measure(screen, self.templates.rating_sss, self._region("rating_sss"), mode=MATCH_MODE_RAW)

    def _imprint_preview_is_sss(self, screen: np.ndarray) -> bool:
        """刻印目标预览已达到 SSS；只复用共享字形和原阈值，不混入当前评级。"""
        template = self.templates.rating_sss
        scaled = cv2.resize(
            template,
            (
                round(template.shape[1] * IMPRINT_PREVIEW_SSS_SCALE),
                round(template.shape[0] * IMPRINT_PREVIEW_SSS_SCALE),
            ),
            interpolation=cv2.INTER_CUBIC,
        )
        score = self._measure(
            screen, scaled, IMPRINT_PREVIEW_SSS_REGION, mode=MATCH_MODE_RAW,
        )
        return score is not None and math.isfinite(score) and score >= self._threshold("rating_sss")

    def _red_dot_present(self, screen: np.ndarray) -> bool:
        # 红点角标实际是橙红色（H 0~25 或 H 170~180），不是纯红
        zone = self._reddot_zone
        zx, zy, zw, zh = zone

        def is_centered_dot(blob: tuple[int, int, int, int]) -> bool:
            x, y, w, h = blob
            local_x, local_y = x - zx, y - zy
            return (
                10 <= w <= 28
                and 10 <= h <= 28
                and 3 <= local_x
                and local_x + w <= zw - 3
                and 3 <= local_y
                and local_y + h <= zh - 3
            )

        blobs = self._blobs(
            screen,
            zone,
            (0, 120, 120),
            (25, 255, 255),
            100,
            max_area=1200,
            morph=3,
        )
        extra = self._blobs(
            screen,
            zone,
            (165, 120, 120),
            (180, 255, 255),
            100,
            max_area=1200,
            morph=3,
        )
        if any(is_centered_dot(blob) for blob in (*blobs, *extra)):
            return True
        # Badge clipping is a geometry difference, not a backend identity.
        # Real clipped positives in the same ROI: 25x28 (fill .512),
        # 28x26 (fill .603). Native 18x19 fill .696. Keep the hue ranges,
        # require a compact core and independently confirmed hero information.
        if not self._hero_info_tab_selected(screen) or not self._detail_content_present(screen):
            return False
        hsv = self._zone_hsv(screen, zone)
        return any(
            clipped_round_badge_present(
                cv2.inRange(hsv, lower, upper),
                min_diameter=18, max_diameter=29,
                min_fill=0.45, max_fill=0.80, min_core_radius=5.0,
            )
            for lower, upper in (
                ((0, 120, 120), (25, 255, 255)),
                ((165, 120, 120), (180, 255, 255)),
            )
        )

    def _star_grade(self, screen: np.ndarray) -> Optional[int]:
        """依据详情名称行星条带跨度识别品阶；无有效星形证据返回 None。

        列表筛选可能清空，不能假定当前都是三星。星形可粘连，按同一行跨度而非连通域个数。
        标定：中心距 28.5px，三星 94~96、四星 124、六星 180；取最长同排条带，
        避免名称上方的属性/职业图标干扰。阈值见 _STAR_*。
        """
        hsv = self._zone_hsv(screen, self._STAR_STRIP_ZONE)
        mask = cv2.inRange(hsv, self._STAR_HSV_LOWER, self._STAR_HSV_UPPER)
        _, _, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
        blobs = [
            (int(x), int(y), int(w), int(h))
            for x, y, w, h, area in stats[1:]
            if area >= self._STAR_BLOB_MIN_AREA
            and w >= self._STAR_BLOB_MIN_WIDTH
            and self._STAR_BLOB_HEIGHT[0] <= h <= self._STAR_BLOB_HEIGHT[1]
        ]
        if not blobs:
            return None
        span = self._star_run_span(blobs)
        grade = round((span - self._STAR_GLYPH_WIDTH) / self._STAR_PITCH) + 1
        return max(self._STAR_GRADE_MIN, min(self._STAR_GRADE_MAX, grade))

    def _star_run_span(self, blobs: list[tuple[int, int, int, int]]) -> int:
        """把同一行、横向相连的星形色块并成一串，返回最长一串的像素跨度。"""
        span = 0
        start = end = None
        center = 0.0
        for x, y, w, h in sorted(blobs):
            blob_center = y + h / 2
            if (
                start is not None
                and x - end <= self._STAR_RUN_GAP
                and abs(blob_center - center) <= self._STAR_ROW_TOLERANCE
            ):
                end = max(end, x + w)
                center = (center + blob_center) / 2
                continue
            if start is not None:
                span = max(span, end - start)
            start, end, center = x, x + w, blob_center
        if start is not None:
            span = max(span, end - start)
        return span

    def _sss_material_region_score(
        self, screen: np.ndarray, region: tuple[int, int, int, int]
    ) -> float:
        """材料 SSS 徽记的候选与尺度组合评分，取最高分。

        后排卡片缩小压暗，实测核心宽 56/50/45；原尺寸可能仅 0.5928。
        内缩模板排除卡片背景，返回 -1.0 表示无匹配位置而非低分。
        必须遍历各候选与尺度，不能在原尺寸低分时提前认定普通材料。
        标定：2×6 次约 73ms，单尺度约 15ms；资源消耗不可逆，优先完整核对。
        """
        inset = self._SSS_TEMPLATE_INSET
        best = -1.0
        for candidate in self.templates.sss_material:
            core = candidate[inset:-inset, inset:-inset]
            height, width = core.shape[:2]
            for scale in self._SSS_TEMPLATE_SCALES:
                shaped = core
                if scale != 1.0:
                    shaped = cv2.resize(
                        core,
                        (max(2, round(width * scale)), max(2, round(height * scale))),
                        interpolation=cv2.INTER_AREA,
                    )
                score = self._measure(screen, shaped, region)
                if score is not None and score > best:
                    best = score
        return best

    def _material_page_sss_score(self, screen: np.ndarray) -> float:
        return self._sss_material_region_score(screen, self._region("sss_material"))

    def _classify_material_page(self, screen: np.ndarray) -> SafetyClass:
        """先对整列材料做 SSS 安全分类；不确定时禁止点击任何卡。

        ⚠️ 「模板缺失」**不再**走这条路径 —— 那种情况在构造期就被拦下了
        （``HeroSynthStateMachine._assert_anchor_templates``）。这里只剩下
        「量到了，但分数落在不确定区间」。
        """
        score = self._material_page_sss_score(screen)
        if score < 0:
            return SafetyClass.UNKNOWN
        if score >= self._threshold("sss_material"):
            return SafetyClass.SSS
        if score <= self._SSS_MATERIAL_CLEAR_MAX:
            return SafetyClass.NON_SSS
        return SafetyClass.UNKNOWN

    def _sss_material_present(self, screen: np.ndarray) -> bool:
        return self._classify_material_page(screen) is SafetyClass.SSS

    def _sss_material_warning_close(self, screen: np.ndarray) -> Optional[Match]:
        """SSS 风险覆盖层须同时命中标题与关闭控件；两者均为必需模板。"""
        title = self._locate(screen, "sss_material_warning_title")
        close = self._locate(screen, "sss_material_warning_close")
        return close if title is not None and close is not None else None

    def _card_below_present(self, screen: np.ndarray) -> bool:
        gray = self._zone_gray(screen, self._CARD_BELOW_ZONE)
        return int((gray > 120).sum()) > self._CARD_BELOW_BRIGHT_MIN

    def _detail_content_present(self, screen: np.ndarray) -> bool:
        gray = self._zone_gray(screen, self._DETAIL_CONTENT_ZONE)
        return int((gray > 45).sum()) > self._DETAIL_CONTENT_BRIGHT_MIN

    def _selected_tab_blue_pixels(
        self, screen: np.ndarray, zone: tuple[int, int, int, int]
    ) -> int:
        information, equipment = hero_tab_blue_pixel_counts(screen)
        if zone == self._HERO_INFO_TAB_ZONE:
            return information
        if zone == self._EQUIPMENT_TAB_ZONE:
            return equipment
        raise ValueError(f"不支持的英雄子页标签区域：{zone}")

    def _equipment_tab_selected(self, screen: np.ndarray) -> bool:
        return hero_equipment_tab_selected(screen, content_pixels=self._content_pixels)

    def _hero_info_tab_selected(self, screen: np.ndarray) -> bool:
        return hero_information_tab_selected(screen, content_pixels=self._content_pixels)

    def _up_badge_rows(self, screen: np.ndarray) -> list[tuple[int, int]]:
        """返回右侧材料卡左边真实 Up! 标记的纵向范围。

        卡片最右侧会被不同角色立绘遮住，不能用于判断。Up! 标记位于卡片
        左侧固定窄区；同一标记的橙色像素可能被文字间隙分成数段，因此按
        纵向间隔聚类。
        """
        hsv = self._zone_hsv(screen, self._UP_BADGE_ZONE)
        mask = cv2.inRange(hsv, (0, 110, 140), (30, 255, 255))
        row_counts = (mask > 0).sum(axis=1)
        active_rows = np.flatnonzero(row_counts >= 3)
        if active_rows.size == 0:
            return []

        groups: list[tuple[int, int]] = []
        start = previous = int(active_rows[0])
        for value in active_rows[1:]:
            current = int(value)
            if current - previous > 30:
                groups.append((start, previous + 1))
                start = current
            previous = current
        groups.append((start, previous + 1))

        zone_y = self._UP_BADGE_ZONE[1]
        return [
            (start + zone_y, end + zone_y)
            for start, end in groups
            if int((mask[start:end] > 0).sum()) >= self._UP_BADGE_MIN_PIXELS
        ]

    def _find_up_card(
        self, screen: np.ndarray, *, ordinary_rows: list[tuple[int, int]] | None = None,
    ) -> Optional[tuple[int, int, str]]:
        """返回最上方的普通 Up 材料卡，SSS 材料永远不可点击。"""
        # Up 窄区可能被英雄武器动画扫过。没有右侧橙色材料卡轮廓时，
        # 橙色行只能算动画噪声，不能生成点击动作。
        if self._find_visible_material_card(screen) is None:
            return None
        if ordinary_rows is None:
            ordinary_rows = self._ordinary_up_rows(screen)
        if not ordinary_rows:
            return None
        top = min(ordinary_rows)
        return (self._UP_CARD_X, top[0] + 4, str(len(ordinary_rows)))

    def _observe_material_rows(
        self, screen: np.ndarray
    ) -> list[tuple[tuple[int, int], SafetyClass]]:
        """当前帧每个 Up 行的评级，供同一次决策复用。"""
        return [
            (row, self._classify_material_row(screen, row))
            for row in self._up_badge_rows(screen)
        ]

    def _ordinary_up_rows(
        self, screen: np.ndarray
    ) -> list[tuple[int, int]]:
        return [
            row for row, rating in self._observe_material_rows(screen)
            if rating is SafetyClass.NON_SSS
        ]

    @staticmethod
    def _material_observation(
        filled_slots: int, rows: list[tuple[int, int]]
    ) -> str:
        centers = ",".join(str((start + end) // 2) for start, end in rows)
        return f"slots={filled_slots};rows={centers}"

    def _row_is_sss_material(
        self, screen: np.ndarray, row: tuple[int, int]
    ) -> bool:
        """在同一张材料卡的评级区检查 SSS，避免把其它卡的 SSS 串到当前卡。"""
        return self._classify_material_row(screen, row) is SafetyClass.SSS

    def _material_sss_score(
        self,
        screen: np.ndarray,
        row: tuple[int, int],
        *,
        region_override: tuple[int, int, int, int] | None = None,
    ) -> float:
        start, end = row
        material_region = self._region("sss_material")
        region = region_override or (
            material_region[0],
            max(material_region[1], start - 45),
            material_region[2],
            min(material_region[3], end - start + 90),
        )
        return self._sss_material_region_score(screen, region)

    def _classify_material_row(
        self, screen: np.ndarray, row: tuple[int, int]
    ) -> SafetyClass:
        score = self._material_sss_score(screen, row)
        if score < 0:
            return SafetyClass.UNKNOWN
        if score >= self._threshold("sss_material"):
            return SafetyClass.SSS
        if score <= self._SSS_MATERIAL_CLEAR_MAX:
            return SafetyClass.NON_SSS
        return SafetyClass.UNKNOWN

    def _unknown_up_material_present(self, screen: np.ndarray) -> bool:
        return any(
            self._classify_material_row(screen, row) is SafetyClass.UNKNOWN
            for row in self._up_badge_rows(screen)
        )

    def _find_visible_material_card(
        self, screen: np.ndarray
    ) -> Optional[tuple[int, int, str]]:
        """定位右侧橙色材料卡，供初始空槽时兜底。

        兜底只负责证明“有卡”和给出点击点；能否点击仍由整页 SSS
        分类决定，且仅在槽位为空、费用为 0 时使用，避免重复点击已选材料。
        """
        cards = [
            blob
            for blob in self._blobs(
                screen,
                self._MATERIAL_CARD_ZONE,
                (5, 100, 120),
                (30, 255, 255),
                min_area=5000,
                morph=7,
            )
            if blob[2] >= 180 and blob[3] >= 70
        ]
        if not cards:
            return None
        top = min(cards, key=lambda blob: blob[1])
        return (self._UP_CARD_X, top[1] + min(48, top[3] // 2), "card")

    def _green_button_present(self, screen: np.ndarray) -> bool:
        blobs = self._blobs(
            screen,
            self._GREEN_BTN_ZONE,
            (40, 80, 100),
            (90, 255, 255),
            min_area=3000,
        )
        return any(w > 300 for _, _, w, _ in blobs)

    def _imprint_slots_present(self, screen: np.ndarray) -> bool:
        """确认刻印页的六个材料槽已经渲染，避免绿按钮先出现时误判。"""
        for zone in self._IMPRINT_SLOT_ZONES:
            gray = self._zone_gray(screen, zone)
            edges = cv2.Canny(gray, 50, 150)
            if int((edges > 0).sum()) < 700:
                return False
        return True

    def _imprint_filled_slot_count(self, screen: np.ndarray) -> int:
        """统计中间真正放入材料卡的槽位；空槽轮廓不算材料。"""
        filled = 0
        for zone in self._IMPRINT_SLOT_ZONES:
            hsv = self._zone_hsv(screen, zone)
            orange = cv2.inRange(hsv, (5, 100, 120), (30, 255, 255))
            if int((orange > 0).sum()) >= self._FILLED_SLOT_ORANGE_MIN:
                filled += 1
        return filled

    def _imprint_cost_nonzero(self, screen: np.ndarray) -> bool:
        """费用由 0 变为 900/1800…，作为材料已入槽的第二个独立证据。"""
        hsv = self._zone_hsv(screen, self._IMPRINT_COST_ZONE)
        yellow = cv2.inRange(hsv, (15, 100, 150), (40, 255, 255))
        return int((yellow > 0).sum()) >= self._NONZERO_COST_YELLOW_MIN

    def _transmit_green_present(self, screen: np.ndarray) -> bool:
        blobs = self._blobs(
            screen,
            self._TRANSMIT_GREEN_ZONE,
            (40, 80, 100),
            (90, 255, 255),
            min_area=3000,
        )
        return any(w > 250 for _, _, w, _ in blobs)

    def _confirm_button(self, screen: np.ndarray) -> Optional[tuple[int, int]]:
        """弹窗确认按钮：必须同时存在蓝色确认带和金色取消带（联合锚点）。

        只认蓝色带会在列表等画面上误判（实测误点过英雄立绘），金色取消
        带是弹窗独有结构，两者同时出现才认定为确认弹窗。
        """
        blobs = self._blobs(
            screen,
            self._BLUE_BAND_ZONE,
            (95, 100, 130),
            (125, 255, 255),
            min_area=150 * 15,
        )
        bands = [b for b in blobs if b[2] >= 150 and 15 <= b[3] <= 70]
        if not bands:
            return None
        gold = self._blobs(
            screen,
            self._GOLD_BAND_ZONE,
            (10, 80, 100),
            (30, 255, 255),
            min_area=100,
        )
        if not any(w >= 120 and 12 <= h <= 70 for _, _, w, h in gold):
            return None
        band = max(bands, key=lambda b: b[2])
        return (band[0] + band[2] // 2, band[1] + band[3] // 2)

    def _reward_strip_present(self, screen: np.ndarray) -> bool:
        gray = self._zone_gray(screen, self._REWARD_STRIP_ZONE)
        count = int((gray > 130).sum())
        low, high = self._REWARD_STRIP_RANGE
        return low <= count <= high

    def _transmit_reward_present(self, screen: np.ndarray) -> bool:
        """传送奖励层须独立确认，必需标题/关闭证据缺失不得静默降级。"""
        if not self._reward_strip_present(screen):
            return False
        title = self._locate(screen, "transmit_reward_title")
        close = self._locate(screen, "transmit_reward_close")
        if title is not None and close is not None:
            return True
        # The Time Library reward uses different copy and a different close label.
        description = self._exact_text(
            screen, (660, 365, 690, 105), "通过时间图书馆传送英雄，并获得下列奖励。",
            REFERENCE_SIZE,
        )
        return description is not None and self._exact_text(
            screen, (830, 798, 310, 100), "点击关闭", REFERENCE_SIZE,
        ) is not None

    def _imprint_result_present(self, screen: np.ndarray) -> bool:
        """合成结果覆盖层是否出现。

        ⚠️ 同上：模板可选时缺了会返回 False，于是
        「合成结果覆盖层必须先关闭，不能点击覆盖层下的返回箭头」这条保护**静默消失**。
        现在必需。

        模板压不住时用本页正文句补充：PC 把同一块 UI 画大了约 2.5%，标题模板实测
        0.7289 而阈值 0.82，模拟器同源帧是 1.0000。文字佐证只在**关闭控件这个结构
        锚点先成立**时才采信（0009：OCR 命中须另有结构证据），且不认通用「点击关闭」。
        """
        title = self._locate(screen, "imprint_result_title")
        close = self._locate(screen, "imprint_result_close")
        if title is not None and close is not None:
            return True
        if close is None:
            return False
        return self._exact_text(
            screen,
            IMPRINT_RESULT_COPY_ZONE,
            IMPRINT_RESULT_COPY,
            self._REFERENCE_SIZE,
        ) is not None

    def _transmit_grid_filled(self, screen: np.ndarray) -> bool:
        gray = self._zone_gray(screen, self._TRANSMIT_GRID_ZONE)
        return int((gray > 120).sum()) > 5000

    def _transmit_grid_present(self, screen: np.ndarray) -> bool:
        gray = self._zone_gray(screen, self._TRANSMIT_GRID_ZONE)
        return int((gray > 45).sum()) > 5000

    def _transmit_page_ready(self, screen: np.ndarray) -> bool:
        return bool(
            self._auto_select_visible(screen)
            and (
                self._transmit_target_card(screen) is not None
                or self._transmit_grid_filled(screen)
            )
            and self._transmit_grid_present(screen)
            and self._transmit_green_present(screen)
        )

    def _auto_select_visible(self, screen: np.ndarray) -> bool:
        """自动选择标签原样未过阈时，使用同区域精确文字佐证。

        PC 原样标定 0.6953（阈值 0.85），双端同区域 OCR 可读。
        """
        if self._locate(screen, "auto_select_label") is not None:
            return True
        return (
            self._exact_text(
                screen,
                self._region("auto_select_label"),
                "自动选择",
                self._REFERENCE_SIZE,
            )
            is not None
        )

    def _transmit_target_card(self, screen: np.ndarray) -> Optional[tuple[int, int, str]]:
        """传送选择界面：在卡片右侧的蓝色高亮行内定位当前卡。"""
        hsv = self._zone_hsv(screen, self._TRANSMIT_HIGHLIGHT_ZONE)
        mask = cv2.inRange(hsv, (95, 120, 140), (125, 255, 255))
        rows = mask.sum(axis=1)
        raw_segments, in_seg = [], False
        for i, v in enumerate(rows):
            if v > 60 and not in_seg:
                start, in_seg = i, True
            elif v <= 60 and in_seg:
                raw_segments.append((start, i))
                in_seg = False
        if in_seg:
            raw_segments.append((start, len(rows)))
        segs: list[tuple[int, int]] = []
        for start, end in raw_segments:
            if segs and start - segs[-1][1] <= 8:
                segs[-1] = (segs[-1][0], end)
            else:
                segs.append((start, end))
        segs = [segment for segment in segs if 50 <= segment[1] - segment[0] <= 350]
        if not segs:
            return None
        start, end = max(segs, key=lambda segment: segment[1] - segment[0])
        y = self._TRANSMIT_HIGHLIGHT_ZONE[1] + (start + end) // 2
        return (self._TRANSMIT_CARD_X, y, str(y))

    def _transmit_target_is_sss(
        self, screen: np.ndarray, card: tuple[int, int, str]
    ) -> bool:
        """只检查当前高亮行，禁止把其它列表卡片的 SSS 当成目标。"""
        return self._classify_transmit_target(screen, card) is SafetyClass.SSS

    def _classify_transmit_target(
        self,
        screen: np.ndarray,
        card: tuple[int, int, str] | None,
    ) -> SafetyClass:
        if card is None:
            return SafetyClass.UNKNOWN
        _, y, _ = card
        region = (1500, max(200, y - 70), 480, 140)
        score = self._material_sss_score(
            screen,
            (y - 25, y + 25),
            region_override=region,
        )
        if score < 0:
            return SafetyClass.UNKNOWN
        if score >= self._threshold("sss_material"):
            return SafetyClass.SSS
        if score <= self._SSS_MATERIAL_CLEAR_MAX:
            return SafetyClass.NON_SSS
        return SafetyClass.UNKNOWN

    def _hero_list_ready(self, screen: np.ndarray) -> bool:
        """确认返回动画已结束，避免把刻印页过渡帧当成英雄列表。"""
        struct_n = self._locate_button(screen, self._masked_normal, 0.0)
        struct_g = (
            None
            if self.templates.assume_non_max_rating
            else self._locate_button(screen, self._masked_grey, 0.0)
        )
        best = max(
            (m for m in (struct_n, struct_g) if m is not None),
            key=lambda m: m.score,
            default=None,
        )
        base_ready = bool(
            best is not None and best.score >= self._button_struct_min
        ) or self._is_max_rating(screen) or self._red_dot_present(screen)
        return base_ready and (
            self._detail_content_present(screen)
        )

    def _observe_filter(self, screen: np.ndarray) -> FilterObservation:
        """筛选状态仅采用明确证据；筛选模板必须完整装配。"""
        keys = (
            "filter_level_label",
            "filter_attribute_label",
            "filter_star3_selected",
            "filter_star3_unselected",
        )
        self._last_filter_scores = {}
        for key in keys:
            score = self._measure(screen, getattr(self.templates, key), self._region(key))
            # Preserve the previous zero-floor diagnostic convention.
            self._last_filter_scores[key] = (
                score if score is not None and score >= 0.0 else -1.0
            )

        scale = min(self._reference_scale(screen))
        attribute_min = (
            self._filter_attribute_small_min
            if scale <= 0.55
            else self._threshold("filter_attribute_label")
        )
        level_present = (
            self._last_filter_scores["filter_level_label"]
            >= self._threshold("filter_level_label")
        )
        attribute_present = (
            self._last_filter_scores["filter_attribute_label"] >= attribute_min
        )
        panel_open = level_present and attribute_present
        if panel_open:
            if (
                self._last_filter_scores["filter_star3_selected"]
                >= self._threshold("filter_star3_selected")
            ):
                return FilterObservation.FILTER_OPEN_STAR3_SELECTED
            if (
                self._last_filter_scores["filter_star3_unselected"]
                >= self._threshold("filter_star3_unselected")
            ):
                return FilterObservation.FILTER_OPEN_STAR3_UNSELECTED
            return FilterObservation.UNKNOWN
        if level_present or attribute_present:
            return FilterObservation.UNKNOWN
        if self._hero_info_tab_selected(screen) and self._hero_list_ready(screen):
            return FilterObservation.HERO_LIST_FILTER_CLOSED
        return FilterObservation.UNKNOWN

    def _grade_sort_row(
        self, screen: np.ndarray
    ) -> tuple[bool, Match, float] | None:
        """召回「级别（★）」排序行，返回 (是否选中, 命中, 亮像素占比)。

        两张 STATE 模板文字相同、只用来召回位置；选中态按命中框内亮像素占比
        判定（>= _GRADE_SORT_BRIGHT_RATIO 为白底已选，否则为黑底未选）。
        两张都过召回线或都不过线时返回 None，交由调用方判未知，不猜测。
        """
        selected = self._locate(
            screen, "filter_sort_grade_selected", _GRADE_SORT_RECALL_THRESHOLD
        )
        unselected = self._locate(
            screen, "filter_sort_grade_unselected", _GRADE_SORT_RECALL_THRESHOLD
        )
        if (selected is None) == (unselected is None):
            return None
        hit = selected if selected is not None else unselected
        template = (
            self.templates.filter_sort_grade_selected
            if selected is not None
            else self.templates.filter_sort_grade_unselected
        )
        if self._content_pixels:
            center_x, center_y = hit.center
        else:
            reference_width, reference_height = self._REFERENCE_SIZE
            center_x = round(hit.center[0] * reference_width / screen.shape[1])
            center_y = round(hit.center[1] * reference_height / screen.shape[0])
        tw, th = template.shape[1], template.shape[0]
        gray = self._zone_gray(screen, (center_x - tw // 2, center_y - th // 2, tw, th))
        bright_ratio = float((gray > 180).mean())
        return bright_ratio >= _GRADE_SORT_BRIGHT_RATIO, hit, bright_ratio

    def _observe_grade_sort(self, screen: np.ndarray) -> GradeSortObservation:
        """读取筛选面板右侧「级别（★）」排序状态；模板召回、底色判选中、方向开关判升降序。

        召回不到或两张模板同时过召回线均判未知；未选中判其他排序；
        选中后再按方向开关两侧亮度判断升/降序，等待而不是猜测。
        """
        row = self._grade_sort_row(screen)
        if row is None:
            return GradeSortObservation.UNKNOWN
        selected, hit, _ = row
        if not selected:
            return GradeSortObservation.OTHER
        if self._content_pixels:
            center_x, center_y = hit.center
        else:
            reference_width, reference_height = self._REFERENCE_SIZE
            center_x = round(hit.center[0] * reference_width / screen.shape[1])
            center_y = round(hit.center[1] * reference_height / screen.shape[0])
        shift_x = center_x - _GRADE_SORT_TEMPLATE_CENTER[0]
        shift_y = center_y - _GRADE_SORT_TEMPLATE_CENTER[1]

        def shifted(zone: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
            x, y, width, height = zone
            return (x + shift_x, y + shift_y, width, height)

        left = float(self._zone_gray(screen, shifted(_GRADE_SORT_TOGGLE_LEFT_ZONE)).mean())
        right = float(self._zone_gray(screen, shifted(_GRADE_SORT_TOGGLE_RIGHT_ZONE)).mean())
        if right - left >= _GRADE_SORT_DIRECTION_DIFF_MIN:
            return GradeSortObservation.GRADE_DESCENDING
        if left - right >= _GRADE_SORT_DIRECTION_DIFF_MIN:
            return GradeSortObservation.GRADE_ASCENDING
        return GradeSortObservation.UNKNOWN

    def _filter_evidence_summary(self) -> str:
        def item(label: str, key: str) -> str:
            return (
                f"{label}={self._last_filter_scores.get(key, -1.0):.3f}/"
                f"{self._threshold(key):.2f}"
            )

        return " ".join(
            (
                item("级别", "filter_level_label"),
                item("属性", "filter_attribute_label"),
                item("三星已选", "filter_star3_selected"),
                item("三星未选", "filter_star3_unselected"),
            )
        )

