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


# 商店列表两行之间的空隙，先复位再向后逐屏检查。
SWIPES = {
    "reset": ((715, 588), (1560, 588)),
    "next": ((1560, 588), (715, 588)),
    "menu": ((281, 857), (281, 421)),
}


def detect_resume_point(machine, screen):
    if machine.templates.store(screen):
        return ResumePoint("商店", entry="daily_store")
    return None


class DailyShopMachine:
    def __init__(self, root: Path, state: str):
        self.templates = ShopReader(root)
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
        if not self.pending and self.templates.general(screen):
            return ShopState.SHELF.value
        return None

    def _action(self, name, point, targets, reason, *, in_page_evidence=""):
        return RouteAction(
            name,
            point,
            source_page=self._confirmed_page,
            target_pages=tuple(s.value for s in targets),
            in_page_evidence=in_page_evidence,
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
        if len(self.done) == (2 if self.buy_energy else 1):
            self.completed_cycles = 1

    def next_action(self, screen):
        r = self.templates
        self._confirmed_page = ""
        if self.pending == ENERGY and self.buy_energy and not self.submitted:
            confirm = r.dialog(screen, self.pending)
            if confirm:
                self._page(ShopState.CONFIRM)
                return self._action(
                    "confirm-" + NAMES[self.pending],
                    confirm,
                    (ShopState.SHELF,),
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
            if self.menu_scrolls >= 3:
                raise SceneEvidenceUnconfirmed("未确认一般商店页签")
            return self._scroll("menu", self.menu_scrolls)
        self._page(ShopState.SHELF)
        items = (FREE, ENERGY) if self.buy_energy else (FREE,)
        if len(self.done) < len(items):
            item = items[len(self.done)]
            card = r.card(screen, item)
            if self.pending:
                # 未决交易只能由本商品提交后的售罄回执结算。
                # 余额、按钮禁用和商品移出视野都不证明提交结果。
                if self.pending == item and self.submitted and card and card.item == item and card.sold:
                    self._finish_item(item, "已确认售罄")
                    return None
                raise RuntimeError(f"等待{self.pending}购买结果")
            if card and card.sold:
                self._finish_item(item, "已购")
                return None
            if card and card.blocked:
                self._finish_item(item, f"显示{card.blocked}，跳过")
                return None
            # 余额不足时价格可能变灰，只在发起交易前判断。
            balance = r.balance(screen) if item == ENERGY else None
            if balance is not None and balance < 100:
                self._finish_item(item, "友情点不足，跳过")
                return None
            if card is None:
                if self.scrolls >= 6:
                    raise SceneEvidenceUnconfirmed(f"未确认{item}的商品或限购状态")
                return self._scroll("reset" if self.scrolls < 2 else "next", self.scrolls)
            reason = item + " 每日1/1 免费"
            if item == ENERGY:
                if balance is None:
                    raise SceneEvidenceUnconfirmed("未确认友情点余额")
                reason = f"{item} 每日1/1 友情点100 持有{balance}"
            return self._action(
                "open-" + NAMES[item],
                card.button,
                () if item == FREE else (ShopState.CONFIRM,),
                reason,
                in_page_evidence="同卡限购由1/1变为0/1" if item == FREE else "",
            )
        if self.pending:
            raise RuntimeError(f"等待{self.pending}购买结果")
        self.completed_cycles = 1
        return None

    def _scroll(self, key, number):
        return self._action(
            f"scroll-{key}-{number}", SWIPES[key][0], (), "继续查找商品或分类",
            in_page_evidence="下一帧重新确认分类或同卡商品状态",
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

    def _stable_next_action(self, screen, stable):
        before = len(self.machine.done)
        result = super()._stable_next_action(screen, stable)
        for receipt in self.machine.done[before:]:
            self.runtime.log(f"模式={LABEL} 商品结果={receipt}")
        return result

    def _is_normal_idle(self):
        # 本商品的回执已经独立入账；下一帧检查下一件商品。
        return self.machine.buy_energy and len(self.machine.done) == 1 and not self.machine.pending

    def _perform_action(self, action):
        machine = self.machine
        if action.name.startswith("scroll-"):
            key = action.name.split("-")[1]
            self.runtime.swipe(*SWIPES[key], 500, action.name)
            if key == "menu":
                machine.menu_scrolls += 1
            else:
                machine.scrolls += 1
            return
        if not self.runtime.dry_run:
            if action.name.startswith("open-"):
                machine.scrolls = 0
                machine.pending = FREE if action.name == "open-free" else ENERGY
                # 免费按钮直接提交；行动力须在确认框再次授权后才提交。
                machine.submitted = action.name == "open-free"
            elif action.name.startswith("confirm-"):
                machine.submitted = True
        super()._perform_action(action)

    def _pending_failure(self, detail=""):
        if self.machine.submitted:
            message = f"{self.machine.pending}结果待确认，请核对限购状态。"
            error_type = PurchaseReceiptUnclear
        else:
            message = f"{self.machine.pending}购买确认未通过，未发出付款确认。"
            error_type = SceneEvidenceUnconfirmed
        return error_type(self._with_confirmed_items(message + detail))

    def _close_out(self):
        if self.machine.pending:
            raise self._pending_failure()
        super()._close_out()

    def run(self, max_cycles=None):
        try:
            result = super().run(1)
        except ManualStop:
            raise
        except Exception as exc:  # 交易未决时读图、解码、OCR 异常均需保留现场。
            if self.machine.pending:
                expected = self._pending_failure()
                if type(exc) is type(expected) and str(exc) == str(expected):
                    raise
                raise self._pending_failure(str(exc)) from exc
            if self.machine.done and isinstance(exc, SceneEvidenceUnconfirmed):
                raise SceneEvidenceUnconfirmed(self._with_confirmed_items(str(exc))) from exc
            if self.machine.done and type(exc) is RuntimeError:
                raise RuntimeError(self._with_confirmed_items(str(exc))) from exc
            raise
        if self.machine.pending:
            raise self._pending_failure()
        return result

    def _with_confirmed_items(self, message):
        note = self.route_note()
        return f"{message}；已确认项目：{note}" if note else message

    def route_note(self):
        return "；".join(self.machine.done)
