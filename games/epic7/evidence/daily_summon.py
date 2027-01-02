"""每日免费召唤的双端原图证据。按可见文字和状态，不按运行端决定。"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from auto_game_unified.core.frame_geometry import ContentSearchRegion
from auto_game_unified.core.matcher import load_template
from auto_game_unified.core.recognition_trace import record_observation
from auto_game_unified.core.vision_session import read_profile_atom
from auto_game_unified.core.visual_evidence import EvidenceTruth, VisualKind
from auto_game_unified.games.epic7.evidence.common import AtomEvidence, EvidenceProfile
from auto_game_unified.games.epic7.shared_text import read_single_content_literal

ENTRY_BOX = (1720, 584, 190, 175)
REGIONS = {
    "entrance": ENTRY_BOX,
    "title": (82, 9, 120, 80),
    "side": (15, 110, 325, 932),
    "active": (15, 110, 325, 932),
    "hero_voice": (40, 344, 90, 91),
    "book_green": (700, 0, 745, 95),
    "book_gold": (700, 0, 745, 95),
    "sky_stone": (700, 0, 745, 95),
    "free": (1188, 956, 115, 69),
    "five": (1188, 956, 115, 69),
    "fifty": (1577, 956, 103, 75),
}
THRESHOLDS = {
    "entrance": 0.80,
    "title": 0.68,
    "side": 0.87,
    "active": 0.86,
    "hero_voice": 0.93,
    "book_green": 0.95,
    "book_gold": 0.95,
    "sky_stone": 0.95,
    "free": 0.82,
    "five": 0.98,
    "fifty": 0.95,
}
KINDS = {
    "entrance": VisualKind.TEXT,
    "title": VisualKind.TEXT,
    "side": VisualKind.STATE,
    "active": VisualKind.STATE,
    "hero_voice": VisualKind.ICON,
    "book_green": VisualKind.ICON,
    "book_gold": VisualKind.ICON,
    "sky_stone": VisualKind.ICON,
    "free": VisualKind.TEXT,
    "five": VisualKind.NUMERIC,
    "fifty": VisualKind.NUMERIC,
}
NAV = ("entrance", "title", "side", "active")
COUNT = re.compile(
    r"(?:可免费召唤(?P<a>0|[1-9][0-9]*)[/／](?P<b>[1-9][0-9]*)|(?P<c>0|[1-9][0-9]*)[/／](?P<d>[1-9][0-9]*)可免费召唤)[!！]?"
)
BADGE = re.compile(r"免费[1-9][0-9]*次[!！]?")
BALANCE = re.compile(r"(?:0|[1-9][0-9]{0,2}(?:,[0-9]{3})*|[1-9][0-9]{3,7})")


def build_daily_summon_evidence(template_root: Path) -> EvidenceProfile:
    return EvidenceProfile(
        atoms={
            k: AtomEvidence(
                key=k,
                template_path=f"daily_summon/{k}.png",
                region=region,
                threshold=THRESHOLDS[k],
                visual_kind=KINDS[k],
                text_fallback=KINDS[k] is VisualKind.TEXT,
            )
            for k, region in REGIONS.items()
        },
        pages=(),
        config_path=str(Path(__file__).resolve()),
        template_root=template_root,
        strict_native=True,
    )


def literal(screen, box, pattern=None):
    return read_single_content_literal(screen, ContentSearchRegion(box), pattern=pattern) or ""


def parse_count(text: str) -> tuple[int, int] | None:
    """只接受完整可免费召唤文案的两种实际词序。"""
    m = COUNT.fullmatch(text)
    if not m:
        return None
    remaining, total = map(int, (m["a"], m["b"]) if m["a"] is not None else (m["c"], m["d"]))
    return (remaining, total) if remaining <= total else None


def _free_price(screen, left):
    patch = screen[972:1012, left : left + 79]
    r, g, b = patch.transpose(2, 0, 1)
    count = int(np.count_nonzero((r > 214) & (g > 175) & (b < 115)))
    record_observation(
        "daily_summon_free_enabled",
        "color",
        "hit" if count >= 300 else "below_threshold",
        frame=screen,
        region=(left, 972, 79, 40),
        details={"yellow_pixels": count, "minimum": 300},
    )
    return count >= 300


def _bright(screen, box, threshold, count):
    x, y, w, h = box
    return int(np.count_nonzero(screen[y : y + h, x : x + w].min(axis=2) > threshold)) > count


@dataclass(frozen=True)
class FreeOffer:
    remaining: int
    total: int
    single: tuple[int, int]
    ten: tuple[int, int] | None


class SummonReader:
    ENTRY_BOX = ENTRY_BOX
    KEYS = tuple(REGIONS)

    def __init__(self, root: Path, *, navigation=False):
        keys = NAV if navigation else self.KEYS
        self.evidence = build_daily_summon_evidence(root)
        self.atoms = {k: self.evidence.atoms[k] for k in keys}
        self.images = {k: load_template(str(root / a.template_path)) for k, a in self.atoms.items()}

    def locate(self, screen, key, region=None):
        if screen.shape != (1080, 1920, 3):
            return None
        atom = self.atoms[key]
        if region is not None:
            atom = replace(atom, region=region)
        reading = read_profile_atom(screen, atom, self.images[key])
        if reading.truth is not EvidenceTruth.PRESENT:
            return None
        return reading.candidate or reading.attempt.match

    def entrance(self, screen):
        hit = self.locate(screen, "entrance")
        if not hit:
            return None
        x, y = hit.center
        if literal(screen, (x - 45, y - 25, 90, 50)) == "召唤":
            return hit
        return None

    def page(self, screen):
        return bool(
            self.locate(screen, "title")
            and _bright(screen, (101, 28, 77, 47), 215, 200)
            and literal(screen, (100, 23, 87, 60)) == "召唤"
        )

    def tab(self, screen):
        return self.locate(screen, "side") if self.page(screen) else None

    def active(self, screen):
        if self.page(screen) and literal(screen, (960, 805, 126, 65)) == "愿望单":
            return self.locate(screen, "active")
        return None

    def list_page(self, screen):
        return self.tab(screen) or self.active(screen)

    def _labels(self, screen):
        return literal(screen, (1325, 965, 145, 60)) in {"召唤1次", "1次召唤"} and literal(
            screen, (1700, 964, 169, 62)
        ) in {"召唤10次", "10次召唤"}

    def _price(self, screen, left):
        if left == 1202:
            text = literal(screen, (1203, 966, 89, 49), re.compile(r"免费|5"))
            return text
        return literal(screen, (1589, 967, 75, 49), re.compile(r"免费|50"))

    def _quote_boxes(self):
        return ((1150, 888, 350, 57), (1530, 888, 360, 57))

    def _quote_visible(self, screen, box):
        x, y, w, h = box
        # 亮色气泡在同一卡的上沿，不能把 OCR 读不清当作提示消失。
        patch = screen[y + 3 : y + 13, x + 40 : x + w - 40]
        return float(np.mean(patch.min(axis=2) > 225)) > 0.60

    def free_offer(self, screen) -> FreeOffer | None:
        selected = self.active(screen)
        if not selected or not self._labels(screen):
            return None
        if not (
            _free_price(screen, 1202)
            and self.locate(screen, "free")
            and self._price(screen, 1202) == "免费"
        ):
            return None
        price10 = self._price(screen, 1582)
        ten_free = (
            price10 == "免费"
            and _free_price(screen, 1582)
            and bool(self.locate(screen, "free", (1577, 956, 103, 75)))
        )
        if not ten_free and not (price10 == "50" and self.locate(screen, "fifty")):
            return None
        one, ten = self._quote_boxes()
        quote, other = (ten, one) if ten_free else (one, ten)
        if not self._quote_visible(screen, quote) or self._quote_visible(screen, other):
            return None
        if literal(screen, other):
            return None
        count = parse_count(literal(screen, quote, COUNT))
        if not count:
            return None
        remaining, total = count
        y = selected.center[1]
        badge = literal(screen, (10, y - 100, 210, 54), BADGE)
        if (
            remaining == 0
            or (ten_free and remaining < 10)
            or badge not in {f"免费{remaining}次", f"免费{remaining}次！", f"免费{remaining}次!"}
        ):
            return None
        return FreeOffer(remaining, total, (1399, 993), (1788, 993) if ten_free else None)

    def paid_only(self, screen):
        selected = self.active(screen)
        if not selected or not self._labels(screen):
            return False
        y = selected.center[1]
        if (
            not self.locate(screen, "five")
            or self._price(screen, 1582) != "50"
            or _free_price(screen, 1202)
            or _free_price(screen, 1582)
            or not self.locate(screen, "fifty")
        ):
            return False
        if literal(screen, (10, y - 100, 210, 54)):
            return False
        return all(
            not self._quote_visible(screen, b) and not literal(screen, b)
            for b in self._quote_boxes()
        )

    def balances(self, screen):
        """Anchor each complete numeric field to its actual currency icon."""
        if not self.active(screen):
            return None
        green = self.locate(screen, "book_green")
        gold = self.locate(screen, "book_gold")
        sky = self.locate(screen, "sky_stone")
        if any(hit is None for hit in (green, gold, sky)):
            return None
        # Both clients position the number between adjacent resource icons.
        # Derive field bounds from same-frame icon centers so a wider balance
        # cannot silently move the read window onto a different currency.
        gx, mx, sx = green.center[0], gold.center[0], sky.center[0]
        bounds = ((gx + 23, mx - 32), (mx + 28, sx - 21), (sx + 19, 1446))
        if not gx < mx < sx or any(
            right - left < 32 or right - left > 250 for left, right in bounds
        ):
            return None
        values = tuple(
            literal(screen, (left, 27, right - left, 45), BALANCE) for left, right in bounds
        )
        return values if all(values) else None

    def reveal_skip(self, screen):
        if (
            _bright(screen, (1777, 34, 104, 44), 130, 200)
            and _bright(screen, (1630, 971, 104, 43), 205, 300)
            and literal(screen, (1765, 22, 139, 70)) == "跳过"
            and literal(screen, (1609, 955, 156, 79)) == "下一页"
            and literal(screen, (151, 271, 164, 64)) == "详细信息"
        ):
            return (1828, 56)
        return None

    def summary_back(self, screen, *, expected=None):
        if not (
            _bright(screen, (207, 966, 78, 47), 205, 140)
            and literal(screen, (30, 27, 266, 91)) == "召唤结果"
            and literal(screen, (175, 949, 115, 85)) == "返回"
        ):
            return None
        caption = literal(screen, (1389, 855, 470, 41))
        text = literal(screen, (1389, 894, 470, 40))
        if expected and expected[0] == 0 and not caption and not text:
            return (227, 993)
        count = parse_count(text)
        if (
            caption in {"继续进行圣约召唤", "继续进行誓约召唤"}
            and count
            and (expected is None or expected == count)
        ):
            return (227, 993)
        return None

    def result_back(self, screen):
        if not (
            _bright(screen, (190, 961, 87, 65), 205, 140)
            and literal(screen, (175, 949, 115, 85)) == "返回"
            and literal(screen, (145, 249, 205, 90)) == "详细信息"
        ):
            return None
        artifact = literal(screen, (82, 28, 222, 60)).endswith("神器级别")
        hero = bool(
            self.locate(screen, "hero_voice")
            and literal(screen, (105, 364, 160, 51)).startswith(("CV:", "CV："))
        )
        return (227, 993) if artifact or hero else None
