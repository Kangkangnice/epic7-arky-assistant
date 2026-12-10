"""Create a user-reviewed, local diagnostic archive."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import platform
import re
from tempfile import NamedTemporaryFile
from time import perf_counter
from typing import TYPE_CHECKING, Callable
from zipfile import ZIP_DEFLATED, ZipFile

from auto_game_unified.core.build_identity import current_build_identity
from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment
from auto_game_unified.core.qqbot import redact_secrets
from auto_game_unified.desktop.catalog import PRODUCT_VERSION, route_by_name
if TYPE_CHECKING:
    from auto_game_unified.desktop.preflight import PreflightReport

PREFLIGHT_LOG_NAME = "desktop_preflight.log"
_PREFLIGHT_LOG_LIMIT = 256 * 1024

# QQ 通知出错时日志里可能带出 C2C 请求地址；openid 是接收者的个人标识，导出前抹掉。
_OPENID_PATH = re.compile(r"(/v2/users/)[^/\s\"']+(/messages)")


def append_preflight_log(root: Path, backend: str, message: str) -> None:
    path = root / "runtime_logs" / PREFLIGHT_LOG_NAME
    line = f"{datetime.now().isoformat(sep=' ', timespec='milliseconds')} 后端={backend} {message}\n".encode("utf-8")
    if message in {"环境检测开始", "运行环境复检开始"}:
        identity = json.dumps(current_build_identity(PRODUCT_VERSION), ensure_ascii=False)
        line += f"{datetime.now().isoformat(sep=' ', timespec='milliseconds')} 后端={backend} 构建身份={identity}\n".encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.stat().st_size + len(line) > _PREFLIGHT_LOG_LIMIT:
        path.replace(path.with_suffix(".log.1"))
    with path.open("ab") as log:
        log.write(line)


_TRACE_LIMIT = 256 * 1024


def _trace_path(root: Path, backend: str, failed: bool = False) -> Path:
    if backend not in {"emulator", "pc"}:
        raise ValueError("unsupported environment backend")
    suffix = "failure" if failed else "latest"
    return root / "runtime_logs" / f"environment-{backend}-{suffix}.json"


def _save_trace(path: Path, trace: EnvironmentTrace, build: dict) -> None:
    _write_trace_payload(path, {**trace.snapshot(), "build_identity": build})


def _write_trace_payload(path: Path, payload: dict) -> None:
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(payload, stream, ensure_ascii=False)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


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
                or payload.get("status") not in ("incomplete", "passed", "blocked", "exception")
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
                       probe: Callable[[], PreflightReport]) -> PreflightReport:
    """Retain the actual detection, never rerun it when exporting."""
    trace = EnvironmentTrace(backend, purpose)
    build = current_build_identity(PRODUCT_VERSION)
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
    if previous is not None and previous.get("status") == "incomplete":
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
            trace.status = "passed" if report.can_start else "blocked"
            trace.error_code = report.error_code or (None if report.can_start else "ENV-UNKNOWN")
            trace.event("detection_finished", warning=bool(report.warning))
            return replace(report, detection_id=trace.detection_id, error_code=trace.error_code)
        except Exception as error:
            trace.status = "exception"
            trace.error_code = "ENV-UNKNOWN"
            trace.event("detection_exception", exception_type=type(error).__name__)
            raise
        finally:
            trace.checkpoint = None
            persist(latest)
            if trace.status != "passed":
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
            "pc_initialization": "PC 初始化", "pc_calibration": "PC 窗口校准与身份",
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


def export_diagnostics(
    mode: str | None,
    *,
    root: Path,
    output_dir: Path,
    user_home: Path | None = None,
) -> Path:
    if mode is not None:
        route_by_name(mode)
    exported_at = datetime.now()
    output_dir.mkdir(parents=True, exist_ok=True)
    archive_path = output_dir / (
        f"epic7-{mode or 'environment'}-diagnostics-{exported_at:%Y%m%d-%H%M%S}.zip"
    )
    home = user_home or Path.home()
    metadata = {
        "product_version": PRODUCT_VERSION,
        "build_identity": current_build_identity(PRODUCT_VERSION),
        "mode": mode,
        "exported_at": exported_at.isoformat(timespec="seconds"),
        "python_version": platform.python_version(),
        "platform": platform.platform(),
    }

    with ZipFile(archive_path, "w", compression=ZIP_DEFLATED) as archive:
        evidence_status: dict[str, str] = {}
        for backend in ("emulator", "pc"):
            for failed in (False, True):
                path = _trace_path(root, backend, failed)
                parsed, state = _read_trace(path)
                name = f"environment/{path.name}"
                if parsed is not None:
                    try:
                        text = json.dumps(_redact_trace(parsed, home), ensure_ascii=False, indent=2)
                        if len(text.encode("utf-8")) > _TRACE_LIMIT:
                            state = "oversize"
                        else:
                            archive.writestr(name, text)
                    except (ValueError, RecursionError, TypeError):
                        state = "invalid"
                evidence_status[name] = state
        metadata["environment_evidence"] = evidence_status
        archive.writestr(
            "metadata.json",
            json.dumps(metadata, ensure_ascii=False, indent=2).encode("utf-8"),
        )
        logs = root / "runtime_logs"
        log_paths = [logs / PREFLIGHT_LOG_NAME, logs / f"{PREFLIGHT_LOG_NAME}.1"]
        if mode is not None:
            route_log = logs / f"epic7_{mode}.log"
            log_paths.extend([route_log, *(Path(f"{route_log}.{index}") for index in range(1, 5))])
        for path in log_paths:
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            archive.writestr(
                f"logs/{path.name}",
                _redact_home(text, home).encode("utf-8"),
            )

        if mode is not None:
            diagnostic_dir = root / "runtime_diagnostics" / f"epic7_{mode}"
            for path in sorted(diagnostic_dir.glob("*.png")):
                archive.write(path, f"diagnostics/{path.name}")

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
        return {key: _redact_trace(item, home) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_trace(item, home) for item in value]
    return value
