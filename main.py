import argparse
import functools
import json
import os
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

import numpy as np

from auto_game_unified.core import frame_geometry, telemetry_poc
from auto_game_unified.core.account import set_current
from auto_game_unified.core.countdown import (
    recent_reading_note,
    save_countdown,
    save_ended,
)
from auto_game_unified.core.data_paths import data_root
from auto_game_unified.core.failure_history import (
    DISABLED_SESSION, FAILURE_WINDOW_ENV, FailureHistory, UNKNOWN_POPUP_ARCHIVE,
)
from auto_game_unified.core.diagnostic_spool import create_session
from auto_game_unified.core.matcher import configure_overseas_text, find_template, load_template, overseas_text_enabled
from auto_game_unified.core.emulator_adb import REGION_OVERSEAS, region_for_package
from auto_game_unified.core.vision_session import current_tracker, route_vision_execution, vision_execution
from auto_game_unified.core.hotkey import WindowsPStopHotkey
from auto_game_unified.core.qqbot import send_qqbot_c2c
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.run_events import (
    RESULT_PREFIX, STARTED, SUMMARY_PREFIX, elapsed_units_line, progress_line, units_line,
)
from auto_game_unified.core.recognition_trace import trace_reference_window
from auto_game_unified.core.runtime import ManualStop, PurchaseReceiptUnclear, Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.core.window import Epic7Window
from auto_game_unified.core.pc_window import (
    PC_INPUT_ENV,
    PC_INPUT_BACKGROUND,
    PC_INPUT_MODES,
    Epic7PcWindow,
)
from auto_game_unified.desktop.catalog import PRODUCT_VERSION
from auto_game_unified.games.epic7.account_profile import read_account, read_account_content
from auto_game_unified.games.epic7.shared_text import prepare_literal_ocr
from auto_game_unified.games.epic7.daily_tasks import (
    DAILY_TASKS,
    DailyOutcome,
    DailyReport,
    capture_interrupted_player_cycles,
    interrupted_player_cycles,
    run_daily_tasks,
)
from auto_game_unified.games.epic7.finish_home import _assert_finish_home_declared
from auto_game_unified.games.epic7.public_flow_verification import (
    assert_public_flow_verification_declared,
)
from auto_game_unified.games.epic7.template_paths import (
    resolve_template_dir,
    validate_production_resources,
)
from auto_game_unified.games.epic7.route_metadata import (
    assert_route_metadata_consistent,
)
from auto_game_unified.games.epic7.modes import (
    MODE_LABELS as MODE_LABELS,
    MODE_SPECS,
    OFFLINE_ROUTES,
    ModeSpec,
    ResumePoint,
    ResumeProbe,
    get_mode,
)
from auto_game_unified.games.epic7.navigation import Epic7Navigator, build_navigation_templates
from auto_game_unified.games.epic7.side_story import build_side_story_machine
from auto_game_unified.games.epic7.global_popups import (
    Epic7GlobalPopupGuard,
    SharedNoticeCloseUnconfirmed,
    load_account_level_up_templates,
    load_smith_upgrade_templates,
    load_account_rank_up_templates,
    load_arena_rank_reward_templates,
    load_battle_record_templates,
    load_weekly_rank_start_templates,
    load_weekly_rank_select_templates,
    load_friend_request_templates,
    load_friendship_points_templates,
    load_gift_claim_templates,
    load_gift_support_templates,
    load_intimacy_level_up_templates,
    load_knights_growth_rank_templates,
    load_knights_signin_templates,
    load_knights_weekly_reward_templates,
    load_uncontrollable_templates,
    load_tutorial_skip_templates,
    load_tutorial_unlock_templates,
    load_date_change_templates,
    load_battle_start_confirm_templates,
    load_knights_activity_templates,
    load_equipment_bag_full_templates,
    load_login_reward_templates,
    load_network_reconnect_templates,
    load_pet_gift_templates,
    load_reward_notice_templates,
    load_side_story_notice_templates,
    load_web_network_error_templates,
    load_worldboss_support_reward_templates,
)
# 「解锁缘分」弹窗扩展：判据与模板集中在这个模块，双端都注入
# （PC 模板在 global/pc/，模拟器模板在 global/，由 TemplateDir 自动分流）。
from auto_game_unified.games.epic7.global_popups_pc import install_pc_only_popups


ROOT = Path(__file__).resolve().parent
# 运行产物（日志、诊断）的根目录。源码运行时与 ROOT 是同一个目录；
# 打包安装后变成 %LOCALAPPDATA%\ArkyAssistant（安装目录只读，写不进去）。
# 规则见 core/data_paths.py。
DATA_ROOT = data_root()
# 路线中文名统一从 ``modes.MODE_SPECS`` 派生。


@dataclass(frozen=True)
class RunResult:
    completed_cycles: int
    resource_exhausted: bool = False
    # 只有竞技场会给：一行「胜 2 / 负 1」的战绩文案；别的路线留 None，通知里就不显示。
    outcome_summary: str | None = None
    # 路线自己那句结果（竞技场以外的收获说明，如「买到 5 张书签…」「打了 2 场」）。
    # 由各 Runner 的 route_note() 提供，没有就留 None；只给每日任务结算用。
    note: str | None = None
    closeout_warning: str | None = None
    stopped_during_closeout: bool = False
    closeout_aborted: bool = False
    # 资源退出（退出码 2）的可信业务事实：这是自然终点还是资源限制、缺的到底是什么。
    # 每日汇总据此把自然终点写成「完成」、把资源限制写成「未完成」，不猜日志中文。
    natural_end: bool = False
    resource_reason: str | None = None


def _reported_cycles(runner: object, completed: int) -> int:
    """返回对外展示的实际完成量，默认沿用 completed。

    另有实际场次计数的 Runner 可通过 reported_cycles(completed) 提供展示值。
    """
    hook = getattr(runner, "reported_cycles", None)
    if callable(hook):
        measured = hook(completed)
        if isinstance(measured, int):
            return measured
    return completed


def _elapsed_seconds(started_at: float) -> int:
    return max(0, round(time.monotonic() - started_at))


def _notify_live(*, live: bool, report: DailyReport) -> None:
    """单路线通知复用同一份玩家结果，不发送技术诊断。"""
    if not live:
        return

    (outcome,) = report.outcomes
    try:
        send_qqbot_c2c(
            f"第七史诗：{outcome.label}运行结果",
            report.notification_text(),
        )
    except Exception as notification_error:
        print(f"QQ 通知失败：{type(notification_error).__name__}", flush=True)


def _make_stop_requested(
    dry_run: bool, stop_file: Path | None
) -> Callable[[], bool] | None:
    """返回「用户要不要停」的判定函数；干跑不装热键，返回 ``None``。"""
    if dry_run:
        return None
    stop_hotkey = WindowsPStopHotkey()

    def stop_requested() -> bool:
        return bool(
            stop_hotkey.pressed()
            or (stop_file is not None and stop_file.exists())
        )

    return stop_requested


def _run_offline_probe(seconds: float, stop_file: Path | None) -> int:
    """打包验证专用：只观察停止信号，不截图、不点击、不装配任何路线。

    它走的是 worker 子进程的真实 CLI（``entry.py --worker`` → 本函数），停止判定
    与实跑共用 ``_make_stop_requested``。因此「收到 stop.signal → 退出 130」与
    运行时同一条通道，而这条路径**永远不会**打开游戏窗口或发输入。
    """
    stop_requested = _make_stop_requested(False, stop_file)
    assert stop_requested is not None
    deadline = time.monotonic() + max(seconds, 0.0)
    print(f"离线探针：不截图不点击，最长等待 {seconds:g} 秒", flush=True)
    while time.monotonic() < deadline:
        if stop_requested():
            print("离线探针：收到停止请求，退出码 130", flush=True)
            return 130
        time.sleep(0.05)
    print("离线探针：正常结束", flush=True)
    return 0


def _build_runtime(
    mode: str,
    dry_run: bool,
    window_backend: str = "emulator",
    stop_file: Path | None = None,
    *,
    raw_landscape_capture: bool = True,
    capture_trial_active: Callable[[], bool] | None = None,
) -> Runtime:
    if raw_landscape_capture is not True:
        raise ValueError("实时运行只支持游戏原图；旧画布仅用于离线回放")
    calibration = None
    route_spec = MODE_SPECS.get(mode)
    stove_only = route_spec is not None and route_spec.stove_zh_only
    if stove_only and window_backend != "pc":
        raise RuntimeError("本任务仅支持 STOVE PC 简体中文客户端")
    if window_backend == "pc":
        game_window = Epic7PcWindow()
        if stove_only:
            game_window.require_stove_zh()
        # PC 默认后台点击；显式 foreground 模式使用前台输入。
        game_window.set_input_mode(
            os.environ.get(PC_INPUT_ENV, PC_INPUT_BACKGROUND)
        )
        calibration = game_window.ensure_render_size()
    else:
        game_window = Epic7Window()
        game_window.activate()
        package = getattr(game_window, "game_package", "")
        # The existing ADB-selected game package is authoritative. Unknown
        # channels keep the original emulator policy. Do not touch shop trial.
        configure_overseas_text(
            mode != "shop_refresh" and isinstance(package, str)
            and region_for_package(package) == REGION_OVERSEAS
        )
    stop_requested = _make_stop_requested(dry_run, stop_file)

    def swipe_landscape(start: tuple[int, int], end: tuple[int, int], duration_ms: int) -> None:
        if shop_channel_active():
            game_window.swipe_shop_trial(start, end, duration_ms, runtime.check_stop)
        else:
            game_window.swipe_content(start, end, duration_ms)

    def shop_channel_active() -> bool:
        # 路线注册、实跑模拟器、进店且商店作用域启用四者同时成立；离店恢复公共路径。
        return (
            capture_trial_active is not None and window_backend == "emulator"
            and not dry_run and capture_trial_active()
            and bool(getattr(runtime, "popup_guard_light", False))
        )

    def click_landscape(point: tuple[int, int]) -> None:
        if shop_channel_active():
            game_window.click_shop_trial(point, runtime.check_stop)
        else:
            game_window.click_content(point)

    def back_landscape() -> None:
        if shop_channel_active():
            game_window.back_shop_trial(runtime.check_stop)
        else:
            game_window.back()

    capture = game_window.capture_content
    if capture_trial_active is not None and window_backend == "emulator" and not dry_run:
        normal_capture = capture

        def trial_capture() -> np.ndarray:
            if capture_trial_active() and getattr(runtime, "popup_guard_light", False):
                return game_window.capture_shop_trial(runtime.check_stop)
            return normal_capture()

        capture = trial_capture

    runtime = Runtime(
        capture=capture,
        landscape_input_is_content=True,
        click=click_landscape,
        swipe=swipe_landscape,
        wake=game_window.wake_content,
        back=back_landscape,
        dry_run=dry_run,
        diagnostic_dir=DATA_ROOT / "runtime_diagnostics" / f"epic7_{mode}",
        log_path=DATA_ROOT / "runtime_logs" / f"epic7_{mode}.log",
        stop_requested=stop_requested,
        raw_landscape_capture=raw_landscape_capture,
        # 跑到一半的通道自检（导航「连续点不动」时会调）。干跑与 PC 后端不装配：
        # 干跑不该去动 adb 服务，PC 后端也没有这条通道。
        input_channel_probe=(
            game_window.ensure_input_channel
            if window_backend == "emulator" and not dry_run
            else None
        ),
    )
    # 模拟器窗口也要能往运行日志里说话（例如「最小化已自动还原」）。
    game_window.set_event_sink(runtime.log)
    if overseas_text_enabled():
        runtime.log("模拟器文字识别=外服兼容")
    if window_backend == "pc" and stop_requested is not None:
        game_window.set_capture_stop_check(runtime.check_stop)
    spec = MODE_SPECS.get(mode)
    dual_channel = window_backend == "emulator" and spec is not None and spec.emulator_dual_channel
    if not dry_run and not dual_channel:
        game_window.bind_task_input(runtime.check_landscape_input)
        runtime.set_operation_basis(game_window.bind_operation_basis)
    if not dry_run and window_backend == "emulator":
        # 实跑模拟器需确认 adb 输入通道，画面可读不代表输入可用。
        # 在日志出口装配后执行自检，以保留探测及恢复过程。
        game_window.ensure_input_channel()
    if calibration is not None:
        runtime.log(
            "模式=PC初始化 "
            f"调整前={calibration.before.width}x{calibration.before.height} "
            "目标=1920x1080 "
            f"调整后={calibration.after.width}x{calibration.after.height} "
            f"是否调整={'是' if calibration.adjusted else '否'} "
            "截图=1920x1080原图 模板来源=templates"
        )
    return runtime


class _ResumeWatch:
    """「回大厅」途中的接力观察窗。

    大厅已确认时只记确认结果，不执行路线探针。其他稳定页面由探针识别接力点，
    命中后返回 True 并交还当前画面。

    ``asked`` 和 ``lobby_confirmed`` 共同校验入口接线，允许直接从已确认大厅开始，
    但不允许跳过两项确认后直接进入导航。
    """

    def __init__(
        self,
        probe: ResumeProbe,
        machine: Any,
        navigator: Epic7Navigator,
    ) -> None:
        self._probe = probe
        self._machine = machine
        self._navigator = navigator
        self.point: Optional[ResumePoint] = None
        self.asked = 0
        self.lobby_confirmed = False

    def mark_lobby_confirmed(self) -> None:
        self.lobby_confirmed = True

    def __call__(self, screen: np.ndarray) -> bool:
        if self.point is not None:
            return True
        self.asked += 1
        found = self._probe(self._machine, screen, self._navigator)
        if found is None:
            return False
        self.point = found
        return True


class HomeReturn:
    """回大厅统一入口，委托 Epic7Navigator.return_home。

    保留可替换的调用边界与路线标识，供测试和诊断使用。
    接口为 (*, stop_probe=None)，返回确认到家的画面。
    """

    def __init__(
        self,
        navigator: Epic7Navigator,
        runtime: Runtime,
        *,
        mode: str,
        original_closeout_page: Callable[[np.ndarray], str | None] | None = None,
    ) -> None:
        self._navigator = navigator
        self._runtime = runtime
        self._mode = mode
        self._original_closeout_page = original_closeout_page

    def __call__(
        self, *, stop_probe: Optional[Callable[[np.ndarray], bool]] = None
    ) -> np.ndarray:
        if self._original_closeout_page is not None:
            return self._navigator.return_home(
                stop_probe=stop_probe, original_closeout_page=self._original_closeout_page,
            )
        return self._navigator.return_home(stop_probe=stop_probe)

    def __repr__(self) -> str:  # pragma: no cover - 只为人看日志/调试
        return f"<HomeReturn mode={self._mode} flow=v2>"


def _exception_summary(error: BaseException, *, limit: int = 160) -> str:
    """把异常摘要压成一行，避免带换行的异常把运行日志拆成多条记录。"""

    text = " ".join(str(error).splitlines()).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _cause_fields(cause: BaseException | None) -> str:
    if cause is None:
        return ""
    return (
        f" 原异常类型={type(cause).__name__}"
        f" 原异常摘要={_exception_summary(cause)}"
    )


def _try_return_home_after_failure(
    home_return: HomeReturn,
    runtime: Runtime,
    *,
    mode: str,
    cause: BaseException | None = None,
) -> None:
    """异常退出前，尽力把游戏带回大厅。

    与收尾（``_install_finish_home``）的差别：**失败一律吞掉**。异常已经在往外抛了，
    这里再抛一个只会把真正的错因盖掉，用户看到的还是「回不了家」而不是「为什么挂」。

    另外**不再问用户**、也不重试 —— 异常现场已经存档（diagnostic），回家只是顺手
    收拾一下，不是纠错。``cause`` 只写进日志，用来按首个故障归类；不在这里处理它。
    """
    cause_fields = _cause_fields(cause)
    try:
        home_return()
    except ManualStop:
        runtime.log(
            f"模式={mode} 异常收尾=回首页被手动停止 处理=放弃收尾{cause_fields}"
        )
    except Exception as error:  # noqa: BLE001 —— 绝不能盖掉真正的错因
        runtime.log(
            f"模式={mode} 异常收尾=回首页失败 "
            f"原因={type(error).__name__}: {_exception_summary(error)} "
            f"处理=已忽略（原异常照旧抛出）{cause_fields}"
        )
    else:
        runtime.log(
            f"模式={mode} 异常收尾=已回到首页 状态=可以衔接下一个任务{cause_fields}"
        )


def _enter_mode(
    spec: ModeSpec,
    machine: Any,
    navigator: Epic7Navigator,
    runtime: Runtime,
    home_return: HomeReturn,
    *,
    allow_resume: bool = True,
) -> None:
    """把游戏送进本路线的起始位置。

    默认行为是「一路返回大厅 → 按路线重新导航进去」。带接力探针的路线改成边走边看：
    第一帧就落在接力点上就直接从那一步接着跑（停在准备战斗就继续打，不再退回对手列表重选）；
    落在别的支线页面上就照旧一路返回，而且**每返回一页都再看一眼**，中途扫到接力点就地接管，
    否则一直返回到大厅再走老流程。
    """
    _prepare_navigation_ocr(runtime)
    if spec.resume_probe is None or not allow_resume:
        lobby_screen = home_return()
        navigator.navigate(spec.name, lobby_screen=lobby_screen)
        return
    watch = _ResumeWatch(spec.resume_probe, machine, navigator)
    resume_screen = home_return(stop_probe=watch)
    # 正常返回必须来自大厅确认或接力观察；大厅优先且不执行探针。
    if watch.asked == 0 and not watch.lobby_confirmed:
        raise RuntimeError(
            f"路线 {spec.name} 未确认大厅，也未执行接力探针；"
            "接线断了（见 main._enter_mode）。"
        )
    point = watch.point
    if point is None:
        navigator.navigate(spec.name, lobby_screen=resume_screen)
        return
    runtime.log(
        f"模式={spec.name} 开局=接力 页面={point.page} "
        f"落点状态={point.state or '保持'} "
        "动作=跳过回大厅与路线导航 状态=从当前这一步接着往下跑"
    )
    runtime.save_diagnostic("resume_point", resume_screen)
    if point.entry is not None:
        # 接力点还在导航链中间（比如竞技场模式选择页）→ 从这里接着导航进去。
        navigator.navigate(
            spec.name,
            lobby_screen=resume_screen,
            already_at=point.entry,
        )


def _prepare_navigation_ocr(runtime: Runtime) -> None:
    runtime.check_stop()
    prepare_literal_ocr()
    runtime.check_stop()


def _install_finish_home(
    runner: Any,
    home_return: Optional[HomeReturn],
    runtime: Runtime,
    *,
    mode: str,
    on_warning: Callable[[str, bool, bool], None],
) -> None:
    """装配路线收尾回首页钩子。

    Runner 收尾契约：成功返回 None，失败返回原因并上报收尾警告，
    不覆盖原始业务结果。豁免以 finish_home.FINISH_HOME_EXEMPT 为准。
    干跑或无需导航时 home_return 为 None，不装配钩子。
    """
    # 运行入口验证路线的收尾声明。
    _assert_finish_home_declared()
    # 运行入口验证公共流程验收声明；全量源码清单由测试检查，
    # 避免每次运行都扫描所有模块。
    assert_public_flow_verification_declared()
    # 「同一事实抄在多处、只改了一部分」的自查：模式中文名与固定次数。
    #
    # ⚠️ 它**要读磁盘源码**（AST 扫 main.py 里的固定次数），
    # 但比 public_flow_verification 的反向护栏便宜得多（只 parse 两个小文件），
    # 所以放在生产路径上跑 —— 这样「新路线漏改中文名」在实跑启动时就报错，
    # 而不是等用户从另一个入口启动才发现。
    assert_route_metadata_consistent()

    if home_return is None:
        return

    def finish_at_home() -> Optional[str]:
        try:
            home_return()
        except ManualStop:
            # 用户在收尾阶段按了 P：这不是「回不了家」，是「别动了」。
            # 照实记一笔就收手，既不重试也不改结论。
            runtime.log(f"模式={mode} 收尾=回首页被手动停止 处理=放弃收尾")
            warning = "用户手动停止"
            on_warning(warning, True, False)
            return warning
        except (SharedNoticeCloseUnconfirmed, SceneEvidenceUnconfirmed) as error:
            if (
                isinstance(error, SceneEvidenceUnconfirmed)
                and getattr(runtime, "raw_landscape_capture", False) is not True
            ):
                warning = f"{type(error).__name__}: {error}"
                on_warning(warning, False, False)
                return warning
            runtime.record_failure(error)
            warning = str(error)
            on_warning(warning, False, True)
            return warning
        except Exception as error:  # noqa: BLE001 —— 契约要求绝不外抛
            warning = f"{type(error).__name__}: {error}"
            on_warning(warning, False, False)
            return warning
        runtime.log(f"模式={mode} 收尾=已回到首页 状态=可以衔接下一个任务")
        return None

    # ⚠️ **必须是实例级 hasattr，不能查类**：`finish_home` 是在 ``__init__`` 里赋值的
    # 实例属性，`hasattr(ArenaRunner, "finish_home")` 恒为 False（类上看不到）。
    # `_finish_home` 是基类类属性，两种路线都能设（不读它的路线设了等于没设）。
    runner._finish_home = finish_at_home
    if hasattr(runner, "finish_home"):
        runner.finish_home = finish_at_home


def _popup_preference(
    mode: str,
    params: Optional[Mapping[str, Any]],
    key: str,
    default: str,
) -> str:
    """读一条「路线选项 → 弹窗守卫偏好」。

    ⚠️ 走 ``route_options.clean`` 而不是直接 ``params.get``：界面存档里可能是旧值
    / 空串 / 手改坏的字符串，清洗过的才算数。路线没声明这个键时返回空表 ⇒ 用默认值，
    所有老路线行为不变。
    """

    from auto_game_unified.games.epic7 import route_options

    values = route_options.clean(mode, params or {})
    return str(values.get(key, default))


def build_route_popup_guard(
    spec: ModeSpec, params: Mapping[str, Any], template_root: Path, *,
    allow_battle_start_confirm: bool,
) -> Epic7GlobalPopupGuard:
    """Build the existing route guard without attaching it to a Runtime."""
    guard = (
        Epic7GlobalPopupGuard(
            load_network_reconnect_templates(template_root / "global"),
            smith_upgrade_templates=load_smith_upgrade_templates(template_root / "global"),
            intimacy_templates=load_intimacy_level_up_templates(
                template_root / "global"
            ),
            friendship_templates=load_friendship_points_templates(
                template_root / "global"
            ),
            friend_request_templates=load_friend_request_templates(
                template_root / "story"
            ),
            # 「支线故事通知」（新支线解锁时弹一次，盖在结算页上 ⇒ 等待结算 45 秒无进展）。
            side_story_notice_templates=load_side_story_notice_templates(
                template_root / "global"
            ),
            # 「获得奖励」通知（星星/任务奖励发放时弹一次，盖住关卡入口）。
            # ⚠️ 路线可声明关闭：英雄合成的「传送奖励」层、骑士团捐赠的
            # 「支援成功奖励」层与它是同一套 UI，守卫抢在状态机之前点掉会让
            # 对应动作的 target_pages 永远不成立（4 次重试后提前收工）。
            # 走 spec 字段而不是 ``if spec.name == ...``，新路线只改自己的声明。
            reward_notice_templates=(
                load_reward_notice_templates(template_root / "global")
                if spec.reward_notice_guard
                else None
            ),
            # 「领取支援物品」（骑士团支援资源领取后弹一次，盖住骑士团主页）。
            gift_claim_templates=load_gift_claim_templates(
                template_root / "global"
            ),
            # 「账号 Rank 提升」（账号升级时弹一次，盖住战斗画面与回家路径）。
            account_rank_up_templates=load_account_rank_up_templates(
                template_root / "global"
            ),
            # 「账号升等」（等级提升、行动力上限提高）——与上面那条是两层不同的弹窗。
            account_level_up_templates=load_account_level_up_templates(
                template_root / "global"
            ),
            # 骑士团签到弹窗（每天第一次进骑士团出现），模板放在 navigation 下，
            # 与骑士团/世界首领战那两个导航锚点同目录。
            knights_signin_templates=load_knights_signin_templates(
                template_root / "navigation"
            ),
            # 「领取支援物品」弹窗（进骑士团时团员支援到账），同放 navigation 下。
            gift_support_templates=load_gift_support_templates(
                template_root / "navigation"
            ),
            # 「获得每周骑士团点数奖励」弹窗（每周一结算），同放 navigation 下。
            knights_weekly_reward_templates=load_knights_weekly_reward_templates(
                template_root / "navigation"
            ),
            # 辅助队伍借用奖励会遮挡世界首领战主页，由公共守卫处理。
            worldboss_support_reward_templates=load_worldboss_support_reward_templates(
                template_root / "navigation"
            ),
            # 首次晋级后的段位升级奖励，独立于段位提升弹窗。
            arena_rank_reward_templates=load_arena_rank_reward_templates(
                template_root / "navigation"
            ),
            # 进入竞技场时的防守战报及段位变动通知。
            battle_record_templates=load_battle_record_templates(
                template_root / "navigation"
            ),
            # 每周结算后进入竞技场时的排名重置通知。
            weekly_rank_start_templates=load_weekly_rank_start_templates(
                template_root / "navigation"
            ),
            # 每周排名奖励需先选卡片再领取，以领取按钮亮态为证据。
            # weekly_reward 支持天空石或神秘书签，缺省为天空石。
            weekly_rank_select_templates=load_weekly_rank_select_templates(
                template_root / "navigation"
            ),
            weekly_reward=str(
                _popup_preference(spec.name, params, "weekly_reward", "diamond")
            ),
            # 骑士团成长等级提升通知可能遮挡骑士团入口。
            knights_growth_rank_templates=load_knights_growth_rank_templates(
                template_root / "navigation"
            ),
            # 宠物小屋礼物角标（快捷菜单页，宠物送礼时挂出的小角标），放 global 下。
            pet_gift_templates=load_pet_gift_templates(template_root / "global"),
            # 「网页网络错误」那条黑底白字的长条（游戏内 WebView 上，横屏）。
            # ⚠️ 放 **navigation** 下，与它管的那两张网页锚点
            # （``web_activity_gate`` / ``web_community``）同目录 ——
            # 它们说的是同一个 WebView 上的事，模板别散到两处去。
            web_network_error_templates=load_web_network_error_templates(
                template_root / "navigation"
            ),
            # 日期变更可能切回大厅；登录奖励需显式关闭，按可用证据装配守卫。
            date_change_templates=load_date_change_templates(
                template_root / "global"
            ),
            # 开战确认仅在已承诺开战的授权窗口处理，不由普通导航授权。
            battle_start_confirm_templates=(
                load_battle_start_confirm_templates(template_root / "global")
                if allow_battle_start_confirm
                else None
            ),
            # 骑士团整屏活动处理模板按实际资源装配。
            knights_activity_templates=load_knights_activity_templates(
                template_root / "global"
            ),
            # 「无法控制」剧情弹窗（主线关卡入口页会弹出，整页盖住）。
            # 图只在 pc/ 里 ⇒ 模拟器加载成 None ⇒ 整段跳过。
            uncontrollable_templates=load_uncontrollable_templates(
                template_root / "global"
            ),
            # 「轻触后解锁」教学遮罩（主线 Episode 4 第 11 关；吞点击也吞 ESC）。
            # 图只在 pc/ 里 ⇒ 模拟器加载成 None ⇒ 整段跳过。
            tutorial_unlock_templates=load_tutorial_unlock_templates(
                template_root / "global"
            ),
            # 新手账号大厅右上角的「跳过教学 ✕」（把快捷菜单蓝四格顶掉的那块）。
            # 图只在 pc/ 里 ⇒ 模拟器加载成 None ⇒ 整段跳过。
            tutorial_skip_templates=load_tutorial_skip_templates(
                template_root / "global"
            ),
            login_reward_templates=load_login_reward_templates(
                template_root / "global"
            ),
            # 「装备背包已满」：PC 用「确认」、模拟器用「取消」，两套图齐了。
            # 文案区与关闭点区取两平台的并集，业务动作一致（关掉即按资源耗尽收工）。
            equipment_bag_full_templates=load_equipment_bag_full_templates(
                template_root / "global"
            ),
        )
    )
    # 两端共用解锁缘分等补充通知识别；模板目录按当前画像解析。
    guard = install_pc_only_popups(guard, template_root / "global")
    return guard


@route_vision_execution
def run_mode(
    *,
    spec: ModeSpec,
    dry_run: bool,
    max_cycles: int | None,
    start_state: str,
    window_backend: str = "emulator",
    stop_file: Path | None = None,
    # 界面传给**这一条路线**的参数（已经从 ``{路线名: {...}}`` 里按名字取好）。
    # 只有声明了 ``runner_options`` 的路线才拿得到 —— 见下面那一处合并。
    params: Optional[Mapping[str, Any]] = None,
    allow_battle_start_confirm: bool = True,
    # 生产使用原图；旧画布只允许显式离线对照。
    raw_landscape_capture: bool = True,
    # 回放测试用：把等待换成「立即返回」。生产不传，行为不变。
    # 安全性：runner 的超时判断读 ``runtime.now``，回放里那是按帧数推进的虚拟时钟
    # （``monotonic=lambda: ticks / 4``），sleep 不参与任何判断 —— 换掉它只去掉真实等待。
    sleep: Callable[[float], None] | None = None,
    # 每日任务只对第一条路线开接力；其余路线一律回大厅从头走。单路线运行默认允许。
    allow_resume: bool = True,
) -> RunResult:
    # 路线级的运行前闸门（比如「刷书签会真花钱，没实证过就不许实跑」）。
    # ⚠️ 必须留在建 runtime **之前**：闸门拦下的路线，不该先开一个窗口再报错。
    # 闸门本体与路线绑在 ``modes.MODE_SPECS`` 里，这里不认识任何具名路线。
    if spec.preflight is not None:
        blocked = spec.preflight(spec.name, dry_run)
        if blocked is not None:
            raise RuntimeError(blocked)
    machine_factory = spec.build_machine
    trial_active = False
    capture_options: dict[str, Callable[[], bool]] = {}
    # 仅秘密商店登记 Raw 通道。默认直接使用且 0 可退出；未登记路线无需选择。
    trial_env = spec.emulator_raw_capture_trial_env
    if (
        trial_env is not None and window_backend == "emulator"
        and not dry_run and raw_landscape_capture
        and os.environ.get(trial_env, "1") == "1"
    ):
        capture_options["capture_trial_active"] = lambda: trial_active
    if raw_landscape_capture:
        if spec.build_content_machine is None:
            raise SceneEvidenceUnconfirmed(f"{spec.label}没有登记原图状态机，未启动路线")
        machine_factory = spec.build_content_machine
        runtime = _build_runtime(
            spec.name, dry_run, window_backend=window_backend, stop_file=stop_file,
            raw_landscape_capture=True, **capture_options,
        )
    else:
        runtime = _build_runtime(
            spec.name, dry_run, window_backend=window_backend, stop_file=stop_file,
            raw_landscape_capture=False,
        )
    if not dry_run and stop_file and spec.progress_uses_cycles and max_cycles is not None and max_cycles > 0:
        goal = max_cycles
        last_reported = -1

        def publish_units(completed: int) -> None:
            nonlocal last_reported
            if last_reported < completed <= goal:
                print(units_line(spec.name, completed, goal), flush=True)
                last_reported = completed

        runtime.confirmed_units_sink = publish_units
        publish_units(0)
    if not dry_run:
        runtime.vision_tracker = current_tracker()
    # 路线、导航和全局弹窗从同一共享模板根取图。
    production_root = ROOT / "games" / "epic7" / "templates"
    validate_production_resources(production_root)
    template_root = resolve_template_dir(production_root, window_backend)
    # 先把状态机建好：接力探针要用它的锚点去认画面（只认，不点）。
    machine: Any = machine_factory(template_root, start_state)
    navigator = None
    home_return = None
    if not dry_run:
        guard = build_route_popup_guard(
            spec, params, template_root, allow_battle_start_confirm=allow_battle_start_confirm,
        )
        runtime.set_capture_guard(guard.handle_original if raw_landscape_capture else guard)
        runtime.set_unknown_popup_finder(
            lambda screen: guard.find_unknown_close(screen, original_pixels=raw_landscape_capture)
        )
        if spec.needs_navigation:
            navigator = Epic7Navigator(
                build_navigation_templates(template_root),
                runtime,
                template_root=template_root,
                # 「对手来源」同时决定进竞技场时站错页签要切回哪一个；
                # 与 Runner 的同一份选项走同一套 clean，不会界面和执行各读一套。
                arena_opponent_source=str(
                    _popup_preference(spec.name, params, "opponent_source", "player")
                ),
                # 测试注入 sleep 时，导航和回大厅沿用同一时间控制；生产使用真实等待。
                sleep=time.sleep if sleep is None else sleep,
            )
            # 「回大厅」走新流程还是老流程，由这一个对象说了算（口径见 HomeReturn）。
            closeout_page = spec.original_closeout_page if raw_landscape_capture else None
            if closeout_page is not None:
                home_return = HomeReturn(
                    navigator, runtime, mode=spec.name,
                    original_closeout_page=functools.partial(closeout_page, machine),
                )
            else:
                home_return = HomeReturn(navigator, runtime, mode=spec.name)
            try:
                # 仅在禁止接力时显式传参，兼容 monkeypatch 的旧签名替身。
                enter_kwargs = {} if allow_resume else {"allow_resume": False}
                _enter_mode(
                    spec, machine, navigator, runtime, home_return, **enter_kwargs
                )
            except ManualStop:
                if os.environ.get(FAILURE_WINDOW_ENV):
                    runtime.record_snapshot("stopped")
                raise
            except BaseException as error:
                # 入场异常位于业务循环之外，先记真实原因与诊断，再传播原异常。
                runtime.log(
                    f"模式={spec.name} 进入路线失败 "
                    f"原因={type(error).__name__}: {error}"
                )
                runtime.record_failure(error)
                raise
    trial_active = True
    runner_options: dict[str, Any] = {}
    # RecoveryGate 仅约束已承诺战斗期间的打断；不提供重新导航恢复。
    runner_options["recovery_gate"] = RecoveryGate()
    if sleep is not None:
        runner_options["sleep"] = sleep
    # 路线级的额外构造参数（比如竞技场实跑要落两个盘）。同样按注册表取，
    # 这里不认具名路线 —— 新增路线需要专属参数时，在 ``modes.py`` 注册项旁边写。
    if spec.runner_options is not None:
        runner_options.update(spec.runner_options(DATA_ROOT, dry_run, params or {}))
    if not dry_run and stop_file and spec.progress_uses_elapsed_time:
        duration = runner_options.get("duration_seconds")
        if isinstance(duration, (int, float)) and duration > 0:
            import math

            time_goal = math.ceil(duration)
            last_percent = -1

            def publish_elapsed(elapsed: int) -> None:
                nonlocal last_percent
                elapsed = max(0, min(elapsed, time_goal))
                percent = elapsed * 100 // time_goal
                if percent > last_percent:
                    print(elapsed_units_line(spec.name, elapsed, time_goal), flush=True)
                    last_percent = percent

            runtime.elapsed_units_sink = publish_elapsed
    runner = spec.runner_type(machine, runtime, **runner_options)
    closeout_warning: str | None = None
    stopped_during_closeout = False
    closeout_aborted = False

    def report_closeout_warning(warning: str, stopped: bool, aborted: bool) -> None:
        nonlocal closeout_warning, stopped_during_closeout, closeout_aborted
        closeout_warning = warning
        stopped_during_closeout = stopped
        closeout_aborted = aborted

    _install_finish_home(runner, home_return, runtime, mode=spec.name, on_warning=report_closeout_warning)
    try:
        completed = runner.run(max_cycles=max_cycles)
    except ManualStop as error:
        if not dry_run:
            capture_interrupted_player_cycles(error, spec.name, runner)
        # 用户停止后不再执行游戏输入；留证不触发抓帧。
        if os.environ.get(FAILURE_WINDOW_ENV):
            runtime.record_snapshot("stopped")
        raise
    except PurchaseReceiptUnclear as error:
        if not dry_run:
            capture_interrupted_player_cycles(error, spec.name, runner)
        runtime.record_failure(error)
        # 不可逆购买回执未明：保留当前对账现场，不走通用回大厅路径。
        runtime.log(
            f"模式={spec.name} 异常收尾=保留购买对账现场 原因={_exception_summary(error)} 处理=不回大厅直接结束"
        )
        raise
    except (SharedNoticeCloseUnconfirmed, SceneEvidenceUnconfirmed) as error:
        if not dry_run:
            capture_interrupted_player_cycles(error, spec.name, runner)
        runtime.record_failure(error)
        raise
    except BaseException as error:
        if isinstance(error, Exception) and not dry_run:
            capture_interrupted_player_cycles(error, spec.name, runner)
        # 其余异常按允许的公共路径尝试回大厅，保留原始异常及退出结果。
        # 手动停止、购买回执未明及指定证据不明情形由前置分支处理。
        runtime.record_failure(error)
        if home_return is not None:
            _try_return_home_after_failure(
                home_return, runtime, mode=spec.name, cause=error
            )
        raise
    if os.environ.get(FAILURE_WINDOW_ENV):
        runtime.record_snapshot(
            "stopped" if stopped_during_closeout else
            "resource_end" if getattr(runner, "resource_exhausted", False) else "completed"
        )
    # 竞技场给胜负；每天会跑的那几条给「这条干成了什么」。没有这两个方法就留 None。
    summary = getattr(runner, "outcome_summary", None)
    note = getattr(runner, "route_note", None)
    return RunResult(
        completed_cycles=_reported_cycles(runner, completed),
        resource_exhausted=bool(getattr(runner, "resource_exhausted", False)),
        outcome_summary=summary() if summary is not None else None,
        note=note() if note is not None else None,
        closeout_warning=closeout_warning,
        stopped_during_closeout=stopped_during_closeout,
        closeout_aborted=closeout_aborted,
        natural_end=bool(getattr(runner, "natural_end", False)),
        resource_reason=getattr(runner, "resource_reason", None),
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Unified game automation")
    parser.add_argument("--game", choices=["epic7"], default="epic7")
    parser.add_argument("--mode", choices=sorted(set(MODE_SPECS) - OFFLINE_ROUTES), default="arena")
    parser.add_argument(
        "--daily",
        action="store_true",
        help="跑「每日任务」：把给定的几条路线依次串起来一次跑完（与 --mode 互斥）",
    )
    parser.add_argument(
        "--daily-tasks",
        default="",
        help=(
            "每日任务要跑哪些路线（逗号分隔，**次序即执行顺序**）；"
            "留空=默认清单（" + "、".join(task.mode for task in DAILY_TASKS) + "）。"
            "每条可以带次数，例如 arena:3；不带就用该路线的默认次数。"
            f"可选：{','.join(sorted(set(MODE_SPECS) - OFFLINE_ROUTES))}"
        ),
    )
    parser.add_argument("--live", action="store_true", help="allow mouse clicks")
    parser.add_argument("--confirm", default="", help="must be RUN when --live is used")
    parser.add_argument("--max-cycles", type=int, help="stop after this many completed cycles")
    parser.add_argument("--start-state", help="resume state; valid values depend on --mode")
    parser.add_argument(
        "--window-backend",
        choices=["emulator", "pc"],
        default="emulator",
        help="capture/input backend: emulator (LDPlayer) or pc (Epic Seven PC client)",
    )
    parser.add_argument(
        "--pc-input-mode",
        choices=list(PC_INPUT_MODES),
        # ⚠️ 不能给 default 写死某个通道：桌面界面的 Worker 是通过环境变量
        # EPIC7_PC_INPUT_MODE 把用户选的通道传下来的，无条件写默认值会把
        # background 悄悄抹回 foreground（界面选了「不占用前台」却照样抢前台）。
        # 只有**命令行显式传了**才覆盖环境变量；两者都没给时由窗口层取默认（后台）。
        default=None,
        help=(
            "PC 端输入通道：background=不抢前台（默认）；foreground=抢前台。"
            "不传则沿用 EPIC7_PC_INPUT_MODE 环境变量，都没给时用默认后台"
        ),
    )
    parser.add_argument(
        "--countdown-reminder",
        choices=["on", "off"],
        default="on",
        help=(
            "跑完是否读取支线刷新倒计时与月光剧场免费状态；"
            "同一账号 24 小时内最多读取一次，off 则整轮不做收尾巡检"
        ),
    )
    parser.add_argument("--stop-file", help=argparse.SUPPRESS)
    # 打包验证专用：只等停止信号，绝不进入路线（见 ``_run_offline_probe``）。
    parser.add_argument("--offline-probe", type=float, default=None, help=argparse.SUPPRESS)
    # 界面传下来的路线参数（``{路线名: {参数名: 值}}`` 的 JSON）。
    # 走文件不走命令行：Windows 命令行过一遍引号与编码，中文容易被吃掉。
    # 每日任务与单路线两条路径都会读它；缺省值由路线自己的声明补齐。
    parser.add_argument("--params-file", help=argparse.SUPPRESS)
    return parser.parse_args(argv)


def _daily_pieces(raw: str) -> list[tuple[str, str]]:
    """把 ``--daily-tasks`` 切成 ``(路线名, 次数原文)``；次数没写就是空串。

    这一层只做切分与去空白，**不校验名字、也不解析次数** —— 那分别归
    ``normalize_selection``（会报成一句人话）与 ``_parse_daily_cycles``。
    """
    pieces: list[tuple[str, str]] = []
    for piece in raw.split(","):
        name, _, count = piece.partition(":")
        name, count = name.strip(), count.strip()
        if name:
            pieces.append((name, count))
    return pieces


def _parse_daily_selection(raw: str) -> list[str]:
    """把 ``--daily-tasks`` 的逗号分隔串解析成模式名列表；留空 = 默认清单。

    次序**照原样保留**（勾选先后就是执行顺序，见 ``normalize_selection``）。

    每一项可以带次数（``arena:3``）—— **次数在这里被丢掉**，它归
    ``_parse_daily_cycles`` 管。
    """
    if not raw.strip():
        return [task.mode for task in DAILY_TASKS]
    return [name for name, _ in _daily_pieces(raw)]


def _parse_daily_cycles(raw: str) -> dict[str, int]:
    """取出 ``--daily-tasks`` 里**显式写了次数**的那几条（``arena:3``）。

    没写次数的路线不出现在返回值里 ⇒ 执行器照用该路线在 ``MODE_SPECS`` 里的默认次数。
    次数写坏了在命令行入口就报错：静默退回默认值会让「我明明写了 3」变成一个
    没人发现的坑。

    下限以路线的 ``ModeSpec.min_cycles`` 为准（正常 1；「刷书签」是 0 —— 只扫一遍、
    不付费刷新）。界面所有启动都走 ``--daily --daily-tasks``（见 ``desktop/worker.py``），
    所以这条解析**必须**放行 ``shop_refresh:0``，否则界面上那个默认的 0 一按开始就报错。
    """
    from auto_game_unified.games.epic7.route_options import CUSTOM_COUNT_MAX

    overrides: dict[str, int] = {}
    for name, count in _daily_pieces(raw):
        if not count:
            continue
        try:
            value = int(count)
        except ValueError as error:
            raise SystemExit(f"每日任务的次数不是整数：{name}:{count}") from error
        # 认不出的名字取不到规格 ⇒ 退回 1（也就是「必须为正」的老口径），
        # 让 ``normalize_selection`` 照旧报「未知路线」。
        minimum = getattr(MODE_SPECS.get(name), "min_cycles", 1)
        if value < minimum:
            raise SystemExit(
                f"每日任务的次数不能为负数：{name}:{count}"
                if minimum == 0
                else f"每日任务的次数必须是正整数：{name}:{count}"
            )
        spec = MODE_SPECS.get(name)
        if spec is not None and spec.cycles_editable and name not in OFFLINE_ROUTES and value > CUSTOM_COUNT_MAX:
            raise SystemExit(f"每日任务的次数不能超过 {CUSTOM_COUNT_MAX}：{name}:{count}")
        overrides[name] = value
    return overrides


def _build_daily_probe(
    *,
    window_backend: str,
    stop_file: Path | None,
    sleep: Callable[[float], None] | None = None,
    raw_landscape_capture: bool = True,
) -> tuple[Runtime, Epic7Navigator]:
    """建「段间检查」用的 ``(runtime, navigator)``。

    段间检查只做两件事：截一帧看是不是大厅、不在就 ``return_home()``。所以这里
    只需要一个能截图/点返回的 runtime 加一个能认页面的 navigator，不必带状态机。
    诊断/日志单独归到 ``epic7_daily_probe`` 名下，不跟任何一条路线的日志混。
    """
    runtime = _build_runtime(
        "daily_probe",
        dry_run=False,
        window_backend=window_backend,
        stop_file=stop_file,
        raw_landscape_capture=raw_landscape_capture,
    )
    runtime.vision_tracker = current_tracker()
    production_root = ROOT / "games" / "epic7" / "templates"
    validate_production_resources(production_root)
    template_root = resolve_template_dir(production_root, window_backend)
    if template_root.shared_only:
        global_root = template_root / "global"
        navigation_root = template_root / "navigation"
        guard = Epic7GlobalPopupGuard(
            load_network_reconnect_templates(global_root),
            smith_upgrade_templates=load_smith_upgrade_templates(global_root),
            date_change_templates=load_date_change_templates(global_root),
            login_reward_templates=load_login_reward_templates(global_root),
            knights_signin_templates=load_knights_signin_templates(navigation_root),
            arena_rank_reward_templates=load_arena_rank_reward_templates(navigation_root),
        )
        runtime.set_capture_guard(guard.handle_original if raw_landscape_capture else guard)
    navigator = Epic7Navigator(
        build_navigation_templates(template_root),
        runtime,
        template_root=template_root,
        # 段间回大厅也走同一个 `sleep`：回放里它是空函数，生产里是 `time.sleep`。
        sleep=time.sleep if sleep is None else sleep,
    )
    _prepare_navigation_ocr(runtime)
    return runtime, navigator


def _build_daily_probe_reading_account(
    *,
    window_backend: str,
    stop_file: Path | None,
    sleep: Callable[[float], None] | None = None,
    raw_landscape_capture: bool = True,
) -> tuple[Runtime, Epic7Navigator]:
    """装配整轮探针并尝试识别当前账号。

    第一条路线前读取昵称，成功后写入进程级账号上下文；未知时保持空值，
    收尾巡检可再识别。不得沿用上一轮账号，以免跨账号记账。
    """

    runtime, navigator = _build_daily_probe(
        window_backend=window_backend, stop_file=stop_file, sleep=sleep,
        raw_landscape_capture=raw_landscape_capture,
    )
    try:
        screen = runtime.capture_unguarded() if window_backend == "pc" else runtime.capture()
        if raw_landscape_capture:
            owner = (read_account_content(screen) or {}) if navigator.observe(screen).name == "lobby" else {}
        else:
            owner = read_account(screen) or {}
    except Exception:  # noqa: BLE001 —— 读账号失败不该让整轮开不起来
        owner = {}
    set_current(owner.get("name", ""), owner.get("rank", ""))
    return runtime, navigator


# 大厅支线入口锁为提前识别未解锁的辅助证据。
_SIDE_STORY_LOCK_REGION = (1820, 400, 180, 80)
_SIDE_STORY_LOCK_THRESHOLD = 0.85


def _side_story_entry_locked(
    template_root: Path, screen: np.ndarray, *, content_pixels: bool = False,
) -> bool:
    """识别大厅支线入口的锁定状态。

    锁模板是提前跳过的辅助证据；缺图时仍交由正常导航路径判断。
    """

    path = template_root / "navigation" / "lobby_side_story_locked.png"
    if not path.is_file():
        return False
    template = load_template(str(path))
    if content_pixels:
        x, y, width, height = _SIDE_STORY_LOCK_REGION
        bounded = (x, y, min(width, frame_geometry.REFERENCE_SIZE[0] - x), height)
        with trace_reference_window(screen, screen, bounded) as pixels:
            size = pixels.shape[1], pixels.shape[0]
            match = find_template(pixels, template, _SIDE_STORY_LOCK_THRESHOLD, (0, 0, *size), size)
    else:
        match = find_template(
            screen, template, _SIDE_STORY_LOCK_THRESHOLD,
            region=_SIDE_STORY_LOCK_REGION, reference_size=frame_geometry.REFERENCE_SIZE,
        )
    return match is not None


@route_vision_execution
def inspect_side_story_countdown(
    *,
    window_backend: str,
    stop_file: Path | None,
    sleep: Callable[[float], None] | None = None,
    respect_interval: bool = False,
    raw_landscape_capture: bool = True,
) -> dict[str, Any] | None:
    """每日任务收尾的只读支线刷新倒计时巡检。

    复用 side_story 的导航、守卫、模板与收尾契约，保持该模式名称不变。
    countdown_only=True 仅允许进入 Episode 详情页读取倒计时，
    不开战；具体安全边界见 _countdown_decision。
    成功记录到 side_story_countdown.json，供今日游戏便签使用。
    返回 days、hours 或 minutes 及 raw；未读取返回 None。
    巡检异常由调用方处理，不覆盖每日任务的原始结论。
    """

    base = get_mode("side_story")
    # 入口带锁（支线还没解锁）⇒ 这趟读不到任何东西，直接给一句明确结论收工。
    # 由 ``daily_tasks._run_inspect`` 兜成「支线刷新倒计时：未读取（…）」，不影响整轮。
    production_root = ROOT / "games" / "epic7" / "templates"
    validate_production_resources(production_root)
    template_root = resolve_template_dir(production_root, window_backend)
    original = {"raw_landscape_capture": raw_landscape_capture}
    probe_runtime, navigator = _build_daily_probe(
        window_backend=window_backend, stop_file=stop_file, sleep=sleep, **original,
    )
    # 复用入口检查帧读取账号；未知保持空值，不沿用上次账号。
    entry_frame = (
        probe_runtime.capture_unguarded()
        if respect_interval or window_backend == "pc"
        else probe_runtime.capture()
    )
    if raw_landscape_capture:
        owner = (read_account_content(entry_frame) or {}) if navigator.observe(entry_frame).name == "lobby" else {}
    else:
        owner = read_account(entry_frame) or {}
    owner_name = str(owner.get("name", "") or "")
    owner_rank = str(owner.get("rank", "") or "")
    if respect_interval:
        recent = recent_reading_note(owner_name)
        if recent is not None:
            return {"account": owner_name, "rank": owner_rank, "skipped": recent}
    if _side_story_entry_locked(template_root, entry_frame, **({"content_pixels": True} if raw_landscape_capture else {})):
        raise RuntimeError("支线故事入口未解锁，已跳过")
    # 状态机是 ``run_mode`` 内部建的，外面拿不到；用一个一格字典把它递出来。
    # （``countdown_read`` 记在状态机账本上，不在 ``RunResult`` 里 —— 那是路线结论，
    # 这里要的是「读到的数」，两者语义不同，硬塞会让 RunResult 长出一条只服务一次的字段。）
    built: dict[str, Any] = {}

    def build_countdown_machine(template_root: Path, state: str) -> Any:
        machine = build_side_story_machine(
            template_root / "side_story", state, countdown_only=True,
            **({"content_pixels": True} if raw_landscape_capture else {}),
        )
        built["machine"] = machine
        return machine

    spec = replace(
        base,
        # 巡检**不做接力**：接力点是「用户上次停在哪一步」，而巡检只认「从大厅重新走进去
        # 读数」这一条路。半路接着跑会把「停在关卡地图」变成「以为要打图」。
        resume_probe=None,
        build_machine=build_countdown_machine,
        build_content_machine=build_countdown_machine if raw_landscape_capture else None,
        original_closeout_page=(
            (lambda machine, frame: machine.countdown_exit_page(frame)) if raw_landscape_capture else None
        ),
    )
    result = run_mode(
        spec=spec,
        dry_run=False,
        # 只读：一次就够。真实终点是状态机读完就抛 ``SideStoryCountdownRead``。
        max_cycles=1,
        start_state=base.default_state,
        window_backend=window_backend,
        stop_file=stop_file,
        # “不再显示”会直接开战，只读巡检禁止提交这条确认。
        allow_battle_start_confirm=False,
        **original,
        # 回放测试里同样是空函数：巡检要从大厅走进支线再走回来，每一步都要等页面。
        sleep=sleep,
    )
    if getattr(result, "stopped_during_closeout", False) is True:
        raise ManualStop("巡检收尾时用户手动停止")
    machine = built.get("machine")
    payload = getattr(machine, "countdown_read", None)
    if not isinstance(payload, dict):
        return None
    # ⚠️ 复制一份再交给上层：``machine.countdown_read`` 是状态机自己的账本，
    # 就地加键会让人以为状态机也认识「账号」这个东西。
    reported = dict(payload)
    reported["account"] = owner_name
    reported["rank"] = owner_rank
    if payload.get("ended") is True:
        # 本期已到期（左下角「开启其他支线故事」）：没有天数可写，绝不能写 0 天
        # 0 小时（假读数）。存一个**只有 ended 的标记**，便签与底部提醒据此高亮。
        save_ended(
            account=owner_name,
            rank=owner_rank,
            raw=str(payload.get("raw", "")),
            moonlight_free=getattr(machine, "moonlight_free", None),
        )
        return reported
    save_countdown(
        int(payload["days"]),
        # 小时与分钟分别保留原始读数字段，不折算或补零。
        hours=payload.get("hours"),
        minutes=payload.get("minutes"),
        raw=str(payload.get("raw", "")),
        # 同一趟顺手登记的「月光剧场入口卡有没有绿 F」；没走到那页就是 None。
        moonlight_free=getattr(machine, "moonlight_free", None),
        account=owner_name,
        rank=owner_rank,
    )
    return reported


def _inspect_countdown_with_interval(
    *,
    window_backend: str,
    stop_file: Path | None,
    sleep: Callable[[float], None] | None = None,
    raw_landscape_capture: bool = True,
) -> dict[str, Any] | None:
    """用巡检入口确认的同一身份查缓存，保留离线回放的虚拟等待。"""
    replay_only = {} if sleep is None else {"sleep": sleep}
    original = {"raw_landscape_capture": raw_landscape_capture}
    return inspect_side_story_countdown(
        window_backend=window_backend, stop_file=stop_file, respect_interval=True, **replay_only, **original
    )


def _notify_daily(
    *,
    live: bool,
    report: DailyReport,
    elapsed_seconds: int,
) -> None:
    """每日任务整轮的通知（与单路线分开，标题/内容都是汇总口径）。"""
    if not live:
        return
    # 整轮耗时以 ``_run_daily`` 记的为准；调用方没填时用传进来的这份兜底。
    if report.elapsed_seconds <= 0:
        report.elapsed_seconds = elapsed_seconds
    # 用户手动停止不发送结果通知。
    if report.stopped_by_user:
        return
    if report.aborted_reason:
        title = "第七史诗：每日任务中途中止"
    elif report.any_failed:
        title = "第七史诗：每日任务完成（有失败）"
    elif any(outcome.status == "awaiting_confirmation" or outcome.closeout_warning
             for outcome in report.outcomes):
        title = "第七史诗：每日任务有结果待确认"
    elif any(outcome.status in {"not_supported", "skipped"} for outcome in report.outcomes):
        title = "第七史诗：每日任务有未执行"
    elif report.any_incomplete:
        title = "第七史诗：每日任务有未完成"
    elif report.any_normal_end:
        title = "第七史诗：每日任务正常结束"
    else:
        title = "第七史诗：每日任务已完成"
    # QQ 只转发桌面结果卡的明细，不重新汇总或省略字段。
    try:
        send_qqbot_c2c(title, report.notification_text())
    except Exception as notification_error:  # noqa: BLE001 —— 通知挂了不改结论
        print(f"QQ 通知失败：{type(notification_error).__name__}", flush=True)


def _load_params(path: str | None, selected: list[str]) -> dict[str, dict[str, Any]]:
    """仅未传文件时沿用默认设置。显式交接的本轮设置不能静默回退。"""
    from auto_game_unified.games.epic7.route_options import clean, options_for

    if path is None:
        return {}
    message = "本次任务设置缺失或无效，未启动。请重新确认资源开关和数量上限。"
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RuntimeError(message) from None
    if not isinstance(payload, dict):
        raise RuntimeError(message)
    result = {}
    for mode in selected:
        options = options_for(mode)
        if not options:
            continue
        raw = payload.get(mode)
        if not isinstance(raw, dict):
            raise RuntimeError(message)
        for option in options:
            if option.depends_on and raw.get(option.depends_on[0]) != option.depends_on[1]:
                continue
            value = raw.get(option.key)
            if option.kind == "choice":
                valid = value in [key for key, _ in option.choices]
            elif option.kind == "roster":
                valid = isinstance(value, list) and all(isinstance(name, str) for name in value)
            else:
                valid = type(value) is int and option.minimum <= value <= option.maximum
            if not valid:
                raise RuntimeError(message)
        result[mode] = clean(mode, raw)
    return result


def _run_daily(
    args: argparse.Namespace, *, sleep: Callable[[float], None] | None = None,
    raw_landscape_capture: bool = True,
) -> int:
    with vision_execution(args.window_backend):
        return _run_daily_scoped(args, sleep=sleep, raw_landscape_capture=raw_landscape_capture)


def _run_daily_scoped(
    args: argparse.Namespace, *, sleep: Callable[[float], None] | None = None,
    raw_landscape_capture: bool = True,
) -> int:
    """跑「每日任务」编排。退出码沿用单路线那套：0 全成 / 1 有失败 / 130 手动停。"""
    started_at = time.monotonic()
    selected = _parse_daily_selection(args.daily_tasks)
    if raw_landscape_capture:
        # 只给已迁移路线做同批原图回放；不能用旧取图静默补齐一次「通过」。
        if any(get_mode(mode).build_content_machine is None for mode in selected):
            raise SceneEvidenceUnconfirmed("组合含未登记原图状态机的路线，未启动组合")
    if args.countdown_reminder == "off":
        print("支线倒计时提醒已关闭，本次不执行收尾巡检。", flush=True)

    telemetry = telemetry_poc.route_session(DATA_ROOT, PRODUCT_VERSION, args.window_backend, args.live)

    def report_start(mode: str) -> None:
        if telemetry is not None:
            telemetry.start(mode)
        if args.stop_file:
            print(progress_line(mode, STARTED), flush=True)

    def report_outcome(outcome: DailyOutcome) -> None:
        if telemetry is not None:
            telemetry.finish(outcome)
        if not args.stop_file:
            return
        # A preflight or constructor can fail before a Runtime has captured anything.
        if outcome.status == "failed" and os.environ.get(FAILURE_WINDOW_ENV):
            try:
                FailureHistory().save(
                    DATA_ROOT / "runtime_diagnostics" / f"epic7_{outcome.mode}", outcome.detail,
                    stack=outcome.failure_stack,
                )
            except OSError as error:
                print(f"故障信息留存失败：{error}", flush=True)
        print(outcome.progress_line(), flush=True)

    try:
        params = _load_params(args.params_file, selected)
    except RuntimeError as error:
        print(error, flush=True)
        return 1
    report = run_daily_tasks(
        selected=selected,
        cycles_override=_parse_daily_cycles(args.daily_tasks),
        dry_run=not args.live,
        window_backend=args.window_backend,
        stop_file=Path(args.stop_file) if args.stop_file else None,
        params=params,
        # 回放测试用：把等待换成「立即返回」，往下透传到每条路线的 run_mode。
        run_mode=functools.partial(run_mode, sleep=sleep, raw_landscape_capture=raw_landscape_capture),
        build_probe=lambda: _build_daily_probe_reading_account(
            window_backend=args.window_backend,
            stop_file=Path(args.stop_file) if args.stop_file else None,
            sleep=sleep,
            raw_landscape_capture=raw_landscape_capture,
        ),
        # 段间回大厅也走「按路线分流」这条口径（见 HomeReturn）。
        build_home_return=lambda navigator, runtime, mode: HomeReturn(
            navigator, runtime, mode=mode
        ),
        # 游戏提醒开启时执行只读巡检，同账号按间隔读取，异常不覆盖整轮结果。
        inspect=(
            (
                lambda: _inspect_countdown_with_interval(
                    window_backend=args.window_backend,
                    stop_file=Path(args.stop_file) if args.stop_file else None,
                    sleep=sleep,
                    raw_landscape_capture=raw_landscape_capture,
                )
            )
            if args.countdown_reminder == "on"
            else None
        ),
        on_outcome=report_outcome if args.stop_file or telemetry is not None else None,
        on_start=report_start if args.stop_file or telemetry is not None else None,
    )
    elapsed = _elapsed_seconds(started_at)
    if report.elapsed_seconds <= 0:
        report.elapsed_seconds = elapsed
    _notify_daily(live=args.live, report=report, elapsed_seconds=elapsed)
    _print_run_report(report)
    if report.stopped_by_user:
        return 130
    if report.aborted_reason or report.any_failed:
        return 1
    return 0


def _print_run_report(report: DailyReport) -> None:
    # 进度条与会话存档依赖「每日任务汇总：」前缀。
    print(f"{SUMMARY_PREFIX}{report.summary_line()}", flush=True)
    # 逐条明细另走一组行：界面结果卡只读这些行，不去解析任何路线日志。
    for line in report.result_lines():
        print(f"{RESULT_PREFIX}{line}", flush=True)


def _apply_fixed_cycles(args: argparse.Namespace) -> None:
    """次数由游戏规则决定的路线（``cycles_editable=False``）直接填上默认次数。

    例：世界首领战每天上限就是 2 次、英雄合成跑完一遍列表就结束 —— 这些路线
    命令行**不必**再传 ``--max-cycles``。

    次数统一由 ``modes.MODE_SPECS`` 定义。

    ⚠️ 用 ``.get()`` 而不是 ``get_mode()``：``--mode`` 写了不存在的名字时，要让它
    照旧在后面 ``get_mode()`` 那里报错，不能在这里提前抛 —— 否则会抢在
    「实跑需要 --confirm RUN」等参数校验前面，报错信息变得莫名其妙。
    """
    if args.max_cycles is not None:
        return
    spec = MODE_SPECS.get(args.mode)
    if spec is not None and not spec.cycles_editable:
        args.max_cycles = spec.default_cycles


def _pc_live_precondition(window_backend: str) -> str | None:
    """PC 后端**实跑**前的窗口与权限前置检查，返回阻断原因（``None`` 表示可以跑）。

    为什么放在 CLI 边界而不是 ``run_mode``：``run_mode`` 要能被测试直接调用，
    而这条检查会去枚举真实窗口；放在命令行入口，既只跑一次，也不会拦住单测。

    为什么必须拦：Windows 的 UIPI 规定低权限进程不能往高权限窗口发输入。助手权限低于
    PC 客户端时，键鼠输入会被**静默**拦掉 —— 截图正常、识别正常、日志里每个动作都写
    「已点击」，游戏一动不动。这种故障看起来像模板过期或坐标算错，过去只能靠人猜。

    它不试图「自动提权」：提权要不要弹窗取决于那台机器的 UAC 设置，探不出来也不该猜。
    拦下来 + 给出下一步命令，比让 agent 在错的前提上试十分钟更有用。
    """
    if window_backend != "pc":
        return None
    # 延迟导入：模拟器路线不该为 PC 专用的检查付出启动开销。
    from auto_game_unified.desktop import preflight as preflight_module

    report = preflight_module.run_preflight(
        window_backend="pc", pc_input_mode=os.environ.get(PC_INPUT_ENV, PC_INPUT_BACKGROUND)
    )
    if report.status is preflight_module.PreflightStatus.PASS:
        return None
    return f"PC 后端实跑未就绪：{report.message}"


def _validate_live_args(args: argparse.Namespace) -> None:
    """实跑的**纯参数**校验：只读命令行，不枚举窗口。

    ``--max-cycles 0`` 与实跑传 ``--start-state`` 均不合法；参数校验先于环境预检。

    ``--daily`` 的次数写在 ``--daily-tasks`` 里，由 ``_parse_daily_cycles`` 在
    编排入口解析；这里不重复判。
    """
    if not args.live:
        return
    if args.confirm != "RUN":
        raise SystemExit("实跑模式需要附加参数：--live --confirm RUN")
    if args.daily:
        return
    # 次数下限以路线的 ``min_cycles`` 为准（正常 1；「刷书签」是 0 —— 只扫不刷新）。
    # 用 ``MODE_SPECS.get`` 而不是 ``get_mode``：``--mode`` 写了不存在的名字时，
    # 要让它照旧在后面 ``get_mode()`` 那里报错（同 ``_apply_fixed_cycles`` 的说明）。
    minimum = getattr(MODE_SPECS.get(args.mode), "min_cycles", 1)
    if args.max_cycles is None or args.max_cycles < minimum:
        raise SystemExit(
            "实跑模式要求 --max-cycles 为正数"
            if minimum > 0
            else "实跑模式的 --max-cycles 不能为负数"
        )
    from auto_game_unified.games.epic7.route_options import CUSTOM_COUNT_MAX

    spec = MODE_SPECS.get(args.mode)
    if spec is not None and spec.cycles_editable and args.mode not in OFFLINE_ROUTES and args.max_cycles > CUSTOM_COUNT_MAX:
        raise SystemExit(f"实跑模式的 --max-cycles 不能超过 {CUSTOM_COUNT_MAX}")
    if args.start_state is not None:
        raise SystemExit("--start-state 仅在空跑诊断模式可用")


def _guard_live_entry(args: argparse.Namespace) -> None:
    """实跑分发边界：参数校验 + PC 窗口/权限预检（单路线与每日任务共用）。

    四条边界：
    - 只在 ``--live`` 时生效，干跑不枚举窗口；
    - 先做纯参数校验（``_validate_live_args``），再碰 PC 预检：参数不合法时
      报参数错，不把「命令写错」误导成「环境没修好」；
    - 只有 ``--window-backend pc`` 才调用 PC 专用预检，模拟器一次也不调；
    - 每个 CLI 调用只走到这里一次。路线自己的业务前检（例如资源/次数闸门）
      不经过本函数，别把两者的次数混在一起算。
    """
    _validate_live_args(args)
    if not args.live:
        return
    if args.window_backend != "pc":
        return
    blocked = _pc_live_precondition(args.window_backend)
    if blocked is not None:
        raise SystemExit(
            f"{blocked}\n\n"
            "先自检看清楚：python -m auto_game_unified.tools.live_check --backend pc\n"
            "标准做法（怎么提权、怎么判失败）：docs/howto/live_verification.md"
        )


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    finally:
        telemetry_poc.close()


def _main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    # 输入通道是进程级设置：写进环境供 ``_build_runtime`` 读取（桌面端的子进程
    # 也走同一条路，见 desktop/worker.py）。放在这里统一落，避免两条入口各写一遍。
    # ⚠️ 只在 CLI **显式传参**时写：否则 Worker 设好的 background 会被默认值覆盖。
    if args.pc_input_mode is not None:
        os.environ[PC_INPUT_ENV] = args.pc_input_mode
    if args.offline_probe is not None:
        # 打包验证走这里：不判 --live、不建 runtime、不碰窗口。
        return _run_offline_probe(
            args.offline_probe,
            Path(args.stop_file) if args.stop_file else None,
        )
    # 单路线和每日任务在分发前统一校验实跑参数及 PC 环境。
    if not args.daily:
        _apply_fixed_cycles(args)
    _guard_live_entry(args)
    if args.daily:
        # `--mode` 此时无意义（它有默认值 "arena"，无法可靠区分「用户显式传了」），
        # 所以不报错、直接忽略 —— 界面与命令行都不会同时传这两个。
        return _run_daily(args)
    # 实跑次数下限与 --start-state 由 _guard_live_entry 校验。
    spec = get_mode(args.mode)
    try:
        start_state = spec.resolve_state(args.start_state)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    started_at = time.monotonic()
    telemetry = telemetry_poc.route_session(DATA_ROOT, PRODUCT_VERSION, args.window_backend, args.live)

    def report_outcome(
        status: str, elapsed: int, detail: str = "", result: RunResult | None = None,
        *, notify: bool = True, error: BaseException | None = None,
    ) -> None:
        confirmed = interrupted_player_cycles(error, args.mode)
        outcome = DailyOutcome(
            mode=args.mode,
            label=spec.label,
            status=status,
            detail=detail,
            elapsed_seconds=elapsed,
            cycles=result.completed_cycles if result is not None else confirmed,
            target_cycles=args.max_cycles if result is not None or confirmed is not None else None,
            outcome_summary=result.outcome_summary if result is not None else None,
            note=getattr(result, "note", None),
            closeout_warning=result.closeout_warning if result is not None else None,
            natural_end=getattr(result, "natural_end", False),
            resource_reason=getattr(result, "resource_reason", None),
        )
        if telemetry is not None:
            telemetry.finish(outcome)
        report = DailyReport(outcomes=[outcome], elapsed_seconds=elapsed)
        if notify:
            _notify_live(live=args.live, report=report)
        _print_run_report(report)

    if args.stop_file:
        print(progress_line(args.mode, STARTED), flush=True)
    if telemetry is not None:
        telemetry.start(args.mode)
    try:
        result = run_mode(
            spec=spec,
            dry_run=not args.live,
            max_cycles=args.max_cycles,
            start_state=start_state,
            window_backend=args.window_backend,
            stop_file=Path(args.stop_file) if args.stop_file else None,
            # 单路线命令行同样读路线可选项；没有该文件时按默认行为执行。
            params=_load_params(args.params_file, [args.mode]).get(args.mode, {}),
        )
    except ManualStop as error:
        print(f"手动停止 模式={args.mode} 原因={error}", flush=True)
        report_outcome("stopped", _elapsed_seconds(started_at), str(error), notify=False, error=error)
        return 130
    except PurchaseReceiptUnclear as error:
        elapsed = _elapsed_seconds(started_at)
        report_outcome("awaiting_confirmation", elapsed, str(error), error=error)
        return 1
    except RuntimeError as error:
        elapsed = _elapsed_seconds(started_at)
        print(f"运行失败 模式={args.mode} 原因={error}", flush=True)
        report_outcome("failed", elapsed, str(error), error=error)
        return 1
    except Exception as error:
        elapsed = _elapsed_seconds(started_at)
        report_outcome("failed", elapsed, str(error), error=error)
        raise

    # 自然终点与正常完成使用同一结果状态；退出码仍按协议保留。
    completed_like = not result.resource_exhausted or result.natural_end
    status = "completed" if completed_like else "resource"
    elapsed = _elapsed_seconds(started_at)
    record = f" 战绩=({result.outcome_summary})" if result.outcome_summary else ""
    print(
        f"运行结束 模式={args.mode} 轮次={result.completed_cycles}{record}",
        flush=True,
    )
    if result.closeout_warning:
        print(f"收尾待确认 模式={args.mode} 原因={result.closeout_warning}", flush=True)
    report_outcome(status, elapsed, result=result)
    if getattr(result, "closeout_aborted", False) is True:
        return 1
    return 2 if result.resource_exhausted else 0


def cli_entry(argv: list[str] | None = None) -> int:
    """Direct command-line runs use the same bounded incident session as the GUI."""
    if os.environ.get(FAILURE_WINDOW_ENV):
        return main(argv)
    args = parse_args(argv)
    if args.offline_probe is not None:
        return main(argv)
    # Keep the CLI's original validation and exit semantics. Diagnostic errors
    # must never replace a task failure or prevent it from starting.
    try:
        from auto_game_unified.desktop.legacy_diagnostics import migrate_legacy_diagnostics

        removed, omitted = migrate_legacy_diagnostics(DATA_ROOT, MODE_SPECS)
        if removed:
            print(f"旧诊断归档 清理文件={removed} 保留策略省略={omitted}", flush=True)
    except OSError as error:
        print(f"旧诊断归档失败：{error}", flush=True)
    try:
        temporary = create_session(DATA_ROOT)
    except OSError as error:
        print(f"诊断会话创建失败，诊断归档不可用：{error}", flush=True)
        # Never fall back to independent PNG writes when ZIP storage is unavailable.
        os.environ[FAILURE_WINDOW_ENV] = DISABLED_SESSION
        try:
            return main(argv)
        finally:
            os.environ.pop(FAILURE_WINDOW_ENV, None)
    with temporary as directory:
        first = Path(directory) / "first_failure.zip"
        os.environ[FAILURE_WINDOW_ENV] = str(first)
        exit_code = 1
        try:
            exit_code = main(argv)
            return exit_code
        except KeyboardInterrupt:
            exit_code = 130
            raise
        finally:
            os.environ.pop(FAILURE_WINDOW_ENV, None)
            latest = first.with_name("latest_run.zip")
            checkpoint = first.with_name("current_checkpoint.zip")
            incident = next((path for path in (first, latest, checkpoint) if path.is_file()), None)
            if incident is None and first.with_name(UNKNOWN_POPUP_ARCHIVE).is_file():
                incident = latest
            if incident is not None:
                try:
                    from auto_game_unified.desktop.report import export_failure_report

                    modes = _parse_daily_selection(args.daily_tasks) if args.daily else [args.mode]
                    cycles = (_parse_daily_cycles(args.daily_tasks) if args.daily else
                              {args.mode: args.max_cycles} if args.max_cycles is not None else {})
                    path = export_failure_report(
                        root=DATA_ROOT, modes=modes, cycles=cycles, backend=args.window_backend,
                        pc_input_mode=args.pc_input_mode or os.environ.get(PC_INPUT_ENV, PC_INPUT_BACKGROUND),
                        exit_code=exit_code, last_output="",
                        incident_path=incident, latest_snapshot=(
                            incident != first and exit_code in {0, 2, 130}
                        ),
                    )
                    print(f"诊断包={path}", flush=True)
                except Exception as error:
                    print(f"诊断包生成失败：{error}", flush=True)


if __name__ == "__main__":
    # CLI 控制台不支持的字符采用替换输出，避免日志编码异常中断业务。
    # 仅 CLI 入口配置，不在 import 时改变调用方 stdout/stderr。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    raise SystemExit(cli_entry())
