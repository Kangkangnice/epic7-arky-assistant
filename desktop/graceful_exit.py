"""关机前请求正在运行的雷电模拟器自行退出。

按安装目录发送 quitall，不强杀进程；最多等待 60 秒。
无运行实例、退出请求失败、确认退出和等待超时分别记录，超时或请求失败仍允许调用方关机。
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Callable

#: 雷电每个实例的主进程。它一退，``Ld9BoxHeadless`` 这些容器进程也会跟着退。
EMULATOR_PROCESS = "dnplayer.exe"
#: 给它 60 秒自己退 —— 正常只要 5~15 秒，这个上限只用来兜住卡死的实例。
EMULATOR_QUIT_TIMEOUT_SECONDS = 60.0


def emulator_player_paths() -> tuple[Path, ...]:
    """正在运行的雷电实例可执行文件路径；空 = 没开模拟器。

    从进程路径（而不是写死 ``D:\\leidian\\...``）反推安装目录，用户换盘、装两份都能用。
    """
    import psutil

    paths: list[Path] = []
    for process in psutil.process_iter(["name", "exe"]):
        try:
            info = process.info
            name = (info.get("name") or "").lower()
            exe = info.get("exe")
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if name == EMULATOR_PROCESS and exe:
            paths.append(Path(exe))
    return tuple(paths)


def emulator_running() -> bool:
    return bool(emulator_player_paths())


def request_quit_all(
    console: Path,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> bool:
    """调雷电控制台的 ``quitall``，请**所有**实例自己退出。

    用 ``quitall`` 而不是 ``quit --index N``：用户开几个实例、开的是哪个都不用我们猜。
    """
    try:
        completed = run(
            [str(console), "quitall"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0


def quit_running_emulators(
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> bool:
    """对每个安装目录各喊一次 ``quitall``；返回是否至少喊成了一次。"""
    consoles = {
        player.with_name("ldconsole.exe")
        for player in emulator_player_paths()
        if player.with_name("ldconsole.exe").exists()
    }
    requested = False
    for console in consoles:
        if request_quit_all(console, run=run):
            requested = True
    return requested


class EmulatorQuitGate:
    """「等模拟器退干净」的状态机；界面只负责每秒问一次，不用自己算时间。

    ``begin()`` 三种结果对应界面三条日志，不要合并成一个布尔 ——
    「本来就没开模拟器」和「请它退出失败」在日志里是两件事。
    """

    def __init__(
        self,
        *,
        is_running: Callable[[], bool] = emulator_running,
        quit_all: Callable[[], bool] = quit_running_emulators,
        timeout_seconds: float = EMULATOR_QUIT_TIMEOUT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._is_running = is_running
        self._quit_all = quit_all
        self.timeout_seconds = timeout_seconds
        self._clock = clock
        self._deadline = 0.0
        self.state = "idle"

    def begin(self) -> str:
        """``'no_emulator'`` / ``'quit_failed'`` / ``'waiting'``。"""
        if not self._is_running():
            self.state = "done"
            return "no_emulator"
        if not self._quit_all():
            # 控制台缺失或退出请求失败时返回 quit_failed，由调用方记录并决定关机。
            self.state = "done"
            return "quit_failed"
        self._deadline = self._clock() + self.timeout_seconds
        self.state = "waiting"
        return "waiting"

    def poll(self) -> str:
        """``'waiting'`` 继续等 / ``'done'`` 可以关机 / ``'timeout'`` 等超时了（也关机）。"""
        if self.state != "waiting":
            return "done"
        if not self._is_running():
            self.state = "done"
            return "done"
        if self._clock() >= self._deadline:
            self.state = "timeout"
            return "timeout"
        return "waiting"
