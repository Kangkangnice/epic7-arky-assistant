"""Same-row quote and quota evidence for Epic Seven merchant purchases."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re

import cv2
import numpy as np

from auto_game_unified.core.frame_geometry import (
    LEGACY_TOP, clip_legacy_region_to_render, require_render_frame,
)
from auto_game_unified.core.matcher import best_match
from auto_game_unified.core.recognition_trace import CONTENT_PIXELS, frame_id, record_observation, trace_reference_window
from auto_game_unified.games.epic7.community_numbers import load_digit_glyphs, read_digits, read_pair
from auto_game_unified.games.epic7.shared_text import _read_region

Box = tuple[int, int, int, int]
_QUOTA = re.compile(r"([0-9])/([1-9])")
_PRICE = re.compile(r"(?:[1-9][0-9]{0,2}(?:,[0-9]{3})+|[1-9][0-9]*)")


def _patch(screen: np.ndarray, box: Box, *, content_pixels: bool = False) -> np.ndarray:
    if content_pixels:
        require_render_frame(screen)
        rect = clip_legacy_region_to_render(box)
        if rect is None or rect[2:] != box[2:]:
            return screen[:0, :0]
        x, y, width, height = rect
        return screen[y:y + height, x:x + width]
    x, y, w, h = box
    if x < 0 or y < 0 or x + w > screen.shape[1] or y + h > screen.shape[0]:
        return screen[:0, :0]
    return screen[y:y + h, x:x + w]


def _record_shop(name, method, result, *, frame, details, content_pixels, region=None, threshold=None):
    if not content_pixels and frame.shape[:2] == (1080, 1920):
        record_observation(name, method, result, frame=frame, region=region, threshold=threshold,
                           details=details, coordinate_space=CONTENT_PIXELS)
        return
    if not content_pixels:
        record_observation(name, method, result, frame=frame, region=region, threshold=threshold,
                           details=details)
        return
    if frame_id(frame) is None:
        return
    if "row_y" in details:
        details = {**details, "row_y": details["row_y"] - LEGACY_TOP, "row_coordinate_space": CONTENT_PIXELS}
    content_region = None if region is None else clip_legacy_region_to_render(region)
    record_observation(name, method, result, frame=frame, region=content_region, threshold=threshold,
                       details=details, coordinate_space=CONTENT_PIXELS)


def read_shop_text(screen: np.ndarray, box: Box, *, content_pixels: bool = False) -> str | None:
    patch = _patch(screen, box, content_pixels=content_pixels)
    if not patch.size:
        _record_shop("shop_text", "ocr", "invalid_region", frame=screen, content_pixels=content_pixels,
                           details={}, region=box, threshold=0.62)
        return None
    try:
        lines = _read_region(patch.tobytes(), patch.shape)
    except (RuntimeError, ValueError, OSError, cv2.error) as error:
        _record_shop("shop_text", "ocr", "unavailable", frame=screen, content_pixels=content_pixels,
                           details={"error_type": type(error).__name__}, region=box, threshold=0.62)
        return None
    accepted = len(lines) == 1 and lines[0][1] >= 0.62
    _record_shop("shop_text", "ocr", "accepted" if accepted else "not_accepted",
                       frame=screen, content_pixels=content_pixels, region=box, threshold=0.62,
                       details={"line_count": len(lines), "lines": [
                           {"text": text, "confidence": float(score)}
                           for text, score, _ in lines
                       ]})
    if len(lines) != 1:
        return None
    value, score, _ = lines[0]
    return value if score >= 0.62 else None


@lru_cache(maxsize=1)
def _digit_glyphs() -> dict[int, np.ndarray]:
    templates = Path(__file__).resolve().parents[1] / "templates" / "community"
    try:
        return load_digit_glyphs(templates)
    except (OSError, ValueError):
        return {}


def _read_numeric_region(reader, screen: np.ndarray, box: Box, *, content_pixels: bool):
    if not content_pixels:
        return reader(screen, box, _digit_glyphs(), light_on_dark=True)
    with trace_reference_window(screen, screen, box) as region:
        return reader(region, (0, 0, region.shape[1], region.shape[0]),
                      _digit_glyphs(), light_on_dark=True)


def _price(screen: np.ndarray, box: Box, *, content_pixels: bool = False) -> int | None:
    value = read_shop_text(screen, box, content_pixels=content_pixels)
    if value is not None:
        return int(value.replace(",", "")) if _PRICE.fullmatch(value) else None
    if not _patch(screen, box, content_pixels=content_pixels).size:
        return None
    # The bundled OCR detector misses the isolated one-digit pet toy price.
    # Its small glyph is measured in the full price ROI, not a suffix crop.
    measured = _read_numeric_region(read_digits, screen, box, content_pixels=content_pixels)
    return measured.value if isinstance(measured.value, int) and 1 <= measured.value <= 9 else None


def _quota(screen: np.ndarray, box: Box, *, content_pixels: bool = False) -> tuple[int, int] | None:
    if not _patch(screen, box, content_pixels=content_pixels).size:
        return None
    match = _QUOTA.fullmatch(read_shop_text(screen, box, content_pixels=content_pixels) or "")
    text = (int(match[1]), int(match[2])) if match is not None else None
    measured = _read_numeric_region(read_pair, screen, box, content_pixels=content_pixels)
    visual = measured.value if isinstance(measured.value, tuple) else None
    conflict = text is not None and visual is not None and text != visual
    _record_shop("shop_quota", "ocr_and_glyph", "conflict" if conflict else
                       ("accepted" if text or visual else "unavailable"),
                       frame=screen, content_pixels=content_pixels, region=box, details={"ocr": text, "glyph": visual})
    if conflict:
        return None
    return text or visual


@dataclass(frozen=True)
class ShopRowLayout:
    name: Box
    quota: Box
    price: Box | None
    currency: tuple[int, int]


@dataclass(frozen=True)
class ShopRow:
    name: str
    price: int | None
    currency: np.ndarray
    quota: tuple[int, int]
    y: int
    neighbors: tuple[tuple[Box, np.ndarray], ...]

    def authorizes(
        self, screen: np.ndarray, *, name: Box, price: Box | None,
        currency: tuple[int, int], quantity: Box | None = None,
        content_pixels: bool = False,
    ) -> bool:
        if quantity is not None:
            selected = read_shop_text(screen, quantity, content_pixels=content_pixels)
            if selected is None or not re.fullmatch(r"1/[1-9]", selected):
                return False
        return (
            read_shop_text(screen, name, content_pixels=content_pixels) == self.name
            and (price is None or _price(screen, price, content_pixels=content_pixels) == self.price)
            and _same_currency(screen, currency, self.currency, content_pixels=content_pixels)
        )

    def stable_neighbors(self, screen: np.ndarray, *, content_pixels: bool = False) -> bool:
        """邻行仍在原位：证明列表没滚动，当前 y 还是买入时那一行。

        重复的商品名与报价在滚动后可能落在同一屏幕位置，光看本行分不出是不是同一行，
        所以把位置绑到一条没动的邻行上。
        """
        return any(
            _correlation(_patch(screen, box, content_pixels=content_pixels), before) >= 0.85
            for box, before in self.neighbors
        )

    def debited(self, screen: np.ndarray, after: "ShopRow | None", *, content_pixels: bool = False) -> bool:
        if after is None or self.y != after.y:
            return False
        remaining, limit = self.quota
        return (
            self.stable_neighbors(screen, content_pixels=content_pixels)
            and self.name == after.name
            and self.price == after.price
            and _correlation(after.currency, self.currency) >= 0.85
            and after.quota == (remaining - 1, limit)
        )


def _same_currency(
    screen: np.ndarray, center: tuple[int, int], before: np.ndarray, *, content_pixels: bool = False,
) -> bool:
    x, y = center
    return _correlation(_patch(screen, (x - 24, y - 24, 48, 48), content_pixels=content_pixels), before) >= 0.85


def _correlation(region: np.ndarray, template: np.ndarray) -> float:
    if not region.size or not template.size:
        return 0.0
    return best_match(region, template)[0]


def read_shop_row(
    screen: np.ndarray, y: int, layout: ShopRowLayout, *, content_pixels: bool = False,
) -> ShopRow | None:
    def at_row(box: Box) -> Box:
        return (box[0], y + box[1], box[2], box[3])

    quota = _quota(screen, at_row(layout.quota), content_pixels=content_pixels)
    if quota is None:
        _record_shop("shop_row", "combined", "quota_unavailable", frame=screen, content_pixels=content_pixels,
                           details={"row_y": y})
        return None
    remaining, limit = quota
    if remaining > limit or limit <= 0:
        _record_shop("shop_row", "combined", "quota_invalid", frame=screen, content_pixels=content_pixels,
                           details={"row_y": y, "quota": quota})
        return None
    name = read_shop_text(screen, at_row(layout.name), content_pixels=content_pixels)
    price = None if layout.price is None else _price(screen, at_row(layout.price), content_pixels=content_pixels)
    x, dy = layout.currency
    # Centrally crop the icon so the colored button background cannot supply the match.
    currency = _patch(screen, (x - 14, y + dy - 14, 28, 28), content_pixels=content_pixels)
    if not name or (layout.price is not None and price is None):
        _record_shop("shop_row", "combined", "quote_unconfirmed", frame=screen, content_pixels=content_pixels,
                           details={"row_y": y, "name": name, "price": price,
                                    "quota": quota, "price_required": layout.price is not None})
        return None
    currency_std = float(currency.std()) if currency.size else None
    if not currency.size or (currency_std is not None and currency_std < 20):
        _record_shop("shop_row", "combined", "currency_unconfirmed", frame=screen, content_pixels=content_pixels,
                           details={"row_y": y, "name": name, "price": price,
                                    "quota": quota, "currency_std": currency_std})
        return None
    neighbors = []
    for anchor in (at_row(layout.name), (x - 14, y + dy - 14, 28, 28)):
        left, top, width, height = anchor
        selected = _patch(screen, anchor, content_pixels=content_pixels)
        for distance in (-217, 217):
            box = (left, top + distance, width, height)
            neighbor = _patch(screen, box, content_pixels=content_pixels)
            if (
                box[1] >= 154 and neighbor.size and neighbor.std() >= 15
                and _correlation(neighbor, selected) < 0.85
            ):
                neighbors.append((box, neighbor.copy()))
    _record_shop("shop_row", "combined", "accepted" if neighbors else "neighbor_unconfirmed",
                       frame=screen, content_pixels=content_pixels, details={"row_y": y, "name": name, "price": price,
                                              "quota": quota, "currency_std": currency_std,
                                              "neighbor_count": len(neighbors)})
    if not neighbors:
        return None
    return ShopRow(name, price, currency.copy(), (remaining, limit), y, tuple(neighbors))


def read_shop_row_name(
    screen: np.ndarray, y: int, layout: ShopRowLayout, *, content_pixels: bool = False,
) -> str | None:
    """只读这一行的商品名（OCR），不依赖配额/报价能否读出。

    名字是文字：用 OCR 读整行名判定「这一行是不是强化石」，比单字模板更稳。
    """
    left, top, width, height = layout.name
    return read_shop_text(screen, (left, y + top, width, height), content_pixels=content_pixels)


def read_shop_row_quota(
    screen: np.ndarray, y: int, layout: ShopRowLayout, *, content_pixels: bool = False,
) -> tuple[int, int] | None:
    """只读这一行的配额；读不出或数值非法返回 ``None``。"""
    left, top, width, height = layout.quota
    quota = _quota(screen, (left, y + top, width, height), content_pixels=content_pixels)
    if quota is None:
        return None
    remaining, limit = quota
    return quota if 0 <= remaining <= limit and limit > 0 else None
