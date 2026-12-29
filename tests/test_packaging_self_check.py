"""打包自检报告必须写入数据目录；写入失败须报错退出。"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
ENTRY = REPO / "packaging" / "entry.py"


def _load_entry():
    """进程内加载 ``packaging/entry.py``。"""
    spec = importlib.util.spec_from_file_location("packaging_entry_under_test", ENTRY)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def run_self_check(data_dir: Path) -> subprocess.CompletedProcess[str]:
    # 显式统一子进程输出与父进程解码为 UTF-8，避免系统代码页影响断言。
    env = dict(
        os.environ,
        EPIC7_DATA_DIR=str(data_dir),
        PYTHONIOENCODING="utf-8",
    )
    return subprocess.run(
        [sys.executable, str(ENTRY), "--self-check"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )


def test_report_lands_in_the_requested_data_directory(tmp_path: Path):
    result = run_self_check(tmp_path)

    report = tmp_path / "runtime_logs" / "self_check.txt"
    assert result.returncode == 0, result.stdout + result.stderr
    assert report.is_file(), f"自检没有留下报告：{report}\n{result.stdout}"
    text = report.read_text(encoding="utf-8")
    assert "[通过] Qt 运行库" in text
    assert "[通过] MaaFramework" in text
    assert "结果：通过" in text


def test_self_check_really_exercises_image_io_under_a_chinese_data_directory(
    tmp_path: Path,
):
    """自检必须真的跑一遍生产图片读写，而不是只写一个文本文件。

    中文用户名下 ``%LOCALAPPDATA%`` 本身就是中文路径，Windows 版 OpenCV 在那里
    读写图片只返回 None/False、不抛错；这条只能在中文目录上验，英文临时目录
    证明不了。
    """
    data_dir = tmp_path / "中文 用户 数据"

    result = run_self_check(data_dir)

    report = data_dir / "runtime_logs" / "self_check.txt"
    assert result.returncode == 0, result.stdout + result.stderr
    text = report.read_text(encoding="utf-8")
    assert "[通过] 诊断图片读写" in text
    assert "像素一致" in text
    # 探针目录必须清干净，不能留在用户的运行产物目录里。
    assert not (data_dir / "runtime_logs" / ".self_check_probe").exists()


def test_unwritable_report_path_returns_non_zero_with_reason(tmp_path: Path):
    # 让 ``runtime_logs`` 本身可写、只有报告那个文件名被目录占住 —— 这样
    # 「目录可写」这一项仍然通过，单独验证「报告写不进去必须失败」。
    logs = tmp_path / "runtime_logs"
    logs.mkdir()
    (logs / "self_check.txt").mkdir()

    result = run_self_check(tmp_path)

    assert result.returncode != 0
    assert "自检报告写入" in result.stdout
    assert "结果：通过" not in result.stdout
