"""每日圣约免费召唤。仅支持已验证的免费单抽和 11 次活动报价。"""

from copy import copy
from enum import Enum
from pathlib import Path

from auto_game_unified.core.runtime import ManualStop, PurchaseReceiptUnclear, SceneEvidenceUnconfirmed
from auto_game_unified.games.epic7.evidence.daily_summon import SummonReader
from auto_game_unified.games.epic7.resume_probe import ResumePoint
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase


def next_free_batch(remaining: int, *, single_free: bool, ten_free: bool) -> int:
    """按已核实的剩余次数和当帧免费报价选一批。每批结束后须重新判定。"""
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
        self.batch = 1
        self.skipped = False
        self.ten_done = False
        self.completed_cycles = 0
        self._confirmed_page = ""
        self.pending = False
        self.returning = False
        self.before = None
        self.note = ""

    def original_closeout_page(self, screen):
        if not self.pending and self.reader.paid_only(screen):
            return SummonState.POOL.value
        return None

    def preview(self, screen):
        trial = copy(self)
        action = trial.next_action(screen)
        return action, (trial.state, trial.completed_cycles, trial.before, trial.note)

    def _action(self, page, name, point, target, reason):
        self.state = page
        self._confirmed_page = page.value
        return RouteAction(
            name, point, source_page=page.value, target_pages=(target.value,),
            reason=reason, content_pixels=True,
        )

    def next_action(self, screen):
        self._confirmed_page = ""
        r = self.reader
        if self.completed_cycles:
            return None
        if self.pending:
            if self.batch == 10:
                return self._ten_receipt(screen)
            if self.returning and r.paid_only(screen):
                if self.before is None or self.before != r.balances(screen):
                    raise SceneEvidenceUnconfirmed("未确认两种书签和天空石余额与召唤前一致")
                summary = "免费召唤11次" if self.ten_done else "免费单抽1次"
                return self._finish(f"{summary}，已核对结果、付费报价和余额")
            if not self.returning:
                back = r.result_back(screen)
                if back:
                    return self._action(
                        SummonState.RESULT, "close-result", back, SummonState.POOL,
                        "本轮神器结果 详细信息 返回",
                    )
            raise RuntimeError("等待本轮圣约单抽回执")
        if r.active(screen):
            ten = r.ten_offer(screen)
            point = ten or r.single_offer(screen)
            if point:
                self.before = r.balances(screen)
                if self.before is None:
                    raise SceneEvidenceUnconfirmed("未确认圣约召唤前的资源余额")
                if ten:
                    return self._action(
                        SummonState.POOL, "open-free-ten", ten, SummonState.RESULT,
                        "圣约召唤 免费11次 两档均免费",
                    )
                return self._action(
                    SummonState.POOL, "open-free-single", point, SummonState.RESULT,
                    "圣约召唤 免费1次 单抽免费 十连标价50",
                )
            if r.paid_only(screen):
                return self._finish("圣约单抽和十连均显示付费，跳过")
            raise SceneEvidenceUnconfirmed("未核实圣约免费次数与报价")
        tab = r.tab(screen)
        if tab:
            return self._action(
                SummonState.LIST, "choose-covenant", tab.center, SummonState.POOL,
                "召唤列表中的圣约召唤",
            )
        raise RuntimeError("等待召唤列表或圣约池")

    def _ten_receipt(self, screen):
        r = self.reader
        if self.returning:
            point = r.single_offer(screen)
            if point:
                if self.before is None or self.before != r.balances(screen):
                    raise SceneEvidenceUnconfirmed("未确认十连前后两种书签和天空石余额一致")
                return self._action(
                    SummonState.POOL, "open-free-single", point, SummonState.RESULT,
                    "已核对十连结果和余额 仅剩免费1次 十连标价50",
                )
        else:
            back = r.summary_back(screen)
            if back:
                return self._action(
                    SummonState.RESULT, "close-summary", back, SummonState.POOL,
                    "圣约召唤结果 余1次 返回",
                )
            if not self.skipped:
                skip = r.reveal_skip(screen)
                if skip:
                    return self._action(
                        SummonState.RESULT, "skip-reveal", skip, SummonState.RESULT,
                        "十连展示 详细信息 下一页 跳过",
                    )
        raise RuntimeError("等待本轮圣约十连汇总或剩余免费单抽报价")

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

    def _stable_action_signature(self, preview_action, outcome):
        return repr((preview_action, outcome))

    def _perform_action(self, action):
        if not self.runtime.dry_run:
            machine = self.machine
            if action.name in ("open-free-ten", "open-free-single"):
                machine.ten_done = machine.batch == 10
                machine.batch = 10 if action.name == "open-free-ten" else 1
                machine.pending = True
                machine.returning = False
            elif action.name == "skip-reveal":
                machine.skipped = True
            elif action.name in ("close-result", "close-summary"):
                machine.returning = True
        super()._perform_action(action)

    def route_note(self):
        return self.machine.note

    def run(self, max_cycles=None):
        try:
            return super().run(1)
        except (ManualStop, PurchaseReceiptUnclear):
            raise
        except Exception as exc:
            if self.machine.pending:
                raise PurchaseReceiptUnclear(f"圣约召唤结果待确认，停止输入。{exc}") from exc
            raise
