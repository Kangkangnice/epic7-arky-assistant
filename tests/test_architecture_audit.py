"""架构报告的纯静态扫描口径与反例。"""

from auto_game_unified.tools.architecture_audit import analyze, imported_names, line_metrics
import ast


def test_counts_comments_and_docstrings_without_importing_source():
    source = '"""说明\n# doc content\n"""\n# comment\n\nx = 1  # inline\n'
    metrics = line_metrics(source, ast.parse(source))
    assert metrics["physical"] == 6
    assert metrics["blank"] == 1
    assert metrics["comment_only"] == 1
    assert metrics["docstring_touched"] == 3
    assert metrics["token_lines_including_docstrings"] == 4


def test_relative_import_from_package_and_module():
    node = ast.parse("from . import sibling").body[0]
    assert "auto_game_unified.core.sibling" in imported_names(node, "auto_game_unified.core", True)
    assert "auto_game_unified.core.sibling" in imported_names(node, "auto_game_unified.core.runtime", False)


def test_possible_cycles_cross_layer_platform_and_nested_decisions():
    sources = {
        "core/__init__.py": "",
        "core/runtime.py": "from ..games import route\nimport ctypes\n",
        "games/__init__.py": "",
        "games/route.py": "from ..core import runtime\ndef f(x):\n    if x:\n        return 1\n    def nested(y):\n        if y:\n            return 2\n    return nested(x)\n",
        "tests/test_x.py": "raise RuntimeError('must not execute')\n",
    }
    report = analyze(sources, [{"path": path, "bytes": len(src), "sha": ""} for path, src in sources.items()])
    assert report["parse_errors"] == []
    assert report["production_files"] == 4
    assert ["core/runtime.py", "games/route.py"] in report["potential_import_cycles"]
    assert any(edge["source"] == "core/runtime.py" and edge["target"] == "games/route.py" for edge in report["cross_area_imports"])
    assert any(row["platform"] == "ctypes" for row in report["platform_import_candidates"])
    assert next(row for row in report["decision_hotspots"] if row["name"] == "f")["decision_points"] == 1


def test_identical_body_is_candidate_not_dead_code_and_parse_error_is_visible():
    body = "\n".join(f"    x = x + {i}" for i in range(8)) + "\n    return x\n"
    sources = {
        "core/a.py": "def a(x):\n" + body,
        "core/b.py": "def b(x):\n" + body,
        "core/broken.py": "def broken(\n",
    }
    report = analyze(sources, [])
    assert report["parse_errors"][0]["path"] == "core/broken.py"
    assert len(report["identical_function_body_candidates"]) == 1
    assert {row["name"] for row in report["identical_function_body_candidates"][0]} == {"a", "b"}


def test_distinguishes_direct_type_only_deferred_and_nested_imports():
    sources = {
        "core/__init__.py": "",
        "core/a.py": (
            "from . import b\n"
            "if TYPE_CHECKING:\n    from . import c\n"
            "else:\n    from . import d\n"
            "def load():\n    from . import e\n"
            "    if typing.TYPE_CHECKING:\n        from . import f\n"
        ),
        "core/b.py": "from . import a\n",
        "core/c.py": "from . import a\n",
        "core/d.py": "",
        "core/e.py": "",
        "core/f.py": "",
    }
    report = analyze(sources, [])
    contexts = {
        row["target"]: row["context"]
        for row in report["production_import_sites"]
        if row["source"] == "core/a.py"
    }
    assert contexts["core/b.py"] == "module_direct"
    assert contexts["core/c.py"] == "type_checking"
    assert contexts["core/d.py"] == "nested"
    assert contexts["core/e.py"] == "deferred"
    assert contexts["core/f.py"] == "type_checking"
    assert report["potential_import_cycles"] == [["core/a.py", "core/b.py", "core/c.py"]]
    assert report["direct_module_import_cycles"] == [["core/a.py", "core/b.py"]]


def test_dynamic_import_candidates_keep_literal_computed_and_context_separate():
    sources = {
        "core/a.py": (
            "import importlib as il\n"
            "from importlib import import_module as load\n"
            "il.import_module('auto_game_unified.core.b')\n"
            "def deferred(name):\n    return load(name)\n"
            "if TYPE_CHECKING:\n    __import__('type_only')\n"
            "importlib.import_module(name='keyword_target')\n"
            "other.import_module('unrelated')\n"
        ),
        "core/b.py": "",
        "tests/test_a.py": "__import__('test_only')\n",
    }
    report = analyze(sources, [])
    rows = report["dynamic_import_candidates"]
    assert [(row["literal_target"], row["context"]) for row in rows] == [
        ("auto_game_unified.core.b", "module_direct"),
        (None, "deferred"),
        ("type_only", "type_checking"),
        ("keyword_target", "module_direct"),
    ]
    assert report["production_import_edges"] == []
