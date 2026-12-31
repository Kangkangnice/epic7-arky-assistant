"""一般商店的原图证据。先找商品名，再在同卡内核对文字、配额、报价及启用态。"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

import cv2
import numpy as np

from auto_game_unified.core.matcher import Match, load_template
from auto_game_unified.core.vision_ocr import get_ocr_engine, run_ocr
from auto_game_unified.core.vision_session import read_profile_atom
from auto_game_unified.core.visual_evidence import EvidenceTruth, VisualKind
from auto_game_unified.games.epic7.evidence.common import (
    AtomEvidence,
    EvidenceProfile,
    PageEvidence,
)

FREE = "普琳每日免费商品"
ENERGY = "40点行动力"
LABEL = "每日商店购买"
NAMES = {FREE: "free", ENERGY: "energy"}
ENTRY_BOX = (1690, 695, 222, 187)
NAV = ("entrance", "header", "category", "general")
SHELF = (
    "purchase",
    "buy",
    "cancel",
    "quota_zero",
    "heart",
    "free_name",
    "free_price",
    "energy_name",
    "energy_price",
    "quota",
)
# 短词锚点中心到商品卡中心的水平偏移
CARD_OFFSET_X = {FREE: 66, ENERGY: 37}

REGIONS: dict[str, tuple[int, int, int, int]] = {
    "entrance": ENTRY_BOX,
    "header": (85, 15, 120, 90),
    "category": (6, 138, 232, 922),
    "general": (453, 112, 300, 110),
    "free_name": (452, 231, 1468, 59),
    "free_price": (496, 504, 216, 68),
    "quota": (644, 276, 98, 57),
    "quota_zero": (644, 276, 98, 57),
    "energy_name": (452, 597, 1468, 59),
    "energy_price": (884, 707, 260, 120),
    "heart": (345, 12, 290, 76),
    "purchase": (814, 171, 300, 119),
    "cancel": (610, 699, 220, 128),
    "buy": (1103, 706, 246, 110),
}
THRESHOLDS: dict[str, float] = {
    "entrance": 0.85,
    "header": 0.88,
    "category": 0.88,
    "general": 0.93,
    "free_name": 0.89,
    "free_price": 0.95,
    "quota": 0.96,
    "quota_zero": 0.90,
    "energy_name": 0.89,
    "energy_price": 0.90,
    "heart": 0.90,
    "purchase": 0.91,
    "cancel": 0.91,
    "buy": 0.96,
}
_VISUAL_KINDS = {
    "entrance": VisualKind.TEXT,
    "header": VisualKind.TEXT,
    "category": VisualKind.TEXT,
    "general": VisualKind.TEXT,
    "free_name": VisualKind.TEXT,
    "free_price": VisualKind.COMPOSITE,
    "quota": VisualKind.NUMERIC,
    "quota_zero": VisualKind.NUMERIC,
    "energy_name": VisualKind.TEXT,
    "energy_price": VisualKind.COMPOSITE,
    "heart": VisualKind.ICON,
    "purchase": VisualKind.TEXT,
    "cancel": VisualKind.COMPOSITE,
    "buy": VisualKind.COMPOSITE,
}
_TEXT_FALLBACK_ATOMS = frozenset({
    "entrance", "header", "category", "general", "free_name", "energy_name", "purchase",
})
_PAGES = (
    PageEvidence("daily_shop.store", required=("header",)),
    PageEvidence("daily_shop.shelf", required=("header", "general")),
)


def build_daily_shop_evidence(template_dir: Path) -> EvidenceProfile:
    atoms = {
        key: AtomEvidence(
            key=key,
            template_path=f"{key}.png",
            region=REGIONS[key],
            threshold=THRESHOLDS[key],
            visual_kind=_VISUAL_KINDS[key],
            text_fallback=key in _TEXT_FALLBACK_ATOMS,
        )
        for key in REGIONS
    }
    return EvidenceProfile(
        atoms=atoms,
        pages=_PAGES,
        config_path=str(Path(__file__).resolve()),
        template_root=template_dir,
        strict_native=True,
    )


def assets(root: Path, keys: tuple[str, ...]) -> dict[str, np.ndarray]:
    return {k: load_template(str(root / "daily_shop" / f"{k}.png")) for k in keys}


def enabled(screen: np.ndarray, button: tuple[int, int]) -> bool:
    """检查绿底，避免相关系数把去色或压暗的按钮判为可购买。"""
    x, y = button
    red, green, blue = screen[y + 14 : y + 22, x - 60 : x + 60].mean(axis=(0, 1))
    return bool(green > 70 and green > max(red, blue) + 25)


def literal(crop: np.ndarray, scale: int = 1) -> str:
    """读取单一字段，拒绝多段或非完整报价。"""
    engine = get_ocr_engine(single_threaded=True, strict=True)
    image = cv2.cvtColor(crop, cv2.COLOR_RGB2BGR)
    if scale != 1:
        image = cv2.resize(image, None, fx=scale, fy=scale)
    lines, _ = run_ocr(engine, image)
    if not lines or len(lines) != 1:
        return ""
    return lines[0][1].strip()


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
        self.profile = build_daily_shop_evidence(root / "daily_shop")
        self.atoms = {key: self.profile.atoms[key] for key in keys}
        self.images = assets(root, keys)

    def locate(self, screen, key, box, *, bright=True) -> Match | None:
        atom = replace(self.atoms[key], region=box)
        reading = read_profile_atom(screen, atom, self.images[key])
        if reading.truth is not EvidenceTruth.PRESENT:
            return None
        hit = reading.candidate or reading.attempt.match
        if hit is None or not bright:
            return hit
        x, y = hit.center
        h, w = self.images[key].shape[:2]
        patch = screen[y - h // 2 : y + h // 2, x - w // 2 : x + w // 2]
        if not patch.size or np.count_nonzero(patch.min(axis=2) > 190) < 12:
            return None
        return hit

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
        value = literal(screen[25:76, x : x + 100], 2)
        if not re.fullmatch(r"(?:[0-9]{1,3}(?:,[0-9]{3})*|[0-9]{4,6})", value):
            return None
        return int(value.replace(",", ""))

    def card(self, screen, item: str) -> Card | None:
        key = NAMES[item]
        for y in (260, 626):
            title = self.locate(screen, key + "_name", (452, y - 29, 1468, 59))
            if not title:
                continue
            x = title.center[0] + CARD_OFFSET_X[item]
            if not 554 <= x <= 1820:
                continue
            if literal(screen[y - 24 : y + 23, x - 132 : x + 131]) != item:
                continue
            button = (x, y + 277)
            if self.sold(screen, x, y):
                return Card(item, button, True)
            if not 584 <= x <= 1787:
                continue
            price = screen[y + 245 : y + 309, x - 132 : x + 131]
            offer = literal(price)
            if offer in ("超过持有上限", "友情点不足") and not enabled(screen, button):
                return Card(item, button, False, offer)
            if not self.locate(screen, "quota", (x + 40, y + 16, 98, 57)):
                continue
            if offer != ("免费" if item == FREE else "100"):
                continue
            if item == FREE and not self.locate(
                screen, "free_price", (x - 108, y + 244, 216, 68)
            ):
                continue
            if enabled(screen, button):
                return Card(item, button, False)
        return None

    def sold(self, screen, x, y):
        """同卡配额由 1/1 变为 0/1 即视为已购。"""
        return bool(
            self.locate(screen, "quota_zero", (x + 40, y + 16, 98, 57), bright=False)
        )

    def dialog(self, screen, item):
        if item != ENERGY or not self.locate(screen, "purchase", REGIONS["purchase"]):
            return None
        if not self.locate(screen, "cancel", REGIONS["cancel"]):
            return None
        if literal(screen[498:551, 949:1146]) != ENERGY:
            return None
        if not self.locate(screen, "energy_price", REGIONS["energy_price"], bright=False):
            return None
        if literal(screen[733:797, 984:1094]) != "100":
            return None
        buy = self.locate(screen, "buy", REGIONS["buy"])
        if (
            not buy
            or not enabled(screen, buy.center)
            or literal(screen[724:795, 1151:1300]) != "购买"
        ):
            return None
        balance = self.balance(screen)
        if balance is None or balance < 100:
            return None
        return buy.center
