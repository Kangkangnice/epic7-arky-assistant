"""工作区清点报告只描述本次扫描，不将历史数量写成现状。"""

from auto_game_unified.tools import report_workspace_tidy as tidy


def test_render_uses_current_workspace_evidence(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    templates = repo / "games" / "epic7" / "templates"
    templates.mkdir(parents=True)
    (templates / "same.png").write_bytes(b"same")
    (templates / "different.png").write_bytes(b"repo")
    user = tmp_path / "templates_用户修改版_20260829"
    user.mkdir()
    (user / "same.png").write_bytes(b"same")
    (user / "different.png").write_bytes(b"user")
    logs = tmp_path / "runtime_logs"
    logs.mkdir()
    (logs / "frame.png").write_bytes(b"frame")
    walk = tmp_path / "_walk"
    walk.mkdir()
    (walk / "note.txt").write_text("keep", encoding="utf-8")
    monkeypatch.setattr(tidy, "ROOT", str(tmp_path))
    monkeypatch.setattr(tidy, "REPO", repo.name)
    monkeypatch.setattr(tidy, "REPO_TEMPLATES", str(templates))

    report = tidy.render()

    assert f"扫描目录：`{tmp_path}`" in report
    assert "本次递归扫描计数" in report
    assert "| `_walk` | 1 |" in report
    assert "| `same.png` | 一致 |" in report
    assert "| `different.png` | 不一致 |" in report
    assert "2026-09-23" not in report
    assert "已清完" not in report
    assert "全部不一致" not in report
    assert (logs / "frame.png").exists()
    assert (walk / "note.txt").exists()
