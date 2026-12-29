"""打包产物与更新器的离线契约：ZIP 布局、清单、以及 ZIP→解压→校验闭环。

不跑 PyInstaller —— 只验证「build.py 打出来的 ZIP」与「update_install 解出来的候选」
在目录/清单层面能对上（顶层唯一 ArkyAssistant、含 ArkyUpdater.exe 与 arky-package.json）。
"""

from __future__ import annotations

import json
from pathlib import Path
import zipfile

import pytest

from auto_game_unified.desktop import update_install as u
from auto_game_unified.packaging import build, verify_update_pair


def _fake_dist(tmp_path: Path) -> tuple[Path, Path]:
    dist = tmp_path / "dist"
    app = dist / build.APP_NAME
    app.mkdir(parents=True)
    (app / u.EXE).write_bytes(b"exe")
    (app / u.HELPER).write_bytes(b"helper")
    (app / "_internal").mkdir()
    (app / "_internal" / "base_library.zip").write_bytes(b"lib")
    u.write_manifest(app, "0.1.3")
    return dist, app


def test_make_zip_layout_and_update_roundtrip(tmp_path, monkeypatch):
    dist, _app = _fake_dist(tmp_path)
    monkeypatch.setattr(build, "DIST", dist)

    archive = build.make_zip("0.1.3")
    with zipfile.ZipFile(archive) as z:
        names = set(z.namelist())

    assert "ArkyAssistant/arky-package.json" in names
    assert "ArkyAssistant/ArkyUpdater.exe" in names
    assert "ArkyAssistant/LICENSE-adbutils.txt" in names
    assert all(n == "ArkyAssistant" or n.startswith("ArkyAssistant/") for n in names)

    extracted = u.unpack(archive, tmp_path / "out")
    u.verify_install(extracted, "0.1.3")


def test_write_manifest_rejects_incomplete_build(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    (app / u.EXE).write_bytes(b"exe")  # 缺 ArkyUpdater.exe
    with pytest.raises(u.UpdateError):
        u.write_manifest(app, "0.1.3")


def test_verify_install_rejects_unregistered_directory(tmp_path):
    dist, app = _fake_dist(tmp_path)
    (app / "extra_empty_dir").mkdir()
    with pytest.raises(u.UpdateError):
        u.verify_install(app, "0.1.3")


def test_frozen_pair_prepares_real_bundle_before_starting_old_gui(tmp_path, monkeypatch):
    """Exercise the actual frozen-pair transport adapter and preparation contract."""
    def bundle(version):
        root = tmp_path / version / build.APP_NAME
        (root / "_internal").mkdir(parents=True)
        (root / u.EXE).write_bytes(b"exe")
        (root / u.HELPER).write_bytes(version.encode("utf-8"))
        (root / "_internal" / "base_library.zip").write_bytes(b"lib")
        (root / "build_identity.json").write_text("{}", encoding="utf-8")
        u.write_manifest(root, version)
        archive = tmp_path / f"ArkyAssistant-v{version}-win-x64.zip"
        with zipfile.ZipFile(archive, "w") as z:
            for path in root.rglob("*"):
                if path.is_file():
                    z.write(path, path.relative_to(root.parent).as_posix())
        return archive

    old, new = "0.1.9", "0.1.10"
    old_zip, new_zip = bundle(old), bundle(new)
    base = tmp_path / "pair"

    class Prepared(Exception):
        pass

    def stop_at_old_gui(argv, *, cwd, env):
        # Fake fixture executables must never run. Everything before process
        # launch is the real exercise/prepare/download/unpack/verify path.
        assert argv == [str(cwd / u.EXE)]
        (work,) = base.glob(".arky-update-*")
        u.verify_install(cwd, old)
        u.verify_install(work / "stage" / build.APP_NAME, new)
        assert (work / u.HELPER).read_bytes() == old.encode("utf-8")
        plan = json.loads((work / "plan.json").read_text(encoding="utf-8"))
        assert (plan["current"], plan["latest"], plan["tag"]) == (old, new, f"v{new}")
        assert (Path(env["EPIC7_DATA_DIR"]) / "settings-sentinel.json").read_text(encoding="utf-8") == '{"configured":true}'
        raise Prepared

    monkeypatch.setattr(verify_update_pair.subprocess, "Popen", stop_at_old_gui)
    with pytest.raises(Prepared):
        verify_update_pair.exercise(base, old_zip, new_zip, old, new, fail=False)
