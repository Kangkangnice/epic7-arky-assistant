"""月光剧场：从最左剧场向右巡检，处理免费观览、已有门票与奖励。

- 已完成分集跳过；免费优先，无免费且未确认券用尽时也入场检查。
- 使用已有门票按路线授权执行；金币购买门票只取消，取消后跳过当前剧场。
- 剧情由路线点击字幕推进，战斗自动触发后交战斗监督；CLEAR 须点击推进。
- 门票提交后等待指南、剧情或战斗回执；回执不明不得重发、取消或回大厅。
- 返回分集页后等待奖励出现，按证据领取；券用尽仍继续巡检免费剧场。

业务流程与验收见 docs/maintenance/moonlight_theater.md；
识别证据见 evidence/moonlight_theater.py。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from contextlib import contextmanager
from datetime import datetime
from enum import Enum
from hashlib import blake2b
from pathlib import Path
from time import monotonic, sleep as default_sleep
from typing import Any, Callable, Optional

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.battle_supervisor import (
    AutoBattleState,
    BattleConfig,
    BattleObservation,
    BattleOutcome,
    BattleSupervisor,
    valid_game_frame,
    valid_game_frame_content,
)
from auto_game_unified.core.image_io import imwrite as write_image
from auto_game_unified.core.failure_history import FAILURE_WINDOW_ENV, FailureHistory
import os
from auto_game_unified.core.matcher import Match, load_template, locate_with_fallback
from auto_game_unified.core.recognition_trace import trace_reference_window
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import (
    ManualStop,
    PurchaseReceiptUnclear,
    ResourceExhausted,
    Runtime,
)
from auto_game_unified.core.supervisor import meaningful_change
from auto_game_unified.games.epic7.battle_controls import (
    probe_partial_battle_ui,
    BattleControls,
    battle_scene_visible,
    battle_scene_visible_content,
    observe_battle_controls,
    observe_battle_controls_content,
)
from auto_game_unified.games.epic7.evidence.common import EvidenceState
from auto_game_unified.games.epic7.evidence.moonlight_receipt_content import moonlight_viewing_receipt_content
from auto_game_unified.games.epic7.evidence.moonlight_theater import (
    REFERENCE_SIZE,
    EPISODE_DONE_MIN_GREEN_PIXELS,
    EPISODE_FRAME_HEIGHT,
    EPISODE_FRAME_LINE_MIN_PIXELS,
    EPISODE_PANEL_REGION,
    MAX_SWEEP_LEFT_STEPS,
    REWARD_BUTTON_POINT,
    REWARD_DOT_MIN_ORANGE_PIXELS,
    REWARD_DOT_PIXEL_REGION,
    STORY_ARROW_EXCLUDE,
    STORY_CLICK_POINT,
    STORY_DARK_FRAME_MIN_DARK_RATIO,
    STORY_DARK_FRAME_MIN_SUBTITLE_WHITE,
    STORY_DARK_FRAME_SUBTITLE_REGION,
    THEATER_NEXT_POINT,
    THEATER_POSTER_REGION,
    THEATER_PREV_POINT,
    WATCH_TEXT_REGION,
    build_moonlight_evidence,
)
from auto_game_unified.games.epic7.route_action import RouteAction, coordinate_kwargs
from auto_game_unified.games.epic7.runner_base import ModeRunnerBase
from auto_game_unified.games.epic7.shared_text import confirm_text_template, find_exact_text
from auto_game_unified.games.epic7.template_paths import is_template_root
from auto_game_unified.games.epic7.unknown_screen import UnknownPage, UnrecognizedScreen


class MoonlightCleared(ResourceExhausted):
    """本周能看的都看完了：免费额度扫完，手上有的剧场门票也花完。

    与支线故事的 ``SideStoryCleared``、月塔的 ``FloorsConquered`` 同族
    （继承 ``ResourceExhausted``，退出码 2「跑完了但没得跑了」）：对用户来说不是
    失败，是「本周已经清空」。走这条出口基类会顺手把游戏带回首页。
    """

    stop_label = "本周免费与门票都已处理完"
    # 「本周已经清空」是内容到底的自然终点，不是资源不足：结果词写「完成」。
    natural_end = True


class MoonlightState(Enum):
    ENTRY = "entry"          # 支线故事页（月光剧场入口卡片）
    LIST = "list"            # 剧场选择页（横向海报）
    EPISODE = "episode"      # 分集页
    GUIDE = "guide"          # 观览指南弹窗
    STORY = "story"          # 剧情页（无 auto，点字幕）
    BATTLE = "battle"        # 战斗中（自动，交监督）
    CLEAR = "clear"          # CLEAR 过场
    REWARD = "reward"        # 「获得奖励」弹窗
    PURCHASE = "purchase"    # 购买门票弹窗（花金币 ⇒ 只点取消）
    USE_TICKET = "use_ticket"  # 使用已有门票确认框
    FINISHED = "finished"    # 本轮已结束


STATE_LABELS = {
    MoonlightState.ENTRY: "支线故事页",
    MoonlightState.LIST: "剧场选择页",
    MoonlightState.EPISODE: "分集页",
    MoonlightState.GUIDE: "观览指南弹窗",
    MoonlightState.STORY: "剧情页",
    MoonlightState.BATTLE: "战斗中",
    MoonlightState.CLEAR: "CLEAR 过场",
    MoonlightState.REWARD: "获得奖励弹窗",
    MoonlightState.PURCHASE: "购买门票弹窗",
    MoonlightState.USE_TICKET: "使用剧场门票弹窗",
    MoonlightState.FINISHED: "本轮已结束",
}

# evidence 页面键 -> 状态。判定顺序即元组顺序，硬约束见 evidence 模块的注释。
_PAGE_STATES = (
    ("moonlight.purchase", MoonlightState.PURCHASE),
    ("moonlight.use_ticket", MoonlightState.USE_TICKET),
    ("moonlight.guide", MoonlightState.GUIDE),
    ("moonlight.reward", MoonlightState.REWARD),
    ("moonlight.story", MoonlightState.STORY),
    ("moonlight.clear", MoonlightState.CLEAR),
    ("moonlight.episode", MoonlightState.EPISODE),
    ("moonlight.list", MoonlightState.LIST),
    ("moonlight.entry", MoonlightState.ENTRY),
)

# 回到分集页后等待奖励出现；橙点可能脉动或延迟到账，不能首帧无点就离开。
# 按秒计时，不依赖轮询频率；等待期间不输入。
REWARD_GRACE_SECONDS = 8.0
_TICKET_RECEIPT_STATES = (MoonlightState.GUIDE, MoonlightState.STORY, MoonlightState.BATTLE)


@dataclass(frozen=True)
class MoonlightAction(RouteAction):
    """一个动作，**必须声明出处与出口验收**（本路线打开了转场契约开关）。"""


@dataclass(frozen=True)
class MoonlightTemplates:
    entry_card: np.ndarray
    entry_free: np.ndarray
    free_badge: np.ndarray
    enter_button: np.ndarray
    back_button: np.ndarray
    watch_button: np.ndarray
    reward_dot: np.ndarray
    guide_title: np.ndarray
    guide_confirm: np.ndarray
    purchase_title: np.ndarray
    purchase_cancel: np.ndarray
    use_ticket_title: np.ndarray
    ticket_confirm: np.ndarray
    ticket_cancel: np.ndarray
    story_continue: np.ndarray
    # 剧情页右上角那排图标里的「记录」——▼ 会闪、会消失，这一颗不会。
    story_hud: np.ndarray
    # 战斗结算标记，只用于辨认战斗出口。
    battle_clear: np.ndarray
    reward_popup_close: np.ndarray
    evidence: object = None
    # PC 专属判据只在这项为真时启用；模拟器走改动前的判定路径。


def build_moonlight_templates(template_dir: Path) -> MoonlightTemplates:
    evidence = build_moonlight_evidence(template_dir)

    def load(name: str) -> np.ndarray:
        return load_template(str(template_dir / evidence.atom(name).template_path))

    return MoonlightTemplates(
        **{name: load(name) for name in (
            "entry_card", "entry_free", "free_badge", "enter_button", "back_button",
            "watch_button", "reward_dot", "guide_title", "guide_confirm",
            "purchase_title", "purchase_cancel",
            "use_ticket_title", "ticket_confirm", "ticket_cancel",
            "story_continue", "story_hud",
            "battle_clear", "reward_popup_close",
        )},
        evidence=evidence,
    )


def state_label(state: MoonlightState) -> str:
    return STATE_LABELS.get(state, state.value)


class MoonlightStateMachine:
    """月光剧场的视觉决策及本轮观览账本。
    watched_current 由剧情页或可领橙点置位，防止本轮重复观览；
    claimed_current 记录领取决策，不等于到账回执。
    """

    _REFERENCE_SIZE = REFERENCE_SIZE

    # PC 返回按钮 ROI 独立标定：模拟器 bbox (35,75,43,52)，PC (57,88,42,50)。
    # 原 ROI 下缘截断约 8 px，PC 匹配分从 0.2035 提升至 0.8867 后可用。
    _PC_REGION_OVERRIDES: dict[str, tuple[int, int, int, int]] = {
        "back_button": (0, 40, 240, 160),
    }

    # 存样用：由 ``MoonlightRunner`` 在构造时注入。单元测试直接构造状态机时是
    # ``None`` ⇒ 存样安静跳过（存样只是附带动作，判据不许靠它）。
    runtime: Any = None

    def __init__(
        self,
        templates: MoonlightTemplates | Path,
        *,
        initial_state: MoonlightState = MoonlightState.ENTRY,
        clock: Optional[Callable[[], float]] = None,
        content_pixels: bool = False,
    ) -> None:
        self._content_pixels = content_pixels
        self._claim_sent_at: float | None = None
        self._claim_dismiss_sent = False
        # 「等够 8 秒没有橙点」用的时钟。默认单调时钟；主循环会把它换成 ``runtime.now``
        # （测试里那是假时钟）—— 这样「等了多久」跟主循环判超时用的是**同一个时间轴**。
        self._clock: Callable[[], float] = clock or monotonic
        self.templates = (
            build_moonlight_templates(templates)
            if is_template_root(templates)
            else templates
        )
        self.state = initial_state
        self.completed_cycles = 0
        self.finish_reason = ""
        # 当前剧场是否已经看过一幕（决定分集页上「观览」还是「返回」）。
        # ⚠️ 只在「看到剧情页」时置位，不在「点了领奖」时置位 —— 理由见类 docstring。
        self.watched_current = False
        # 「这个剧场必须撤」——购买弹窗取消之后置位：那一刻亲眼看到「这一幕要花门票」，
        # 于是**绝不再点「进行观览」**，直接退回剧场选择页。
        self.must_leave = False
        # 这个剧场这一幕的奖励**已经领过了**（领奖弹窗关掉之后置位）。
        # 作用是让分集页别再为「橙点怎么还没亮」等下去 —— 领完就该直接撤。
        self.claimed_current = False
        # 「刚看完、还没看见橙点」是从什么时候开始等的（见 ``REWARD_GRACE_SECONDS``）。
        self._reward_wait_since: Optional[float] = None
        # 已经处理过的剧场（按海报指纹）。进去看过一幕、或者被购买弹窗劝退过，
        # 都记在这里 —— 光靠「Free 角标还在不在」挡不住重复入场：
        # 角标没消失时会出现「取消 → 退回列表 → 又入场 → 又弹购买」的死循环。
        self._skip_posters: set[str] = set()
        # 入场那一刻的海报指纹（离开时拿它登记到 ``_skip_posters``）。
        self._current_poster = ""
        # 上一帧「中间那张海报」的像素（用来判「点了右边之后选中项换了没有」）。
        self._poster_signature: Optional[np.ndarray] = None
        self._confirmed_page = ""
        # 本场战斗是否已经存过样张（每场只存一张，见 ``_snapshot_battle``）。
        self._battle_sampled = False
        # 券用尽标记由购买提示或不可用的使用确认触发；仅阻止无 Free 剧场的探券。
        # 有免费额度的剧场仍须处理。
        self._tickets_exhausted = False
        self._ticket_submitted_at: float | None = None
        # 「往左归位」做了没有。从入口进列表页时置 False（见 ``_at_entry``），
        # 归位到最左端后置 True，此后一张列表页只在「往右扫」这一条路上决策。
        self._sweep_left_done = True
        self._sweep_left_steps = 0
        # 本帧的实测（只为日志说清楚凭什么）。
        self.has_free = False
        self.free_reason = ""

    # ---- 视觉判据 ----

    def clock(self) -> float:
        """当前时间（秒）。见 ``__init__`` 里 ``clock`` 那段。"""
        return self._clock()

    def set_clock(self, clock: Callable[[], float]) -> None:
        """由主循环注入自己的时间源（``runtime.now``）。"""
        self._clock = clock

    @contextmanager
    def _recognition_region(self, screen, region, ref_size):
        if not self._content_pixels:
            yield screen, region, ref_size
            return
        x, y, width, height = region
        ref_width, ref_height = self._REFERENCE_SIZE
        bounded = (x, y, min(width, ref_width - x), min(height, ref_height - y))
        with trace_reference_window(screen, screen, bounded) as pixels:
            size = (pixels.shape[1], pixels.shape[0])
            yield pixels, (0, 0, *size), size

    def _region_match(self, screen, region, ref_size, read) -> Match | None:
        with self._recognition_region(screen, region, ref_size) as (pixels, box, size):
            match = read(pixels, box, size)
        if match is not None and self._content_pixels:
            x, y, _, _ = frame_geometry.visible_reference_region(region)
            center = (x + match.center[0], y + match.center[1])
            if frame_geometry.to_render_point(center) is None:
                return None
            return replace(match, center=center)
        return match

    def _locate(self, screen: np.ndarray, name: str) -> Optional[Match]:
        atom = self.templates.evidence.atom(name)
        # 双端共用扩展搜索区域；避免 PC 控件偏移导致裁断（标定分数 0.92→0.20）。
        # 区域覆盖不改变阈值或选中语义，回归见 test_moonlight_theater.py。
        region = self._PC_REGION_OVERRIDES.get(name, atom.region)
        # 走 ``locate_with_fallback``（与导航层、视觉诊断**同一把尺子**）：原样先比，
        # 不过阈才按 ``SMOOTH_FALLBACK_ANCHORS`` / ``SCALE_FALLBACK_ANCHORS`` 补一次。
        template = getattr(self.templates, name)
        match = self._region_match(
            screen, region, atom.reference_size,
            lambda pixels, box, size: locate_with_fallback(
                name, pixels, template, atom.threshold, region=box,
                reference_size=size, mode=atom.match_mode,
            ),
        )

        def exact(box, literal, threshold=None):
            return self._region_match(
                screen, box, atom.reference_size,
                lambda pixels, local, size: confirm_text_template(
                    pixels, template, local, literal, size,
                    **({} if threshold is None else {"threshold": threshold}),
                ),
            )
        if name == "watch_button":
            if self._locate(screen, "back_button") is None:
                return None
            return match or exact(WATCH_TEXT_REGION, "进行观览")
        # 标题类锚点：原样/既定口径没认出来时，追加「限区精确文字佐证」。
        # 语义见 ``AtomEvidence.title_literal``；这里是唯一的消费点，不按锚点名分流，
        # 也不改阈值（用该锚点自己的 ``atom.threshold``）。
        if match is None and atom.title_literal:
            match = exact(region, atom.title_literal, atom.threshold)
        if name == "use_ticket_title" and match is None:
            return exact(region, "使用剧场门票")
        if name == "purchase_title" and match is None:
            title = self._region_match(
                screen, region, atom.reference_size,
                lambda pixels, box, size: find_exact_text(pixels, box, "购买剧场门票", size),
            )
            if title is not None and self._locate(screen, "purchase_cancel") is not None:
                return title
        return match

    def _required(self, screen: np.ndarray, name: str) -> Match:
        """拿不到就失败关闭：**绝不猜坐标**。"""
        match = self._locate(screen, name)
        if match is None:
            raise UnrecognizedScreen(
                f"月光剧场画面[{state_label(self.state)}]未识别到所需控件：{name}；"
                "已停止，未点击目标控件"
            )
        return match

    def observe_page(self, screen: np.ndarray) -> Optional[MoonlightState]:
        """按页面证据优先级识别，再识别剧情箭头、HUD 或暗帧字幕。
        剩余页面由共享战斗判据判断是否进入战斗；
        无法识别返回 None。
        """
        profile = self.templates.evidence
        flags = {key: self._locate(screen, key) is not None for key in profile.atoms}
        for page_key, state in _PAGE_STATES:
            if profile.page(page_key).evaluate(flags) is not EvidenceState.SAFE:
                continue
            if self._content_pixels and state is MoonlightState.REWARD:
                # The shared close button can veto a conflicting background
                # classification; only this route's owned receipt authorizes it.
                if self._claim_sent_at is None or not moonlight_viewing_receipt_content(screen):
                    return None
            return state
        # 剧情箭头会脉动消失，HUD 记录图标也可证明剧情页。
        if flags["story_continue"] or flags["story_hud"]:
            return MoonlightState.STORY
        # 暗帧必须同时有底部字幕证据，不能凭黑屏认剧情。
        if self._looks_like_story_dark_frame(screen):
            return MoonlightState.STORY
        if self._battle_visible(screen):
            return MoonlightState.BATTLE
        return None

    def _looks_like_story_dark_frame(self, screen: np.ndarray) -> bool:
        """剧情页的黑屏帧：整屏够暗 **且** 底部字幕条里有白字。

        两个量缺一不可：只看「暗」会把观览指南 / 门票弹窗（94~95%）一起收进来；
        只看「底部有白字」会把分集页（7.1%）收进来。实测表见
        ``STORY_DARK_FRAME_MIN_DARK_RATIO`` 上面那段。
        """
        gray = cv2.cvtColor(screen, cv2.COLOR_RGB2GRAY)
        dark = np.count_nonzero(gray < 40)
        size = gray.size
        if self._content_pixels:
            width, height = self._REFERENCE_SIZE
            size = width * height
            dark += size - gray.size
            band = cv2.cvtColor(
                self._crop(screen, STORY_DARK_FRAME_SUBTITLE_REGION), cv2.COLOR_RGB2GRAY,
            )
        else:
            x, y, width, height = STORY_DARK_FRAME_SUBTITLE_REGION
            band = gray[y : y + height, x : x + width]
        if dark / size < STORY_DARK_FRAME_MIN_DARK_RATIO:
            return False
        if band.size == 0:
            return False
        return float(np.mean(band > 200)) >= STORY_DARK_FRAME_MIN_SUBTITLE_WHITE

    def _has_reward_dot(self, screen: np.ndarray) -> bool:
        """模板或橙像素数命中即可认为出现可领标记。
        34×34 图标会脉动，模板分可能跌破 0.80；颜色标定正例 262 像素，
        其余 13 帧为 0。
        """
        if self._locate(screen, "reward_dot") is not None:
            return True
        return self._orange_pixels(screen) >= REWARD_DOT_MIN_ORANGE_PIXELS

    def _orange_pixels(self, screen: np.ndarray) -> int:
        roi = self._crop(screen, REWARD_DOT_PIXEL_REGION)
        if roi.size == 0:
            return 0
        hsv = cv2.cvtColor(roi, cv2.COLOR_RGB2HSV)
        mask = (
            (hsv[:, :, 0] >= 5)
            & (hsv[:, :, 0] <= 30)
            & (hsv[:, :, 1] > 120)
            & (hsv[:, :, 2] > 120)
        )
        return int(np.count_nonzero(mask))

    def _episode_done_report(self, screen: np.ndarray) -> tuple[bool, str]:
        """检查选中分集的绿色完成标记，返回判定及证据。
        完成样本 838~865 像素，其余 0~11；文字相似度不用于该判定。
        选中框缺失时按未命中分支处理，不证明分集未完成。
        """
        panel = self._crop(screen, EPISODE_PANEL_REGION)
        if panel.size == 0:
            return False, "目录面板取不到，完成证据未知"
        hsv = cv2.cvtColor(panel, cv2.COLOR_RGB2HSV)
        line = (
            (hsv[:, :, 0] >= 18)
            & (hsv[:, :, 0] <= 36)
            & (hsv[:, :, 1] >= 8)
            & (hsv[:, :, 1] <= 80)
            & (hsv[:, :, 2] >= 185)
        )
        rows = line.sum(axis=1)
        ys = [i for i in range(rows.shape[0]) if rows[i] >= EPISODE_FRAME_LINE_MIN_PIXELS]
        if not ys:
            return False, "没找到选中框，完成证据未知"

        # 框的上下边框各是一条淡金横线；两条之间有可能夹着别的行，所以按 20px 断开分组。
        groups: list[list[int]] = [[ys[0], ys[0]]]
        for y in ys[1:]:
            if y - groups[-1][1] > 20:
                groups.append([y, y])
            else:
                groups[-1][1] = y
        top = groups[0][0]
        bottom = groups[-1][1] if len(groups) > 1 else top + EPISODE_FRAME_HEIGHT

        inner = hsv[top + 6 : bottom - 6]
        green = (
            (inner[:, :, 0] >= 45)
            & (inner[:, :, 0] <= 85)
            & (inner[:, :, 1] > 110)
            & (inner[:, :, 2] > 110)
        )
        count = int(green.sum())
        return (
            count >= EPISODE_DONE_MIN_GREEN_PIXELS,
            f"选中框内绿勾像素 {count}",
        )

    def _probe_free(self, screen: np.ndarray) -> bool:
        """当前剧场左上角有没有绿色 Free 全称角标。"""
        match = self._locate(screen, "free_badge")
        self.has_free = match is not None
        self.free_reason = (
            f"Free 角标 {match.score:.4f}" if match else "无 Free 角标"
        )
        return self.has_free

    def _entry_free(self, screen: np.ndarray) -> bool:
        match = self._locate(screen, "entry_free")
        self.has_free = match is not None
        self.free_reason = (
            f"入口 F 角标 {match.score:.4f}" if match else "入口无 F 角标"
        )
        return self.has_free

    # ---- 动作构造 ----

    def _scaled_box(
        self, screen: np.ndarray, box: tuple[int, int, int, int]
    ) -> tuple[int, int, int, int]:
        """把基准画布上的矩形换算到当前画面（模拟器与 PC 兼容画布都是 1982x1132）。"""
        width, height = screen.shape[1], screen.shape[0]
        scale_x = width / self._REFERENCE_SIZE[0]
        scale_y = height / self._REFERENCE_SIZE[1]
        x, y, w, h = box
        return (
            round(x * scale_x),
            round(y * scale_y),
            round(w * scale_x),
            round(h * scale_y),
        )

    def _crop(self, screen: np.ndarray, box) -> np.ndarray:
        if self._content_pixels:
            roi = frame_geometry.render_roi_for_legacy_region(screen, box)
            if roi is None:
                raise UnrecognizedScreen("月光剧场识别区无原图像素")
            return roi.pixels
        x, y, w, h = self._scaled_box(screen, box)
        return screen[y : y + h, x : x + w]

    def _story_fingerprint(self, screen: np.ndarray) -> str:
        """剧情页「这一下有没有推进」的画面指纹（挖掉会闪的 ▼，见证据档案）。"""
        height, width = screen.shape[:2]
        scale_x = width / self._REFERENCE_SIZE[0]
        scale_y = height / self._REFERENCE_SIZE[1]
        x, y, w, h = STORY_ARROW_EXCLUDE
        x0, x1 = round(x * scale_x), round((x + w) * scale_x)
        y0, y1 = round(y * scale_y), round((y + h) * scale_y)
        if self._content_pixels:
            exclude = frame_geometry.clip_legacy_region_to_render(STORY_ARROW_EXCLUDE)
            if exclude is None:
                raise UnrecognizedScreen("月光剧场剧情箭头区域无原图像素")
            x0, y0, width, height = exclude
            x1, y1 = x0 + width, y0 + height
        digest = blake2b(digest_size=3)
        digest.update(screen[:y0].tobytes())
        digest.update(screen[y0:y1, :x0].tobytes())
        digest.update(screen[y0:y1, x1:].tobytes())
        digest.update(screen[y1:].tobytes())
        return digest.hexdigest()

    def _poster_fingerprint(self, screen: np.ndarray) -> str:
        """剧场选择页「现在是哪一张海报」的画面指纹。"""
        digest = blake2b(digest_size=3)
        digest.update(self._crop(screen, THEATER_POSTER_REGION).tobytes())
        return digest.hexdigest()

    def _snapshot_theater(self, screen: np.ndarray, kind: str, key: str) -> None:
        """按剧场及页面保存诊断样张，以文件存在去重。
        未注入 runtime、无诊断目录或保存失败不改变业务决策。
        """
        runtime = getattr(self, "runtime", None)
        directory = getattr(runtime, "diagnostic_dir", None)
        if runtime is None or directory is None or not key:
            return
        path = directory / "theater_samples" / f"{kind}_{key}.png"
        history = getattr(runtime, "failure_history", None)
        if os.environ.get(FAILURE_WINDOW_ENV) and isinstance(history, FailureHistory):
            try:
                if history.retain_image(f"samples/theater/{path.name}", screen, unique=True):
                    runtime.log(f"模式=月光剧场 缓存样张={kind} 剧场={key}")
            except Exception as error:
                runtime.log(f"模式=月光剧场 样张缓存失败={kind} 原因={error}")
            return
        if path.exists():
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # ⚠️ 不走 ``cv2.imwrite``：Windows 版 OpenCV 用 ANSI 窄字符路径打开文件，
            # 用户目录含中文时只返回 False、不抛错，样张会静默丢掉却仍记「存样=」。
            # ``core/image_io.py`` 编成 PNG 字节后落盘，像素与原实现逐字节一致。
            if not write_image(path, cv2.cvtColor(screen, cv2.COLOR_RGB2BGR)):
                raise OSError("诊断图片写入失败")
        except (OSError, cv2.error) as error:
            runtime.log(f"模式=月光剧场 存样失败={kind} 原因={error}")
            return
        runtime.log(f"模式=月光剧场 存样={kind} 剧场={key} 路径={path}")

    def _snapshot_battle(self, screen: np.ndarray) -> None:
        """留存每场第一张确认的战斗画面，供复核共享判据。"""
        if self._battle_sampled:
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self._snapshot_theater(
            screen, "battle", f"{stamp}_cycle{self.completed_cycles + 1}"
        )
        self._battle_sampled = True

    def _confirm_page(self, page: str) -> None:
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
    ) -> MoonlightAction:
        return MoonlightAction(
            name=name,
            point=self._capture_point(point),
            source_page=source_page,
            target_pages=target_pages,
            in_page_evidence=in_page_evidence,
            reason=reason,
            content_pixels=self._content_pixels,
        )

    def _finish(self, reason: str) -> None:
        self.state = MoonlightState.FINISHED
        self.finish_reason = reason
        raise MoonlightCleared(reason)

    # ---- 各页决策 ----

    def _at_entry(self, screen: np.ndarray) -> Optional[MoonlightAction]:
        """入口卡片有无 F 均进入；F 只记录免费状态，不作为入口闸门。

        已有门票可继续观览；分集页票数含义未经确认，不用作判据。
        """
        self._entry_free(screen)
        # 进了剧场选择页要先把选中项推到最左再往右扫 —— 游戏记住的是上次看的
        # 那个剧场，只往右会把左边的免费漏掉（见 ``_sweep_to_left_edge``）。
        self._sweep_left_done = False
        card = self._required(screen, "entry_card")
        return self._action(
            "open-theater",
            point=card.center,
            source_page=state_label(MoonlightState.ENTRY),
            target_pages=(state_label(MoonlightState.LIST),),
            reason="进入剧场选择页，优先检查免费观览资格",
        )

    def _at_list(self, screen: np.ndarray) -> Optional[MoonlightAction]:
        # 已经处理过的剧场不再进 —— 判据不只是「Free 角标还在不在」：
        # 角标没消失时（例如这个剧场还有别的免费集、或者那一集观赏后角标滞后）
        # 「入场 → 购买弹窗 → 取消 → 退回列表 → 又入场」会变成死循环。
        fingerprint = self._poster_fingerprint(screen)
        self._snapshot_theater(screen, "list", fingerprint)

        # 阶段 1：先把选中项推到最左边，再从最左往右扫一遍（见 ``_sweep_to_left_edge``）。
        if not self._sweep_left_done:
            action = self._sweep_to_left_edge(screen, fingerprint)
            if action is not None:
                return action
            # 归位完成后本帧继续决策；preview 会恢复归位标记，不能在此返回 None。

        # 阶段 2：从左往右逐个剧场处理。**免费优先**，门票只补没有免费的那些。
        if fingerprint not in self._skip_posters:
            if self._probe_free(screen):
                return self._enter_theater(
                    screen,
                    fingerprint,
                    f"当前剧场可免费观览（{self.free_reason}），入场",
                )
            # 无免费额度且尚未确认券用尽时探券；券用尽不阻止其他免费剧场。
            if not self._tickets_exhausted:
                return self._enter_theater(
                    screen,
                    fingerprint,
                    "当前剧场没有免费额度，入场看看有没有剧场门票可用",
                )

        # 没有免费额度、门票也用光了（或这个剧场已经处理过）⇒ 往右换一张。
        # 右边已经没有了就收工。
        #
        # 「右边没有了」的判据是**点了之后中间那张海报一模一样** —— 不是「点不动」
        # （点哪张选哪张，最右端再点右边是纯粹的无效点击），也不是「整帧逐字节相同」
        # （版面还在动就不成立）。实测见 ``THEATER_POSTER_REGION`` 的表。
        # ⚠️ ``.copy()``：``_crop`` 返回的是**视图**，直接留着等于扣住整帧不放，
        # 而且一旦哪天有人就地改画面，这份「上一帧」会被一起改掉（判据静默失效）。
        poster = self._crop(screen, THEATER_POSTER_REGION).copy()
        if self._poster_signature is not None and not meaningful_change(
            self._poster_signature, poster
        ):
            self._poster_signature = None
            self._finish(
                "向右切换后中间海报未见变化，达到列表停止条件；本轮巡检结束"
            )

        self._poster_signature = poster
        return self._action(
            f"next-theater#{fingerprint}",
            point=self._scaled_point(screen, THEATER_NEXT_POINT),
            source_page=state_label(MoonlightState.LIST),
            in_page_evidence="下一张海报被选中（中间那张的画面必须变）",
            reason=(
                f"当前剧场按免费、门票及已处理状态跳过（{self.free_reason}），往右切换"
            ),
        )

    def _enter_theater(
        self, screen: np.ndarray, fingerprint: str, reason: str
    ) -> MoonlightAction:
        """从剧场选择页点「入场」，并把「这一个剧场」的业务记账清零。

        免费剧场和「探门票」的剧场走同一条入场动作，只是``reason``不同 ——
        两者进去之后分集页上的决策完全一样（点观览 ⇒ 指南/剧情/门票弹窗），
        所以没必要分成两个动作名（分成两个反而会让主循环的同名动作账各记一半）。
        """
        self._current_poster = fingerprint
        self._poster_signature = None
        # 只有切换剧场才清理本幕账本，避免留在原页时重复观览。
        self.watched_current = False
        self.claimed_current = False
        self._reward_wait_since = None
        button = self._required(screen, "enter_button")
        # 观览后允许指南、门票购买或已有门票确认三种出口。
        return self._action(
            "enter-theater",
            point=button.center,
            source_page=state_label(MoonlightState.LIST),
            target_pages=(
                state_label(MoonlightState.EPISODE),
                state_label(MoonlightState.PURCHASE),
                state_label(MoonlightState.USE_TICKET),
            ),
            reason=reason,
        )

    def _sweep_to_left_edge(
        self, screen: np.ndarray, fingerprint: str
    ) -> Optional[MoonlightAction]:
        """把选中的剧场一路推到**最左边**（返回 ``None`` 表示已经归位）。

        为什么要先归位：游戏记住的是「上次看的那个剧场」，它不一定是第一个。只往右
        扫会把左边那些还有免费额度的剧场整个漏掉 —— 而免费额度是本路线的第一目标。

        判「到最左」跟判「到最右」是同一把尺子：点完左边，**中间那张海报的画面**
        没变就是到头了（同一剧场两次差 0.000、换一张 64 以上，见
        ``THEATER_POSTER_REGION`` 的实测表）。
        """
        poster = self._crop(screen, THEATER_POSTER_REGION).copy()
        if self._poster_signature is not None and not meaningful_change(
            self._poster_signature, poster
        ):
            self._sweep_left_done = True
            self._poster_signature = None
            return None

        self._poster_signature = poster
        self._sweep_left_steps += 1
        if self._sweep_left_steps > MAX_SWEEP_LEFT_STEPS:
            # 有界兜底：万一「点左边有效、但海报区域判不出变化」来回打转，
            # 宁可少扫左边几个剧场，也不能一直点下去。接着走正常流程往右扫。
            self._sweep_left_done = True
            self._poster_signature = None
            return None

        return self._action(
            # 名字带海报指纹：连点左边时右边那张一直在换，指纹跟着换才不会撞上
            # 主循环那本「同名动作 45 秒一次、4 次判死」的账。
            f"prev-theater#{fingerprint}",
            point=self._scaled_point(screen, THEATER_PREV_POINT),
            source_page=state_label(MoonlightState.LIST),
            in_page_evidence="上一张海报被选中（中间那张的画面必须变）",
            reason="先把选中项推到最左边，避免漏掉左边的免费剧场",
        )

    def _at_episode(self, screen: np.ndarray) -> Optional[MoonlightAction]:
        self._snapshot_theater(screen, "episode", self._current_poster)
        # 「能领奖」的证据是下载按钮左上角那枚**橙点**（可领才亮）。这里不用按钮本身
        # 当判据：按钮在「可领 / 已领」两种状态下**长得一样**，拿按钮判会反复领。
        # ⚠️ 判据是「模板 **或** 橙色像素数」，单靠模板会漏（橙点是脉动的，见
        # ``_has_reward_dot`` 的实测表）—— 漏认的代价是**奖励没领到**。
        if self._has_reward_dot(screen):
            self.watched_current = True
            if not self._content_pixels:
                self.claimed_current = True
            self._reward_wait_since = None
            return self._action(
                "claim-reward",
                point=self._scaled_point(screen, REWARD_BUTTON_POINT),
                source_page=state_label(MoonlightState.EPISODE),
                # 领取属于页内证据动作；橙点持续命中时由同名动作预算限制重复输入。
                # 橙点消失不单独证明奖励到账。
                target_pages=(state_label(MoonlightState.REWARD),) if self._content_pixels else (),
                in_page_evidence="" if self._content_pixels else "橙点仍在（这一集的观览奖励还没领掉）",
                reason="分集页识别到可领橙点，点下载图标，等待奖励回执",
            )

        # 剧情返回后橙点可能延迟或脉动；等待有界宽限再决定是否离开。
        # 宽限结束未见橙点仅表示未识别到可领奖标记，不证明实际到账。
        if self.watched_current and not self.claimed_current and not self.must_leave:
            if self._reward_wait_since is None:
                self._reward_wait_since = self.clock()
            if self.clock() - self._reward_wait_since < REWARD_GRACE_SECONDS:
                return None

        # 走到这里说明分集页上确实没有橙点。**只要进去过剧情，就绝不再点「进行观览」**：
        # 那一集的额度已经花掉了，再点只会弹门票（花券/花金币），或者白看一遍。
        if self.watched_current or self.must_leave:
            # 两种「撤」：看完了（``watched_current``）与被购买弹窗劝退（``must_leave``）。
            # 只有前者算「完成一幕」，后者是「这个剧场要花门票，不干」。
            completed = self.watched_current
            back = self._required(screen, "back_button")
            # 离开动作可能尚未验收，不能在这里清除观览标记。
            self.must_leave = False
            # 保留领取决策标记和无橙点等待状态，避免离开重试时重复观览。
            first_time = self._current_poster not in self._skip_posters
            self._skip_posters.add(self._current_poster)
            if completed and first_time:
                self.completed_cycles += 1
            return self._action(
                "leave-theater" if completed else "abandon-theater",
                point=back.center,
                source_page=state_label(MoonlightState.EPISODE),
                target_pages=(state_label(MoonlightState.LIST),),
                reason=(
                    "当前幕已标记观览处理，未见可领奖橙点，返回剧场选择页"
                    if completed
                    else "当前幕不继续观览，返回剧场选择页换下一个"
                ),
            )

        # 已完成分集可能免费重播；用选中框内绿勾跳过，不凭观览按钮判断。
        # “3天后可观览”与“可观览”文字匹配实测可达 0.71。
        done, done_why = self._episode_done_report(screen)
        if done:
            back = self._required(screen, "back_button")
            # 与「看完撤离」同一个登记口径：这个剧场本趟不再进（否则回列表又入场）。
            # 但**不算完成一幕** —— 这一趟什么都没看，`completed_cycles` 不能加。
            self._skip_posters.add(self._current_poster)
            self.must_leave = False
            return self._action(
                "skip-finished-episode",
                point=back.center,
                source_page=state_label(MoonlightState.EPISODE),
                target_pages=(state_label(MoonlightState.LIST),),
                reason=(
                    f"选中分集有完成证据（{done_why}），"
                    "跳过观览，返回剧场选择页"
                ),
            )

        # 观览入口的三个合法出口由目标页证据分别验收。
        watch = self._required(screen, "watch_button")
        return self._action(
            "watch-episode",
            point=watch.center,
            source_page=state_label(MoonlightState.EPISODE),
            target_pages=(
                state_label(MoonlightState.GUIDE),
                state_label(MoonlightState.USE_TICKET),
                state_label(MoonlightState.PURCHASE),
                # 保险项：没有观览指南的关（纯战斗关 / 直接进剧情）也认得出。
                state_label(MoonlightState.BATTLE),
                state_label(MoonlightState.STORY),
            ),
            reason=f"点进行观览（若本集额度已用完，出口会是花券/买票确认弹窗；{done_why}）",
        )

    def _at_guide(self, screen: np.ndarray) -> Optional[MoonlightAction]:
        confirm = self._required(screen, "guide_confirm")
        return self._action(
            "confirm-guide",
            point=confirm.center,
            source_page=state_label(MoonlightState.GUIDE),
            # ⚠️ 出口四个：绝大多数是剧情页；**纯战斗关**点完确认直接进战斗；
            # 战斗帧万一没认出来（``battle_scene_visible`` 不成立）时下一帧可能是
            # CLEAR 或已回到分集页 —— 这几种都算「确认生效了」，必须列全。
            # 只写剧情页时，这几种落点会让动作永久发不出去（目标一直不出现）。
            target_pages=(
                state_label(MoonlightState.STORY),
                state_label(MoonlightState.BATTLE),
                state_label(MoonlightState.CLEAR),
                state_label(MoonlightState.EPISODE),
            ),
            reason="观览指南提示不可跳过，点确认开始",
        )

    def _at_story(self, screen: np.ndarray) -> Optional[MoonlightAction]:
        if (
            self._locate(screen, "story_continue") is None
            and self._locate(screen, "story_hud") is None
        ):
            # 黑屏 / 淡入帧：▼ 还没出来（字幕在逐字打）。这一帧**必须照点**，
            # 否则剧情停在第一句永远不动。推进点是固定常量 ``STORY_CLICK_POINT``
            # （(760,1000) 在分集页是空白、在剧情页落在字幕框内，见那里的注释），
            # 所以没有 ▼ 也知道该点哪儿。
            # ⚠️ 只有确认「整屏黑 + 底部有字幕白字」才走这条；别的画面照样失败关闭。
            if not self._looks_like_story_dark_frame(screen):
                self._required(screen, "story_continue")
        # 见到剧情页即登记本轮已进入观览，避免重复提交观览。
        self.watched_current = True
        return self._action(
            f"advance-story#{self._story_fingerprint(screen)}",
            point=self._scaled_point(screen, STORY_CLICK_POINT),
            source_page=state_label(MoonlightState.STORY),
            in_page_evidence="字幕推进（下一帧的字幕/画面指纹必须变）",
            reason="剧情不可跳过，点字幕往下推",
        )

    def _at_reward(self, screen: np.ndarray) -> Optional[MoonlightAction]:
        """「获得奖励」弹窗：点底部的「点击关闭」（复用圣域的通用关窗模板）。"""
        close = self._required(screen, "reward_popup_close")
        return self._action(
            "close-reward",
            point=close.center,
            source_page=state_label(MoonlightState.REWARD),
            # 关窗后正常回分集页；若这一集已经到头，也可能直接退回选择页。
            target_pages=(
                state_label(MoonlightState.EPISODE),
                state_label(MoonlightState.LIST),
            ),
            reason="关掉「获得奖励」弹窗，回到分集页",
        )

    def _at_purchase(self, screen: np.ndarray) -> Optional[MoonlightAction]:
        """购买门票弹窗：**只点取消**，绝不点购买（用户明确不许花金币）。

        同时记三件事：①「这个剧场这个幕要花门票」⇒ 接下来在分集页**只许撤**
        （``must_leave``），否则会「取消 → 又点进行观览 → 又弹购买」；② 这个剧场
        拉进 ``_skip_posters``，退回列表后不再入场（角标没消失也挡得住）；
        ③ **门票确认用光**（``_tickets_exhausted``）—— 这一下等于游戏亲口说
        「你手上没有券了」，于是后面那些没有免费额度的剧场不必再一个一个进去探，
        否则每个都会弹一次这个 500,000 金币的框。
        """
        cancel = self._required(screen, "purchase_cancel")
        self.must_leave = True
        self._tickets_exhausted = True
        self._skip_posters.add(self._current_poster)
        return self._action(
            "cancel-purchase",
            point=cancel.center,
            source_page=state_label(MoonlightState.PURCHASE),
            # ⚠️ 出口两个：从分集页点「进行观览」弹出来 ⇒ 取消回分集页；
            # 从剧场选择页点「入场」弹出来 ⇒ 取消回**选择页**。只写分集页时，
            # 后一种会判「目标没来」并把动作吞掉，表现就是安静地干等。
            target_pages=(
                state_label(MoonlightState.EPISODE),
                state_label(MoonlightState.LIST),
            ),
            reason="门票不足弹出了购买确认，点取消（本路线永不花金币买门票）",
        )

    def _at_clear(self, screen: np.ndarray) -> Optional[MoonlightAction]:
        """CLEAR 是需点击推进的过场，不依赖支线故事的继续箭头。

        STORY_CLICK_POINT 在 CLEAR、剧情及分集页均有安全落点依据。
        不使用剧情指纹，让同名动作的既有四次额度约束过场重试。
        """
        return self._action(
            "advance-clear",
            point=self._scaled_point(screen, STORY_CLICK_POINT),
            source_page=state_label(MoonlightState.CLEAR),
            target_pages=(
                state_label(MoonlightState.STORY),
                state_label(MoonlightState.EPISODE),
                # 保险项：CLEAR 之后若还有一场战斗（连续战），也要认得出。
                state_label(MoonlightState.BATTLE),
            ),
            reason="CLEAR 不会自己消失，点一下推进（接着剧情或回分集页领奖）",
        )

    def _at_use_ticket(self, screen: np.ndarray) -> Optional[MoonlightAction]:
        """使用已有门票与金币购票按标题区分，确认按钮只作点击锚点。

        使用已有券须确认按钮可用；金币购买只取消。
        无法确认可用或 must_leave 已置位时走取消路径，跳过当前剧场。
        """
        if self.must_leave:
            return self._cancel_ticket(screen)
        confirm = self._locate(screen, "ticket_confirm")
        # 双端确认按钮均须满足蓝底可用证据，字形匹配不代表可以提交。
        if confirm is not None and self._ticket_confirm_is_blue(screen, confirm):
            return self._action(
                "accept-ticket",
                point=confirm.center,
                source_page=state_label(MoonlightState.USE_TICKET),
                target_pages=tuple(state_label(page) for page in _TICKET_RECEIPT_STATES),
                reason="已识别使用剧场门票弹窗及蓝色确认按钮，提交一次已有门票使用，等待观览回执",
            )
        return self._cancel_ticket(screen)

    def _ticket_confirm_is_blue(self, screen: np.ndarray, confirm: Match) -> bool:
        height, width = self.templates.ticket_confirm.shape[:2]
        if not self._content_pixels:
            _, _, width, height = self._scaled_box(screen, (0, 0, width, height))
        x, y = confirm.center
        left, top = x - width // 2, y - height // 2
        button = (
            self._crop(screen, (left, top, width, height)) if self._content_pixels
            else screen[top:top + height, left:left + width]
        )
        if not button.size:
            return False
        hsv = cv2.cvtColor(button, cv2.COLOR_RGB2HSV)
        blue = cv2.inRange(hsv, (95, 80, 45), (135, 255, 255))
        # 两端已知可用按钮均有约 89% 蓝底，灰按钮的字形仍可能通过原样模板。
        return cv2.countNonZero(blue) > blue.size / 2

    def _cancel_ticket(self, screen: np.ndarray) -> MoonlightAction:
        """点「取消」并放弃这个剧场。**已经决定不花之后，任何情况下都走这条。**"""
        cancel = self._required(screen, "ticket_cancel")
        self.must_leave = True
        # 走到这里只有两种原因：①刚点过「购买」框的取消（那个框本身就说明没券）；
        # ②「使用门票」框上的确认按钮点不动（券用光后按钮会变灰）。
        # 两种都等于「手上没券了」⇒ 后面没有免费额度的剧场别再一个个进去探。
        self._tickets_exhausted = True
        self._skip_posters.add(self._current_poster)
        return self._action(
            "cancel-ticket",
            point=cancel.center,
            source_page=state_label(MoonlightState.USE_TICKET),
            # 同 ``cancel-purchase``：这个弹窗从分集页或选择页都能弹出来。
            target_pages=(
                state_label(MoonlightState.EPISODE),
                state_label(MoonlightState.LIST),
            ),
            reason="不花这张券，点取消并放弃这个剧场",
        )

    # ---- 主决策 ----

    def _capture_point(self, point: tuple[int, int]) -> tuple[int, int]:
        """把参考坐标动作点收口到当前坐标域；原图模式越界即拒绝下发。"""
        if not self._content_pixels:
            return point
        physical = frame_geometry.to_render_point(point)
        if physical is None:
            raise UnrecognizedScreen("月光剧场动作点超出原图")
        return physical

    def _scaled_point(
        self, screen: np.ndarray, point: tuple[int, int]
    ) -> tuple[int, int]:
        if self._content_pixels:
            frame_geometry.require_render_frame(screen)
            if frame_geometry.to_render_point(point) is None:
                raise UnrecognizedScreen("月光剧场动作点超出原图")
            return point
        width, height = screen.shape[1], screen.shape[0]
        scale_x = width / self._REFERENCE_SIZE[0]
        scale_y = height / self._REFERENCE_SIZE[1]
        if abs(scale_x - scale_y) > 0.02:
            raise RuntimeError("画面宽高比与模板基准不一致")
        return (round(point[0] * scale_x), round(point[1] * scale_y))

    def next_action(self, screen: np.ndarray) -> Optional[MoonlightAction]:
        page = self.observe_page(screen)
        if self._ticket_submitted_at is not None and page not in _TICKET_RECEIPT_STATES:
            # 提交后的灰按钮仍可能是转场帧，不能提前取消或登记门票耗尽。
            return None
        if self._content_pixels and self._claim_sent_at is not None:
            if not self._claim_dismiss_sent and page is not MoonlightState.REWARD:
                self._confirmed_page = ""
                return None
            if self._claim_dismiss_sent:
                if page not in (MoonlightState.EPISODE, MoonlightState.LIST) or (
                    page is MoonlightState.EPISODE and self._has_reward_dot(screen)
                ):
                    self._confirmed_page = ""
                    return None
                self._confirm_page(state_label(page))
                # The Runner verifies close-reward before continuing business.
                return None
        if page is None:
            # 未知页面清空确认身份，不能沿用上次页面授权。
            self._confirmed_page = ""
            return None

        self.state = page
        self._confirm_page(state_label(page))

        if page is MoonlightState.ENTRY:
            return self._at_entry(screen)
        if page is MoonlightState.LIST:
            return self._at_list(screen)
        if page is MoonlightState.EPISODE:
            return self._at_episode(screen)
        if page is MoonlightState.GUIDE:
            return self._at_guide(screen)
        if page is MoonlightState.STORY:
            return self._at_story(screen)
        if page is MoonlightState.PURCHASE:
            return self._at_purchase(screen)
        if page is MoonlightState.USE_TICKET:
            return self._at_use_ticket(screen)
        if page is MoonlightState.REWARD:
            return self._at_reward(screen)
        if page is MoonlightState.CLEAR:
            return self._at_clear(screen)
        if page is MoonlightState.BATTLE:
            return None
        return None

    def preview(self, screen: np.ndarray):
        """试算一次决策，然后**把状态回滚**（主循环用它探路，不能留下副作用）。"""
        snapshot = (
            self.state,
            self.completed_cycles,
            self.watched_current,
            self.must_leave,
            self.claimed_current,
            self._reward_wait_since,
            set(self._skip_posters),
            self._current_poster,
            self._poster_signature,
            self._confirmed_page,
            self.finish_reason,
            self.has_free,
            self.free_reason,
            self._tickets_exhausted,
            self._sweep_left_done,
            self._sweep_left_steps,
        )
        try:
            action = self.next_action(screen)
            if (action is None and not self._confirmed_page
                    and self._ticket_submitted_at is None and self._claim_sent_at is None):
                raise UnknownPage("月光剧场画面未识别")
            return action, (self.state, self.completed_cycles)
        finally:
            (
                self.state,
                self.completed_cycles,
                self.watched_current,
                self.must_leave,
                self.claimed_current,
                self._reward_wait_since,
                self._skip_posters,
                self._current_poster,
                self._poster_signature,
                self._confirmed_page,
                self.finish_reason,
                self.has_free,
                self.free_reason,
                self._tickets_exhausted,
                self._sweep_left_done,
                self._sweep_left_steps,
            ) = snapshot

    # ---- 战斗观察（交给 BattleSupervisor） ----

    _AUTO_CLICK_POINT = (1690, 96)

    def original_closeout_page(self, screen: np.ndarray) -> str | None:
        if (
            not self._content_pixels or (not self.completed_cycles and self.state is not MoonlightState.FINISHED)
            or self._claim_sent_at is not None or self._ticket_submitted_at is not None
        ):
            return None
        page = self.observe_page(screen)
        if page is MoonlightState.LIST or (page is MoonlightState.EPISODE and self.claimed_current):
            return state_label(page)
        return None

    def _battle_visible(self, screen: np.ndarray) -> bool:
        return (
            battle_scene_visible_content(screen)
            if self._content_pixels else battle_scene_visible(screen)
        )

    def observe_battle(
        self,
        screen: np.ndarray,
        previous_screen: np.ndarray | None,
    ) -> BattleObservation:
        """为战斗监督提供战斗及出口证据。
        CLEAR、剧情箭头或观览按钮均可作为出口；
        仅通用战斗 HUD 成立且无剧情箭头时提供自动战斗开关坐标。
        非战斗帧保持 UNKNOWN，避免误点剧情暂停按钮。
        """
        controls = (
            observe_battle_controls_content(screen)
            if self._content_pixels else observe_battle_controls(screen)
        )
        # 字幕箭头在 ⇒ 一定不是战斗画面（战斗界面没有剧情字幕框）。
        in_battle = (
            self._battle_visible(screen)
            and self._locate(screen, "story_continue") is None
        )
        if in_battle:
            self._snapshot_battle(screen)
            auto_state = {
                BattleControls.AUTO_CONTROLS: AutoBattleState.AUTO,
                BattleControls.MANUAL_CONTROLS: AutoBattleState.MANUAL,
                BattleControls.TRANSITION: AutoBattleState.UNKNOWN,
            }[controls]
            auto_evidence = f"布局={controls.value}"
            auto_point = self._capture_point(self._scaled_point(screen, self._AUTO_CLICK_POINT))
        else:
            self._battle_sampled = False
            auto_state = AutoBattleState.UNKNOWN
            auto_evidence = "不在战斗画面（不判自动/手动、不给开关坐标）"
            auto_point = None
        # 战斗结束的判据：出现 CLEAR、回到剧情页、回到分集页。
        result_visible = any(
            self._locate(screen, key) is not None
            for key in ("battle_clear", "story_continue", "watch_button")
        )
        return BattleObservation(
            pre_battle_visible=False,
            battle_visible=in_battle,
            result_visible=result_visible,
            frame_valid=(
                valid_game_frame_content(screen)
                if self._content_pixels else valid_game_frame(screen)
            ),
            auto_state=auto_state,
            auto_evidence=auto_evidence,
            auto_point=auto_point,
            content_pixels=self._content_pixels,
        )


class MoonlightRunner(ModeRunnerBase):
    """月光剧场 Runner；主循环协议见 ``ModeRunnerBase``（本类只声明差异）。"""

    _MODE_LABEL = "月光剧场"
    _TIMEOUT_SECONDS = {
        MoonlightState.ENTRY: 45,
        MoonlightState.LIST: 45,
        MoonlightState.EPISODE: 45,
        MoonlightState.GUIDE: 30,
        # 一整集剧情可能要点几百次、跨几分钟 ⇒ 这个状态的超时要给足。
        MoonlightState.STORY: 1200,
        MoonlightState.BATTLE: 900,
        # CLEAR 有自己的动作（``advance-clear``）⇒ 这个超时只兜「点完之后画面一直
        # 认不出」的底；「停在 CLEAR 上不动」由主循环的 4 次点击判定接管。
        MoonlightState.CLEAR: 60,
        MoonlightState.REWARD: 30,
        MoonlightState.PURCHASE: 30,
        MoonlightState.USE_TICKET: 30,
        MoonlightState.FINISHED: 30,
    }
    # 战斗是剧情自动触发的（没有开战按钮）⇒ 停在战斗态且本帧无动作就交监督。
    _SETTLED_BATTLE_STATE = MoonlightState.BATTLE
    _BATTLE_ENTRY_ACTION = None
    # 认不出画面时**不要**去点屏幕中央：这条路线盲点过一次就买门票弹窗了。
    _ALLOW_UNKNOWN_SCREEN_WAKE = False
    _REQUIRE_TRANSITION_CONTRACT = True

    # CLEAR 过场的同名重试间隔（理由见 ``_action_retry_seconds``）。
    _CLEAR_RETRY_SECONDS = 2.5

    def __init__(
        self,
        machine: MoonlightStateMachine,
        runtime: Runtime,
        *,
        sleep: Callable[[float], None] = default_sleep,
        # 用户的口径是「字幕 0.5 秒点一次」⇒ 轮询就是 0.5 秒（默认 1.0 太慢）。
        poll_seconds: float = 0.5,
        recovery_gate: RecoveryGate | None = None,
        battle_supervisor: BattleSupervisor | None = None,
    ) -> None:
        super().__init__(
            machine,
            runtime,
            sleep=sleep,
            poll_seconds=poll_seconds,
            recovery_gate=recovery_gate,
        )
        # 「等橙点亮」和主循环的状态超时必须看同一块表，否则一个按真时间、一个按假时间。
        machine.set_clock(self.now)
        # 存样（没见过剧场的样张 / 战斗帧）需要诊断目录 ⇒ 把 runtime 交给状态机。
        # ⚠️ 只用于写文件，**不参与任何决策**。
        machine.runtime = runtime
        self.battle_supervisor = battle_supervisor or BattleSupervisor(
            runtime,
            self.recovery_gate,
            BattleConfig(mode="moonlight_theater", mode_label="月光剧场"),
            now=self.now,
            sleep=sleep,
            partial_ui_probe=probe_partial_battle_ui,
        )
    def _perform_action(self, action: MoonlightAction) -> None:
        if self.machine._content_pixels and action.name in ("claim-reward", "close-reward"):
            if self.runtime.dry_run:
                super()._perform_action(action)
                return
            screen = self.runtime.last_frame()
            if action.name == "claim-reward":
                if self.machine._claim_sent_at is not None:
                    raise PurchaseReceiptUnclear("观览奖励已尝试领取，等待回执，未重复领取")
                if (
                    screen is None or self.machine.observe_page(screen) is not MoonlightState.EPISODE
                    or not self.machine._has_reward_dot(screen)
                    or action.point != self.machine._capture_point(REWARD_BUTTON_POINT)
                ):
                    raise UnrecognizedScreen("观览领取按钮未获当前原图授权")
                self.machine._claim_sent_at = self.now()
            else:
                if (
                    self.machine._claim_sent_at is None or self.machine._claim_dismiss_sent
                    or screen is None or self.machine.observe_page(screen) is not MoonlightState.REWARD
                ):
                    raise PurchaseReceiptUnclear("没有本轮领取回执授权，未关闭观览奖励")
                close = self.machine._locate(screen, "reward_popup_close")
                if close is None or action.point != self.machine._capture_point(close.center):
                    raise PurchaseReceiptUnclear("观览奖励关闭控件未在当前原图确认")
                self.machine._claim_dismiss_sent = True
            try:
                super()._perform_action(action)
            except ManualStop:
                raise
            except Exception as error:
                raise PurchaseReceiptUnclear("观览奖励输入结果未明，停留现场等待核对") from error
            return
        # 双端共用已有门票的单次提交及回执等待保护。
        if action.name == "accept-ticket":
            if self.machine._ticket_submitted_at is not None:
                raise PurchaseReceiptUnclear("剧场门票使用已提交，未确认观览开始，停止等待核对")
            self.machine._ticket_submitted_at = self.now()
        super()._perform_action(action)

    def _transition_completed(self, previous_action, current_action, confirmed_page) -> bool:
        completed = super()._transition_completed(previous_action, current_action, confirmed_page)
        if completed and previous_action.name == "accept-ticket":
            self.machine._ticket_submitted_at = None
        if completed and previous_action.name == "close-reward" and self.machine._content_pixels:
            self.machine._claim_sent_at = None
            self.machine._claim_dismiss_sent = False
            self.machine.claimed_current = True
        return completed

    def _capture_frame(self) -> np.ndarray:
        claim_sent = self.machine._claim_sent_at
        try:
            # Pending claim and dismissal need the original receipt undisturbed.
            screen = (
                self.runtime.capture_unguarded() if claim_sent is not None else super()._capture_frame()
            )
        except (ManualStop, PurchaseReceiptUnclear):
            raise
        except Exception as error:
            if claim_sent is not None:
                raise PurchaseReceiptUnclear("观览奖励已尝试领取，原图回执采集失败") from error
            if self.machine._ticket_submitted_at is not None:
                raise PurchaseReceiptUnclear("剧场门票使用已提交，观览回执未明") from error
            raise
        if claim_sent is not None and self.now() - claim_sent >= self._timeout_for(MoonlightState.REWARD):
            raise PurchaseReceiptUnclear("观览奖励已尝试领取，未完成回执核对")
        submitted_at = self.machine._ticket_submitted_at
        if (
            submitted_at is not None
            and self.now() - submitted_at >= self._timeout_for(MoonlightState.USE_TICKET)
        ):
            raise PurchaseReceiptUnclear("剧场门票使用已提交，未确认观览开始")
        return screen

    # ---- 同名重复动作的两个钩子（本路线必须覆盖，理由见下）----

    def _stable_action_signature(self, preview_action: Any, outcome: Any) -> str:
        """两帧确认只认**动作族**，不认指纹后缀。

        ``advance-story`` / ``next-theater`` 的动作名带画面指纹（``名#abc123``）——
        那是给主循环那本「同名动作重复几次」的账用的（画面一变就换名字，等于
        「真的在推进」）。指纹**不能**进稳定签名：剧情页的字幕是逐字打出来的，
        两帧的指纹天然不同，签名跟着变就永远凑不齐两帧一致 ⇒ 一次都点不下去。
        """
        name = getattr(preview_action, "name", "")
        if "#" in name:
            return name.split("#", 1)[0]
        return super()._stable_action_signature(preview_action, outcome)

    def _action_retry_seconds(self, action_name: str) -> float:
        """字幕推进和 CLEAR 使用各自短重试窗口，仍遵守同名动作预算。"""
        if action_name.startswith("advance-story"):
            return self.poll_seconds
        if action_name.startswith("advance-clear"):
            return self._CLEAR_RETRY_SECONDS
        return super()._action_retry_seconds(action_name)

    def _state_label(self, state: MoonlightState) -> str:
        return state_label(state)

    def _run_committed_battle(self, *, cycle: int) -> BattleOutcome:
        outcome = self.battle_supervisor.run(
            self.machine.observe_battle,
            cycle=cycle,
        )
        if outcome is BattleOutcome.PRE_BATTLE_BUSINESS:
            self.machine.state = MoonlightState.EPISODE
            return outcome
        if outcome is not BattleOutcome.RESULT_REACHED:
            raise RuntimeError(f"月光剧场战斗出现意外结果：{outcome.value}")
        # 打完回到剧情页继续点字幕（剧情可能还在继续），状态机下一帧自己会判。
        self.machine.state = MoonlightState.STORY
        return outcome

    def route_note(self) -> str:
        """汇总本轮已记账的观览处理进度，不推断新增观览或实际领奖。"""
        if self.runtime.dry_run:
            return ""
        acts = self.machine.completed_cycles
        if not acts:
            return "本轮未记入观览处理进度"
        return f"本轮观览处理记账 {acts} 幕"

    def _log_cycle_completed(self) -> None:
        self.runtime.log(
            f"模式=月光剧场 观览处理记账=第 {self.machine.completed_cycles} 幕"
        )

    # ---- 收尾：先把剧情推完，再回家 ----

    #: 收尾推剧情的上限（每 ``poll_seconds`` 点一次，120 次 ≈ 1 分钟）。
    #: 不能给太大：收尾阶段用户可能已经在等着了；也不能太小：一集剧情要几百次点击。
    _LEAVE_STORY_MAX_CLICKS = 120

    def _close_out(self) -> None:
        """正常收尾时先保护待确认门票回执，再尝试退出不可跳过的剧情页。
        异常收尾由主入口的失败处理负责。
        """
        if self.machine._ticket_submitted_at is not None:
            raise PurchaseReceiptUnclear("剧场门票使用已提交，收尾前仍未确认观览开始")
        if self.machine._claim_sent_at is not None:
            raise PurchaseReceiptUnclear("观览奖励回执未完成核对，未执行回大厅")
        try:
            self._leave_story_before_home()
        except Exception as error:  # noqa: BLE001 —— 收尾绝不能再抛
            self.runtime.log(
                f"模式={self._MODE_LABEL} 收尾前离开剧情页失败="
                f"{type(error).__name__}: {error} 处理=照常尝试回家"
            )
        super()._close_out()

    def _leave_story_before_home(self) -> None:
        """在剧情页上就把字幕点完（有界），离开后立刻返回。

        ⚠️ 前进条件只认 ``advance-story``：收尾阶段**绝不**在这里点别的动作
        （尤其「进行观览」，那会花掉额度；以及任何门票弹窗上的按钮）。
        """
        if self.machine.state is not MoonlightState.STORY:
            return
        for _ in range(self._LEAVE_STORY_MAX_CLICKS):
            screen = self.runtime.capture()
            if self.machine.observe_page(screen) is not MoonlightState.STORY:
                return
            action = self.machine.next_action(screen)
            if action is None or not action.name.startswith("advance-story"):
                return
            self.runtime.click(action.point, action.name, **coordinate_kwargs(action))
            self.sleep(self.poll_seconds)
        self.runtime.log(
            f"模式={self._MODE_LABEL} 收尾前推剧情 达到上限="
            f"{self._LEAVE_STORY_MAX_CLICKS}次，放弃继续推"
        )
