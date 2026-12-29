"""通用 ADB 模拟器后端：发现正在运行第七史诗（国服与外服）的安卓设备。

ADB 发现使用有限的厂商安装线索，抓图与输入统一走标准协议；需可访问的 ADB、已连接设备、
游戏包名匹配及受支持的画面尺寸。按游戏 PID 和安卓启动标识去重后仍有多个实例则报错。
既有 MuMu 实测：渲染区 1920x1080、screencap 与 tap 坐标一致、同一实例可暴露多个
设备号；抓帧约 1.1 秒。品牌无关的协议不等于所有模拟器都已实机验收。
横屏任务使用原始游戏像素，截图和输入须对应同一设备、游戏进程与显示区域。
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from time import monotonic, perf_counter, sleep
from typing import Callable, Iterator, TypedDict

import cv2
import numpy as np
import psutil

from . import frame_geometry, maa_discovery
from .adb_bound_stream import BoundAdbStream
from .adb_connection import PNG_FILE_BINDING_PATTERN, WINDOW_SESSION_PATTERN, is_loopback_serial
from .adb_detection_transport import CONFIRMED_MARKER, confirmed_alias_query
from .adb_png_recovery import decode_verified_png, recover_png
from .runtime import SceneEvidenceUnconfirmed
from .adb_raw_frame import RawFrameError, decode_opaque_rgba_bgr
from .capture_timing import capture_part
from .data_paths import data_root
from .environment_trace import ProbeError, device_alias, note
from .emulator_discovery import ReportedPort, androws_adb_paths, androws_install_roots, reported_ports, windows_process_snapshot
from .emulator_rules import (
    RULESET_VERSION, adb_paths_for_process, discovery_executable_names, discovery_families,
    listener_process_names, rule_for_process,
)

#: 第七史诗各发行版本的应用包名，用来从众多 adb 设备里认出「真正在跑游戏的那一个」。
#: 国服由紫龙发行（官方包及 vivo/应用宝等渠道包），外服由 STOVE 统一发行
#: （国际/亚/欧/美/日/韩服同一包名）。
COMMUNITY_PACKAGES = (
    "com.zlongame.cn.epicseven",              # 国服官方
    "com.zlongame.cn.epicseven.vivo",         # 国服 vivo 渠道
    "com.tencent.tmgp.zlongame.cn.epicseven", # 国服应用宝渠道
)
CN_GAME_PACKAGES = (*COMMUNITY_PACKAGES, "com.zlongame.cn.epicseven.bilibili", "com.zlongame.cn.epicseven.mi")
OVERSEAS_GAME_PACKAGES = (
    "com.stove.epic7.google",                 # 外服（STOVE：国际/亚/欧/美/日/韩服）
    "com.stove.epic7.google.kbinstaller",     # 外服分发变体
)
GAME_PACKAGES = (*CN_GAME_PACKAGES, *OVERSEAS_GAME_PACKAGES)

#: 命中的包名映射出的客户端区域。未知包名（空串）返回 None。
REGION_CN = "cn"
REGION_OVERSEAS = "overseas"
REGION_UNKNOWN = "unknown"


def region_for_package(package: str) -> str | None:
    if package in CN_GAME_PACKAGES:
        return REGION_CN
    if package in OVERSEAS_GAME_PACKAGES:
        return REGION_OVERSEAS
    if re.fullmatch(r"com\.(?:zlongame\.cn\.epicseven|stove\.epic7\.google)(?:\.[a-zA-Z][a-zA-Z0-9_]*)+", package):
        return REGION_UNKNOWN
    return None

#: 未匹配安装布局时，在常见安装根有限搜索标准 adb.exe。
_ADB_SEARCH_ROOTS = (
    r"C:\Program Files",
    r"C:\Program Files (x86)",
    r"D:\Program Files",
    r"D:\Program Files (x86)",
)

#: 只在安装根的浅层找（够覆盖各模拟器布局，又不至于扫爆整个盘）。
_ADB_SCAN_DEPTH = 5
_ADB_SCAN_DIRECTORIES = 512
_ADB_MAX_CANDIDATES = 8
_ADB_VERSION_TIMEOUT = 3.0
_MAX_LOCAL_CONNECTS = 16

#: adb 取图/指令超时（秒）。screencap 实测约 1.1s，留足余量。
_ADB_TIMEOUT = 20.0

#: 截图调用失败重试次数（调用失败≠黑屏；黑屏是正常画面，原样交判据）。
_CAPTURE_ATTEMPTS = 3
_CAPTURE_RETRY_SECONDS = 0.12
#: 解码失败时保留最后一次原始画面，供环境诊断包定位画面格式问题。
CAPTURE_FAILURE_FILENAME = "emulator-capture-failure.bin"
_CAPTURE_FAILURE_LIMIT = 16 * 1024 * 1024
_RAW_TRIAL_TIMEOUT = 3.0
# 秘密商店实跑默认直接无损 Raw；0 显式关闭。其他模拟器路线仍用公共 PNG。
SHOP_ADB_RAW_TRIAL_ENV = "EPIC7_SHOP_ADB_RAW_TRIAL"

class _ShopBindingOptions(TypedDict, total=False):
    shop_trial: bool


def _shop_binding_options(shop_trial: bool) -> _ShopBindingOptions:
    """仅店内显式传入兼容配置；公共调用保留原参数集合。"""
    return {"shop_trial": True} if shop_trial else {}


class _FixedPointBindingOptions(TypedDict, total=False):
    fixed_point: bool


def _fixed_point_binding_options(fixed_point: bool) -> _FixedPointBindingOptions:
    return {"fixed_point": True} if fixed_point else {}


#: 模拟器显示密度要求（dpi）。社区等竖屏 H5 画布与点击坐标按 1920x1080 / 280 dpi 标定，
#: 密度变化会缩放网页布局而原生横屏画面保持不变，环境检测须在排查前拦住。
REQUIRED_DISPLAY_DENSITY = 280


@dataclass(frozen=True)
class DisplayDensity:
    """``wm density`` 读数：物理密度与可选的覆盖密度，实际生效的是覆盖值。"""

    physical: int
    override: int | None = None

    @property
    def effective(self) -> int:
        return self.override if self.override is not None else self.physical


def parse_wm_density(output: str) -> DisplayDensity:
    """解析 ``wm density`` 输出；缺少物理密度时抛 ValueError，不猜默认值。"""
    values: dict[str, int] = {}
    for line in output.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"[ \t]*(Physical|Override) density:[ \t]*([0-9]{1,10})[ \t]*", line)
        if match is None or match[1] in values:
            raise ValueError("密度输出格式无法确认")
        value = int(match[2])
        if not 0 < value <= 2**31 - 1:
            raise ValueError("密度数值无效")
        values[match[1]] = value
    if "Physical" not in values:
        raise ValueError("未读到基础 DPI")
    return DisplayDensity(physical=values["Physical"], override=values.get("Override"))


#: 输入失败标记：模拟器控制台/adbd 出错时**退出码仍是 0**，失败只写在输出里。
_INPUT_FAILURE_MARKERS = (
    b"adb.exe:",
    b"device offline",
    b"device not found",
    b"error:",
    b"no devices/emulators found",
    b"closed",
)

#: adb 服务冷启动时``devices``会夹带这两行提示，首批设备状态可能仍是 offline。
_DAEMON_START_MARKERS = ("daemon not running", "daemon started successfully")


class EmulatorNotFound(ProbeError):
    """找不到正在运行第七史诗的安卓模拟器。"""


def _run(
    adb: Path,
    args: list[str],
    *,
    timeout: float = _ADB_TIMEOUT,
    server_port: int | None = None,
) -> subprocess.CompletedProcess:
    """统一执行 adb 命令，屏蔽窗口。

    超时做成关键字参数，测试里用二参数替身时也能接住 ``capture_render`` 的调用。
    """
    started = perf_counter()
    # Explicit local server selection must not inherit a different server socket.
    env = None
    prefix: list[str] = []
    if server_port is not None:
        env = os.environ.copy()
        for name in ("ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_PORT"):
            env.pop(name, None)
        prefix = ["-H", "127.0.0.1", "-P", str(server_port)]
    try:
        if args[2:4] == ["shell", "dumpsys"]:
            timeout = min(timeout, 3.0)
        result = subprocess.run(
            [str(adb), *prefix, *args],
            env=env,
            check=False,
            capture_output=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError) as error:
        note("adb_command_exception", command=_command_kind(args), exception_type=type(error).__name__,
             duration_ms=round((perf_counter() - started) * 1000))
        raise
    note("adb_command_result", command=_command_kind(args), returncode=result.returncode,
         duration_ms=round((perf_counter() - started) * 1000),
         stdout_bytes=len(result.stdout or b""), stderr_bytes=len(result.stderr or b""))
    return result


def _command_kind(args: list[str]) -> str:
    command = args[2:] if args[:1] in (["-s"], ["-t"]) else args
    if args[:1] == ["-t"] and command[:1] == ["exec-out"]:
        return "exec-out bound content"
    if len(command) == 2 and command[0] == "shell" and command[1].startswith("echo " + CONFIRMED_MARKER):
        return "shell confirmed alias"
    if command[:2] == ["shell", "dumpsys"]:
        return "shell foreground activity"
    if command[:2] == ["shell", "pidof"]:
        return "shell pidof"
    if command[:2] == ["shell", "cat"]:
        return "shell boot identity"
    if command in (["shell", "wm density"], ["shell", "wm", "density"]):
        return "shell wm density"
    if command[:2] == ["exec-out", "screencap"]:
        return "screencap"
    return command[0] if command and command[0] in {
        "devices", "connect", "reconnect", "kill-server", "start-server", "version",
    } else "other"


def _output_bytes(result: subprocess.CompletedProcess) -> bytes:
    return b"".join(
        bytes(stream)
        for stream in (result.stdout, result.stderr)
        if isinstance(stream, (bytes, bytearray))
    )


def _raise_on_adb_error(result: subprocess.CompletedProcess, action: str) -> None:
    """ADB 退出码非零或输出包含错误标记时抛出异常。"""
    output = _output_bytes(result)
    lowered = output.lower()
    if result.returncode != 0 or any(marker in lowered for marker in _INPUT_FAILURE_MARKERS):
        detail = output.decode("utf-8", "replace").strip().replace("\n", " ")
        if len(detail) > 100:
            detail = detail[:100] + "…（输出已截断）"
        markers = [marker.decode("ascii") for marker in _INPUT_FAILURE_MARKERS if marker in lowered]
        raise RuntimeError(
            f"ADB {action}返回异常；退出码={result.returncode}；"
            f"错误标记={','.join(markers) or '无'}；底层信息={detail or '无'}"
        )


def _adb_candidates(brand: str = "", directory: str = "") -> Iterator[tuple[Path, str]]:
    """Guide executable discovery only; device admission stays shared."""
    families = discovery_families(brand)
    if directory:
        root = Path(directory)
        if not root.is_dir():
            raise EmulatorNotFound("指定的模拟器安装目录不存在或无法访问。", "ENV-ADB-001")
        for candidate in _installed_adb_candidates(root, names=discovery_executable_names(brand),
                                                   confined=True):
            yield candidate, "selected_installation"
        return
    if not brand:
        on_path = shutil.which("adb")
        if on_path:
            yield Path(on_path), "PATH"

    tool_names = discovery_executable_names(brand)

    def process_candidates(executable: Path) -> Iterator[tuple[Path, str]]:
        if not brand and executable.name.casefold() in tool_names:
            yield executable, "running_adb"
            return
        rule = rule_for_process(executable.name)
        if rule is None or (families and rule.key not in families):
            return
        note("emulator_rule_matched", rule=rule.key, process=executable.name)
        for candidate in adb_paths_for_process(executable):
            if candidate.is_file():
                yield candidate, rule.key

    # Snapshot names are only hints. Confirm each relevant actual image path,
    # preserve PID order and the old candidate rules; any incomplete evidence
    # leaves the complete original scan available below.
    snapshot = windows_process_snapshot()
    if snapshot is not None:
        started = perf_counter()
        paths: list[Path] = []
        try:
            for pid, name in snapshot:
                key = name.casefold()
                rule = rule_for_process(key)
                if not ((not brand and key in tool_names) or
                        (rule is not None and (not families or rule.key in families))):
                    continue
                executable = Path(psutil.Process(pid).exe())
                if executable.name.casefold() != key:
                    raise OSError("process name and executable path disagree")
                paths.append(executable)
        except (OSError, psutil.Error) as error:
            note("adb_process_snapshot_fallback", exception_type=type(error).__name__,
                 duration_ms=round((perf_counter() - started) * 1000))
        else:
            note("adb_process_candidate_paths", candidates=len(paths),
                 duration_ms=round((perf_counter() - started) * 1000))
            for executable in paths:
                yield from process_candidates(executable)

    # Reached only if no fast candidate passed the unchanged version check,
    # or when snapshot evidence was unavailable. Keep every legacy fallback.
    try:
        for process in psutil.process_iter(["exe"]):
            exe = process.info.get("exe")
            if exe:
                yield from process_candidates(Path(exe))
    except (OSError, psutil.Error) as error:
        note("adb_process_discovery_error", exception_type=type(error).__name__)

    if not families or "androws" in families:
        for candidate in androws_adb_paths():
            yield candidate, "androws_registry"

    # A guided brand retry must not silently select an unrelated PATH/install-root ADB.
    if brand:
        return
    for search_root in _ADB_SEARCH_ROOTS:
        if Path(search_root).is_dir():
            for candidate in _installed_adb_candidates(Path(search_root), names=tool_names):
                yield candidate, "installation_root"


def _installed_adb_candidates(
    directory: Path, *, names: frozenset[str] = frozenset({"adb.exe"}), confined: bool = False,
) -> Iterator[Path]:
    root = directory.resolve() if confined else directory
    if confined and (root.parent == root or root.is_symlink()):
        raise EmulatorNotFound("需选择具体模拟器安装目录。", "ENV-ADB-001")
    for index, (current, dirs, files) in enumerate(os.walk(root)):
        if index >= _ADB_SCAN_DIRECTORIES:
            note("adb_scan_limit", directories=index)
            return
        current_path = Path(current)
        if confined:
            dirs[:] = sorted(name for name in dirs
                             if not (current_path / name).is_symlink()
                             and not (current_path / name).is_junction())
        for filename in sorted(files):
            if filename.casefold() not in names:
                continue
            candidate = current_path / filename
            if confined:
                try:
                    if candidate.is_symlink() or not candidate.resolve().is_relative_to(root):
                        continue
                except OSError:
                    continue
            yield candidate
        if len(current_path.relative_to(root).parts) >= _ADB_SCAN_DEPTH:
            dirs[:] = []


def _adb_version(adb: Path) -> str | None:
    """Validate the executable without contacting or restarting the ADB server."""
    try:
        result = _run(adb, ["version"], timeout=_ADB_VERSION_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as error:
        note("adb_candidate_rejected", executable=adb.name, reason=type(error).__name__)
        return None
    match = re.search(rb"Android Debug Bridge version ([0-9]+\.[0-9]+\.[0-9]+)",
                      _output_bytes(result))
    if result.returncode != 0 or match is None:
        note("adb_candidate_rejected", executable=adb.name, reason="invalid_version",
             returncode=result.returncode)
        return None
    return match[1].decode("ascii")


def find_adb(*, brand: str = "", directory: str = "") -> Path:
    """Select the first bounded candidate that answers the standard version probe.

    Version success does not establish a device connection. Do not cycle several
    ADB servers merely because the selected client cannot see a game.
    """
    note("adb_ruleset", version=RULESET_VERSION, guided_brand=brand or None,
         selected_installation=bool(directory))
    seen: set[Path] = set()
    for candidate, source in _adb_candidates(brand, directory):
        try:
            adb = candidate.resolve()
        except OSError:
            note("adb_candidate_rejected", executable=candidate.name, reason="path_resolution")
            continue
        if adb in seen:
            continue
        if len(seen) >= _ADB_MAX_CANDIDATES:
            note("adb_candidate_limit", limit=_ADB_MAX_CANDIDATES)
            break
        seen.add(adb)
        note("adb_candidate", source=source, executable=adb.name)
        version = _adb_version(adb)
        if version is not None:
            note("adb_selected", source=source, executable=adb.name, version=version)
            return adb

    if seen:
        raise EmulatorNotFound("发现 ADB 文件，但没有通过版本验证的候选。", "ENV-ADB-002")
    if brand or directory:
        raise EmulatorNotFound("未在指定模拟器线索中找到连接工具；可选择实际安装目录或使用高级连接设置。", "ENV-ADB-001")
    raise EmulatorNotFound(
        "未找到 adb.exe 或已知模拟器的 ADB 程序，请检查模拟器安装及系统 PATH。",
        "ENV-ADB-001",
    )


@dataclass(frozen=True)
class AdbDeviceSpec:
    """一个 adb 设备号 + 它所属的游戏进程 PID + 命中的游戏包名。"""

    serial: str
    game_pid: int
    game_package: str


@dataclass(frozen=True, slots=True)
class AdbContentTarget:
    """The game window session on one ADB transport, Android boot and display."""

    serial: str
    transport_id: int
    boot: str
    package: str
    physical_display: str = ""
    window_session: str = ""


def _bound_content_response(
    target: AdbContentTarget, response: bytes,
) -> tuple[AdbContentTarget, bytes]:
    """Accept a display and exact WindowManager session marker before any payload."""
    marker, separator, payload = response.partition(b"\n")
    display, delim, session = marker.removesuffix(b"\r").partition(b"|")
    if not separator or not delim or not re.fullmatch(rb"[0-9]{1,20}", display):
        raise SceneEvidenceUnconfirmed("同会话抓图未返回有效显示器及窗口身份")
    try:
        session_text = session.decode("ascii")
    except UnicodeDecodeError:
        raise SceneEvidenceUnconfirmed("同会话抓图未返回有效窗口身份") from None
    if not re.fullmatch(WINDOW_SESSION_PATTERN, session_text):
        raise SceneEvidenceUnconfirmed("同会话抓图未返回有效窗口身份")
    actual = replace(target, physical_display=display.decode("ascii"), window_session=session_text)
    if (target.physical_display and target.physical_display != actual.physical_display) or (
        target.window_session and target.window_session != actual.window_session
    ):
        raise SceneEvidenceUnconfirmed("模拟器同会话取图目标变化，停止运行")
    return actual, payload


def _boot_identity_digest(result: subprocess.CompletedProcess) -> str:
    """Accept only a successful, non-nil Android boot UUID; never use error text."""
    raw = (result.stdout or b"").strip().lower()
    if (result.returncode != 0 or raw == b"00000000-0000-0000-0000-000000000000"
            or not re.fullmatch(rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", raw)):
        return ""
    return hashlib.sha256(raw).hexdigest()


def _foreground_package(
    adb: Path, serial: str, runner: Callable[[Path, list[str]], subprocess.CompletedProcess],
) -> str | None:
    try:
        focus = runner(adb, [
            "-s", serial, "shell", "dumpsys", "activity", "activities",
            "|", "grep", "-E", "'mResumedActivity|topResumedActivity|ResumedActivity:'",
        ])
    except subprocess.TimeoutExpired:
        return None
    if focus.returncode:
        return None
    match = re.search(
        rb"(?:mResumedActivity|topResumedActivity|ResumedActivity)\s*[:=][^\n]*?\s([\w.]+)/",
        focus.stdout or b"",
    )
    return match[1].decode("ascii") if match else None


def _game_pids(output: bytes) -> tuple[int, ...]:
    """Compare all processes independent of the order returned by pidof."""
    tokens = output.split()
    if not all(p.isdigit() and len(p) <= 10 and 0 < int(p) <= 2147483647 for p in tokens):
        return ()
    return tuple(sorted({int(p) for p in tokens}))


def _probe_devices(
    adb: Path,
    game_packages: tuple[str, ...],
    runner: Callable[[Path, list[str]], subprocess.CompletedProcess],
    selected_serial: str = "",
    verified_serials: set[str] | None = None,
) -> tuple[list[AdbDeviceSpec], list[str], str, list[str]]:
    """列一次设备，返回（运行游戏的实例、离线设备、原始输出、在线设备）。"""
    try:
        listed = runner(adb, ["devices"])
    except subprocess.TimeoutExpired as error:
        raise ProbeError("ADB 设备列表查询超时。", "ENV-ADB-006") from error
    except (OSError, subprocess.SubprocessError) as error:
        raise ProbeError("ADB 设备列表查询执行失败。", "ENV-ADB-002") from error
    note("adb_devices_result", returncode=listed.returncode)
    try:
        _raise_on_adb_error(listed, "设备发现")
    except RuntimeError as error:
        raise ProbeError(str(error), "ENV-ADB-002") from error
    output = _output_bytes(listed).decode("utf-8", "replace")

    devices: list[tuple[AdbDeviceSpec, tuple[int, ...]]] = []
    boot_ids: dict[str, str] = {}

    def boot_id(serial: str) -> str:
        if serial not in boot_ids:
            try:
                result = runner(adb, ["-s", serial, "shell", "cat", "/proc/sys/kernel/random/boot_id"])
                boot_ids[serial] = _boot_identity_digest(result)
            except (OSError, subprocess.SubprocessError, RuntimeError) as error:
                boot_ids[serial] = ""
                note("adb_boot_identity_query_failed", device=device_alias(serial),
                     exception_type=type(error).__name__)
            note("adb_alias_identity", device=device_alias(serial), available=bool(boot_ids[serial]))
        return boot_ids[serial]

    offline: list[str] = []
    online: list[str] = []
    # Prefer the selected alias when several serials refer to the same instance.
    rows = output.splitlines()
    if selected_serial:
        rows.sort(key=lambda row: row.split()[:1] != [selected_serial])
    for line in rows:
        fields = line.split()
        if len(fields) < 2:
            continue
        serial, state = fields[0], fields[1]
        if state in {"device", "offline", "unauthorized", "recovery", "bootloader"}:
            note("adb_device", device=device_alias(serial), state=state)
        if state == "offline":
            offline.append(serial)
            continue
        if state != "device":
            continue
        if verified_serials is not None and serial not in verified_serials:
            raise EmulatorNotFound("无法核实模拟器连接端口归属。", "ENV-ADB-008")
        online.append(serial)
        # 同一实例可同时运行多个渠道。只查询前台活动，不记录其他应用信息。
        packages = game_packages
        if game_packages == GAME_PACKAGES:
            foreground = _foreground_package(adb, serial, runner)
            if foreground:
                if region_for_package(foreground) is None:
                    continue
                packages = (foreground,)
        matched_package = ""
        pids: tuple[int, ...] = ()
        for package in packages:
            try:
                pid_result = runner(adb, ["-s", serial, "shell", "pidof", package])
            except subprocess.TimeoutExpired as error:
                raise ProbeError("查询游戏进程超时。", "ENV-ADB-006") from error
            except (OSError, subprocess.SubprocessError) as error:
                raise ProbeError("无法查询游戏进程。", "ENV-ADB-002") from error
            # pidof returns 1 with empty output for an absent package.
            reply = _output_bytes(pid_result).strip().lower()
            if (pid_result.returncode not in (0, 1) or (pid_result.returncode and pid_result.stderr)
                    or b"permission denied" in reply or any(marker in reply for marker in _INPUT_FAILURE_MARKERS)):
                note("game_process_query_failed", device=device_alias(serial), returncode=pid_result.returncode)
                raise ProbeError("模拟器未能返回游戏进程状态。", "ENV-ADB-002")
            pids = _game_pids(pid_result.stdout or b"") if pid_result.returncode == 0 else ()
            note("game_process_query", device=device_alias(serial), package=package,
                 returncode=pid_result.returncode, numeric_pid_count=len(pids))
            if pids:
                matched_package = package
                break
        if not pids:
            continue
        same_process = [device for device, observed in devices if observed == pids
                        and device.game_package == matched_package]
        if same_process and (identity := boot_id(serial)) and any(
            boot_id(device.serial) == identity for device in same_process
        ):
            note("adb_duplicate_instance", device=device_alias(serial))
            continue
        note("adb_game_candidate", device=device_alias(serial), package=matched_package)
        devices.append((AdbDeviceSpec(serial, pids[0], matched_package), pids))
    return [device for device, _ in devices], offline, output, online


def _repair_adb(
    adb: Path,
    runner: Callable[[Path, list[str]], subprocess.CompletedProcess],
    commands: tuple[list[str], ...],
) -> tuple[str, ...]:
    """尝试有界连接；超时端口由随后设备列表确认，不以部分结果选择游戏。"""
    timed_out: list[str] = []
    for command in commands:
        note("adb_repair_started", command=_command_kind(command))
        try:
            result = runner(adb, command)
            note("adb_repair_result", command=_command_kind(command), returncode=result.returncode)
        except (OSError, subprocess.SubprocessError, RuntimeError) as error:
            note("adb_repair_exception", command=_command_kind(command), exception_type=type(error).__name__)
            if isinstance(error, subprocess.TimeoutExpired) and command[:1] == ["connect"]:
                timed_out.append(command[1])
    return tuple(timed_out)


def _local_emulator_ports(
    adb: Path | None = None, maa_candidates: maa_discovery.Candidates = (),
) -> list[int]:
    """Resolve current vendor endpoints against live local listener ownership."""
    emulator_names = listener_process_names()
    owners: dict[int, str] = {}
    processes: dict[str, set[Path]] = {}
    snapshot: dict[int, tuple[Path | None, float | None]] = {}
    androws_roots = androws_install_roots()
    try:
        for process in psutil.process_iter(["name", "exe", "create_time"]):
            name = (process.info.get("name") or "").casefold()
            exe = process.info.get("exe")
            path = Path(exe) if exe else None
            snapshot[process.pid] = (path, process.info.get("create_time"))
            rule = rule_for_process(name)
            if rule is not None:
                executables = processes.setdefault(rule.key, set())
                if path is not None:
                    executables.add(path)
            if name in emulator_names and rule is not None:
                owners[process.pid] = rule.key
                continue
            # Tencent can use versioned executable names. Only a process within
            # its registry-confirmed installation may own its documented port.
            if path is not None and any(path.is_relative_to(root) for root in androws_roots):
                owners[process.pid] = "androws"
    except (OSError, psutil.Error) as error:
        note("adb_port_owner_discovery_error", exception_type=type(error).__name__)
        return []
    note("emulator_processes", families=sorted(set(processes) | set(owners.values())))
    if not processes and not owners and not maa_candidates:
        return []

    # Toolkit already queried MuMuManager. Use its installation evidence once,
    # retaining manager discovery only for installations it did not describe.
    evidence: dict[str, set[ReportedPort]] = {}
    for candidate in maa_candidates:
        extras = candidate.config.get("extras")
        mumu = extras.get("mumu") if isinstance(extras, dict) else None
        if not isinstance(mumu, dict) or not is_loopback_serial(candidate.address):
            continue
        tool = candidate.adb_path.parent
        root = tool.parent
        if (tool.name.casefold() not in {"nx_main", "shell"} or root == root.parent
                or not isinstance(mumu.get("path"), str) or Path(mumu["path"]) != root):
            continue
        family = "mumu_nx" if tool.name.casefold() == "nx_main" else "mumu_legacy"
        port = int(candidate.address.split(":")[1])
        evidence.setdefault(family, set()).add(ReportedPort(port, install_root=root))
        if family in processes:
            remaining = {exe for exe in processes[family] if not exe.is_relative_to(root)}
            if remaining:
                processes[family] = remaining
            else:
                del processes[family]
    if processes and adb is not None and adb.is_file():
        for family, endpoints in reported_ports(processes).items():
            evidence.setdefault(family, set()).update(endpoints)
    try:
        listeners = psutil.net_connections(kind="tcp4")
    except (OSError, psutil.Error) as error:
        note("adb_port_discovery_error", exception_type=type(error).__name__)
        return []
    live_ports: dict[int, set[int]] = {}
    for connection in listeners:
        if (connection.pid is not None and connection.pid > 0 and connection.status == psutil.CONN_LISTEN
                and connection.laddr.ip == "127.0.0.1"):
            live_ports.setdefault(connection.laddr.port, set()).add(connection.pid)

    checked: dict[int, bool] = {}

    def current_owner(pid: int) -> bool:
        # PID creation time must survive the manager query and listener read.
        if pid not in checked:
            _, created = snapshot.get(pid, (None, None))
            try:
                checked[pid] = created is not None and created > 0 and psutil.Process(pid).create_time() == created
            except (OSError, psutil.Error):
                checked[pid] = False
        return checked[pid]

    preferred: set[int] = set()
    fallback: set[int] = set()
    disputed: set[int] = set()
    root_mismatch: set[int] = set()
    for family, endpoints in evidence.items():
        accepted: set[int] = set()
        no_listener: set[int] = set()
        ownership_mismatch: set[int] = set()
        reasons: set[str] = set()
        for endpoint in endpoints:
            if endpoint.rejected:
                reasons.add("conflicting_reports")
                ownership_mismatch.add(endpoint.port)
                disputed.add(endpoint.port)
                continue
            pids = live_ports.get(endpoint.port, set())
            if not pids:
                no_listener.add(endpoint.port)
                continue
            if len(pids) != 1:
                reasons.add("multiple_owners")
                ownership_mismatch.add(endpoint.port)
                disputed.add(endpoint.port)
                continue
            pid = next(iter(pids))
            owner_path, _ = snapshot.get(pid, (None, None))
            owner = owners.get(pid)
            if endpoint.owner_pid is not None and endpoint.owner_pid != pid:
                reasons.add("pid_mismatch")
            elif owner is not None and owner != family:
                reasons.add("vendor_mismatch")
            elif endpoint.install_root is not None and owner_path is None:
                reasons.add("owner_path_missing")
            elif endpoint.install_root is not None and owner_path is not None and not owner_path.is_relative_to(endpoint.install_root):
                reasons.add("outside_installation")
            elif endpoint.owner_pid is None and endpoint.install_root is None and owner is None:
                reasons.add("unknown_owner")
            elif not current_owner(pid):
                reasons.add("owner_lifetime_unconfirmed")
            else:
                accepted.add(endpoint.port)
                continue
            ownership_mismatch.add(endpoint.port)
            if endpoint.owner_pid is not None:
                # A contradictory exact PID cannot be downgraded.
                disputed.add(endpoint.port)
            elif endpoint.install_root is not None:
                # Another installation's stale report cannot confirm this
                # listener, but independent correct manager evidence may.
                root_mismatch.add(endpoint.port)
        preferred.update(accepted)
        note("adb_vendor_endpoint_evidence", family=family,
             reported=sorted({endpoint.port for endpoint in endpoints})[:32],
             matched=sorted(accepted)[:32], no_listener=sorted(no_listener)[:32],
             ownership_mismatch=sorted(ownership_mismatch)[:32], reason=sorted(reasons))

    # A framework-only layout needs a unique listener from the same installation.
    # A vendor PID or installation conflict always wins over this weaker hint.
    for candidate in maa_candidates:
        if not is_loopback_serial(candidate.address):
            continue
        tool = candidate.adb_path
        port = int(candidate.address.split(":")[1])
        pids = live_ports.get(port, set())
        if len(pids) != 1 or port in disputed or port in root_mismatch:
            continue
        pid = next(iter(pids))
        path, _ = snapshot.get(pid, (None, None))
        if owners.get(pid) == "androws" and port != 5555:
            continue
        if (path is not None and tool.parent != tool.parent.parent
                and path.parent == tool.parent and current_owner(pid)):
            preferred.add(port)
    preferred.difference_update(disputed)
    # MuMu NX exposes extra compatibility listeners on the same VM process.
    # Keep all independently reported endpoints and all other VM processes.
    confirmed_owners = {pid for port in preferred for pid in live_ports[port]}
    # Preserve bounded legacy discovery only where no manager evidence disputes
    # ownership. Exact conflict and PID reuse cannot be overridden by old names.
    for port, pids in live_ports.items():
        if len(pids) != 1 or port in disputed or port in root_mismatch:
            continue
        pid = next(iter(pids))
        owner_family = owners.get(pid)
        if owner_family is None or not current_owner(pid):
            continue
        if owner_family == "mumu_nx" and pid in confirmed_owners:
            continue
        if owner_family == "androws":
            if port == 5555:
                preferred.add(port)
        else:
            fallback.add(port)

    note("adb_port_evidence", confirmed=sorted(preferred)[:32],
         fallback_count=len(fallback - preferred), reported_families=sorted(evidence))
    return sorted(preferred) + sorted(fallback - preferred)


def reuse_confirmed_game_device(
    adb: Path, serial: str, package: str, boot: str,
    runner: Callable[..., subprocess.CompletedProcess],
) -> AdbDeviceSpec | None:
    """Fast recheck: all current online aliases must prove the same game and boot.

    Unknown, distinct or changed targets fall through to ordinary discovery;
    no reuse decision relies solely on an earlier successful report.
    """
    if not serial or package not in GAME_PACKAGES or not boot:
        return None
    try:
        listed = runner(adb, ["devices"])
        _raise_on_adb_error(listed, "设备发现")
        online = [parts[0] for line in _output_bytes(listed).decode("utf-8", "replace").splitlines()
                  if len(parts := line.split()) >= 2 and parts[1] == "device"]
        if serial not in online or len(online) > _MAX_LOCAL_CONNECTS:
            return None
        online.remove(serial)
        online.insert(0, serial)
        first_pids: tuple[int, ...] = ()
        query = confirmed_alias_query(package)
        markers = CONFIRMED_MARKER.encode("ascii")
        for alias in online:
            result = runner(adb, ["-s", alias, "shell", query], timeout=_ADB_VERSION_TIMEOUT)
            if result.returncode or result.stderr:
                return None
            match = re.fullmatch(
                markers + rb"BOOT\r?\n(.*?)\r?\n" + markers + rb"FOCUS\r?\n(.*?)\r?\n"
                + markers + rb"PID\r?\n(.*?)\r?\n" + markers + rb"END\r?\n?",
                result.stdout or b"", re.DOTALL,
            )
            if not match:
                return None
            observed = _boot_identity_digest(subprocess.CompletedProcess([], 0, match[1], b""))
            focus = re.search(rb"(?:mResumedActivity|topResumedActivity|ResumedActivity)\s*[:=][^\n]*?\s([\w.]+)/", match[2])
            pids = _game_pids(match[3])
            if (observed != boot or not focus or focus[1] != package.encode("ascii")
                    or not pids or (first_pids and pids != first_pids)):
                return None
            first_pids = pids
        if first_pids:
            note("adb_confirmed_target_reused", online_aliases=len(online), package=package)
            return AdbDeviceSpec(serial, first_pids[0], package)
    except (OSError, subprocess.SubprocessError, RuntimeError):
        pass
    return None


def discover_game_device(
    adb: Path,
    *,
    game_packages: tuple[str, ...] = GAME_PACKAGES,
    runner: Callable[[Path, list[str]], subprocess.CompletedProcess] = _run,
    allow_global_repair: bool = False,
    selected_serial: str = "",
    expected_package: str = "",
    maa_candidates: maa_discovery.Candidates | None = None,
) -> AdbDeviceSpec:
    """找到唯一一个「正在跑第七史诗」的 adb 设备（国服与外服包名都认）。

    同一模拟器可能有多个设备号。只有游戏包、完整 PID 集合和安卓启动标识
    同时一致，才能合并别名。设备编号与 TCP 端口不互相推算。

    默认不执行影响共享 ADB 服务的全局重连或重建；仅经明确授权的调用方可启用。
    未识别到游戏时，有限尝试厂商证据或已知模拟器进程确认拥有的本机回环端口。只支持单开。
    """
    note("adb_probe_started", executable=adb.name, registered_packages=list(game_packages))
    verified_ports = None
    verified_serials = None
    reported = {d.address for d in maa_candidates or ()}
    if maa_candidates:
        verified_ports = _local_emulator_ports(adb, maa_candidates) if any(map(is_loopback_serial, reported)) else []
        verified_serials = {f"127.0.0.1:{port}" for port in verified_ports}
        verified_serials.update(d.address for d in maa_candidates if d.address.startswith("emulator-"))
        for candidate in maa_candidates:
            note("maa_candidate", device=device_alias(candidate.address),
                 kind="tcp" if is_loopback_serial(candidate.address) else "emulator",
                 accepted=candidate.address in verified_serials)
    game_devices, offline, output, online = _probe_devices(adb, game_packages, runner, selected_serial, verified_serials)
    repairs = 0

    if allow_global_repair and not selected_serial and not game_devices and not online and (
        offline or any(marker in output.lower() for marker in _DAEMON_START_MARKERS)
    ):
        _repair_adb(adb, runner, (["reconnect", "offline"],))
        repairs = 1
        game_devices, offline, output, online = _probe_devices(adb, game_packages, runner, selected_serial, verified_serials)

        # 重连后设备已在线却没游戏进程 ⇒ 是「游戏没开」，不是连接故障，不再折腾服务。
        if not game_devices and not online:
            _repair_adb(adb, runner, (["kill-server"], ["start-server"]))
            repairs = 2
            game_devices, offline, output, online = _probe_devices(adb, game_packages, runner, selected_serial, verified_serials)

    if selected_serial and not any(d.serial == selected_serial for d in game_devices) and is_loopback_serial(selected_serial):
        unauthorized_serials = {parts[0] for line in output.splitlines()
                                if len(parts := line.split()) >= 2 and parts[1] == "unauthorized"}
        if selected_serial not in set(online) | unauthorized_serials:
            _repair_adb(adb, runner, (["connect", selected_serial],))
            repairs += 1
            game_devices, offline, output, online = _probe_devices(adb, game_packages, runner, selected_serial, verified_serials)

    if not selected_serial and (not game_devices or verified_ports is not None):
        if not allow_global_repair and (offline or any(marker in output.lower() for marker in _DAEMON_START_MARKERS)):
            note("adb_global_repair_skipped", reason="not_authorized")
        # An unrelated online device must not prevent discovery of an unconnected
        # emulator. Only use verified live loopback listener ownership.
        unauthorized = {fields[0] for line in output.splitlines()
                        if len(fields := line.split()) >= 2 and fields[1] == "unauthorized"}
        known = set(online) | unauthorized | set(offline)
        available = verified_ports if verified_ports is not None else _local_emulator_ports(adb)
        if game_devices:
            # Check remaining framework candidates for a second game instance.
            available = [port for port in available if f"127.0.0.1:{port}" in reported]
        ports = [port for port in available if f"127.0.0.1:{port}" not in known]
        note("adb_local_ports", ports=ports[:32], total=len(ports))
        if len(ports) > _MAX_LOCAL_CONNECTS:
            raise EmulatorNotFound("发现过多模拟器监听端口，无法安全确定连接目标。请关闭不用的模拟器后重试。",
                                   "ENV-ADB-007")
        commands = tuple(["connect", f"127.0.0.1:{port}"] for port in ports)
        timed_out: tuple[str, ...] = ()
        if commands:
            timed_out = _repair_adb(adb, runner, commands)
            repairs += 1
            game_devices, offline, output, online = _probe_devices(adb, game_packages, runner, selected_serial, verified_serials)
        if timed_out or reported:
            observed = {fields[0] for line in output.splitlines() if len(fields := line.split()) >= 2
                        and fields[1] in {"device", "offline", "unauthorized", "recovery", "bootloader"}}
            unresolved = set(timed_out) - observed
            if unresolved:
                note("adb_local_connect_incomplete", unresolved_count=len(unresolved))
                raise EmulatorNotFound(
                    "本机候选连接超时，无法确认唯一设备。请重新检测。", "ENV-ADB-006")
            missing = reported.intersection(verified_serials or ()) - observed
            if missing:
                note("maa_candidate_missing", count=len(missing))
                if game_devices:
                    raise EmulatorNotFound("模拟器候选已失联，无法确认唯一游戏实例。", "ENV-ADB-008")

    note("adb_probe_finished", game_candidates=len(game_devices), online=len(online),
         offline=len(offline), repair_rounds=repairs)
    if len(game_devices) > 1:
        devices = ", ".join(sorted(device.serial for device in game_devices))
        raise EmulatorNotFound(
            "检测到多个正在运行第七史诗的模拟器实例，当前只支持单开。"
            f"请只保留一个（在线设备：{devices}）后重试", "ENV-GAME-003"
        )
    if selected_serial and selected_serial not in online:
        if selected_serial in offline:
            raise EmulatorNotFound("指定设备离线，请检查模拟器连接。", "ENV-ADB-004")
        if any(len(parts := line.split()) >= 2 and parts[0] == selected_serial and parts[1] == "unauthorized" for line in output.splitlines()):
            raise EmulatorNotFound("指定设备尚未授权 ADB 调试。", "ENV-ADB-005")
        raise EmulatorNotFound("未确认指定设备连接，请核对高级连接设置。", "ENV-ADB-003")
    if not game_devices:
        if online:
            raise EmulatorNotFound(
                "ADB 已连接，但未找到正在运行第七史诗的安卓设备。"
                "请在模拟器中打开游戏（国服或外服）并进入大厅，再点「检测环境」。", "ENV-GAME-001"
            )
        repaired = f"已尝试修复 ADB 连接 {repairs} 次，仍未确认在线设备。" if repairs else ""
        if offline:
            raise EmulatorNotFound(
                f"ADB 设备 {', '.join(offline)} 处于 offline（离线）。"
                f"{repaired}请重启模拟器后再点「检测环境」。", "ENV-ADB-004"
            )
        has_unauthorized = any(len(fields := line.split()) >= 2 and fields[1] == "unauthorized"
                           for line in output.splitlines())
        if has_unauthorized:
            raise EmulatorNotFound("安卓设备尚未授权本机调试。", "ENV-ADB-005")
        raise EmulatorNotFound(f"ADB 未连接到安卓设备。{repaired}", "ENV-ADB-003")
    selected = game_devices[0]
    if selected_serial and selected.serial != selected_serial:
        raise EmulatorNotFound("已检测到的游戏与指定设备不一致，请重新检测或修改连接配置。", "ENV-GAME-002")
    if expected_package and selected.game_package != expected_package:
        raise EmulatorNotFound("游戏发行版本已变化，请重新检测环境。", "ENV-GAME-002")
    note("adb_target_selected", device=device_alias(selected.serial), package=selected.game_package)
    return selected


def _retain_failed_capture(data: bytes) -> None:
    """保留无法解码的原始画面，供环境诊断包定位问题；写入失败不影响主报错。"""
    try:
        path = data_root() / "runtime_logs" / CAPTURE_FAILURE_FILENAME
        path.parent.mkdir(parents=True, exist_ok=True)
        if not data or len(data) > _CAPTURE_FAILURE_LIMIT:
            path.unlink(missing_ok=True)
            note("adb_capture_failure_payload_omitted", bytes=len(data),
                 reason="empty" if not data else "size_limit")
            return
        temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        try:
            temp.write_bytes(data)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
        note("adb_capture_failure_payload", file=path.name, bytes=len(data),
             sha256=hashlib.sha256(data).hexdigest(),
             png_header=data[:8].hex(), tail=data[-8:].hex())
    except OSError:
        pass


class AdbEmulatorClient:
    """封装单个 adb 设备的抓图与输入。仅负责 I/O，不碰任何游戏判据。"""

    def __init__(
        self,
        adb: Path,
        device: AdbDeviceSpec,
        *,
        emit: Callable[[str], None] | None = None,
        runner: Callable[..., subprocess.CompletedProcess] = _run,
        sleep_fn: Callable[[float], None] = sleep,
        server_port: int | None = None,
    ) -> None:
        self._server_port = server_port
        self._stream: BoundAdbStream | None = None
        self._numbered_transport = False
        self.adb = adb
        self.device = device
        self._emit = emit or (lambda _message: None)
        self._runner = runner
        self._sleep = sleep_fn
        self.boot_identity = ""
        self._render_trial: str | None = None
        self._render_trial_target: AdbContentTarget | None = None
        self._render_trial_frame_started_at: float | None = None
        self._png_file_target: AdbContentTarget | None = None
        self._last_png_recovery_method = ""

    def close(self) -> None:
        if self._stream is not None:
            self._stream.close()

    def _base(self) -> list[str]:
        return ["-s", self.device.serial]

    def run_raw(self, command: str, *, timeout: float = _ADB_TIMEOUT) -> bytes:
        """执行原始 adb 命令，按 POSIX shlex.split 解析参数。

        Windows 反斜杠会被当作转义符；本地路径请使用专用方法或正斜杠，
        避免 pull 写至非预期位置后读取陈旧文件。
        """
        args = shlex.split(command)
        result = self._runner(self.adb, [*self._base(), *args], timeout=timeout)
        _raise_on_adb_error(result, "指令")
        return _output_bytes(result)

    def run_shell(self, command: str) -> bytes:
        """执行 ``adb shell <command>``，返回原始输出字节。"""
        result = self._runner(self.adb, [*self._base(), "shell", command])
        _raise_on_adb_error(result, "指令")
        return _output_bytes(result)

    def display_density(self, *, runner: Callable[..., subprocess.CompletedProcess] | None = None) -> DisplayDensity:
        """读取设备显示密度；查询或解析失败按 ENV-DPI-001 报出。"""
        try:
            result = (runner or self._runner)(self.adb, [*self._base(), "shell", "wm density"])
            _raise_on_adb_error(result, "指令")
            output = _output_bytes(result).decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError, RuntimeError) as error:
            note("display_density_query_failed", device=device_alias(self.device.serial),
                 reason="query_failed", exception_type=type(error).__name__)
            raise ProbeError("读取模拟器 DPI 失败：所选实例的 ADB 查询未成功。", "ENV-DPI-001") from error
        try:
            return parse_wm_density(output)
        except ValueError as error:
            note("display_density_query_failed", device=device_alias(self.device.serial),
                 reason="unrecognized_output")
            raise ProbeError("读取模拟器 DPI 失败：所选实例返回的密度格式无法确认。", "ENV-DPI-001") from error

    def screencap_bgr(self) -> np.ndarray:
        """抓一帧 BGR 画面（任意尺寸，供竖屏方向判定用）。调用失败重试。"""
        if self._png_file_target is not None:
            return self._capture_png_file(self._png_file_target)
        last_error: RuntimeError | None = None
        last_payload: bytes | None = None
        decode_failures = 0
        for attempt in range(_CAPTURE_ATTEMPTS):
            with capture_part("adb_png", transport="PNG"):
                result = self._runner(
                    self.adb,
                    [*self._base(), "exec-out", "screencap", "-p"],
                    timeout=_ADB_TIMEOUT,
                )
            if result.returncode == 0:
                data = bytes(result.stdout)
                last_payload = data
                # exec-out PNG 头包含合法 CRLF，直接解码原始字节，禁止换行替换。
                try:
                    with capture_part("decode"):
                        frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
                except Exception:  # noqa: BLE001 —— 解码失败按「调用失败」重试
                    frame = None
                if frame is not None:
                    return frame
                decode_failures += 1
                recovered = recover_png(data)
                if recovered is not None:
                    frame, method = recovered
                    if self._last_png_recovery_method != method:
                        _retain_failed_capture(data)
                        self._last_png_recovery_method = method
                    note("adb_png_recovered", method=method)
                    return frame
                last_error = RuntimeError("模拟器截图解码失败")
            else:
                last_error = RuntimeError(
                    f"模拟器截图调用失败：{_output_bytes(result).decode('utf-8', 'replace')[:100]}"
                )
            if attempt + 1 < _CAPTURE_ATTEMPTS:
                self._sleep(_CAPTURE_RETRY_SECONDS)
        if last_payload is not None:
            self._last_png_recovery_method = ""
            _retain_failed_capture(last_payload)
            # File transport is considered only for a sustained decode failure,
            # never after a successful ordinary frame or a lost ADB connection.
            if decode_failures == _CAPTURE_ATTEMPTS and self.boot_identity:
                try:
                    target = self.content_target()
                    frame = self._capture_png_file(target)
                except (RuntimeError, OSError, subprocess.SubprocessError, cv2.error) as error:
                    note("adb_png_file_failed", exception_type=type(error).__name__)
                else:
                    note("adb_png_file_selected")
                    return frame
        raise RuntimeError(
            f"模拟器窗口截图调用失败（连续 {_CAPTURE_ATTEMPTS} 次取不到画面）：{last_error}"
        )

    def png_file_binding(self) -> str:
        target = self._png_file_target
        return (
            f"{target.transport_id}:{target.physical_display}:{target.window_session}"
            if target else ""
        )

    def restore_png_file_binding(self, binding: str) -> None:
        """Reuse the proven preflight transport only for that same live session."""
        if not self.boot_identity or not re.fullmatch(PNG_FILE_BINDING_PATTERN, binding):
            return
        transport, display, window_session = binding.split(":", 2)
        target = self.content_target()
        if str(target.transport_id) == transport:
            self._png_file_target = replace(
                target, physical_display=display, window_session=window_session,
            )

    def _capture_png_file(self, target: AdbContentTarget) -> np.ndarray:
        """Capture a new file on the guarded game display, then pull via the same transport."""
        if target.transport_id <= 0:
            raise ProbeError("持续连接不支持切换到文件截图。", "ENV-CAP-001")
        if not self.boot_identity or target.boot != self.boot_identity:
            raise RuntimeError("无法确认原模拟器启动身份")
        remote = f"/data/local/tmp/arky-capture-{uuid4().hex}.png"
        # A remote exit status alone is insufficient with older ADB clients.
        # Require both the display identity and an explicit screenshot receipt.
        command = (
            """sh -c 'screencap -d "$1" -p "$2" && printf ARKY_CAPTURE_OK' """
            f'sh "$physical" {remote}'
        )
        try:
            with capture_part("adb_png", transport="PNG文件"):
                result = self._run_content_target(target, command, read=True, timeout=_ADB_TIMEOUT, png_recovery=True)
                bound, receipt = _bound_content_response(target, result.stdout or b"")
                if receipt != b"ARKY_CAPTURE_OK" or result.stderr:
                    raise RuntimeError("模拟器文件截图未返回有效回执")
                with TemporaryDirectory(prefix="arky-png-") as directory:
                    local = Path(directory) / "frame.png"
                    pulled = self._runner(
                        self.adb, ["-t", str(target.transport_id), "pull", remote, str(local)],
                        timeout=_ADB_TIMEOUT,
                    )
                    _raise_on_adb_error(pulled, "文件截图传输")
                    if not local.is_file() or local.stat().st_size > _CAPTURE_FAILURE_LIMIT:
                        raise RuntimeError("模拟器文件截图无有效文件")
                    data = local.read_bytes()
                # Revalidate the same display after transfer, not a different
                # game instance that happens to have the same resolution.
                verified = self._run_content_target(bound, "true", read=True, timeout=_ADB_TIMEOUT, png_recovery=True)
                confirmed, extra = _bound_content_response(bound, verified.stdout or b"")
                if confirmed != bound or extra or verified.stderr:
                    raise RuntimeError("模拟器文件截图的显示器或窗口会话已变化")
            with capture_part("decode"):
                frame = decode_verified_png(data)
            if frame is None or tuple(frame.shape[1::-1]) != frame_geometry.RENDER_SIZE:
                _retain_failed_capture(data)
                raise RuntimeError("模拟器文件截图解码失败")
            self._png_file_target = bound
            return frame
        finally:
            # Use the original transport only; never remove a file via serial
            # fallback after a reconnect. The generated name is never reused.
            try:
                identity = self._runner(self.adb, ["-t", str(target.transport_id), "shell",
                                        "cat", "/proc/sys/kernel/random/boot_id"], timeout=_ADB_VERSION_TIMEOUT)
                if _boot_identity_digest(identity) == target.boot:
                    removed = self._runner(self.adb, ["-t", str(target.transport_id), "shell", "rm", "-f", remote],
                                           timeout=_ADB_VERSION_TIMEOUT)
                    if removed.returncode:
                        note("adb_png_file_cleanup_failed")
            except (OSError, subprocess.SubprocessError, RuntimeError):
                note("adb_png_file_cleanup_failed")

    def capture_render(self) -> np.ndarray:
        """抓一帧 1920x1080 的 BGR 渲染画面（横屏段用；尺寸不对明确报错）。"""
        frame = self.screencap_bgr()
        if tuple(frame.shape[1::-1]) != frame_geometry.RENDER_SIZE:
            note("adb_render_dimensions", width=frame.shape[1], height=frame.shape[0])
            raise ProbeError(
                f"模拟器画面尺寸异常：{frame.shape[1]}x{frame.shape[0]}，"
                f"应为 {frame_geometry.RENDER_SIZE[0]}x{frame_geometry.RENDER_SIZE[1]}；"
                "请在模拟器设置里把分辨率调为 1920x1080（横屏）", "ENV-CAP-003"
            )
        return frame

    def shop_trial_target(self) -> AdbContentTarget | None:
        """The shop-only capture and input target; never used by other routes."""
        return self._render_trial_target

    def shop_trial_has_unbound_png_fallback(self) -> bool:
        """An already-selected ordinary PNG path carries no shop target."""
        return self._render_trial == "png" and self._render_trial_target is None

    def shop_trial_frame_started_at(self) -> float | None:
        """Start time of the exact returned bound shop sample, not the calibration batch."""
        return self._render_trial_frame_started_at

    def _shop_png(self, target: AdbContentTarget) -> np.ndarray:
        started = monotonic()
        frame, actual = self.capture_content_target(target, shop_trial=True)
        # First-frame RAW transport failure may leave only transport/boot/package
        # bound. PNG must perform its own guarded capture and bind the window.
        if (target.physical_display or target.window_session) and actual != target:
            raise RuntimeError("秘密商店取图目标变化，停止运行")
        self._render_trial_target = actual
        self._render_trial_frame_started_at = started
        return frame

    def capture_render_trial(
        self, *, check_stop: Callable[[], None], report: Callable[[str], None],
    ) -> np.ndarray:
        """Shop-only direct lossless RAW, with same-target PNG on capture failure."""
        check_stop()
        self._render_trial_frame_started_at = None
        target = self._render_trial_target
        if target is None:
            # The first RAW capture binds the physical display and exact window
            # session in its guarded response; no preliminary PNG is needed.
            target = self.content_target()
            self._render_trial_target = target

        if self._render_trial == "png":
            return self._shop_png(target)

        try:
            frame = self._raw_trial_frame(target)
        except (RawFrameError, cv2.error):
            # A malformed/unsupported payload or RAW transport failure supplies
            # no action evidence. Preserve the binding if the header arrived.
            self._render_trial = "png"
            report("模式=刷书签 模拟器取图=PNG 原因=无损取图失败，重新取图")
            check_stop()
            return self._shop_png(self._render_trial_target or target)

        if self._render_trial is None:
            self._render_trial = "raw"
            report("模式=刷书签 模拟器取图=原始无损帧")
        return frame

    def _raw_trial_frame(self, target: AdbContentTarget) -> np.ndarray:
        started = monotonic()
        try:
            with capture_part("adb_guarded", transport="同会话原始帧"):
                result = self._run_content_target(
                    target, 'sh -c \'screencap -d "$1" || true\' sh "$physical"',
                    read=True, timeout=_RAW_TRIAL_TIMEOUT, shop_trial=True,
                )
        except (OSError, subprocess.SubprocessError):
            raise RawFrameError("模拟器同会话取图调用失败") from None
        # No bytes means the RAW acquisition failed. The replacement must
        # pass the same guarded capture before any input may use its pixels.
        if not result.stdout:
            raise RawFrameError("模拟器同会话原始帧未返回数据")
        # The first guarded response binds the display and window session;
        # invalid identity is not a format failure and cannot cause fallback.
        actual, raw = _bound_content_response(target, result.stdout)
        if (target.physical_display or target.window_session) and actual != target:
            raise RuntimeError("秘密商店取图目标变化，停止运行")
        self._render_trial_target = actual
        if result.stderr:
            raise RawFrameError("模拟器同会话取图失败")
        with capture_part("decode"):
            frame = decode_opaque_rgba_bgr(raw, frame_geometry.RENDER_SIZE)
        self._render_trial_frame_started_at = started
        return frame

    def _content_transport(self) -> int:
        result = self._runner(self.adb, ["devices", "-l"])
        _raise_on_adb_error(result, "内容目标检查")
        rows = [line.split() for line in (result.stdout or b"").splitlines()]
        matches = [row for row in rows if row[:1] == [self.device.serial.encode()]]
        if len(matches) != 1:
            reason = "ambiguous_device" if matches else "device_missing"
        elif matches[0][1:2] != [b"device"]:
            reason = "device_not_online"
        else:
            ids = [field for field in matches[0][2:] if field.startswith(b"transport_id:")]
            if not ids:
                if self.boot_identity and not self._numbered_transport:
                    if self._stream is None:
                        self._stream = BoundAdbStream(self.device.serial, self._server_port)
                    return self._stream.identity
                reason = "missing_transport_id"
            elif len(ids) != 1 or not re.fullmatch(rb"transport_id:[1-9][0-9]{0,19}", ids[0]):
                reason = "invalid_transport_id"
            elif sum(row[2:].count(ids[0]) for row in rows) != 1:
                reason = "ambiguous_transport_id"
            elif self._stream is not None:
                reason = "transport_changed"
            else:
                self._numbered_transport = True
                return int(ids[0].split(b":")[1])
        note("adb_transport_rejected", reason=reason)
        if reason == "missing_transport_id":
            raise ProbeError("当前 ADB 未提供模拟器连接会话编号。", "ENV-ADB-009")
        raise ProbeError("无法唯一确认原模拟器的 ADB 连接会话", "ENV-ADB-008")

    def content_target(self) -> AdbContentTarget:
        """Resolve the configured endpoint once and read its boot via transport ID."""
        transport_id = self._content_transport()
        if self._stream is not None:
            result = self._stream.run("cat /proc/sys/kernel/random/boot_id", 3)
        else:
            result = self._runner(
                self.adb, ["-t", str(transport_id), "shell", "cat", "/proc/sys/kernel/random/boot_id"],
            )
        boot = _boot_identity_digest(result)
        if not boot or (self.boot_identity and boot != self.boot_identity):
            self.close()
            raise RuntimeError("无法确认原模拟器的 Android 启动身份")
        package = self.device.game_package
        if package not in GAME_PACKAGES:
            raise RuntimeError("无法确认内容输入的游戏应用")
        return AdbContentTarget(self.device.serial, transport_id, boot, package)

    def _run_content_target(
        self, target: AdbContentTarget, command: str, *, read: bool = False,
        after_validation: Callable[[], None] | None = None,
        timeout: float | None = None, shop_trial: bool = False, fixed_point: bool = False,
        png_recovery: bool = False,
    ) -> subprocess.CompletedProcess:
        """公共同会话契约；各绑定调用共用横屏视口校验。"""
        if (
            (target.serial, target.package)
            != (self.device.serial, self.device.game_package)
            or self._content_transport() != target.transport_id
            or (self.boot_identity and self.boot_identity != target.boot)
            or not re.fullmatch(r"[0-9a-f]{64}", target.boot)
            or target.package not in GAME_PACKAGES
            or (target.window_session and not re.fullmatch(WINDOW_SESSION_PATTERN, target.window_session))
            or (not read and not target.window_session)
        ):
            raise SceneEvidenceUnconfirmed("模拟器的内容目标已变化，已拒绝抓图或输入")
        # The operation and identity checks share one shell and transport.
        # ADB exec-out does not reliably carry a remote shell exit status.
        guard = (
            'guard_fail() { printf "ARKY_GUARD_%s\\n" "$1"; exit "$1"; }; '
            'read -r boot < /proc/sys/kernel/random/boot_id || guard_fail 41; '
            'sum=$(printf "%s" "$boot" | sha256sum) || guard_fail 41; '
            f'[ "${{sum%% *}}" = "{target.boot}" ] || guard_fail 42; '
        )
        # Task input requires one unscaled landscape default display.
        # Refuse absent or conflicting display/focus records rather than guessing
        # which display was captured or allowing Android to choose the tap target.
        # When the optional top-focus field is absent, require the same unique
        # focused WindowState on display 0 and the single viewport below.
        guard += (
            'window_dump=$(dumpsys window) || guard_fail 44; '
            'focus=$(printf "%s\\n" "$window_dump" | grep -E "^ *mCurrentFocus=") || guard_fail 44; '
            'top=$(printf "%s\\n" "$window_dump" | grep -E "^ *mTopFocusedDisplayId="); top_status=$?; '
            'case "$top_status" in '
            '0) case "$top" in *mTopFocusedDisplayId=0) ;; *) guard_fail 44;; esac; '
            '[ "$(printf "%s\\n" "$top" | wc -l)" -eq 1 ] || guard_fail 44;; '
            '1) ;; '
            '*) guard_fail 44;; esac; '
            '[ "$(printf "%s\\n" "$focus" | wc -l)" -eq 1 ] || guard_fail 44; '
            f'case "$focus" in *" {target.package}/"*) ;; *) guard_fail 44;; esac; '
        )
        # Reuse the already-read WindowManager dump. The focus window ID
        # selects its own display, Session and package records (AOSP WindowState.dump).
        # Do not bind a window title or ID across frames; the session survives
        # legitimate activity/window changes within the same app process.
        guard += (
            'focused=${focus#*=}; win=${focused#Window\\{}; win=${win%% *}; '
            'case "$win" in ""|*[!0-9a-fA-F]*) guard_fail 46;; esac; '
            'record=$(printf "%s\\n" "$window_dump" | grep -A 2 -E '
            '"^[[:space:]]*Window #[0-9]+ Window\\{$win ") || guard_fail 46; '
            'nl=\'\n\'; header=${record%%"$nl"*}; tail=${record#*"$nl"}; '
            '[ "$tail" != "$record" ] || guard_fail 46; '
            'session_line=${tail%%"$nl"*}; owner_line=${tail#*"$nl"}; '
            '[ "$owner_line" != "$tail" ] || guard_fail 46; '
            'case "$owner_line" in *"$nl"*) guard_fail 46;; esac; '
            'header=${header#"${header%%[![:space:]]*}"}; header=Window${header#* Window}; '
            '[ "$header" = "$focused:" ] || guard_fail 46; '
            'session_line=${session_line#"${session_line%%[![:space:]]*}"}; '
            'case "$session_line" in "mDisplayId=0 "*"mSession=Session{"*"} "*) ;; *) guard_fail 46;; esac; '
            'session=${session_line#*mSession=Session\\{}; session=${session%%\\}*}; '
            'case "$session" in *" "*) ;; *) guard_fail 46;; esac; '
            'session="${session%% *}:${session#* }"; '
            'owner_line=${owner_line#"${owner_line%%[![:space:]]*}"}; '
            f'case "$owner_line" in "mOwnerUid="*" package={target.package} "*) ;; *) guard_fail 46;; esac; '
        )
        if target.window_session:
            guard += f'[ "$session" = "{target.window_session}" ] || guard_fail 46; '
        # 同一显示器可重复出现，原生竖屏设备可旋转成横屏；实际画布和唯一视口仍须严格一致。
        guard += (
            'viewports=$(dumpsys input | grep -E "^[[:blank:]]*Viewport [A-Z]+:[[:blank:]]*displayId=" | '
            'sed "s/^[[:blank:]]*//;s/:[[:blank:]]*displayId=/: displayId=/;s/,[[:blank:]]*/, /g") || guard_fail 45; '
            'viewports=$(printf "%s\\n" "$viewports" | sort -u) || guard_fail 45; '
            '[ "$(printf "%s\\n" "$viewports" | wc -l)" -eq 1 ] || guard_fail 45; '
            'vp_ok=0; for o in 0 1 3; do '
            'case "$viewports" in *"Viewport INTERNAL: displayId=0, "*'
            '"orientation=$o, logicalFrame=[0, 0, 1920, 1080], "'
            '"physicalFrame=[0, 0, 1920, 1080], "*) vp_ok=1;; esac; '
            'done; [ "$vp_ok" = 1 ] || guard_fail 45; '
        )
        guard += (
            'case "$viewports" in *"uniqueId=local:"*) ;; *) guard_fail 45;; esac; '
            'physical=${viewports#*uniqueId=local:}; physical=${physical%%,*}; '
            'case "$physical" in ""|*[!0-9]*) guard_fail 45;; esac; '
        )
        if not read or ((shop_trial or fixed_point or png_recovery) and target.physical_display):
            if not re.fullmatch(r"[0-9]+", target.physical_display):
                raise RuntimeError("模拟器缺少同一内容显示器的抓图证明")
            guard += f'[ "$physical" = "{target.physical_display}" ] || guard_fail 45; '
        if fixed_point:
            # The user picks from the approved 280-DPI image. Reject a later
            # Android density change before sending to that fixed pixel.
            guard += (
                'density=$(wm density) || guard_fail 45; '
                'base=$(printf "%s\\n" "$density" | sed -n "s/^Physical density: //p"); '
                'over=$(printf "%s\\n" "$density" | sed -n "s/^Override density: //p"); '
                'case "$base" in ""|*[!0-9]*) guard_fail 45;; esac; '
                'case "$over" in *[!0-9]*) guard_fail 45;; esac; '
                f'[ "${{over:-$base}}" = "{REQUIRED_DISPLAY_DENSITY}" ] || guard_fail 45; '
            )
        if read:
            guard += 'printf "%s|%s\\n" "$physical" "$session"; '
        if after_validation is not None:
            after_validation()
        # A positive shell receipt avoids counting a rejected guard as a click
        # on older ADB servers that fail to propagate the remote exit status.
        fixed_receipt = "ARKY_FIXED_POINT_SENT"
        guarded_command = (
            f"{guard}{command} && printf '%s\\n' '{fixed_receipt}'"
            if fixed_point and not read else f"{guard}exec {command}"
        )
        if self._stream is not None:
            result = self._stream.run(guarded_command, timeout or _ADB_TIMEOUT)
        else:
            result = self._runner(
                self.adb, ["-t", str(target.transport_id), "exec-out" if read else "shell",
                           guarded_command],
                **({"timeout": timeout} if timeout is not None else {}),
            )
        # Some exec-out transports report success even when the guard stopped.
        # A stage marker is emitted only on rejection, never with valid pixels.
        marker = (result.stdout or b"")[:32].partition(b"\n")[0].removesuffix(b"\r")
        stages = {
            b"ARKY_GUARD_41": "启动身份读取",
            b"ARKY_GUARD_42": "启动身份不一致",
            b"ARKY_GUARD_44": "前台窗口或逻辑显示器",
            b"ARKY_GUARD_45": "物理显示器或画布",
            b"ARKY_GUARD_46": "前台窗口会话",
        }
        if marker in stages:
            note("adb_content_guard_rejected", reason=stages[marker])
            raise SceneEvidenceUnconfirmed(f"模拟器同会话操作失败，校验阶段={stages[marker]}，未重试")
        # Do not leak boot identity, script text, or client stderr from this path.
        if result.returncode in (41, 42, 43, 44, 45, 46):
            raise SceneEvidenceUnconfirmed("模拟器同会话操作失败，无法确认原模拟器、游戏进程或横屏显示区域，未重试")
        if result.returncode != 0 or (not read and any(
            marker in _output_bytes(result).lower() for marker in _INPUT_FAILURE_MARKERS
        )) or (
            fixed_point and not read and fixed_receipt.encode("ascii") not in _output_bytes(result).splitlines()
        ):
            raise RuntimeError("模拟器同会话操作失败，未重试")
        return result

    def capture_content_target(
        self, target: AdbContentTarget, *, shop_trial: bool = False, fixed_point: bool = False,
    ) -> tuple[np.ndarray, AdbContentTarget]:
        # File recovery is for the default task profile only. Keep the shop
        # RAW fallback and fixed-point tools on their own guarded transports.
        recover_file = bool(self.boot_identity) and not (shop_trial or fixed_point)
        if recover_file and self._png_file_target is not None:
            bound = self._png_file_target
            if replace(target, physical_display=bound.physical_display, window_session=bound.window_session) != bound or (
                target.physical_display and target.physical_display != bound.physical_display
            ) or (target.window_session and target.window_session != bound.window_session):
                raise SceneEvidenceUnconfirmed("模拟器文件截图原会话已变化")
            return self._capture_png_file(bound), bound

        # Pin retries to the first confirmed window. Never retry an identity
        # rejection, a transport error or a different-sized display.
        actual = target
        for attempt in range(_CAPTURE_ATTEMPTS if recover_file else 1):
            if attempt:
                self._sleep(_CAPTURE_RETRY_SECONDS)
            result = self._run_content_target(
                actual, 'screencap -d "$physical" -p', read=True,
                **_shop_binding_options(shop_trial),
                **_fixed_point_binding_options(fixed_point),
            )
            actual, raw = _bound_content_response(actual, result.stdout or b"")
            with capture_part("decode"):
                frame = (
                    cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
                    if raw.startswith(b"\x89PNG\r\n\x1a\n") else None
                )
                if frame is None:
                    recovered = recover_png(raw)
                    frame = recovered[0] if recovered is not None else None
            if frame is None:
                continue
            if tuple(frame.shape[1::-1]) != frame_geometry.RENDER_SIZE:
                raise SceneEvidenceUnconfirmed("同会话画面不符合横屏内容尺寸")
            return frame, actual
        if not recover_file:
            raise RuntimeError("同会话抓图未返回 PNG")
        _retain_failed_capture(raw)
        return self._capture_png_file(actual), actual

    def click_content_target(
        self, target: AdbContentTarget, point: tuple[int, int], *,
        after_validation: Callable[[], None], shop_trial: bool = False, fixed_point: bool = False,
    ) -> None:
        if not frame_geometry.is_content_point(point):
            raise RuntimeError("拒绝在安卓渲染区外点击")
        self._run_content_target(
            target, f"input touchscreen -d 0 tap {point[0]} {point[1]}", after_validation=after_validation,
            **_shop_binding_options(shop_trial),
            **_fixed_point_binding_options(fixed_point),
        )

    def back_content_target(
        self, target: AdbContentTarget, *, after_validation: Callable[[], None], shop_trial: bool = False,
    ) -> None:
        """Send Android Back on the routed logical display, never via serial fallback."""
        self._run_content_target(
            target, "input keyboard -d 0 keyevent 4", after_validation=after_validation,
            **_shop_binding_options(shop_trial),
        )

    def swipe_content_target(
        self, target: AdbContentTarget, start: tuple[int, int], end: tuple[int, int],
        duration_ms: int, *, after_validation: Callable[[], None], shop_trial: bool = False,
    ) -> None:
        """Send one raw gesture to the bound transport's primary game display."""
        if not frame_geometry.is_content_point(start) or not frame_geometry.is_content_point(end):
            raise RuntimeError("拒绝在安卓渲染区外滑动")
        if type(duration_ms) is not int or duration_ms <= 0:
            raise ValueError("滑动时长必须为正整数")
        self._run_content_target(
            target,
            f"input touchscreen -d 0 swipe {start[0]} {start[1]} {end[0]} {end[1]} {duration_ms}",
            after_validation=after_validation,
            **_shop_binding_options(shop_trial),
        )

    def tap(self, x: int, y: int) -> None:
        result = self._runner(self.adb, [*self._base(), "shell", "input", "tap", str(x), str(y)])
        _raise_on_adb_error(result, "点击")

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> None:
        result = self._runner(
            self.adb,
            [
                *self._base(), "shell", "input", "swipe",
                str(x1), str(y1), str(x2), str(y2), str(duration_ms),
            ],
        )
        _raise_on_adb_error(result, "滑动")

    def back(self) -> None:
        result = self._runner(self.adb, [*self._base(), "shell", "input", "keyevent", "4"])
        _raise_on_adb_error(result, "返回")

    def probe(self) -> None:
        result = self._runner(self.adb, [*self._base(), "shell", "echo", "ping"])
        _raise_on_adb_error(result, "通道探测")
        if b"ping" not in _output_bytes(result).lower():
            raise RuntimeError("模拟器输入通道探测无回显")

    def confirm_boot_identity(self, expected: str = "", *,
                              runner: Callable[..., subprocess.CompletedProcess] | None = None) -> str:
        """Pin the observed Android boot, without exporting its raw ID or digest."""
        try:
            result = (runner or self._runner)(
                self.adb, [*self._base(), "shell", "cat", "/proc/sys/kernel/random/boot_id"],
                timeout=_ADB_VERSION_TIMEOUT,
            )
            observed = _boot_identity_digest(result)
        except (OSError, subprocess.SubprocessError, RuntimeError) as error:
            note("adb_boot_identity_query_failed", exception_type=type(error).__name__)
            observed = ""
        note("adb_boot_identity", available=bool(observed), expected=bool(expected),
             matches=(observed == expected) if expected and observed else None)
        if expected and observed != expected:
            raise ProbeError("无法确认原模拟器启动身份，请重新检测环境。", "ENV-GAME-002")
        self.boot_identity = observed
        return observed

    def recover_target(self) -> None:
        """Reconnect only this explicit local endpoint, without restarting the server."""
        if is_loopback_serial(self.device.serial):
            self._runner(self.adb, ["connect", self.device.serial])
        self.probe()
        if self.boot_identity:
            self.confirm_boot_identity(self.boot_identity)
        result = self._runner(self.adb, [*self._base(), "shell", "pidof", self.device.game_package])
        pids = (result.stdout or b"").split()
        if result.returncode != 0 or str(self.device.game_pid).encode("ascii") not in pids:
            raise RuntimeError(f"原游戏进程 PID 未通过复查；退出码={result.returncode}；期望PID={self.device.game_pid}；读取PID={pids!r}")

    def description(self) -> str:
        return f"ADB 设备 {self.device.serial}（游戏进程 {self.device.game_pid}）"


__all__ = [
    "AdbDeviceSpec",
    "AdbEmulatorClient",
    "CN_GAME_PACKAGES",
    "COMMUNITY_PACKAGES",
    "DisplayDensity",
    "EmulatorNotFound",
    "GAME_PACKAGES",
    "OVERSEAS_GAME_PACKAGES",
    "REGION_CN",
    "REGION_OVERSEAS",
    "REGION_UNKNOWN",
    "REQUIRED_DISPLAY_DENSITY",
    "discover_game_device",
    "find_adb",
    "parse_wm_density",
    "region_for_package",
]
