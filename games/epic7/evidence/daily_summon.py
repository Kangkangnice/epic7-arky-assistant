"""STOVE PC 简中圣约召唤。文字、同卡报价和选中态必须相符。"""

import re
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from auto_game_unified.core.matcher import find_template, load_template
from auto_game_unified.core.vision_ocr import get_ocr_engine, run_ocr


def read_field(image: np.ndarray) -> str:
    engine = get_ocr_engine(single_threaded=True, strict=True)
    lines, _ = run_ocr(engine, cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
    if not lines or len(lines) != 1:
        return ""
    return lines[0][1].strip().replace("!", "！")


def _free_price(screen, left):
    # 归一化匹配会接受整体压暗的按钮。免费黄字约 474～483 像素，付费 5 约 124。
    red, green, blue = cv2.split(screen[972:1012, left : left + 79])
    return np.count_nonzero((red > 214) & (green > 175) & (blue < 115)) >= 300


@dataclass(frozen=True)
class FreeOffer:
    remaining: int
    total: int
    single: tuple[int, int]
    ten: tuple[int, int] | None


def parse_count(text: str) -> tuple[int, int] | None:
    """完整文案中的分子才是剩余次数。零只可用于末批回执。"""
    match = re.fullmatch(r"可免费召唤(0|[1-9][0-9]*)[/／]([1-9][0-9]*)[!！]?", text)
    if not match:
        return None
    remaining, total = map(int, match.groups())
    return (remaining, total) if remaining <= total else None


class SummonReader:
    ENTRY_BOX = (1720, 584, 190, 175)
    KEYS = (
        "title", "side", "active", "wishlist", "free", "single", "badge", "quote",
        "ten", "fifty", "five", "entrance", "back", "detail", "artifact",
        "ten_free", "skip", "next", "summary", "summary_back",
    )

    def __init__(self, root: Path, *, navigation=False):
        keys = ("title", "side", "active", "wishlist", "entrance") if navigation else self.KEYS
        self.images = {
            name: load_template(str(root / "daily_summon" / f"{name}.png"))
            for name in keys
        }

        if not navigation:
            # 只保留“免费”和“可免费召唤”，裁掉随活动变化的数字和标点。
            self.images["badge"] = self.images["badge"][:, :48]
            self.images["quote"] = self.images["quote"][:, :133]

    def locate(self, screen, key, region, threshold=0.93):
        if screen.shape != (1080, 1920, 3):
            return None
        return find_template(screen, self.images[key], threshold, region=region)

    def entrance(self, screen):
        """仅在公共导航已确认大厅后查找入口。"""
        return self.locate(screen, "entrance", self.ENTRY_BOX, 0.88)

    def page(self, screen):
        return bool(
            self.locate(screen, "title", (82, 9, 120, 80))
            and np.count_nonzero(screen[28:75, 101:178].min(axis=2) > 215) > 200
        )

    def tab(self, screen):
        if self.page(screen):
            return self.locate(screen, "side", (15, 110, 292, 932), 0.88)
        return None

    def list_page(self, screen):
        return self.tab(screen) or self.active(screen)

    def active(self, screen):
        if self.page(screen) and self.locate(screen, "wishlist", (942, 785, 175, 94)):
            return self.locate(screen, "active", (15, 110, 325, 923), 0.91)
        return None

    def free_offer(self, screen) -> FreeOffer | None:
        """模板只取计数前的固定文字，数字由两个独立区域的 OCR 交叉核对。"""
        selected = self.active(screen)
        if not selected:
            return None
        y = selected.center[1]
        single = self.locate(screen, "single", (1300, 948, 200, 90))
        ten = self.locate(screen, "ten", (1686, 946, 200, 90))
        if not (
            single and ten and _free_price(screen, 1202)
            and self.locate(screen, "free", (1188, 956, 115, 69), 0.97)
        ):
            return None

        ten_free = bool(
            self.locate(screen, "ten_free", (1577, 956, 103, 75), 0.97)
            and _free_price(screen, 1582)
            and read_field(screen[966:1015, 1580:1668]) == "免费"
        )
        if not ten_free and not (
            self.locate(screen, "fifty", (1577, 956, 103, 75), 0.96)
            and read_field(screen[967:1016, 1589:1664]) == "50"
        ):
            return None

        # 免费气泡随可用档位移动，另一档不能同时出现计数提示。
        one_quote = screen[892:938, 1150:1500]
        ten_quote = screen[892:938, 1530:1890]
        quote, other = (ten_quote, one_quote) if ten_free else (one_quote, ten_quote)
        badge = screen[y - 100 : y - 46, 10:220]
        if not (
            find_template(badge, self.images["badge"], 0.93)
            and find_template(quote, self.images["quote"], 0.97)
            and not find_template(other, self.images["quote"], 0.93)
        ):
            return None
        count = parse_count(read_field(quote))
        if not count:
            return None
        remaining, total = count
        if remaining == 0 or (ten_free and remaining < 10):
            return None
        if (
            read_field(badge) in (f"免费{remaining}次", f"免费{remaining}次！")
            and read_field(screen[966:1015, 1203:1292]) == "免费"
            and read_field(screen[965:1025, 1325:1470]) == "召唤1次"
            and read_field(screen[964:1026, 1700:1869]) == "召唤10次"
        ):
            return FreeOffer(remaining, total, single.center, ten.center if ten_free else None)
        return None

    def reveal_skip(self, screen):
        skip = self.locate(screen, "skip", (1750, 10, 164, 92))
        if (
            skip and self.locate(screen, "next", (1590, 943, 185, 94))
            and self.locate(screen, "detail", (136, 228, 208, 110))
            # 归一化相关和 OCR 都能读出压暗的底页。原图两段亮字分别约 434 和 670 像素。
            and np.count_nonzero(screen[34:78, 1777:1881].min(axis=2) > 130) > 200
            and np.count_nonzero(screen[971:1014, 1630:1734].min(axis=2) > 205) > 300
            and read_field(screen[22:92, 1765:1904]) == "跳过"
            and read_field(screen[955:1034, 1609:1765]) == "下一页"
            and read_field(screen[271:335, 151:315]) == "详细信息"
        ):
            return skip.center
        return None

    def summary_back(self, screen, *, expected: tuple[int, int] | None = None):
        back = self.locate(screen, "summary_back", (155, 942, 160, 99))
        if not (
            back and self.locate(screen, "summary", (16, 17, 305, 120))
            and np.count_nonzero(screen[966:1013, 207:285].min(axis=2) > 205) > 140
            and read_field(screen[27:118, 30:296]) == "召唤结果"
            and read_field(screen[949:1034, 175:290]) == "返回"
        ):
            return None
        caption = read_field(screen[855:896, 1389:1859])
        text = read_field(screen[894:934, 1389:1859])
        if expected and expected[0] == 0 and not caption and not text:
            # 整十末批可能没有免费气泡。只允许返回，必须回池核对两档付费和余额。
            return back.center
        count = parse_count(text)
        if caption == "继续进行圣约召唤" and count and (expected is None or count == expected):
            return back.center
        return None

    def result_back(self, screen):
        back = self.locate(screen, "back", (35, 930, 403, 127))
        if (
            back
            and self.locate(screen, "detail", (136, 228, 208, 95))
            and self.locate(screen, "artifact", (129, 17, 190, 92))
            and np.count_nonzero(screen[961:1026, 190:277].min(axis=2) > 205) > 140
            and read_field(screen[949:1034, 175:290]) == "返回"
            and read_field(screen[249:305, 155:338]) == "详细信息"
            and read_field(screen[28:88, 82:304]).endswith("神器级别")
        ):
            return back.center
        return None

    def paid_only(self, screen):
        """两档均显示已知付费价，且无免费提示。不能用单个标签消失推断。"""
        selected = self.active(screen)
        if not selected:
            return False
        y = selected.center[1]
        return bool(
            self.locate(screen, "five", (1188, 956, 115, 69), 0.98)
            and self.locate(screen, "single", (1300, 948, 200, 90))
            and self.locate(screen, "ten", (1686, 946, 200, 90))
            and self.locate(screen, "fifty", (1577, 956, 103, 75), 0.96)
            and not find_template(screen[y - 100 : y - 46, 10:220], self.images["badge"], 0.93)
            and not find_template(screen[892:938, 1150:1890], self.images["quote"], 0.93)
            and not read_field(screen[y - 100 : y - 46, 10:220])
            and not read_field(screen[892:938, 1150:1500])
            and not read_field(screen[892:938, 1530:1890])
            and read_field(screen[965:1025, 1325:1470]) == "召唤1次"
            and read_field(screen[964:1026, 1700:1869]) == "召唤10次"
            and read_field(screen[967:1016, 1589:1664]) == "50"
        )

    def balances(self, screen):
        """仅在同一圣约页比较两种书签和天空石，不用余额授权召唤。"""
        fields = (
            read_field(screen[27:72, 1051:1118]),
            read_field(screen[27:77, 1176:1274]),
            read_field(screen[23:77, 1324:1440]),
        )
        if all(re.fullmatch(r"[0-9]{1,3}(?:,[0-9]{3})*", value) for value in fields):
            return fields
        return None
