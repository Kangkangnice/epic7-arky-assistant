"""铁匠之路路线：人工停在活动主页后启动，结束留在活动内。

主循环按业务手册六问顺序逐帧现判，每次只做一件，做完回主页重新判断：

1. 运行时间到了 → 结束
2. 右上任务卡可领 → 领取
3. 保管箱已满 → 打开保管箱、一键出售
4. 技能首卡有橙色向上箭头 → 升级一次
5. 挑战条下 4 个菱形全绿 → 挑战等级上限
6. 狂热 100% → 开启狂热
7. 都不成立 → 等待自动锻造

页面识别走 ``evidence/blacksmith.py``；状态类判据（任务卡、满箱、狂热、箭头、
菱形）按区域取色，不做模板——它们会随状态变化，进模板会把状态焊进页面判据。

挑战为自动战斗：点「挑战」后没有任何按钮需要再点，状态机把挑战界面当等待态，
等它变成成功弹窗或回主页。

⚠️ 取色前必须确认通道顺序：``core.image_io.imread`` 返回 BGR，运行期
``window.capture`` 给的是 RGB。本模块统一按 **RGB** 处理（与运行期一致）。

现行业务手册见 docs/maintenance/blacksmith.md。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Optional

import numpy as np

from auto_game_unified.core.matcher import find_template, load_template
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import Runtime, StaminaExhausted
from auto_game_unified.core.visual_evidence import EvidenceState
from auto_game_unified.games.epic7.evidence.blacksmith import build_blacksmith_evidence
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen

MODE_LABEL = "铁匠之路"


class BlacksmithTimeUp(StaminaExhausted):
    """运行时长到点：不再发起新动作，按「干完了」正常收尾。

    与支线故事的 ``SideStoryCleared``、月塔的 ``FloorsConquered`` 同族
    （继承 ``StaminaExhausted``，退出码 2）：对用户不是失败，是这一轮按时收工。

    ⚠️ ``stop_label`` 必须自己给，继承来的是「生命之叶耗尽」，用户会以为要去补体力。
    """

    stop_label = "运行时长已到"

# ── 页面 ──────────────────────────────────────────────────────────────────────

_PAGE_HOME = "活动主页"
_PAGE_STORAGE = "活动保管箱"
_PAGE_SKILL = "技能升级面板"
_PAGE_CHALLENGE_PANEL = "升级挑战面板"
_PAGE_BATTLE = "挑战进行中"
_PAGE_WIN = "升级挑战成功"
_PAGE_UPGRADE = "铁匠铺升级弹窗"


class BlacksmithState(Enum):
    HOME = "home"
    STORAGE = "storage"
    SKILL_PANEL = "skill_panel"
    CHALLENGE_PANEL = "challenge_panel"
    BATTLE = "battle"
    CHALLENGE_WIN = "challenge_win"
    SMITH_UPGRADE = "smith_upgrade"


# 证据清单里的页面键 → 本路线的状态与可读页面名。
_PAGE_TABLE = {
    "blacksmith.home": (BlacksmithState.HOME, _PAGE_HOME),
    "blacksmith.storage": (BlacksmithState.STORAGE, _PAGE_STORAGE),
    "blacksmith.skill_panel": (BlacksmithState.SKILL_PANEL, _PAGE_SKILL),
    "blacksmith.challenge_panel": (BlacksmithState.CHALLENGE_PANEL, _PAGE_CHALLENGE_PANEL),
    "blacksmith.battle": (BlacksmithState.BATTLE, _PAGE_BATTLE),
    "blacksmith.challenge_win": (BlacksmithState.CHALLENGE_WIN, _PAGE_WIN),
    "blacksmith.smith_upgrade": (BlacksmithState.SMITH_UPGRADE, _PAGE_UPGRADE),
}

# ── 状态判据（区域取色，全部为 1982×1132 画布坐标）────────────────────────────
# 基线见 docs/wip/137-blacksmith.md「状态判据颜色基线」，由 21 张实机帧实测。

_TASK_CARD_REGION = (1450, 120, 530, 220)
_TASK_CARD_GOLD = 4200  # 可领 5349 / 普通 2959，余量偏小，实机复核时优先复测

_FULL_TAG_REGION = (1385, 865, 90, 90)
_FULL_TAG_WHITE = 200  # 有满标签 415 / 无 0

_FEVER_REGION = (1490, 850, 160, 210)
_FEVER_ORANGE = 1500  # 满 4306 / 空 437

_SKILL_ARROW_REGION = (270, 900, 90, 80)
_SKILL_ARROW_MARK = 100  # 有箭头 422、434 / 无 0（金色＋橙色像素）

# 挑战条下方 4 个条件菱形：位置固定，绿=条件满足。
_DIAMOND_ROW = (897, 250, 127, 70)
_DIAMONDS_REQUIRED = 4

# ── 点击点（统一画布坐标）────────────────────────────────────────────────────
# 已裁模板的用模板命中中心；未裁的用实测常量，实机验收时逐条复核。

_REWARD_POINT = (1715, 230)      # 右上任务卡
_STORAGE_POINT = (1300, 905)     # 右侧保管箱数量区
_SKILL_ENTRY_POINT = (95, 735)   # 左侧「升级」入口
_FEVER_POINT = (1570, 955)       # 右下狂热火焰
_PANEL_CHALLENGE_POINT = (990, 900)  # 升级挑战面板底部「挑战」
_CONFIRM_POINT = (990, 900)      # 成功弹窗「确认」
_CLOSE_POINT = (990, 1080)       # 「轻触后关闭」

# ── 颜色判定 ──────────────────────────────────────────────────────────────────


def _channel_counts(image: np.ndarray) -> tuple[int, int, int]:
    """按 RGB 取通道，返回（金色、橙色、白色）像素数。

    ⚠️ 传入的 ``image`` 必须是 RGB（运行期 ``window.capture`` 的格式）。
    """

    r = image[:, :, 0].astype(int)
    g = image[:, :, 1].astype(int)
    b = image[:, :, 2].astype(int)
    gold = int(((r > 180) & (g > 140) & (b < 120)).sum())
    orange = int(((r > 170) & (g > 80) & (g < 190) & (b < 90)).sum())
    white = int(((r > 200) & (g > 200) & (b > 200)).sum())
    return gold, orange, white


def _crop(image: np.ndarray, region: tuple[int, int, int, int]) -> np.ndarray:
    x, y, width, height = region
    return image[y : y + height, x : x + width]


def _reward_ready(screen: np.ndarray) -> bool:
    gold, _, _ = _channel_counts(_crop(screen, _TASK_CARD_REGION))
    return gold > _TASK_CARD_GOLD


def _storage_full(screen: np.ndarray) -> bool:
    _, _, white = _channel_counts(_crop(screen, _FULL_TAG_REGION))
    return white > _FULL_TAG_WHITE


def _fever_full(screen: np.ndarray) -> bool:
    _, orange, _ = _channel_counts(_crop(screen, _FEVER_REGION))
    return orange > _FEVER_ORANGE


def _skill_arrow(screen: np.ndarray) -> bool:
    gold, orange, _ = _channel_counts(_crop(screen, _SKILL_ARROW_REGION))
    return gold + orange > _SKILL_ARROW_MARK


def _challenge_ready(screen: np.ndarray) -> bool:
    """挑战条下方 4 个菱形是否全绿。"""

    r = screen[:, :, 0].astype(int)
    g = screen[:, :, 1].astype(int)
    b = screen[:, :, 2].astype(int)
    x, y, width, height = _DIAMOND_ROW
    band = (g > 110) & (g - r > 40) & (g - b > 40)
    counts = band[y : y + height, x : x + width].sum(axis=0)
    segments = 0
    previous = False
    for value in counts:
        active = value >= 3
        if active and not previous:
            segments += 1
        previous = active
    return segments >= _DIAMONDS_REQUIRED


# ── 模板 ──────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class BlacksmithTemplates:
    home_title: np.ndarray
    challenge_bar: np.ndarray
    skill_panel_title: np.ndarray
    challenge_panel_reward: np.ndarray
    challenge_win_title: np.ndarray
    smith_upgrade_title: np.ndarray
    storage_sell_all: np.ndarray
    battle_retry_button: np.ndarray


def build_blacksmith_templates(template_dir: Path) -> BlacksmithTemplates:
    return BlacksmithTemplates(
        home_title=load_template(str(template_dir / "home_title.png")),
        challenge_bar=load_template(str(template_dir / "challenge_bar.png")),
        skill_panel_title=load_template(str(template_dir / "skill_panel_title.png")),
        challenge_panel_reward=load_template(str(template_dir / "challenge_panel_reward.png")),
        challenge_win_title=load_template(str(template_dir / "challenge_win_title.png")),
        smith_upgrade_title=load_template(str(template_dir / "smith_upgrade_title.png")),
        storage_sell_all=load_template(str(template_dir / "storage_sell_all.png")),
        battle_retry_button=load_template(str(template_dir / "battle_retry_button.png")),
    )


# ── 状态机 ────────────────────────────────────────────────────────────────────


class BlacksmithStateMachine:
    """铁匠之路的纯视觉决策：判页 → 按手册顺序选一件动作。"""

    def __init__(
        self,
        templates: BlacksmithTemplates,
        initial_state: BlacksmithState,
        *,
        now=None,
        duration_seconds: Optional[float] = None,
    ) -> None:
        self.templates = templates
        self.state = initial_state
        self.completed_cycles = 0
        self._evidence = build_blacksmith_evidence(Path("."))
        self._page: Optional[str] = None
        # 主循环按 ``_confirmed_page`` 与动作的 ``target_pages`` 对账；口径必须是
        # 业务页名（``活动保管箱`` 这类），不是证据键。留空会让每个换页动作都
        # 判「转场没完成」被丢弃，表现为只点第一下就超时。
        self._confirmed_page = ""
        # 首次启动只允许主页与挑战中：其余页面一点就是不可逆动作。
        self._started = False
        # 运行时长：首次确认活动主页后才起算（断线不重置），到点只收尾不开新动作。
        self._now = now
        self._duration_seconds = duration_seconds
        self._deadline: Optional[float] = None

    # 页面识别 ────────────────────────────────────────────────────────────────

    def _locate(self, screen: np.ndarray, key: str):
        template = getattr(self.templates, key)
        atom = self._evidence.atom(key)
        return find_template(
            screen,
            template,
            atom.threshold,
            region=atom.region,
            reference_size=atom.reference_size,
            mode=atom.match_mode,
        )

    def _detect_page(self, screen: np.ndarray) -> Optional[str]:
        flags: dict[str, bool] = {}
        for key in self._evidence.atoms:
            match = self._locate(screen, key)
            flags[key] = match is not None
        for page in self._evidence.pages:
            if page.evaluate(flags) is EvidenceState.SAFE:
                return page.key
        return None

    # 决策 ────────────────────────────────────────────────────────────────────

    def next_action(self, screen: np.ndarray) -> Optional[RouteAction]:
        page = self._detect_page(screen)
        self._page = page
        if page is None:
            raise UnrecognizedScreen("铁匠之路画面未识别")

        state, label = _PAGE_TABLE[page]
        # 首次启动闸门：只有主页和挑战中可以直接接手。保管箱、技能面板、
        # 挑战确认页一点就产生不可逆动作（卖装备 / 花银币 / 开战），
        # 起点摆错时必须在发动作之前停下。
        if not self._started:
            if state not in (BlacksmithState.HOME, BlacksmithState.BATTLE):
                raise RuntimeError(
                    f"铁匠之路只能从活动主页启动，当前停在「{label}」；"
                    "请回到活动主页后重新开始"
                )
            self._started = True
            # 计时从「首次确认活动主页」起算；断线重连不重置，因为这里只记一次。
            if self._duration_seconds and self._now is not None:
                self._deadline = self._now() + float(self._duration_seconds)

        if self._deadline is not None and self._now is not None:
            if self._now() >= self._deadline:
                raise BlacksmithTimeUp(
                    f"运行时长已到：{self._duration_seconds:.0f} 秒，不再发起新动作"
                )

        self.state = state
        # 与动作的 target_pages 同口径，供主循环核对转场是否真的到达。
        self._confirmed_page = label
        return self._action_for(state, label, screen)

    def _action_for(
        self, state: BlacksmithState, label: str, screen: np.ndarray
    ) -> Optional[RouteAction]:
        if state is BlacksmithState.HOME:
            return self._home_action(screen)

        if state is BlacksmithState.STORAGE:
            return self._action(
                "sell_all",
                self._center(screen, "storage_sell_all", _STORAGE_POINT),
                source_page=label,
                target_pages=(_PAGE_HOME,),
                reason="活动保管箱底部「一键出售」已识别",
            )

        if state is BlacksmithState.SKILL_PANEL:
            if _skill_arrow(screen):
                return self._action(
                    "upgrade_skill",
                    _SKILL_UPGRADE_POINT,
                    source_page=label,
                    in_page_evidence="首卡橙色向上箭头在点后消失或卡片前移",
                    reason="首张技能卡带橙色向上箭头",
                )
            return self._action(
                "close_skill_panel",
                _CLOSE_POINT,
                source_page=label,
                target_pages=(_PAGE_HOME,),
                reason="首张卡已无可升级箭头，退出面板",
            )

        if state is BlacksmithState.CHALLENGE_PANEL:
            return self._action(
                "start_challenge",
                _PANEL_CHALLENGE_POINT,
                source_page=label,
                target_pages=(_PAGE_BATTLE, _PAGE_WIN),
                reason="升级挑战面板条件齐备，点「挑战」开战",
            )

        if state is BlacksmithState.CHALLENGE_WIN:
            return self._action(
                "confirm_challenge_win",
                _CONFIRM_POINT,
                source_page=label,
                target_pages=(_PAGE_UPGRADE, _PAGE_HOME),
                reason="「升级挑战成功」弹窗，点确认领奖",
            )

        if state is BlacksmithState.SMITH_UPGRADE:
            return self._action(
                "close_smith_upgrade",
                _CLOSE_POINT,
                source_page=label,
                target_pages=(_PAGE_HOME,),
                reason="铁匠铺升级弹窗只需关闭",
            )

        # 挑战进行中：自动打，不点任何按钮，等它自己出结果。
        return None

    def _home_action(self, screen: np.ndarray) -> Optional[RouteAction]:
        """主页按手册六问顺序选一件，顺序不可调换。"""

        if _reward_ready(screen):
            return self._action(
                "claim_reward",
                _REWARD_POINT,
                source_page=_PAGE_HOME,
                in_page_evidence="任务卡金色描边与进度推进",
                reason="右上任务卡金色描边亮起",
            )
        if _storage_full(screen):
            return self._action(
                "open_storage",
                _STORAGE_POINT,
                source_page=_PAGE_HOME,
                target_pages=(_PAGE_STORAGE,),
                reason="保管箱已满",
            )
        if _skill_arrow(screen):
            return self._action(
                "open_skill_panel",
                _SKILL_ENTRY_POINT,
                source_page=_PAGE_HOME,
                target_pages=(_PAGE_SKILL,),
                reason="左侧「升级」入口亮起橙色箭头",
            )
        if _challenge_ready(screen):
            return self._action(
                "open_challenge",
                self._center(screen, "challenge_bar", _CHALLENGE_POINT),
                source_page=_PAGE_HOME,
                target_pages=(_PAGE_CHALLENGE_PANEL,),
                reason="挑战条下方 4 个菱形全绿",
            )
        if _fever_full(screen):
            return self._action(
                "activate_fever",
                _FEVER_POINT,
                source_page=_PAGE_HOME,
                in_page_evidence="狂热百分比明确下降",
                reason="狂热 100%，点击开启",
            )
        return None

    # 工具 ────────────────────────────────────────────────────────────────────

    def _center(self, screen: np.ndarray, key: str, fallback: tuple[int, int]) -> tuple[int, int]:
        match = self._locate(screen, key)
        return match.center if match is not None else fallback

    def _action(
        self,
        name: str,
        point: tuple[int, int],
        *,
        source_page: str,
        reason: str,
        target_pages: tuple[str, ...] = (),
        in_page_evidence: str = "",
    ) -> RouteAction:
        return RouteAction(
            name=name,
            point=point,
            source_page=source_page,
            target_pages=target_pages,
            in_page_evidence=in_page_evidence,
            reason=reason,
        )

    def preview(self, screen: np.ndarray):
        """观察一帧但不留痕，返回 ``(动作, (状态, 已完成轮数))``。

        ⚠️ 返回结构不是随便定的：主循环在「没有动作」时用
        ``outcome[0].value`` 与 ``outcome[1]`` 组成稳定签名。返回 ``None`` 会在
        ``runner_base._stable_action_signature`` 里直接 TypeError，表现为战斗中
        一进等待就崩。另外预览**不能提前提交状态**，否则第一帧就把页面推进了。
        """

        snapshot = (self.state, self._confirmed_page, self._started, self._page)
        try:
            action = self.next_action(screen)
            return action, (self.state, self.completed_cycles)
        finally:
            self.state, self._confirmed_page, self._started, self._page = snapshot

    def state_label(self, state: BlacksmithState) -> str:
        for key, value in _PAGE_TABLE.values():
            if key is state:
                return value
        return state.value


# 技能面板首卡升级按钮的位置：橙色箭头所在区域中心。
_SKILL_UPGRADE_POINT = (315, 940)
# 挑战条中心（模板未命中时的兜底）。
_CHALLENGE_POINT = (970, 241)


# ── Runner ────────────────────────────────────────────────────────────────────


class BlacksmithRunner(ModeRunnerBase):
    """同构主循环：主页决策 → 动作 → 回主页，差异只在状态机与超时表。"""

    _MODE_LABEL = MODE_LABEL
    _REQUIRE_TRANSITION_CONTRACT = True
    _TIMEOUT_SECONDS = {
        BlacksmithState.HOME: 180,
        BlacksmithState.STORAGE: 45,
        BlacksmithState.SKILL_PANEL: 45,
        BlacksmithState.CHALLENGE_PANEL: 45,
        BlacksmithState.BATTLE: 300,
        BlacksmithState.CHALLENGE_WIN: 45,
        BlacksmithState.SMITH_UPGRADE: 45,
    }

    def __init__(
        self,
        machine: BlacksmithStateMachine,
        runtime: Runtime,
        *,
        sleep=None,
        poll_seconds: float = 1.0,
        recovery_gate: RecoveryGate | None = None,
        duration_seconds: float | None = None,
    ) -> None:
        # 时长与时钟交给状态机：到点判断发生在决策之前，才能做到「不再发起新动作」。
        machine._now = runtime.now
        machine._duration_seconds = duration_seconds
        kwargs = {
            "poll_seconds": poll_seconds,
            "recovery_gate": recovery_gate,
        }
        if sleep is not None:
            kwargs["sleep"] = sleep
        super().__init__(machine, runtime, **kwargs)
        if duration_seconds:
            hours = duration_seconds / 3600.0
            self.runtime.log(
                f"模式={self._MODE_LABEL} 启动 运行时长={hours:.2f}小时"
                f"（{duration_seconds:.0f}秒） 起点=首次确认活动主页"
            )

    def _state_label(self, state: BlacksmithState) -> str:
        return self.machine.state_label(state)


def build_blacksmith_machine(
    template_dir: Path,
    state: str = BlacksmithState.HOME.value,
) -> BlacksmithStateMachine:
    return BlacksmithStateMachine(
        build_blacksmith_templates(template_dir),
        initial_state=BlacksmithState(state),
    )


DEFAULT_STATE = BlacksmithState.HOME.value
