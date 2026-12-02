"""Shared production template paths.

Both window backends resolve the same image files. The directory wrapper
preserves route names and backend metadata for remaining migration callers;
it never redirects a leaf to a platform-specific directory. Historical frames
belong in test fixtures, not a second runtime asset resolver.
"""

from __future__ import annotations

from pathlib import Path

# Forbidden platform overlay directory name.
PC_SUBDIR = "pc"


class TemplateDir:
    """保留窗口后端元数据的共享素材目录包装。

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
        """Legacy visual-branch selector; all template lookups are shared."""
        return self._shared_only

    def __truediv__(self, name):
        relative = Path(name)
        target = self._base / relative
        if PC_SUBDIR in (part.casefold() for part in relative.parts):
            raise FileNotFoundError(f"PC 覆盖图禁止用于共享运行素材：{target}")
        if target.is_dir():
            return TemplateDir(target, self._backend, shared_only=self._shared_only)
        return target

    def __getattr__(self, item: str):
        # 私有属性不代理：否则 ``_base`` 尚未赋值时会无限递归。
        if item.startswith("_"):
            raise AttributeError(item)
        value = getattr(self._base, item)
        # Cross-route lookups must preserve backend metadata and shared-path rules.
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
    """保留旧调用者的后端元数据；两个后端都只读取共享素材。"""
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
