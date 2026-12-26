from dataclasses import dataclass
from enum import Enum
from time import monotonic, sleep as default_sleep
from typing import Callable, NoReturn

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.runtime import Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.core.supervisor import StableObservation, meaningful_change


class AutoBattleState(Enum):
    AUTO = "auto"
    MANUAL = "manual"
    UNKNOWN = "unknown"


class BattleUiPresence(Enum):
    """Independent known UI observation; no claim about arbitrary scene pixels."""

    PRESENT = "present"
    NOT_RECOGNIZED = "not_recognized"
    UNAVAILABLE = "unavailable"


class BattleScreenState(Enum):
    RECOGNIZED = "recognized"
    INVALID = "invalid"
    UNRECOGNIZED = "unrecognized"
    PARTIAL_UI = "partial_ui"
    SKILL_ANIMATION_OBSERVATION = "skill_animation_observation"


class BattleOutcome(Enum):
    RESULT_REACHED = "result_reached"
    PRE_BATTLE_BUSINESS = "pre_battle_business"


@dataclass(frozen=True)
class BattleObservation:
    pre_battle_visible: bool
    battle_visible: bool
    result_visible: bool
    frame_valid: bool
    auto_state: AutoBattleState
    auto_point: tuple[int, int] | None = None
    business_progress: bool = False
    allowed_action: tuple[str, tuple[int, int]] | None = None
    pre_battle_business_visible: bool = False
    # 「这一帧凭什么判定自动/手动」的人话说明（例如「布局=transition 自动关图标=0.9321」）。
    # 只在真的要拨自动开关时写进日志——排查「自动被反复关掉」时，这一行就是全部线索。
    auto_evidence: str = ""


@dataclass(frozen=True)
class BattleConfig:
    mode: str
    mode_label: str = ""
    poll_seconds: float = 1.0
    entry_absolute_seconds: float = 120
    no_activity_seconds: float = 180
    no_business_progress_seconds: float = 900
    absolute_seconds: float = 900
    unrecognized_seconds: float = 45
    # 未识别但画面持续变化时的有界容忍时长；0 表示不启用。
    # 静止未识别仍受 unrecognized_seconds 约束；启用后持续运动也受本时限限制，
    # 不与 entry_absolute_seconds 重复争抢结论。不能仅凭画面变化认定进入战斗。
    unrecognized_motion_grace_seconds: float = 0.0
    black_seconds: float = 45
    allowed_action_retry_seconds: float = 3
    allowed_action_failure_seconds: float = 15
    # 由监督器代点的开战动作名（狗粮 ``start_battle``、主线与支线 ``start_mission``）。
    # None = 这条路线的 allowed_action 里没有开战输入。只比较**实际点击的动作名**：
    # 快速页的 ``switch-to-normal-battle`` 虽由监督器点，却不是开战；按路线级布尔
    # 一刀切可能把切换后的残留确认框误当成开战授权。
    # 只有真的点下这个名字的那一刻才创建开战授权。
    battle_start_action_name: str | None = None
    heartbeat_seconds: float = 30
    # 一场战斗里「自动开关点开之后又被关掉」最多容忍几次。超过就判定是游戏侧行为，
    # 不再拨开关（继续监督到结算），免得整场都在自动/手动之间来回跳。
    auto_recovery_limit: int = 3
    # 「判成手动、但又给不出开关坐标」最多容忍几秒。
    # ⚠️ 这不是「等游戏自己想通」的宽容值，而是给**判据抖动**留的复原窗口：
    # 布局判据与图标判据各自都会在真假之间跳（见下面 auto_point is None 分支的注释），
    # 单帧判成手动且图标恰好没认出来，是**正常波动**，不该当场判死刑。
    auto_point_grace_seconds: float = 12.0
    # 拨完自动开关后，**未确认自动开启前**不允许再拨下一次的最短等待窗口。
    #
    # ⚠️ 这不是「游戏自己想通」的宽容值，而是点击后观察目标（右下四格底座）
    # 的时间。实跑统计见 runtime_logs/_auto_confirm_gaps.txt：1215 次点击后
    # 确认自动开启最长 13 秒、P99 11 秒；旧代码只等 3 秒冷却，于是 11-26
    # 12:58:05 → 12:58:10、11-11 08:00:17 → 08:00:22 都在目标未确认时又拨
    # 一下，把可能已经拨开的自动战斗又拨回手动。15 秒覆盖全部成功样本。
    # 超过窗口仍只见 MANUAL 才按「来源仍在、目标未到」的契约重试。
    auto_confirm_wait_seconds: float = 15.0
    # 四次自动开关输入耗尽后只停止追加输入；不复用战斗内跳过的失败时限。
    auto_action_failure_seconds: float = 15.0


BattleObserver = Callable[[np.ndarray, np.ndarray | None], BattleObservation]


def _valid_rgb_values(
    content: np.ndarray, *, black_values: int = 0, exact_roi: Callable[[], np.ndarray] | None = None,
) -> bool:
    count = content.size + black_values
    if not count:
        return False
    total = int(sum(cv2.sumElems(content)))
    if total < 3 * count:
        return False
    squares = int(cv2.norm(content, cv2.NORM_L2SQR))
    variance_margin = squares * count - total**2 - 25 * count**2
    # Near the cutoff preserve NumPy's decision and its original sample shape.
    if abs(variance_margin) > 1e-10 * count**2:
        return variance_margin > 0
    return float(np.std(content if exact_roi is None else exact_roi())) >= 5.0


def valid_game_frame(screen: np.ndarray) -> bool:
    top, right = round(screen.shape[0] * 0.05), round(screen.shape[1] * 0.97)
    if (type(screen) is np.ndarray and screen.dtype == np.uint8
            and screen.shape == (*frame_geometry.REFERENCE_SIZE[::-1], 3)
            and not screen[top:, frame_geometry.RENDER_SIZE[0]:right].any()):
        # Check only the former padding actually included in the validity sample.
        # Historical frames with real pixels in this band keep their exact old path.
        return valid_game_frame_content(frame_geometry.render_view(screen))
    content = screen[top:, :right]
    if (
        type(content) is np.ndarray
        and content.dtype == np.uint8
        and content.ndim == 3
        and content.shape[2] == 3
    ):
        return _valid_rgb_values(content)
    return float(np.mean(content)) >= 3.0 and float(np.std(content)) >= 5.0


def valid_game_frame_content(render: np.ndarray) -> bool:
    """Evaluate the same physical sample and thresholds directly from raw RGB."""
    frame_geometry.require_render_frame(render)
    ref_w, ref_h = frame_geometry.REFERENCE_SIZE
    top, right = round(ref_h * 0.05), round(ref_w * 0.97)
    point = frame_geometry.to_render_point((0, top))
    if point is None:
        raise RuntimeError("game validity region must start in content")
    render_y = point[1]
    pixels = render[render_y:, :right]
    missing = (ref_h - top) * right * 3 - pixels.size

    def exact_roi() -> np.ndarray:
        roi = frame_geometry.render_roi_for_legacy_region(render, (0, top, right, ref_h - top))
        if roi is None:
            raise RuntimeError("game validity region must intersect content")
        return roi.pixels

    return _valid_rgb_values(pixels, black_values=missing, exact_roi=exact_roi)


class BattleSupervisor:
    def __init__(
        self,
        runtime: Runtime,
        gate: RecoveryGate,
        config: BattleConfig,
        *,
        now: Callable[[], float] = monotonic,
        sleep: Callable[[float], None] = default_sleep,
        partial_ui_probe: Callable[[np.ndarray, bool], BattleUiPresence] | None = None,
    ) -> None:
        self.partial_ui_probe = partial_ui_probe
        self.runtime = runtime
        self.gate = gate
        self.config = config
        self.label = config.mode_label or config.mode
        self.now = now
        self.sleep = sleep

    def _screen_state(
        self, screen: np.ndarray, observation: BattleObservation, *,
        entry_confirmed: bool, recognized: bool, moving: bool,
    ) -> BattleScreenState:
        if not observation.frame_valid:
            return BattleScreenState.INVALID
        if recognized:
            return BattleScreenState.RECOGNIZED
        # A committed start click grants popup ownership, not proof of entry.
        # Only the supervisor's confirmed battle establishes the context.
        if (
            not entry_confirmed or self.partial_ui_probe is None or not moving
            or observation.auto_state is not AutoBattleState.UNKNOWN
            or observation.auto_point is not None
        ):
            return BattleScreenState.UNRECOGNIZED
        presence = self.partial_ui_probe(
            screen, getattr(self.runtime, "raw_landscape_capture", False) is True,
        )
        if presence is BattleUiPresence.PRESENT:
            return BattleScreenState.PARTIAL_UI
        if presence is BattleUiPresence.NOT_RECOGNIZED:
            return BattleScreenState.SKILL_ANIMATION_OBSERVATION
        return BattleScreenState.UNRECOGNIZED

    def _click(self, point: tuple[int, int], action: str) -> None:
        """Send original-frame battle actions through the explicit content interface."""
        if getattr(self.runtime, "raw_landscape_capture", False) is not True:
            self.runtime.click(point, action)
            return
        content_point = frame_geometry.to_render_point(point)
        if content_point is None:
            raise SceneEvidenceUnconfirmed(f"战斗动作点落在原图之外，未发出输入：{action}")
        self.runtime.click(content_point, action, content_pixels=True)

    def _fail(self, label: str, message: str, screen: np.ndarray) -> NoReturn:
        """记录诊断并抛出异常；NoReturn 表明调用点在此终止，
        供类型检查器确认后续代码的非空条件。
        """
        path = (
            self.runtime.save_diagnostic(label, screen)
            if self.runtime.diagnostic_dir is not None
            else "not-configured"
        )
        self.runtime.log(
            f"模式={self.label} 阶段=战斗 状态=安全停止 "
            f"原因={message} 诊断={path}"
        )
        raise RuntimeError(f"{message}；诊断={path}")

    def run(self, observe: BattleObserver, *, cycle: int) -> BattleOutcome:
        self.gate.lock(mode=self.config.mode, cycle=cycle)
        started = active_at = business_at = heartbeat = self.now()
        invalid_since = black_since = None
        # 「认不出但画面在动」的起始时刻（只在启用 motion grace 的路线里用）。
        motion_unrecognized_since: float | None = None
        previous = None
        auto_clicks = 0
        auto_clicked_at: float | None = None
        auto_source_gone_logged = False
        # 「已点击、目标自动战斗尚未连续两帧确认」的等待状态只记一次日志；
        # 在这段窗口里，即便又读到 MANUAL 也不许重复拨开关。
        auto_confirm_wait_logged = False
        auto_recoveries = 0
        auto_interference_stopped = False
        auto_interference_logged = False
        auto_clicks_exhausted_logged = False
        # 「判成手动、但图标没给出坐标」的起始时刻与「已记过一次日志」标记。
        # 判据抖回来就一起清掉（见 auto_point is None 分支）。
        auto_point_missing_since: float | None = None
        auto_point_missing_logged = False
        last_allowed_action = None
        allowed_action_clicks = 0
        allowed_action_clicked_at: float | None = None
        entry_confirmed = False
        screen_state = BattleScreenState.UNRECOGNIZED
        auto_confirmed = False
        business_pending_logged = False
        battle_stable = StableObservation(required=2)
        auto_stable = StableObservation(required=2)
        allowed_stable = StableObservation(required=2)
        business_stable = StableObservation(required=2)
        result_stable = StableObservation(required=2)
        try:
            while True:
                screen = self.runtime.capture()
                if self.runtime.diagnostic_dir is not None:
                    self.runtime.save_current_frame(screen)
                observation = observe(screen, previous)
                current = self.now()

                result_pending = observation.result_visible
                result_signature = "result" if result_pending else "other"
                if (
                    result_stable.update(result_signature)
                    and result_pending
                ):
                    self.runtime.log(
                        f"模式={self.label} 轮次={cycle} 阶段=结算 状态=已确认"
                    )
                    return BattleOutcome.RESULT_REACHED

                business_visible = observation.pre_battle_business_visible and not result_pending
                business_signature = "business" if business_visible else "other"
                business_confirmed = business_stable.update(business_signature)
                business_pending = (
                    business_visible and not entry_confirmed
                )
                if business_confirmed and business_pending:
                    self.runtime.log(
                        f"模式={self.label} 轮次={cycle} "
                        "阶段=战前 状态=交还业务处理"
                    )
                    return BattleOutcome.PRE_BATTLE_BUSINESS
                if business_pending:
                    if not business_pending_logged:
                        self.runtime.log(
                            f"模式={self.label} 轮次={cycle} 阶段=战前 "
                            "状态=业务弹窗首帧已识别 动作=冻结背景操作 "
                            "等待=连续2帧确认"
                        )
                        business_pending_logged = True
                    allowed_stable.reset()
                    last_allowed_action = None
                    allowed_action_clicks = 0
                    allowed_action_clicked_at = None
                else:
                    business_pending_logged = False
                effective_allowed_action = (
                    None if business_pending or result_pending else observation.allowed_action
                )

                # 只有战斗 HUD 可确认进入战斗；剧情切帧或缺少战前控件不构成证据。
                entered = (
                    observation.battle_visible
                    and observation.frame_valid
                    and not result_pending
                    and not business_visible
                )
                if (
                    battle_stable.update("battle" if entered else "other")
                    and entered
                    and not entry_confirmed
                ):
                    entry_confirmed = True
                    if last_allowed_action is not None:
                        self.runtime.log(
                            f"模式={self.label} 轮次={cycle} "
                            f"阶段=战前 转场确认 动作={last_allowed_action[0]} "
                            "目标=战斗"
                        )
                    self.runtime.log(
                        f"模式={self.label} 轮次={cycle} "
                        "阶段=战斗 状态=已进入"
                    )

                moving = meaningful_change(previous, screen)
                if moving:
                    active_at = current
                if observation.business_progress:
                    business_at = current

                if not observation.frame_valid:
                    black_since = current if black_since is None else black_since
                    if current - black_since >= self.config.black_seconds:
                        self._fail(
                            "battle_black_timeout", "战斗画面持续黑屏超时", screen
                        )
                else:
                    black_since = None

                recognized = (
                    observation.pre_battle_visible
                    or observation.battle_visible
                    or observation.result_visible
                    or observation.allowed_action is not None
                    or observation.pre_battle_business_visible
                )
                current_state = self._screen_state(
                    screen, observation, entry_confirmed=entry_confirmed, recognized=recognized, moving=moving,
                )
                if current_state is not screen_state:
                    if current_state is BattleScreenState.SKILL_ANIMATION_OBSERVATION:
                        self.runtime.log(
                            f"模式={self.label} 轮次={cycle} 阶段=战斗 "
                            "状态=技能演示观察 依据=已确认战斗、有效相邻画面有变化、未识别已知战斗UI "
                            "处理=只等待"
                        )
                    elif current_state is BattleScreenState.PARTIAL_UI:
                        self.runtime.log(
                            f"模式={self.label} 轮次={cycle} 阶段=战斗 "
                            "状态=部分战斗UI可见 处理=只等待完整判据"
                        )
                    screen_state = current_state

                # All three unconfirmed states share the existing bounded wait
                # budget. An animation candidate neither proves progress nor
                # resets the watchdog or authorizes input.
                if screen_state in (
                    BattleScreenState.UNRECOGNIZED,
                    BattleScreenState.PARTIAL_UI,
                    BattleScreenState.SKILL_ANIMATION_OBSERVATION,
                ):
                    if (
                        self.config.unrecognized_motion_grace_seconds > 0
                        and moving
                    ):
                        # 未识别界面且检测到画面变化时，使用独立等待预算。
                        # 记录起始时刻，用独立的「画面一直在动却一直认不出」上限收场。
                        invalid_since = None
                        motion_unrecognized_since = (
                            current
                            if motion_unrecognized_since is None
                            else motion_unrecognized_since
                        )
                        if (
                            current - motion_unrecognized_since
                            >= self.config.unrecognized_motion_grace_seconds
                        ):
                            self._fail(
                                "scene_unrecognized",
                                "画面持续变化但长时间无可识别界面",
                                screen,
                            )
                    else:
                        motion_unrecognized_since = None
                        invalid_since = (
                            current if invalid_since is None else invalid_since
                        )
                        if current - invalid_since >= self.config.unrecognized_seconds:
                            self._fail(
                                "battle_unrecognized",
                                "战斗画面持续无法识别超时",
                                screen,
                            )
                else:
                    invalid_since = None
                    motion_unrecognized_since = None

                # Missing HUD prevents auto input, even if an isolated icon
                # appeared. Result and business overlays also freeze auto input.
                # Resume with fresh, consecutive HUD evidence.
                if not entered:
                    auto_stable.reset()
                    auto_point_missing_since = None
                    auto_point_missing_logged = False
                stable_auto = entered and auto_stable.update(observation.auto_state.value)
                allowed_signature = (
                    "none"
                    if effective_allowed_action is None
                    else (
                        f"{effective_allowed_action[0]}:"
                        f"{effective_allowed_action[1]}"
                    )
                )
                allowed_confirmed = allowed_stable.update(allowed_signature)
                if (
                    effective_allowed_action is not None
                    and effective_allowed_action != last_allowed_action
                ):
                    if last_allowed_action is not None:
                        self.runtime.log(
                            f"模式={self.label} 轮次={cycle} "
                            f"阶段=战前 转场确认 动作={last_allowed_action[0]} "
                            f"目标动作={effective_allowed_action[0]}"
                        )
                    last_allowed_action = effective_allowed_action
                    allowed_action_clicks = 0
                    allowed_action_clicked_at = None
                if allowed_confirmed and effective_allowed_action is not None:
                    action_name, action_point = effective_allowed_action
                    since_click = (
                        None
                        if allowed_action_clicked_at is None
                        else current - allowed_action_clicked_at
                    )
                    should_click = (
                        allowed_action_clicked_at is None
                        or (
                            allowed_action_clicks < 4
                            and since_click is not None
                            and since_click >= self.config.allowed_action_retry_seconds
                        )
                    )
                    if should_click:
                        allowed_action_clicks += 1
                        phase = "战斗" if entry_confirmed else "战前"
                        self.runtime.log(
                            f"模式={self.label} 轮次={cycle} "
                            f"阶段={phase} 动作={action_name} "
                            f"尝试={allowed_action_clicks}/4"
                        )
                        # 授权开在**真正输入**这里，不是刚认出候选动作/刚移交时：
                        # 只认确切的开战动作名，切换模式 / 跳过 / 战斗指南都不开窗。
                        battle_start = self.config.battle_start_action_name
                        if battle_start is not None and action_name == battle_start:
                            note = getattr(
                                self.runtime, "note_battle_entry_committed", None
                            )
                            if callable(note):
                                note(True)
                        self._click(action_point, action_name)
                        allowed_action_clicked_at = current
                        business_at = current
                    elif (
                        allowed_action_clicks >= 4
                        and since_click is not None
                        and since_click >= self.config.allowed_action_failure_seconds
                    ):
                        self._fail(
                            f"allowed_action_{action_name}_failed",
                            f"允许动作 {action_name} 点击4次后画面未推进",
                            screen,
                        )

                if (
                    stable_auto
                    and observation.auto_state is AutoBattleState.MANUAL
                ):
                    # 布局判据与开关定位可能独立波动；手动状态没有可信坐标时不点击。
                    # 月塔暗色底座及背景会影响匹配，须在 auto_point_grace_seconds 内等待
                    # 可定位的开关或自动状态；超时才失败，与无进展超时独立计时。
                    if observation.auto_point is None:
                        if auto_point_missing_since is None:
                            auto_point_missing_since = current
                        waited = current - auto_point_missing_since
                        if waited >= self.config.auto_point_grace_seconds:
                            self._fail(
                                "auto_point_missing",
                                "手动战斗状态下缺少自动开关坐标",
                                screen,
                            )
                        if not auto_point_missing_logged:
                            auto_point_missing_logged = True
                            self.runtime.log(
                                f"模式={self.label} 轮次={cycle} 阶段=战斗 "
                                f"状态=手动但缺开关坐标 处理=等判据抖回来 "
                                f"已等={waited:.0f}秒 上限={self.config.auto_point_grace_seconds:.0f}秒 "
                                f"证据={observation.auto_evidence or '未标注'}"
                            )
                        # ⚠️ 这里**不能** `continue`：循环末尾的
                        # `self.sleep(self.config.poll_seconds)` 会被跳过，
                        # 变成**每秒成百上千次截图**的忙循环 —— 比原 bug 更糟。
                        # 用 `if/else` 包住下面整块，让 sleep 照常执行。
                    else:
                        auto_point_missing_since = None
                        auto_point_missing_logged = False
                    if observation.auto_point is not None:
                        auto_confirmed = False
                        if (
                            auto_interference_stopped
                            and not auto_interference_logged
                        ):
                            # 本场已经反复出现「点开 → 又被关掉」：再拨下去只是来回跳。
                            # 停手，交给下面的无进展看门狗兜底，日志留一行说明为什么停手。
                            auto_interference_logged = True
                            self.runtime.log(
                                f"模式={self.label} 轮次={cycle} 阶段=战斗 "
                                f"状态=识别到自动战斗关闭 "
                                f"此前开启确认次数={auto_recoveries} "
                                "处理=停止操作自动开关，继续监督本场战斗 "
                                f"证据={observation.auto_evidence or '未标注'}"
                            )
                        since_auto_click = (
                            None
                            if auto_clicked_at is None
                            else current - auto_clicked_at
                        )
                        # 点击后到目标确认之间，MANUAL 再出现也不算「新一轮来源」：
                        # 入场演出/敌人回合会把右下四格底座盖住，此时右上图标仍可能
                        # 擦着阈值命中，旧代码据此再拨一下，把刚拨开的自动又拨回去。
                        # 按 TRANSITION_CONTRACTS「来源已离开、目标未稳定 ⇒ 只等待」，
                        # 先等满有界确认窗口；窗口内只记日志，不动手。
                        confirm_waiting = (
                            auto_clicked_at is not None
                            and not auto_confirmed
                            and since_auto_click is not None
                            and since_auto_click
                            < self.config.auto_confirm_wait_seconds
                        )
                        should_click_auto = (
                            not auto_interference_stopped
                            and not confirm_waiting
                            and (
                                auto_clicked_at is None
                                or (
                                    auto_clicks < 4
                                    and since_auto_click is not None
                                    and since_auto_click
                                    >= self.config.allowed_action_retry_seconds
                                )
                            )
                        )
                        if should_click_auto:
                            auto_clicks += 1
                            self.runtime.log(
                                f"模式={self.label} 轮次={cycle} "
                                f"阶段=战斗 动作=开启自动战斗 "
                                f"尝试={auto_clicks}/4 依据=自动关闭来源连续=2 "
                                f"证据={observation.auto_evidence or '未标注'}"
                            )
                            self._click(
                                observation.auto_point, "enable-auto-battle"
                            )
                            auto_clicked_at = current
                            auto_source_gone_logged = False
                            auto_confirm_wait_logged = False
                            auto_stable.reset()
                        elif confirm_waiting:
                            if not auto_confirm_wait_logged:
                                auto_confirm_wait_logged = True
                                source_state = (
                                    "自动关闭已离开"
                                    if auto_source_gone_logged
                                    else "自动关闭仍在"
                                )
                                self.runtime.log(
                                    f"模式={self.label} 轮次={cycle} 阶段=战斗 "
                                    f"等待确认=自动战斗 来源={source_state} "
                                    "目标=人物头像待确认 "
                                    f"已等={since_auto_click:.0f}秒 "
                                    f"上限={self.config.auto_confirm_wait_seconds:.0f}秒 "
                                    "处理=不重复拨开关 "
                                    f"证据={observation.auto_evidence or '未标注'}"
                                )
                        elif (
                            auto_clicks >= 4
                            and since_auto_click is not None
                            and since_auto_click
                            >= self.config.auto_action_failure_seconds
                        ):
                            # 4 次拨不动：与「自动战斗反复被关闭」同一口径 —— 停手、
                            # 不再拨，继续监督本场战斗，由无进展 / 绝对超时看门狗兜底。
                            # 开关未确认不等于战斗失败，也不能冒充自动已开启。
                            auto_interference_stopped = True
                            auto_interference_logged = True
                            if not auto_clicks_exhausted_logged:
                                auto_clicks_exhausted_logged = True
                                self.runtime.log(
                                    f"模式={self.label} 轮次={cycle} 阶段=战斗 "
                                    "状态=自动开关连点4次未确认 处理=停手继续监督 "
                                    f"证据={observation.auto_evidence or '未标注'}"
                                )
                elif (
                    stable_auto
                    and observation.auto_state is AutoBattleState.AUTO
                ):
                    if auto_clicked_at is not None:
                        # 上一次是我们拨开的，现在确认自动已开启 ⇒ 这次「补开」有效。
                        # 本场开启确认次数达到上限后停止操作自动开关。
                        auto_recoveries += 1
                        if auto_recoveries >= self.config.auto_recovery_limit:
                            auto_interference_stopped = True
                    auto_clicks = 0
                    auto_clicked_at = None
                    auto_source_gone_logged = False
                    auto_confirm_wait_logged = False
                    if not auto_confirmed:
                        auto_confirmed = True
                        self.runtime.log(
                            f"模式={self.label} 轮次={cycle} "
                            "阶段=战斗 状态=自动战斗已开启"
                        )
                elif (
                    not result_pending
                    and observation.auto_state is AutoBattleState.UNKNOWN
                    and auto_clicked_at is not None
                    and not auto_confirmed
                    and not auto_source_gone_logged
                ):
                    auto_source_gone_logged = True
                    self.runtime.log(
                        f"模式={self.label} 轮次={cycle} 阶段=战斗 "
                        "等待确认=自动战斗 来源=自动关闭已离开 "
                        "目标=人物头像待确认"
                    )
                if (
                    not entry_confirmed
                    # 启用 motion grace 的路线改用「画面一直在动却认不出」收场，
                    # 不再由「战斗进入未能确认」抢答（同一个现场两套超时只会让
                    # 报错名字取决于判定顺序，排查时毫无意义）。
                    and self.config.unrecognized_motion_grace_seconds <= 0
                    and current - started >= self.config.entry_absolute_seconds
                ):
                    self._fail(
                        "battle_entry_timeout",
                        "战斗进入未能确认",
                        screen,
                    )
                if current - active_at >= self.config.no_activity_seconds:
                    self._fail(
                        "battle_no_activity",
                        "战斗画面无变化超时",
                        screen,
                    )
                if (
                    current - business_at
                    >= self.config.no_business_progress_seconds
                ):
                    self._fail(
                        "battle_no_business_progress",
                        "战斗业务无进展超时",
                        screen,
                    )
                if current - started >= self.config.absolute_seconds:
                    self._fail(
                        "battle_absolute_timeout",
                        "战斗绝对超时",
                        screen,
                    )
                if current - heartbeat >= self.config.heartbeat_seconds:
                    self.runtime.log(
                        f"模式={self.label} 轮次={cycle} "
                        "阶段=战斗 状态=心跳 "
                        f"已耗时={current - started:.0f}秒 "
                        f"距上次画面变化={current - active_at:.0f}秒 "
                        f"距上次业务进展={current - business_at:.0f}秒"
                    )
                    heartbeat = current

                previous = screen
                self.sleep(self.config.poll_seconds)
        finally:
            self.gate.unlock()
