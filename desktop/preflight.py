"""Read-only checks performed before the desktop UI enables a live run."""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import platform
import re
import struct
from typing import Any, Callable

import numpy as np

from auto_game_unified.core.elevation import privilege_warning_for
from auto_game_unified.core.pc_window import Epic7PcWindow
from auto_game_unified.core.window import Epic7Window
from auto_game_unified.games.epic7.modes import get_mode
from auto_game_unified.games.epic7.template_paths import (
    TemplateDir,
    resolve_template_dir,
    validate_production_resources,
)


class PreflightStatus(str, Enum):
    PASS = "通过"
    BLOCK = "阻止"


@dataclass(frozen=True)
class PreflightReport:
    status: PreflightStatus
    message: str
    screen_size: tuple[int, int] | None = None
    #: 「能跑，但大概率点不动」的提示（目前只有一种：模拟器权限比本程序高，
    #: 点击会被 UIPI 拦掉）。**它不影响 ``can_start``** —— 检测是通过的，
    #: 只是需要用户以管理员身份重启一次。空字符串与 None 都表示没有提示。
    warning: str | None = None

    @property
    def can_start(self) -> bool:
        return self.status is PreflightStatus.PASS


def preflight_failure_hint(detail: str, *, recheck: bool = False) -> str:
    """将已知底层错误转换成操作提示，原始内容仍由调用方记录。"""
    pc_count = re.search(r"实际找到 (\d+) 个", detail)
    if "多个正在运行第七史诗的模拟器实例" in detail or (
        pc_count and int(pc_count[1]) > 1
    ):
        return "检测到多个游戏实例，请关闭其他游戏实例后重新检测。"
    if "未找到正在运行第七史诗" in detail or (pc_count and pc_count[1] == "0"):
        return "未找到游戏，请确认游戏已启动后重新检测。"
    if "模拟器画面尺寸异常" in detail:
        return "请将模拟器分辨率设置为 1920 × 1080（横屏）后重新检测。"
    if "管理员权限运行" in detail or "以管理员身份" in detail:
        return "游戏与助手的运行权限不一致，请使用相同权限重新启动。"
    if "PC 游戏处于全屏模式" in detail:
        return "PC 客户端仅支持窗口模式。关闭游戏内全屏（Alt+Enter）后重新检测。"
    if "PC 游戏窗口调整未生效" in detail:
        return f"{detail}。显示分辨率需能容纳 1920 × 1080 客户区和窗口边框。"
    if "PC 游戏窗口调整失败" in detail:
        return f"{detail}。切换到普通窗口模式后重新检测。"
    if any(word in detail for word in ("黑屏", "截图", "最小化", "画布尺寸异常")):
        return "暂时无法获取游戏画面，请确认游戏窗口正常显示且未最小化。"
    if "未找到 adb.exe" in detail or "ADB 未连接" in detail:
        return "无法连接模拟器，请确认模拟器已启动并开启 ADB 调试后重新检测。"
    if "offline（离线）" in detail:
        return "无法连接模拟器，请尝试重启模拟器后重新检测。"
    if "64 位 Windows" in detail:
        return "当前仅支持 64 位 Windows 系统。"
    if recheck:
        return "运行环境发生异常，暂时无法开始任务，请重新检测。"
    return "请确认游戏窗口正常显示后重新检测。若仍失败，请查看运行日志。"


def template_root_for_backend(
    template_root: Path, window_backend: str
) -> Path | TemplateDir:
    """复检和实跑使用同一共享素材策略，PC 保留后端身份。"""
    validate_production_resources(Path(template_root))
    if window_backend == "pc":
        return resolve_template_dir(template_root, window_backend)
    return template_root


def _probe_templates(mode: str, template_root: Path) -> None:
    spec = get_mode(mode)
    spec.build_machine(template_root, spec.default_state)


def validate_route_templates(
    mode: str,
    template_root: Path,
    *,
    template_probe: Callable[[str, Path], None] = _probe_templates,
) -> None:
    template_probe(mode, template_root)


def validate_start_plan(
    controller: Any,
    template_root: Path | TemplateDir,
) -> tuple[tuple[tuple[str, int], ...], tuple[str, ...]]:
    """按当前后端筛掉用不了的路线，只对**真正要跑**的那几条验模板。

    2026-11-10 事故：界面开跑前拿 ``controller.plan()``（未过滤）逐条
    ``validate_route_templates``。模拟器下勾了只有 PC 素材的 story_star，
    在普通 Path 模板根上必然 FileNotFoundError；虽然 ``controller.start()``
    本来会跳过它，但界面在调用 start() 之前就被这道复检挡死，后面 7 条老路线
    一条都启动不了。这里与 start() 共用 ``resolve_plan()``，保证「验的」和
    「跑的」是同一份计划。
    """
    runnable, skipped = controller.resolve_plan()
    for mode, _cycles in runnable:
        try:
            validate_route_templates(mode, template_root)
        except Exception as error:
            label = get_mode(mode).label
            raise RuntimeError(f"{label}：{error}") from error
    return runnable, skipped


def _probe_pc(window: Epic7PcWindow) -> PreflightReport:
    """校准 PC 窗口并检测画面。校准入口会拦截目标权限高于助手的情况。"""

    try:
        calibration = window.ensure_render_size()
    except Exception as error:
        return PreflightReport(PreflightStatus.BLOCK, f"PC 客户端检查未通过：{error}")

    try:
        screen = window.capture()
    except Exception as error:
        return PreflightReport(PreflightStatus.BLOCK, f"PC 截图失败：{error}")

    height, width = screen.shape[:2]
    if (width, height) != (1982, 1132):
        return PreflightReport(
            PreflightStatus.BLOCK,
            f"PC 画布尺寸异常：{width}x{height}，预期 1982x1132",
        )
    if float(np.asarray(screen).std()) < 1.0:
        return PreflightReport(PreflightStatus.BLOCK, "游戏截图为黑屏或纯色画面")

    return PreflightReport(
        PreflightStatus.PASS,
        f"PC 客户端检查通过：客户区 {calibration.before.width}x{calibration.before.height}"
        f" → {calibration.after.width}x{calibration.after.height}",
        (width, height),
    )


def run_preflight(
    *,
    window_backend: str = "emulator",
    window_factory: Callable[[], Epic7Window] = Epic7Window,
    pc_window_factory: Callable[[], Epic7PcWindow] = Epic7PcWindow,
    platform_name: str | None = None,
) -> PreflightReport:
    if (platform_name or platform.system()) != "Windows" or struct.calcsize("P") != 8:
        return PreflightReport(PreflightStatus.BLOCK, "首版仅支持 64 位 Windows")

    if window_backend == "pc":
        return _probe_pc(pc_window_factory())

    probe: Epic7Window | None = None
    try:
        probe = window_factory()
        screen = probe.capture()
        height, width = screen.shape[:2]
        if (width, height) != (1982, 1132):
            raise RuntimeError(
                f"画布尺寸异常：{width}x{height}，预期 1982x1132"
            )
        if float(np.asarray(screen).std()) < 1.0:
            raise RuntimeError("游戏截图为黑屏或纯色画面")
    except Exception as error:
        return PreflightReport(PreflightStatus.BLOCK, str(error))

    # 截图能过、点击未必能过：模拟器若以管理员启动，输入会被 UIPI 静默拦掉。
    # 这一步只提示、不阻断 —— 检测本身是成功的，见 PreflightReport.warning。
    warning = privilege_warning_for(probe) if probe is not None else None
    return PreflightReport(
        PreflightStatus.PASS,
        "模拟器和截图检查通过",
        (width, height),
        warning=warning,
    )
