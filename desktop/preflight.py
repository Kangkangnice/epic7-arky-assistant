"""Read-only checks performed before the desktop UI enables a live run."""

from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
import platform
import re
import struct
from time import sleep
from typing import Any, Callable

import numpy as np

from auto_game_unified.core import frame_geometry
from auto_game_unified.core.adb_connection import AdbConnection
from auto_game_unified.core.elevation import privilege_warning_for
from auto_game_unified.core.environment_trace import ProbeError, finish_stage, note, stage
from auto_game_unified.core.emulator_adb import REQUIRED_DISPLAY_DENSITY, DisplayDensity, region_for_package
from auto_game_unified.core.pc_capture_wgc import WgcStartupError
from auto_game_unified.core.pc_window import Epic7PcWindow, PC_INPUT_BACKGROUND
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
    DISCOVERED = "发现目标"


@dataclass(frozen=True)
class PreflightReport:
    status: PreflightStatus
    message: str
    screen_size: tuple[int, int] | None = None
    #: 模拟器后端命中的游戏包名；PC 后端与旧调用方为空。
    emulator_package: str = ""
    #: 模拟器权限高于助手时，UIPI 可能拦截输入。警告不影响 can_start；
    #: 提示用户以匹配的权限重启。空字符串与 None 表示无警告。
    warning: str | None = None
    error_code: str | None = None
    detection_id: str | None = None
    adb_connection: AdbConnection | None = None
    brand: str = ""

    @property
    def can_start(self) -> bool:
        return self.status is PreflightStatus.PASS

    @property
    def emulator_region(self) -> str | None:
        """命中的客户端区域（国服/外服）；未知时 None。"""
        return region_for_package(self.emulator_package)


def detect_environment(
    preferred: str, connection: AdbConnection, probe: Callable[[str], PreflightReport],
) -> tuple[str, PreflightReport]:
    """仅手动检测时尝试另一平台，复检和指定设备不改选。"""
    report = probe(preferred)
    if report.can_start or connection != AdbConnection():
        return preferred, report
    if preferred == "emulator" and report.error_code in {"ENV-ADB-001", "ENV-ADB-003", "ENV-GAME-001"}:
        alternate = "pc"
    elif preferred == "pc" and report.error_code == "ENV-PC-001":
        alternate = "emulator"
    else:
        return preferred, report
    other = probe(alternate)
    if other.can_start:
        return alternate, other
    label = "PC 客户端" if alternate == "pc" else "模拟器"
    summary = f"另测{label}失败 [{other.error_code or 'ENV-UNKNOWN'}] {other.message}"
    if other.detection_id:
        summary += f"（检测编号={other.detection_id}）"
    return preferred, replace(report, message=f"{report.message} {summary}")


_ADB_STEPS = {
    "ldplayer": "雷电：进入模拟器设置，找到「ADB 调试」，选择「开启本地连接」，保存后按提示重启。",
    "bluestacks": "蓝叠：设置 → 引擎设置 → 允许 ADB 连接。国际版：设置 → 高级（Advanced）→ Android Debug Bridge，打开并保存。",
    "androws": "应用宝电脑版：先启动游戏，再检查应用宝的「ADB 调试」开关是否打开。",
    "mumu": "MuMu：先启动游戏实例，在多开器的设置中心查看「ADB 端口」是否可用。无需手填端口。",
}


_DENSITY_FACTS_PREFIX = "所选模拟器实例：基础 DPI "


def _density_mismatch(density: DisplayDensity) -> str:
    required = REQUIRED_DISPLAY_DENSITY
    override = str(density.override) if density.override is not None else "未报告"
    facts = (f"{_DENSITY_FACTS_PREFIX}{density.physical}，Android 覆盖 DPI {override}，"
             f"实际生效 {density.effective}，要求 {required}。")
    steps = []
    if density.physical != required:
        steps.append(f"在模拟器设置中将该实例的基础 DPI 调整为 {required}")
    if density.override is not None:
        steps.append("将该实例 Android 设置中的「显示大小」恢复为默认")
    return facts + "请" + "，再".join(steps) + "，然后重新检测。"


def preflight_failure_hint(
    detail: str, *, recheck: bool = False, error_code: str | None = None, brand: str = "",
) -> str:
    """Use source error codes when available; preserve legacy message fallback."""
    hints = {
        "ENV-ADB-001": "未找到模拟器连接工具。确认模拟器已安装并启动后重新检测；仍失败时导出环境诊断包。",
        "ENV-ADB-002": "模拟器连接工具执行或验证失败。重启模拟器后重新检测；仍失败时导出环境诊断包。",
        "ENV-ADB-INIT": "模拟器连接初始化失败。请确认模拟器已启动，打开游戏后重新检测。仍失败请到日志页导出诊断包。",
        "ENV-PC-INIT": "PC 窗口检测初始化失败。确认游戏已启动并进入大厅后重新检测。仍失败可在日志页导出诊断包。",
        "ENV-PC-001": "未找到 PC 游戏窗口。请启动独立版或 Steam 版游戏，等游戏窗口出现后重新检测。",
        "ENV-CAP-005": "PC 后台截图会话未能启动。请在运行日志页导出环境诊断包，并保留本次检测编号。",
        "ENV-CAP-002": "截图为黑屏或纯色。请恢复游戏窗口，等游戏画面显示后重新检测。",
        "ENV-DPI-001": "未能确认所选模拟器实例的实际 DPI。请核对连接后重新检测；仍无法读取时，请导出本次环境诊断包。",
        "ENV-DPI-002": f"所选模拟器实例的实际 DPI 须为 {REQUIRED_DISPLAY_DENSITY}。请核对该实例的基础 DPI 和 Android 显示大小后重新检测。",
        "ENV-ADB-004": "设备处于离线状态，请重启对应模拟器后重新检测。",
        "ENV-ADB-005": "设备等待授权。请查看模拟器内的「允许 USB 调试」弹窗，仅在确认是自己信任的电脑时点「允许」，再重新检测。",
        "ENV-ADB-006": "ADB 查询超时，请确认模拟器响应正常，重新检测。",
        "ENV-ADB-007": "发现过多本机监听端口，请关闭不用的模拟器后重新检测；仍失败时导出环境诊断包。",
        "ENV-GAME-001": "ADB 已连接，但未确认游戏正在运行。请打开游戏并进入大厅后重试。",
        "ENV-GAME-002": "检测到的游戏与此前确认的连接不一致，请重新检测环境。",
        "ENV-PC-002": "发现相关 PC 窗口，但未满足已验证的客户端身份。请导出环境诊断包反馈客户端版本。",
    }
    if error_code == "ENV-DPI-002" and detail.startswith(_DENSITY_FACTS_PREFIX):
        return detail
    if error_code == "ENV-ADB-003" and detail.startswith("未确认指定设备连接"):
        return "指定设备未连接，请重新检测环境；仍失败时导出环境诊断包。"
    if error_code == "ENV-ADB-003":
        step = _ADB_STEPS.get(brand, "确认模拟器已启动、游戏已打开，并检查 ADB 本地连接是否开启。")
        return f"未连上模拟器。{step}之后点击「检测环境」。"
    if error_code in hints:
        return hints[error_code]
    if "模拟器截图解码失败" in detail:
        return "模拟器已送出画面，但助手无法读取。请重启模拟器实例后重新检测；仍失败时导出环境诊断包反馈。"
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
        return "将游戏切换为窗口模式并进入大厅后，再执行环境检测。"
    if "游戏所在显示器分辨率不足" in detail or "恢复原窗口失败" in detail:
        return detail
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
    if error_code == "ENV-UNKNOWN":
        return "检测过程意外中断。请在运行日志页点击「导出诊断包」，反馈本次检测编号和客户端版本。"
    if recheck:
        return "运行环境复检中断。请重新检测，若仍失败请在运行日志页导出诊断包。"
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
    """与 controller.start() 共用 resolve_plan()，只验证实际可执行路线的模板。"""
    runnable, skipped = controller.resolve_plan()
    for mode, _cycles in runnable:
        try:
            validate_route_templates(mode, template_root)
        except Exception as error:
            label = get_mode(mode).label
            raise RuntimeError(f"{label}：{error}") from error
    return runnable, skipped


def _blocked(message: str, code: str, error: Exception | None = None) -> PreflightReport:
    if isinstance(error, ProbeError):
        code = error.code
    # Display factual connection failures without referring to removed desktop settings.
    if code == "ENV-ADB-001" and message == "未在指定模拟器线索中找到连接工具；可选择实际安装目录或使用高级连接设置。":
        message = "未在指定模拟器线索中找到连接工具。"
    elif code == "ENV-ADB-003" and message == "未确认指定设备连接，请核对高级连接设置。":
        message = "未确认指定设备连接。"
    source = None
    if error is not None and error.__traceback__:
        frame = error.__traceback__
        while frame.tb_next:
            frame = frame.tb_next
        origin = frame.tb_frame.f_code
        source = f"{Path(origin.co_filename).name}:{frame.tb_lineno} {origin.co_name}"
    note("stage_failed", error_code=code, exception_type=type(error).__name__ if error else None,
         source=source, winerror=getattr(error, "winerror", None))
    return PreflightReport(PreflightStatus.BLOCK, message, error_code=code)


def _has_legacy_contrast(screen: np.ndarray) -> bool:
    """Apply the existing std>=1 gate without allocating a compatibility frame."""
    width, height = frame_geometry.REFERENCE_SIZE
    count = width * height * 3
    total = int(np.sum(screen, dtype=np.uint64))
    squares = int(np.einsum("ijk,ijk->", screen, screen, dtype=np.uint64))
    # Implicit padding contributes zeros only to the population size.
    return count * squares - total * total >= count * count


_CANVAS_SETTLE_ATTEMPTS = 10
_CANVAS_SETTLE_DELAY = 0.2
_CANVAS_EDGE_TOLERANCE = 4
_CANVAS_MIN_COVERAGE = 0.9


def _content_box(screen: np.ndarray, threshold: int = 8) -> tuple[int, int, int, int] | None:
    """Measured bounds of the non-black game content inside a raw RGB frame."""
    active = np.max(screen, axis=2) > threshold
    rows = np.where(active.any(axis=1))[0]
    cols = np.where(active.any(axis=0))[0]
    if not rows.size or not cols.size:
        return None
    return int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1


def _stale_canvas_content(screen: np.ndarray) -> bool:
    """Detect a captured canvas whose content does not fill the calibrated client area.

    A dark or fully black frame has no measurable content bounds and is left to
    the existing contrast gate; ordinary edge pixels are covered by the tolerance.
    """
    if screen.ndim != 3 or screen.shape[2] != 3:
        return False
    box = _content_box(screen)
    if box is None:
        return False
    target_w, target_h = frame_geometry.RENDER_SIZE
    width, height = box[2] - box[0], box[3] - box[1]
    return (
        width >= target_w * _CANVAS_MIN_COVERAGE
        and height >= target_h * _CANVAS_MIN_COVERAGE
        and (width < target_w - _CANVAS_EDGE_TOLERANCE
             or height < target_h - _CANVAS_EDGE_TOLERANCE)
    )


def _probe_content_frame(
    screen: np.ndarray, *, content_capture: bool,
) -> tuple[int, int] | PreflightReport:
    """Validate actual RGB while preserving the production contrast gate."""
    size = frame_geometry.RENDER_SIZE
    try:
        frame_geometry.require_render_frame(screen)
    except (AttributeError, ValueError):
        return _blocked(
            f"游戏原始画面格式异常：预期 {size[0]}x{size[1]} RGB（8 位）",
            "ENV-CAP-003",
        )

    note("frame_dimensions", width=size[0], height=size[1], coordinate_space="content")
    if content_capture:
        # The content-only diagnostic asks specifically for spatial variation.
        has_detail = max(float(screen[:, :, channel].std()) for channel in range(3)) >= 1.0
    else:
        has_detail = _has_legacy_contrast(screen)
    if not has_detail:
        return _blocked("游戏截图为黑屏或纯色画面", "ENV-CAP-002")
    return size if content_capture else frame_geometry.REFERENCE_SIZE


def _probe_pc(window: Epic7PcWindow, *, content_capture: bool = False,
              manual_check: bool | None = None) -> PreflightReport:
    """校准 PC 窗口并检测画面。校准入口会拦截目标权限高于助手的情况。"""

    stage("pc_calibration")
    try:
        if manual_check is not None:
            window.prepare_desktop_probe(manual=manual_check)
        calibration = window.ensure_render_size()
    except Exception as error:
        return _blocked(f"PC 客户端检查未通过：{error}", "ENV-PC-004", error)

    finish_stage(before=[calibration.before.width, calibration.before.height],
                 after=[calibration.after.width, calibration.after.height],
                 before_reference="after_window_restore_before_resize")
    stage("capture")
    finish = getattr(window, "finish_window_probe", None)
    try:
        stale = False
        screen = None
        for attempt in range(_CANVAS_SETTLE_ATTEMPTS):
            screen = window.capture_content()
            if not _stale_canvas_content(screen):
                break
            note("canvas_stale", attempt=attempt + 1)
            if attempt == 2:
                refresh = getattr(window, "refresh_canvas", None)
                if refresh is not None:
                    refresh()
            else:
                sleep(_CANVAS_SETTLE_DELAY)
        else:
            stale = True
        checked = (
            _blocked(
                "PC 游戏画布未铺满：实际画面仍停留在调整前的尺寸。"
                "请在游戏内手动切换一次全屏再切回普通窗口后重新检测环境。",
                "ENV-PC-005",
            )
            if stale else _probe_content_frame(screen, content_capture=content_capture)
        )
        if finish is not None:
            finish(passed=not isinstance(checked, PreflightReport))
    except Exception as error:
        code = "ENV-CAP-005" if isinstance(error, WgcStartupError) else "ENV-CAP-001"
        if finish is not None:
            try:
                finish(passed=False)
            except Exception as recovery:
                error = RuntimeError(f"{error}。恢复原窗口失败：{recovery}")
        return _blocked(f"PC 截图失败：{error}", code, error)
    if isinstance(checked, PreflightReport):
        return checked

    width, height = frame_geometry.RENDER_SIZE
    finish_stage(width=width, height=height)
    note("input_condition", status="not_live_tested")
    return PreflightReport(
        PreflightStatus.PASS,
        f"PC 客户端检查通过：客户区 {calibration.before.width}x{calibration.before.height}"
        f" → {calibration.after.width}x{calibration.after.height}",
        checked,
    )


def run_preflight(
    *,
    window_backend: str = "emulator",
    window_factory: Callable[[], Epic7Window] = Epic7Window,
    pc_input_mode: str = PC_INPUT_BACKGROUND,
    pc_window_factory: Callable[[], Epic7PcWindow] = Epic7PcWindow,
    pc_manual_check: bool | None = None,
    platform_name: str | None = None,
    adb_connection: AdbConnection | None = None,
    content_capture: bool = False,
    discovered_window: Epic7Window | Epic7PcWindow | None = None,
) -> PreflightReport:
    """Read backend-native RGB; keep the production gate and logical size by default.

    The explicit content-only diagnostic reports native size and spatial contrast.
    Neither mode changes calibration, input mapping, or route execution. The
    manual-selection flow may supply its already admitted discovery object.
    """
    if discovered_window is None:
        stage("system")
        system = platform_name or platform.system()
        bits = struct.calcsize("P") * 8
        note("system", platform=system, bits=bits)
        if system != "Windows" or bits != 64:
            return _blocked("当前仅支持 64 位 Windows", "ENV-SYS-001")
        finish_stage()

    if (content_capture or discovered_window is not None) and window_backend not in {"pc", "emulator"}:
        return _blocked(f"不支持的游戏设备：{window_backend}", "ENV-CAP-004")

    if window_backend == "pc":
        if discovered_window is None:
            stage("pc_initialization")
            try:
                window = pc_window_factory()
            except Exception as error:
                return _blocked(str(error), "ENV-PC-INIT", error)
            finish_stage()
        else:
            window = discovered_window
        try:
            if pc_input_mode != PC_INPUT_BACKGROUND:
                window.set_input_mode(pc_input_mode)
            return _probe_pc(window, content_capture=content_capture, manual_check=pc_manual_check)
        finally:
            close = getattr(window, "close", None)
            if close is not None:
                close()

    if discovered_window is None:
        stage("emulator_discovery")
        try:
            probe = (Epic7Window(connection=adb_connection)
                     if adb_connection is not None and window_factory is Epic7Window else window_factory())
        except Exception as error:
            if isinstance(error, ProbeError):
                return _blocked(str(error), error.code, error)
            return _blocked(f"模拟器连接初始化失败（{type(error).__name__}）：{error}", "ENV-ADB-INIT", error)
        finish_stage(package=getattr(probe, "game_package", ""))
    else:
        probe = discovered_window
    stage("display_density")
    try:
        density = probe.display_density()
    except Exception as error:
        return _blocked(str(error), "ENV-DPI-001", error)
    note("display_density", physical=density.physical, override=density.override,
         effective=density.effective, expected=REQUIRED_DISPLAY_DENSITY)
    if density.effective != REQUIRED_DISPLAY_DENSITY:
        return _blocked(_density_mismatch(density), "ENV-DPI-002")
    finish_stage(effective=density.effective)
    stage("capture")
    try:
        # A task-capable backend must pass the same guarded read as live input.
        preview = getattr(probe, "capture_task_preview", probe.capture_content)
        screen = preview()
        checked = _probe_content_frame(screen, content_capture=content_capture)
        if isinstance(checked, PreflightReport):
            return checked
    except Exception as error:
        return _blocked(str(error), "ENV-CAP-001", error)

    # 截图能过、点击未必能过：模拟器若以管理员启动，输入会被 UIPI 静默拦掉。
    # 这一步只提示、不阻断 —— 检测本身是成功的，见 PreflightReport.warning。
    width, height = frame_geometry.RENDER_SIZE
    finish_stage(width=width, height=height)
    stage("input_condition")
    warning = privilege_warning_for(probe) if probe is not None else None
    note("input_condition", status="warning" if warning else "not_live_tested")
    confirmed = getattr(probe, "confirmed_connection", None)
    return PreflightReport(
        PreflightStatus.PASS,
        "模拟器和截图检查通过",
        checked,
        emulator_package=getattr(probe, "game_package", "") if probe is not None else "",
        warning=warning,
        adb_connection=(confirmed() if callable(confirmed) else getattr(probe, "connection", None)),
    )
