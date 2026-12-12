"""Keep current log producers and readers on the shared storage boundary."""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(("path", "function", "expected"), [
    ("core/runtime.py", "log", {"format_log_line", "write"}),
    ("desktop/worker.py", "_write_evidence", {"format_log_line", "write"}),
    ("desktop/diagnostics.py", "append_preflight_log", {"format_log_line", "append_log"}),
    ("desktop/report.py", "_with_rotations", {"log_parts"}),
    ("core/failure_history.py", "save", {"log_parts"}),
])
def test_log_storage_uses_shared_boundary(path, function, expected):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    node = next(item for item in ast.walk(tree)
                if isinstance(item, ast.FunctionDef) and item.name == function)
    calls = [item for item in ast.walk(node) if isinstance(item, ast.Call)]
    names = {call.func.id if isinstance(call.func, ast.Name) else call.func.attr
             for call in calls if isinstance(call.func, (ast.Name, ast.Attribute))}
    assert expected <= names
    # These entry points may create diagnostic archives, but must not append
    # text logs directly or rotate log files themselves.
    for call in calls:
        if isinstance(call.func, ast.Attribute) and call.func.attr == "open":
            modes = [arg.value for arg in call.args if isinstance(arg, ast.Constant)]
            modes.extend(kw.value.value for kw in call.keywords
                         if kw.arg == "mode" and isinstance(kw.value, ast.Constant))
            assert not any(isinstance(mode, str) and mode.startswith("a") for mode in modes)
    if function in {"log", "_write_evidence", "append_preflight_log"}:
        assert not names.intersection({"replace", "rename", "unlink", "stat"})


def test_live_progress_uses_explicit_event_contract():
    tree = ast.parse((ROOT / "desktop_qt" / "floating.py").read_text(encoding="utf-8"))
    start = next(item for item in ast.walk(tree)
                 if isinstance(item, ast.FunctionDef) and item.name == "start_run")
    constructors = [item for item in ast.walk(start)
                    if isinstance(item, ast.Call) and isinstance(item.func, ast.Name)
                    and item.func.id == "RunProgress"]
    assert constructors
    assert all(any(kw.arg == "legacy_mode_lines" and isinstance(kw.value, ast.Constant)
                   and kw.value.value is False for kw in item.keywords) for item in constructors)
