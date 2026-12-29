"""非 ASCII 路径下的生产图片/文本读写：路径矩阵、像素校验与故障注入。

## 为什么单独一组

2026-12-06 的线上问题不是「某处路径拼错」，而是 Windows 版 OpenCV 的
``imread``/``imwrite`` **按 ANSI 窄字符路径打开文件**：路径里只要有中文，
``imread`` 返回 ``None``、``imwrite`` 返回 ``False``，两者都**不抛错**。
调用方本来就在 None/False 上做错误处理，于是现象变成「诊断截图保存失败」，
把真正的失败原因盖掉。

## 这组用例证明什么

1. 同一份像素，在英文 / 中文安装目录 / 中文数据目录 / 中文临时目录 / 带空格 /
   其他 Unicode（日文、韩文、emoji）下写进去再读回来**逐元素相同** ——
   只判断「文件存在」会被空文件蒙过去。
2. 写盘与读盘**不再经过** ``cv2.imread``/``cv2.imwrite``：把这两个接口换成
   一调用就失败的替身，生产链路仍然要成功。
3. 原来的失败语义没有变：读不到仍返回 ``None``、写不进去仍返回 ``False``，
   调用方的错误分支与文案不用改。
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np
import pytest

from auto_game_unified.core import image_io
from auto_game_unified.core.evidence_diagnostics import write_evidence_diagnostic
from auto_game_unified.core.failure_history import FailureHistory
from auto_game_unified.core.matcher import load_template
from auto_game_unified.core.runtime import Runtime

#: 覆盖「英文对照 / 中文安装目录 / 中文数据目录 / 中文临时目录 / 空格 / 其他 Unicode」。
#: 每一段都会真的建目录、真的落盘，不是拿字符串模拟。
PATH_SEGMENTS = (
    "ascii_only",
    "中文安装目录",
    "中文 数据 目录",
    "temp_中文 临时",
    "日本語テスト",
    "한국어 폴더",
    "émoji 📁 组合",
)


def _pattern(height: int = 24, width: int = 32) -> np.ndarray:
    """造一张**每个像素都不一样**的 RGB 图，压缩后有损也骗不过逐元素比对。"""
    index = np.arange(height * width, dtype=np.uint32).reshape(height, width)
    return np.stack(
        (index % 251, (index * 7) % 253, (index * 13) % 255), axis=-1
    ).astype(np.uint8)


def _decode(path: Path, flags: int = cv2.IMREAD_COLOR) -> np.ndarray:
    """用 Python 的文件接口 + 内存解码读图，不经过 OpenCV 的路径解析。"""
    data = np.fromfile(str(path), dtype=np.uint8)
    assert data.size > 0, f"文件是空的：{path}"
    assert data[:8].tobytes() == b"\x89PNG\r\n\x1a\n", f"不是 PNG：{path}"
    image = cv2.imdecode(data, flags)
    assert image is not None, f"解码失败：{path}"
    return image


@pytest.mark.parametrize("segment", PATH_SEGMENTS)
def test_diagnostic_screenshot_keeps_every_pixel(tmp_path: Path, segment: str):
    """诊断截图落到非 ASCII 目录后，像素必须与写入前逐元素相同。"""
    frame = _pattern(1080, 1920)
    directory = tmp_path / segment
    runtime = Runtime(lambda: frame, lambda point: None, diagnostic_dir=directory)

    path = runtime.save_diagnostic("动作_测试")

    assert path.parent == directory
    np.testing.assert_array_equal(
        _decode(path), cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
    )


@pytest.mark.parametrize("segment", PATH_SEGMENTS)
def test_current_frame_is_overwritten_not_skipped(tmp_path: Path, segment: str):
    """``current.png`` 每次都要真的刷新：同名覆盖不能因为路径而静默失效。"""
    directory = tmp_path / segment
    first = _pattern()
    second = np.full_like(first, 7)
    runtime = Runtime(lambda: first, lambda point: None, diagnostic_dir=directory)

    runtime.save_current_frame(first)
    path = runtime.save_current_frame(second)

    np.testing.assert_array_equal(_decode(path), cv2.cvtColor(second, cv2.COLOR_RGB2BGR))


@pytest.mark.parametrize("segment", PATH_SEGMENTS)
def test_evidence_diagnostic_writes_png_and_utf8_json(tmp_path: Path, segment: str):
    """识别证据的图与 JSON 都要落盘；JSON 里的中文按 UTF-8 原样保存。"""
    screen = _pattern(40, 60)
    directory = tmp_path / segment

    output = write_evidence_diagnostic(
        directory,
        screen,
        mode="epic7_story",
        action="点击",
        source="开始按钮",
        targets=("开始按钮",),
        attempt=1,
        evidence={"开始按钮": {"score": 0.931, "threshold": 0.9}},
        conclusion="命中",
        source_region=(0, 0, 20, 20),
        target_region=(20, 20, 20, 20),
    )

    np.testing.assert_array_equal(
        _decode(directory / "screen.png"), cv2.cvtColor(screen, cv2.COLOR_RGB2BGR)
    )
    for name in ("source.png", "target.png"):
        assert _decode(directory / name).size > 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["action"] == "点击" and payload["conclusion"] == "命中"


@pytest.mark.parametrize("segment", PATH_SEGMENTS)
def test_failure_archive_keeps_frame_pixels(tmp_path: Path, segment: str):
    """失败现场压缩包写在非 ASCII 目录下，包内帧仍是原像素。"""
    frame = _pattern(30, 40)
    directory = tmp_path / segment / "epic7_story"
    history = FailureHistory()
    history.observe(frame)

    history.save(directory, "RuntimeError: 导航转场失败")

    archive = directory / "last_failure.zip"
    with ZipFile(archive) as package:
        names = [name for name in package.namelist() if name.startswith("frames/")]
        assert names, package.namelist()
        stored = cv2.imdecode(
            np.frombuffer(package.read(names[0]), np.uint8), cv2.IMREAD_COLOR
        )
    np.testing.assert_array_equal(stored, cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
    assert "导航转场失败" in ZipFile(archive).read("incident.json").decode("utf-8")


@pytest.mark.parametrize("segment", PATH_SEGMENTS)
def test_template_reader_returns_rgb_pixels(tmp_path: Path, segment: str):
    """模板读取（生产判据入口）在非 ASCII 路径下返回与写入一致的 RGB 像素。"""
    frame = _pattern(18, 22)
    path = tmp_path / segment / "锚点.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    assert image_io.imwrite(path, cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))

    np.testing.assert_array_equal(load_template(str(path)), frame)


def test_alpha_channel_survives_the_read_write_cycle(tmp_path: Path):
    """透明通道、灰度与 16 位都不能在换实现的过程中被悄悄改掉。"""
    root = tmp_path / "中文 目录"
    root.mkdir(parents=True, exist_ok=True)
    rgba = np.dstack([_pattern(8, 8), np.full((8, 8), 200, np.uint8)])
    grey = np.arange(64, dtype=np.uint8).reshape(8, 8)
    deep = np.arange(64, dtype=np.uint16).reshape(8, 8) * 700

    for name, image in (("rgba.png", rgba), ("grey.png", grey), ("deep.png", deep)):
        path = root / name
        assert image_io.imwrite(path, image), name
        np.testing.assert_array_equal(_decode(path, cv2.IMREAD_UNCHANGED), image)


def test_chinese_temp_directory_is_used_by_tempfile(tmp_path: Path, monkeypatch):
    """``tempfile`` 也必须落在中文目录里跑一遍，不能只测自己拼的路径。"""
    root = tmp_path / "中文 临时目录"
    root.mkdir()
    # TMPDIR 在候选表里排第一：本机环境就有这个变量，不一起改会仍落到英文临时目录。
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(root))
    monkeypatch.setattr(tempfile, "tempdir", None)

    with tempfile.TemporaryDirectory() as folder:
        assert "中文" in folder, folder
        frame = _pattern()
        path = Path(folder) / "帧.png"
        assert image_io.imwrite(path, frame)
        np.testing.assert_array_equal(_decode(path), frame)


def test_qt_loads_images_from_non_ascii_paths(tmp_path: Path):
    """Qt 走的是 UTF-16 文件接口，理论上不受影响 —— 这条把「以为没事」变成实测。"""
    pytest.importorskip("PySide6")
    from PySide6.QtGui import QImage

    path = tmp_path / "中文 目录" / "帧.png"
    path.parent.mkdir()
    frame = _pattern(12, 16)
    assert image_io.imwrite(path, frame)

    image = QImage(str(path))

    assert not image.isNull(), path
    assert (image.width(), image.height()) == (16, 12)


def test_error_semantics_are_unchanged(tmp_path: Path):
    """读不到仍返回 None、写不进仍返回 False —— 调用方的错误分支照旧。"""
    directory = tmp_path / "中文 目录"
    directory.mkdir()

    assert image_io.imread(directory / "不存在.png") is None
    assert image_io.imwrite(directory / "空目录" / "写不进去.png", _pattern()) is False
    assert image_io.imwrite(directory / "扩展名.unsupported", _pattern()) is False


def test_production_paths_never_call_opencv_file_io(tmp_path: Path, monkeypatch):
    """故障注入：把 ``cv2.imread``/``cv2.imwrite`` 换成一碰就炸，链路仍要成功。

    这证明的不是「现在能跑」，而是「**不再依赖**那两个按 ANSI 路径打开文件的
    接口」—— 残留一处，这条用例就会红。
    """
    directory = tmp_path / "中文 数据 目录"
    frame = _pattern(1080, 1920)

    def forbidden(*args, **kwargs):
        raise AssertionError(f"不该再调用 OpenCV 的文件接口：{args[:1]}")

    monkeypatch.setattr(cv2, "imread", forbidden)
    monkeypatch.setattr(cv2, "imwrite", forbidden)

    runtime = Runtime(lambda: frame, lambda point: None, diagnostic_dir=directory)
    diagnostic = runtime.save_diagnostic("动作_测试")
    np.testing.assert_array_equal(
        _decode(diagnostic), cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)
    )

    write_evidence_diagnostic(
        directory / "证据",
        frame,
        mode="epic7_story",
        action="点击",
        source="开始按钮",
        targets=("开始按钮",),
        attempt=1,
        evidence={},
        conclusion="命中",
    )
    assert (directory / "证据" / "screen.png").is_file()

    template = directory / "模板.png"
    assert image_io.imwrite(template, cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
    np.testing.assert_array_equal(load_template(str(template)), frame)

    history = FailureHistory()
    history.observe(frame)
    history.save(directory / "失败", "RuntimeError: 注入测试")
    assert (directory / "失败" / "last_failure.zip").is_file()
