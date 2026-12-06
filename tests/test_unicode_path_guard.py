"""图片/文本文件接口的静态护栏：别再把「按 ANSI 路径打开文件」的写法引回来。

## 为什么需要静态护栏

``cv2.imread`` / ``cv2.imwrite`` 在 Windows 上用 ANSI 窄字符路径打开文件：路径含
中文时**静默失败**（返回 None/False，不抛错），调用方只能看到「截图保存失败」
「读不出图」这种被盖住的假象。这类回归不会让任何业务用例变红（CI 路径是英文），
只有在中文用户名 / 中文安装目录的机器上才发作 —— 2026-12-06 线上就是这种情况。

所以约束必须在**静态**层面成立，而不是靠一次实测。

## 规则

1. ``cv2.imread`` / ``cv2.imwrite`` 只允许出现在白名单里（目前只有
   ``core/matcher.py::load_template`` 的 ASCII 快路径，理由见常量注释）。
   非 ASCII 路径一律走 ``core/image_io.py``（``np.fromfile`` + ``imdecode`` /
   ``imencode`` + ``write_bytes``）。
2. 文本模式的 ``open()`` / ``Path.read_text()`` / ``Path.write_text()`` 必须显式写
   ``encoding=``：默认编码取系统 ANSI 代码页，中文机器上是 GBK，写 UTF-8 的
   JSON 再按 UTF-8 读会直接抛 ``UnicodeDecodeError``。
3. ``tests/`` 里的 ``cv2.imread`` 豁免，但**前提**是 ``conftest.py`` 把它换成了
   走 ``core/image_io.py`` 的夹具缓存 —— 最后一条用例守着这个前提，前提没了豁免
   也就不成立。
"""

from __future__ import annotations

import ast
from functools import lru_cache
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]

#: 不是生产/工具代码的目录：构建产物、缓存、实跑与一次性探针留下的临时脚本
#: （``.workbuddy/`` 与 ``runtime_logs/`` 都在 .gitignore 里，不随仓库分发）。
SKIP_DIRS = {
    "__pycache__",
    ".venv",
    ".git",
    ".workbuddy",
    "build",
    "dist",
    ".mypy_cache",
    ".ruff_cache",
    "runtime_logs",
    "runtime_diagnostics",
    "accounts",
    "reports",
    "diagnostics",
    "docs",
}

#: 图片文件接口的唯一豁免：matcher 的 ASCII 快路径。
#: 为什么留：ASCII 路径上 ``cv2.imread`` 更快，而且读不到时不会多打一行 OpenCV
#: WARN；非 ASCII 路径已经由同一个函数里的 ``_imdecode_bytes`` 覆盖
#: （``isascii()`` 判断就在旁边）。
IMAGE_IO_ALLOWLIST = {
    ("core/matcher.py", "load_template"): "只在 os.fspath(path).isascii() 为真时走 cv2.imread",
}

#: 这些接收者的 ``open`` 不是在打开文本文件（PIL、Qt 控件、夹具缓存自己），
#: 不该按文本编码的规则要求 ``encoding=``。
NON_FILE_OPEN_RECEIVERS = {
    "Image",
    "self",
    "cache",
    "fixture_image_cache",
    "sys",
    "io",
    "os",
    "socket",
    "urllib",
}

#: ``open`` 的模式串允许出现的字符；带 ``b`` 的是二进制打开，与文本编码无关。
MODE_CHARS = set("rwxabt+U")


def _python_files():
    for path in sorted(PACKAGE.rglob("*.py")):
        relative = path.relative_to(PACKAGE)
        if any(part in SKIP_DIRS for part in relative.parts):
            continue
        yield path, relative.as_posix()


def _dotted(node: ast.AST) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return ""


def _receiver_base(node: ast.AST) -> str:
    while isinstance(node, ast.Attribute):
        node = node.value
    if isinstance(node, ast.Call):
        return _dotted(node.func).split(".")[-1]
    if isinstance(node, ast.Name):
        return node.id
    return ""


def _mode_of(node: ast.Call) -> str:
    """取出 ``open`` 的模式串（``open(p, "w")`` 与 ``path.open("w")`` 两种写法）。"""
    candidates = list(node.args[:2])
    for keyword in node.keywords:
        if keyword.arg == "mode":
            candidates.append(keyword.value)
    for candidate in candidates:
        if not isinstance(candidate, ast.Constant) or not isinstance(candidate.value, str):
            continue
        value = candidate.value
        if value and set(value) <= MODE_CHARS:
            return value
    return ""


class _FileIOCalls(ast.NodeVisitor):
    """收集「图片文件接口」与「缺 encoding 的文本接口」两类调用点。"""

    def __init__(self, source: str) -> None:
        self.lines = source.splitlines()
        self.functions: list[str] = []
        self.image_calls: list[tuple[str, int, str, str]] = []
        self.text_calls: list[tuple[int, str]] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.functions.append(node.name)
        self.generic_visit(node)
        self.functions.pop()

    visit_AsyncFunctionDef = visit_FunctionDef  # type: ignore[assignment]

    def _line_of(self, node: ast.AST) -> str:
        return self.lines[node.lineno - 1].strip() if node.lineno <= len(self.lines) else ""

    def visit_Call(self, node: ast.Call) -> None:
        name = _dotted(node.func)
        if name in {"cv2.imread", "cv2.imwrite"}:
            scope = self.functions[-1] if self.functions else "<module>"
            self.image_calls.append((scope, node.lineno, name, self._line_of(node)))
        attribute = getattr(node.func, "attr", None)
        if attribute in {"open", "read_text", "write_text"}:
            self._check_text_call(node, attribute)
        self.generic_visit(node)

    def _check_text_call(self, node: ast.Call, attribute: str) -> None:
        if any(keyword.arg == "encoding" for keyword in node.keywords):
            return
        if attribute in {"read_text", "write_text"}:
            self.text_calls.append((node.lineno, self._line_of(node)))
            return
        if "b" in _mode_of(node):
            return
        if _receiver_base(node.func) in NON_FILE_OPEN_RECEIVERS:
            return
        self.text_calls.append((node.lineno, self._line_of(node)))


@lru_cache(maxsize=1)
def _scan():
    """扫一遍全仓库，返回 (图片接口调用, 缺 encoding 的文本调用)。"""
    image_calls: list[tuple[str, str, int, str, str]] = []
    text_calls: list[tuple[str, int, str]] = []
    for path, relative in _python_files():
        source = path.read_text(encoding="utf-8")
        visitor = _FileIOCalls(source)
        visitor.visit(ast.parse(source, filename=str(path)))
        image_calls.extend(
            (relative, scope, line, name, text)
            for scope, line, name, text in visitor.image_calls
        )
        text_calls.extend((relative, line, text) for line, text in visitor.text_calls)
    return tuple(image_calls), tuple(text_calls)


def _image_offenders(image_calls):
    offenders = []
    for relative, scope, line, name, text in image_calls:
        if relative.startswith("tests/") and name == "cv2.imread":
            # 测试里的读图由 conftest 换成走 core/image_io.py 的夹具缓存，
            # 前提由 test_opencv_reads_in_tests_stay_behind_the_safe_cache 守着。
            continue
        if (relative, scope) in IMAGE_IO_ALLOWLIST:
            continue
        offenders.append(f"{relative}:{line} 在 {scope}() 里调用了 {name} :: {text}")
    return offenders


def test_no_opencv_file_path_io_outside_the_documented_allowlist():
    image_calls, _ = _scan()
    offenders = _image_offenders(image_calls)
    assert not offenders, (
        "图片读写必须走 core/image_io.py（np.fromfile+imdecode / imencode+write_bytes）："
        "非 ASCII 路径下 cv2.imread/imwrite 只返回 None/False、不抛错。\n"
        + "\n".join(offenders)
    )


def test_every_image_io_allowlist_entry_is_still_needed():
    """白名单不能变成「以前写过就永久豁免」：用不上了就要删掉。"""
    image_calls, _ = _scan()
    used = {(relative, scope) for relative, scope, _line, _name, _text in image_calls}
    stale = sorted(set(IMAGE_IO_ALLOWLIST) - used)
    assert not stale, f"白名单已过期，请删除：{stale}"


def test_ascii_fast_path_is_still_guarded_by_isascii():
    """豁免的前提是「只有 ASCII 才走 imread」，这条前提必须写在代码里。"""
    source = (PACKAGE / "core" / "matcher.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef) and node.name == "load_template":
            assert "isascii()" in ast.get_source_segment(source, node), (
                "load_template 的快路径丢了 isascii 判断"
            )
            return
    raise AssertionError("core/matcher.py 里找不到 load_template")


def test_text_files_always_declare_their_encoding():
    _, text_calls = _scan()
    offenders = "\n".join(f"{path}:{line}  {text}" for path, line, text in text_calls)
    assert not text_calls, (
        "文本读写必须显式写 encoding=：默认编码取系统 ANSI 代码页，"
        "中文机器上是 GBK，UTF-8 与它互读会抛 UnicodeDecodeError。\n" + offenders
    )


def test_opencv_reads_in_tests_stay_behind_the_safe_cache():
    """``tests/`` 的 ``cv2.imread`` 豁免依赖 conftest 的替换，前提没了豁免也不成立。"""
    conftest = (PACKAGE / "tests" / "conftest.py").read_text(encoding="utf-8")
    cache = (PACKAGE / "tests" / "fixture_images.py").read_text(encoding="utf-8")
    assert "cv2.imread = fixture_image_cache.imread" in conftest, (
        "conftest 不再替换 cv2.imread：测试里的读图会退回 OpenCV 的 ANSI 路径实现"
    )
    assert "_IMREAD = imread" in cache, (
        "夹具缓存的底层读图不是 core/image_io.py：非 ASCII 夹具目录会读成 None"
    )
