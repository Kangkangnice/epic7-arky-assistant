"""Run the existing CLI in a child process and stream its output to the GUI."""

from dataclasses import dataclass, field
from datetime import datetime
from collections import deque
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from typing import Callable, Mapping

from auto_game_unified.core.pc_window import PC_INPUT_ENV, PC_INPUT_MODES
from auto_game_unified.core.failure_history import FAILURE_WINDOW_ENV
from auto_game_unified.desktop.report import export_failure_report
from auto_game_unified.desktop.run_progress import extract_run_result, parse_result_details


@dataclass(frozen=True)
class RunRequest:
    """一次「每日任务」：跑哪几条路线、每条几次。

    ⚠️ ``modes`` 的**次序就是执行顺序**（勾选先后由界面记着，这里不再重排）。
    勾一条也走这一套 —— 界面上不再有「单路线运行」那条独立通道，两条路合一之后
    「勾一条 = 跑一条」，行为与以前逐字相同。
    """

    modes: tuple[str, ...]
    # 每条路线跑几次。**只带勾选的那几条**（界面看到什么就传什么）；没进来的
    # 路线按该路线自己的默认值跑 —— 命令行 ``--daily`` 就是这种用法。
    cycles: Mapping[str, int]
    backend: str = "emulator"
    # 路线内部参数的口袋：``{路线名: {参数名: 值}}``。
    #
    # 现在**没有任何路线往里写**，但通道先留着 —— 否则将来第一条路线要参数时，
    # 又得回来改这个结构、改命令行、改 main。这就是用户 2026-10-22 明确要求
    # 「不要等改路线时才发现公共层没加」的那条。
    #
    # 竞品对应：``功能参数初始化`` 先把 ``ui`` 表整理成运行参数，再交给各路线读；
    # 这里只是把「整理好的一份」原样传下去，解释权归各路线自己。
    params: Mapping[str, Mapping[str, object]] = field(default_factory=dict)
    # PC 端输入通道：``background``（默认，不抢前台）/ ``foreground``（抢前台）。
    # 它是**进程级**设置，写进子进程环境变量，不进 --params-file（那是路线参数）。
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


@dataclass(frozen=True)
class WorkerEvent:
    kind: str
    message: str
    exit_code: int | None = None


class WorkerController:
    def __init__(
        self,
        *,
        repo_parent: Path,
        data_root: Path | None = None,
        popen: Callable[..., subprocess.Popen[str]] = subprocess.Popen,
        log_path: Path | None = None,
        max_log_bytes: int = 5 * 1024 * 1024,
        log_backups: int = 4,
        snapshot_limit: int = 30,
    ) -> None:
        self.repo_parent = repo_parent
        # 运行产物（工作进程日志、失败快照）的根目录。打包安装后由 app 传入
        # %LOCALAPPDATA%\ArkyAssistant；源码运行时退回包目录，与原来一致。
        self.data_root = data_root or (repo_parent / "auto_game_unified")
        self._popen = popen
        self.log_path = log_path or (
            self.data_root / "runtime_logs" / "desktop_worker.log"
        )
        self.max_log_bytes = max_log_bytes
        self.log_backups = log_backups
        self.snapshot_limit = snapshot_limit
        self._process: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self._events: queue.Queue[WorkerEvent] = queue.Queue()
        self._evidence_lock = threading.Lock()
        self._temporary: tempfile.TemporaryDirectory[str] | None = None
        self.stop_file: Path | None = None
        self._last_output = "-"
        self._recent_output: deque[str] = deque(maxlen=50)
        self._stop_requested = False
        self._force_stopped = False
        # 本次运行的启动条件。收尾成包要用（勾了哪几条、后端、输入通道、次数），
        # 这些信息只在这里有，子进程的输出里不完整。
        self._request: RunRequest | None = None

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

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
        from auto_game_unified.games.epic7.modes import MODE_SPECS

        for mode in request.modes:
            minimum = MODE_SPECS[mode].min_cycles
            if request.cycles.get(mode, 1) < minimum:
                raise ValueError(
                    "运行次数不能为负数" if minimum == 0 else "运行次数必须是正整数"
                )

        self._temporary = tempfile.TemporaryDirectory(
            prefix="epic7-auto-assistant-"
        )
        self.stop_file = Path(self._temporary.name) / "stop.signal"
        # 路线参数走**文件**、不走命令行：Windows 下命令行要过一遍引号与编码，
        # 中文和引号容易被吃掉（本项目在中文路径上踩过这类坑）。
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
            # ⚠️ 冻结版里 ``sys.executable`` 是助手 exe，不是解释器：再拼
            # ``-u -m auto_game_unified.main`` 会被打包入口当成界面参数，
            # 结果是**第二个 GUI**（审查 A1）。冻结时走入口显式认识的 ``--worker``；
            # 源码模式保持原来的 ``-u -m``，两条路互不影响。
            *(
                [sys.executable, "--worker"]
                if getattr(sys, "frozen", False)
                else [sys.executable, "-u", "-m", "auto_game_unified.main"]
            ),
            *cli_args,
        ]
        environment = os.environ.copy()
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
        """**强行**结束工作进程 —— 停止信号喊不动时的兜底，不是常规路径。

        只有一种情况会走到这里：工作进程卡在**某次底层调用的内部**，永远轮不到
        「动作之间查停止信号」那一步（2026-09-28 实机取证：`epic7_world_boss.log`
        停在 `执行点击 动作=进入骑士团`、进程 CPU 差值为 0、`stop.signal` 已写出）。
        那时界面会一直等，而它永远不会自己退 —— 只能直接结束它。

        ⚠️ **不等它收尾**：卡住的进程不可能再自己退出，也别指望 ``事件=结束``
        一定会写出来（读输出的线程可能正卡在那条阻塞的管道上）。
        ⇒ 所以调用方必须**自己**把界面状态收回来，不能等 ``finished`` 事件。

        ⚠️ 它派生的孙进程（``ldconsole.exe`` 拉起的 ``adb.exe``）**不会跟着结束**，
        会变成孤儿挂着；这不影响界面解锁，也不影响下次运行。

        返回是否真的结束了进程（没在跑就返回 ``False``）。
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
                snapshot = self._snapshot_current_frame(exit_code) if exit_code != 1 else None
            except OSError as error:
                snapshot = None
                self._write_evidence(f"事件=退出快照保存失败 原因={error}")
            # 只有运行失败才留诊断包。完成、资源耗尽、用户停止都不留：这三类
            # 每次都会发生，留包只会把真正失败的那次埋掉。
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
            if exit_code == 1 and not self._force_stopped:
                self._emit_failure_report(exit_code)
            self._events.put(
                WorkerEvent(
                    "finished",
                    message,
                    exit_code=exit_code,
                )
            )
        finally:
            self._cleanup_temporary()

    def _write_evidence(self, message: str) -> None:
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"{timestamp} {message}\n"
        with self._evidence_lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            if (
                self.log_path.exists()
                and self.log_path.stat().st_size + len(line.encode("utf-8"))
                > self.max_log_bytes
            ):
                self._rotate_evidence_logs()
            with self.log_path.open("a", encoding="utf-8") as file:
                file.write(line)

    def _rotate_evidence_logs(self) -> None:
        oldest = Path(f"{self.log_path}.{self.log_backups}")
        if oldest.exists():
            oldest.unlink()
        for index in range(self.log_backups - 1, 0, -1):
            source = Path(f"{self.log_path}.{index}")
            if source.exists():
                source.replace(Path(f"{self.log_path}.{index + 1}"))
        if self.log_path.exists():
            self.log_path.replace(Path(f"{self.log_path}.1"))

    def _emit_failure_report(self, exit_code: int) -> None:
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
                incident_path=self.stop_file.with_name("first_failure.zip") if self.stop_file else None,
            )
        except Exception as error:  # 成包失败不改写退出码与结束事件
            self._write_evidence(f"事件=诊断包生成失败 原因={error}")
            return
        self._events.put(WorkerEvent("report", str(path), exit_code=exit_code))
        self._write_evidence(f"事件=诊断包 路径={path}")

    def _snapshot_current_frame(self, exit_code: int) -> Path | None:
        if exit_code in {0, 2, 130}:
            return None
        root = self.data_root
        # 一次可能跑了好几条路线，每条各写各的 ``epic7_<模式>/current.png``。
        # 出问题的那条一定是刚写过的那条 ⇒ 取**最新**的一张存下来，
        # 不去猜「是哪条路线挂的」（猜错会把别的路线的旧帧当成现场）。
        candidates = list(
            (root / "runtime_diagnostics").glob("epic7_*/current.png")
        )
        if not candidates:
            return None
        try:
            source = max(candidates, key=lambda path: path.stat().st_mtime_ns)
        except OSError:
            return None
        destination_dir = root / "runtime_diagnostics" / "desktop_worker"
        destination_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        route = source.parent.name.removeprefix("epic7_")
        destination = destination_dir / f"{timestamp}_{route}_exit_{exit_code}.png"
        shutil.copy2(source, destination)
        self._prune_failure_snapshots(destination_dir)
        return destination

    def _prune_failure_snapshots(self, destination_dir: Path) -> None:
        if self.snapshot_limit < 1:
            return
        snapshots = sorted(
            destination_dir.glob("*.png"),
            key=lambda path: (path.stat().st_mtime_ns, path.name),
        )
        for path in snapshots[: -self.snapshot_limit]:
            path.unlink()

    def _cleanup_temporary(self) -> None:
        if self._temporary is not None:
            self._temporary.cleanup()
            self._temporary = None
