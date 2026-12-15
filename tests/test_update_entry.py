from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest

from auto_game_unified.desktop.update_install import UpdateError
from auto_game_unified.packaging import update_entry as entry


def test_update_helper_refuses_source_run(monkeypatch):
    monkeypatch.setattr(entry.sys, "frozen", False, raising=False)
    assert entry.main() != 0


def test_probe_uses_separate_data_directory_and_requires_exact_version(monkeypatch, tmp_path):
    def run(argv, **kwargs):
        assert argv[-1] == "--self-check"
        assert kwargs["env"]["EPIC7_DISABLE_UPDATE_CHECK"] == "1"
        report = tmp_path / "probe-data" / "runtime_logs" / "self_check.txt"
        assert kwargs["env"]["EPIC7_DATA_DIR"] == str(report.parent.parent)
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text("亚卡助手 0.1.7 自检\n结果：通过\n", encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(entry.subprocess, "run", run)
    entry.probe(tmp_path, tmp_path, "0.1.7")
    with pytest.raises(UpdateError, match="版本号"):
        entry.probe(tmp_path, tmp_path, "0.1.8")


def test_start_acknowledgment_rejects_premature_exit(monkeypatch, tmp_path):
    monkeypatch.setattr(entry, "launch", lambda *args: SimpleNamespace(poll=lambda: 1))
    with pytest.raises(UpdateError, match="提前退出"):
        entry.start_and_confirm(tmp_path, tmp_path)
