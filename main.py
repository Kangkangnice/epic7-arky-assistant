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

from auto_game_unified.core.account import set_current
from auto_game_unified.core.countdown import (
    recent_reading_note,
    save_countdown,
    save_ended,
)
from auto_game_unified.core.data_paths import data_root
from auto_game_unified.core.failure_history import FAILURE_WINDOW_ENV, FailureHistory
from auto_game_unified.core.matcher import find_template, load_template
from auto_game_unified.core.vision_session import current_tracker, route_vision_execution, vision_execution
from auto_game_unified.core.hotkey import WindowsPStopHotkey
from auto_game_unified.core.qqbot import send_qqbot_c2c
from auto_game_unified.core.recovery import RecoveryGate
from auto_game_unified.core.safety_reporting import (
    RecoveryStopped, interrupted_cycles, preserve_terminal_error, remember_completed_cycles,
    report_closeout_log,
)
from auto_game_unified.core.runtime import ManualStop, PurchaseReceiptUnclear, Runtime, SceneEvidenceUnconfirmed
from auto_game_unified.core.window import Epic7Window
from auto_game_unified.core.pc_window import (
    PC_INPUT_ENV,
    PC_INPUT_BACKGROUND,
    PC_INPUT_MODES,
    Epic7PcWindow,
)
from auto_game_unified.games.epic7.account_profile import read_account
from auto_game_unified.games.epic7.daily_tasks import (
    DAILY_TASKS,
    DailyOutcome,
    DailyReport,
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
    MODE_LABELS,
    MODE_SPECS,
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
# 中文名从 ``modes.MODE_SPECS`` 派生（那边是唯一来源），本模块不再自己写一份。
# 以前这里是第二张表，与 ``navigation.MODE_LABELS`` 各自维护 ⇒ 实测漂移过
# （survivor 一处有、一处没有）。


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
    """这一轮对外展示的**实际完成量**。

    多数路线的 ``completed_cycles`` 就是它跑成的轮数，直接用。但世界首领战靠
    「今日次数用完」收工、``machine.completed_cycles`` 恒为 0，场次另记在
    ``runner.battles_done`` —— 2026-12-05 现场因此显示「0/2 轮 · 完成首领战 2 场」。

    让 runner 用可选钩子 ``reported_cycles(completed)`` 自报展示值，默认就是
    ``completed``；只有确实另记了场次的路线才覆写它。
    """
    hook = getattr(runner, "reported_cycles", None)
    if callable(hook):
        measured = hook(completed)
        if isinstance(measured, int):
            return measured
    return completed


def _remember_runner_progress(error: BaseException, runner: Any) -> None:
    """Snapshot only the existing confirmed counter, before any recovery input."""
    try:
        completed = getattr(getattr(runner, "machine", None), "completed_cycles", None)
        if type(completed) is int and completed >= 0:
            remember_completed_cycles(error, _reported_cycles(runner, completed))
    except Exception as snapshot_error:
        error.add_note(f"已完成量读取失败：{snapshot_error}")


def _elapsed_seconds(started_at: float) -> int:
    return max(0, round(time.monotonic() - started_at))


def _notify_live(
    *,
    live: bool,
    mode: str,
    status: str,
    elapsed_seconds: int,
    completed_cycles: int | None = None,
    target_cycles: int | None = None,
    outcome_summary: str | None = None,
    error: Exception | None = None,
) -> None:
    if not live:
        return

    label = MODE_LABELS[mode]
    titles = {
        "completed": f"第七史诗：{label}已完成",
        "resource": f"第七史诗：{label}资源不足",
        "failed": f"第七史诗：{label}运行失败",
        "awaiting_confirmation": f"第七史诗：{label}结果待确认",
    }
    lines = [f"模式：{label}", f"耗时：{elapsed_seconds} 秒"]
    if completed_cycles is not None and target_cycles is not None:
        lines.insert(1, f"完成轮数：{completed_cycles}/{target_cycles}")
    if outcome_summary is not None:
        # 紧跟在「完成轮数」后面（没有那一行时就紧跟「模式」），仍在「耗时」之前。
        lines.insert(len(lines) - 1, f"战绩：{outcome_summary}")
    if error is not None:
        lines.insert(1, f"原因：{error}")
        lines.append(
            f"诊断目录：{DATA_ROOT / 'runtime_diagnostics' / f'epic7_{mode}'}"
        )
    title = titles[status]
    body = "\n".join(lines)
    # 单一通道：没配就安静跳过，挂了也不影响退出码。
    try:
        send_qqbot_c2c(title, body)
    except Exception as notification_error:
        print(
            f"QQ 通知失败：{type(notification_error).__name__}",
            flush=True,
        )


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
) -> Runtime:
    calibration = None
    if window_backend == "pc":
        game_window = Epic7PcWindow()
        # 输入通道：默认后台（2026-11-09 用户拍板，后台点击已实跑正常）；
        # 界面/命令行显式传 foreground 才会抢前台。
        game_window.set_input_mode(
            os.environ.get(PC_INPUT_ENV, PC_INPUT_BACKGROUND)
        )
        calibration = game_window.ensure_render_size()
    else:
        game_window = Epic7Window()
        game_window.activate()
    stop_requested = _make_stop_requested(dry_run, stop_file)

    runtime = Runtime(
        capture=game_window.capture,
        click=game_window.click,
        # 滑动：模拟器走 adb 注入；PC 端 2026-11-02 起也实现了（SendInput 拖拽），
        # 刷书签 / 骑士团捐赠 / 迷宫强化石 / 幸存者 四条路线因此才可能移植。
        swipe=(
            game_window.swipe
            if getattr(game_window, "swipe", None) is not None
            else None
        ),
        # 滚轮：只有 PC 客户端实现（2026-11-09）。Episode 时间轴那类**拖拽无效、
        # 只能滚**的列表要用它；模拟器没有滚轮概念，传 None ⇒ 调到时抛错。
        wheel=getattr(game_window, "wheel", None),
        wake=game_window.wake,
        back=game_window.back,
        dry_run=dry_run,
        diagnostic_dir=DATA_ROOT / "runtime_diagnostics" / f"epic7_{mode}",
        log_path=DATA_ROOT / "runtime_logs" / f"epic7_{mode}.log",
        stop_requested=stop_requested,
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
    if window_backend == "pc" and stop_requested is not None:
        game_window.set_capture_stop_check(runtime.check_stop)
    if not dry_run and window_backend == "emulator":
        # 实跑才需要点击通道，开跑前自检一次：模拟器重启后 host 侧 adb server
        # 常还挂在旧连接上（设备 offline），此时画面看得见、点不动，
        # 上层只会看到「点击验收无效」并把整条路线打挂。
        # ⚠️ 必须放在接上日志出口**之后**：自检过程说的每一句（探了几次、
        # 重启了 adb 还是模拟器）都靠这个出口落盘。放前面时这些话一条都打不出来
        # （2026-10-04 实测全仓库只剩 2 条自检记录，且都不是开跑前那次），
        # 事后只能猜到底发生了什么。
        game_window.ensure_input_channel()
    if calibration is not None:
        runtime.log(
            "模式=PC初始化 "
            f"调整前={calibration.before.width}x{calibration.before.height} "
            "目标=1920x1080 "
            f"调整后={calibration.after.width}x{calibration.after.height} "
            f"是否调整={'是' if calibration.adjusted else '否'} "
            "识别画布=1982x1132 模板来源=templates（共享素材，PC 覆盖图已关闭）"
        )
    return runtime


class _ResumeWatch:
    """「回大厅」途中的接力观察窗。

    每确认一帧稳定画面就被问一次；一旦探针认出本路线的接力点，记下落点并返回 True，
    让 ``return_home`` 当场停止返回。只认第一次命中，之后一律 True（探针本身要跑模板
    匹配，不重复烧算力）。

    ``asked`` 记「探针**真的被执行过**多少帧」。``_enter_mode`` 靠它验证接线真的通：
    探针挂上了、但启动流程忘了把它交给 ``return_home``，静态看一切正常，只有跑一遍
    才现形。计数写在调用**之前**：探针抛异常时也该算问过（那属于判据的毛病，
    不是接线的毛病，别把两种故障混成一条报错）。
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
    """"回大厅"这一步的统一入口：**10 条路线一律走 v2**。

    ⚠️ 这里原本是「这条路线走新流程还是老流程」的分派器（一张 ``HOME_RETURN_V2_MODES``
    白名单 + 一段 ``if``）。2026-09-26 用户拍板「肯定要替换的，怎么可能并存呢」，
    白名单整表删除、**老流程整段删除**，所以现在**没有分叉了**：本对象只是把调用
    转给 ``Epic7Navigator.return_home``（它自己就是 v2 的薄封装）。

    为什么要继续留这么一个对象，而不是让 4 个调用点直接 ``navigator.return_home()``：

    - **可替换**。「回大厅」是条慢路径（真跑要走好几个页面），测试想拿假实现顶掉
      它来单测别的逻辑时，替换这一个对象就行，不用去动 ``Epic7Navigator``
      身上那套真实能力。
    - **日志/调试**：``repr`` 里带路线名，出问题时一眼能看出是谁在回家。

    接口与导航器同形：``(*, stop_probe=None)``，返回「到家」的那一帧。
    """

    def __init__(
        self,
        navigator: Epic7Navigator,
        runtime: Runtime,
        *,
        mode: str,
    ) -> None:
        self._navigator = navigator
        self._runtime = runtime
        self._mode = mode

    def __call__(
        self, *, stop_probe: Optional[Callable[[np.ndarray], bool]] = None
    ) -> np.ndarray:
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

    普通收尾失败不得替换原故障。但人工停止必须结束整轮，并保留原故障及已完成量。

    另外**不再问用户**、也不重试 —— 异常现场已经存档（diagnostic），回家只是顺手
    收拾一下，不是纠错。``cause`` 只写进日志，用来按首个故障归类；不在这里处理它。
    """
    cause_fields = _cause_fields(cause)
    try:
        home_return()
    except ManualStop as stop:
        stopped = RecoveryStopped(stop, cause)
        preserve_terminal_error(
            stopped, runtime.log,
            f"模式={mode} 异常收尾=回首页被手动停止 处理=放弃收尾{cause_fields}",
        )
        raise stopped from (cause if cause is not None else stop)
    except Exception as error:  # noqa: BLE001 —— 绝不能盖掉真正的错因
        message = (
            f"模式={mode} 异常收尾=回首页失败 "
            f"原因={type(error).__name__}: {_exception_summary(error)} "
            f"处理=已忽略（原异常照旧抛出）{cause_fields}"
        )
        preserve_terminal_error(cause if cause is not None else error, runtime.log, message)
    else:
        message = f"模式={mode} 异常收尾=已回到首页 状态=可以衔接下一个任务{cause_fields}"
        if cause is not None:
            preserve_terminal_error(cause, runtime.log, message)
        else:
            runtime.log(message)


def _enter_mode(
    spec: ModeSpec,
    machine: Any,
    navigator: Epic7Navigator,
    runtime: Runtime,
    home_return: HomeReturn,
) -> None:
    """把游戏送进本路线的起始位置。

    默认行为是「一路返回大厅 → 按路线重新导航进去」。带接力探针的路线改成边走边看：
    第一帧就落在接力点上就直接从那一步接着跑（停在准备战斗就继续打，不再退回对手列表重选）；
    落在别的支线页面上就照旧一路返回，而且**每返回一页都再看一眼**，中途扫到接力点就地接管，
    否则一直返回到大厅再走老流程。
    """
    if spec.resume_probe is None:
        lobby_screen = home_return()
        navigator.navigate(spec.name, lobby_screen=lobby_screen)
        return
    watch = _ResumeWatch(spec.resume_probe, machine, navigator)
    resume_screen = home_return(stop_probe=watch)
    # 接线检查：`return_home` 的两条正常返回路径都在问过探针**之后**，
    # 所以「返回了却没问过」只可能是接线断了（比如 stop_probe 忘了传）。
    # 这时候探针等于白写 —— 人停在半路照样退回大厅重走，而日志里一片祥和。
    if watch.asked == 0:
        raise RuntimeError(
            f"路线 {spec.name} 挂了接力探针，但「回大厅」途中一次都没问过它；"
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


def _install_finish_home(
    runner: Any,
    home_return: Optional[HomeReturn],
    runtime: Runtime,
    *,
    mode: str,
    on_warning: Callable[[str, bool, bool], None],
) -> None:
    """给路线装上「收尾回首页」钩子。

    契约（由 Runner 侧声明，见 ``ModeRunnerBase._close_out``）：**绝不抛异常**，
    失败返回原因字符串、成功返回 ``None``。另将警告传给运行结果，保留业务退出码。

    为什么不能直接让 ``return_home()`` 抛到外面：任务本身已经成功了（跑满轮次 /
    资源耗尽都算正常结论），不能因为「没走回家」就让整次运行报失败 —— 用户看到的
    会是「运行失败」，而实际上该干的活都干完了。

    ⚠️ **还没接「收尾回首页」的路线**（``games/epic7/finish_home.FINISH_HOME_EXEMPT``）：
    目前只有 ``survivor`` 一条，理由与取舍见那张表。**其余 9 条全部已接**（2026-09-25 完成）。

    ⚠️ 干跑 / 不需要导航的路线传进来的 ``home_return`` 是 ``None``，这里直接不装 ——
    少了钩子，Runner 那边就是「零行为」，不需要各处加 dry_run 特判。
    """
    # 「每条路线都得对收尾表态」的自查在这里触发（import 阶段就报错，不会拖到串任务时）。
    # 放在本函数里是为了让它跟着「收尾回首页」这一整套规矩走，且不必动 modes.py。
    _assert_finish_home_declared()
    # 「每个公共流程都得对『动作验收』表态」的自查，同样在这里触发。
    #
    # ⚠️ **这一行是补上去的，原因值得记一笔**：`public_flow_verification` 那两个
    # `assert_*` 刚写出来时**只有测试在调**，生产代码一处都没有 ——
    # 也就是说文档承诺的「加载期报错」跟 `modes._assert_resume_declared` 一样
    # 是句空话。用户 2026-09-25 的原话是「我希望以后这些这个东西可以避免
    # **以文档和代码的形式严格遵循**」——「只在测试里跑」不算代码约束。
    #
    # 反向护栏（扫源码的 `assert_module_inventory_matches`）**不在这里调**：
    # 它要读磁盘源码，是开发期的检查，放在 `tests/test_public_flow_verification.py`
    # 里每次跑测试都过一遍就够，不该让每次实跑都去扫一遍文件。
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
            # 先登记停止事实；附加日志失败不能把已完成的业务改成失败。
            warning = "用户手动停止"
            on_warning(warning, True, False)
            report_closeout_log(runtime, f"模式={mode} 收尾=回首页被手动停止 处理=放弃收尾")
            return warning
        except (SharedNoticeCloseUnconfirmed, SceneEvidenceUnconfirmed) as error:
            warning = str(error)
            on_warning(warning, False, True)
            preserve_terminal_error(error, runtime.record_failure, error)
            return warning
        except Exception as error:  # noqa: BLE001 —— 契约要求绝不外抛
            warning = f"{type(error).__name__}: {error}"
            on_warning(warning, False, False)
            return warning
        warning = report_closeout_log(
            runtime, f"模式={mode} 收尾=已回到首页 状态=可以衔接下一个任务",
        )
        if warning is not None:
            warning = f"已确认回首页；{warning}"
            on_warning(warning, False, False)
        return warning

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
    # 回放测试用：把等待换成「立即返回」。生产不传，行为不变。
    # 安全性：runner 的超时判断读 ``runtime.now``，回放里那是按帧数推进的虚拟时钟
    # （``monotonic=lambda: ticks / 4``），sleep 不参与任何判断 —— 换掉它只去掉真实等待。
    sleep: Callable[[float], None] | None = None,
) -> RunResult:
    # 路线级的运行前闸门（比如「刷书签会真花钱，没实证过就不许实跑」）。
    # ⚠️ 必须留在建 runtime **之前**：闸门拦下的路线，不该先开一个窗口再报错。
    # 闸门本体与路线绑在 ``modes.MODE_SPECS`` 里，这里不认识任何具名路线。
    if spec.preflight is not None:
        blocked = spec.preflight(spec.name, dry_run)
        if blocked is not None:
            raise RuntimeError(blocked)
    runtime = _build_runtime(
        spec.name,
        dry_run,
        window_backend=window_backend,
        stop_file=stop_file,
    )
    if not dry_run:
        runtime.vision_tracker = current_tracker()
    # 路线、导航和全局弹窗从同一共享模板根取图。
    production_root = ROOT / "games" / "epic7" / "templates"
    validate_production_resources(production_root)
    template_root = resolve_template_dir(production_root, window_backend)
    # 先把状态机建好：接力探针要用它的锚点去认画面（只认，不点）。
    machine: Any = spec.build_machine(template_root, start_state)
    navigator = None
    home_return = None
    if not dry_run:
        guard = (
            Epic7GlobalPopupGuard(
                load_network_reconnect_templates(template_root / "global"),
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
                # 「世界首领辅助队伍奖励」弹窗（同僚团员借了你的辅助队伍并拿到奖励后，
                # 进世界首领战主页时弹出）。与上面三个骑士团弹窗同目录、同形同理由。
                # ⚠️ 2026-10-19 那次「世界首领战 ✗」就是它：弹窗把底页压暗 ⇒ 主页认不出来
                # ⇒ 导航转场 `骑士团主页 → worldboss_home` 一路等到超时。
                worldboss_support_reward_templates=load_worldboss_support_reward_templates(
                    template_root / "navigation"
                ),
                # 「段位升级奖励」弹窗：竞技场打完一局、点掉「段位提升」之后紧接着弹出的
                # 第二层，首次升至某段位才出现一次。与上面那个同目录（都盖在底页上）。
                # ⚠️ 2026-10-20 08:02 那次「竞技场 ✗」就是它：竞技场没有任何判据认它
                # ⇒ 转场一路等到 45 秒上限。放到守卫里，任何路线撞上都能消掉。
                arena_rank_reward_templates=load_arena_rank_reward_templates(
                    template_root / "navigation"
                ),
                # 「战斗记录」弹窗：**进竞技场时就弹**的防守战报 / 段位变动通知
                # （与上面那层「打完一局才弹」的段位奖励不是一件事）。
                # ⚠️ 2026-10-30 18:27 那次「竞技场 ✗」就是它：它盖住对手列表 ⇒
                # 导航判不出页面 ⇒ 只等 129 秒后转场失败；随后回家又栽在快捷菜单上，
                # **整轮每日任务只跑完竞技场一条就中止**，后面 5 条路线一条没跑。
                battle_record_templates=load_battle_record_templates(
                    template_root / "navigation"
                ),
                # 「新的每周排名开始！」：每周结算后进竞技场时一次性弹出的段位重置通知。
                # ⚠️ 2026-11-09 08:52 那次竞技场 ✗ 就是它没登记：守卫认不出 ⇒
                # 导航只等 106 秒后报「竞技场模式选择 → arena_ready 失败」。
                weekly_rank_start_templates=load_weekly_rank_start_templates(
                    template_root / "navigation"
                ),
                # 「每周排名选择奖励」：紧跟在上面那道通知之后，要选一个奖励再领取。
                # ⚠️ 它点一下关不掉 —— 守卫按「领取按钮亮没亮」决定先点卡片还是点领取。
                # 选哪一张：2026-11-09 拍板默认钻石（左侧 800 天空石）；2026-11-16
                # 用户要求做成可选项（``weekly_reward``，另一个值是神秘书签）。
                # 路线没声明这个选项时 ``clean`` 返回空表 ⇒ 回落钻石，行为与旧版一致。
                weekly_rank_select_templates=load_weekly_rank_select_templates(
                    template_root / "navigation"
                ),
                weekly_reward=str(
                    _popup_preference(spec.name, params, "weekly_reward", "diamond")
                ),
                # 「骑士团成长Rank提升」弹窗：只在骑士团成长等级提升时出现（低频），
                # 但撞上就必然卡住整条路线 —— 2026-10-30 19:48 世界首领战那次 ✗ 就是它：
                # 从快捷菜单点「骑士团」后被它盖住，导航只等到 2 分钟上限报「转场失败」。
                # 同一层弹窗 10-08 的骑士团捐赠诊断帧里也出现过，一直没登记。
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
                # 2026-11-03：游戏按时间自己弹的两条，谁跑都会撞上。
                #   变更日期：把页面强制切回大厅 ⇒ 主线在「等待通关」干等 46 秒超时；
                #   登录奖励：不吃 ESC ⇒ 收尾「连按 2 次 ESC 页面不动」回首页失败。
                # 模板只有 PC 版，模拟器口径下 load 成 None ⇒ 该条整段跳过（行为不变）。
                date_change_templates=load_date_change_templates(
                    template_root / "global"
                ),
                # 「战斗开始」确认（2026-11-29 游戏新增）：队伍页点「开始战斗」后弹一道，
                # 点「不再显示」当日不再弹并直接开打。**不论哪条路线当天第一次开打都会
                # 撞上**，所以归守卫；守卫在等待转场的循环里也会跑，业务看不到这一页。
                battle_start_confirm_templates=(
                    load_battle_start_confirm_templates(template_root / "global")
                    if allow_battle_start_confirm
                    else None
                ),
                # 「骑士团活动」整屏页（PC 上 ESC 关不掉，会导致回首页失败、整链中止）。
                # 图只在 pc/ 里 ⇒ 模拟器加载成 None ⇒ 整段跳过，行为不变。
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
        # 「解锁缘分」弹窗：两端都注入（2026-11-22 模拟器主线也撞到了这层）。
        # template_root / "global" 在 PC 下是 TemplateDir（自动优先 pc/ 的 PC 字形图），
        # 模拟器下是普通 Path（用共享层的模拟器字形图）——loader / find / 阈值都不用分端。
        # 走的是包装 _find_popup 的轻量方案：守卫构造参数一字未改。
        guard = install_pc_only_popups(guard, template_root / "global")
        runtime.set_capture_guard(guard)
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
                # ⚠️ 回放测试把等待换成空函数时，导航必须用**同一份**（2026-12-02）：
                # 导航转场、ESC 收尾、等页面全是 `self.sleep(poll_seconds)` 上的真实
                # 等待，不跟着换就仍然在睡 —— 实测世界首领双方那个用例 40 秒里绝大
                # 部分都是这笔钱（全虚拟化后同一用例 7 秒，三方断言一字未改）。
                # 生产不传 `sleep`，这里回落到原来那个 `time.sleep`。
                sleep=time.sleep if sleep is None else sleep,
            )
            # 「回大厅」走新流程还是老流程，由这一个对象说了算（口径见 HomeReturn）。
            home_return = HomeReturn(navigator, runtime, mode=spec.name)
            try:
                _enter_mode(spec, machine, navigator, runtime, home_return)
            except ManualStop:
                raise
            except BaseException as error:
                # ⚠️ ``_enter_mode``（含里面的 ``navigator.navigate``）跑在下面
                # 「业务主循环」的 try 之外 —— 这里一旦炸，原本会直接逃出 ``run_mode``，
                # 每日任务只收到一个无声的 ``✗``，连原因都没有（2026-09-26 刷书签
                # 那次就是这么漏掉的）。所以这里先把原因记进日志、留一张诊断，
                # 再原样抛出让上层照常判定「本路线失败」。
                runtime.log(
                    f"模式={spec.name} 进入路线失败 "
                    f"原因={type(error).__name__}: {error}"
                )
                runtime.record_failure(error)
                raise
    runner_options: dict[str, Any] = {}
    # ⚠️ 这里**只**给闸门，不给任何「恢复」回调：2026-09-26 用户拍板
    # 「回家触发完之后，回到首页，说明这个就结束了，不可能会再回到这个任务」⇒
    # 「回大厅重新导航、然后接着跑」整段删除（连带 ``recover_to_mode`` /
    # ``report_blocked_recovery``）。闸门现在只剩「战斗中禁止打断」一个职责，
    # 由 battle_supervisor 上锁/解锁、unknown_screen 读它（见 core/recovery.py）。
    runner_options["recovery_gate"] = RecoveryGate()
    if sleep is not None:
        runner_options["sleep"] = sleep
    # 路线级的额外构造参数（比如竞技场实跑要落两个盘）。同样按注册表取，
    # 这里不认具名路线 —— 新增路线需要专属参数时，在 ``modes.py`` 注册项旁边写。
    if spec.runner_options is not None:
        runner_options.update(spec.runner_options(DATA_ROOT, dry_run, params or {}))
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
        # 用户按 P 喊停 ⇒ 一个字都不动游戏（这是全线统一口径，见 runner_base._close_out）。
        _remember_runner_progress(error, runner)
        raise
    except PurchaseReceiptUnclear as error:
        _remember_runner_progress(error, runner)
        preserve_terminal_error(error, runtime.record_failure, error)
        # 不可逆购买回执未明：弹窗与当前页面就是对账现场，一个字都不动游戏。
        # 必须在通用 BaseException 分支之前，否则会走 _try_return_home_after_failure
        # 把现场抹掉（2026-11-26 二次验收退回项）。
        preserve_terminal_error(
            error, runtime.log,
            f"模式={spec.name} 异常收尾=保留购买对账现场 原因={_exception_summary(error)} 处理=不回大厅直接结束",
        )
        raise
    except (SharedNoticeCloseUnconfirmed, SceneEvidenceUnconfirmed) as error:
        _remember_runner_progress(error, runner)
        preserve_terminal_error(error, runtime.record_failure, error)
        raise
    except BaseException as error:
        _remember_runner_progress(error, runner)
        # 异常也回家（**所有路线**，2026-09-26 起不再有白名单分叉）。
        # 用户 2026-09-25 拍板——「异常了也该走回大厅，包括战斗里，直接放弃这一局」。
        # 以前不回家的理由是「硬按 Back 可能把已承诺的战斗弄丢」，而 v2 处理这个问题
        # 的办法是**显式放弃**（暂停 → 放弃战斗 → 放弃确认），比撒手不管更干净。
        # ⚠️ 回家本身**绝不改退出码**：回到家也照旧往外抛，结论还是「运行失败」。
        preserve_terminal_error(error, runtime.record_failure, error)
        if home_return is not None:
            _try_return_home_after_failure(
                home_return, runtime, mode=spec.name, cause=error
            )
        raise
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
    parser.add_argument("--mode", choices=sorted(MODE_SPECS), default="arena")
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
            f"可选：{','.join(sorted(MODE_SPECS))}"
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
        overrides[name] = value
    return overrides


def _build_daily_probe(
    *,
    window_backend: str,
    stop_file: Path | None,
    sleep: Callable[[float], None] | None = None,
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
    )
    runtime.vision_tracker = current_tracker()
    production_root = ROOT / "games" / "epic7" / "templates"
    validate_production_resources(production_root)
    template_root = resolve_template_dir(production_root, window_backend)
    if template_root.shared_only:
        global_root = template_root / "global"
        navigation_root = template_root / "navigation"
        runtime.set_capture_guard(Epic7GlobalPopupGuard(
            load_network_reconnect_templates(global_root),
            date_change_templates=load_date_change_templates(global_root),
            login_reward_templates=load_login_reward_templates(global_root),
            knights_signin_templates=load_knights_signin_templates(navigation_root),
            arena_rank_reward_templates=load_arena_rank_reward_templates(navigation_root),
        ))
    navigator = Epic7Navigator(
        build_navigation_templates(template_root),
        runtime,
        template_root=template_root,
        # 段间回大厅也走同一个 `sleep`：回放里它是空函数，生产里是 `time.sleep`。
        sleep=time.sleep if sleep is None else sleep,
    )
    return runtime, navigator


def _build_daily_probe_reading_account(
    *,
    window_backend: str,
    stop_file: Path | None,
    sleep: Callable[[float], None] | None = None,
) -> tuple[Runtime, Epic7Navigator]:
    """建整轮用的探针，并**顺手确认这次是谁登录的**（2026-11-23 加）。

    为什么挂在这里：``run_daily_tasks`` 在跑第一条路线之前就建这个探针，那时用户
    刚点开始、游戏通常停在大厅 —— 是整轮里第一个能看见昵称的时刻。读到就写进进程
    环境（``core.account.set_current``），后续任何要记账的路线直接取，不必再逐层传参。

    读不到（半路开局、停在别的页面）就留空 = 未识别，收尾巡检还会再读一次兜底。
    **不沿用上一次的账号**：换了号又识别失败时，沿用等于把数据静默记到别人账上。
    """

    runtime, navigator = _build_daily_probe(
        window_backend=window_backend, stop_file=stop_file, sleep=sleep
    )
    try:
        screen = runtime.capture_unguarded() if window_backend == "pc" else runtime.capture()
        owner = read_account(screen) or {}
    except Exception:  # noqa: BLE001 —— 读账号失败不该让整轮开不起来
        owner = {}
    set_current(owner.get("name", ""), owner.get("rank", ""))
    return runtime, navigator


# 「支线故事」入口右侧那把小锁：挂着它说明这个号的支线还没解锁。
# 2026-11-22：新号跑到收尾巡检时，导航在这里报「页面[大厅]缺少导航锚点
# lobby_side_story」，日志看着像故障，其实只是没解锁 —— 先看一眼锁，直接给一句
# 「未解锁，已跳过」，不再让导航去撞一次。
_SIDE_STORY_LOCK_REGION = (1820, 400, 180, 80)
_SIDE_STORY_LOCK_THRESHOLD = 0.85


def _side_story_entry_locked(template_root: Path, screen: np.ndarray) -> bool:
    """大厅「支线故事」那一行挂着锁 ⇒ 这个号还没解锁（这趟巡检没有意义）。

    模板缺失时按「没锁」处理：这是提前跳过的**辅助**判据，不是主判据。
    缺图就退回原来的导航报错路径，比在这里另造一个错误更安全。
    """

    path = template_root / "navigation" / "lobby_side_story_locked.png"
    if not path.is_file():
        return False
    match = find_template(
        screen,
        load_template(str(path)),
        _SIDE_STORY_LOCK_THRESHOLD,
        region=_SIDE_STORY_LOCK_REGION,
        reference_size=(1982, 1132),
    )
    return match is not None


@route_vision_execution
def inspect_side_story_countdown(
    *,
    window_backend: str,
    stop_file: Path | None,
    sleep: Callable[[float], None] | None = None,
    respect_interval: bool = False,
) -> dict[str, Any] | None:
    """跑一趟**只读巡检**：走进支线 Episode 详情页，把刷新倒计时读下来并落盘。

    用户 2026-11-12 的要求原话是「在所有的路线跑完的最后，额外跑一次这个支线路线，
    进入到这个页面看一下它还有多长时间，把它记下来」。所以：

    - **只在每日任务整轮跑完之后**跑（挂载点是 ``_run_daily`` 传下去的 ``inspect``）；
    - **一步战斗都不打**：状态机带 ``countdown_only=True``，只点「支线故事标签」和
      「普通支线的入场」两下，到了 Episode 详情页读完就抛
      ``SideStoryCountdownRead`` 收工（安全边界写在 `_countdown_decision` 里）；
    - 读到的数写进 ``side_story_countdown.json``（见 ``core/countdown.py``），界面上
      挂在「今日游戏便签」的待办下面那一行。

    ⚠️ **为什么复用 ``run_mode`` + 一个改过的 ModeSpec，而不是另起一条路线**：
    进这条路要的东西（大厅导航链、全局弹窗守卫、收尾回首页、按平台挑模板）与
    「支线故事」那条路线**一模一样**，唯一差别是状态机多一个开关。另起一条路线得
    在 ``MODE_SPECS`` / ``ROUTES`` / 界面名单 / 前检 / 打包清单里各登记一遍
    （见 ``docs/EXTENDING.md`` 的注册与准入说明），而它对用户
    根本不是一个可选的任务 —— 它只是每日任务的收尾动作。

    ⚠️ **``name`` 必须保持 ``side_story``**：导航链是按 ``MODE_SPECS[名字]`` 查的
    （``navigation._plan_for``），换个名字第一跳就抛「导航不支持的模式」。
    代价只是日志与诊断目录跟那条路线共用一份 —— 它们本来就是同一件事的两面，
    日志里那一行 ``停止=支线刷新倒计时已读取`` 足够把两者分开。

    返回读到的 ``{"days", "hours"|"minutes", "raw"}``；读不到（OCR 缺依赖 / 没认出字）
    返回 ``None``。**任何失败都不该影响整轮每日任务的结论** —— 由调用方兜住。
    """

    base = get_mode("side_story")
    # 入口带锁（支线还没解锁）⇒ 这趟读不到任何东西，直接给一句明确结论收工。
    # 由 ``daily_tasks._run_inspect`` 兜成「支线刷新倒计时：未读取（…）」，不影响整轮。
    production_root = ROOT / "games" / "epic7" / "templates"
    validate_production_resources(production_root)
    template_root = resolve_template_dir(production_root, window_backend)
    probe_runtime, _ = _build_daily_probe(
        window_backend=window_backend, stop_file=stop_file, sleep=sleep
    )
    # 这一帧本来就是判「入口是否解锁」用的，而巡检只从大厅走进支线 ⇒ **此刻必然
    # 在大厅**，顺手拿它读一次「这次登录的是谁」，不额外截图、不额外等待。
    # 读不到就是 None，后面按「未识别账号」落共用账本（用户 2026-11-23 定：
    # 不沿用上次，避免把读数静默记到别人账上）。
    entry_frame = (
        probe_runtime.capture_unguarded()
        if respect_interval or window_backend == "pc"
        else probe_runtime.capture()
    )
    owner = read_account(entry_frame) or {}
    owner_name = str(owner.get("name", "") or "")
    owner_rank = str(owner.get("rank", "") or "")
    if respect_interval:
        recent = recent_reading_note(owner_name)
        if recent is not None:
            return {"account": owner_name, "rank": owner_rank, "skipped": recent}
    if _side_story_entry_locked(template_root, entry_frame):
        raise RuntimeError("支线故事入口未解锁，已跳过")
    # 状态机是 ``run_mode`` 内部建的，外面拿不到；用一个一格字典把它递出来。
    # （``countdown_read`` 记在状态机账本上，不在 ``RunResult`` 里 —— 那是路线结论，
    # 这里要的是「读到的数」，两者语义不同，硬塞会让 RunResult 长出一条只服务一次的字段。）
    built: dict[str, Any] = {}

    def build_countdown_machine(template_root: Path, state: str) -> Any:
        machine = build_side_story_machine(
            template_root / "side_story", state, countdown_only=True
        )
        built["machine"] = machine
        return machine

    spec = replace(
        base,
        # 巡检**不做接力**：接力点是「用户上次停在哪一步」，而巡检只认「从大厅重新走进去
        # 读数」这一条路。半路接着跑会把「停在关卡地图」变成「以为要打图」。
        resume_probe=None,
        build_machine=build_countdown_machine,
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
        # 「N分」读数（2026-11-29）：小时/分钟按原值各走各的键，不折算、不补假 0。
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
) -> dict[str, Any] | None:
    """用巡检入口确认的同一身份查缓存，保留离线回放的虚拟等待。"""
    replay_only = {} if sleep is None else {"sleep": sleep}
    return inspect_side_story_countdown(
        window_backend=window_backend, stop_file=stop_file, respect_interval=True, **replay_only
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
    # ⚠️ **用户手动按停止键 ⇒ 不发通知**（2026-10-30 用户要求）。
    #
    # 那是他自己做的事，人就在电脑前面 —— 再推一条"已手动停止"纯属打扰。
    # 通知只留给**程序自己跑出来的结论**（失败 / 中止 / 完成），
    # 也就是他不在看着的时候才需要手机响一下。
    # 单路线那边早就是这个口径（``ManualStop`` 直接返回 130、不通知），
    # 这里漏了，所以手动停也会推一条。
    if report.stopped_by_user:
        return
    if report.aborted_reason:
        title = "第七史诗：每日任务中途中止"
    elif report.any_failed:
        title = "第七史诗：每日任务完成（有失败）"
    elif report.any_incomplete:
        title = "第七史诗：每日任务有未完成"
    else:
        title = "第七史诗：每日任务已完成"
    # 通知是精简版：总账 + 每条一行，不带分项耗时。逐条明细留在界面结果卡里。
    try:
        send_qqbot_c2c(title, "\n".join(report.brief_lines()))
    except Exception as notification_error:  # noqa: BLE001 —— 通知挂了不改结论
        print(f"QQ 通知失败：{type(notification_error).__name__}", flush=True)


def _load_params(path: str | None) -> dict[str, dict[str, Any]]:
    """读界面传下来的路线参数（``{路线名: {参数名: 值}}``）。

    读不出来就当没有 —— **参数不该阻断整轮任务**，这与「存档读坏了不许崩」是同一条
    口径（见 ``desktop/session.py`` 的约定 1）。路线名在这里不校验：
    认不出的路线自然不会被任何 ``run_mode`` 取到。
    """
    if not path:
        return {}
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {name: dict(value) for name, value in payload.items() if isinstance(value, dict)}


def _run_daily(
    args: argparse.Namespace, *, sleep: Callable[[float], None] | None = None
) -> int:
    with vision_execution(args.window_backend):
        return _run_daily_scoped(args, sleep=sleep)


def _run_daily_scoped(
    args: argparse.Namespace, *, sleep: Callable[[float], None] | None = None
) -> int:
    """跑「每日任务」编排。退出码沿用单路线那套：0 全成 / 1 有失败 / 130 手动停。"""
    started_at = time.monotonic()
    selected = _parse_daily_selection(args.daily_tasks)
    if args.countdown_reminder == "off":
        print("支线倒计时提醒已关闭，本次不执行收尾巡检。", flush=True)

    def report_outcome(outcome: DailyOutcome) -> None:
        # A preflight or constructor can fail before a Runtime has captured anything.
        if outcome.status == "failed" and os.environ.get(FAILURE_WINDOW_ENV):
            try:
                FailureHistory().save(
                    DATA_ROOT / "runtime_diagnostics" / f"epic7_{outcome.mode}", outcome.detail
                )
            except OSError as error:
                print(f"故障信息留存失败：{error}", flush=True)
        print(outcome.progress_line(), flush=True)

    report = run_daily_tasks(
        selected=selected,
        cycles_override=_parse_daily_cycles(args.daily_tasks),
        dry_run=not args.live,
        window_backend=args.window_backend,
        stop_file=Path(args.stop_file) if args.stop_file else None,
        params=_load_params(args.params_file),
        # 回放测试用：把等待换成「立即返回」，往下透传到每条路线的 run_mode。
        run_mode=(
            run_mode if sleep is None else functools.partial(run_mode, sleep=sleep)
        ),
        build_probe=lambda: _build_daily_probe_reading_account(
            window_backend=args.window_backend,
            stop_file=Path(args.stop_file) if args.stop_file else None,
            sleep=sleep,
        ),
        # 段间回大厅也走「按路线分流」这条口径（见 HomeReturn）。
        build_home_return=lambda navigator, runtime, mode: HomeReturn(
            navigator, runtime, mode=mode
        ),
        # 收尾巡检（用户 2026-11-12 要求）：所有路线跑完之后，额外走一趟支线故事，
        # 把「剩余 N 天 N 小时」读下来。**只读**，一步战斗都不打；
        # 读不到不影响本轮结论（编排层兜住了，见 daily_tasks._run_inspect）。
        # 2026-11-30：界面「游戏提醒」关掉时整段不做；开着时同账号 24 小时只读一次。
        inspect=(
            (
                lambda: _inspect_countdown_with_interval(
                    window_backend=args.window_backend,
                    stop_file=Path(args.stop_file) if args.stop_file else None,
                    sleep=sleep,
                )
            )
            if args.countdown_reminder == "on"
            else None
        ),
        on_outcome=report_outcome if args.stop_file else None,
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
    # 「每日任务汇总：」这一行是进度条与会话存档的老契约，格式不动。
    print(f"每日任务汇总：{report.summary_line()}", flush=True)
    # 逐条明细另走一组行：界面结果卡只读这些行，不去解析任何路线日志。
    for line in report.result_lines():
        print(f"每日任务结果：{line}", flush=True)


def _apply_fixed_cycles(args: argparse.Namespace) -> None:
    """次数由游戏规则决定的路线（``cycles_editable=False``）直接填上默认次数。

    例：世界首领战每天上限就是 2 次、英雄合成跑完一遍列表就结束 —— 这些路线
    命令行**不必**再传 ``--max-cycles``。

    ⚠️ 次数只在 ``modes.MODE_SPECS`` 里定义一次。以前这里是三条写死的 ``if``
    （各带一个魔数），与交互菜单 / ``desktop/catalog.py`` 三处手工对齐；
    注释虽写着「都被测试钉住」，实际只钉住了 catalog 一处，另两处改漏了没人知道。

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

    report = preflight_module.run_preflight(window_backend="pc")
    if report.status is preflight_module.PreflightStatus.PASS:
        return None
    return f"PC 后端实跑未就绪：{report.message}"


def _validate_live_args(args: argparse.Namespace) -> None:
    """实跑的**纯参数**校验：只读命令行，不枚举窗口。

    审查 B 复验反例：``--max-cycles 0`` 与实跑传 ``--start-state`` 都是命令本身
    不合法。以前先做 PC 预检，用户看到的是「PC 未就绪」；照着提示修好环境，
    命令仍然不合法。这里把参数校验提到预检之前 —— 参数错了先报参数错。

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
    if args.start_state is not None:
        raise SystemExit("--start-state 仅在空跑诊断模式可用")


def _guard_live_entry(args: argparse.Namespace) -> None:
    """实跑分发边界：参数校验 + PC 窗口/权限预检（单路线与每日任务共用）。

    审查 B：daily 分支原来在这里提前返回，跳过了单路线才有的 PC 检查 ——
    窗口/权限不通过时仍会进编排、建 runtime，然后把输入静默丢掉。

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
    # 实跑准入在分发前统一判一次：确认口令 → PC 预检。两条入口共用，
    # 避免 daily 提前 return 又把检查漏掉（审查 B）。
    if not args.daily:
        _apply_fixed_cycles(args)
    _guard_live_entry(args)
    if args.daily:
        # `--mode` 此时无意义（它有默认值 "arena"，无法可靠区分「用户显式传了」），
        # 所以不报错、直接忽略 —— 界面与命令行都不会同时传这两个。
        return _run_daily(args)
    # 实跑的次数下限与 --start-state 已由 _guard_live_entry 的纯参数校验判过；
    # 这里不再重复，避免同一规则两处实现（审查 B 的顺序要求也靠这一点）。
    spec = get_mode(args.mode)
    try:
        start_state = spec.resolve_state(args.start_state)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    started_at = time.monotonic()

    def report_outcome(
        status: str, elapsed: int, detail: str = "", result: RunResult | None = None,
        error: BaseException | None = None,
    ) -> None:
        measured = result.completed_cycles if result is not None else (
            interrupted_cycles(error) if error is not None else None
        )
        outcome = DailyOutcome(
            mode=args.mode,
            label=spec.label,
            status=status,
            detail=detail,
            elapsed_seconds=elapsed,
            cycles=measured,
            target_cycles=args.max_cycles if measured is not None else None,
            outcome_summary=result.outcome_summary if result is not None else None,
            note=getattr(result, "note", None),
            closeout_warning=result.closeout_warning if result is not None else None,
            natural_end=getattr(result, "natural_end", False),
            resource_reason=getattr(result, "resource_reason", None),
        )
        _print_run_report(DailyReport(outcomes=[outcome], elapsed_seconds=elapsed))

    try:
        result = run_mode(
            spec=spec,
            dry_run=not args.live,
            max_cycles=args.max_cycles,
            start_state=start_state,
            window_backend=args.window_backend,
            stop_file=Path(args.stop_file) if args.stop_file else None,
            # 单路线命令行同样读路线可选项；没有该文件时按默认行为执行。
            params=_load_params(args.params_file).get(args.mode, {}),
        )
    except ManualStop as error:
        print(f"手动停止 模式={args.mode} 原因={error}", flush=True)
        report_outcome(
            "failed" if isinstance(error, RecoveryStopped) else "stopped",
            _elapsed_seconds(started_at), str(error), error=error,
        )
        return 130
    except PurchaseReceiptUnclear as error:
        elapsed = _elapsed_seconds(started_at)
        _notify_live(
            live=args.live,
            mode=args.mode,
            status="awaiting_confirmation",
            elapsed_seconds=elapsed,
            completed_cycles=interrupted_cycles(error),
            target_cycles=args.max_cycles,
            error=error,
        )
        report_outcome("awaiting_confirmation", elapsed, str(error), error=error)
        return 1
    except RuntimeError as error:
        elapsed = _elapsed_seconds(started_at)
        _notify_live(
            live=args.live,
            mode=args.mode,
            status="failed",
            elapsed_seconds=elapsed,
            completed_cycles=interrupted_cycles(error),
            target_cycles=args.max_cycles,
            error=error,
        )
        print(f"运行失败 模式={args.mode} 原因={error}", flush=True)
        report_outcome("failed", elapsed, str(error), error=error)
        return 1
    except Exception as error:
        elapsed = _elapsed_seconds(started_at)
        _notify_live(
            live=args.live,
            mode=args.mode,
            status="failed",
            elapsed_seconds=elapsed,
            completed_cycles=interrupted_cycles(error),
            target_cycles=args.max_cycles,
            error=error,
        )
        report_outcome("failed", elapsed, str(error), error=error)
        raise

    # 自然终点（今日次数/内容已到底）与正常完成同发「已完成」；退出码仍按协议保留。
    completed_like = not result.resource_exhausted or result.natural_end
    status = "completed" if completed_like else "resource"
    elapsed = _elapsed_seconds(started_at)
    stopped_at_closeout = getattr(result, "stopped_during_closeout", False) is True
    if not stopped_at_closeout:
        _notify_live(
            live=args.live,
            mode=args.mode,
            status=status,
            elapsed_seconds=elapsed,
            completed_cycles=result.completed_cycles,
            target_cycles=args.max_cycles,
            outcome_summary=result.outcome_summary,
        )
    record = f" 战绩=({result.outcome_summary})" if result.outcome_summary else ""
    print(
        f"完成 模式={args.mode} 轮次={result.completed_cycles}{record}",
        flush=True,
    )
    if result.closeout_warning:
        print(f"收尾待确认 模式={args.mode} 原因={result.closeout_warning}", flush=True)
    report_outcome(status, elapsed, result=result)
    if stopped_at_closeout:
        return 130
    if getattr(result, "closeout_aborted", False) is True:
        return 1
    return 2 if result.resource_exhausted else 0


if __name__ == "__main__":
    # ⚠️ 控制台编码兜底（2026-09-30 实测踩到）：本机控制台是 GBK，日志里只要混进一个它编不出的
    # 字符（例如 "⇒"），print 就抛 UnicodeEncodeError —— 那不是「少显示一个字」，而是**直接把
    # 实跑打死**（异常从 runtime.log 里穿出来，整条路线报失败）。
    # 这里让 stdout/stderr 遇到编不出的字符用 "?" 顶替。
    # ⚠️ 只放在 __main__ 里：别的模块 import main 时（测试就是）不该动进程的 stdout。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    raise SystemExit(main())
