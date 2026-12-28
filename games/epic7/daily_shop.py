"""一般商店每日巡检和逐件购买。交易只接受本轮发起的目标。"""

from __future__ import annotations

from copy import copy
from enum import Enum
from pathlib import Path

from auto_game_unified.core.runtime import (
    ManualStop,
    PurchaseReceiptUnclear,
    SceneEvidenceUnconfirmed,
)
from auto_game_unified.games.epic7.evidence.daily_shop import ENERGY, FREE, LABEL, NAMES, ShopReader
from auto_game_unified.games.epic7.resume_probe import ResumePoint
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.unknown_screen import UnknownPage


class ShopState(Enum):
    MENU = "商店分类"
    SHELF = "一般商店"
    CONFIRM = "购买确认"
    RESULT = "购买结果"


# 商店列表两行之间的空隙，先复位再向后逐屏检查。
SWIPES = {
    "reset": ((715, 588), (1560, 588)),
    "next": ((1560, 588), (715, 588)),
    "menu": ((281, 857), (281, 421)),
}


def detect_resume_point(machine, screen):
    if machine.reader.store(screen):
        return ResumePoint("商店", entry="daily_store")
    return None


class DailyShopMachine:
    def __init__(self, root: Path, state: str):
        self.reader = ShopReader(root)
        self.state = ShopState(state)
        self._confirmed_page = ""
        self.completed_cycles = 0
        self.buy_energy = False
        self.done: tuple[str, ...] = ()
        self.pending = ""
        self.submitted = False
        self.scrolls = 0
        self.menu_scrolls = 0

    def preview(self, screen):
        trial = copy(self)
        action = trial.next_action(screen)
        return action, (trial.state, trial.completed_cycles, trial.done)

    def original_closeout_page(self, screen):
        if not self.pending and self.reader.general(screen):
            return ShopState.SHELF.value
        return None

    def _action(self, name, point, targets, reason):
        return RouteAction(
            name,
            point,
            source_page=self._confirmed_page,
            target_pages=tuple(s.value for s in targets),
            content_pixels=True,
            reason=reason,
        )

    def _page(self, state):
        self.state = state
        self._confirmed_page = state.value

    def _finish_item(self, item, status):
        self.done += (f"{item}{status}",)
        self.pending = ""
        self.submitted = False
        self.scrolls = 0

    def next_action(self, screen):
        r = self.reader
        self._confirmed_page = ""
        if self.pending:
            close = r.reward(screen, self.pending)
            if close:
                self._page(ShopState.RESULT)
                return self._action(
                    "dismiss-" + NAMES[self.pending],
                    close,
                    (ShopState.SHELF,),
                    self.pending + " 领取结果",
                )
        if self.pending == ENERGY and self.buy_energy and not self.submitted:
            confirm = r.dialog(screen, self.pending)
            if confirm:
                self._page(ShopState.CONFIRM)
                return self._action(
                    "confirm-" + NAMES[self.pending],
                    confirm,
                    (ShopState.SHELF, ShopState.RESULT),
                    self.pending + " 100友情点",
                )
        if not r.general(screen):
            if self.pending:
                raise RuntimeError(f"等待{self.pending}确认窗口或回执")
            if not r.store(screen):
                raise UnknownPage("未确认每日商店前景或本笔交易回执")
            self._page(ShopState.MENU)
            tab = r.category(screen)
            if tab:
                return self._action("select-store", tab.center, (ShopState.SHELF,), "商店分类")
            if self.menu_scrolls >= 3 or r.locate(screen, "selected", (6, 138, 232, 922)):
                raise SceneEvidenceUnconfirmed("未确认一般商店页签")
            return self._scroll("menu", self.menu_scrolls)
        self._page(ShopState.SHELF)
        items = (FREE, ENERGY) if self.buy_energy else (FREE,)
        for item in items[len(self.done) :]:
            card = r.card(screen, item)
            if card and card.sold:
                self._finish_item(item, "已确认售罄" if self.pending else "已购")
                continue
            if card and card.blocked:
                self._finish_item(item, f"显示{card.blocked}，跳过")
                continue
            # 余额不足时价格可能变灰。已发起的交易仍须核对回执。
            balance = r.balance(screen) if item == ENERGY and not self.pending else None
            if balance is not None and balance < 100:
                self._finish_item(item, "友情点不足，跳过")
                continue
            if card is None:
                if self.scrolls >= 6:
                    raise SceneEvidenceUnconfirmed(f"未确认{item}的商品或限购状态")
                return self._scroll("reset" if self.scrolls < 2 else "next", self.scrolls)
            if self.pending:
                raise RuntimeError(f"等待{item}购买结果")
            reason = item + " 每日1/1 免费"
            if item == ENERGY:
                if balance is None:
                    raise SceneEvidenceUnconfirmed("未确认友情点余额")
                reason = f"{item} 每日1/1 友情点100 持有{balance}"
            return self._action(
                "open-" + NAMES[item],
                card.button,
                (ShopState.CONFIRM, ShopState.RESULT, ShopState.SHELF),
                reason,
            )
        self.completed_cycles = 1
        return None

    def _scroll(self, key, number):
        return self._action(
            f"scroll-{key}-{number}", SWIPES[key][0], (self.state,), "继续查找商品或分类"
        )


class DailyShopRunner(ModeRunnerBase):
    _MODE_LABEL = LABEL
    _REQUIRE_TRANSITION_CONTRACT = True
    _ALLOW_UNKNOWN_SCREEN_WAKE = False
    _PRESERVE_SCENE_ERRORS = (SceneEvidenceUnconfirmed,)
    _TIMEOUT_SECONDS = {state: 28 for state in ShopState}
    _ORDINARY_TRANSITION_ACTIONS = frozenset({"select-store"})

    def __init__(self, machine, runtime, *, buy_energy=False, **kwargs):
        machine.buy_energy = buy_energy
        super().__init__(machine, runtime, **kwargs)

    def _stable_action_signature(self, preview_action, outcome):
        return repr((preview_action, outcome))

    def _perform_action(self, action):
        machine = self.machine
        if action.name.startswith("scroll-"):
            key = action.name.split("-")[1]
            self.runtime.swipe(*SWIPES[key], 500, action.name, content_pixels=True)
            if key == "menu":
                machine.menu_scrolls += 1
            else:
                machine.scrolls += 1
            return
        if not self.runtime.dry_run:
            if action.name.startswith("open-"):
                machine.scrolls = 0
                machine.pending = FREE if action.name == "open-free" else ENERGY
            elif action.name.startswith("confirm-"):
                machine.submitted = True
        super()._perform_action(action)

    def run(self, max_cycles=None):
        try:
            return super().run(1)
        except (ManualStop, PurchaseReceiptUnclear):
            raise
        except Exception as exc:  # 交易未决时读图、解码、OCR 异常均需保留现场。
            if self.machine.pending:
                raise PurchaseReceiptUnclear(
                    f"{self.machine.pending}结果待确认，请核对限购状态。{exc}"
                ) from exc
            raise

    def route_note(self):
        return "；".join(self.machine.done)
