"""Shared log storage contracts, independent of game and desktop."""

from concurrent.futures import ThreadPoolExecutor
import re

import pytest

from auto_game_unified.core.logging_service import (
    LogLevel, LogWriter, append_log, format_log_line, log_parts,
)


def test_format_preserves_second_resolution():
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} 中文", format_log_line("中文"))


@pytest.mark.parametrize("binary", [False, True])
def test_rotation_retains_whole_records_and_configured_backups(tmp_path, binary):
    path = tmp_path / "中文目录" / "运行.log"
    for message in ("甲", "乙", "丙", "丁"):
        append_log(path, message + "\n", max_bytes=1, backups=2, binary=binary)
    assert path.read_text(encoding="utf-8") == "丁\n"
    assert path.with_suffix(".log.1").read_text(encoding="utf-8") == "丙\n"
    assert path.with_suffix(".log.2").read_text(encoding="utf-8") == "乙\n"
    assert not path.with_suffix(".log.3").exists()


def test_preflight_batch_keeps_start_and_build_identity_together(tmp_path):
    path = tmp_path / "preflight.log"
    append_log(path, "旧\n", max_bytes=1, backups=1, binary=True)
    append_log(path, "开始\n构建身份\n", max_bytes=1, backups=1, binary=True)
    assert path.read_bytes() == "开始\n构建身份\n".encode("utf-8")
    assert path.with_suffix(".log.1").read_bytes() == "旧\n".encode("utf-8")


def test_writer_reports_failure_streak_once_then_recovers(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("file", encoding="utf-8")
    path = blocked / "run.log"
    writer = LogWriter()
    failures = []
    recoveries = []

    def write():
        writer.write(path, "记录\n", max_bytes=1024, backups=1,
                     on_failure=failures.append, on_recovery=lambda: recoveries.append(True))

    write()
    write()
    assert len(failures) == 1
    assert recoveries == []
    blocked.unlink()
    write()
    write()
    assert recoveries == [True]
    assert path.read_text(encoding="utf-8") == "记录\n记录\n"


def test_one_writer_serializes_concurrent_records(tmp_path):
    path = tmp_path / "run.log"
    writer = LogWriter()

    def write(index):
        writer.write(path, f"{index}\n", max_bytes=4096, backups=1,
                     on_failure=lambda error: pytest.fail(str(error)),
                     on_recovery=lambda: pytest.fail("unexpected recovery"))

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(write, range(40)))
    assert sorted(map(int, path.read_text(encoding="utf-8").splitlines())) == list(range(40))


def test_levels_keep_normal_lines_short():
    assert format_log_line("正常")[20:] == "正常"
    assert format_log_line("异常", level=LogLevel.WARNING)[20:] == "[WARNING] 异常"
    assert format_log_line("失败", level=LogLevel.ERROR)[20:] == "[ERROR] 失败"


def test_log_parts_respects_retention_and_missing_files(tmp_path):
    path = tmp_path / "run.log"
    for item in (path, path.with_suffix(".log.2"), path.with_suffix(".log.4")):
        item.write_text("x", encoding="utf-8")
    assert log_parts(path, backups=2) == [path, path.with_suffix(".log.2")]
