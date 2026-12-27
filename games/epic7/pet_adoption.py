# -*- coding: utf-8 -*-
"""宠物领养：每日免费领养及按选项购买用品。

- 免费按钮和额度提示须同时成立；两项明确缺失且付费券命中时只关闭。
  券图标两态都有；冲突或未知不得花券。免费字样正/反例 1.0000/0.6490，
  额度提示正例 1.0000、其他帧最高 0.5912。
- 领养结果关闭后回底层领养弹窗，再关闭回小屋；不重复领养。
- 不购买上半部领养券；即使用品开关关闭也巡检底部三件用品。
- 饲料与玩具按选项、商品名、货币与授权数量核对（报价全程不读不核）；提交后来源页仍在即按公共口径补点。
- 确认窗须属于本路线已发起的交易，复核商品名、货币与数量；同行配额减一或整行买空后入账。
- 买空判据只有两条：这一行有冷却文字，或右侧「购买」按钮变灰；任一成立即跳过看下一件，认不准不停路线。
- 覆盖层优先：领养遮罩下小屋标题仍可达 0.9996，确认窗下商店标题 0.9998；
  通用关闭文字跨页可达 0.9971，只定位，不单独判页。
- 结果、购买与页内滑动按显式动作契约验收；异常或回执不明留现场。

业务手册见 docs/maintenance/pet_adoption.md。
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from time import sleep as default_sleep
from typing import Callable, Optional

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.recognition_trace import trace_reference_window
from auto_game_unified.core.matcher import (
    InvalidVisualMeasurement,
    Match,
    load_template,
    scan_repeated_with_fallback,
)
from auto_game_unified.core.vision_session import NativeGroupReading, read_profile_group
from auto_game_unified.core.visual_evidence import EvidenceTruth
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import (
    ManualStop,
    PurchaseReceiptUnclear,
    ResourceExhausted,
    Runtime,
    ShopScanUnconfirmed,
)
from auto_game_unified.games.epic7.evidence.common import EvidenceState
from auto_game_unified.games.epic7.evidence.pet_adoption import (
    COOLDOWN_ROW_COUNT,
    REFERENCE_SIZE,
    build_pet_adoption_evidence,
    cooldown_rows,
)
from auto_game_unified.games.epic7.resume_probe import ResumePoint, observe_page_probe
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.evidence.shop_purchase import (
    ShopRow,
    ShopRowLayout,
    read_shop_row,
)
from auto_game_unified.games.epic7.shared_text import (
    button_highlight_visible,
    confirm_text_template,
    find_exact_text,
)
from auto_game_unified.games.epic7.template_paths import is_template_root
from auto_game_unified.games.epic7.unknown_screen import UnknownPage, UnrecognizedScreen


class PetAdoptionState(Enum):
    HOUSE = "house"
    ADOPT_POPUP = "adopt_popup"
    ADOPT_RESULT = "adopt_result"
    SHOP = "shop"
    PURCHASE = "purchase"
    FINISHED = "finished"


STATE_LABELS = {
    PetAdoptionState.HOUSE: "宠物小屋",
    PetAdoptionState.ADOPT_POPUP: "领养宠物",
    PetAdoptionState.ADOPT_RESULT: "领养结果",
    PetAdoptionState.SHOP: "宠物商店",
    PetAdoptionState.PURCHASE: "购买确认",
    PetAdoptionState.FINISHED: "本轮已结束",
}

# 导航链终点页（= Epic7Navigator.observe().name，见 navigation.py）。
PET_HOUSE_PAGE = "pet_house"

# evidence 页面键 -> 状态。弹窗必须排在小屋前面（半透明遮罩，见模块 docstring）。
_PAGE_STATES = (
    ("pet_adoption.adopt_result", PetAdoptionState.ADOPT_RESULT),
    ("pet_adoption.purchase", PetAdoptionState.PURCHASE),
    ("pet_adoption.adopt_popup", PetAdoptionState.ADOPT_POPUP),
    ("pet_adoption.shop_bottom", PetAdoptionState.SHOP),
    ("pet_adoption.shop_top", PetAdoptionState.SHOP),
    ("pet_adoption.house", PetAdoptionState.HOUSE),
)

# 开局接力可落脚的页面。终态 FINISHED 不是画面，不在名单里。
_RESUMABLE_STATES = frozenset(
    {
        PetAdoptionState.HOUSE,
        PetAdoptionState.ADOPT_POPUP,
        # 结果弹窗只点「点击关闭」，不花钱 ⇒ 接力过去是安全的，还能省掉重进小屋。
        PetAdoptionState.ADOPT_RESULT,
        PetAdoptionState.SHOP,
    }
)

# 商店下滑手势（实机验证：一次 500px 就能从上半部滑到底）。
SUPPLY_ROW = ShopRowLayout(
    name=(1010, -23, 310, 48),
    quota=(1480, 20, 84, 48),
    price=None,
    currency=(1488, -37),
)
SHOP_SCROLL_START = (1400, 900)
SHOP_SCROLL_END = (1400, 400)
SHOP_SCROLL_DURATION_MS = 600
MAX_SHOP_SCROLLS = 3

# 商品名中心 -> 该行绿色「购买」按钮的偏移（亮态帧三行标定）：
# (1115,587)->(1647,627)、(1119,804)->(1647,844)、(1114,1022)->(1647,1062)，
# 三行一致的 (531, 40)，纵向抖动 ±1。
SHOP_BUY_DX = 531
SHOP_BUY_DY = 40
# 三行购买按钮同一列（标定 x=1647~1650）；回执核对时只有行 y 会变。
SHOP_BUY_X = 1650
# 同一行「名字」与冷却文字「后可购买」的纵向容差：行距 217，取 90 既不会跨行，
# 也容得下滚动落点差几十像素。
SHOP_ROW_TOLERANCE = 90


@dataclass(frozen=True)
class PetAdoptionAction(RouteAction):
    """动作字段与全局契约一致，只额外带一句给人看的判断依据。"""

    reason: str = ""


@dataclass(frozen=True)
class PetAdoptionTemplates:
    house_title: np.ndarray
    house_adopt_button: np.ndarray
    house_shop_button: np.ndarray
    adopt_modal_title: np.ndarray
    paid_ticket_icon: np.ndarray
    adopt_modal_close: np.ndarray
    free_adopt_text: np.ndarray
    free_adopt_hint: np.ndarray
    adopt_result_title: np.ndarray
    shop_title: np.ndarray
    shop_supplies_section: np.ndarray
    shop_cooldown: np.ndarray
    supply_food_name: np.ndarray
    supply_toy_name: np.ndarray
    confirm_title: np.ndarray
    confirm_question: np.ndarray
    confirm_buy: np.ndarray
    # 购买确认框另一外观；证据层声明候选，定位使用同一入口。
    confirm_title_v2: np.ndarray
    confirm_question_v2: np.ndarray
    evidence: object = None


def build_pet_adoption_templates(template_root: Path) -> PetAdoptionTemplates:
    """缺一张判据图就直接抛错，绝不带着半套判据上真机。"""
    folder = template_root / "pet_adoption"

    def one(name: str) -> np.ndarray:
        return load_template(str(folder / f"{name}.png"))

    return PetAdoptionTemplates(
        house_title=one("house_title"),
        house_adopt_button=one("house_adopt_button"),
        house_shop_button=one("house_shop_button"),
        adopt_modal_title=one("adopt_modal_title"),
        paid_ticket_icon=one("paid_ticket_icon"),
        adopt_modal_close=one("adopt_modal_close"),
        free_adopt_text=one("free_adopt_text"),
        free_adopt_hint=one("free_adopt_hint"),
        adopt_result_title=one("adopt_result_title"),
        shop_title=one("shop_title"),
        shop_supplies_section=one("shop_supplies_section"),
        shop_cooldown=one("shop_cooldown"),
        supply_food_name=one("supply_food_name"),
        supply_toy_name=one("supply_toy_name"),
        # 确认按钮模板裁固定购买文字，不包含变化金额；使用本路线确认框素材。
        confirm_title=one("confirm_title"),
        confirm_question=one("confirm_question"),
        confirm_buy=one("confirm_buy"),
        confirm_title_v2=one("confirm_title_v2"),
        confirm_question_v2=one("confirm_question_v2"),
        evidence=build_pet_adoption_evidence(folder),
    )


def state_label(state: PetAdoptionState) -> str:
    return STATE_LABELS.get(state, state.value)


class PetAdoptionStateMachine:
    """纯视觉决策：给一帧，回答「下一步点哪里」或「已经做完了」。

    每帧都从画面重新判页面；业务进度（领养段 / 商店段是否处理过、
    滑了几次）单独记，并在 ``preview`` 里原样还原，避免主循环两帧稳定确认
    把一次点击记成两次。
    """

    _REFERENCE_SIZE = REFERENCE_SIZE

    def __init__(
        self,
        templates: PetAdoptionTemplates | Path,
        *,
        initial_state: PetAdoptionState = PetAdoptionState.HOUSE,
        buy_food: bool = False,
        buy_toys: bool = False,
        content_pixels: bool = False,
    ) -> None:
        self._content_pixels = content_pixels
        self.templates = (
            build_pet_adoption_templates(templates)
            if is_template_root(templates)
            else templates
        )
        self.state = initial_state
        self.buy_food = buy_food
        self.buy_toys = buy_toys
        self.completed_cycles = 0
        self.finish_reason = ""
        self.adopt_checked = False
        self.shop_scrolls = 0
        # 本轮已经买过的**行**：``(品类键, 商品名中心 y)``。为什么要记到行：
        # 饲料一周 3 次，买一次只是 3/3 → 2/3，那一行**仍然是亮态**，
        # 不按行记账就会在同一行上反复回购，把一周额度一口气花光；
        # 玩具一周 1 次，买完那一行自己会变灰，另一行照常买 —— 所以上限落在「行」上，
        # 不落在「品类」上（宠物玩具有两行，两种都要买）。
        self.bought_rows: list[tuple[str, int]] = []
        # 点了某行「购买」之后记下``(品类, 行 y)``。确认框那一帧靠它回答
        # 「这一单是不是本路线自己发起的」—— 不是我发起的就绝不动那颗绿按钮。
        self.pending_buy: Optional[tuple[str, int]] = None
        # 提交后等待同行扣减或冷却证据，不按点击次数入账。
        self.receipt_buy: Optional[tuple[str, int]] = None
        # 已提交购买的行（不管回执核对成没成立）：都不再点，防重复扣费一次花光额度。
        self.submitted_rows: list[tuple[str, int]] = []
        # 开框那一刻该行的像素指纹：回店后比对，变了才算「这一行真的变了」。
        self.pending_quote: ShopRow | None = None
        # 读数不完整而没买的行：随收工结论报出去，不拦整条路线。
        self.scan_notes: list[str] = []
        self._confirmed_page = ""

    # ---- 视觉判据 ----

    def _read_atom(self, screen: np.ndarray, name: str) -> NativeGroupReading:
        atom = self.templates.evidence.atom(name)
        templates = (getattr(self.templates, name), *(
            getattr(self.templates, Path(relative).stem)
            for relative in atom.alt_template_paths
        ))
        with self._search_window(screen, atom.region) as (pixels, box, size):
            local = replace(atom, region=box, reference_size=size, prefer_content_view=False) if self._content_pixels else atom
            reading = read_profile_group(pixels, local, templates)
            if reading.truth is EvidenceTruth.ABSENT and local.title_literal:
                match = confirm_text_template(
                    pixels, templates[0], local.region, local.title_literal, local.reference_size,
                    threshold=local.threshold,
                )
                if match is not None:
                    reading = replace(reading, truth=EvidenceTruth.PRESENT, candidate=match, selected_index=0)
        if self._content_pixels and reading.candidate is not None:
            match = self._reference_match(reading.candidate, atom.region)
            if frame_geometry.to_render_point(match.center) is None:
                return NativeGroupReading(EvidenceTruth.UNKNOWN, None, None, "match_outside_content")
            reading = replace(reading, candidate=match)
        return reading

    @contextmanager
    def _search_window(self, screen: np.ndarray, region: tuple[int, int, int, int]):
        if not self._content_pixels:
            yield screen, region, self._REFERENCE_SIZE
            return
        with trace_reference_window(screen, screen, region) as pixels:
            size = (pixels.shape[1], pixels.shape[0])
            yield pixels, (0, 0, *size), size

    @staticmethod
    def _reference_match(match: Match, box: tuple[int, int, int, int]) -> Match:
        x, y, _, _ = frame_geometry.visible_reference_region(box)
        return replace(match, center=(match.center[0] + x, match.center[1] + y))

    def _buy_button_highlight(self, screen: np.ndarray, point: tuple[int, int]) -> bool:
        if not self._content_pixels:
            return button_highlight_visible(screen, point, self._REFERENCE_SIZE)
        x, y = point
        region = (x - 42, y, 84, 38)
        content = frame_geometry.clip_legacy_region_to_render(region)
        if content is None or content[2:] != region[2:]:
            raise InvalidVisualMeasurement("宠物商店购买按钮色带不在原图内")
        with trace_reference_window(screen, screen, region) as pixels:
            return button_highlight_visible(pixels, (42, 0), (84, 38))

    def _read_supply_row(self, screen: np.ndarray, row_y: int) -> ShopRow | None:
        if self._content_pixels:
            return read_shop_row(screen, row_y, SUPPLY_ROW, content_pixels=True)
        return read_shop_row(screen, row_y, SUPPLY_ROW)

    def original_closeout_page(self, screen: np.ndarray) -> str | None:
        if self._content_pixels and self.completed_cycles and self.observe_page(screen) is PetAdoptionState.SHOP:
            return state_label(PetAdoptionState.SHOP)
        return None

    def _locate(self, screen: np.ndarray, name: str) -> Optional[Match]:
        return self._read_atom(screen, name).candidate

    def _required(self, screen: np.ndarray, name: str) -> Match:
        match = self._locate(screen, name)
        if match is None:
            raise UnrecognizedScreen(
                f"宠物领养画面[{state_label(self.state)}]未识别到所需控件：{name}；"
                "已停止，未点击目标控件"
            )
        return match

    def observe_page(self, screen: np.ndarray) -> Optional[PetAdoptionState]:
        profile = self.templates.evidence
        truths = {key: self._read_atom(screen, key).truth for key in profile.page_atom_keys()}
        for page_key, state in _PAGE_STATES:
            if profile.page(page_key).evaluate_strict(truths) is EvidenceState.SAFE:
                return state
        return None

    def _at_shop_bottom(self, screen: np.ndarray) -> bool:
        reading = self._read_atom(screen, "shop_supplies_section")
        if reading.truth is EvidenceTruth.UNKNOWN:
            raise UnrecognizedScreen("宠物用品区判据未知，停止并留证")
        return reading.truth is EvidenceTruth.PRESENT

    def _cooldowns(self, screen: np.ndarray) -> list[Match]:
        """冷却文字只是辅助信号：买空由右侧按钮灰度兜底，认不准不在这里停路线。"""
        try:
            return cooldown_rows(
                screen,
                self.templates.shop_cooldown,
                reference_size=self._REFERENCE_SIZE,
                **({"content_pixels": True} if self._content_pixels else {}),
            )
        except (InvalidVisualMeasurement, cv2.error):
            return []

    def _verify_purchase_receipt(self, screen: np.ndarray) -> bool:
        """买成回执：同行配额减 1，或整行买空，满足其一即可。"""
        quote = self.pending_quote
        if quote is None or self.observe_page(screen) is not PetAdoptionState.SHOP:
            return False
        after = self._read_supply_row(screen, quote.y)
        if after is not None:
            # 商品名不参与同行证明：行位置、邻行、货币和配额已足够绑定。
            if quote.debited(
                screen, replace(after, name=quote.name, price=quote.price),
                content_pixels=self._content_pixels,
            ):
                return True
        return self._row_bought_out(screen, quote)

    def _row_bought_out(self, screen: np.ndarray, quote: ShopRow) -> bool:
        """整行买空：位置没滚动，这一行有冷却文字，或右侧「购买」按钮变灰。"""
        if not quote.stable_neighbors(screen, content_pixels=self._content_pixels):
            return False
        if any(
            abs(match.center[1] - quote.y) <= SHOP_ROW_TOLERANCE
            for match in self._cooldowns(screen)
        ):
            return True
        return not self._buy_button_highlight(screen, (SHOP_BUY_X, quote.y + SHOP_BUY_DY))

    # ---- 动作构造 ----

    def _capture_point(self, point: tuple[int, int]) -> tuple[int, int]:
        """把参考坐标动作点收口到当前坐标域；原图模式越界即拒绝下发。"""
        if not self._content_pixels:
            return point
        physical = frame_geometry.to_render_point(point)
        if physical is None:
            raise ValueError("宠物领养动作点落在游戏内容之外")
        return physical

    def _action(
        self,
        name: str,
        *,
        point: tuple[int, int],
        source_page: str,
        reason: str,
        target_pages: tuple[str, ...] = (),
        in_page_evidence: str = "",
    ) -> PetAdoptionAction:
        return PetAdoptionAction(
            name=name,
            point=self._capture_point(point),
            source_page=source_page,
            target_pages=target_pages,
            in_page_evidence=in_page_evidence,
            reason=reason,
            content_pixels=self._content_pixels,
        )

    # ---- 各页决策 ----

    def _at_house(self, screen: np.ndarray):
        if not self.adopt_checked:
            button = self._required(screen, "house_adopt_button")
            return self._action(
                "open-adopt",
                point=button.center,
                source_page=state_label(PetAdoptionState.HOUSE),
                target_pages=(state_label(PetAdoptionState.ADOPT_POPUP),),
                reason=f"宠物小屋底部绿色「领养」@{button.center}，进去确认今日免费额度",
            )
        shop = self._required(screen, "house_shop_button")
        return self._action(
            "open-shop",
            point=shop.center,
            source_page=state_label(PetAdoptionState.HOUSE),
            target_pages=(state_label(PetAdoptionState.SHOP),),
            reason=f"左下蓝色「宠物商店」@{shop.center}，检查三件宠物用品",
        )

    def _at_adopt_popup(self, screen: np.ndarray):
        """仅双免费证据成立才领养；两项明确缺失且付费券命中时只关闭。

        证据未知或冲突时安全停止；券图标不能独立判断额度。
        """

        text_reading = self._read_atom(screen, "free_adopt_text")
        hint_reading = self._read_atom(screen, "free_adopt_hint")
        paid_reading = self._read_atom(screen, "paid_ticket_icon")
        free_text = text_reading.candidate
        free_hint = hint_reading.candidate
        paid = paid_reading.candidate
        if free_text is not None and hint_reading.truth is EvidenceTruth.ABSENT:
            hint = self.templates.evidence.atom("free_adopt_hint")
            with self._search_window(screen, hint.region) as (pixels, box, size):
                free_hint = find_exact_text(pixels, box, "可免费领养1/1！", size)
            if free_hint is not None and self._content_pixels:
                free_hint = self._reference_match(free_hint, hint.region)

        if free_text is not None and free_hint is not None:
            self.adopt_checked = True
            return self._action(
                "adopt-free",
                point=free_text.center,
                source_page=state_label(PetAdoptionState.ADOPT_POPUP),
                target_pages=(state_label(PetAdoptionState.ADOPT_RESULT),),
                reason=(
                    f"左按钮写「免费」@{free_text.center}、上方有「可免费领养！」"
                    f"@{free_hint.center} ⇒ 点免费领养，不消耗任何券"
                ),
            )
        if (
            text_reading.truth is EvidenceTruth.ABSENT
            and hint_reading.truth is EvidenceTruth.ABSENT
            and paid is not None
        ):
            close = self._required(screen, "adopt_modal_close")
            self.adopt_checked = True
            return self._action(
                "close-adopt",
                point=close.center,
                source_page=state_label(PetAdoptionState.ADOPT_POPUP),
                target_pages=(state_label(PetAdoptionState.HOUSE),),
                reason=(
                    f"未识别到免费标记或免费提示，已识别到付费券@{paid.center}，"
                    f"不执行付费领养；选择底部「点击关闭」@{close.center}"
                ),
            )
        raise UnrecognizedScreen(
            "领养弹窗的三条证据对不上（免费二字 / 可免费领养提示 / 付费券图标）："
            f"免费={free_text is not None}、提示={free_hint is not None}、"
            f"券={paid is not None}；为避免消耗宠物领养券已安全停止"
        )

    def _at_adopt_result(self, screen: np.ndarray):
        """领养结果弹窗：只点底部「点击关闭」。

        ⚠️ 右下那颗「再领养一次 · 1」会**消耗 1 张宠物领养券**，绝不当成"继续"。
        """

        close = self._required(screen, "adopt_modal_close")
        return self._action(
            "dismiss-result",
            point=close.center,
            source_page=state_label(PetAdoptionState.ADOPT_RESULT),
            # 关闭结果覆盖层后回领养弹窗，再由 close-adopt 返回小屋。
            target_pages=(state_label(PetAdoptionState.ADOPT_POPUP),),
            reason=(
                f"领养结果已出，点底部「点击关闭」@{close.center} 回到领养弹窗；"
                "右下「再领养一次」要花券，不碰"
            ),
        )

    def _at_shop(self, screen: np.ndarray):
        if self.receipt_buy is not None:
            # 确认框已关掉（回到商店）：核对同行配额扣减后才算这一笔买成；
            # 没核对到就继续等，买过的行已在 submitted_rows 里，不会重复点。
            if not self._verify_purchase_receipt(screen):
                return None
            self.bought_rows.append(self.receipt_buy)
            self.receipt_buy = None
            self.pending_buy = None
            self.pending_quote = None
        if not self._at_shop_bottom(screen):
            if self.shop_scrolls >= MAX_SHOP_SCROLLS:
                raise UnrecognizedScreen(
                    f"宠物商店下滑 {self.shop_scrolls} 次后仍未看到三件宠物用品，"
                    "为避免对未知位置操作已安全停止"
                )
            self.shop_scrolls += 1
            return self._action(
                "scroll-shop",
                # 空点：落在商店左下的说明文字上，不压任何「购买」按钮。
                point=(700, 1030),
                source_page=state_label(PetAdoptionState.SHOP),
                in_page_evidence="列表整体上移，三件宠物用品进入视口",
                reason=(
                    f"上半部是宠物领养券，一律不买；下滑第 "
                    f"{self.shop_scrolls}/{MAX_SHOP_SCROLLS} 次去看底部用品"
                ),
            )

        cooldowns = self._cooldowns(screen)
        wanted = self._wanted_items()
        for key, label, row_y, point in self._buyable_rows(screen, cooldowns, wanted):
            quote = self._supply_quote(screen, label, row_y)
            if quote is None:
                # 这一行读数不完整就不买它，继续看下一件；不因此停整条路线。
                note = f"「{label}」第 {row_y} 行读数不完整，未购买"
                if note not in self.scan_notes:
                    self.scan_notes.append(note)
                continue
            self.pending_buy = (key, row_y)
            self.pending_quote = quote
            return self._action(
                "open-purchase",
                point=point,
                source_page=state_label(PetAdoptionState.SHOP),
                target_pages=(state_label(PetAdoptionState.PURCHASE),),
                reason=(
                    f"「{label}」同一行余量 {quote.quota[0]}，"
                    f"点购买@{point}进入确认"
                ),
            )
        self._finish(self._shop_done_reason(cooldowns, wanted))
        return None

    def _wanted_items(self) -> list[tuple[str, str, str]]:
        """这一轮想买的品类：``(品类键, 中文名, 名字锚点)``。两个开关默认都关。"""

        wanted: list[tuple[str, str, str]] = []
        if self.buy_food:
            wanted.append(("food", "一般饲料", "supply_food_name"))
        if self.buy_toys:
            wanted.append(("toys", "宠物玩具", "supply_toy_name"))
        return wanted

    def _buyable_rows(
        self,
        screen: np.ndarray,
        cooldowns: list[Match],
        wanted: list[tuple[str, str, str]],
    ):
        """按品类顺序给出这一轮还能买的用品行。

        逐行只回答「能不能买」：名字先命中定位，买空（冷却文字或右侧按钮变灰）
        和本轮已买过的行直接跳过，交给下一个候选。读数是否完整由调用方再看。
        """

        height, width = screen.shape[:2]
        for key, label, atom in wanted:
            expected_rows = 1 if key == "food" else 2
            evidence = self.templates.evidence.atom(atom)
            # 商品名是文字锚点（证据表里已登记 ``text_fallback``），逐行读取必须走
            # 公共入口，否则 PC 上那 2~3% 的尺度差一压就一行都认不出（12-08 实测
            # 原样 0.699/0.714、切尺度后 0.902/0.895）。
            with self._search_window(screen, evidence.region) as (pixels, box, size):
                scan = scan_repeated_with_fallback(
                    atom, pixels, getattr(self.templates, atom), evidence.threshold,
                    region=box, reference_size=size, min_gap=SHOP_ROW_TOLERANCE,
                    max_matches=expected_rows, text=evidence.text_fallback,
                    prefer_content_view=not self._content_pixels,
                )
            if self._content_pixels:
                scan = replace(scan, matches=tuple(self._reference_match(m, evidence.region) for m in scan.matches))
            if scan.rejection is not None:
                raise InvalidVisualMeasurement(f"Pet supply row {key}: {scan.rejection}")
            if len(scan.matches) < expected_rows:
                raise ShopScanUnconfirmed(f"宠物商店无法完整识别「{label}」的同类商品行")
            for name_match in sorted(scan.matches, key=lambda match: match.center[1]):
                row_y = int(name_match.center[1])
                if any(
                    kind == key
                    and abs(row_y - handled_y) < SHOP_ROW_TOLERANCE
                    for kind, handled_y in (*self.bought_rows, *self.submitted_rows)
                ):
                    continue
                point = (
                    int(name_match.center[0]) + SHOP_BUY_DX,
                    row_y + SHOP_BUY_DY,
                )
                if self._content_pixels:
                    if frame_geometry.to_render_point(point) is None:
                        continue
                elif not (0 <= point[0] < width and 0 <= point[1] < height):
                    continue
                if self._row_sold_out(screen, row_y, point, cooldowns):
                    continue
                yield key, label, row_y, point

    def _row_sold_out(
        self,
        screen: np.ndarray,
        row_y: int,
        button_point: tuple[int, int],
        cooldowns: list[Match],
    ) -> bool:
        """已经买完：这一行有冷却文字，或右侧「购买」按钮是灰的。"""
        if any(abs(row_y - row.center[1]) < SHOP_ROW_TOLERANCE for row in cooldowns):
            return True
        return not self._buy_button_highlight(screen, button_point)

    def _supply_quote(self, screen: np.ndarray, label: str, row_y: int) -> ShopRow | None:
        quote = self._read_supply_row(screen, row_y)
        if quote is None:
            return None
        return quote if quote.name == label else replace(quote, name=label)

    def _at_purchase(self, screen: np.ndarray):
        """购买确认框：先确认这一单是自己发起的，再点右下绿色「购买」。"""

        if self.pending_buy is None:
            raise ShopScanUnconfirmed(
                "识别到「购买商品」确认框，但无待确认购买记录；不点击确认或取消"
            )
        buy = self._required(screen, "confirm_buy")
        key, _row_y = self.pending_buy
        label = "一般饲料" if key == "food" else "宠物玩具"
        quote = self.pending_quote
        redesigned = buy.center[1] > 860
        # 单价不参与授权：同行商品、货币与授权数量已足以绑定这一单。
        if quote is None or not quote.authorizes(
            screen,
            name=(955, 495 if redesigned else 550, 300, 52),
            price=None,
            currency=(922, 938) if redesigned else (942, 816),
            quantity=(894, 658, 134, 85) if redesigned else None,
            content_pixels=self._content_pixels,
        ):
            raise ShopScanUnconfirmed(f"「{label}」确认框与同行商品、货币或授权数量不一致")
        return self._action(
            "confirm-purchase",
            point=buy.center,
            source_page=state_label(PetAdoptionState.PURCHASE),
            target_pages=(state_label(PetAdoptionState.SHOP),),
            reason=(
                f"确认框里点绿色「购买」@ {buy.center}，提交购入「{label}」1 件"
                "（回店核对配额变化后才计入已买）"
            ),
        )

    def _shop_done_reason(
        self, cooldowns: list[Match], wanted: list[tuple[str, str, str]]
    ) -> str:
        if self.bought_rows:
            food = sum(1 for key, _y in self.bought_rows if key == "food")
            toys = sum(1 for key, _y in self.bought_rows if key == "toys")
            parts = []
            if food:
                parts.append(f"一般饲料 {food} 件")
            if toys:
                parts.append(f"宠物玩具 {toys} 件")
            tail = f"本轮已购入 {'、'.join(parts)}（同一行一轮只买一次）"
        elif not wanted:
            tail = "用品未开启购买（饲料与玩具购入均未开启，本轮只确认状态）"
        else:
            tail = f"{'、'.join(label for _key, label, _atom in wanted)}本轮无可购买项"
        notes = "；".join(self.scan_notes)
        return (
            f"三件宠物用品中 {len(cooldowns)}/{COOLDOWN_ROW_COUNT} 行在冷却或本周已购入，"
            + tail
            + (f"；{notes}" if notes else "")
        )

    def _finish(self, reason: str) -> None:
        """完成本轮；preview 恢复计数，保留多轮运行的正常推进能力。"""
        self.state = PetAdoptionState.FINISHED
        self.completed_cycles += 1
        self.finish_reason = reason

    # ---- 主循环接口 ----

    def next_action(self, screen: np.ndarray) -> Optional[PetAdoptionAction]:
        page = self.observe_page(screen)
        if page is None:
            self._confirmed_page = ""
            raise UnknownPage(
                f"宠物领养画面[{state_label(self.state)}]未识别；"
                "已停止并保留诊断证据"
            )
        self.state = page
        self._confirmed_page = state_label(page)
        handler = {
            PetAdoptionState.HOUSE: self._at_house,
            PetAdoptionState.ADOPT_POPUP: self._at_adopt_popup,
            PetAdoptionState.ADOPT_RESULT: self._at_adopt_result,
            PetAdoptionState.SHOP: self._at_shop,
            PetAdoptionState.PURCHASE: self._at_purchase,
        }[page]
        try:
            return handler(screen)
        except InvalidVisualMeasurement as error:
            raise UnrecognizedScreen(f"宠物用品判据未知，停止并留证：{error}") from error

    def preview(self, screen: np.ndarray):
        """两帧稳定确认的试算入口：算完把业务进度原样还回去。"""
        snapshot = (
            self.state,
            self.completed_cycles,
            self.finish_reason,
            self.adopt_checked,
            self.shop_scrolls,
            self._confirmed_page,
            # ⚠️ ``bought_rows`` 必须**拷一份**再还原：试算里那句 ``append`` 会改到
            # 同一个 list 上，不拷贝就等于试算把"已购买"提前记上，真跑时反而不买了。
            list(self.bought_rows),
            self.pending_buy,
            # 预览必须还原待确认购买账本，不能在试算中核销回执。
            self.receipt_buy,
            list(self.submitted_rows),
            self.pending_quote,
            list(self.scan_notes),
        )
        try:
            action = self.next_action(screen)
            return action, (self.state, self.completed_cycles)
        finally:
            (
                self.state,
                self.completed_cycles,
                self.finish_reason,
                self.adopt_checked,
                self.shop_scrolls,
                self._confirmed_page,
                self.bought_rows,
                self.pending_buy,
                self.receipt_buy,
                self.submitted_rows,
                self.pending_quote,
                self.scan_notes,
            ) = snapshot


def state_label_of(state: PetAdoptionState) -> str:
    return state_label(state)


def detect_resume_point(
    machine: "PetAdoptionStateMachine",
    screen: np.ndarray,
) -> Optional[ResumePoint]:
    """开局接力：停在宠物小屋 / 领养弹窗 / 宠物商店都能就地接管。

    判据与运行期同源（直接调状态机自己的 ``observe_page``），不另定阈值。
    本状态机每帧重判页面，拨状态下一帧就被覆盖，所以 ``state`` 恒为 None。
    """
    return observe_page_probe(
        machine,
        screen,
        resumable=_RESUMABLE_STATES,
        label=state_label,
        entry_page=PetAdoptionState.HOUSE,
        entry=PET_HOUSE_PAGE,
    )


class PetAdoptionRunner(ModeRunnerBase):
    """宠物领养 Runner。主循环协议见 ``ModeRunnerBase``。"""

    _MODE_LABEL = "宠物领养"
    _REQUIRE_TRANSITION_CONTRACT = True
    _SHOP_PURCHASE_ACTIONS = frozenset({"open-purchase", "confirm-purchase"})
    _TIMEOUT_SECONDS = {
        PetAdoptionState.HOUSE: 45,
        PetAdoptionState.ADOPT_POPUP: 45,
        PetAdoptionState.ADOPT_RESULT: 45,
        PetAdoptionState.SHOP: 60,
        PetAdoptionState.PURCHASE: 45,
        PetAdoptionState.FINISHED: 45,
    }
    # 这条路线不打架。
    _BATTLE_ENTRY_ACTION = None
    _SETTLED_BATTLE_STATE = None
    # 普通点击统一使用公共间隔；连续下滑仍沿用商店手势节奏。
    _ORDINARY_TRANSITION_ACTIONS = frozenset({
        "open-adopt", "adopt-free", "dismiss-result", "close-adopt",
        "open-shop", "open-purchase", "confirm-purchase",
    })
    _SHORT_RETRY_ACTIONS = frozenset({"scroll-shop"})
    _SHORT_RETRY_SECONDS = 8.0

    def __init__(
        self,
        machine: PetAdoptionStateMachine,
        runtime: Runtime,
        *,
        sleep: Callable[[float], None] = default_sleep,
        poll_seconds: float = 1.0,
        recovery_gate: RecoveryGate | None = None,
        buy_food: bool = False,
        buy_toys: bool = False,
    ) -> None:
        # 两个购入开关默认关闭，与「上线前不买任何商店用品」的口径一致。
        # 与 labyrinth_stone 同一套注入方式：选项装到 Runner、由它写进状态机。
        machine.buy_food = buy_food
        machine.buy_toys = buy_toys
        super().__init__(
            machine,
            runtime,
            sleep=sleep,
            poll_seconds=poll_seconds,
            recovery_gate=recovery_gate,
        )

    def route_note(self) -> str:
        if self.runtime.dry_run or self.machine.completed_cycles < 1:
            return ""
        return self.machine.finish_reason or "宠物领养与商店用品均已处理"

    def run(self, max_cycles: Optional[int] = None) -> int:
        """已提交购买却没核对到同行配额扣减时，按「待确认」收尾。

        补点与超时仍走基类主循环；这里只把结论从普通失败改成对账现场：
        正式入口遇到 ``PurchaseReceiptUnclear`` 不回大厅、标待确认，
        否则钱可能已经花了，用户却只看到一条普通超时。
        """
        try:
            return super().run(max_cycles)
        except (ManualStop, PurchaseReceiptUnclear, ResourceExhausted):
            raise
        except RuntimeError as error:
            if self.machine.receipt_buy is None:
                raise
            raise PurchaseReceiptUnclear(
                f"宠物商店 {self.machine.receipt_buy} 的购买已提交，"
                f"未核对到同行配额扣减；请对账实际扣费。{error}"
            ) from error

    def _state_label(self, state: PetAdoptionState) -> str:
        return state_label(state)

    def _action_retry_seconds(self, action_name: str) -> float:
        if action_name in self._SHORT_RETRY_ACTIONS:
            return self._SHORT_RETRY_SECONDS
        return super()._action_retry_seconds(action_name)

    def _after_action_click(self, action: PetAdoptionAction) -> None:
        """``scroll-shop`` 的点击是空点，真正的下滑手势在这里补发。

        主循环的动作通道只有点击；状态机里做滑动会被 ``preview`` 每帧重放。
        """
        if action.name == "confirm-purchase":
            purchase = self.machine.pending_buy
            assert purchase is not None
            # 提交后不在点击钩子里等回执：确认框还挂着就由主循环按公共口径补点，
            # 关了回到商店再核对同行配额扣减（见 ``_at_shop``）。
            self.machine.receipt_buy = purchase
            if purchase not in self.machine.submitted_rows:
                self.machine.submitted_rows.append(purchase)
        if action.name == "scroll-shop":
            raw = self.machine._content_pixels
            self.runtime.swipe(
                self.machine._capture_point(SHOP_SCROLL_START),
                self.machine._capture_point(SHOP_SCROLL_END),
                SHOP_SCROLL_DURATION_MS,
                "pet-shop-scroll",
                **({"content_pixels": True} if raw else {}),
            )

    def _log_cycle_completed(self) -> None:
        reason = getattr(self.machine, "finish_reason", "")
        self.runtime.log(
            f"模式={self._MODE_LABEL} 状态=完成一遍 "
            f"cycles={self.machine.completed_cycles} 结论={reason or '已走完出口'}"
        )
