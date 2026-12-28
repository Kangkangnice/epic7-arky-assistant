"""一般商店的原图证据。先找商品名，再在同卡内核对文字、配额、报价及启用态。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from auto_game_unified.core.matcher import Match, find_template, load_template
from auto_game_unified.core.vision_ocr import get_ocr_engine, run_ocr

FREE = "普琳每日免费商品"
ENERGY = "40点行动力"
LABEL = "每日商店购买"
NAMES = {FREE: "free", ENERGY: "energy"}
ENTRY_BOX = (1690, 695, 222, 187)
NAV = ("selected", "entrance", "title", "category", "recharge")
SHELF = (
    "purchase",
    "energy_quote",
    "remaining",
    "buy",
    "cancel",
    "clock",
    "reward_title",
    "success",
    "close",
    "free_loot",
    "general",
    "daily",
    "quota",
    "heart",
    "free_name",
    "free_price",
    "energy_name",
    "energy_price",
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
        self.images = assets(root, NAV if navigation else NAV + SHELF)

    def locate(self, screen, key, box, threshold=0.91, *, bright=True) -> Match | None:
        hit = find_template(screen, self.images[key], threshold, region=box)
        if hit is None or not bright:
            return hit
        x, y = hit.center
        h, w = self.images[key].shape[:2]
        patch = screen[y - h // 2 : y + h // 2, x - w // 2 : x + w // 2]
        if not patch.size or np.count_nonzero(patch.min(axis=2) > 190) < 12:
            return None
        return hit

    def entrance(self, screen):
        return self.locate(screen, "entrance", ENTRY_BOX, 0.85)

    def category(self, screen):
        return self.locate(screen, "category", (6, 138, 232, 922), 0.86, bright=False)

    def store(self, screen):
        if screen.shape[:2] != (1080, 1920):
            return None
        title = self.locate(screen, "title", (0, 0, 211, 96))
        if title and (
            self.category(screen)
            or self.locate(screen, "selected", (6, 138, 232, 922))
            or self.locate(screen, "recharge", (64, 150, 264, 925), 0.90, bright=False)
        ):
            return title
        return None

    def general(self, screen):
        return bool(
            self.store(screen)
            and self.locate(screen, "general", (453, 112, 300, 110), 0.93)
            and self.locate(screen, "selected", (6, 138, 232, 922), 0.90)
        )

    def balance(self, screen) -> int | None:
        icon = self.locate(screen, "heart", (345, 12, 290, 76), 0.90, bright=False)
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
            title = self.locate(screen, key + "_name", (452, y - 29, 1468, 59), 0.89)
            if not title:
                continue
            x = title.center[0]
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
            if not self.locate(screen, "quota", (x + 40, y + 16, 98, 57), 0.96):
                continue
            if not self.locate(screen, "daily", (x - 66, y + 206, 133, 51), 0.90):
                continue
            if offer != ("免费" if item == FREE else "100"):
                continue
            if not self.locate(screen, key + "_price", (x - 108, y + 244, 216, 68), 0.95):
                continue
            if enabled(screen, button):
                return Card(item, button, False)
        return None

    def sold(self, screen, x, y):
        if not self.locate(screen, "clock", (x - 131, y + 241, 79, 77), 0.87, bright=False):
            return False
        text = literal(screen[y + 247 : y + 307, x - 72 : x + 127])
        return bool(re.fullmatch(r"[0-9]+(?:小时|分钟|秒|天)后可购买", text))

    def reward(self, screen, item):
        if not self.locate(screen, "reward_title", (794, 194, 332, 115)):
            return None
        if not self.locate(screen, "success", (708, 320, 500, 98), bright=False):
            return None
        if item != FREE or not self._free_loot(screen):
            return None
        close = self.locate(screen, "close", (865, 737, 194, 140), bright=False)
        return close.center if close else None

    def _free_loot(self, screen):
        # 奖励顺序可交换。原图模板左格是金币，右格是行动力，分别定位并核对数量。
        gold, energy = np.hsplit(self.images["free_loot"], 2)
        box = (755, 436, 403, 228)
        for icon, amount in ((gold, "150,000"), (energy, "40")):
            hit = find_template(screen, icon, 0.95, region=box)
            if not hit:
                return False
            x, y = hit.center
            if literal(screen[y + 22 : y + 82, x - 79 : x + 79]) != amount:
                return False
        return True

    def dialog(self, screen, item):
        if item != ENERGY or not self.locate(screen, "purchase", (814, 171, 300, 119)):
            return None
        if not self.locate(screen, "cancel", (610, 699, 220, 128)):
            return None
        if not self.locate(screen, "remaining", (917, 546, 365, 78), 0.95, bright=False):
            return None
        if literal(screen[560:615, 951:1248]).replace(":", "：") != "剩余可购买次数：1次":
            return None
        if literal(screen[498:551, 949:1146]) != ENERGY:
            return None
        if not self.locate(screen, "energy_quote", (884, 707, 260, 120), 0.97, bright=False):
            return None
        if literal(screen[733:797, 984:1094]) != "100":
            return None
        buy = self.locate(screen, "buy", (1103, 706, 246, 110), 0.96)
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
