"""圣域收菜：只处理精灵之森三行资源及照料。

- 从上到下领取可领行，确认奖励弹窗出现后由路线关闭，再检查下一行。
- 领取优先；没有可领行时核对照料可用性，照料以文字近白占比判断。
- 不用红点、背景绝对亮度或 1/3 数字代替可领/可照料证据，不解析领取数量。
- 领取与照料任一判据未知不计作收工；重复动作受公共上限保护。
- 领取要求目标奖励弹窗出现，照料是页内动作；每次重新观察实际可用状态。
- 只在三行无可领且照料不可用的有效观测下结束，其他圣域建筑不在范围内。

标定：领取阈值 0.80，正例最低 0.9744、负例最高 0.5498。
照料亮灰模板交叉分 0.95~1.00，背景随昼夜可差 42 灰度；文字峰值 255/147，
近白占比亮 15.92%、灰 0.00%。细节见 evidence/sanctuary.py。
业务手册见 docs/maintenance/sanctuary.md。
"""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from time import sleep as default_sleep
from typing import Callable, Optional

import numpy as np

from auto_game_unified.core.matcher import InvalidVisualMeasurement, Match, load_template
from auto_game_unified.core.vision_session import NativeAtomReading
from auto_game_unified.games.epic7.shared_text import read_text_backed_atom, read_text_backed_atom_content
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import Runtime
from auto_game_unified.games.epic7.evidence.common import EvidenceState
from auto_game_unified.games.epic7.evidence.sanctuary import (
    REFERENCE_SIZE,
    CareProbe,
    build_sanctuary_evidence,
    claim_row_label,
    claimable_rows,
    probe_care,
    probe_care_content,
)
from auto_game_unified.games.epic7.resume_probe import ResumePoint, observe_page_probe
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.template_paths import is_template_root
from auto_game_unified.games.epic7.unknown_screen import UnknownPage, UnrecognizedScreen


class SanctuaryState(Enum):
    HOME = "home"
    FOREST = "forest"
    CLAIM_POPUP = "claim_popup"
    FINISHED = "finished"


# 日志用画面名（``source_page`` / ``target_pages`` 全部从它派生）。
STATE_LABELS = {
    SanctuaryState.HOME: "圣域主页",
    SanctuaryState.FOREST: "精灵之森",
    SanctuaryState.CLAIM_POPUP: "领取完成弹窗",
    SanctuaryState.FINISHED: "本轮已结束",
}

# evidence 页面键 -> 状态。判定顺序就是这个元组的顺序（**弹窗优先**）。
#
# ⚠️ 弹窗必须排在 forest 之前：它盖在精灵之森页上、只把底页压暗，
# 而实测 ``forest_title`` 在弹窗下仍然 0.9998（≥0.80）⇒ 顺序反了会把弹窗那一帧
# 判成精灵之森页，于是状态机对着一页盖着弹窗的画面去点「领取奖励」。
# 判据本体与实测见 ``evidence/sanctuary.py`` 的模块 docstring。
_PAGE_STATES = (
    ("sanctuary.claim_popup", SanctuaryState.CLAIM_POPUP),
    ("sanctuary.forest", SanctuaryState.FOREST),
    ("sanctuary.home", SanctuaryState.HOME),
)

# 圣域主页在**导航链**上的页面名（= ``Epic7Navigator.observe().name``）。
# 站在这一页说明已经在圣域里了，只差「点精灵之森」一步 —— 从这里接着导航
# 能省掉「回大厅 → 再进圣域」那一趟。
SANCTUARY_HOME_PAGE = "sanctuary_home"

# 开局接力能落脚的页面。
#
# ``claim_popup``（领取完成弹窗）**刻意不接力**，理由不是危险、而是没必要：
# 它的动作只有「点一下『点击关闭』」这一个，而人在那一页上开局时，
# 探针返回 None 走的是老流程（一路返回 → 回大厅 → 重新导航），
# 一路上的 ESC 本来就会先把这个弹窗关掉 —— 效果一样，不必为它单开一个落点。
# （这条与 ``knights_donation`` 对弹窗的取舍同源，但那边是因为弹窗**不可逆**。）
_RESUMABLE_STATES = (
    SanctuaryState.HOME,
    SanctuaryState.FOREST,
)

@dataclass(frozen=True)
class SanctuaryAction(RouteAction):
    """一个动作，**必须声明出处与出口验收**（新路线准入，见模块 docstring 对账表）。

    ``claim-row`` 用 ``target_pages`` 而不是 ``in_page_evidence`` 的理由见模块 docstring；
    字段表在 ``route_action.RouteAction``。
    """
    reason: str = ""


@dataclass(frozen=True)
class SanctuaryTemplates:
    # 圣域主页右侧第一行「精灵之森」：页面判据 + 点击目标（身兼两职）。
    forest_row: np.ndarray
    # 精灵之森页左上标题。
    forest_title: np.ndarray
    # 「领取奖励」四个字（三行共用一张模板，靠区域分别命中）。
    claim_text: np.ndarray
    # 领取完成弹窗底部「点击关闭」。
    popup_close: np.ndarray
    # 第三行右下「照料」按钮上的**手图标 + 照料**（不含红点、不含 ``(1/3)`` 数字）。
    # ⚠️ 它只回答「这颗按钮在不在」；「能不能点」由亮不亮决定 —— 见 ``probe_care``。
    care_text: np.ndarray
    evidence: object = None


def build_sanctuary_templates(template_dir: Path) -> SanctuaryTemplates:
    def load(name: str) -> np.ndarray:
        return load_template(str(template_dir / f"{name}.png"))

    return SanctuaryTemplates(
        forest_row=load("forest_row"),
        forest_title=load("forest_title"),
        claim_text=load("claim_text"),
        popup_close=load("popup_close"),
        care_text=load("care_text"),
        evidence=build_sanctuary_evidence(template_dir),
    )


def state_label(state: SanctuaryState) -> str:
    return STATE_LABELS.get(state, state.value)


class SanctuaryStateMachine:
    """圣域收菜一轮的纯视觉决策。

    **每一帧都从画面重新判页面**（判据是纯锚点组合，不依赖上下文），
    所以状态不会「拨错之后卡到超时」—— 唯一的业务进度是 ``completed_cycles``
    与 ``finish_reason``。
    """

    _REFERENCE_SIZE = REFERENCE_SIZE

    def __init__(
        self,
        templates: SanctuaryTemplates | Path,
        *,
        initial_state: SanctuaryState = SanctuaryState.HOME,
        content_pixels: bool = False,
    ) -> None:
        self.templates = (
            build_sanctuary_templates(templates)
            if is_template_root(templates)
            else templates
        )
        self.state = initial_state
        self._content_pixels = content_pixels
        self.completed_cycles = 0
        # 收工理由（写进运行日志的「结论=」）。
        self.finish_reason = ""
        # 本帧看到的可领行数（只为了日志里说清楚「还剩几行」）。
        self.claimable_count = 0
        # 本帧「照料」按钮的实测（None = 这一帧没量过 / 不在精灵之森页）。
        self.care_probe: Optional[CareProbe] = None
        self._confirmed_page = ""

    # ---- 视觉判据 ----

    def _read_atom(self, screen: np.ndarray, name: str) -> NativeAtomReading:
        read = read_text_backed_atom_content if self._content_pixels else read_text_backed_atom
        return read(screen, self.templates.evidence.atom(name), getattr(self.templates, name))

    def _locate(self, screen: np.ndarray, name: str) -> Optional[Match]:
        return self._read_atom(screen, name).candidate

    def _required(self, screen: np.ndarray, name: str) -> Match:
        """拿不到就失败关闭：**绝不猜坐标**。"""
        match = self._locate(screen, name)
        if match is None:
            raise UnrecognizedScreen(
                f"圣域收菜画面[{state_label(self.state)}]未识别到所需控件：{name}；"
                "已停止，未点击目标控件"
            )
        return match

    def observe_page(self, screen: np.ndarray) -> Optional[SanctuaryState]:
        """按 evidence 页面组合认出当前是哪一页；认不出返回 None。

        判定顺序即 ``_PAGE_STATES``（弹窗在前，理由见那里的注释）。
        """
        profile = self.templates.evidence
        truths = {key: self._read_atom(screen, key).truth for key in profile.page_atom_keys()}
        for page_key, state in _PAGE_STATES:
            if profile.page(page_key).evaluate_strict(truths) is EvidenceState.SAFE:
                return state
        return None

    def _claimable(self, screen: np.ndarray) -> list[Match]:
        return claimable_rows(
            screen,
            self.templates.claim_text,
            reference_size=self._REFERENCE_SIZE,
            content_pixels=self._content_pixels,
        )

    def _care(self, screen: np.ndarray) -> CareProbe:
        if self._content_pixels:
            return probe_care_content(screen, self.templates.care_text)
        return probe_care(
            screen,
            self.templates.care_text,
            reference_size=self._REFERENCE_SIZE,
        )

    # ---- 动作构造 ----

    def _confirm_page(self, page: str) -> None:
        """登记「视觉确认我现在站在哪一页」，供主循环对账转场契约。

        ⚠️ **只在 ``next_action`` 开头、按 ``observe_page`` 的结果写**，
        不在动作构造里写。区别在「本帧没有动作」的分支上（精灵之森已经没得领了
        → 直接收工）：那种分支不会构造动作，靠它来写就会让页面标识**停在上一页**，
        主循环于是认为「上一个转场没成功」、把同一个动作再点一遍。
        """
        self._confirmed_page = page

    def _action(
        self,
        name: str,
        *,
        point: tuple[int, int],
        source_page: str,
        reason: str,
        target_pages: tuple[str, ...] = (),
        in_page_evidence: str = "",
    ) -> SanctuaryAction:
        return SanctuaryAction(
            name=name,
            point=point,
            content_pixels=self._content_pixels,
            source_page=source_page,
            target_pages=target_pages,
            in_page_evidence=in_page_evidence,
            reason=reason,
        )

    # ---- 各页决策 ----

    def _at_home(self, screen: np.ndarray):
        row = self._required(screen, "forest_row")
        return self._action(
            "open-forest",
            point=row.center,
            source_page=state_label(SanctuaryState.HOME),
            target_pages=(state_label(SanctuaryState.FOREST),),
            reason=f"圣域主页右侧第一行「精灵之森」（@{row.center}）",
        )

    def _at_forest(self, screen: np.ndarray):
        try:
            rows = self._claimable(screen)
            care = self._care(screen)
        except InvalidVisualMeasurement as error:
            raise UnrecognizedScreen(f"圣域领取或照料判据未知，停止并留证：{error}") from error
        self.claimable_count = len(rows)
        self.care_probe = care
        if rows:
            # ⚠️ 从上到下取第一行（``claimable_rows`` 已按 y 排序）：凭分数挑会在
            # 两行之间来回跳 —— 实测两行的分数只差 0.001~0.01 且帧间会互相反超。
            target = rows[0]
            others = "、".join(claim_row_label(m.center[1], content_pixels=self._content_pixels) for m in rows[1:]) or "无"
            return self._action(
                "claim-row",
                point=target.center,
                source_page=state_label(SanctuaryState.FOREST),
                target_pages=(state_label(SanctuaryState.CLAIM_POPUP),),
                reason=(
                    f"可领 {len(rows)} 行，先点最上面那行（{claim_row_label(target.center[1], content_pixels=self._content_pixels)}"
                    f"@{target.center} 得分 {target.score:.4f}）；其余待领={others}"
                ),
            )
        # **领取优先、照料在后**：领取是这条路线的正业（「收菜」），照料只是顺手加速。
        # 两者的前提本来也几乎不重叠 —— 第三行能领时它已经长好了，没什么可照料的。
        if care.ready:
            # ⚠️ 点击点在**模板命中框的中心**（实测 1686, 892），不是按钮命中框中心
            # （1727, 892）—— 后者是整颗药丸（含数字），我们只截了左半段。
            return self._action(
                "care",
                point=care.match.center,
                source_page=state_label(SanctuaryState.FOREST),
                in_page_evidence="照料按钮由亮（白字）转灰（冷却中），本页不变",
                reason=(
                    f"照料按钮亮着（近白占比 {care.white_ratio:.2%} ≥ "
                    f"{care.white_min:.2%}）@{care.match.center}，点它加速第三行生长"
                ),
            )
        self._finish(self._forest_done_reason(care))
        return None

    @staticmethod
    def _forest_done_reason(care: CareProbe) -> str:
        """收工理由要把「照料为什么没点」说清楚，否则日志区分不出两种收工。"""
        tail = (
            f"照料按钮在冷却中（近白占比 {care.white_ratio:.2%} < {care.white_min:.2%}）"
            if care.present
            else "画面里也没找到照料按钮"
        )
        return f"精灵之森当前未识别到「领取奖励」，{tail}"

    def _at_claim_popup(self, screen: np.ndarray):
        close = self._required(screen, "popup_close")
        return self._action(
            "dismiss-claim",
            point=close.center,
            source_page=state_label(SanctuaryState.CLAIM_POPUP),
            target_pages=(state_label(SanctuaryState.FOREST),),
            reason=(
                f"领取完成弹窗底部的「点击关闭」@{close.center}"
                "（弹窗标题与物品图标每次都不一样，只有这四个字与 ▼ 是固定的）"
            ),
        )

    def _finish(self, reason: str) -> None:
        """一轮走完：轮次 +1，主循环据此在 ``max_cycles`` 满足时收工。"""
        self.state = SanctuaryState.FINISHED
        self.completed_cycles += 1
        self.finish_reason = reason

    # ---- 主循环接口 ----

    def next_action(self, screen: np.ndarray) -> Optional[SanctuaryAction]:
        page = self.observe_page(screen)
        if page is None:
            # 认不出就不点：把「已确认页面」作废，免得主循环拿过期页面去对账转场契约。
            self._confirmed_page = ""
            raise UnknownPage(
                f"圣域收菜画面[{state_label(self.state)}]未识别"
            )
        self.state = page
        self._confirm_page(state_label(page))
        handler = {
            SanctuaryState.HOME: self._at_home,
            SanctuaryState.FOREST: self._at_forest,
            SanctuaryState.CLAIM_POPUP: self._at_claim_popup,
        }[page]
        return handler(screen)

    def preview(self, screen: np.ndarray):
        """稳定确认用的「试算」入口：算完把业务进度**原样还回去**。

        ``next_action`` 会推进 ``completed_cycles`` / ``finish_reason``，
        主循环每帧都会先调 preview 做两帧稳定确认，不还原就会把「一次点击」
        记成两次、甚至把「收工」提前一帧宣布。
        """
        snapshot = (
            self.state,
            self.completed_cycles,
            self.finish_reason,
            self.claimable_count,
            self.care_probe,
            self._confirmed_page,
        )
        try:
            action = self.next_action(screen)
            return action, (self.state, self.completed_cycles)
        finally:
            (
                self.state,
                self.completed_cycles,
                self.finish_reason,
                self.claimable_count,
                self.care_probe,
                self._confirmed_page,
            ) = snapshot


class SanctuaryRunner(ModeRunnerBase):
    """圣域一次性 Runner，动作须通过来源与出口契约。

    领取耗尽沿用基类一次原地换策；若仍是同一动作则失败留证，
    不以优雅收尾冒充领取完成。
    """

    _MODE_LABEL = "圣域收菜"
    _REQUIRE_TRANSITION_CONTRACT = True
    _TIMEOUT_SECONDS = {
        SanctuaryState.HOME: 45,
        SanctuaryState.FOREST: 60,
        SanctuaryState.CLAIM_POPUP: 45,
        SanctuaryState.FINISHED: 45,
    }
    # 这条路线不打架，没有「已承诺战斗」环节。
    _BATTLE_ENTRY_ACTION = None
    _SETTLED_BATTLE_STATE = None
    # 动作重试窗口：默认 45 秒是给「换页」定的，而这三个动作点完**立刻**能看出
    # 生效没有（弹窗弹出来 / 弹窗关掉 / 照料按钮转灰）。用 45 秒纯属白等 —— 正是 world_boss
    # 记过的「领奖干等 40 多秒」那一类。8 秒 = 实机一次点击到弹窗出现（约 1 秒）的 8 倍余量。
    #
    # ⚠️ ``care`` 也放进来：它**不换页**，所以「生效没有」只能靠按钮转灰来判断；
    # 8 秒足够看出转灰。若按钮一直是亮的（没生效 / 还能再照料），主循环会按 8 秒
    # 一次、最多 4 次地重试，然后响亮地失败 —— 上限由主循环给，这里不额外加闩。
    _SHORT_RETRY_ACTIONS = frozenset({"claim-row", "dismiss-claim", "care"})
    _SHORT_RETRY_SECONDS = 8.0

    def route_note(self) -> str:
        """只汇总已看到领取弹窗的来源；不读取或推断奖励内容。"""
        if self.runtime.dry_run:
            return ""
        if self._claimed_sources:
            sources = "、".join(dict.fromkeys(self._claimed_sources))
            return f"已确认领取：{sources}；奖励种类和数量未读取"
        if self.machine.completed_cycles >= 1:
            return "未确认领取结果；巡检结束时未识别到可领取产出"
        return ""

    def __init__(
        self,
        machine: SanctuaryStateMachine,
        runtime: Runtime,
        *,
        sleep: Callable[[float], None] = default_sleep,
        poll_seconds: float = 1.0,
        recovery_gate: RecoveryGate | None = None,
    ) -> None:
        super().__init__(
            machine,
            runtime,
            sleep=sleep,
            poll_seconds=poll_seconds,
            recovery_gate=recovery_gate,
        )
        self._claimed_sources: list[str] = []

    def _transition_success_detail(
        self, previous_action: SanctuaryAction, current_action: SanctuaryAction | None
    ) -> str:
        # 公共执行器只在点击已通过目标页验收后调用；不按尝试点击记账。
        if not self.runtime.dry_run and previous_action.name == "claim-row":
            source = claim_row_label(previous_action.point[1], content_pixels=previous_action.content_pixels).partition("·")[2]
            self._claimed_sources.append(source)
        return super()._transition_success_detail(previous_action, current_action)

    def _state_label(self, state: SanctuaryState) -> str:
        return state_label(state)

    def _action_retry_seconds(self, action_name: str) -> float:
        if action_name in self._SHORT_RETRY_ACTIONS:
            return self._SHORT_RETRY_SECONDS
        return super()._action_retry_seconds(action_name)

    def _log_cycle_completed(self) -> None:
        reason = getattr(self.machine, "finish_reason", "")
        self.runtime.log(
            f"模式={self._MODE_LABEL} 状态=完成一遍 "
            f"cycles={self.machine.completed_cycles} 结论={reason or '已走完出口'}"
        )

    def _decision_hint(self, action_name: str, state: SanctuaryState) -> str:
        if action_name == "claim-row":
            return f"本帧还有 {getattr(self.machine, 'claimable_count', 0)} 行可领"
        if action_name == "care":
            care = getattr(self.machine, "care_probe", None)
            if care is not None:
                return f"照料按钮亮着（近白占比 {care.white_ratio:.2%}）"
        return ""


# ---- 开局接力 ----
# 契约与三道卡点见 docs/TRANSITION_CONTRACTS.md「接力契约」那一节。



def detect_resume_point(
    machine: "SanctuaryStateMachine",
    screen: np.ndarray,
) -> Optional[ResumePoint]:
    """从已识别的圣域页面接力；使用运行期同源页面判据。

    状态每帧重新决策，不预置状态；圣域主页可提供导航接力点。
    大厅返回 None（forest_row 反例 0.2411），交公共导航处理。
    """
    return observe_page_probe(
        machine,
        screen,
        resumable=_RESUMABLE_STATES,
        entry_page=SanctuaryState.HOME,
        entry=SANCTUARY_HOME_PAGE,
        label=state_label,
    )
