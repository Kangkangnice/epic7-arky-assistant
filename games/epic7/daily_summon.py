"""每日圣约免费召唤。按剩余免费次数和当帧报价逐批执行。"""

from copy import copy
from enum import Enum
from pathlib import Path

from auto_game_unified.core.runtime import (
    ManualStop,
    PurchaseReceiptUnclear,
    SceneEvidenceUnconfirmed,
)
from auto_game_unified.games.epic7.evidence.daily_summon import SummonReader
from auto_game_unified.games.epic7.resume_probe import ResumePoint
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase


def next_free_batch(
    remaining: int, *, single_free: bool, ten_free: bool, allow_ten: bool = False
) -> int:
    """按已核实的剩余次数和当帧免费报价选一批。每批结束后须重新判定。"""
    if not allow_ten:
        return 1 if remaining == 1 and single_free else 0
    if remaining >= 10 and ten_free:
        return 10
    if remaining >= 1 and single_free:
        return 1
    return 0


class SummonState(Enum):
    LIST = "召唤列表"
    POOL = "圣约召唤"
    RESULT = "召唤结果"


def detect_resume_point(machine, screen):
    if machine.reader.list_page(screen):
        return ResumePoint("召唤", entry="summon_list")
    return None


class DailySummonMachine:
    def __init__(self, root: Path, state=SummonState.LIST.value):
        self.reader = SummonReader(root)
        self.state = SummonState(state)
        self.allow_ten = False
        self.remaining = 0
        self.total = 0
        self.batch = 0
        self.confirmed = 0
        self.skipped = False
        self.completed_cycles = 0
        self._confirmed_page = ""
        self.pending = False
        self.returning = False
        self.before = None
        self.note = ""

    def original_closeout_page(self, screen):
        if not self.pending:
            if self.reader.paid_only(screen):
                return SummonState.POOL.value
            if self.completed_cycles and not self.allow_ten:
                offer = self.reader.free_offer(screen)
                if offer is not None and offer.remaining > 1:
                    return SummonState.POOL.value
        return None

    def preview(self, screen):
        trial = copy(self)
        action = trial.next_action(screen)
        return action, (
            trial.state,
            trial.completed_cycles,
            trial.before,
            trial.note,
            trial.remaining,
            trial.total,
            trial.batch,
            trial.confirmed,
        )

    def _action(self, page, name, point, target, reason):
        self.state = page
        self._confirmed_page = page.value
        return RouteAction(
            name,
            point,
            source_page=page.value,
            target_pages=(target.value,),
            reason=reason,
        )

    def next_action(self, screen):
        self._confirmed_page = ""
        r = self.reader
        if self.completed_cycles:
            return None
        if self.pending and not self.returning:
            return self._result(screen)
        if r.active(screen):
            return self._pool(screen)
        if self.pending:
            raise RuntimeError("等待本轮返回圣约池")
        tab = r.tab(screen)
        if tab:
            return self._action(
                SummonState.LIST,
                "choose-covenant",
                tab.center,
                SummonState.POOL,
                "召唤列表中的圣约召唤",
            )
        raise RuntimeError("等待召唤列表或圣约池")

    def _pool(self, screen):
        r = self.reader
        offer = r.free_offer(screen)
        if not offer and not r.paid_only(screen):
            raise SceneEvidenceUnconfirmed("未核实圣约免费次数与报价")
        if self.pending:
            if self.before is None or self.before != r.balances(screen):
                raise SceneEvidenceUnconfirmed("未确认两种书签和天空石余额与召唤前一致")
            expected = self.remaining - self.batch
            if offer is None:
                if expected != 0:
                    raise SceneEvidenceUnconfirmed(f"预计剩余免费{expected}次，实际两档均付费")
                self.confirmed += self.batch
                summary = "免费单抽1次" if self.confirmed == 1 else f"免费召唤{self.confirmed}次"
                return self._finish(f"{summary}，已核对结果、付费报价和余额")
            if (offer.remaining, offer.total) != (expected, self.total):
                raise SceneEvidenceUnconfirmed(
                    f"免费次数不符，预计{expected}/{self.total}，实际{offer.remaining}/{offer.total}"
                )
            self.confirmed += self.batch
        elif offer is None:
            return self._finish("圣约单抽和十连均显示付费，跳过")
        self.remaining, self.total = offer.remaining, offer.total
        if not self.allow_ten and self.remaining > 1:
            return self._finish(f"剩余免费{self.remaining}次，未开启活动免费召唤，跳过")
        if not self.pending:
            self.before = r.balances(screen)
            if self.before is None:
                raise SceneEvidenceUnconfirmed("未确认圣约召唤前的资源余额")
        self.batch = next_free_batch(
            self.remaining,
            single_free=offer.single is not None,
            ten_free=offer.ten is not None,
            allow_ten=self.allow_ten,
        )
        ten = self.batch == 10
        point = offer.ten if ten else offer.single
        if not self.batch or point is None:
            raise SceneEvidenceUnconfirmed("未确认当前可用的免费召唤档位")
        return self._action(
            SummonState.POOL,
            "open-free-ten" if ten else "open-free-single",
            point,
            SummonState.RESULT,
            f"圣约召唤 剩余免费{self.remaining}/{self.total} 本批免费{self.batch}次",
        )

    def _result(self, screen):
        r = self.reader
        if self.batch == 10:
            expected = (self.remaining - self.batch, self.total)
            back = r.summary_back(screen, expected=expected)
            if back:
                return self._action(
                    SummonState.RESULT,
                    "close-summary",
                    back,
                    SummonState.POOL,
                    f"圣约十连汇总 返回核对预计剩余{expected[0]}次",
                )
            if not self.skipped:
                skip = r.reveal_skip(screen)
                if skip:
                    return self._action(
                        SummonState.RESULT,
                        "skip-reveal",
                        skip,
                        SummonState.RESULT,
                        "十连展示 详细信息 下一页 跳过",
                    )
        else:
            back = r.result_back(screen)
            if back:
                return self._action(
                    SummonState.RESULT,
                    "close-result",
                    back,
                    SummonState.POOL,
                    "本轮召唤结果 详细信息 返回",
                )
        raise RuntimeError(f"等待本轮圣约{self.batch}次召唤回执")

    def _finish(self, note):
        self.state = SummonState.POOL
        self._confirmed_page = self.state.value
        self.note = note
        self.pending = False
        self.completed_cycles = 1
        return None


class DailySummonRunner(ModeRunnerBase):
    _MODE_LABEL = "每日免费圣约召唤"
    _REQUIRE_TRANSITION_CONTRACT = True
    _ALLOW_UNKNOWN_SCREEN_WAKE = False
    _PRESERVE_SCENE_ERRORS = (SceneEvidenceUnconfirmed,)
    _TIMEOUT_SECONDS = {state: 45 for state in SummonState}
    _ORDINARY_TRANSITION_ACTIONS = frozenset({"choose-covenant"})

    def __init__(self, machine, runtime, *, allow_ten=False, **kwargs):
        machine.allow_ten = allow_ten
        super().__init__(machine, runtime, **kwargs)

    def _stable_action_signature(self, preview_action, outcome):
        return repr((preview_action, outcome))

    def _perform_action(self, action):
        if not self.runtime.dry_run:
            machine = self.machine
            if action.name in ("open-free-ten", "open-free-single"):
                machine.skipped = False
                machine.pending = True
                machine.returning = False
            elif action.name == "skip-reveal":
                machine.skipped = True
            elif action.name in ("close-result", "close-summary"):
                machine.returning = True
        super()._perform_action(action)

    def route_note(self):
        return self.machine.note

    def _close_out(self):
        if self.machine.pending:
            raise PurchaseReceiptUnclear(f"圣约召唤结果待确认，停止输入。{self.resource_reason or ''}")
        super()._close_out()

    def run(self, max_cycles=None):
        try:
            return super().run(1)
        except (ManualStop, PurchaseReceiptUnclear):
            raise
        except Exception as exc:
            if self.machine.pending:
                raise PurchaseReceiptUnclear(f"圣约召唤结果待确认，停止输入。{exc}") from exc
            raise
