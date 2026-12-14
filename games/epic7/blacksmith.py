"""铁匠之路路线：人工停在活动主页后启动，结束留在活动内。

主循环按业务手册六问顺序逐帧现判，每次只做一件，做完回主页重新判断：

1. 运行时间到了 → 结束
2. 右上任务卡可领 → 领取
3. 保管箱达到 40 件或已满 → 打开保管箱、一键出售
4. 主页升级入口和面板首卡有橙色向上箭头 → 升级一次
5. 挑战条下 4 个菱形全绿 → 挑战等级上限
6. 狂热 100% → 开启狂热
7. 都不成立 → 等待自动锻造

页面识别走 ``evidence/blacksmith.py``；状态类判据（任务卡、满箱、狂热、箭头、
菱形）按区域取色或读取数字——它们会随状态变化，进模板会把状态焊进页面判据。

挑战为自动战斗：点「挑战」后没有任何按钮需要再点，状态机把挑战界面当等待态，
等它变成成功弹窗或回主页。

⚠️ 取色前必须确认通道顺序：``core.image_io.imread`` 返回 BGR，运行期
``window.capture`` 给的是 RGB。本模块统一按 **RGB** 处理（与运行期一致）。

现行业务手册见 docs/maintenance/blacksmith.md。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from functools import lru_cache
import re
from pathlib import Path
from typing import Optional

import numpy as np

from auto_game_unified.core.matcher import Match, load_template
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import Runtime, StaminaExhausted
from auto_game_unified.core.supervisor import DEFAULT_ACTION_RETRY_SECONDS
from auto_game_unified.core.vision_ocr import get_ocr_engine, run_ocr
from auto_game_unified.core.vision_session import NativeAtomReading, read_profile_atom
from auto_game_unified.core.visual_evidence import EvidenceProfile, EvidenceState
from auto_game_unified.games.epic7.evidence.blacksmith import build_blacksmith_evidence
from auto_game_unified.games.epic7.route_action import RouteAction
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.unknown_screen import UnrecognizedScreen

MODE_LABEL = "铁匠之路"


class BlacksmithTimeUp(StaminaExhausted):
    """已到用户指定的截止时间，按自然结束上报。"""

    natural_end = True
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
    CHALLENGE_FAILED = "challenge_failed"
    CHALLENGE_WIN = "challenge_win"
    SMITH_UPGRADE = "smith_upgrade"


# 证据清单里的页面键 → 本路线的状态与可读页面名。
_PAGE_TABLE = {
    "blacksmith.home": (BlacksmithState.HOME, _PAGE_HOME),
    "blacksmith.storage": (BlacksmithState.STORAGE, _PAGE_STORAGE),
    "blacksmith.skill_panel": (BlacksmithState.SKILL_PANEL, _PAGE_SKILL),
    "blacksmith.challenge_panel": (BlacksmithState.CHALLENGE_PANEL, _PAGE_CHALLENGE_PANEL),
    "blacksmith.battle": (BlacksmithState.BATTLE, _PAGE_BATTLE),
    "blacksmith.challenge_failed": (BlacksmithState.CHALLENGE_FAILED, "升级挑战失败"),
    "blacksmith.challenge_win": (BlacksmithState.CHALLENGE_WIN, _PAGE_WIN),
    "blacksmith.smith_upgrade": (BlacksmithState.SMITH_UPGRADE, _PAGE_UPGRADE),
}

# ── 状态判据（区域取色，全部为 1982×1132 画布坐标）────────────────────────────
# 基线见 docs/wip/2026-12-13-blacksmith.md「状态判据颜色基线」，由 21 张实机帧实测。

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
_STORAGE_POINT = (1350, 995)     # 右侧保管箱数量区
_SKILL_ENTRY_POINT = (95, 735)   # 左侧「升级」入口
_FEVER_POINT = (1548, 1020)      # 狂热圆钮中心，避开上沿火焰动画
_PANEL_CHALLENGE_POINT = (960, 1000)  # 升级挑战面板底部「挑战」
_CONFIRM_POINT = (960, 827)      # 成功弹窗「确认」
_SKILL_BACK_POINT = (56, 100)  # 升级面板左上角返回箭头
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


def _fraction(text: str) -> tuple[int, int] | None:
    if not re.fullmatch(r"[0-9]{1,5}/[0-9]{1,5}", text):
        return None
    count, limit = map(int, text.split("/"))
    return (count, limit) if 0 <= count <= limit and limit else None


def _sale_due(text: str) -> bool:
    pair = _fraction(text)
    return pair is not None and pair[0] >= min(40, pair[1])


@lru_cache(maxsize=8)
def _read_number_text(pixels: bytes, width: int, minimum: float = 0.70) -> str:
    """仅缓存相同的数字小图，拒绝拆行和低置信读数。"""
    engine = get_ocr_engine(single_threaded=True)
    if engine is None:
        raise RuntimeError("铁匠之路数字识别不可用")
    rgb = np.frombuffer(pixels, dtype=np.uint8).reshape(-1, width, 3)
    rows, _ = run_ocr(engine, rgb[:, :, ::-1].copy(), use_det=False, use_cls=False)
    if not rows or len(rows) != 1 or float(rows[0][-1]) < minimum:
        return ""
    return rows[0][-2].strip()


def _read_fraction(pixels: bytes, width: int) -> str:
    text = _read_number_text(pixels, width)
    return text if _fraction(text) else ""


def _storage_count(screen: np.ndarray) -> str:
    return _read_fraction(screen[968:1017, 1280:1455].tobytes(), 175)


def _reward_ready(screen: np.ndarray, *, verifying: bool = False) -> bool:
    # 只读右上角任务进度，避免文字颜色和发光动画挡住已完成的任务。
    crop = screen[274:317, 1598:1748]
    text = _read_fraction(crop.tobytes(), 150)
    # 任务 68 的短读数实测 0.686～0.698。仅允许完整的 1/1，仍须公共双帧确认。
    if not text:
        if _read_number_text(crop.tobytes(), 150, 0.68) == "1/1":
            return True
        if verifying:
            raise UnrecognizedScreen("领奖后原任务进度不清，等待复核")
        return False
    pair = _fraction(text)
    return pair is not None and pair[0] == pair[1]


def _retry_point(screen: np.ndarray) -> tuple[int, int] | None:
    """只在挑战后的未知结果页找失败标题和结算区按钮，不碰战斗左下角。"""
    engine = get_ocr_engine(single_threaded=True)
    if engine is None:
        return None
    rows, _ = run_ocr(engine, screen[260:980, 550:1370, ::-1].copy(), use_cls=False)
    title = False
    point = None
    for box, text, score in rows or ():
        if float(score) < 0.9:
            continue
        x, y = np.mean(box, axis=0).astype(int)
        if text.strip() in ("升级挑战失败", "挑战失败") and y < 240:
            title = True
        if text.strip() == "重新挑战" and y > 420:
            point = (int(x + 550), int(y + 260))
    return point if title else None


def _storage_full(screen: np.ndarray) -> bool:
    _, _, white = _channel_counts(_crop(screen, _FULL_TAG_REGION))
    return white > _FULL_TAG_WHITE


def _fever_full(screen: np.ndarray, *, verifying: bool = False) -> bool:
    _, orange, _ = _channel_counts(_crop(screen, _FEVER_REGION))
    if orange <= _FEVER_ORANGE:
        return False
    text = _read_number_text(screen[1026:1068, 1496:1607].tobytes(), 111)
    if verifying and not re.fullmatch(r"(?:100|[0-9]{1,2})%", text):
        raise UnrecognizedScreen("狂热火焰仍亮，百分比不清，保留重试次数")
    return text == "100%"


def _skill_arrow(screen: np.ndarray) -> bool:
    gold, orange, _ = _channel_counts(_crop(screen, _SKILL_ARROW_REGION))
    return gold + orange > _SKILL_ARROW_MARK


def _challenge_ready(screen: np.ndarray) -> bool:
    """挑战条下方 4 个菱形是否全绿。"""

    r, g, b = _crop(screen, _DIAMOND_ROW).astype(np.int16).transpose(2, 0, 1)
    band = (g > 110) & (g - r > 40) & (g - b > 40)
    counts = band.sum(axis=0)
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
    evidence: EvidenceProfile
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
        evidence=build_blacksmith_evidence(template_dir),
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
    """判页，核对前一次操作的结果，再按优先级选择一项动作。"""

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
        self._evidence = templates.evidence
        self._page: Optional[str] = None
        # 主循环按 ``_confirmed_page`` 与动作的 ``target_pages`` 对账；口径必须是
        # 业务页名（``活动保管箱`` 这类），不是证据键。留空会让每个换页动作都
        # 判「转场没完成」被丢弃，表现为只点第一下就超时。
        self._confirmed_page = ""
        self.pending = ""
        self.before: np.ndarray | None = None
        self._retry: tuple[int, int] | None = None
        self._last_view: np.ndarray | None = None
        self._started = False
        # 运行时长：首次确认活动主页后才起算（断线不重置），到点只收尾不开新动作。
        self._now = now
        self._duration_seconds = duration_seconds
        self._deadline: Optional[float] = None

    # 页面识别 ────────────────────────────────────────────────────────────────

    def _read_atom(self, screen: np.ndarray, key: str) -> NativeAtomReading:
        return read_profile_atom(screen, self._evidence.atom(key), getattr(self.templates, key))

    def _locate(self, screen: np.ndarray, key: str) -> Match | None:
        return self._read_atom(screen, key).candidate

    def _detect_page(self, screen: np.ndarray) -> Optional[str]:
        flags = {key: self._read_atom(screen, key).truth for key in self._evidence.atoms}
        for page in self._evidence.pages:
            if page.evaluate_strict(flags) is EvidenceState.SAFE:
                return page.key
        return None

    # 决策 ────────────────────────────────────────────────────────────────────

    @staticmethod
    def _progress_region(screen: np.ndarray, action: str) -> np.ndarray:
        if action == "upgrade_skill":
            # 同卡升级时图标不换，等级和费用会变。排除闪烁的升级箭头。
            return np.concatenate((screen[650:793, 165:295].reshape(-1, 3),
                                   screen[972:1011, 182:281].reshape(-1, 3)))
        # 只比较任务编号，避开任务描述上扫过的金光。
        return screen[165:194, 1580:1690]

    def next_action(self, screen: np.ndarray) -> Optional[RouteAction]:
        expired = self._deadline is not None and self._now() >= self._deadline
        if expired and not self.pending:
            raise BlacksmithTimeUp("运行时长已到，不再发起新动作")
        self._confirmed_page = ""
        page = self._detect_page(screen)
        if page == "blacksmith.home" and screen[80:120, 100:380].max() < 180:
            page = None
        if page is None and self._started and self.state in (
            BlacksmithState.BATTLE, BlacksmithState.CHALLENGE_FAILED
        ):
            self._retry = _retry_point(screen)
            if self._retry:
                page = "blacksmith.challenge_failed"
        self._page = page
        if page is None:
            raise UnrecognizedScreen("铁匠之路画面未识别")

        state, label = _PAGE_TABLE[page]
        # 首次启动闸门：只有主页可以直接接手。保管箱、技能面板、
        # 挑战确认页一点就产生不可逆动作（卖装备 / 花银币 / 开战），
        # 起点摆错时必须在发动作之前停下。
        if not self._started:
            if state is not BlacksmithState.HOME:
                raise RuntimeError(
                    f"铁匠之路只能从活动主页启动，当前停在「{label}」；"
                    "请回到活动主页后重新开始"
                )
            self._started = True
            # 计时从「首次确认活动主页」起算；断线重连不重置，因为这里只记一次。
            if self._duration_seconds and self._now is not None:
                self._deadline = self._now() + float(self._duration_seconds)

        self.state = state
        self._confirmed_page = label
        if expired:
            # 到点只报告在途动作的最后画面，不补点，也不把点击计作成功。
            raise BlacksmithTimeUp(f"运行时长已到，最后动作={self.pending}，当前画面={label}")
        if self.pending == "sell_all" and state is not BlacksmithState.STORAGE:
            if state is BlacksmithState.SMITH_UPGRADE:
                return self._action_for(state, label, screen)
            if state is not BlacksmithState.HOME or _storage_full(screen):
                return None
            count = _storage_count(screen)
            if not count or _sale_due(count):
                return None
            self.pending = ""
        self._last_view = screen
        action = self._action_for(state, label, screen)
        if self.pending == "activate_fever" and (action is None or action.name != self.pending):
            self.pending = ""
        if self.pending in ("upgrade_skill", "claim_reward"):
            if self.before is not None and action is not None and action.name == self.pending:
                region = self._progress_region(screen, self.pending)
                diff = np.abs(region.astype(np.int16) - self.before)
                threshold = 100 if self.pending == "upgrade_skill" else 40
                if int((diff.max(axis=-1) > 65).sum()) < threshold:
                    return action  # 原控件仍可操作，由公共循环按同一动作计次。
                # 已有明确进展，先结束旧动作，让下一次同名操作独立计次。
                action = None
            self.pending = ""
        return action

    def _action_for(
        self, state: BlacksmithState, label: str, screen: np.ndarray
    ) -> Optional[RouteAction]:
        if state is BlacksmithState.HOME:
            return self._home_action(screen)

        if state is BlacksmithState.STORAGE:
            count = _read_fraction(screen[244:292, 851:1069].tobytes(), 218)
            if not _sale_due(count):
                raise UnrecognizedScreen("活动保管箱未确认达到出售数量")
            return self._action(
                "sell_all",
                self._center(screen, "storage_sell_all"),
                source_page=label,
                target_pages=(_PAGE_HOME, _PAGE_UPGRADE),
                reason=f"活动保管箱 {count}，底部一键出售已确认",
            )

        if state is BlacksmithState.SKILL_PANEL:
            if _skill_arrow(screen):
                return self._action(
                    "upgrade_skill",
                    _SKILL_UPGRADE_POINT,
                    source_page=label,
                    in_page_evidence="首卡前移、等级或费用变化，或升级箭头消失",
                    reason="首张技能卡带橙色向上箭头",
                )
            return self._action(
                "close_skill_panel",
                _SKILL_BACK_POINT,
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

        if state is BlacksmithState.CHALLENGE_FAILED:
            return self._action(
                "retry_challenge", self._retry, source_page=label,
                target_pages=(_PAGE_BATTLE, _PAGE_WIN),
                reason="挑战失败结算，重新挑战",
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
                target_pages=(_PAGE_HOME, _PAGE_SKILL),
                reason="铁匠铺升级弹窗只需关闭",
            )

        # 挑战进行中：自动打，不点任何按钮，等它自己出结果。
        return None

    def _home_action(self, screen: np.ndarray) -> Optional[RouteAction]:
        """主页按手册六问顺序选一件，顺序不可调换。"""

        if _reward_ready(screen, verifying=self.pending == "claim_reward"):
            return self._action(
                "claim_reward",
                _REWARD_POINT,
                source_page=_PAGE_HOME,
                in_page_evidence="任务编号或进度变化",
                reason="右上任务进度已达标",
            )
        full = _storage_full(screen)
        count = "" if full else _storage_count(screen)
        if full or _sale_due(count):
            return self._action(
                "open_storage",
                _STORAGE_POINT,
                source_page=_PAGE_HOME,
                target_pages=(_PAGE_STORAGE,),
                reason="活动装备已达40件或满箱",
            )
        if not count:
            raise UnrecognizedScreen("活动保管箱数量不清，等待重新识别")
        if _channel_counts(screen[635:735, 115:165])[0] > 100:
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
                self._center(screen, "challenge_bar"),
                source_page=_PAGE_HOME,
                target_pages=(_PAGE_CHALLENGE_PANEL,),
                reason="挑战条下方 4 个菱形全绿",
            )
        if _fever_full(screen, verifying=self.pending == "activate_fever"):
            return self._action(
                "activate_fever",
                _FEVER_POINT,
                source_page=_PAGE_HOME,
                in_page_evidence="狂热百分比明确下降",
                reason="狂热 100%，点击开启",
            )
        return None

    # 工具 ────────────────────────────────────────────────────────────────────

    def _center(self, screen: np.ndarray, key: str) -> tuple[int, int]:
        match = self._locate(screen, key)
        if match is None:
            raise UnrecognizedScreen(f"铁匠之路无法确认按钮位置：{key}")
        return match.center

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

        snapshot = vars(self).copy()
        try:
            action = self.next_action(screen)
            return action, (self.state, self.completed_cycles)
        finally:
            vars(self).update(snapshot)

    def state_label(self, state: BlacksmithState) -> str:
        for key, value in _PAGE_TABLE.values():
            if key is state:
                return value
        return state.value


# 技能面板首卡升级按钮的位置：点击费用按钮中心，避开浮动箭头。
_SKILL_UPGRADE_POINT = (220, 995)


# ── Runner ────────────────────────────────────────────────────────────────────


class BlacksmithRunner(ModeRunnerBase):
    """复用公共主循环，跟踪活动内的回执、计时及空闲状态。"""

    _MODE_LABEL = MODE_LABEL
    _REQUIRE_TRANSITION_CONTRACT = True
    _ALLOW_UNKNOWN_SCREEN_WAKE = False
    _ACTION_RETRY_SECONDS = DEFAULT_ACTION_RETRY_SECONDS
    _ORDINARY_TRANSITION_ACTIONS = frozenset({
        "open_skill_panel", "close_skill_panel", "open_storage", "open_challenge",
        "close_smith_upgrade", "confirm_challenge_win",
    })
    _TIMEOUT_SECONDS = {
        BlacksmithState.HOME: 180,
        BlacksmithState.STORAGE: 45,
        BlacksmithState.SKILL_PANEL: 45,
        BlacksmithState.CHALLENGE_PANEL: 45,
        BlacksmithState.BATTLE: 300,
        BlacksmithState.CHALLENGE_WIN: 45,
        BlacksmithState.CHALLENGE_FAILED: 45,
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
        machine._now = getattr(runtime, "elapsed_clock", runtime.now)
        machine._duration_seconds = duration_seconds
        kwargs = {
            "poll_seconds": poll_seconds,
            "recovery_gate": recovery_gate,
        }
        if sleep is not None:
            kwargs["sleep"] = sleep
        super().__init__(machine, runtime, **kwargs)
        self._active_poll = poll_seconds
        self._summary_at = self.now() + 60
        if duration_seconds:
            hours = duration_seconds / 3600.0
            self.runtime.log(
                f"模式={self._MODE_LABEL} 启动 运行时长={hours:.2f}小时"
                f"（{duration_seconds:.0f}秒） 起点=首次确认活动主页"
            )
        else:
            self.runtime.log("模式=铁匠之路 启动 运行时长=不限时")

    def _perform_action(self, action: RouteAction) -> None:
        # 识别过程也计时，避免在截止前取图、截止后才点击。
        deadline = self.machine._deadline
        if deadline is not None and self.machine._now() >= deadline:
            return
        super()._perform_action(action)
        if not self.runtime.dry_run:
            self._record_submission(action)

    def _is_normal_idle(self) -> bool:
        return self.machine.state is BlacksmithState.HOME and not self.machine.pending

    def _log_idle_wait(self, screen, state_started: float) -> None:
        self.poll_seconds = 2.0 if self._is_normal_idle() else self._active_poll

    def _capture_frame(self) -> np.ndarray:
        if self.now() >= self._summary_at:
            self.runtime.log(f"模式=铁匠之路 监控汇总 页面={self._state_label(self.machine.state)}")
            self._summary_at = self.now() + 60
        return super()._capture_frame()

    def _record_submission(self, action: RouteAction) -> None:
        self.poll_seconds = self._active_poll
        machine = self.machine
        if action.name in {"sell_all", "activate_fever"}:
            machine.pending = action.name
        elif action.name in {"upgrade_skill", "claim_reward"}:
            machine.pending = action.name
            machine.before = machine._progress_region(machine._last_view, action.name).copy()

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
