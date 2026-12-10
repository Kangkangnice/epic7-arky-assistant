"""只读架构度量：分析指定 Git 提交，不导入或执行被审计项目。

输出可复现的物理行数、静态导入边、潜在循环、函数热点及完全相同的函数体。
静态候选不是运行时调用图、圈复杂度或死代码证明。
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import subprocess
import tokenize
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "auto_game_unified"
PLATFORM_ROOTS = frozenset({
    "ctypes", "win32api", "win32con", "win32gui", "win32ui", "win32process",
    "winreg", "winsound", "pyautogui", "pygetwindow", "PySide6", "qfluentwidgets",
})
IGNORED_TOKENS = frozenset({
    tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT,
    tokenize.ENDMARKER, tokenize.ENCODING, tokenize.COMMENT,
})


def git(root: Path, *args: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, stdout=subprocess.PIPE,
    ).stdout


def read_revision(root: Path, ref: str) -> tuple[str, dict[str, str], list[dict]]:
    commit = git(root, "rev-parse", "--verify", f"{ref}^{{commit}}").decode("ascii").strip()
    entries = []
    sources = {}
    for record in git(root, "ls-tree", "-r", "-z", "-l", commit).split(b"\0"):
        if not record:
            continue
        meta, raw_path = record.split(b"\t", 1)
        mode, kind, digest, size = meta.decode("ascii").split()
        if kind != "blob":
            continue
        path = raw_path.decode("utf-8")
        entries.append({"path": path, "bytes": int(size), "sha": digest})
        if path.endswith(".py") and mode != "120000":
            sources[path] = git(root, "show", f"{commit}:{path}").decode("utf-8")
    return commit, sources, entries


def category(path: str) -> str:
    first = path.split("/", 1)[0]
    return first if first in {"core", "games", "desktop", "desktop_qt", "packaging", "tests", "tools"} else "root"


def module_name(path: str) -> str:
    parts = path.removesuffix(".py").split("/")
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join([PACKAGE, *parts])


def imported_names(node: ast.Import | ast.ImportFrom, module: str, is_package: bool) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if node.level:
        package = module.split(".") if is_package else module.split(".")[:-1]
        if node.level > len(package):
            return []
        parent = package[:len(package) - node.level + 1]
        target = ".".join([*parent, *([node.module] if node.module else [])])
    else:
        target = node.module or ""
    return [target, *(f"{target}.{alias.name}" for alias in node.names if alias.name != "*")]


def import_context(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> str:
    """Classify syntactic placement; not an assertion of runtime reachability."""
    child = node
    deferred = False
    nested = False
    while child in parents:
        parent = parents[child]
        if isinstance(parent, ast.If) and child in parent.body:
            test = parent.test
            if (
                isinstance(test, ast.Name) and test.id == "TYPE_CHECKING"
                or isinstance(test, ast.Attribute)
                and isinstance(test.value, ast.Name)
                and test.value.id == "typing"
                and test.attr == "TYPE_CHECKING"
            ):
                return "type_checking"
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            deferred = True
        if not isinstance(parent, ast.Module):
            nested = True
        child = parent
    if deferred:
        return "deferred"
    return "nested" if nested else "module_direct"


def qualified_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = qualified_name(node.value)
        return f"{parent}.{node.attr}" if parent else ""
    return ""


def dynamic_import_sites(tree: ast.Module, parents: dict[ast.AST, ast.AST]) -> list[dict]:
    """Collect syntactic import calls, including common importlib aliases.

    Aliases may be shadowed; computed targets and runtime reachability are not
    resolved. These are inspection candidates, not dependency graph edges.
    """
    modules = {"importlib"}
    functions = {"__import__"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.asname or alias.name for alias in node.names
                           if alias.name == "importlib")
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "importlib":
            functions.update(alias.asname or alias.name for alias in node.names
                             if alias.name == "import_module")
    candidates = functions | {f"{module}.import_module" for module in modules}
    rows = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = qualified_name(node.func)
        if callee not in candidates:
            continue
        arg = node.args[0] if node.args else next(
            (kw.value for kw in node.keywords if kw.arg == "name"), None
        )
        target = arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None
        statement = node
        while statement in parents and not isinstance(statement, ast.stmt):
            statement = parents[statement]
        rows.append({"line": node.lineno, "callee": callee, "literal_target": target,
                     "context": import_context(statement, parents)})
    return sorted(rows, key=lambda row: (row["line"], row["callee"]))


def line_metrics(source: str, tree: ast.Module) -> dict[str, int]:
    physical = len(source.splitlines())
    code = set()
    comments = set()
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            comments.add(token.start[0])
        elif token.type not in IGNORED_TOKENS:
            code.update(range(token.start[0], token.end[0] + 1))
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if ast.get_docstring(node, clean=False) is not None:
                stmt = node.body[0]
                docs.update(range(stmt.lineno, stmt.end_lineno + 1))
    return {
        "physical": physical,
        "blank": sum(not line.strip() for line in source.splitlines()),
        "comment_only": len(comments - code),
        "docstring_touched": len(docs),
        "token_lines_including_docstrings": len(code),
    }


def own_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef):
    pending = list(function.body)
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            pending.extend(ast.iter_child_nodes(node))


def function_metrics(node: ast.FunctionDef | ast.AsyncFunctionDef) -> dict:
    decisions = 0
    for child in own_nodes(node):
        if isinstance(child, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)):
            decisions += 1
        elif isinstance(child, ast.BoolOp):
            decisions += len(child.values) - 1
        elif isinstance(child, ast.comprehension):
            decisions += 1 + len(child.ifs)
        elif isinstance(child, ast.Match):
            decisions += len(child.cases)
    body = node.body[1:] if ast.get_docstring(node, clean=False) is not None else node.body
    signature = ast.Module(body=body, type_ignores=[])
    size = sum(1 for _ in ast.walk(signature))
    digest = hashlib.sha256(ast.dump(signature, include_attributes=False).encode("utf-8")).hexdigest()
    return {
        "name": node.name, "line": node.lineno,
        "span": node.end_lineno - node.lineno + 1,
        "decision_points": decisions, "body_nodes": size, "body_hash": digest,
    }


def strongly_connected(graph: dict[str, set[str]]) -> list[list[str]]:
    def reachable(start: str) -> set[str]:
        seen = set()
        pending = [start]
        while pending:
            node = pending.pop()
            if node not in seen:
                seen.add(node)
                pending.extend(graph[node] - seen)
        return seen

    reach = {node: reachable(node) for node in graph}
    remaining = set(graph)
    groups = []
    while remaining:
        node = min(remaining)
        group = sorted(other for other in reach[node] if node in reach[other])
        remaining.difference_update(group)
        if len(group) > 1 or node in graph[node]:
            groups.append(group)
    return groups


def analyze(sources: dict[str, str], entries: list[dict]) -> dict:
    modules = {module_name(path): path for path in sources}
    production = {path for path in sources if category(path) not in {"tests", "tools"}}
    graph = {path: set() for path in production}
    direct_graph = {path: set() for path in production}
    import_sites = []
    dynamic_imports = []
    totals = defaultdict(lambda: defaultdict(int))
    files = []
    functions = []
    imports = []
    twins = defaultdict(list)
    parse_errors = []
    for path, source in sorted(sources.items()):
        scope = category(path)
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError as exc:
            parse_errors.append({"path": path, "line": exc.lineno, "error": exc.msg})
            continue
        metrics = line_metrics(source, tree)
        totals[scope]["files"] += 1
        for key, value in metrics.items():
            totals[scope][key] += value
        if path not in production:
            continue
        files.append({"path": path, **metrics})
        parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
        dynamic_imports.extend({"path": path, **row} for row in dynamic_import_sites(tree, parents))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = imported_names(node, module_name(path), path.endswith("__init__.py"))
                context = import_context(node, parents)
                for name in sorted(set(names)):
                    if name.split(".")[0] in PLATFORM_ROOTS:
                        imports.append({"path": path, "line": node.lineno, "platform": name, "context": context})
                    target = modules.get(name)
                    if target in production and target != path:
                        graph[path].add(target)
                        import_sites.append({"source": path, "target": target, "line": node.lineno, "context": context})
                        if context == "module_direct":
                            direct_graph[path].add(target)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                metrics = function_metrics(node)
                row = {"path": path, **metrics}
                functions.append(row)
                if row["body_nodes"] >= 35:
                    twins[row["body_hash"]].append(row)
    asset_groups = defaultdict(lambda: {"files": 0, "bytes": 0})
    for entry in entries:
        path = entry["path"]
        group = "tests/fixtures" if path.startswith("tests/fixtures/") else category(path)
        asset_groups[group]["files"] += 1
        asset_groups[group]["bytes"] += entry["bytes"]
    edges = [{"source": p, "target": q} for p in sorted(graph) for q in sorted(graph[p])]
    return {
        "tracked_files": len(entries),
        "tracked_bytes": sum(entry["bytes"] for entry in entries),
        "python_by_area": {k: dict(v) for k, v in sorted(totals.items())},
        "assets_by_area": dict(sorted(asset_groups.items())),
        "parse_errors": parse_errors,
        "production_files": len(production),
        "production_import_edges": edges,
        "potential_import_cycles": strongly_connected(graph),
        "direct_module_import_cycles": strongly_connected(direct_graph),
        "production_import_sites": import_sites,
        "dynamic_import_candidates": dynamic_imports,
        "cross_area_imports": [edge for edge in edges if category(edge["source"]) != category(edge["target"])],
        "platform_import_candidates": imports,
        "largest_files": sorted(files, key=lambda row: (-row["physical"], row["path"]))[:20],
        "longest_functions": sorted(functions, key=lambda row: (-row["span"], row["path"], row["line"]))[:20],
        "decision_hotspots": sorted(functions, key=lambda row: (-row["decision_points"], row["path"], row["line"]))[:20],
        "identical_function_body_candidates": [group for _, group in sorted(twins.items()) if len(group) > 1],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--ref", default="HEAD")
    args = parser.parse_args()
    commit, sources, entries = read_revision(args.root, args.ref)
    report = {"commit": commit, **analyze(sources, entries)}
    print(json.dumps(report, ensure_ascii=True, indent=2, sort_keys=True))
    return int(bool(report["parse_errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
