import json
import subprocess
import sys
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from auto_game_unified.desktop.diagnostics import append_preflight_log, export_diagnostics


def test_export_contains_selected_mode_only_and_redacts_home(tmp_path):
    root = tmp_path / "repo"
    (root / "runtime_logs").mkdir(parents=True)
    diagnostic_dir = root / "runtime_diagnostics" / "epic7_story"
    diagnostic_dir.mkdir(parents=True)
    home = tmp_path / "User Name"
    (root / "runtime_logs" / "epic7_story.log").write_text(
        f"诊断={home / 'secret.png'}\n",
        encoding="utf-8",
    )
    (root / "runtime_logs" / "epic7_arena.log").write_text(
        "other",
        encoding="utf-8",
    )
    (root / "runtime_logs" / "desktop_preflight.log").write_text(
        f"环境检测阻止：{home / '安装目录'}\n",
        encoding="utf-8",
    )
    (diagnostic_dir / "current.png").write_bytes(b"png")

    output = export_diagnostics(
        "story",
        root=root,
        output_dir=tmp_path / "exports",
        user_home=home,
    )

    with ZipFile(output) as archive:
        names = archive.namelist()
        assert "logs/epic7_story.log" in names
        assert "diagnostics/current.png" in names
        assert all("arena" not in name for name in names)
        assert "%USERPROFILE%" in archive.read(
            "logs/epic7_story.log"
        ).decode("utf-8")
        assert "环境检测阻止：%USERPROFILE%" in archive.read(
            "logs/desktop_preflight.log"
        ).decode("utf-8")
        metadata = json.loads(archive.read("metadata.json"))
        assert metadata["mode"] == "story"


def test_export_without_runtime_files_still_contains_metadata(tmp_path):
    output = export_diagnostics(
        "hero_synthesis",
        root=tmp_path / "empty",
        output_dir=tmp_path / "exports",
        user_home=tmp_path,
    )

    with ZipFile(output) as archive:
        assert archive.namelist() == ["metadata.json"]


def test_export_includes_retained_failed_capture_payload(tmp_path):
    from auto_game_unified.core.emulator_adb import CAPTURE_FAILURE_FILENAME

    root = tmp_path / "repo"
    logs = root / "runtime_logs"
    logs.mkdir(parents=True)
    payload = b"\x89PNG\r\n\x1a\n" + b"broken-capture" * 16
    (logs / CAPTURE_FAILURE_FILENAME).write_bytes(payload)

    output = export_diagnostics(
        None, root=root, output_dir=tmp_path / "exports", user_home=tmp_path,
    )

    with ZipFile(output) as archive:
        assert archive.read(f"environment/{CAPTURE_FAILURE_FILENAME}") == payload


def test_export_redacts_qqbot_credentials_and_openid(tmp_path):
    root = tmp_path / "repo"
    (root / "runtime_logs").mkdir(parents=True)
    (root / "runtime_logs" / "epic7_story.log").write_text(
        "Authorization: QQBot TOKEN123\n"
        "请求 https://api.sgroup.qq.com/v2/users/OPENID-XYZ/messages\n"
        'access_token": "LEAK"\n',
        encoding="utf-8",
    )

    output = export_diagnostics(
        "story", root=root, output_dir=tmp_path / "exports", user_home=tmp_path
    )

    with ZipFile(output) as archive:
        text = archive.read("logs/epic7_story.log").decode("utf-8")
    assert "TOKEN123" not in text
    assert "OPENID-XYZ" not in text
    assert "LEAK" not in text
    assert "%REDACTED%" in text
    assert "%OPENID%" in text


def test_preflight_build_identity_is_retained_at_detection_time(tmp_path, monkeypatch):
    from auto_game_unified.desktop import diagnostics

    build = {"build_id": "a" * 32, "source_commit": "b" * 40}
    monkeypatch.setattr(diagnostics, "current_build_identity", lambda version: build)
    append_preflight_log(tmp_path, "emulator", "环境检测开始")
    monkeypatch.setattr(diagnostics, "current_build_identity", lambda version: {"build_id": "c" * 32})
    output = export_diagnostics(None, root=tmp_path, output_dir=tmp_path / "exports")
    with ZipFile(output) as archive:
        log = archive.read("logs/desktop_preflight.log").decode("utf-8")
        metadata = json.loads(archive.read("metadata.json"))
    assert "a" * 32 in log
    assert "b" * 40 not in log
    assert "c" * 32 not in log
    assert metadata["build_identity"]["build_id"] == "c" * 32


def test_environment_trace_keeps_failure_after_success(tmp_path):
    from auto_game_unified.core.environment_trace import stage, note
    from auto_game_unified.desktop.diagnostics import recorded_preflight
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    def probe():
        stage("adb")
        note("device", state="offline")
        return PreflightReport(PreflightStatus.BLOCK, "failure", error_code="ENV-ADB-004")

    recorded_preflight(tmp_path, "emulator", "manual", probe)
    recorded_preflight(tmp_path, "emulator", "manual",
                       lambda: PreflightReport(PreflightStatus.PASS, "ok"))
    output = export_diagnostics(None, root=tmp_path, output_dir=tmp_path / "exports")
    with ZipFile(output) as archive:
        failure = json.loads(archive.read("environment/environment-emulator-failure.json"))
        latest = json.loads(archive.read("environment/environment-emulator-latest.json"))
    assert latest["status"] == "passed"
    assert failure["error_code"] == "ENV-ADB-004"
    assert failure["events"][1]["state"] == "offline"
    assert latest["detection_id"] != failure["detection_id"]


def test_environment_exception_retained(tmp_path):
    import pytest
    from auto_game_unified.desktop.diagnostics import recorded_preflight

    def broken():
        raise RuntimeError("private details")

    with pytest.raises(RuntimeError):
        recorded_preflight(tmp_path, "pc", "manual", broken)
    snapshot = json.loads((tmp_path / "runtime_logs" / "environment-pc-failure.json").read_text(encoding="utf-8"))
    assert snapshot["status"] == "exception"
    assert snapshot["error_code"] == "ENV-UNKNOWN"
    assert "private details" not in json.dumps(snapshot)


def test_stage_checkpoint_exists_before_probe_returns(tmp_path):
    from auto_game_unified.core.environment_trace import stage
    from auto_game_unified.desktop.diagnostics import recorded_preflight
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    def probe():
        stage("capture")
        path = tmp_path / "runtime_logs" / "environment-pc-latest.json"
        partial = json.loads(path.read_text(encoding="utf-8"))
        assert partial["status"] == "incomplete"
        assert partial["last_stage"] == "capture"
        return PreflightReport(PreflightStatus.PASS, "ok")

    result = recorded_preflight(tmp_path, "pc", "manual", probe)
    final = json.loads((tmp_path / "runtime_logs" / "environment-pc-latest.json").read_text(encoding="utf-8"))
    assert final["detection_id"] == result.detection_id
    assert final["status"] == "passed"


def test_trace_write_failure_does_not_change_admission(tmp_path, monkeypatch):
    from auto_game_unified.desktop import diagnostics
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    def fail(*args, **kwargs):
        raise OSError("no storage")

    monkeypatch.setattr(diagnostics, "_save_trace", fail)
    result = diagnostics.recorded_preflight(tmp_path, "pc", "manual",
                                           lambda: PreflightReport(PreflightStatus.PASS, "ok"))
    assert result.can_start


def test_environment_summary_only_uses_matching_detection(tmp_path):
    from auto_game_unified.desktop.diagnostics import environment_summary, recorded_preflight
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    report = recorded_preflight(tmp_path, "pc", "manual",
                               lambda: PreflightReport(PreflightStatus.BLOCK, "blocked", error_code="ENV-PC-002"))
    summary = environment_summary(tmp_path, "pc", report.detection_id)
    assert "ENV-PC-002" in summary
    assert report.detection_id in summary
    assert environment_summary(tmp_path, "pc", "older") == ""


def test_next_detection_preserves_interrupted_snapshot(tmp_path):
    from auto_game_unified.core.environment_trace import EnvironmentTrace
    from auto_game_unified.desktop import diagnostics
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    trace = EnvironmentTrace("pc", "manual")
    trace.stage = "capture"
    trace.event("capture_started")
    diagnostics._save_trace(diagnostics._trace_path(tmp_path, "pc"), trace, {"source_commit": "old"})
    report = diagnostics.recorded_preflight(tmp_path, "pc", "manual",
                                           lambda: PreflightReport(PreflightStatus.PASS, "ok"))
    assert report.can_start
    previous, state = diagnostics._read_trace(diagnostics._trace_path(tmp_path, "pc", True))
    assert state == "available"
    assert previous["status"] == "incomplete"
    assert previous["detection_id"] == trace.detection_id
    assert previous["build_identity"]["source_commit"] == "old"


def test_export_explains_invalid_oversize_and_absent_evidence(tmp_path):
    from auto_game_unified.desktop import diagnostics

    invalid = diagnostics._trace_path(tmp_path, "pc")
    invalid.parent.mkdir(parents=True)
    invalid.write_text("{broken", encoding="utf-8")
    oversized = diagnostics._trace_path(tmp_path, "emulator")
    oversized.write_bytes(b"x" * (diagnostics._TRACE_LIMIT + 1))
    archive_path = export_diagnostics(None, root=tmp_path, output_dir=tmp_path / "exports")
    with ZipFile(archive_path) as archive:
        meta = json.loads(archive.read("metadata.json"))
        assert meta["environment_evidence"] == {
            "environment/environment-emulator-latest.json": "oversize",
            "environment/environment-emulator-failure.json": "absent",
            "environment/environment-pc-latest.json": "invalid",
            "environment/environment-pc-failure.json": "absent",
        }
        assert archive.namelist() == ["metadata.json"]


def test_trace_checkpoint_still_updates_after_event_limit(tmp_path):
    from auto_game_unified.core.environment_trace import note, stage
    from auto_game_unified.desktop.diagnostics import recorded_preflight
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    def probe():
        for _ in range(201):
            note("sample")
        stage("capture")
        partial = json.loads((tmp_path / "runtime_logs" / "environment-pc-latest.json").read_text(encoding="utf-8"))
        assert partial["last_stage"] == "capture"
        assert len(partial["events"]) == 200
        assert partial["omitted_events"] == 2
        return PreflightReport(PreflightStatus.PASS, "ok")

    assert recorded_preflight(tmp_path, "pc", "manual", probe).can_start


def test_environment_log_lines_use_exact_detection_and_actual_events(tmp_path):
    from auto_game_unified.core.environment_trace import stage, note
    from auto_game_unified.desktop.diagnostics import environment_log_lines, recorded_preflight
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    def probe():
        stage("pc_initialization")
        note("pc_window_match_count", count=0, candidate_count=1)
        return PreflightReport(PreflightStatus.BLOCK, "blocked", error_code="ENV-PC-002")

    result = recorded_preflight(tmp_path, "pc", "manual", probe)
    lines = environment_log_lines(tmp_path, "pc", result.detection_id)
    assert any('"candidate_count": 1' in line for line in lines)
    assert any("ENV-PC-002" in line for line in lines)
    assert environment_log_lines(tmp_path, "pc", "older") == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows emulator discovery")
@pytest.mark.parametrize(("scenario", "code", "event_name", "expected"), [
    ("query_failed", "ENV-ADB-003", "maa_compat_query_failed", "本次查询模拟器连接信息失败"),
    ("listener_unconfirmed", "ENV-ADB-003", "maa_compat_mumu_listener", "未核实到该模拟器实例的可用本机 ADB 监听地址"),
    ("conflict", "ENV-ADB-008", "maa_compat_endpoint_conflict", "不同模拟器报告了相同的本机 ADB 地址"),
])
def test_environment_trace_events_drive_connection_hint(tmp_path, monkeypatch, scenario, code, event_name, expected):
    import psutil
    from auto_game_unified.core import emulator_adb, maa_compat, maa_discovery
    from auto_game_unified.core.adb_connection import AdbConnection
    from auto_game_unified.desktop.diagnostics import environment_trace_events, recorded_preflight
    from auto_game_unified.desktop.preflight import preflight_failure_hint, run_preflight

    # Only OS / SDK subprocess boundaries are substituted. Real discovery,
    # manager parsing, source error code, persistence and UI hint all execute.
    for key in ("ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS",
                "ANDROID_ADB_SERVER_PORT", "ANDROID_ADB_SERVER_HOST"):
        monkeypatch.delenv(key, raising=False)
    processes = []
    for index in range(2 if scenario == "conflict" else 1):
        folder = tmp_path / f"MuMu-{index}" / "nx_main"
        folder.mkdir(parents=True)
        for name in ("adb.exe", "MuMuManager.exe", "MuMuNxMain.exe"):
            (folder / name).touch()
        exe = folder / "MuMuNxMain.exe"
        processes.append(SimpleNamespace(info={"name": exe.name}, pid=100 + index, exe=lambda p=exe: str(p)))
    monkeypatch.setattr(psutil, "process_iter", lambda *_: processes)
    monkeypatch.setattr(maa_discovery, "_existing_client", lambda _: SimpleNamespace(list=lambda: []))
    monkeypatch.setattr(maa_discovery, "_invoke",
                        lambda *_: subprocess.CompletedProcess([], 0, b"[]", b""))
    monkeypatch.setattr(maa_discovery, "active_server_protocol", lambda *_: None)
    monkeypatch.setattr(maa_compat, "_mumu_owned_ports", lambda *_: set())

    def manager_result(args, timeout):
        assert args[1:] == ["info", "--vmindex", "all"]
        if scenario == "query_failed":
            return subprocess.CompletedProcess(args, 1, b"", b"")
        host = "0.0.0.0" if scenario == "listener_unconfirmed" else "127.0.0.1"
        output = json.dumps({"index": "2", "adb_host_ip": host, "adb_port": 16448})
        return subprocess.CompletedProcess(args, 0, output.encode(), b"")

    monkeypatch.setattr(emulator_adb, "_run_probe", manager_result)
    result = recorded_preflight(tmp_path, "emulator", "manual", lambda: run_preflight(
        platform_name="Windows", adb_connection=AdbConnection()))
    assert result.error_code == code and not result.can_start
    events = environment_trace_events(tmp_path, "emulator", result.detection_id)
    assert any(event["event"] == event_name for event in events)
    hint = preflight_failure_hint(result.message, error_code=result.error_code, events=events)
    assert expected in hint and "占用" not in hint
    assert environment_trace_events(tmp_path, "emulator", "older") == []

    # Incomplete/truncated evidence cannot justify a more specific diagnosis.
    latest = tmp_path / "runtime_logs" / "environment-emulator-latest.json"
    evidence = json.loads(latest.read_text(encoding="utf-8"))
    evidence["omitted_events"] = 1
    latest.write_text(json.dumps(evidence), encoding="utf-8")
    assert environment_trace_events(tmp_path, "emulator", result.detection_id) == []


def test_managed_environment_and_runtime_reports_share_count_and_bytes(tmp_path):
    from auto_game_unified.desktop.report import export_failure_report

    root = tmp_path / "data"
    reports = root / "reports"
    legacy = root / "diagnostics"
    legacy.mkdir(parents=True)
    old = legacy / "epic7-environment-diagnostics-20261201-120000.zip"
    old.write_bytes(b"x" * 99_999)
    env = export_diagnostics(None, root=root, output_dir=reports,
                             total_max_bytes=100_000, keep=2)
    assert not old.exists()
    assert env.exists()
    runtime = export_failure_report(root=root, modes=("story",), backend="pc",
                                    pc_input_mode="background", exit_code=1,
                                    last_output="超时", total_max_bytes=100_000, keep=1)
    assert runtime.exists()
    assert not env.exists()
    assert sum(path.stat().st_size for path in reports.glob("*.zip")) <= 100_000


def test_managed_environment_export_does_not_collect_legacy_png(tmp_path):
    root = tmp_path / "data"
    directory = root / "runtime_diagnostics" / "epic7_story"
    directory.mkdir(parents=True)
    (directory / "current.png").write_bytes(b"old screenshot")
    output = export_diagnostics("story", root=root, output_dir=root / "reports")
    with ZipFile(output) as archive:
        assert not any(name.endswith(".png") for name in archive.namelist())


def test_setup_guidance_does_not_infer_brand_from_retired_process_events(tmp_path):
    from auto_game_unified.core.environment_trace import note
    from auto_game_unified.desktop.diagnostics import recorded_preflight
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    def probe():
        note("emulator_processes", families=families)
        return PreflightReport(PreflightStatus.BLOCK, "未连接", error_code="ENV-ADB-003")

    families = ["mumu_nx", "mumu_legacy"]
    assert not recorded_preflight(tmp_path, "emulator", "manual", probe).brand
    families.append("ldplayer")
    assert not recorded_preflight(tmp_path, "emulator", "manual", probe).brand


def test_recorded_preflight_exposes_only_admitted_telemetry_client(tmp_path):
    from auto_game_unified.core.environment_trace import note
    from auto_game_unified.desktop.diagnostics import recorded_preflight
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    def probe():
        note("pc_window_candidate", identity_admitted=False, client="stove")
        note("pc_window_candidate", identity_admitted=True, client="steam")
        return PreflightReport(PreflightStatus.PASS, "ok")

    result = recorded_preflight(tmp_path, "pc", "manual", probe)
    assert result.pc_client == "steam"


def test_recorded_preflight_does_not_infer_brand_from_retired_vendor_events(tmp_path):
    from auto_game_unified.core.adb_connection import AdbConnection
    from auto_game_unified.core.environment_trace import note
    from auto_game_unified.desktop.diagnostics import recorded_preflight
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    def probe():
        note("adb_vendor_endpoint_evidence", family="ldplayer", matched=[5555])
        note("adb_vendor_endpoint_evidence", family="mumu_nx", matched=[16384])
        return PreflightReport(PreflightStatus.PASS, "ok", adb_connection=AdbConnection(
            str(tmp_path / "adb.exe"), "127.0.0.1:16384", expected_package="com.stove.epic7.google"
        ))

    result = recorded_preflight(tmp_path, "emulator", "manual", probe)
    assert not result.brand
