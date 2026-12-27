"""Run the existing CLI in a child process and stream its output to the GUI."""

from dataclasses import dataclass, field
from collections import deque
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
from typing import Callable, Mapping

from auto_game_unified.core.adb_connection import CONNECTION_ENV, AdbConnection
from auto_game_unified.core.telemetry_poc import CONTEXT_ENV
from auto_game_unified.core.pc_window import PC_INPUT_ENV, PC_INPUT_MODES
from auto_game_unified.core.pc_window_recovery import apply_worker_session
from auto_game_unified.core.failure_history import FAILURE_WINDOW_ENV, UNKNOWN_POPUP_ARCHIVE
from auto_game_unified.core.diagnostic_spool import create_session
from auto_game_unified.core.logging_service import (
    DEFAULT_LOG_BACKUPS, DEFAULT_LOG_BYTES, LogLevel, LogWriter, format_log_line,
)
from auto_game_unified.desktop.report import export_failure_report
from auto_game_unified.desktop.run_progress import extract_run_result, parse_result_details


@dataclass(frozen=True)
class RunRequest:
    """一次桌面任务请求；modes 的顺序即执行顺序。

    单条与多条选择均通过同一 Worker 请求执行。
    """

    modes: tuple[str, ...]
    # 每条路线跑几次。**只带勾选的那几条**（界面看到什么就传什么）；没进来的
    # 路线按该路线自己的默认值跑 —— 命令行 ``--daily`` 就是这种用法。
    cycles: Mapping[str, int]
    backend: str = "emulator"
    # 路线选项映射：{路线名: {参数名: 值}}，由控制器传入，各路线解释。
    params: Mapping[str, Mapping[str, object]] = field(default_factory=dict)
    # PC 输入通道为进程级设置，不属于路线 params 文件。
    pc_input_mode: str = "background"
    # 打包验证专用：不为 None 时子进程只跑「等停止信号」的离线探针，
    # 不装配任何路线、不截图、不点击。界面从不设置它。
    offline_probe_seconds: float | None = None
    # 跑完是否读取支线倒计时与月光剧场免费状态（界面「游戏提醒」开关）。
    # 关掉 ⇒ 整轮不触发收尾巡检，省掉重新组装窗口、走进支线的时间。
    countdown_reminder: bool = True
    # 可选的 QQ 通知凭证（``EPIC7_QQBOT_*`` 环境变量名 → 值）。
    # 走环境变量而不是命令行：AppSecret 不该出现在进程列表里。
    # 空字典 = 界面上没配，子进程沿用系统环境变量（老用户的配置照旧生效）。
    qqbot: Mapping[str, str] = field(default_factory=dict)
    adb_connection: AdbConnection | None = None
    telemetry_context: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class WorkerEvent:
    kind: str
    message: str
    exit_code: int | None = None
    finished_output: tuple[str, ...] | None = field(default=None, compare=False)
    finished_report: Path | None = field(default=None, compare=False)


class WorkerController:
    def __init__(
        self,
        *,
        repo_parent: Path,
        data_root: Path | None = None,
        popen: Callable[..., subprocess.Popen[str]] = subprocess.Popen,
        log_path: Path | None = None,
        max_log_bytes: int = DEFAULT_LOG_BYTES,
        log_backups: int = DEFAULT_LOG_BACKUPS,
    ) -> None:
        self.repo_parent = repo_parent
        # 运行产物（工作进程日志、失败快照）的根目录。打包安装后由 app 传入
        # %LOCALAPPDATA%\ArkyAssistant；源码运行默认使用包目录。
        self.data_root = data_root or (repo_parent / "auto_game_unified")
        self._popen = popen
        self.log_path = log_path or (
            self.data_root / "runtime_logs" / "desktop_worker.log"
        )
        self.max_log_bytes = max_log_bytes
        self.log_backups = log_backups
        self._process: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self._events: queue.Queue[WorkerEvent] = queue.Queue()
        self._log_writer = LogWriter()
        self._temporary: tempfile.TemporaryDirectory[str] | None = None
        self.stop_file: Path | None = None
        self._last_output = "-"
        self._recent_output: deque[str] = deque(maxlen=50)
        self._stop_requested = False
        self._force_stopped = False
        # 本次运行的启动条件。收尾成包要用（勾了哪几条、后端、输入通道、次数），
        # 这些信息只在这里有，子进程的输出里不完整。
        self._request: RunRequest | None = None
        self.latest_report: Path | None = None

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    @property
    def finalizing(self) -> bool:
        """The child has exited, but its reader may still be publishing a report."""
        reader = self._reader
        return reader is not None and reader.is_alive() and not self.running

    @property
    def recent_output(self) -> tuple[str, ...]:
        """最近若干行输出，最新的在末尾。

        界面靠它取子进程打印的「每日任务汇总：…」那一行 —— 让汇总只有一处实现
        （``main._run_daily``），界面不重算「谁跑了、跑成没跑成」。
        """
        return tuple(self._recent_output)

    def notice(self, message: str) -> None:
        """往界面日志写一条**界面自己产生**的提示（不经过子进程）。

        当前用途：某条路线在当前窗口后端下没有素材 / 没放行，只跳过它自己，
        其余勾选照跑。这类消息不是子进程输出，不能等 ``_read_output`` 去发，
        否则用户会看到「开始任务」却不知道有路线被跳过了。
        """
        self._events.put(WorkerEvent("log", message))

    def start(self, request: RunRequest) -> None:
        if self.running:
            raise RuntimeError("已有自动化任务正在运行")
        # The previous child can exit while its reader is still packaging the report.
        self.join_reader()
        if not request.modes:
            raise ValueError("至少要勾选一条路线")
        # 输入通道要落到命令行参数里，非法值在这里挡掉，别等子进程 argparse
        # 报一句英文 usage（界面上会变成「运行失败」而不是「配置错了」）。
        if request.pc_input_mode not in PC_INPUT_MODES:
            raise ValueError(f"未知 PC 输入通道：{request.pc_input_mode!r}")
        # 次数下限由路线的 ``ModeSpec.min_cycles`` 决定（正常是 1；「刷书签」是 0
        # —— 只扫一遍、不付费刷新）。延迟 import 避免 desktop ⇄ games 模块成环。
        from auto_game_unified.games.epic7.modes import MODE_SPECS, OFFLINE_ROUTES
        from auto_game_unified.games.epic7.route_options import CUSTOM_COUNT_MAX

        for mode in request.modes:
            spec = MODE_SPECS[mode]
            minimum = spec.min_cycles
            cycles = request.cycles.get(mode, 1)
            if spec.cycles_editable and mode not in OFFLINE_ROUTES and cycles > CUSTOM_COUNT_MAX:
                raise ValueError(f"运行次数不能超过 {CUSTOM_COUNT_MAX}")
            if cycles < minimum:
                raise ValueError(
                    "运行次数不能为负数" if minimum == 0 else "运行次数必须是正整数"
                )

        from auto_game_unified.desktop.legacy_diagnostics import migrate_legacy_diagnostics

        try:
            removed, omitted = migrate_legacy_diagnostics(self.data_root, MODE_SPECS)
            if removed:
                self._write_evidence(f"旧诊断归档 清理文件={removed} 保留策略省略={omitted}")
        except OSError as error:
            self._write_evidence(f"旧诊断归档失败：{error}", level=LogLevel.WARNING)
        self._temporary = create_session(self.data_root)
        self.stop_file = Path(self._temporary.name) / "stop.signal"
        # 路线参数走**文件**、不走命令行：Windows 下命令行要过一遍引号与编码，
        # 避免命令行转义影响中文和引号。
        # 文件写在这一次运行专用的临时目录里，子进程结束后随目录一起清掉。
        params_file: Path | None = None
        if request.params:
            params_file = Path(self._temporary.name) / "params.json"
            params_file.write_text(
                json.dumps(request.params, ensure_ascii=False), encoding="utf-8"
            )
        self._last_output = "-"
        self._recent_output.clear()
        self._stop_requested = False
        self._force_stopped = False
        self._request = request
        self.latest_report = None
        # 次数写在 ``--daily-tasks`` 里（``世界首领战:2,竞技场:3``）；界面每次都把
        # 勾选那几条的次数原样传下来 ⇒ 命令行里写的就是界面上看到的。
        # 界面**没有**传次的路线（命令行 ``--daily`` 的用法）就用该路线自己的默认值。
        # ``Joinable``：``modes`` 是已校验的模式名，不会有逗号或冒号。
        daily_arg = ",".join(
            f"{mode}:{request.cycles[mode]}" if mode in request.cycles else mode
            for mode in request.modes
        )
        if request.offline_probe_seconds is not None:
            # 离线探针：只带停止通道，不带 --daily / --live，业务进程不会碰游戏。
            cli_args = [
                "--offline-probe",
                f"{request.offline_probe_seconds:g}",
                "--stop-file",
                str(self.stop_file),
                "--pc-input-mode",
                request.pc_input_mode,
            ]
        else:
            cli_args = [
                "--daily",
                "--daily-tasks",
                daily_arg,
                "--window-backend",
                request.backend,
                "--live",
                "--confirm",
                "RUN",
                "--stop-file",
                str(self.stop_file),
                # 显式传参 + 环境变量双保险：命令行优先级最高，进程命令行里也能
                # 直接看到这次用的是哪条输入通道（排障时不用去猜环境）。
                "--pc-input-mode",
                request.pc_input_mode,
            ]
            if not request.countdown_reminder:
                cli_args += ["--countdown-reminder", "off"]
            if params_file is not None:
                cli_args += ["--params-file", str(params_file)]
        command = [
            # 冻结版使用 --worker 入口；源码版使用 Python 模块入口。
            *(
                [sys.executable, "--worker"]
                if getattr(sys, "frozen", False)
                else [sys.executable, "-u", "-m", "auto_game_unified.main"]
            ),
            *cli_args,
        ]
        environment = os.environ.copy()
        environment.pop(CONTEXT_ENV, None)
        if request.telemetry_context:
            environment[CONTEXT_ENV] = json.dumps(dict(request.telemetry_context))
        apply_worker_session(environment, pc=request.backend == "pc")
        environment.pop(CONNECTION_ENV, None)
        if request.backend == "emulator" and request.adb_connection is not None:
            environment[CONNECTION_ENV] = request.adb_connection.encode()
        environment["PYTHONIOENCODING"] = "utf-8"
        # 冻结版子进程没有 ``-u``：不设这个，输出会攒在缓冲区里，界面看不到进度。
        environment["PYTHONUNBUFFERED"] = "1"
        environment[PC_INPUT_ENV] = request.pc_input_mode
        environment[FAILURE_WINDOW_ENV] = str(self.stop_file.with_name("first_failure.zip"))
        environment.update(
            {name: value for name, value in request.qqbot.items() if value}
        )
        try:
            self._process = self._popen(
                command,
                cwd=str(self.repo_parent),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                env=environment,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            self._cleanup_temporary()
            raise

        started_label = "每日任务(" + ",".join(request.modes) + ")"
        self._write_evidence(
            f"事件=启动 模式={started_label} 后端={request.backend} "
            f"PID={getattr(self._process, 'pid', '-')}"
        )
        self._events.put(WorkerEvent("started", "自动化已启动"))
        self._reader = threading.Thread(
            target=self._read_output,
            name="epic7-worker-output",
            daemon=True,
        )
        self._reader.start()

    def request_stop(self) -> None:
        if not self.running or self.stop_file is None:
            return
        self._stop_requested = True
        self.stop_file.write_text("stop\n", encoding="utf-8")
        self._write_evidence(
            f"事件=停止请求 PID={getattr(self._process, 'pid', '-')}"
        )
        self._events.put(WorkerEvent("stopping", "正在安全停止"))

    def force_stop(self) -> bool:
        """正常停止无法完成时强制结束工作进程，返回是否发出了终止。

        不依赖子进程正常收尾或 finished 事件，调用方负责恢复界面。
        仅结束本工作进程，不承诺清理所有派生进程。
        """
        if not self.running:
            return False
        process = self._process
        assert process is not None
        pid = getattr(process, "pid", "-")
        # 标记要在 kill **之前**设：读输出的线程会在子进程一死就被唤醒，它靠这个标记
        # 把「被强行结束」和自己的退出码区分开（见 ``_read_output``）。
        self._force_stopped = True
        try:
            process.kill()
        except OSError as error:
            self._force_stopped = False
            self._write_evidence(f"事件=强行结束失败 PID={pid} 原因={error}")
            return False
        self._write_evidence(f"事件=强行结束 PID={pid}")
        return True

    def drain_events(self) -> list[WorkerEvent]:
        events: list[WorkerEvent] = []
        while True:
            try:
                events.append(self._events.get_nowait())
            except queue.Empty:
                return events

    def join_reader(self, timeout: float | None = None) -> None:
        if self._reader is not None:
            self._reader.join(timeout)

    def _read_output(self) -> None:
        assert self._process is not None
        try:
            if self._process.stdout is not None:
                for raw_line in self._process.stdout:
                    message = raw_line.rstrip("\r\n")
                    if message:
                        self._last_output = message
                        self._recent_output.append(message)
                        self._events.put(WorkerEvent("log", message))
            exit_code = self._process.wait()
            messages = {
                0: "运行完成",
                1: "运行失败",
                2: "已达资源或次数边界",
                130: "用户停止",
            }
            if self._force_stopped:
                # 强行结束走的是 TerminateProcess，退出码是 **1** —— 与「运行失败」同码。
                # 不看这个标记就会把「用户点了停止、助手替它收尾」报成「运行失败」，
                # 跟界面上的「已强行结束」自相矛盾。
                message = "已强行结束"
            else:
                message = messages.get(
                    exit_code,
                    f"工作进程异常结束（退出码 {exit_code}）",
                )
                if exit_code == 1:
                    _summary, details = extract_run_result(self._recent_output)
                    rows, _headline, _extra = parse_result_details(details)
                    if any(row.status == "待确认" for row in rows):
                        message = "结果待确认"
            try:
                checkpoint = self.stop_file.with_name("current_checkpoint.zip") if self.stop_file else None
                snapshot = checkpoint if checkpoint is not None and checkpoint.is_file() and (
                    self._force_stopped or exit_code not in {0, 1, 2, 130}
                ) else None
            except OSError as error:
                snapshot = None
                self._write_evidence(f"事件=退出快照保存失败 原因={error}", level=LogLevel.WARNING)
            # 仅异常退出追加近期子进程输出，正常现场使用独立的最近运行包。
            if exit_code not in {0, 2, 130}:
                for output in self._recent_output:
                    self._write_evidence(
                        f"事件=子进程输出 "
                        f"PID={getattr(self._process, 'pid', '-')} 内容={output}"
                    )
            self._write_evidence(
                f"事件=结束 PID={getattr(self._process, 'pid', '-')} "
                f"退出码={exit_code} "
                f"停止请求={'是' if self._stop_requested else '否'} "
                f"强行结束={'是' if self._force_stopped else '否'} "
                f"最后输出={self._last_output} "
                f"现场={snapshot if snapshot is not None else '-'}"
            )
            if self.stop_file is not None:
                first = self.stop_file.with_name("first_failure.zip")
                latest = self.stop_file.with_name("latest_run.zip")
                checkpoint = self.stop_file.with_name("current_checkpoint.zip")
                if first.is_file():
                    # A real failure may have occurred earlier in the same run.
                    self._emit_failure_report(exit_code)
                elif self._force_stopped:
                    if (checkpoint.is_file() or latest.is_file()
                            or self.stop_file.with_name(UNKNOWN_POPUP_ARCHIVE).is_file()):
                        self._emit_failure_report(
                            exit_code, latest_snapshot=True,
                            incident_override=checkpoint if checkpoint.is_file() else latest,
                            forced_stop=True,
                        )
                elif exit_code not in {0, 2, 130}:
                    self._emit_failure_report(exit_code, incident_override=(
                        checkpoint if checkpoint.is_file() else None
                    ))
                elif latest.is_file() or self.stop_file.with_name(UNKNOWN_POPUP_ARCHIVE).is_file():
                    self._emit_failure_report(exit_code, latest_snapshot=True)
            self._events.put(
                WorkerEvent(
                    "finished",
                    message,
                    exit_code=exit_code,
                    finished_output=tuple(self._recent_output),
                    finished_report=self.latest_report,
                )
            )
        finally:
            self._cleanup_temporary()

    def _write_evidence(self, message: str, *, level: LogLevel = LogLevel.INFO) -> None:
        self._log_writer.write(
            self.log_path, format_log_line(message, level=level) + "\n",
            max_bytes=self.max_log_bytes, backups=self.log_backups,
            on_failure=lambda error: self.notice(f"[WARNING] 桌面日志写入失败 原因={error}"),
            on_recovery=lambda: self.notice("桌面日志写入恢复"),
        )

    def _emit_failure_report(self, exit_code: int, *, latest_snapshot: bool = False,
                             incident_override: Path | None = None,
                             forced_stop: bool = False) -> None:
        """把失败现场收成诊断包，并通知界面。

        诊断包是附加产物：写盘失败只记一行日志，不能顶掉 ``finished`` 事件，
        否则界面会一直等一个不会到来的结束通知。
        """

        request = self._request
        if request is None:
            return
        try:
            path = export_failure_report(
                root=self.data_root,
                modes=request.modes,
                cycles=request.cycles,
                backend=request.backend,
                pc_input_mode=request.pc_input_mode,
                exit_code=exit_code,
                last_output=self._last_output,
                recent_output=tuple(self._recent_output),
                incident_path=incident_override or (self.stop_file.with_name(
                    "latest_run.zip" if latest_snapshot else "first_failure.zip"
                ) if self.stop_file else None),
                latest_snapshot=latest_snapshot,
                forced_stop=forced_stop,
            )
        except Exception as error:  # 成包失败不改写退出码与结束事件
            message = f"事件=诊断包生成失败 原因={error}"
            self._events.put(WorkerEvent("log", message))
            self._write_evidence(message, level=LogLevel.ERROR)
            return
        self.latest_report = path
        if not latest_snapshot:
            self._events.put(WorkerEvent("report", str(path), exit_code=exit_code))
        self._write_evidence(f"事件={'最近运行现场' if latest_snapshot else '诊断包'} 路径={path}")

    def _cleanup_temporary(self) -> None:
        if self._temporary is not None:
            self._temporary.cleanup()
            self._temporary = None
