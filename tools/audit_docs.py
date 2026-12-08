"""只读文档引用体检，不是提交门禁。

检查反引号文件路径及函数/类名，报告无法解析的候选。
单文件名允许仓内同名搜索；临时产物、运行诊断、决策记录、工作区外引用、
链接显示文字、占位符、明确历史证据及省略分层前缀的引用按分类规则处理。
活引用必须指向当前真实文件或符号；历史证据不得冒充现行指引。
分类不是全量语义验收，无法确定的候选保留给人工判断，不以清零报告为目标。

用法（仓库父目录）：
    python -m auto_game_unified.tools.audit_docs
    python -m auto_game_unified.tools.audit_docs --only path
    python -m auto_game_unified.tools.audit_docs --verbose
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ROOT = REPO.parent
DOCS = REPO / "docs"

CODE_ROOTS = [REPO / "games", REPO / "core", REPO / "desktop", REPO / "tools", REPO / "tests"]
TEMPLATE_ROOT = REPO / "games" / "epic7" / "templates"
# 工作区外、但文档里有意引用的两个根（仓内解析不到，不该算漂移）
WORKSPACE_ROOTS = (ROOT / ".workbuddy" / "memory", ROOT / ".reverse")

PATH_EXTS = (".py", ".png", ".md", ".json", ".iss", ".spec")
DIAGNOSTIC_ARTIFACTS = {"evidence.json", "screen.png", "source.png", "target.png", "current.png"}
# 内置 / 标准库 / 教学占位，不当项目符号
BUILTIN_SYMBOLS = {"super", "zip", "print", "len", "open", "time", "get", "format"}

# 不设整份文档历史豁免；仅按明确同行词或小节标题分类。
HISTORICAL_DOCS: frozenset[str] = frozenset()
SECTION_MARKERS = ("存档", "快照", "只供追溯", "施工记录", "仅留")
# 同行出现这些词 ⇒ 讲已删掉的东西、或拿错误路径当反例，不是活引用
TOMBSTONE_WORDS = (
    "已删除", "已作废", "已废弃", "已清掉", "已移除", "已删", "一并删除", "整套已删除",
    "别照着", "别去找", "不要另开", "不要再", "刻意不存在", "（文件不存在）", "读不到",
    "传错", "写错目录", "曾经", "当时", "快照", "旧名", "历史做法", "已随", "整体删除",
)
# 这些前缀本身就是「工作区外」的意思，不必靠同名文件碰运气
WORKSPACE_PREFIXES = ("topics/", ".workbuddy/", ".reverse/", "e7lua/", "e7out/", "reatest/")
# 教学占位 / 反例命名：本来就不是仓库里的文件
PLACEHOLDER_TOKENS = {
    "hunt.py",                              # EXTENDING 里虚构的示例路线
    "live_verification_v2.md",              # 「不要另开第二份」的反例名
    "实机验证新方案.md",
    "docs/wip/2026-11-08-arena-refresh.md",  # wip 模板里的示例文件名
    "sanctuary_title.png",                  # 文档明说「刻意不存在」
    "maintenance/fodder.md",                # 文档明说「别去找」
}
CATEGORY_DESC = {
    "workspace-external": "工作区外引用：.workbuddy/memory/ 与 .reverse/ 反编译产物",
    "link-label": "Markdown 链接显示文字，真实目标写在后面的 (...) 里",
    "placeholder": "泛指 / 教学占位 / 反例命名，本就不是文件",
    "historical-snapshot": "已标快照·存档·只供追溯的文档或小节（墓碑式引用）",
    "historical-frame": "一次性探针与历史现场帧名，脚本 / 帧不入库",
    "layered-path": "文件真实存在，只是省略 pc/ 或 tests/fixtures/ 等前缀",
}


def code_symbols() -> set[str]:
    names: set[str] = set()
    pattern = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)", re.M)
    for base in CODE_ROOTS:
        for path in base.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            try:
                names.update(pattern.findall(path.read_text(encoding="utf-8", errors="ignore")))
            except OSError:
                continue
    return names


def repo_names() -> set[str]:
    """全仓文件名集合（排除构建产物）——用于认「路径简写」。"""
    names: set[str] = set()
    for path in REPO.rglob("*"):
        if not path.is_file():
            continue
        text = path.as_posix()
        if "packaging/dist" in text or "__pycache__" in text:
            continue
        names.add(path.name)
    return names


def workspace_names() -> set[str]:
    """只收明确引用的工作区外文件名，避免递归第三方目录造成同名误判。"""
    names: set[str] = set()
    memory = ROOT / ".workbuddy" / "memory"
    topics = memory / "topics"
    if topics.is_dir():
        names.update(path.name for path in topics.glob("*.md"))
    if memory.is_dir():
        names.update(path.name for path in memory.glob("*.md"))
    reverse = ROOT / ".reverse"
    if reverse.is_dir():
        names.update(path.name for path in reverse.glob("*") if path.is_file())
    return names


def resolve_path(token: str, doc: Path) -> Path | None:
    candidates = [
        ROOT / token,
        REPO / token,
        TEMPLATE_ROOT / token,
        doc.parent / token,
        DOCS / token,
        REPO / "games" / "epic7" / token,
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    if "/" not in token:
        for base in (TEMPLATE_ROOT, REPO / "tests", REPO / "tools", REPO / "games",
                     REPO / "desktop", REPO / "desktop_qt", REPO / "packaging"):
            if not base.is_dir():
                continue
            if next(base.rglob(token), None) is not None:
                return base
    return None


HISTORICAL_FRAME = re.compile(r"^\d{8}_\d{4,6}")
# 现场帧名：03_ / 04_ / 05_ 序列帧、_tpl_ / _probe_ 前缀、日期戳、legacy、分辨率名
FRAME_NAME = re.compile(r"^\d{2}_|^_(?:tpl|probe)_|20\d{6}|legacy|\d{3,4}x\d{3,4}", re.I)


def is_temp_probe(token: str) -> bool:
    """临时资源：不入库 / 会被轮转删掉，文档提到它只是记录「当时那张图叫什么」。"""
    name = token.rsplit("/", 1)[-1]
    if token.startswith("runtime_logs/") or token.startswith("runtime_diagnostics/"):
        return True
    if name.startswith("_") and name.endswith(".py"):
        return True
    if HISTORICAL_FRAME.match(name) or FRAME_NAME.search(name):
        return True
    return False


def classify(rel: str, line: str, raw: str, section: str,
             names: set[str], external: set[str]) -> str | None:
    """给一处「解析不到」的引用打判定标签；返回 None = 拿不准，留给人看。

    顺序有意义：先认「本来就不是仓内路径」的，再认历史引用，最后才认路径简写，
    免得把 ``templates/world_boss/world_boss/...`` 这种**故意写错**的示例
    误归成「文件存在、只是省了前缀」。
    """
    name = raw.rsplit("/", 1)[-1]
    if raw.startswith(WORKSPACE_PREFIXES) or name in external:
        return "workspace-external"
    if f"[`{raw}`](" in line:
        return "link-label"
    if ((name.startswith(".") and len(name) <= 4) or "xxx" in name
            or "模板根/路线名" in raw or "时间戳_原因" in name
            or raw in PLACEHOLDER_TOKENS):
        return "placeholder"
    if (rel in HISTORICAL_DOCS or any(mark in section for mark in SECTION_MARKERS)
            or any(word in line for word in TOMBSTONE_WORDS)):
        return "historical-snapshot"
    if is_temp_probe(raw):
        return "historical-frame"
    if name in names:
        return "layered-path"
    return None


def main() -> None:
    only = None
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1]
    verbose = "--verbose" in sys.argv

    symbols = code_symbols()
    names = repo_names()
    external = workspace_names()
    unreviewed: list[tuple[str, int, str]] = []
    reviewed: list[tuple[str, str, int, str]] = []
    temp_refs: list[tuple[str, int, str]] = []
    missing_symbols: list[tuple[str, int, str]] = []

    for doc in sorted(DOCS.rglob("*.md")):
        rel = doc.relative_to(REPO).as_posix()
        section = ""
        for lineno, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
            if line.startswith("#"):
                section = line
            for token in re.findall(r"`([^`\n]+)`", line):
                raw = token.strip()
                if any(ch in raw for ch in ("{", "}", "<", ">", "*", " ", "…", "...")):
                    continue
                if raw in DIAGNOSTIC_ARTIFACTS:
                    continue
                if raw.endswith(PATH_EXTS):
                    if resolve_path(raw, doc) is not None:
                        continue
                    if is_temp_probe(raw):
                        temp_refs.append((rel, lineno, raw))
                        continue
                    category = classify(rel, line, raw, section, names, external)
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
                    if rel.startswith("docs/decisions/"):
                        continue
                    missing_symbols.append((rel, lineno, raw))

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

        print(f"\n=== 临时探针引用（{len(temp_refs)} 处，`runtime_logs/` 不入库、不追改）===")
        for rel, line, token in temp_refs[:10]:
            print(f"  {rel}:{line}  {token}")
        if len(temp_refs) > 10:
            print(f"  …另有 {len(temp_refs) - 10} 处")

    if only in (None, "symbol"):
        print(f"\n=== 引用不存在的函数/类（{len(missing_symbols)} 处）===")
        for rel, line, token in missing_symbols:
            print(f"  {rel}:{line}  {token}")


if __name__ == "__main__":
    main()
