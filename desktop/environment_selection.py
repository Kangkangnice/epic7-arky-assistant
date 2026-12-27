"""Manual desktop discovery: both identities first, exactly one complete check."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
import platform
import struct
from typing import Callable

from auto_game_unified.core.adb_connection import AdbConnection
from auto_game_unified.core.environment_trace import EnvironmentTrace, ProbeError, finish_stage, note, stage
from auto_game_unified.core.pc_window import Epic7PcWindow, PC_INPUT_BACKGROUND
from auto_game_unified.core.window import Epic7Window
from auto_game_unified.desktop.diagnostics import recorded_preflight
from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus, _blocked, run_preflight


@dataclass(frozen=True)
class EnvironmentCandidate:
    """A discovered identity, not permission to start a task."""

    backend: str
    report: PreflightReport
    window: Epic7Window | Epic7PcWindow | None = None
    trace: EnvironmentTrace | None = None

    @property
    def available(self) -> bool:
        return self.report.status is PreflightStatus.DISCOVERED


def _discover_target(
    root: Path, backend: str, connection: AdbConnection,
    pc_window_factory: Callable[[], Epic7PcWindow],
    window_factory: Callable[..., Epic7Window], platform_name: str | None,
) -> EnvironmentCandidate:
    trace = EnvironmentTrace(backend, "manual")
    window = None

    def discover() -> PreflightReport:
        nonlocal window
        stage("system")
        system = platform_name or platform.system()
        bits = struct.calcsize("P") * 8
        note("system", platform=system, bits=bits)
        if system != "Windows" or bits != 64:
            return _blocked("当前仅支持 64 位 Windows", "ENV-SYS-001")
        finish_stage()

        if backend == "pc":
            stage("pc_initialization")
            try:
                window = pc_window_factory()
            except Exception as error:
                return _blocked(str(error), "ENV-PC-INIT", error)
            finish_stage()
            stage("pc_discovery")
            try:
                window.discover_target()
            except Exception as error:
                window.close()
                window = None
                return _blocked(str(error), "ENV-PC-004", error)
            finish_stage()
            return PreflightReport(PreflightStatus.DISCOVERED, "已发现 PC 游戏窗口")

        stage("emulator_discovery")
        try:
            window = window_factory(connection=connection)
        except Exception as error:
            if isinstance(error, ProbeError):
                return _blocked(str(error), error.code, error)
            return _blocked(f"模拟器连接初始化失败（{type(error).__name__}）：{error}", "ENV-ADB-INIT", error)
        package = window.game_package
        finish_stage(package=package)
        return PreflightReport(
            PreflightStatus.DISCOVERED, "已发现模拟器游戏实例",
            emulator_package=package, adb_connection=window.connection,
        )

    report = recorded_preflight(root, backend, "manual", discover, trace=trace)
    return EnvironmentCandidate(backend, report, window, trace)


def discover_environment_targets(
    root: Path, connection: AdbConnection, *,
    pc_window_factory: Callable[[], Epic7PcWindow] = Epic7PcWindow,
    window_factory: Callable[..., Epic7Window] = Epic7Window,
    platform_name: str | None = None,
) -> tuple[EnvironmentCandidate, ...]:
    """Find running games, not installed clients or ADB alias counts.

    PC enumeration and the existing ADB admission run independently; neither
    candidate is calibrated or screenshot-tested until selected. Explicit ADB
    configuration still means only that configured emulator may be discovered.
    """
    if connection != AdbConnection():
        return (_discover_target(root, "emulator", connection, pc_window_factory, window_factory, platform_name),)
    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = tuple(
            workers.submit(_discover_target, root, backend, connection, pc_window_factory, window_factory, platform_name)
            for backend in ("emulator", "pc")
        )
        return tuple(future.result() for future in futures)


def verify_environment_target(
    root: Path, candidate: EnvironmentCandidate, *,
    pc_input_mode: str = PC_INPUT_BACKGROUND, pc_manual_check: bool = True,
    platform_name: str | None = None,
) -> PreflightReport:
    """Complete the existing preflight on the chosen object, without rediscovery."""
    window = candidate.window
    if (not candidate.available or window is None or candidate.trace is None
            or candidate.trace.status != "discovered"):
        raise ValueError("必须先发现有效游戏目标，才能检测环境")

    def verify() -> PreflightReport:
        note("target_selected_for_preflight")
        return run_preflight(
            window_backend=candidate.backend, discovered_window=window,
            pc_input_mode=pc_input_mode, pc_manual_check=pc_manual_check,
            platform_name=platform_name,
        )

    return recorded_preflight(root, candidate.backend, "manual", verify, trace=candidate.trace)
