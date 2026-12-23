import json
from pathlib import Path
from zipfile import ZipFile

from auto_game_unified.tools.triage_report import main


def _archive(tmp_path: Path, report: dict) -> Path:
    path = tmp_path / "E7-20261123-2315-A3F9.zip"
    prefix = "E7-20261123-2315-A3F9"
    with ZipFile(path, "w") as archive:
        archive.writestr(
            f"{prefix}/report.json",
            json.dumps(report, ensure_ascii=False),
        )
    return path


def test_prints_the_one_page_conclusion(tmp_path, capsys):
    report = {
        "short_code": "A3F9",
        "product_version": "0.1.0",
        "backend": "pc",
        "pc_input_mode": "background",
        "exit_code": 1,
        "failed_route": "story",
        "last_output": "连按 2 次 ESC 没反应",
        "failure": {
            "action": "enter_battle",
            "source": "story_battle_menu",
            "targets": ["battle"],
            "attempt": 3,
            "conclusion": "timeout",
            "evidence_dir": "20261123_120000_123456_failure",
        },
        "top_scores": [
            {
                "atom": "story_home",
                "score": 0.97,
                "threshold": 0.9,
                "observed": True,
            },
            {
                "atom": "story_battle_title",
                "score": 0.62,
                "threshold": 0.9,
                "observed": False,
            },
        ],
        "frames": ["frames/failure.png"],
        "logs": ["logs/epic7_story.log"],
        "frames_compressed": False,
        "note": "",
    }
    code = main([str(_archive(tmp_path, report))])
    output = capsys.readouterr().out

    assert code == 0
    assert "诊断包 A3F9" in output
    assert "退出码 1 · 失败路线 story" in output
    assert "失败动作 enter_battle" in output
    assert "0.970 >= 0.900  observed  story_home" in output
    assert "0.620 <  0.900  miss      story_battle_title" in output
    assert "frames/failure.png" in output
    assert "logs/epic7_story.log" in output


def test_missing_report_is_reported_without_a_traceback(tmp_path, capsys):
    path = tmp_path / "E7-20261123-2315-BBBB.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("E7-20261123-2315-BBBB/README.txt", "x")

    code = main([str(path)])
    output = capsys.readouterr().out

    assert code == 2
    assert "包内没有 report.json" in output


def test_missing_archive_is_reported(tmp_path, capsys):
    code = main([str(tmp_path / "不存在.zip")])
    assert code == 2
    assert "找不到诊断包" in capsys.readouterr().out


def test_old_environment_package_does_not_infer_source(tmp_path, capsys):
    path = tmp_path / "environment.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("metadata.json", '{"product_version":"0.1.4"}')
        archive.writestr("logs/desktop_preflight.log", "ADB 未连接到安卓设备")
    assert main([str(path)]) == 0
    output = capsys.readouterr().out
    assert "证据不足" in output
    assert "ADB 未连接" in output


def test_structured_environment_uses_incident_build_and_deduplicates(tmp_path, capsys):
    path = tmp_path / "environment.zip"
    report = {"schema_version": 1, "detection_id": "abc", "status": "blocked",
              "error_code": "ENV-ADB-005", "build_identity": {"source_commit": "old"},
              "events": [{"event": "adb_device", "state": "unauthorized"}]}
    with ZipFile(path, "w") as archive:
        archive.writestr("metadata.json", '{"product_version":"0.1.4","build_identity":{"source_commit":"new"}}')
        for kind in ("latest", "failure"):
            archive.writestr(f"environment/environment-emulator-{kind}.json", json.dumps(report))
    assert main([str(path)]) == 0
    output = capsys.readouterr().out
    assert "发生时软件版本" in output
    assert "发生时源码 old" not in output
    assert output.count("ENV-ADB-005") == 1
    assert "unauthorized" in output


def test_corrupt_zip_returns_error(tmp_path, capsys):
    path = tmp_path / "bad.zip"
    path.write_bytes(b"not zip")
    assert main([str(path)]) == 2
    assert "读取失败" in capsys.readouterr().out


def test_oversize_environment_metadata_is_rejected(tmp_path, capsys):
    path = tmp_path / "environment.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("metadata.json", "x" * (256 * 1024 + 1))
    assert main([str(path)]) == 2
    assert "条目过大" in capsys.readouterr().out


def test_environment_manifest_explains_missing_evidence(tmp_path, capsys):
    path = tmp_path / "environment.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("metadata.json", json.dumps({
            "environment_evidence": {
                "environment/environment-pc-latest.json": "invalid",
                "environment/environment-emulator-latest.json": "available",
            },
        }))
    assert main([str(path)]) == 0
    output = capsys.readouterr().out
    assert "结构无效" in output
    assert "清单标记存在但包内缺失" in output


def test_environment_timing_summary_does_not_infer_missing_cost(tmp_path, capsys):
    path = tmp_path / "timing.zip"
    report = {
        "schema_version": 1, "detection_id": "timing", "status": "passed",
        "elapsed_ms": 2000, "omitted_events": 1,
        "events": [
            {"event": "adb_command_result", "command": "shell pidof", "duration_ms": 300},
            {"event": "adb_command_exception", "command": "shell pidof", "duration_ms": 500},
            {"event": "vendor_query_result", "executable": "MuMuManager.exe", "duration_ms": 100},
            {"event": "vendor_query_failed", "executable": "ldconsole.exe"},
            {"event": "adb_command_result", "command": "devices", "duration_ms": True},
            {"event": "adb_repair_result", "command": "connect", "duration_ms": 999},
        ],
    }
    with ZipFile(path, "w") as archive:
        archive.writestr("metadata.json", "{}")
        archive.writestr("environment/environment-emulator-latest.json", json.dumps(report))
    assert main([str(path)]) == 0
    output = capsys.readouterr().out
    assert "ADB / shell pidof：2 次，累计 800 ms，最长 500 ms" in output
    assert "厂商查询 / MuMuManager.exe：1 次，累计 100 ms，最长 100 ms" in output
    assert "统计不完整：2 条命令事件缺少有效耗时" in output
    assert "事件记录有截断" in output
    assert "累计 999 ms" not in output


def test_missing_score_and_observation_are_not_reported_as_misses(tmp_path, capsys):
    report = {
        "top_scores": [
            {"atom": "not_recorded", "score": None, "threshold": 0.9},
            {"atom": "no_score", "score": None, "threshold": 0.9, "observed": False},
        ],
    }
    assert main([str(_archive(tmp_path, report))]) == 0
    output = capsys.readouterr().out
    rows = [line for line in output.splitlines() if "not_recorded" in line or "no_score" in line]
    assert len(rows) == 2
    assert all("??" in row and "<" not in row for row in rows)
    assert "unknown" in rows[0]
    assert "unknown" in rows[1]


def test_triage_lists_secondary_failures_and_capacity_omissions(tmp_path, capsys):
    report = {
        "failed_route": "story",
        "additional_incidents": [{"route": "arena", "error": "超时", "status": "captured",
                                  "path": "incidents/02/incident.json"}],
        "omitted_entries": [{"path": "operations/0001.png", "reason": "archive_capacity"}],
        "operations": [{"operation": 1, "action": "entry", "frame_relation": "decision_frame",
                        "image": None, "image_status": "omitted_capacity"}],
    }
    assert main([str(_archive(tmp_path, report))]) == 0
    output = capsys.readouterr().out
    assert "其他故障 arena" in output
    assert "incidents/02/incident.json" in output
    assert "容量省略 operations/0001.png" in output
    assert "decision_frame · 无图" in output


def test_latest_run_is_not_a_failed_route(tmp_path, capsys):
    report = {"report_kind": "latest_run", "observed_route": "story", "exit_code": 130}
    assert main([str(_archive(tmp_path, report))]) == 0
    output = capsys.readouterr().out
    assert "退出码 130 · 最近运行路线 story" in output
    assert "失败路线" not in output


def test_triage_checks_image_references_without_extracting(tmp_path, capsys):
    report = {"operations": [{"operation": 1, "image": "operations/0001.png"}],
              "frames": ["frames/failure.png"],
              "session_omitted_entries": [{"path": "operations/0002.png"}]}
    assert main([str(_archive(tmp_path, report))]) == 0
    output = capsys.readouterr().out
    assert "证据完整性：存在未找到的引用" in output
    assert "缺失 E7-20261123-2315-A3F9/operations/0001.png" in output
    assert "临时容量省略 operations/0002.png" in output


def test_triage_prints_actual_runtime_match_and_not_only_failure_probe(tmp_path, capsys):
    event = {"frame": 7, "name": "battle_title", "method": "raw",
             "score": 0.71, "threshold": 0.82, "result": "absent",
             "details": {"template": "battle/title.png", "rejection": "below_threshold"}}
    report = {"recognition_trace": [event], "operations": [{
        "operation": 4, "action": "battle entry", "frame_relation": "decision_frame",
        "same_frame_measurements": [event],
    }]}
    assert main([str(_archive(tmp_path, report))]) == 0
    output = capsys.readouterr().out
    assert "运行时实际识别" in output
    assert "分数=0.710 阈值=0.820" in output
    assert "模板=battle/title.png" in output
    assert "同帧测量 1 条（不等同决策依据）" in output


def test_explicit_unknown_overrides_score_relation_and_legacy_boolean(tmp_path, capsys):
    report = {"top_scores": [
        {"atom": "ambiguous", "score": 0.97, "threshold": 0.9,
         "truth": "UNKNOWN", "observed": False},
        {"atom": "measured_absent", "score": 0.2, "threshold": 0.9,
         "truth": "ABSENT", "observed": False},
    ]}
    assert main([str(_archive(tmp_path, report))]) == 0
    rows = capsys.readouterr().out.splitlines()
    assert "unknown" in next(row for row in rows if "ambiguous" in row)
    assert "miss" in next(row for row in rows if "measured_absent" in row)


def test_wgc_start_report_retains_recorded_stage_status_and_attempt(tmp_path, capsys):
    path = tmp_path / "environment.zip"
    event = {"event": "pc_wgc_start", "phase": "native_start", "attempt": 1,
             "result": "failed", "native_status": "0xC000000D", "retry_planned": False}
    report = {"schema_version": 1, "detection_id": "sample", "status": "blocked",
              "error_code": "ENV-CAP-005", "events": [event]}
    with ZipFile(path, "w") as archive:
        archive.writestr("metadata.json", "{}")
        archive.writestr("environment/environment-pc-failure.json", json.dumps(report))
    assert main([str(path)]) == 0
    output = capsys.readouterr().out
    assert all(value in output for value in ("native_start", "0xC000000D", '"attempt": 1', '"retry_planned": false'))
