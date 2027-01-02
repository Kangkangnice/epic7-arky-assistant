"""只读文档引用体检，不是提交门禁。

检查 Markdown 反引号路径/函数类名及源码注释、docstring 中的显式仓库路径，报告无法解析的候选。
单文件名允许仓内同名搜索；临时产物、运行诊断、决策记录、工作区外引用、
链接显示文字、占位符、明确历史证据及有生产者的生成工件按分类规则处理。
只扫描 Git 索引中的 Markdown、Python 和打包 spec，不将未跟踪文件、错误的同名路径或日期命名当作有效引用。
活引用必须指向当前真实文件或符号；历史证据不得冒充现行指引。
分类不是全量语义验收，无法确定的候选保留给人工判断，不以清零报告为目标。

用法（仓库父目录）：
    python -m auto_game_unified.tools.audit_docs
    python -m auto_game_unified.tools.audit_docs --only path
    python -m auto_game_unified.tools.audit_docs --verbose
"""

from __future__ import annotations

import ast
import io
import re
import subprocess
import sys
import tokenize
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ROOT = REPO.parent
DOCS = REPO / "docs"

TEMPLATE_ROOT = REPO / "games" / "epic7" / "templates"

PATH_EXTS = (".py", ".png", ".md", ".json", ".iss", ".spec", ".txt", ".svg", ".yml", ".yaml")
# 只识别显式仓库/生成产物根的路径，不猜测普通文本中的文件名、URL 或运行字符串。
SOURCE_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])(?:auto_game_unified/)?(?:docs|games|tests|tools|core|desktop|desktop_qt|packaging|"
    r"runtime_logs|runtime_diagnostics)/[\w./-]+"
    r"\.(?:py|md|png|txt|json|svg|ya?ml|spec|iss)(?![\w.-])"
)
# 这些是当前运行/发布入口生成的成员，不是仓库静态文件。
# 只有明确同名且生产者仍在当前 Git 清单中，才分类为生成工件。
GENERATED_ARTIFACTS = {
    "README.txt": "desktop/report.py",
    "report.json": "desktop/report.py",
    "investigate.md": "desktop/report.py",
    "run.json": "desktop/report.py",
    "evidence.json": "core/evidence_diagnostics.py",
    "screen.png": "core/evidence_diagnostics.py",
    "source.png": "core/evidence_diagnostics.py",
    "target.png": "core/evidence_diagnostics.py",
    "current.png": "core/runtime.py",
    "qqbot.json": "core/qqbot_config.py",
    "arky-package.json": "desktop/update_install.py",
    "arky-update-manifest.json": "tools/cnb_mirror_release.mjs",
    "build_identity.json": "core/build_identity.py",
    "updater-frozen-pair.json": ".github/workflows/package-smoke.yml",
    "LICENSE-MaaFramework.md": "packaging/build.py",
    "LICENSE-Fluent-Widgets.txt": "packaging/build.py",
    "SHA256SUMS.txt": "packaging/build.py",
    "environment.txt": "desktop/report.py",
    "metadata.json": "desktop/diagnostics.py",
    "runtime_logs/self_check.txt": "packaging/entry.py",
    "runtime_logs/_test_timings.json": "tools/check.py",
    "docs/WORKSPACE_TIDY.md": "tools/report_workspace_tidy.py",
    "runtime_logs/vision_baseline.json": "tools/vision_baseline.py",
    "runtime_logs/vision_shadow.json": "tools/vision_shadow_replay.py",
}
# 内置 / 标准库 / 教学占位，不当项目符号
BUILTIN_SYMBOLS = {"super", "zip", "print", "len", "open", "time", "get", "format"}

# 不设整份文档历史豁免；仅按明确同行词或小节标题分类。
SECTION_MARKERS = ("历史存档", "历史快照", "只供追溯", "已退役")
# 同行出现这些词 ⇒ 讲已删掉的东西、或拿错误路径当反例，不是活引用
TOMBSTONE_WORDS = (
    "已删除", "已作废", "已废弃", "已清掉", "已移除", "已删", "一并删除", "整套已删除",
    "别照着", "别去找", "不要另开", "刻意不存在", "（文件不存在）",
    "传错", "写错目录", "旧名", "整体删除",
    "退役", "历史本地标定", "仅作历史来源", "不入库", "未随仓",
)
# 这些前缀本身就是「工作区外」的意思，不必靠同名文件碰运气
WORKSPACE_PREFIXES = ("topics/", ".workbuddy/", ".reverse/", "e7lua/", "e7out/", "reatest/")
# 教学占位 / 反例命名：本来就不是仓库里的文件
PLACEHOLDER_REFERENCES = {
    ("docs/EXTENDING.md", "hunt.py"),  # 虚构示例路线
    ("docs/QQ_NOTIFICATION.md", "get_qq_openid.py"),  # 教程中另存的用户示例脚本
    ("docs/wip/_TEMPLATE.md", "docs/wip/2026-11-08-arena-refresh.md"),
    ("tests/test_core_import_boundary.py", "core/sub/x.py"),  # 临时测试树
}
CATEGORY_DESC = {
    "workspace-external": "明确指向工作区外部的引用，非仓库路径",
    "link-label": "Markdown 链接显示文字，真实目标写在后面的 (...) 里",
    "placeholder": "泛指 / 教学占位 / 反例命名，本就不是文件",
    "historical-snapshot": "已标快照·存档·只供追溯的文档或小节（墓碑式引用）",
    "historical-frame": "一次性探针与历史现场帧名，脚本 / 帧不入库",
    "generated-artifact": "人工登记的生成工件，当前生产者仍有代码字面量或报告写入入口（不证明实际生成）",
    "historical-git-ref": "明确的 Git 历史版本引用，非现行文件指引（需按 Git 核实对象）",
}


def repo_inventory(repo: Path = REPO) -> frozenset[Path]:
    """只读取 Git 当前索引，不用本地残留、构建物或同名文件证明引用仍有效。"""
    output = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--cached"],
        check=True, capture_output=True,
    ).stdout
    return frozenset(repo / item.decode("utf-8") for item in output.split(b"\0") if item)


def code_symbols(paths: frozenset[Path]) -> set[str]:
    """取实际 Python 定义，覆盖根入口、Qt、打包及测试工具，不读源码注释示例。"""
    names: set[str] = set()
    for path in sorted(paths):
        if path.suffix != ".py" or not path.is_file():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        names.update(
            node.name for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        )
    return names


def resolve_path(token: str, doc: Path, paths: frozenset[Path]) -> Path | None:
    token = token.removeprefix("auto_game_unified/")
    if SOURCE_PATH_RE.fullmatch(token):
        # 显式仓库根路径不允许被另一层的同名路径救回。
        candidate = (REPO / token).resolve()
        return candidate if candidate in paths and candidate.is_file() else None
    candidates = [
        ROOT / token,
        REPO / token,
        TEMPLATE_ROOT / token,
        doc.parent / token,
        DOCS / token,
        REPO / "games" / "epic7" / token,
    ]
    for candidate in candidates:
        actual = candidate.resolve()
        if actual in paths and actual.is_file():
            return actual
    if "/" not in token:
        # 单文件名允许在版本控制的仓库中定位，显式带路径则不按文件名猜测。
        return next((path for path in sorted(paths) if path.name == token and path.is_file()), None)
    return None


def is_temp_probe(token: str) -> bool:
    """本地诊断和临时探针；只作人工提示，不凭日期/legacy/下划线猜历史。"""
    return token.startswith(("runtime_logs/", "runtime_diagnostics/"))


def _historical_reference(line: str, raw: str, section: str) -> bool:
    """历史措辞必须与该引用相关，不能让同一行其他现行指引一起获豁免。"""
    clauses = [clause for clause in re.split(r"[。；;|，,]", line) if raw in clause]
    # 同一片段同时包含现行指令时，宁可留下人工候选也不推断历史豁免。
    if not clauses or any(
        verb in clause for clause in clauses
        for verb in ("执行", "运行", "当前", "现行", "使用", "打开", "读取", "查看", "访问", "调用")
    ):
        return False
    return (all(any(word in clause for word in TOMBSTONE_WORDS) for clause in clauses)
            or any(mark in section for mark in SECTION_MARKERS))


# 这两个示例文件名由调用者指定，而不是硬编码在生成器中。
CLI_REPORT_ARTIFACTS = {
    "runtime_logs/vision_baseline.json", "runtime_logs/vision_shadow.json",
}


def _has_producer_reference(raw: str, producer: Path) -> bool:
    """核对人工登记仍有现行源码依据，不以生产者自己的 docstring 自证。"""
    name = raw.rsplit("/", 1)[-1]
    source = producer.read_text(encoding="utf-8")
    if producer.suffix != ".py":
        # 非 Python 生成器仅检查登记的字面引用确实存在；不冒充数据流分析。
        return any(name in line for line in source.splitlines()
                   if not line.lstrip().startswith(("#", "//", "*")))
    tree = ast.parse(source, filename=str(producer))
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
        and isinstance(node.body[0].value.value, str)
    }
    if raw in CLI_REPORT_ARTIFACTS:
        # 报告文件名任意，核对参数声明及对应报告路径的真实写入调用。
        return (
            any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_argument"
                and any(isinstance(arg, ast.Constant) and arg.value == "--report" for arg in node.args)
                for node in ast.walk(tree))
            and any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "write_text"
                    and isinstance(node.func.value, ast.Attribute)
                    and node.func.value.attr == "report"
                    and isinstance(node.func.value.value, ast.Name)
                    and node.func.value.value.id == "args" for node in ast.walk(tree))
        )
    return any(isinstance(node, ast.Constant) and isinstance(node.value, str)
               and id(node) not in docstrings
               and (node.value == name or node.value.endswith("/" + name))
               for node in ast.walk(tree))


def classify(rel: str, line: str, raw: str, section: str,
             paths: frozenset[Path]) -> str | None:
    """给明确的非仓库活路径分类；不能确认的缺失引用保留给人工检查。"""
    name = raw.rsplit("/", 1)[-1]
    if raw.startswith(WORKSPACE_PREFIXES):
        return "workspace-external"
    if f"[`{raw}`](" in line:
        return "link-label"
    if ((name.startswith(".") and len(name) <= 4) or "xxx" in name
            or "模板根/路线名" in raw or "时间戳_原因" in name
            or (rel, raw) in PLACEHOLDER_REFERENCES):
        return "placeholder"
    producer_key = raw.removeprefix("auto_game_unified/")
    producer = GENERATED_ARTIFACTS.get(producer_key)
    if producer is not None:
        source = REPO / producer
        if source in paths and source.is_file() and _has_producer_reference(producer_key, source):
            return "generated-artifact"
    if re.fullmatch(r"[0-9a-f]{7,40}:[^:]+", raw):
        return "historical-git-ref"
    if _historical_reference(line, raw, section):
        return "historical-frame" if is_temp_probe(raw) else "historical-snapshot"
    return None


def source_note_paths(source: Path) -> list[tuple[int, str, str]]:
    """真实注释/docstring 中的显式路径候选；不扫描业务字符串或日志文案。"""
    text = source.read_text(encoding="utf-8")
    note_lines: set[tuple[int, str]] = set()
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT:
            note_lines.add((token.start[0], token.string))
    tree = ast.parse(text, filename=str(source))
    lines = text.splitlines()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.body or not isinstance(node.body[0], ast.Expr):
            continue
        value = node.body[0].value
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            for lineno in range(value.lineno, (value.end_lineno or value.lineno) + 1):
                note_lines.add((lineno, lines[lineno - 1]))
    return [
        (lineno, line, match)
        for lineno, line in sorted(note_lines)
        for match in sorted(set(SOURCE_PATH_RE.findall(line)))
    ]


def main() -> None:
    only = None
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1]
    verbose = "--verbose" in sys.argv

    paths = repo_inventory()
    symbols = code_symbols(paths)
    unreviewed: list[tuple[str, int, str]] = []
    reviewed: list[tuple[str, str, int, str]] = []
    missing_symbols: list[tuple[str, int, str]] = []

    for doc in sorted(path for path in paths if path.suffix == ".md" and path.is_file()):
        rel = doc.relative_to(REPO).as_posix()
        section = ""
        for lineno, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
            if line.startswith("#"):
                section = line
            for token in re.findall(r"`([^`\n]+)`", line):
                raw = token.strip()
                if any(ch in raw for ch in ("{", "}", "<", ">", "*", " ", "…", "...")):
                    continue
                if raw.endswith(PATH_EXTS):
                    if resolve_path(raw, doc, paths) is not None:
                        continue
                    category = classify(rel, line, raw, section, paths)
                    if category is None:
                        unreviewed.append((rel, lineno, raw))
                    else:
                        reviewed.append((category, rel, lineno, raw))
                    continue
                match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_.]*)\(\)", raw)
                if match:
                    name = match.group(1).split(".")[-1]
                    if name in BUILTIN_SYMBOLS or name in symbols:
                        continue
                    # 决策中的概念、历史函数也需明确语境；不整份豁免。
                    if _historical_reference(line, raw, section):
                        continue
                    missing_symbols.append((rel, lineno, raw))


    if only in (None, "path"):
        for source in sorted(
            path for path in paths if path.suffix in (".py", ".spec") and path.is_file()
        ):
            rel = source.relative_to(REPO).as_posix()
            for lineno, line, raw in source_note_paths(source):
                if resolve_path(raw, source, paths) is not None:
                    continue
                category = classify(rel, line, raw, "", paths)
                if category is None:
                    unreviewed.append((rel, lineno, raw))
                else:
                    reviewed.append((category, rel, lineno, raw))
        unreviewed.sort()
        reviewed.sort(key=lambda item: item[1:])
    if only in (None, "path"):
        print(f"=== 待人工判断的路径漂移（{len(unreviewed)} 处，值得修）===")
        for rel, line, token in unreviewed:
            print(f"  {rel}:{line}  {token}")

        print(f"\n=== 已判定·合理保留（{len(reviewed)} 处，按类别）===")
        for category, desc in CATEGORY_DESC.items():
            count = sum(1 for item in reviewed if item[0] == category)
            if count:
                print(f"  {category:22s} {count:3d}  {desc}")
        if verbose:
            for category, rel, line, token in reviewed:
                print(f"    [{category}] {rel}:{line}  {token}")


    if only in (None, "symbol"):
        print(f"\n=== 引用不存在的函数/类（{len(missing_symbols)} 处）===")
        for rel, line, token in missing_symbols:
            print(f"  {rel}:{line}  {token}")


if __name__ == "__main__":
    main()
