"""Create a user-reviewed, local diagnostic archive."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import platform
import re
from time import perf_counter
from typing import TYPE_CHECKING, Callable
from zipfile import ZIP_DEFLATED, ZipFile

from auto_game_unified.core.build_identity import current_build_identity
from auto_game_unified.core.emulator_rules import EMULATOR_BRANDS
from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment
from auto_game_unified.core.qqbot import redact_secrets
from auto_game_unified.core.logging_service import (
    DEFAULT_LOG_BACKUPS, PREFLIGHT_LOG_BYTES, PREFLIGHT_LOG_BACKUPS,
    append_log, format_log_line, log_parts, write_environment_snapshot,
)
from auto_game_unified.desktop.catalog import PRODUCT_VERSION, route_by_name
from auto_game_unified.desktop.report_storage import (
    DEFAULT_ARCHIVE_BYTES, DEFAULT_KEEP, DEFAULT_MAX_AGE_DAYS, DEFAULT_TOTAL_BYTES, publish_archive,
)
if TYPE_CHECKING:
    from auto_game_unified.desktop.preflight import PreflightReport

PREFLIGHT_LOG_NAME = "desktop_preflight.log"
_TRACE_LIMIT = 256 * 1024

# QQ 通知出错时日志里可能带出 C2C 请求地址；openid 是接收者的个人标识，导出前抹掉。
_OPENID_PATH = re.compile(r"(/v2/users/)[^/\s\"']+(/messages)")


def append_preflight_log(root: Path, backend: str, message: str) -> None:
    path = root / "runtime_logs" / PREFLIGHT_LOG_NAME
    line = format_log_line(f"后端={backend} {message}") + "\n"
    if message in {"环境检测开始", "运行环境复检开始"}:
        identity = json.dumps(diagnostic_build_identity(), ensure_ascii=False)
        line += format_log_line(f"后端={backend} 构建身份={identity}") + "\n"
    append_log(path, line, max_bytes=PREFLIGHT_LOG_BYTES, backups=PREFLIGHT_LOG_BACKUPS, binary=True)


def _trace_path(root: Path, backend: str, failed: bool = False) -> Path:
    if backend not in {"emulator", "pc"}:
        raise ValueError("unsupported environment backend")
    suffix = "failure" if failed else "latest"
    return root / "runtime_logs" / f"environment-{backend}-{suffix}.json"


def _save_trace(path: Path, trace: EnvironmentTrace, build: dict) -> None:
    _write_trace_payload(path, {**trace.snapshot(), "build_identity": build})


def _write_trace_payload(path: Path, payload: dict) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(data) > _TRACE_LIMIT:
        # Keep the failure/stage identity and the fact that events were omitted.
        payload = {**payload, "events": [],
                   "omitted_events": payload.get("omitted_events", 0) + len(payload.get("events", []))}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(data) > _TRACE_LIMIT:
            raise OSError("环境检测清单超过大小上限")
    write_environment_snapshot(path, data)

def _read_trace(path: Path) -> tuple[dict | None, str]:
    """Read a bounded snapshot and distinguish absent from unusable evidence."""
    try:
        with path.open("rb") as stream:
            raw = stream.read(_TRACE_LIMIT + 1)
        if len(raw) > _TRACE_LIMIT:
            return None, "oversize"
        payload = json.loads(raw)
        if (not isinstance(payload, dict) or payload.get("schema_version") != 1
                or not isinstance(payload.get("detection_id"), str)
                or not payload["detection_id"]
                or payload.get("status") not in ("incomplete", "discovered", "passed", "blocked", "exception")
                or not isinstance(payload.get("events"), list)):
            return None, "invalid"
        return payload, "available"
    except FileNotFoundError:
        return None, "absent"
    except OSError:
        return None, "unreadable"
    except (ValueError, RecursionError, TypeError):
        return None, "invalid"


def recorded_preflight(root: Path, backend: str, purpose: str,
                       probe: Callable[[], PreflightReport], *,
                       trace: EnvironmentTrace | None = None) -> PreflightReport:
    """Retain discovery and selected verification under one detection identity."""
    from auto_game_unified.desktop.preflight import PreflightStatus

    trace = trace or EnvironmentTrace(backend, purpose)
    if trace.backend != backend or trace.purpose != purpose:
        raise ValueError("environment trace does not match the selected check")
    trace.status = "incomplete"
    trace.error_code = None
    build = diagnostic_build_identity()
    latest = _trace_path(root, backend)

    def persist(path: Path) -> None:
        try:
            _save_trace(path, trace, build)
        except OSError as error:
            try:
                append_preflight_log(root, backend, f"检测证据写入失败：{type(error).__name__}")
            except OSError:
                pass

    # A process may have exited before its finally block. Preserve the last
    # observed incomplete attempt before replacing the latest snapshot.
    previous, _ = _read_trace(latest)
    if (previous is not None and previous.get("status") == "incomplete"
            and previous.get("detection_id") != trace.detection_id):
        try:
            _write_trace_payload(_trace_path(root, backend, failed=True), previous)
        except OSError as error:
            try:
                append_preflight_log(root, backend, f"中断检测证据保存失败：{type(error).__name__}")
            except OSError:
                pass

    persist(latest)
    last_checkpoint = perf_counter()

    def checkpoint(event: str) -> None:
        nonlocal last_checkpoint
        now = perf_counter()
        if event in {"stage_started", "adb_repair_started"} or now - last_checkpoint >= 1.0:
            persist(latest)
            last_checkpoint = now

    trace.checkpoint = checkpoint
    with collect_environment(trace):
        try:
            report = probe()
            discovered = report.status is PreflightStatus.DISCOVERED
            trace.status = "discovered" if discovered else "passed" if report.can_start else "blocked"
            trace.error_code = report.error_code or (None if (discovered or report.can_start) else "ENV-UNKNOWN")
            trace.event("target_discovered" if discovered else "detection_finished", warning=bool(report.warning))
            brand = report.brand
            if trace.error_code == "ENV-ADB-003":
                families = {family for e in trace.events if e["event"] == "emulator_processes"
                            for family in e["families"]}
                brands = [key for key, (_, rules) in EMULATOR_BRANDS.items() if families.intersection(rules)]
                if len(brands) == 1:
                    brand = brands[0]
            pc_client = report.pc_client
            if backend == "pc":
                clients = {e.get("client") for e in trace.events
                           if e["event"] == "pc_window_candidate" and e.get("identity_admitted")
                           and e.get("client") in {"steam", "stove"}}
                if len(clients) == 1:
                    pc_client = next(iter(clients))
            # Match the admitted loopback endpoint with already-recorded vendor proof.
            # Do not classify by port number or run additional ADB/host probes.
            if backend == "emulator" and report.adb_connection is not None:
                serial = report.adb_connection.serial
                if serial.startswith("127.0.0.1:"):
                    port = int(serial.rsplit(":", 1)[-1])
                    families = {e.get("family") for e in trace.events
                                if e["event"] == "adb_vendor_endpoint_evidence"
                                and port in e.get("matched", [])}
                    brands = [key for key, (_, rules) in EMULATOR_BRANDS.items()
                              if families.intersection(rules)]
                    if len(brands) == 1:
                        brand = brands[0]
            return replace(report, detection_id=trace.detection_id, error_code=trace.error_code,
                           brand=brand, pc_client=pc_client)
        except Exception as error:
            trace.status = "exception"
            trace.error_code = "ENV-UNKNOWN"
            trace.event("detection_exception", exception_type=type(error).__name__)
            raise
        finally:
            trace.checkpoint = None
            persist(latest)
            if trace.status in ("blocked", "exception", "incomplete"):
                persist(_trace_path(root, backend, failed=True))


def environment_summary(root: Path, backend: str, detection_id: str | None) -> str:
    """Summarize the exact current detection without probing the device again."""
    if not detection_id:
        return ""
    try:
        with _trace_path(root, backend).open("rb") as stream:
            raw = stream.read(_TRACE_LIMIT + 1)
        if len(raw) > _TRACE_LIMIT:
            return ""
        payload = json.loads(raw)
        if not isinstance(payload, dict) or payload.get("detection_id") != detection_id:
            return ""
        stage_names = {
            "system": "系统", "emulator_discovery": "模拟器发现与连接",
            "pc_initialization": "PC 初始化", "pc_discovery": "PC 游戏窗口发现",
            "pc_calibration": "PC 窗口校准与身份",
            "capture": "画面检查", "input_condition": "输入条件",
        }
        stage_name = payload.get("last_stage")
        if not isinstance(stage_name, str):
            stage_name = ""
        elapsed = payload.get("elapsed_ms")
        duration = f"{elapsed / 1000:.1f} 秒" if type(elapsed) in (int, float) and elapsed >= 0 else "未知"
        code = payload.get("error_code") or "无"
        return (f"检测阶段：{stage_names.get(stage_name, '未知')} · 耗时：{duration}\n"
                f"错误码：{code} · 检测编号：{detection_id}\n"
                "如需反馈，可在「运行日志」导出诊断包。")
    except (OSError, ValueError, TypeError, RecursionError):
        return ""


def environment_log_lines(root: Path, backend: str, detection_id: str | None) -> list[str]:
    """Render observed events from the exact completed check, without re-probing."""
    payload, _ = _read_trace(_trace_path(root, backend))
    if not detection_id or payload is None or payload["detection_id"] != detection_id:
        return []
    lines = []
    for event in payload["events"]:
        if not isinstance(event, dict):
            continue
        lines.append("环境证据 " + json.dumps(_redact_trace(event, Path.home()), ensure_ascii=False))
    if payload.get("omitted_events"):
        lines.append(f"环境证据截断 未记录事件={payload['omitted_events']}")
    lines.append(f"环境检测结束 阶段={payload['last_stage']} 状态={payload['status']} "
                 f"耗时={payload['elapsed_ms']}ms 错误码={payload['error_code'] or '无'}")
    return lines


def environment_entries(root: Path, home: Path) -> tuple[dict[str, str], list[tuple[str, bytes]]]:
    status: dict[str, str] = {}
    entries: list[tuple[str, bytes]] = []
    for backend in ("emulator", "pc"):
        for failed in (False, True):
            path = _trace_path(root, backend, failed)
            parsed, state = _read_trace(path)
            name = f"environment/{path.name}"
            if parsed is not None:
                try:
                    text = json.dumps(_redact_trace(parsed, home), ensure_ascii=False, indent=2)
                    data = text.encode("utf-8")
                    if len(data) > _TRACE_LIMIT:
                        state = "oversize"
                    else:
                        entries.append((name, data))
                except (ValueError, RecursionError, TypeError):
                    state = "invalid"
            status[name] = state
    return status, entries


def diagnostic_build_identity() -> dict:
    identity = dict(current_build_identity(PRODUCT_VERSION))
    identity.pop("source_commit", None)
    identity.pop("source_state", None)
    return identity


def export_diagnostics(
    mode: str | None,
    *,
    root: Path,
    output_dir: Path,
    user_home: Path | None = None,
    keep: int = DEFAULT_KEEP,
    archive_max_bytes: int = DEFAULT_ARCHIVE_BYTES,
    total_max_bytes: int = DEFAULT_TOTAL_BYTES,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
) -> Path:
    if mode is not None:
        route_by_name(mode)
    exported_at = datetime.now()
    output_dir.mkdir(parents=True, exist_ok=True)
    archive_path = output_dir / (
        f"epic7-{mode or 'environment'}-diagnostics-{exported_at:%Y%m%d-%H%M%S-%f}.zip"
    )
    home = user_home or Path.home()
    metadata = {
        "product_version": PRODUCT_VERSION,
        "build_identity": diagnostic_build_identity(),
        "mode": mode,
        "exported_at": exported_at.isoformat(timespec="seconds"),
        "python_version": platform.python_version(),
        "platform": platform.platform(),
    }

    if min(keep, archive_max_bytes, total_max_bytes, max_age_days) <= 0:
        raise ValueError("诊断归档容量、数量及期限必须为正数")
    evidence_status, files = environment_entries(root, home)
    metadata["environment_evidence"] = evidence_status
    logs = root / "runtime_logs"
    from auto_game_unified.core.emulator_adb import CAPTURE_FAILURE_FILENAME
    failure_payload = logs / CAPTURE_FAILURE_FILENAME
    if failure_payload.is_file() and failure_payload.stat().st_size <= archive_max_bytes:
        files.append((f"environment/{failure_payload.name}", failure_payload.read_bytes()))
    log_paths = log_parts(logs / PREFLIGHT_LOG_NAME, backups=PREFLIGHT_LOG_BACKUPS)
    if mode is not None:
        log_paths.extend(log_parts(logs / f"epic7_{mode}.log", backups=DEFAULT_LOG_BACKUPS))
    for path in log_paths:
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            files.append((f"logs/{path.name}", _redact_home(text, home).encode("utf-8")))
    # Legacy files are readable for explicit exports; new desktop exports do
    # not recreate or collect standalone screenshots.
    if mode is not None and output_dir != root / "reports":
        diagnostic_dir = root / "runtime_diagnostics" / f"epic7_{mode}"
        for path in sorted(diagnostic_dir.glob("*.png")):
            if path.stat().st_size <= archive_max_bytes:
                files.append((f"diagnostics/{path.name}", path.read_bytes()))
    limit = min(archive_max_bytes, total_max_bytes)
    omitted = []
    remaining = dict(files)
    optional = sorted(remaining, key=lambda name: (
        2 if name.startswith("environment/") else 0 if name.startswith("diagnostics/") else 1,
        name,
    ))
    while True:
        metadata["omitted_entries"] = [{"path": name, "reason": "archive_capacity"} for name in omitted]
        metadata["environment_evidence"] = {
            name: "omitted_capacity" if name in omitted else state
            for name, state in evidence_status.items()
        }
        with BytesIO() as buffer:
            with ZipFile(buffer, "w", compression=ZIP_DEFLATED) as archive:
                for name, content in remaining.items():
                    archive.writestr(name, content)
                archive.writestr("metadata.json", json.dumps(metadata, ensure_ascii=False, indent=2))
            if buffer.tell() <= limit:
                data = buffer.getvalue()
                break
        if not optional:
            raise OSError("诊断容量不足以保存环境清单")
        name = optional.pop(0)
        del remaining[name]
        omitted.append(name)
    publish_archive(archive_path, data, keep=keep, archive_max_bytes=archive_max_bytes,
                    total_max_bytes=total_max_bytes, max_age_days=max_age_days,
                    legacy_directory=root / "diagnostics" if output_dir == root / "reports" else None)
    return archive_path


def _redact_home(text: str, user_home: Path) -> str:
    redacted = text.replace(str(user_home), "%USERPROFILE%")
    redacted = redacted.replace(user_home.as_posix(), "%USERPROFILE%")
    # 诊断包可能被贴到群里：凭证与接收者 openid 一律脱敏后再打包。
    redacted = redact_secrets(redacted)
    return _OPENID_PATH.sub(r"\1%OPENID%\2", redacted)


def _redact_trace(value, home: Path):
    if isinstance(value, str):
        return _redact_home(value, home)
    if isinstance(value, dict):
        return {key: _redact_trace(item, home) for key, item in value.items()
                if key not in {"source_commit", "source_state"}}
    if isinstance(value, list):
        return [_redact_trace(item, home) for item in value]
    return value
