"""只读文档审计的路径与符号边界：不将错层、未跟踪或历史名冒充现行入口。"""

from __future__ import annotations

import subprocess
from pathlib import Path

from auto_game_unified.tools import audit_docs


def _layout(monkeypatch, root: Path) -> Path:
    repo = root / "project"
    repo.mkdir()
    monkeypatch.setattr(audit_docs, "REPO", repo)
    monkeypatch.setattr(audit_docs, "ROOT", root)
    monkeypatch.setattr(audit_docs, "DOCS", repo / "docs")
    monkeypatch.setattr(audit_docs, "TEMPLATE_ROOT", repo / "games" / "epic7" / "templates")
    return repo


def test_exact_repository_path_cannot_be_rescued_by_same_basename(tmp_path, monkeypatch):
    repo = _layout(monkeypatch, tmp_path)
    doc = repo / "README.md"
    valid = repo / "core" / "entry.py"
    valid.parent.mkdir()
    valid.write_text("def entry(): pass\n", encoding="utf-8")
    paths = frozenset({valid})
    assert audit_docs.resolve_path("core/entry.py", doc, paths) == valid
    assert audit_docs.resolve_path("entry.py", doc, paths) == valid
    assert audit_docs.resolve_path("legacy/entry.py", doc, paths) is None
    assert audit_docs.classify("README.md", "运行 legacy/entry.py", "legacy/entry.py", "", paths) is None


def test_git_inventory_excludes_local_residue(tmp_path, monkeypatch):
    repo = _layout(monkeypatch, tmp_path)
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    doc = repo / "README.md"
    source = repo / "main.py"
    residue = repo / "_probe_20261231.py"
    for path, content in (
        (doc, "# Readme\n"),
        (source, "def entry(): pass\n"),
        (residue, "def residue(): pass\n"),
    ):
        path.write_text(content, encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md", "main.py"],
                   check=True, capture_output=True)
    paths = audit_docs.repo_inventory(repo)
    assert paths == {doc, source}
    assert audit_docs.code_symbols(paths) == {"entry"}
    assert audit_docs.resolve_path(residue.name, doc, paths) is None
    assert audit_docs.classify("README.md", "运行探针", residue.name, "", paths) is None


def test_explicit_historical_context_and_generated_producer(tmp_path, monkeypatch):
    repo = _layout(monkeypatch, tmp_path)
    missing = "runtime_logs/_probe_20261231.py"
    paths = frozenset()
    assert audit_docs.classify("docs/current.md", "运行探针", missing, "", paths) is None
    assert audit_docs.classify("docs/current.md", "历史本地标定，不入库", missing, "", paths) == "historical-frame"
    source = repo / "desktop" / "report.py"
    source.parent.mkdir()
    source.write_text('output = "report.json"\n', encoding="utf-8")
    assert audit_docs.classify("README.md", "诊断成员", "report.json", "", frozenset({source})) == "generated-artifact"
    assert audit_docs.classify("README.md", "诊断成员", "report.json", "", paths) is None
    assert audit_docs.classify("README.md", "历史版本", "abcd123:old/file.py", "", paths) == "historical-git-ref"


def test_local_check_maps_audit_tool_to_its_own_regression():
    from auto_game_unified.tools import check

    selected, _, warnings = check.plan_tests(
        ["tools/audit_docs.py"], ["test_audit_docs.py", "test_route_compliance.py"]
    )
    assert selected == ["test_audit_docs.py"]
    assert not warnings


def test_explicit_source_path_only_checks_notes(tmp_path, monkeypatch):
    repo = _layout(monkeypatch, tmp_path)
    source = repo / "main.py"
    source.write_text(
        '"""执行 tools/current.py。\n证据：tests/fixtures/frame.png。"""\n'
        '# 检查 docs/missing.md 和 docs/missing.md\n'
        'text = "runtime_logs/ordinary_business_value.txt"\n'
        'def entry():\n'
        '    """运行 auto_game_unified/tools/next.py。"""\n'
        '    # 外链 https://example.invalid/docs/outside.md 不是仓库路径。\n'
        '    return None\n',
        encoding="utf-8",
    )
    assert audit_docs.source_note_paths(source) == [
        (1, '"""执行 tools/current.py。', "tools/current.py"),
        (2, '证据：tests/fixtures/frame.png。"""', "tests/fixtures/frame.png"),
        (3, "# 检查 docs/missing.md 和 docs/missing.md", "docs/missing.md"),
        (6, '    """运行 auto_game_unified/tools/next.py。"""', "auto_game_unified/tools/next.py"),
    ]


def test_explicit_source_root_cannot_be_rescued_by_another_layer(tmp_path, monkeypatch):
    repo = _layout(monkeypatch, tmp_path)
    source = repo / "tests" / "main.py"
    nested = source.parent / "tools" / "entry.py"
    nested.parent.mkdir(parents=True)
    nested.write_text("pass\n", encoding="utf-8")
    paths = frozenset({nested})
    assert audit_docs.resolve_path("tools/entry.py", source, paths) is None
    assert audit_docs.resolve_path("auto_game_unified/tools/entry.py", source, paths) is None
    assert audit_docs.resolve_path("tests/tools/entry.py", source, paths) == nested


def test_teaching_placeholder_is_only_allowed_at_known_reference(tmp_path, monkeypatch):
    _layout(monkeypatch, tmp_path)
    paths = frozenset()
    assert audit_docs.classify("docs/EXTENDING.md", "示例路线", "hunt.py", "", paths) == "placeholder"
    assert audit_docs.classify("docs/current.md", "运行", "hunt.py", "", paths) is None
