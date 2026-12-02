"""模板路径解析。正常运行的 PC 与模拟器从同一共享目录取图。

PC 保留窗口后端身份，识别模块仍可处理两端的渲染与布局差异。
离线回放旧流程时可以直接构造 ``TemplateDir``，按历史规则读取 ``pc/`` 素材。

为什么要一个包装类而不是纯函数
------------------------------
全仓有 132 处 `load_template(str(template_dir / "x.png"))`，而 `template_dir`
是各工厂的**局部变量**。有了 `TemplateDir`，工厂入口只要重绑一行，
底下那 132 处一行都不用改。

⚠️ 三个必须保留的语义（踩过的坑）：
- `.name` / `.parent` 必须还原到**原目录**而不是 `pc/` 子目录 ——
  `pre_battle.py` 靠 `template_dir.name in {"story", "repeat", "expedition"}`
  判断路线，一旦 `.name` 变成 `"pc"` 业务就错了。
- `/` 的结果如果是目录，要继续返回 `TemplateDir`，否则
  `hero = template_root / "hero"` 之后再 `/ "x.png"` 会丢掉覆盖能力。
- **目录本身不做覆盖跳转**，只有叶子图片才查 `pc/`。否则
  `root/pc/hero/` 存在时，`root / "hero" / "x.png"` 的回落目标会变成
  `root/pc/hero/x.png`（而共享图在 `root/hero/x.png`），「没放 PC 图就用共享图」
  这条约定会被悄悄破坏 —— 2026-09-28 写离线用例时实测到的。
"""

from __future__ import annotations

from pathlib import Path

# 历史 PC 专属图的子目录名。
PC_SUBDIR = "pc"


class TemplateDir:
    """保留窗口后端和共享素材策略的模板目录包装。

    除了 ``/`` 之外的所有属性（``.name``、``.parent``、``.is_dir()``、``str()``…）
    一律还原到**原目录**，保证它对所有既有代码表现得像一个普通 ``Path``。
    """

    __slots__ = ("_base", "_backend", "_shared_only")

    def __init__(self, base, backend: str = "emulator", *, shared_only: bool = False) -> None:
        # 防止 base 已经是 TemplateDir 时 ``Path(base)`` 触发未初始化的 __getattr__。
        source = base.base if isinstance(base, TemplateDir) else base
        self._base = Path(source)
        self._backend = backend
        self._shared_only = shared_only or (
            isinstance(base, TemplateDir) and base.shared_only
        )

    @property
    def base(self) -> Path:
        """被包装的原始目录（不含 ``pc/`` 覆盖）。"""
        return self._base

    @property
    def backend(self) -> str:
        return self._backend

    @property
    def shared_only(self) -> bool:
        return self._shared_only

    def __truediv__(self, name):
        # ⚠️ 目录**不切换**，只有叶子（图片文件）才走覆盖。
        # 早期版本会把 ``root / "hero"`` 解析成 ``root/pc/hero``（当那个目录存在时），
        # 结果再往下取 ``rating_sss.png`` 时，回落目标变成了
        # ``root/pc/hero/rating_sss.png`` —— 图只存在于 ``root/hero/`` 下，
        # 于是「没放 PC 图就用共享图」这条最基本的约定被悄悄破坏。
        # 正确做法是**始终记住共享路径**，每一步都在共享路径上找 ``pc/`` 同名图。
        target = self._base / name
        if self._shared_only and PC_SUBDIR in (part.casefold() for part in Path(name).parts):
            raise FileNotFoundError(f"PC 运行只使用共享素材，无法读取覆盖图：{target}")
        if self._backend == "pc" and not self._shared_only:
            candidate = self._base / PC_SUBDIR / name
            if candidate.is_file():
                return candidate
        if target.is_dir():
            return TemplateDir(target, self._backend, shared_only=self._shared_only)
        return target

    def __getattr__(self, item: str):
        # 私有属性不代理：否则 ``_base`` 尚未赋值时会无限递归。
        if item.startswith("_"):
            raise AttributeError(item)
        value = getattr(self._base, item)
        # ``.parent`` 必须继续带覆盖能力：狗粮 / 世界首领战 / 战前页都会
        # ``template_dir.parent`` 之后再往下拼子目录，退回纯 Path 就把覆盖断掉了。
        if item == "parent":
            return TemplateDir(value, self._backend, shared_only=self._shared_only)
        return value

    def __fspath__(self) -> str:
        return str(self._base)

    def __str__(self) -> str:
        return str(self._base)

    def __repr__(self) -> str:
        return f"TemplateDir({self._base!s}, backend={self._backend!r})"

    def __eq__(self, other) -> bool:
        if isinstance(other, TemplateDir):
            return (
                self._base == other._base
                and self._backend == other._backend
                and self._shared_only == other._shared_only
            )
        try:
            return self._base == Path(other)
        except TypeError:
            return NotImplemented

    def __hash__(self) -> int:
        return hash(self._base)


def is_template_root(value) -> bool:
    """``True`` = 这是**模板目录**（要现场 build 模板），不是已经 build 好的模板对象。

    ⚠️ 四个状态机（远征 / 世界首领战 / 骑士团捐赠 / 迷宫强化石）的构造函数同时接受
    「目录」和「已建好的模板对象」，靠 ``isinstance(templates, Path)`` 区分。
    ``TemplateDir`` **不是** ``Path`` 子类 —— 刻意不继承：``Path`` 的实例一律由
    ``_from_parts`` 经 ``object.__new__`` 造出来，子类很难安全地带上自己的状态。
    ⇒ 这里显式认两种，业务代码不用知道 ``pc/`` 的存在。

    实测（2026-09-28）：不改这四处的话，实跑时传进去的是 ``TemplateDir``，
    ``isinstance`` 判 False ⇒ 把**目录当成已建好的模板对象**直接赋给
    ``self.templates``，随后读 ``.evidence`` 才炸 —— 属于「类型看着对、语义错了」。
    """
    return isinstance(value, (Path, TemplateDir))


def is_pc(template_dir) -> bool:
    """模板目录是不是 PC 后端。普通 ``Path`` 一律按模拟器处理。

    PC 移植新增的判据 / 状态分支只在这一项为真时启用；模拟器传进来的
    要么是 ``TemplateDir(..., "emulator")``、要么是普通 ``Path``，都会走原路径。
    """
    return getattr(template_dir, "backend", "emulator") == "pc"


def resolve_template_dir(base, backend: str = "emulator") -> TemplateDir:
    """为正常入口保留窗口后端，并在 PC 上禁用所有覆盖图。"""
    return TemplateDir(base, backend, shared_only=backend == "pc")


def resolve_template(base, relative_path: str, backend: str = "emulator") -> Path:
    """按正常入口的策略解析单张模板。"""
    return Path(resolve_template_dir(base, backend) / relative_path)


def forbidden_production_resources(root: Path) -> list[str]:
    """Find forbidden platform or replay paths in a production resource tree.

    Check all path components (including empty directories), case-insensitively
    because Windows resolves resource names without case distinctions.
    """
    forbidden = {"pc", "fixtures", "manual_review"}
    return sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if any(part.casefold() in forbidden for part in path.relative_to(root).parts)
    )


def validate_production_resources(root: Path) -> None:
    violations = forbidden_production_resources(root)
    if violations:
        raise RuntimeError(
            "生产模板目录含禁止的 PC 覆盖或离线回放素材：" + "；".join(violations)
        )
