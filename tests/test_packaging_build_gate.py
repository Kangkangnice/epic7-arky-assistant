"""发布 ZIP 的通用门禁：每次构建只保留最新产物，验证证据不被清掉。"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from subprocess import CompletedProcess
import sys
from zipfile import ZipFile

import pytest

REPO = Path(__file__).resolve().parents[1]


def _load_build():
    spec = importlib.util.spec_from_file_location(
        "packaging_build_under_test", REPO / "packaging" / "build.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_only_latest_artifacts_survive(tmp_path: Path, monkeypatch):
    """每次打包成功后，旧版本 ZIP / 安装包清掉，验证证据保留。"""
    build = _load_build()
    dist = tmp_path / "dist"
    (dist / build.APP_NAME).mkdir(parents=True)
    (dist / build.APP_NAME / f"{build.APP_NAME}.exe").write_bytes(b"exe")
    (dist / build.APP_NAME / "ArkyUpdater.exe").write_bytes(b"updater")
    build.DIST = dist

    stale_zip = dist / "ArkyAssistant-v0.0.1-win-x64.zip"
    stale_installer = dist / "亚卡助手-安装版-0.0.1.exe"
    evidence = dist / "release-evidence" / "manifest.json"
    for path in (stale_zip, stale_installer, evidence):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"old")

    monkeypatch.setattr(build, "build_installer", lambda version: None)
    monkeypatch.setattr(sys, "argv", ["build.py", "--no-build"])

    assert build.main() == 0

    archive = dist / f"ArkyAssistant-v{build.product_version()}-win-x64.zip"
    with ZipFile(archive) as bundle:
        assert bundle.read("ArkyAssistant/LICENSE") == (REPO / "LICENSE").read_bytes()
        assert bundle.read("ArkyAssistant/NOTICE.md") == (REPO / "NOTICE.md").read_bytes()
        assert b"GNU GENERAL PUBLIC LICENSE" in bundle.read("ArkyAssistant/LICENSE-Fluent-Widgets.txt")
        assert b"MIT License" in bundle.read("ArkyAssistant/LICENSE-adbutils.txt")
        assert b"GNU Lesser General Public License" in bundle.read("ArkyAssistant/LICENSE-MaaFramework.md")
    assert not stale_zip.exists()
    assert not stale_installer.exists()
    assert evidence.read_bytes() == b"old"


def test_build_environment_uses_shared_requirement_file():
    requirements = (REPO / "requirements-build.txt").read_text(encoding="utf-8")
    lines = [line.strip() for line in requirements.splitlines() if line.strip() and not line.startswith("#")]
    assert "-r requirements.txt" in lines
    pins = [line for line in lines if line.lower().startswith("pyinstaller==")]
    assert len(pins) == 1 and pins[0].split("==")[1]
    workflow = (REPO / ".github/workflows/package-smoke.yml").read_text(encoding="utf-8")
    assert '- "requirements-build.txt"' in workflow
    assert "python -m pip install -r auto_game_unified/requirements-build.txt" in workflow
    assert "pip install pyinstaller" not in workflow.lower()


def _load_release_verifier():
    spec = importlib.util.spec_from_file_location(
        "packaging_verify_under_test", REPO / "packaging" / "verify_release.py"
    )
    verifier = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(verifier)
    return verifier


def test_release_verifier_extracts_to_a_chinese_install_directory(tmp_path: Path):
    verifier = _load_release_verifier()
    archive = tmp_path / "release.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("ArkyAssistant/ArkyAssistant.exe", b"exe")

    exe = verifier.extract(archive, tmp_path)

    assert exe.read_bytes() == b"exe"
    assert not str(exe.relative_to(tmp_path)).isascii()


@pytest.mark.parametrize(
    ("returncode", "report_text", "expected"),
    [
        (0, "结果：通过\n", "缺少 Qt 运行库通过项"),
        (1, "[失败] Qt 运行库：DLL load failed\n", "DLL load failed"),
    ],
)
def test_release_verifier_requires_a_passing_qt_check(
    tmp_path: Path, monkeypatch, returncode, report_text, expected,
):
    verifier = _load_release_verifier()
    logs = tmp_path / "runtime_logs"
    logs.mkdir()
    (logs / "self_check.txt").write_text(report_text, encoding="utf-8")
    monkeypatch.setattr(
        verifier, "run_exe", lambda *args, **kwargs: CompletedProcess([], returncode),
    )

    with pytest.raises(SystemExit, match=expected):
        verifier.verify_self_check(tmp_path / "ArkyAssistant.exe", env={}, data_dir=tmp_path)


def test_repack_does_not_relabel_existing_build(tmp_path, monkeypatch):
    from auto_game_unified.core import build_identity

    build = _load_build()
    build.DIST = tmp_path / "dist"
    exe = build.DIST / build.APP_NAME / f"{build.APP_NAME}.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"old exe")
    source = ("a" * 40, True)
    original = build_identity.write_build_identity(exe, "0.1.4", source, source)
    monkeypatch.setattr(build, "product_version", lambda: "0.1.4")
    monkeypatch.setattr(sys, "argv", ["build.py", "--no-build"])
    archive = build.DIST / "candidate.zip"
    archive.write_bytes(b"zip")
    monkeypatch.setattr(build, "make_zip", lambda version: archive)
    monkeypatch.setattr(build, "prune_old_artifacts", lambda keep: None)
    assert build.main() == 0
    assert build_identity.read_build_identity(exe, "0.1.4") == original
    monkeypatch.setattr(build, "product_version", lambda: "0.1.5")
    with pytest.raises(SystemExit, match="构建身份"):
        build.main()
