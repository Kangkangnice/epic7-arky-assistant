"""桌面助手的业务状态：路线勾选、次数、后端与启动准入。

此层不依赖界面库，Qt 界面读取并更新同一份业务状态。后端与路线元数据来自 catalog，
避免 UI 与执行准入各自维护规则。共享层改动按 CONTRIBUTING.md 的影响范围验证。
"""

from __future__ import annotations

from typing import Mapping

from auto_game_unified.core.adb_connection import AdbConnection
from auto_game_unified.core import telemetry_poc
from auto_game_unified.core.emulator_adb import COMMUNITY_PACKAGES, REGION_CN, REGION_OVERSEAS, REGION_UNKNOWN
from auto_game_unified.core.pc_window import (
    PC_INPUT_BACKGROUND,
    PC_INPUT_FOREGROUND,
)
from auto_game_unified.desktop import session
from auto_game_unified.desktop.catalog import (
    BACKENDS,
    PC_ONLY_ROUTES,
    PC_READY_ROUTES,
    ROUTES,
    route_by_name,
    routes_in_group,
    unavailable_note,
)
from auto_game_unified.desktop.preflight import PreflightReport
from auto_game_unified.desktop.worker import (
    RunRequest,
    WorkerController,
    WorkerEvent,
)
from auto_game_unified.games.epic7.modes import MODE_SPECS, OFFLINE_ROUTES
from auto_game_unified.games.epic7.route_options import CUSTOM_COUNT_MAX, ROUTE_OPTIONS, clean, clean_all, defaults_for

class DesktopController:
    """维护路线选择、执行顺序、次数与界面配置。

    选择为有序列表；取消后重新勾选排在末尾。
    """

    def __init__(self, *, worker: WorkerController) -> None:
        self.worker = worker
        self.selected_backend = "emulator"
        self.adb_connection = AdbConnection()
        # PC 默认后台输入；模拟器后端保留该设置但不使用。
        self.pc_input_mode = PC_INPUT_BACKGROUND
        # 跑完是否读取支线倒计时（「游戏提醒」开关），默认开。
        # 关掉后整轮不做收尾巡检；开着时同账号 24 小时只读一次（见 core.countdown）。
        self.countdown_reminder = True
        # 可选的 QQ 通知凭证（环境变量名 → 值）。**不进会话存档**：它存在
        # ``core/qqbot_config`` 的加密文件里，界面保存后灌到这里，开跑时传给子进程。
        self.qqbot_env: dict[str, str] = {}
        self.preflight_report: PreflightReport | None = None
        # 初始不选任何路线；由用户明确选择涉及业务与资源的任务。
        self.selection: list[str] = []
        # 每条路线跑几次。默认取各路线自己的默认值；界面上能改的那几条可变，
        # 游戏本身有每日上限的（世界首领战、骑士团捐赠、迷宫强化石、英雄合成）改不动。
        self.cycles: dict[str, int] = {
            route.mode: route.default_cycles for route in ROUTES
        }
        # 每条路线的可选项。默认值与执行层读的是同一份声明；旧存档缺字段按默认补齐。
        self.options: dict[str, dict[str, object]] = {
            mode: defaults_for(mode) for mode in ROUTE_OPTIONS
        }

    def apply_session(self, state: session.SessionState) -> None:
        """恢复会话；运行期间不应用存档。

        按当前后端、路线可选性与独立执行约束过滤勾选；次数由 session.load 校验，
        路线参数按现行声明清洗。
        """
        if self.worker.running:
            return
        if state.backend in BACKENDS:
            self.selected_backend = state.backend
        self.pc_input_mode = state.pc_input_mode
        self.countdown_reminder = state.countdown_reminder
        self.adb_connection = AdbConnection()
        self.preflight_report = None
        names = [
            mode for mode in state.selection
            if mode in MODE_SPECS
            and route_by_name(mode).visible_on(self.selected_backend)
            and route_by_name(mode).selectable
        ]
        standalone = [mode for mode in names if route_by_name(mode).standalone_only]
        self.selection = standalone[:1] if standalone else names
        for mode, cycles in state.cycles.items():
            if mode in MODE_SPECS:
                self.cycles[mode] = cycles
        for mode, values in clean_all(state.params).items():
            self.options[mode] = values

    def recheck_connection(self) -> AdbConnection:
        """Recheck the admitted device, rather than rediscover another target."""
        confirmed = getattr(self.preflight_report, "adb_connection", None)
        return confirmed if confirmed is not None else self.adb_connection

    def set_adb_connection(self, connection: AdbConnection) -> None:
        if self.worker.running:
            raise RuntimeError("运行期间不能修改连接配置")
        if connection != self.adb_connection:
            self.adb_connection = connection
            self.preflight_report = None

    def set_options(self, mode: str, values: Mapping[str, object]) -> None:
        """改某条路线的可选项。非法值、越界值与未满足依赖按声明退回默认。"""
        if self.worker.running:
            raise RuntimeError("运行期间不能修改任务")
        if mode not in ROUTE_OPTIONS:
            raise ValueError(f"该路线未声明可选项：{mode!r}")
        self.options[mode] = clean(mode, values)

    @property
    def can_start(self) -> bool:
        return bool(
            self.preflight_report is not None
            and self.preflight_report.can_start
            and not self.worker.running
        )

    @property
    def ready(self) -> bool:
        """能不能开跑：至少勾了一条，且没有任务在跑。"""
        return bool(self.selection) and not self.worker.running

    @property
    def emulator_region(self) -> str | None:
        """检测后命中的客户端区域；未检测、检测未通过或 PC 后端为 None。"""
        report = self.preflight_report
        if self.selected_backend != "emulator" or report is None:
            return None
        if not getattr(report, "can_start", False):
            return None
        return getattr(report, "emulator_region", None)

    def region_allows(self, mode: str) -> bool:
        """仅已确认具有社区入口的国服渠道可执行社区签到。"""
        if not route_by_name(mode).cn_emulator_only:
            return True
        if self.emulator_region in (REGION_OVERSEAS, REGION_UNKNOWN):
            return False
        package = getattr(self.preflight_report, "emulator_package", "")
        return self.emulator_region != REGION_CN or not package or package in COMMUNITY_PACKAGES

    def route_note(self, mode: str) -> str:
        """当前状态下这条路线被置灰或跳过的原因；可用时为空串。"""
        if self.emulator_region == REGION_CN and not self.region_allows(mode):
            return "未确认此渠道支持国服社区签到。"
        return unavailable_note(
            mode, self.selected_backend, emulator_region=self.emulator_region
        )

    def toggle(self, mode: str, checked: bool) -> None:
        """勾上/取消一条路线。**勾上的时机就是它的执行位次。**

        「单独」这类只能单跑的路线（``standalone_only``）与其它路线互斥：
        它的起点是用户人工摆好的页面，串在别的路线后面时那个起点早被破坏了。
        互斥是双向的 —— 勾活动会清掉别的，勾别的也会清掉活动。
        """
        if self.worker.running:
            raise RuntimeError("运行期间不能修改任务")
        route = route_by_name(mode)  # 未知路线在这里就报错
        if not checked:
            if mode in self.selection:
                self.selection.remove(mode)
            return
        if (
            mode in self.selection
            or not route.visible_on(self.selected_backend)
            or not route.selectable
            or not self.region_allows(mode)
        ):
            return
        if route.standalone_only:
            self.selection.clear()
        else:
            self.selection = [
                name
                for name in self.selection
                if not route_by_name(name).standalone_only
            ]
        self.selection.append(mode)

    def select_group(self, group: str) -> None:
        """整组勾选：已选跳过，新选追加，保留已有执行顺序。

        standalone_only 双向互斥：组内有独立路线时只选第一条独立路线；
        选择普通组时先排除独立路线。
        """
        if self.worker.running:
            raise RuntimeError("运行期间不能修改任务")
        routes = tuple(
            route for route in routes_in_group(group, self.selected_backend)
            if route.selectable and self.region_allows(route.mode)
        )
        if not routes:
            return
        if any(route.standalone_only for route in routes):
            self.selection = [
                route.mode for route in routes if route.standalone_only
            ][:1]
            return
        self.selection = [
            name for name in self.selection if not route_by_name(name).standalone_only
        ]
        for route in routes:
            if route.mode not in self.selection:
                self.selection.append(route.mode)

    def clear_group(self, group: str) -> None:
        """整组取消：只把这一组的路线从选择里拿掉，**别组的一条都不动**。"""
        if self.worker.running:
            raise RuntimeError("运行期间不能修改任务")
        dropping = {route.mode for route in routes_in_group(group)}
        self.selection = [name for name in self.selection if name not in dropping]

    def set_cycles(self, mode: str, cycles: int) -> None:
        """改某条路线的次数（界面上那个输入框）。

        固定次数的路线（世界首领战每天 2 次、骑士团捐赠 / 迷宫强化石 / 英雄合成
        跑一遍就结束）**不接受输入**：游戏本身就有每日上限，填个大数字只会在主页
        空转到「次数已用完」，所以直接打回默认值。
        """
        if self.worker.running:
            raise RuntimeError("运行期间不能修改任务")
        route = route_by_name(mode)  # 未知路线在这里就报错
        if not route.cycles_editable:
            self.cycles[mode] = route.default_cycles
            return
        if cycles < route.min_cycles:
            raise ValueError(
                "运行次数不能为负数"
                if route.min_cycles == 0
                else "运行次数必须是正整数"
            )
        if mode not in OFFLINE_ROUTES and cycles > CUSTOM_COUNT_MAX:
            raise ValueError(f"运行次数不能超过 {CUSTOM_COUNT_MAX}")
        self.cycles[mode] = cycles

    def plan(self) -> tuple[tuple[str, int], ...]:
        """这次要跑的「路线 + 次数」—— 界面上看到的那一套，就是它的唯一出处。"""
        return tuple((mode, self.cycles[mode]) for mode in self.selection)

    def resolve_plan(
        self,
    ) -> tuple[tuple[tuple[str, int], ...], tuple[str, ...]]:
        """按当前后端筛掉**用不了**的路线，返回 ``(要跑的, 被跳过的)``。

        **新路线只影响它自己**：某条路线在当前后端没素材 / 没放行时，跳过那一条，
        其余勾选照常跑。这与 ``games/epic7/daily_tasks.py`` 里
        ``not_supported`` 的口径一致 —— 不能让一条路线把整批老路线一起拦下。
        **全被筛掉仍要报错**，不许「什么都没跑」冒充成功。
        """
        plan = self.plan()
        if not plan:
            raise RuntimeError("至少要勾选一条路线")

        # 已结束活动与暂缓任务即使残留在旧会话里也不许启动；按路线跳过并如实说明。
        blocked = [mode for mode, _ in plan if not route_by_name(mode).selectable]
        if blocked:
            paused = [mode for mode in blocked if route_by_name(mode).paused]
            expired = [mode for mode in blocked if not route_by_name(mode).paused]
            for modes, reason in ((paused, "暂缓"), (expired, "已结束")):
                if modes:
                    names = "、".join(route_by_name(mode).display_label for mode in modes)
                    self.worker.notice(f"已跳过 {len(modes)} 条{reason}的路线：{names}。")
            plan = tuple((mode, cycles) for mode, cycles in plan if mode not in blocked)
            if not plan:
                reason = "暂缓" if paused and not expired else "已结束"
                raise RuntimeError(f"所选路线{reason}；需改选其它路线。")

        if self.selected_backend == "pc":
            # PC 后端只放行通过验收的路线；没放行的在 PC 上必然失败，
            # 而失败原因看起来像程序坏了。（命令行开发验证不受此限。）
            unsupported = [mode for mode, _ in plan if mode not in PC_READY_ROUTES]
            reason = "还没有在 PC 客户端上通过验收"
        else:
            cn_only = [mode for mode, _ in plan if not self.region_allows(mode)]
            if cn_only:
                names = "、".join(
                    route_by_name(mode).display_label for mode in cn_only
                )
                reason = self.route_note(cn_only[0])
                self.worker.notice(
                    f"已跳过 {len(cn_only)} 条仅国服提供的路线：{names}"
                    f"（{reason}）"
                )
                plan = tuple(
                    (mode, cycles) for mode, cycles in plan if mode not in cn_only
                )
                if not plan:
                    raise RuntimeError(reason + "需改选其它路线。")
            # 反过来：只在 PC 提供、模拟器上构造期就缺图的路线。
            unsupported = [mode for mode, _ in plan if mode in PC_ONLY_ROUTES]
            reason = "该路线当前仅在 PC 客户端提供"

        skipped = tuple(unsupported)
        runnable = tuple((mode, cycles) for mode, cycles in plan if mode not in skipped)
        if not runnable:
            names = "、".join(route_by_name(mode).display_label for mode in skipped)
            raise RuntimeError(
                f"所选路线在当前窗口后端都不可用：{names}（{reason}）；"
                "需切换窗口后端，或改选其它路线。"
            )
        return runnable, skipped

    def start(self) -> None:
        if not self.can_start:
            raise RuntimeError("需先完成环境检测")
        plan, skipped = self.resolve_plan()
        if skipped:
            names = "、".join(route_by_name(mode).display_label for mode in skipped)
            self.worker.notice(
                f"已跳过 {len(skipped)} 条当前后端不可用的路线：{names}"
                "（其余勾选照常运行；需切换窗口后端方可执行）。"
            )
        self.worker.start(
            RunRequest(
                modes=tuple(mode for mode, _ in plan),
                cycles=dict(plan),
                backend=self.selected_backend,
                # PC 输入通道仅适用于 PC 后端。
                pc_input_mode=(
                    self.pc_input_mode
                    if self.selected_backend == "pc"
                    else PC_INPUT_FOREGROUND
                ),
                params={mode: dict(values) for mode, values in self.options.items()},
                countdown_reminder=self.countdown_reminder,
                telemetry_context=telemetry_poc.request_context(self.selected_backend, self.preflight_report),
                qqbot=dict(self.qqbot_env),
                adb_connection=(getattr(self.preflight_report, "adb_connection", None)
                                if self.selected_backend == "emulator" else None),
            )
        )

    def select_backend(self, backend: str) -> None:
        if self.worker.running:
            raise RuntimeError("运行期间不能切换窗口后端")
        if backend not in BACKENDS:
            raise ValueError(f"未知窗口后端：{backend}")
        if backend == self.selected_backend:
            return
        self.selected_backend = backend
        self.selection = [mode for mode in self.selection if route_by_name(mode).visible_on(backend)]
        # 检测结果属于上一个后端，切换后必须重新检测。
        self.preflight_report = None

    def clear_preflight(self) -> None:
        self.preflight_report = None

    def apply_preflight(self, report: PreflightReport) -> None:
        self.preflight_report = report
        if self.selected_backend == "emulator" and self.emulator_region is not None:
            self.selection = [mode for mode in self.selection if self.region_allows(mode)]

    def stop(self) -> None:
        self.worker.request_stop()

    def drain_events(self) -> list[WorkerEvent]:
        return self.worker.drain_events()


