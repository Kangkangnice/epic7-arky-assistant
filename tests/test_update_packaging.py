"""打包产物与更新器的离线契约：ZIP 布局、清单、以及 ZIP→解压→校验闭环。

不跑 PyInstaller —— 只验证「build.py 打出来的 ZIP」与「update_install 解出来的候选」
在目录/清单层面能对上（顶层唯一 ArkyAssistant、含 ArkyUpdater.exe 与 arky-package.json）。
"""

from __future__ import annotations

from pathlib import Path
import zipfile

import pytest

from auto_game_unified.desktop import update_install as u
from auto_game_unified.packaging import build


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
