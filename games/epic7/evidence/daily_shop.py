"""一般商店的原图证据。先找商品名，再在同卡内核对文字、配额、报价及启用态。"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from auto_game_unified.core.frame_geometry import ContentSearchRegion
from auto_game_unified.core.matcher import Match, load_template, scan_repeated_with_fallback
from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed
from auto_game_unified.core.recognition_trace import record_observation
from auto_game_unified.core.vision_session import read_profile_atom
from auto_game_unified.core.visual_evidence import EvidenceTruth, VisualKind
from auto_game_unified.games.epic7.evidence.common import (
    AtomEvidence,
    EvidenceProfile,
)

from auto_game_unified.games.epic7.lobby_text_evidence import DAILY_STORE_CONTENT_REGION, DAILY_STORE_THRESHOLD
from auto_game_unified.games.epic7.shared_text import read_single_content_literal

FREE = "普琳每日免费商品"
ENERGY = "40点行动力"
LABEL = "每日商店购买"
NAMES = {FREE: "free", ENERGY: "energy"}
_BALANCE_FORMAT = re.compile(r"(?:[0-9]{1,3}(?:,[0-9]{3})*|[0-9]{4,6})")
ENTRY_BOX = DAILY_STORE_CONTENT_REGION.rect
NAV = ("entrance", "header")
SHELF = (
    "category",
    "general",
    "purchase",
    "buy",
    "cancel",
    "quota_zero",
    "heart",
    "free_name",
    "free_available",
    "free_price",
    "energy_name",
    "energy_available",
    "energy_price",
    "quota",
)
# 商品名称锚点中心到同卡中心的水平偏移。
CARD_OFFSET_X = {FREE: 1, ENERGY: 0}
# 复合图中心到对应商品卡中心的原图偏移。
AVAILABLE_OFFSET_X = {FREE: 3, ENERGY: -30}

REGIONS: dict[str, tuple[int, int, int, int]] = {
    "entrance": ENTRY_BOX,
    "header": (85, 15, 120, 90),
    "category": (6, 138, 232, 922),
    "general": (453, 112, 300, 110),
    "free_name": (452, 231, 1468, 59),
    "free_available": (452, 231, 1468, 123),
    "free_price": (496, 504, 216, 68),
    "quota": (644, 276, 98, 57),
    "quota_zero": (664, 283, 55, 43),
    "energy_name": (452, 597, 1468, 59),
    "energy_available": (452, 597, 1468, 123),
    "energy_price": (884, 707, 260, 120),
    "heart": (345, 12, 290, 76),
    "purchase": (814, 171, 300, 119),
    "cancel": (610, 699, 220, 128),
    "buy": (1103, 706, 246, 110),
}
THRESHOLDS: dict[str, float] = {
    "entrance": DAILY_STORE_THRESHOLD,
    "header": 0.88,
    "category": 0.88,
    "general": 0.93,
    "free_name": 0.89,
    "free_available": 0.83,
    "free_price": 0.95,
    "quota": 0.96,
    "quota_zero": 0.95,
    "energy_name": 0.89,
    "energy_available": 0.83,
    "energy_price": 0.90,
    "heart": 0.90,
    "purchase": 0.91,
    "cancel": 0.91,
    "buy": 0.95,
}
_VISUAL_KINDS = {
    "entrance": VisualKind.TEXT,
    "header": VisualKind.TEXT,
    "category": VisualKind.TEXT,
    "general": VisualKind.STATE,
    "free_name": VisualKind.TEXT,
    "free_available": VisualKind.COMPOSITE,
    "free_price": VisualKind.TEXT,
    "quota": VisualKind.NUMERIC,
    "quota_zero": VisualKind.NUMERIC,
    "energy_name": VisualKind.TEXT,
    "energy_available": VisualKind.COMPOSITE,
    "energy_price": VisualKind.COMPOSITE,
    "heart": VisualKind.ICON,
    "purchase": VisualKind.TEXT,
    "cancel": VisualKind.TEXT,
    "buy": VisualKind.TEXT,
}
_TEXT_FALLBACK_ATOMS = frozenset({
    "entrance", "header", "category", "free_name", "energy_name", "purchase",
    "free_price", "cancel", "buy",
})


# Reuse existing shared assets with the same visual identity instead of copying.
_SHARED_ASSETS = {
    "purchase": "shop_refresh/purchase_title.png",
    "cancel": "labyrinth_stone/buy_dialog_cancel.png",
    "buy": "penguin_purchase/quantity_buy_text.png",
}


def build_daily_shop_evidence(template_root: Path) -> EvidenceProfile:
    atoms = {
        key: AtomEvidence(
            key=key,
            template_path=_SHARED_ASSETS.get(key, f"daily_shop/{key}.png"),
            region=REGIONS[key],
            threshold=THRESHOLDS[key],
            visual_kind=_VISUAL_KINDS[key],
            text_fallback=key in _TEXT_FALLBACK_ATOMS,
        )
        for key in REGIONS
    }
    return EvidenceProfile(
        atoms=atoms,
        # Atom scores are diagnostic only: page identity additionally requires
        # the actual foreground brightness checked by ShopReader.
        pages=(),
        config_path=str(Path(__file__).resolve()),
        template_root=template_root,
        strict_native=True,
    )


def enabled(screen: np.ndarray, button: tuple[int, int]) -> bool:
    """检查绿底，避免相关系数把去色或压暗的按钮判为可购买。"""
    x, y = button
    patch = screen[y + 14 : y + 22, x - 60 : x + 60]
    if patch.shape != (8, 120, 3):
        return False
    red, green, blue = patch.mean(axis=(0, 1))
    accepted = bool(green > 70 and green > max(red, blue) + 25)
    record_observation(
        "daily_shop_button_enabled", "color", "hit" if accepted else "below_threshold",
        frame=screen, region=(x - 60, y + 14, 120, 8), center=button,
        details={"red": float(red), "green": float(green), "blue": float(blue),
                 "minimum_green": 70, "minimum_dominance": 25},
    )
    return accepted


def literal(screen: np.ndarray, box: tuple[int, int, int, int]) -> str:
    """Read the current field through the shared strict single-field OCR."""
    return read_single_content_literal(screen, ContentSearchRegion(box)) or ""


@dataclass(frozen=True)
class Card:
    item: str
    button: tuple[int, int]
    sold: bool
    blocked: str = ""


class ShopReader:
    """原图中锚点只用于定位。交易决策要求同帧读数与控件状态相符。"""

    def __init__(self, root: Path, *, navigation: bool = False):
        keys = NAV if navigation else NAV + SHELF
        self.evidence = build_daily_shop_evidence(root)
        self.atoms = {key: self.evidence.atoms[key] for key in keys}
        self.images = {key: load_template(str(root / atom.template_path)) for key, atom in self.atoms.items()}

    def locate(self, screen, key, box, *, bright=True) -> Match | None:
        atom = replace(self.atoms[key], region=box)
        reading = read_profile_atom(screen, atom, self.images[key])
        if reading.truth is not EvidenceTruth.PRESENT:
            return None
        hit = reading.candidate or reading.attempt.match
        if hit is None or not bright:
            return hit
        return hit if self._bright(screen, key, hit) else None

    def _bright(self, screen, key, hit):
        x, y = hit.center
        h, w = self.images[key].shape[:2]
        patch = screen[y - h // 2 : y + h // 2, x - w // 2 : x + w // 2]
        count = int(np.count_nonzero(patch.min(axis=2) > 190)) if patch.size else 0
        record_observation(
            f"daily_shop_{key}_foreground", "bright_pixels",
            "hit" if count >= 12 else "below_threshold",
            frame=screen, center=hit.center, details={"bright_pixels": count, "minimum_bright_pixels": 12},
        )
        return count >= 12

    def entrance(self, screen):
        return self.locate(screen, "entrance", ENTRY_BOX)

    def category(self, screen):
        return self.locate(screen, "category", REGIONS["category"], bright=False)

    def store(self, screen):
        if screen.shape[:2] != (1080, 1920):
            return None
        # 商店标题须为前景亮字；弹窗压暗的同名背景不能接力。
        return self.locate(screen, "header", REGIONS["header"])

    def general(self, screen):
        return bool(self.store(screen) and self.locate(screen, "general", REGIONS["general"]))

    def balance(self, screen) -> int | None:
        icon = self.locate(screen, "heart", REGIONS["heart"], bright=False)
        if not icon:
            return None
        x = icon.center[0] + 25
        value = read_single_content_literal(
            screen, ContentSearchRegion((x, 25, 100, 51)), pattern=_BALANCE_FORMAT,
        )
        if value is None:
            return None
        return int(value.replace(",", ""))

    def card(self, screen, item: str) -> Card | None:
        key = NAMES[item]
        matches: list[tuple[int, int, bool]] = []
        for y in (260, 626):
            # 未购商品使用含限购状态的复合图定位；原名模板仍负责已购及禁用状态。
            available_key = key + "_available"
            available_atom = replace(self.atoms[available_key], region=(452, y - 29, 1468, 123))
            available = read_profile_atom(screen, available_atom, self.images[available_key])
            if available.attempt.rejection == "multiple_peaks":
                raise SceneEvidenceUnconfirmed(f"{item}未购复合图存在多个位置")
            candidates: list[tuple[int, bool]] = []
            if available.truth is EvidenceTruth.PRESENT and available.candidate is not None:
                candidates.append((available.candidate.center[0] + AVAILABLE_OFFSET_X[item], True))

            name_key = key + "_name"
            atom = replace(self.atoms[name_key], region=(452, y - 29, 1468, 59))
            reading = read_profile_atom(screen, atom, self.images[name_key])
            if reading.attempt.rejection == "multiple_peaks":
                # 同行的不同商品可有相似字形。复用公共多候选扫描，
                # 每个位置均独立核对全名；绝不以最高图像分选择商品。
                scan = scan_repeated_with_fallback(
                    atom.key, screen, self.images[name_key], atom.threshold,
                    region=atom.region, reference_size=atom.reference_size,
                    min_gap=90, max_matches=12, mode=atom.match_mode, text=atom.text_fallback,
                )
                if scan.rejection is not None:
                    raise SceneEvidenceUnconfirmed(f"{item}商品名测量未确认：{scan.rejection}")
                titles = scan.matches
            elif reading.truth is EvidenceTruth.PRESENT and reading.candidate is not None:
                titles = (reading.candidate,)
            else:
                titles = ()
            for title in titles:
                if not self._bright(screen, name_key, title):
                    continue
                x = title.center[0] + CARD_OFFSET_X[item]
                if not any(abs(x - existing) <= 8 for existing, _ in candidates):
                    candidates.append((x, False))
            for x, active in candidates:
                if not 554 <= x <= 1820:
                    continue
                if literal(screen, (x - 132, y - 24, min(263, 1920 - x + 132), 47)) == item:
                    matches.append((x, y, active))
        if len(matches) > 1:
            raise SceneEvidenceUnconfirmed(f"{item}商品在多行或多个位置同时出现")
        if not matches:
            return None
        x, y, available = matches[0]
        button = (x, y + 277)
        if self.sold(screen, x, y):
            if available:
                raise SceneEvidenceUnconfirmed(f"{item}未购与已购证据冲突")
            return Card(item, button, True)
        if not 584 <= x <= 1787:
            return None
        active = enabled(screen, button)
        if not active:
            offer = literal(screen, (x - 132, y + 245, 263, 64))
            if offer in ("超过持有上限", "友情点不足"):
                return Card(item, button, False, offer)
            return None
        if not available or not self.locate(screen, "quota", (x + 40, y + 16, 98, 57)):
            return None
        price_box = (x - 132, y + 245, 263, 64) if item == FREE else (x - 8, y + 245, 75, 64)
        if literal(screen, price_box) != ("免费" if item == FREE else "100"):
            return None
        if item == FREE and not self.locate(
            screen, "free_price", (x - 108, y + 244, 216, 68)
        ):
            return None
        return Card(item, button, False)

    def sold(self, screen, x, y):
        """读取同卡 0/1 静态售罄证据，不单独证明本轮交易。"""
        return bool(
            self.locate(
                screen, "quota_zero", (x + 60, y + 23, min(55, 1920 - x - 60), 43), bright=False
            )
        )

    def dialog(self, screen, item):
        if item != ENERGY or not self.locate(screen, "purchase", REGIONS["purchase"]):
            return None
        if not self.locate(screen, "cancel", REGIONS["cancel"]):
            return None
        if literal(screen, (949, 498, 197, 53)) != ENERGY:
            return None
        if not self.locate(screen, "energy_price", REGIONS["energy_price"], bright=False):
            return None
        if literal(screen, (984, 733, 110, 64)) != "100":
            return None
        buy = self.locate(screen, "buy", REGIONS["buy"])
        if (
            not buy
            or not enabled(screen, buy.center)
            or literal(screen, (1151, 724, 149, 71)) != "购买"
        ):
            return None
        balance = self.balance(screen)
        if balance is None or balance < 100:
            return None
        return buy.center
