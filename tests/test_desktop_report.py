import json
import os
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np

from auto_game_unified.core.account import ACCOUNT_ENV
from auto_game_unified.core.image_io import imwrite
from auto_game_unified.desktop.report import export_failure_report


def _write_png(path: Path, *, size: int = 64, noisy: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if noisy:
        image = np.random.randint(0, 255, (size, size, 3), dtype=np.uint8)
    else:
        image = np.zeros((size, size, 3), dtype=np.uint8)
        image[:] = (10, 20, 30)
    assert imwrite(path, image)


def _evidence(path: Path, *, template_root: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "mode": "story",
        "action": "enter_battle",
        "source": "story_battle_menu",
        "targets": ["battle"],
        "attempt": 3,
        "conclusion": "timeout",
        "evidence": {
            "profile": {"template_root": template_root},
            "atoms": {
                "story_battle_title": {
                    "score": 0.62,
                    "threshold": 0.9,
                    "observed": False,
                    "region": [1, 2, 3, 4],
                },
                "story_home": {
                    "score": 0.97,
                    "threshold": 0.9,
                    "observed": True,
                    "region": [5, 6, 7, 8],
                },
                "未命中的锚点": {"score": None, "threshold": 0.9},
            },
            "pages": {"story_battle_menu": {"state": "miss"}},
        },
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _root(tmp_path: Path) -> tuple[Path, Path]:
    root = tmp_path / "repo"
    home = tmp_path / "User Name"
    logs = root / "runtime_logs"
    logs.mkdir(parents=True)
    (logs / "epic7_story.log").write_text(
        f"诊断={home / 'secret.png'} 账号=康康626\n", encoding="utf-8"
    )
    (logs / "desktop_worker.log").write_text(
        f"事件=结束 退出码=1 最后输出=超时 目录={home}\n", encoding="utf-8"
    )
    (logs / "desktop_preflight.log").write_text(
        f"运行环境复检通过 目录={home}\n", encoding="utf-8"
    )
    (logs / "epic7_arena.log").write_text("另一条路线\n", encoding="utf-8")

    frame = root / "runtime_diagnostics" / "epic7_story" / (
        "20261123_120000_123456_failure.png"
    )
    _write_png(frame)
    _evidence(
        frame.with_suffix("") / "evidence.json",
        template_root=str(home / "repo" / "templates" / "pc"),
    )
    _write_png(frame.with_suffix("") / "source.png")
    _write_png(frame.with_suffix("") / "screen.png", noisy=True)
    return root, home


def _read(path: Path, name: str) -> bytes:
    with ZipFile(path) as archive:
        prefix = archive.namelist()[0].split("/")[0]
        return archive.read(f"{prefix}/{name}")


def _names(path: Path) -> list[str]:
    with ZipFile(path) as archive:
        return archive.namelist()


def test_report_contains_the_five_sections_and_redacts(tmp_path, monkeypatch):
    root, home = _root(tmp_path)
    monkeypatch.setenv(ACCOUNT_ENV, "康康626")

    output = export_failure_report(
        root=root,
        modes=("story", "arena"),
        cycles={"story": 1, "arena": 1},
        backend="pc",
        pc_input_mode="background",
        exit_code=1,
        last_output=f"超时 {home}",
        recent_output=("第一行", "账号=康康626"),
        user_home=home,
    )

    names = _names(output)
    suffix = "/".join(names[0].split("/")[:-1])
    for expected in (
        "README.txt",
        "report.json",
        "investigate.md",
        "logs/epic7_story.log",
        "logs/desktop_worker.log",
        "logs/desktop_preflight.log",
        "config/run.json",
        "config/environment.txt",
    ):
        assert f"{suffix}/{expected}" in names
    prompt = _read(output, "investigate.md").decode("utf-8")
    assert "唯一一份自包含中文 HTML 完整分析报告" in prompt
    assert "不另交 PDF、Word、Markdown 或图片文件" in prompt
    assert "全部原始日志完整保留，展示允许折叠，分析不得跳过" in prompt
    assert "首张图前、最后一张图后、两张图之间" in prompt
    assert "重复轮询及未能解析时间的记录" in prompt
    assert "展开全部日志／折叠技术日志" in prompt
    assert "每条原文、来源" in prompt
    assert "不能用摘要替代" in prompt
    assert "逐张放大核对" in prompt
    assert prompt.count("| 时间 | 日志原文 | 业务逻辑 | 识别证据 |") == 2
    assert "实际整屏截图" in prompt and "原始模板" in prompt
    assert "现场局部截图对照" in prompt and "实际搜索区域" in prompt
    assert "故障实际运行版本" in prompt and "不另交 PDF" in prompt
    assert "根因未确认" in prompt and "合成" in prompt
    assert "最后成功抓图不一定是报错瞬间" in prompt
    assert "不能生成完整报告时注明未完成" in prompt
    assert not any(name.endswith("/timeline.md") for name in names)
    assert not any("epic7_arena.log" in name for name in names)
    assert any(name.endswith("failure.png") for name in names)
    assert any(name.endswith("evidence.json") for name in names)
    evidence_screen = next(name for name in names if name.endswith("/screen.png"))
    assert _read(output, evidence_screen.split("/", 1)[1]) == (
        root / "runtime_diagnostics" / "epic7_story"
        / "20261123_120000_123456_failure" / "screen.png"
    ).read_bytes()

    report = json.loads(_read(output, "report.json"))
    assert report["failed_route"] == "story"
    assert report["exit_code"] == 1
    assert report["failure"]["conclusion"] == "timeout"
    assert report["failure"]["evidence_dir"].endswith("_failure")
    assert report["top_scores"][0]["atom"] == "story_home"
    assert report["top_scores"][0]["score"] == 0.97
    assert len(report["top_scores"]) == 2

    log_text = _read(output, "logs/epic7_story.log").decode("utf-8")
    assert "%USERPROFILE%" in log_text
    assert "康康626" not in log_text
    assert "账号A" in log_text
    assert str(home) not in log_text
    assert "运行环境复检通过 目录=%USERPROFILE%" in _read(
        output, "logs/desktop_preflight.log"
    ).decode("utf-8")

    readme = _read(output, "README.txt").decode("utf-8")
    assert "账号A" in readme
    assert "%USERPROFILE%" in readme


def test_report_falls_back_to_the_route_evidence_beside_the_worker_snapshot(
    tmp_path,
):
    """外层进程只复制了帧，没复制证据目录；证据要从路线目录里找回。"""

    root, home = _root(tmp_path)
    worker_dir = root / "runtime_diagnostics" / "desktop_worker"
    worker_dir.mkdir(parents=True)
    snapshot = worker_dir / "20261123_120001_story_exit_1.png"
    _write_png(snapshot)

    output = export_failure_report(
        root=root,
        modes=("story",),
        backend="emulator",
        pc_input_mode="background",
        exit_code=1,
        last_output="超时",
        user_home=home,
    )

    report = json.loads(_read(output, "report.json"))
    assert report["failed_route"] == "story"
    assert report["failure"]["conclusion"] == "timeout"
    assert any(name.endswith("evidence.json") for name in _names(output))


def test_report_keeps_at_most_five_frames(tmp_path):
    root, home = _root(tmp_path)
    directory = root / "runtime_diagnostics" / "epic7_story"
    for index in range(6):
        _write_png(directory / f"20261123_12000{index}_000000_step_{index}.png")

    output = export_failure_report(
        root=root,
        modes=("story",),
        backend="emulator",
        pc_input_mode="background",
        exit_code=1,
        last_output="超时",
        user_home=home,
    )

    frames = [
        name
        for name in _names(output)
        if name.endswith(".png") and name.split("/")[-2] == "frames"
    ]
    assert len(frames) == 5


def test_first_failure_window_survives_retries_recovery_and_later_route(tmp_path, monkeypatch):
    from auto_game_unified.core.runtime import Runtime

    root, home = _root(tmp_path)
    incident = tmp_path / "first_failure.zip"
    monkeypatch.setenv("EPIC7_FAILURE_WINDOW", str(incident))
    pixels = np.zeros((1080, 1920, 3), dtype=np.uint8)
    log_path = root / "runtime_logs" / "epic7_story.log"
    runtime = Runtime(lambda: pixels, lambda _: None, log_path=log_path,
                      diagnostic_dir=root / "runtime_diagnostics" / "epic7_story")
    for value in range(8):
        pixels.fill(value)
        runtime.capture()
    runtime.failure_history.freeze("点击后未转场")
    for value in range(20, 30):
        pixels.fill(value)
        runtime.capture()
    monkeypatch.setenv(ACCOUNT_ENV, "康康626")  # worker learned the account after launch
    runtime.record_failure(RuntimeError("首次超时"))
    monkeypatch.delenv(ACCOUNT_ENV)
    log_path.write_text("后续运行已覆盖日志", encoding="utf-8")
    other = Runtime(lambda: pixels, lambda _: None,
                    diagnostic_dir=root / "runtime_diagnostics" / "epic7_arena")
    other.capture()
    other.click((1, 2), "arena-entry")
    other.record_failure(RuntimeError("另一条路线"))
    # The daily outcome callback must not replace the actual Runtime evidence.
    from auto_game_unified.core.failure_history import FailureHistory
    FailureHistory().save(root / "runtime_diagnostics" / "epic7_arena", "重复汇总")
    output = export_failure_report(
        root=root, modes=("story", "arena"), backend="pc", pc_input_mode="background",
        exit_code=1, last_output="已回大厅", user_home=home, incident_path=incident,
        max_bytes=1,
    )
    report = json.loads(_read(output, "report.json"))
    assert report["failed_route"] == "story"
    assert report["first_error"] == "RuntimeError: 首次超时"
    assert report["window_reason"] == "点击后未转场"
    assert report["failure"] == {}  # unrelated evidence from an older run
    assert "logs/epic7_story.log" in report["logs"]
    assert "诊断=" in _read(output, "logs/epic7_story.log").decode()
    assert "康康626" not in _read(output, "logs/epic7_story.log").decode()
    values = [cv2.imdecode(np.frombuffer(_read(output, name), np.uint8), 1)[0, 0, 0]
              for name in report["frames"]]
    assert values == [3, 4, 5, 6, 7, 29]
    assert len(report["additional_incidents"]) == 1
    secondary = report["additional_incidents"][0]
    assert secondary["route"] == "arena"
    assert secondary["error"] == "RuntimeError: 另一条路线"
    metadata = json.loads(_read(output, secondary["path"]))
    assert metadata["operations"][0]["action"] == "arena-entry"
    folder = secondary["path"].rsplit("/", 1)[0]
    assert _read(output, f"{folder}/{metadata['operations'][0]['image']}")
    assert "worker_account" not in metadata


def test_incident_preserves_exact_evidence_screen_when_frozen(tmp_path, monkeypatch):
    from auto_game_unified.core.runtime import Runtime

    root, home = _root(tmp_path)
    incident = tmp_path / "first_failure.zip"
    monkeypatch.setenv("EPIC7_FAILURE_WINDOW", str(incident))
    pixels = np.zeros((1080, 1920, 3), dtype=np.uint8)
    runtime = Runtime(lambda: pixels, lambda _: None,
                      diagnostic_dir=root / "runtime_diagnostics" / "epic7_story")
    runtime.capture()
    runtime.failure_history.freeze("点击后未转场")
    pixels.fill(50)
    screen = runtime.capture()
    frame = runtime.save_diagnostic("timeout", screen)
    evidence_dir = frame.with_suffix("")
    _evidence(evidence_dir / "evidence.json", template_root=str(home))
    _write_png(evidence_dir / "screen.png", noisy=True)
    runtime.record_failure(RuntimeError("超时"))

    output = export_failure_report(
        root=root, modes=("story",), backend="pc", pc_input_mode="background",
        exit_code=1, last_output="超时", user_home=home, incident_path=incident,
        max_bytes=1,
    )
    report = json.loads(_read(output, "report.json"))
    assert report["failure"]["evidence_dir"] == evidence_dir.name
    assert _read(output, f"frames/{evidence_dir.name}/screen.png") == (
        evidence_dir / "screen.png"
    ).read_bytes()


def test_missing_current_incident_does_not_import_previous_run(tmp_path):
    root, home = _root(tmp_path)
    output = export_failure_report(
        root=root, modes=("story",), backend="pc", pc_input_mode="background",
        exit_code=1, last_output="启动失败", user_home=home,
        incident_path=tmp_path / "missing.zip",
    )
    report = json.loads(_read(output, "report.json"))
    assert report["frames"] == []
    assert report["failure"] == {}


def test_new_fault_after_successful_retry_uses_last_five_captures(tmp_path):
    from auto_game_unified.core.failure_history import freeze_before_retry, retry_recovered
    from auto_game_unified.core.runtime import Runtime

    frames = iter(np.full((1080, 1920, 3), n, np.uint8) for n in range(12))
    runtime = Runtime(lambda: next(frames), lambda _: None, diagnostic_dir=tmp_path)
    for _ in range(5):
        runtime.capture()
    freeze_before_retry(runtime, "导航重试")
    for _ in range(7):
        runtime.capture()
    retry_recovered(runtime, "导航重试")
    try:
        runtime.capture()
    except StopIteration as error:
        runtime.record_failure(error)
    with ZipFile(tmp_path / "last_failure.zip") as window:
        values = [cv2.imdecode(np.frombuffer(window.read(name), np.uint8), 1)[0, 0, 0]
                  for name in sorted(window.namelist()) if name.startswith("frames/")]
    assert values == [7, 8, 9, 10, 11]


def test_report_compresses_frames_when_over_the_limit(tmp_path):
    root, home = _root(tmp_path)
    frame = root / "runtime_diagnostics" / "epic7_story" / (
        "20261123_120000_123456_failure.png"
    )
    _write_png(frame, size=420, noisy=True)

    output = export_failure_report(
        root=root,
        modes=("story",),
        backend="emulator",
        pc_input_mode="background",
        exit_code=1,
        last_output="超时",
        max_bytes=200_000,
        user_home=home,
    )

    report = json.loads(_read(output, "report.json"))
    assert report["frames_compressed"] is True
    assert all(name.endswith(".jpg") for name in report["frames"])


def test_report_default_keeps_ten_newest_managed_archives(tmp_path):
    from time import time

    root, home = _root(tmp_path)
    reports = root / "reports"
    reports.mkdir()
    old_paths = []
    for index in range(11):
        name = f"E7-old-{index:02d}.zip" if index % 2 == 0 else f"epic7-env-diagnostics-{index:02d}.zip"
        old = reports / name
        old.write_bytes(b"old")
        timestamp = time() - 100 + index
        os.utime(old, (timestamp, timestamp))
        old_paths.append(old)

    output = export_failure_report(
        root=root,
        modes=("story",),
        backend="emulator",
        pc_input_mode="background",
        exit_code=1,
        last_output="超时",
        user_home=home,
    )

    assert set(reports.glob("*.zip")) == {output, *old_paths[2:]}


def test_failure_stack_export_records_locations_without_locals(tmp_path, monkeypatch):
    from auto_game_unified.core.runtime import Runtime

    root, home = _root(tmp_path)
    incident = tmp_path / "failure.zip"
    monkeypatch.setenv("EPIC7_FAILURE_WINDOW", str(incident))
    runtime = Runtime(lambda: np.zeros((1080, 1920, 3), dtype=np.uint8), lambda _: None,
                      diagnostic_dir=root / "runtime_diagnostics" / "epic7_story")

    def failing_call():
        raise RuntimeError("test failure")

    try:
        failing_call()
    except RuntimeError as error:
        runtime.record_failure(error)
    output = export_failure_report(root=root, modes=("story",), backend="pc",
                                   pc_input_mode="background", exit_code=1,
                                   last_output="failed", user_home=home, incident_path=incident)
    report = json.loads(_read(output, "report.json"))
    stack = report["exception_stack"]
    assert stack[-1]["function"] == "failing_call"
    assert stack[-1]["file"] == "test_desktop_report.py"
    assert stack[-1]["line"] > 0
    assert all(set(frame) == {"module", "file", "function", "line"} for frame in stack)
    assert str(tmp_path) not in json.dumps(stack)


def test_operation_window_keeps_five_inputs_and_lossless_evidence(tmp_path, monkeypatch):
    from auto_game_unified.core.failure_history import operation_basis
    from auto_game_unified.core.matcher import Match
    from auto_game_unified.core.recognition_trace import recognition_scope, record_match
    from auto_game_unified.core.runtime import Runtime

    root, home = _root(tmp_path)
    incident = tmp_path / "first_failure.zip"
    monkeypatch.setenv("EPIC7_FAILURE_WINDOW", str(incident))
    pixels = np.zeros((1080, 1920, 3), dtype=np.uint8)
    calls = []
    runtime = Runtime(lambda: pixels.copy(), calls.append,
                      diagnostic_dir=root / "runtime_diagnostics" / "epic7_story")
    with recognition_scope():
        for index in range(12):
            pixels.fill(index)
            screen = runtime.capture()
            record_match("entry", "raw", .8, None, Match((2, 3), .9), frame=screen)
            with operation_basis(runtime, screen):
                runtime.click((2, 3), f"action-{index}")
            for _ in range(8):
                runtime.capture()
        pixels.fill(99)
        runtime.capture()
        runtime.record_failure(RuntimeError("超时"))
    output = export_failure_report(
        root=root, modes=("story",), backend="pc", pc_input_mode="background",
        exit_code=1, last_output="超时", user_home=home, incident_path=incident,
        max_bytes=1,
    )
    report = json.loads(_read(output, "report.json"))
    operations = report["operations"]
    assert len(calls) == 12
    assert [item["operation"] for item in operations] == list(range(8, 13))
    assert all(item["frame_relation"] == "decision_frame" for item in operations)
    assert all(item["status"] == "dispatch_attempt" for item in operations)
    assert all(item["same_frame_measurements"][0]["frame"] == item["frame"] for item in operations)
    values = [cv2.imdecode(np.frombuffer(_read(output, item["image"]), np.uint8), 1)[0, 0, 0]
              for item in operations]
    assert values == list(range(7, 12))
    assert report["frames_compressed"] is False
    assert len(report["frames"]) == 1
    assert cv2.imdecode(np.frombuffer(_read(output, report["frames"][0]), np.uint8), 1)[0, 0, 0] == 99


def test_operation_window_marks_fallback_and_deduplicates(tmp_path):
    from auto_game_unified.core.runtime import Runtime

    pixels = np.zeros((1080, 1920, 3), dtype=np.uint8)
    runtime = Runtime(lambda: pixels, lambda _: None, diagnostic_dir=tmp_path)
    runtime.capture()
    runtime.click((1, 2), "first")
    runtime.click((1, 2), "retry")
    runtime.dry_run = True
    runtime.click((1, 2), "dry")
    runtime.record_failure(RuntimeError("超时"))
    with ZipFile(tmp_path / "last_failure.zip") as window:
        operations = json.loads(window.read("incident.json"))["operations"]
        assert len(operations) == 2
        assert all(item["frame_relation"] == "last_capture_only" for item in operations)
        assert operations[0]["image"] == operations[1]["image"]
        assert len([name for name in window.namelist() if name.startswith("operations/")]) == 1


def test_report_capacity_uses_actual_zip_bytes_and_marks_omissions(tmp_path):
    root, home = _root(tmp_path)
    frame = root / "runtime_diagnostics" / "epic7_story" / "20261123_120000_123456_failure.png"
    _write_png(frame, size=420, noisy=True)
    output = export_failure_report(
        root=root, modes=("story",), backend="pc", pc_input_mode="background",
        exit_code=1, last_output="超时", user_home=home, max_bytes=10**9,
        archive_max_bytes=100_000,
    )
    report = json.loads(_read(output, "report.json"))
    assert output.stat().st_size <= 100_000
    assert report["omitted_entries"]
    assert report["frames"] == []
    assert any(item["reason"] == "archive_capacity" for item in report["omitted_entries"])
    assert any(name.endswith("/screen.png") for name in _names(output))


def test_report_prunes_by_age_and_total_bytes_before_publish(tmp_path):
    from time import time

    root, home = _root(tmp_path)
    reports = root / "reports"
    reports.mkdir()
    expired = reports / "E7-expired.zip"
    expired.write_bytes(b"x")
    stamp = time() - 31 * 86400
    os.utime(expired, (stamp, stamp))
    large = reports / "E7-large.zip"
    large.write_bytes(b"x" * 99_999)
    output = export_failure_report(
        root=root, modes=("story",), backend="pc", pc_input_mode="background",
        exit_code=1, last_output="超时", user_home=home, total_max_bytes=100_000,
    )
    assert not expired.exists()
    assert not large.exists()
    assert output.exists()
    assert sum(path.stat().st_size for path in reports.glob("E7-*.zip")) <= 100_000
    assert not list(reports.glob("*.report.tmp"))


def test_manual_stop_snapshot_contains_recent_input_without_new_capture(tmp_path, monkeypatch):
    from auto_game_unified.core.runtime import ManualStop, Runtime
    import pytest

    incident = tmp_path / "first_failure.zip"
    monkeypatch.setenv("EPIC7_FAILURE_WINDOW", str(incident))
    stop = [False]
    frames = iter([np.zeros((1080, 1920, 3), dtype=np.uint8)])
    clicks = []
    runtime = Runtime(lambda: next(frames), clicks.append,
                      diagnostic_dir=tmp_path / "epic7_story",
                      stop_requested=lambda: stop[0])
    runtime.capture()
    runtime.click((1, 2), "entry")
    stop[0] = True
    with pytest.raises(ManualStop):
        runtime.click((2, 3), "blocked")
    assert clicks == [(1, 2)]
    assert not incident.exists()
    with ZipFile(tmp_path / "latest_run.zip") as archive:
        metadata = json.loads(archive.read("incident.json"))
        assert metadata["snapshot_kind"] == "stopped"
        assert metadata["error"] == ""
        assert len(metadata["operations"]) == 1
        assert archive.read(metadata["operations"][0]["image"])


def test_automatic_report_redacts_notification_credentials(tmp_path):
    root, home = _root(tmp_path)
    (root / "runtime_logs" / "desktop_worker.log").write_text(
        "Authorization: QQBot TOKEN123\n"
        "请求 https://api.sgroup.qq.com/v2/users/OPENID-XYZ/messages\n",
        encoding="utf-8",
    )
    output = export_failure_report(
        root=root, modes=("story",), backend="pc", pc_input_mode="background",
        exit_code=1, last_output="Authorization: QQBot TOKEN123", user_home=home,
    )
    log = _read(output, "logs/desktop_worker.log").decode()
    report = json.loads(_read(output, "report.json"))
    assert "TOKEN123" not in log
    assert "OPENID-XYZ" not in log
    assert "TOKEN123" not in report["last_output"]


def test_session_spool_budget_counts_actual_zip_bytes(tmp_path, monkeypatch):
    from auto_game_unified.core import failure_history
    from auto_game_unified.core.runtime import Runtime

    first = tmp_path / "first_failure.zip"
    monkeypatch.setenv("EPIC7_FAILURE_WINDOW", str(first))
    monkeypatch.setattr(failure_history, "SESSION_ARCHIVE_BYTES", 45_000)
    rng = np.random.default_rng(21)

    def noisy_original_frame():
        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        frame[:100, :100] = rng.integers(0, 256, (100, 100, 3), dtype=np.uint8)
        return frame

    runtime = Runtime(noisy_original_frame,
                      lambda _: None, diagnostic_dir=tmp_path / "epic7_story")
    for _ in range(4):
        runtime.capture()
        runtime.click((1, 2), "entry")
    runtime.capture()
    runtime.record_failure(RuntimeError("first"))
    assert first.exists()
    other = Runtime(noisy_original_frame,
                    lambda _: None, diagnostic_dir=tmp_path / "epic7_arena")
    other.capture()
    other.record_failure(RuntimeError("second"))
    assert len(list(tmp_path.glob("first_failure.route-*.zip"))) == 1
    assert sum(path.stat().st_size for path in tmp_path.glob("*.zip")) <= 45_000
    with ZipFile(first) as archive:
        incident = json.loads(archive.read("incident.json"))
        assert incident["omitted_entries"]
        assert all(item["image"] is None or item["image"] in archive.namelist()
                   for item in incident["operations"])
        assert any(name.startswith("frames/") for name in archive.namelist())


def test_desktop_runtime_buffers_diagnostics_and_evidence_in_zip_only(tmp_path, monkeypatch):
    from auto_game_unified.core.failure_history import FAILURE_WINDOW_ENV
    from auto_game_unified.core.runtime import Runtime
    from auto_game_unified.core.evidence_diagnostics import evidence_entries

    first = tmp_path / "session" / "first_failure.zip"
    first.parent.mkdir()
    monkeypatch.setenv(FAILURE_WINDOW_ENV, str(first))
    root = tmp_path / "runtime_diagnostics" / "epic7_story"
    screen = np.full((1080, 1920, 3), 44, dtype=np.uint8)
    runtime = Runtime(lambda: screen, lambda _: None, diagnostic_dir=root)
    runtime.capture()
    path = runtime.save_diagnostic("failure", screen)
    assert not path.exists()
    runtime.failure_history.retain_evidence(path, evidence_entries(
        screen, mode="story", action="entry", source="home", targets=["battle"],
        attempt=1, evidence={}, conclusion="timeout",
    ))
    checkpoint = runtime.save_current_frame(screen)
    assert checkpoint.name == "current_checkpoint.zip"
    runtime.record_failure(RuntimeError("超时"))
    assert not list(root.rglob("*.png"))
    with ZipFile(first) as archive:
        assert "evidence/screen.png" in archive.namelist()
        assert "evidence/evidence.json" in archive.namelist()
        assert any(name.startswith("samples/") for name in archive.namelist())
    with ZipFile(checkpoint) as archive:
        assert "frames/checkpoint.png" in archive.namelist()


def test_runtime_report_contains_structured_environment_evidence(tmp_path):
    from auto_game_unified.core.environment_trace import note
    from auto_game_unified.desktop.diagnostics import recorded_preflight
    from auto_game_unified.desktop.preflight import PreflightReport, PreflightStatus

    root, home = _root(tmp_path)
    def probe():
        note("pc_window_match_count", count=1, candidate_count=1)
        return PreflightReport(PreflightStatus.PASS, "ok")
    result = recorded_preflight(root, "pc", "start_recheck", probe)
    output = export_failure_report(root=root, modes=("story",), backend="pc",
                                   pc_input_mode="background", exit_code=1,
                                   last_output="超时", user_home=home)
    report = json.loads(_read(output, "report.json"))
    name = "environment/environment-pc-latest.json"
    assert report["environment_evidence"][name] == "available"
    trace = json.loads(_read(output, name))
    assert trace["detection_id"] == result.detection_id
    assert trace["events"][0]["count"] == 1
    assert "source_commit" not in trace["build_identity"]
