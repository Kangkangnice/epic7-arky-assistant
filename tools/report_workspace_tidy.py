"""扫描仓库父目录并生成 docs/WORKSPACE_TIDY.md 候选清单。

只读取待清点文件，不删除、移动或改名；分类不是清理授权。
报告路径和数量以本次扫描为准，引用、备份价值及是否清理须人工确认。
从仓库父目录运行 python -m auto_game_unified.tools.report_workspace_tidy。
"""

from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[1]
WORKSPACE_DIR = PACKAGE_DIR.parent
ROOT = str(WORKSPACE_DIR)
REPO = PACKAGE_DIR.name
REPO_TEMPLATES = str(PACKAGE_DIR / "games" / "epic7" / "templates")
OUT = str(PACKAGE_DIR / "docs" / "WORKSPACE_TIDY.md")


def md5(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.md5(fh.read()).hexdigest()


def size_text(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1024 / 1024:.1f} MB"


def mtime(path: str) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(os.path.getmtime(path)))


def classify(name: str) -> str:
    """把根目录文件归到清理类别。返回类别名。"""
    if name.startswith(("_ocr", "_fix", "_t__", "_crop", "_debug")):
        return "A1"
    if name.startswith("_") and name.endswith(".py"):
        return "A2"
    if name.startswith("_") and name.endswith((".txt", ".tsv")):
        return "A3"
    if name.startswith("_") and name.endswith(".png"):
        return "A4"
    if name.startswith("_") and name.endswith(".ps1"):
        return "A5"
    if name.startswith("_"):
        return "A6"
    if name.startswith(("tmp_",)) or name in {
        "run_final.py",
        "run_fix.py",
        "run_ocr.py",
        "run_ocr2.py",
        "analyze_assist_auto.py",
        "write_ps1.py",
        ".py",
    }:
        return "C"
    if name.endswith(".md"):
        return "E"
    if (
        name.startswith(("pc_", "roi_"))
        or name in {"current_state.png", "temp_screenshot.png", "hi_strip.png"}
        or name.endswith(".png")
    ):
        return "B"
    return "F"


CATEGORY_META = {
    "A1": ("OCR / 模板调参中间图候选", "按命名归类；可再生性及引用情况须核对"),
    "A2": ("探针脚本（`_*.py`）", "按命名归类；不能据此认定一次性或已被正式实现替代"),
    "A3": ("探针输出文本（`_*.txt` / `_*.tsv`）", "探针脚本的 stdout 落盘"),
    "A4": ("其他临时图（`_*.png`）", "裁剪/标注用的中间图"),
    "A5": ("临时 PowerShell 脚本（`_*.ps1`）", "调用 Windows OCR 的临时脚本"),
    "A6": ("其他下划线文件", "以 `_` 开头的杂项"),
    "B": ("顶层截图与 ROI 切片", "模拟器/PC 客户端整屏截图与局部切片，体积占大头"),
    "C": ("根目录散落脚本", "按名称识别的脚本候选；核对职责及引用后再决定位置"),
    "E": ("根目录文档", "核对是否属于现行文档、交接或独立资料"),
    "F": ("未归类", "需人工看一眼"),
}

DIR_NOTES = {
    ".workbuddy": (
        "⛔ 绝对不要删",
        "WorkBuddy 的项目数据与记忆目录（memory/、skills/ 等）。删掉会丢项目长期记忆与技能，"
        "它不是缓存。",
    ),
    ".tools": (
        "本地工具环境（保留）",
        "adb 等本地工具链，不应按缓存处理。",
    ),
    ".trae": ("IDE 配置", "外部 IDE 工程配置，是否保留由维护者确认。"),
    ".pytest_cache": ("pytest 缓存", "通常可再生；确认无其他内容后再处理。"),
    "_walk": ("待确认", "检查本次文件数及实际用途，不能仅凭目录名判空。"),
    "docs": ("工作区文档", "核对内容及归属，不把仓库外文档视为可直接删除。"),
    "runtime_logs": (
        "工作区临时输出候选",
        "文件数见本次扫描；核对脚本、诊断帧与引用。仓库运行日志路径见实际仓库根。",
    ),
    "templates_backup_20260829_1854": (
        "模板备份",
        "核对版本差异和回退价值，不能按旧文件数量判断。",
    ),
    "templates_用户修改版_20260829": (
        "手工模板候选",
        "与仓库和备份的关系见本次逐文件比较。",
    ),
    "tools": ("工作区工具", "检查本次工具清单、职责与依赖，不能整批删除。"),
}


def collect() -> dict[str, list[tuple[str, int, str]]]:
    buckets: dict[str, list[tuple[str, int, str]]] = {}
    for name in sorted(os.listdir(ROOT)):
        path = os.path.join(ROOT, name)
        if not os.path.isfile(path):
            continue
        buckets.setdefault(classify(name), []).append(
            (name, os.path.getsize(path), mtime(path))
        )
    return buckets


def dir_table() -> list[tuple[str, str, int, int]]:
    rows = []
    for name in sorted(os.listdir(ROOT)):
        path = os.path.join(ROOT, name)
        if not os.path.isdir(path) or name == REPO:
            continue
        count = total = 0
        for cur, _dirs, files in os.walk(path):
            for fname in files:
                try:
                    total += os.path.getsize(os.path.join(cur, fname))
                    count += 1
                except OSError:
                    pass
        rows.append((name, path, count, total))
    return rows


def compare_user_templates() -> list[tuple[str, str, str]]:
    """用户修改版 vs 仓库 vs 备份，逐文件给结论。"""
    user = os.path.join(ROOT, "templates_用户修改版_20260829")
    bak = os.path.join(ROOT, "templates_backup_20260829_1854")
    rows = []
    if not os.path.isdir(user):
        return rows
    for cur, _dirs, files in os.walk(user):
        for fname in sorted(files):
            path = os.path.join(cur, fname)
            rel = os.path.relpath(path, user).replace("\\", "/")
            repo_path = os.path.join(REPO_TEMPLATES, rel.replace("/", os.sep))
            bak_path = os.path.join(bak, rel.replace("/", os.sep))
            same_bak = (
                "是"
                if os.path.exists(bak_path) and md5(path) == md5(bak_path)
                else "否"
            )
            if not os.path.exists(repo_path):
                repo_state = "仓库缺此图"
            elif md5(path) == md5(repo_path):
                repo_state = "一致"
            else:
                repo_state = "不一致"
            rows.append((rel, repo_state, same_bak))
    return rows


def tools_listing() -> list[tuple[str, str, str]]:
    out = []
    tool_dir = os.path.join(ROOT, "tools")
    if not os.path.isdir(tool_dir):
        return out
    for name in sorted(os.listdir(tool_dir)):
        path = os.path.join(tool_dir, name)
        if os.path.isdir(path):
            out.append((name, "<dir>", ""))
        else:
            out.append((name, size_text(os.path.getsize(path)), mtime(path)))
    return out


def render() -> str:
    buckets = collect()
    lines: list[str] = []
    add = lines.append

    total_files = sum(len(v) for v in buckets.values())
    total_bytes = sum(s for v in buckets.values() for _n, s, _m in v)

    add("# 工作区根目录待清理清单")
    add("")
    add("> 本文件由 `tools/report_workspace_tidy.py` 生成，**只读扫描，没有删除或移动任何文件**。")
    add("")
    add(f"- 扫描目录：`{ROOT}`（工作区根）")
    add(f"- 根目录文件：**{total_files} 个，合计 {size_text(total_bytes)}**")
    add("- 根目录子目录：见「子目录」一节")
    add(f"- 生成时间：{time.strftime('%Y-%m-%d %H:%M')}")
    add("")
    add("## 先说一句要紧的")
    add("")
    add(f"扫描目标为仓库目录 `{REPO}` 的父目录，仓库外文件不能假定受本仓库 Git 保护。")
    add("本清单仅清点候选，不执行清理，也不证明文件没有其他备份。")
    add("")
    add("工作区中的 **`.workbuddy/`** 属于项目数据与技能环境，不作为清理候选。")
    add("保留此目录及相关本地工具环境。")
    add("")
    add("## 风险分级")
    add("")
    add("| 级别 | 对象 | 数量 | 说明 | 建议 |")
    add("| --- | --- | --- | --- | --- |")
    add(
        "| **需核对引用** | 根目录 `_*` 探针脚本与输出（类别 A1–A6） | "
        f"{sum(len(buckets.get(k, [])) for k in ('A1','A2','A3','A4','A5','A6'))} | "
        "按命名归类，未扫描实际引用 | 先核对引用、可再生性和独立价值 |"
    )
    root_logs_files = 0
    root_logs_dir = os.path.join(ROOT, "runtime_logs")
    if os.path.isdir(root_logs_dir):
        for _dirpath, _dirnames, _filenames in os.walk(root_logs_dir):
            root_logs_files += len(_filenames)
    add(
        "| **需核对** | 工作区根 `runtime_logs` 文件 | "
        f"{root_logs_files} | 本次递归扫描计数，未区分截图、脚本或其他输出 | "
        "检查内容及引用后再决定 |"
    )
    add(
        "| **L1 需你确认** | `templates_用户修改版_20260829` | 见比较明细 | "
        "以本次逐文件对比为准 | 先看图及证据再决定 |"
    )
    add(
        "| **L2 需你确认** | `templates_backup_20260829_1854` | 见子目录 | 备份价值须核对 | 保留至确认回退依据 |"
    )
    add(
        "| **L3 需核对职责** | 根 `tools/` | 见工具明细 | 可能包含可复用工具 | 核对现行调用方及路径 |"
    )
    add(
        "| **L4 需你确认** | 顶层截图与 ROI 切片（类别 B）、根目录散落脚本（类别 C） | "
        f"{len(buckets.get('B', [])) + len(buckets.get('C', []))} | "
        "命名归类候选 | 核对用途及引用 |"
    )
    add("")
    add("## 根目录 `_*` 探针与输出的处理原则")
    add("")
    add("名称、Git 忽略状态或文件年龄均不证明可删除；本报告没有自动核验引用。")
    add("清理前检查代码、测试、文档、独立工具价值及可恢复性；保留仍有用的证据和脚本。")
    add("")

    add("## L1：用户修改版模板逐文件对比")
    add("")
    add("只比较本次发现的文件内容；同名不代表相同，不同也不代表废弃或更优。")
    add("目录缺失或没有文件时明细为空。未验收的模板不得据此直接覆盖仓库素材。")
    add("")
    add("| 相对路径 | 与仓库 | 与备份 |")
    add("| --- | --- | --- |")
    for rel, repo_state, same_bak in compare_user_templates():
        add(f"| `{rel}` | {repo_state} | {same_bak} |")
    add("")

    add("## L3：根 `tools/` 里有什么")
    add("")
    add("| 文件 | 体积 | 时间 |")
    add("| --- | --- | --- |")
    for name, size, mtime_text in tools_listing():
        add(f"| `{name}` | {size} | {mtime_text} |")
    add("")
    add("以上是本次实际列出的工具，不代表已核对功能、引用或是否存在仓内等价实现。")
    add("迁移或删除须先核实职责、调用方及相对路径；本报告不执行这些操作。")
    add("")

    add("## 子目录")
    add("")
    add("| 目录 | 文件数 | 体积 | 性质 | 说明 |")
    add("| --- | --- | --- | --- | --- |")
    for name, _path, count, total in dir_table():
        kind, note = DIR_NOTES.get(name, ("待确认", "未归类，需人工判断"))
        add(f"| `{name}` | {count} | {size_text(total)} | {kind} | {note} |")
    add("")

    add("## 根目录文件明细")
    add("")
    for key in ("A1", "A2", "A3", "A4", "A5", "A6", "B", "C", "E", "F"):
        items = buckets.get(key, [])
        if not items:
            continue
        title, note = CATEGORY_META[key]
        add(f"### {key} · {title}（{len(items)} 个，{size_text(sum(s for _n, s, _m in items))}）")
        add("")
        add(note)
        add("")
        add("| 文件 | 体积 | 时间 |")
        add("| --- | --- | --- |")
        for name, size, mtime_text in items:
            add(f"| `{name}` | {size_text(size)} | {mtime_text} |")
        add("")

    add("## 确认后建议怎么清")
    add("")
    add("按项目里「先备份、再分批、走回收站」的习惯：")
    add("")
    add("1. 先整目录复制一份备份，确认备份可读；")
    add("2. 只处理你确认过的类别，每批不超过 10 个文件；")
    add("3. 走回收站而不是直接删；")
    add("4. 每批核对仓库 git status，并按实际受影响范围回归；必要时全量测试。")
    add("")
    add("## 本次没有做的事")
    add("")
    add("- 没有删除、移动、重命名任何文件；")
    add("- 没有改动 `templates_用户修改版_20260829` 与 `templates_backup_20260829_1854`；")
    add("- 没有把根 `tools/` 搬进仓库（搬动会影响脚本里的相对路径，需要单独一轮改）。")
    add("")

    return "\n".join(lines)


def main() -> int:
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render())
    print(f"已写出 {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
