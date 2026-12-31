"""Shared production template paths.

Both window backends resolve the same image files. The directory wrapper
preserves route names and recognition-profile metadata;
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

    __slots__ = ("_base", "_backend", "_render_compensation")

    def __init__(self, base, backend: str = "emulator") -> None:
        # 防止 base 已经是 TemplateDir 时 ``Path(base)`` 触发未初始化的 __getattr__。
        source = base.base if isinstance(base, TemplateDir) else base
        self._base = Path(source)
        parts = tuple(part.casefold() for part in self._base.parts)
        # 直接把旧覆盖目录当根也不能绕开共享路径规则；不限制项目上层目录名。
        template_index = max((i for i, part in enumerate(parts) if part == "templates"), default=-1)
        if self._base.name.casefold() == PC_SUBDIR or (
            template_index >= 0 and PC_SUBDIR in parts[template_index + 1:]
        ):
            raise FileNotFoundError(f"PC 覆盖目录禁止作为共享素材根：{self._base}")
        if backend not in ("emulator", "pc"):
            raise ValueError(f"未知视觉画像：{backend}")
        self._backend = backend
        # 同一后端只有一个基准画像；外服补偿由已核验的运行上下文统一选择。
        self._render_compensation = backend == "pc"

    @property
    def base(self) -> Path:
        """被包装的原始目录（不含 ``pc/`` 覆盖）。"""
        return self._base

    @property
    def backend(self) -> str:
        return self._backend

    @property
    def render_compensation(self) -> bool:
        """识别画像的视觉补偿开关，不是素材路由，也不分配业务权限。"""
        return self._render_compensation

    def __truediv__(self, name):
        relative = Path(name)
        target = self._base / relative
        if PC_SUBDIR in (part.casefold() for part in relative.parts):
            raise FileNotFoundError(f"PC 覆盖图禁止用于共享运行素材：{target}")
        if target.is_dir():
            return TemplateDir(target, self._backend)
        return target

    def __getattr__(self, item: str):
        # 私有属性不代理：否则 ``_base`` 尚未赋值时会无限递归。
        if item.startswith("_"):
            raise AttributeError(item)
        value = getattr(self._base, item)
        # Cross-route lookups must preserve backend metadata and shared-path rules.
        if item == "parent":
            return TemplateDir(value, self._backend)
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
                and self._render_compensation == other._render_compensation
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

    目录类型与已装配模板对象必须区分，避免将目录当作证据对象使用。
    """
    return isinstance(value, (Path, TemplateDir))


def is_pc(template_dir) -> bool:
    """模板目录是不是 PC 后端。普通 ``Path`` 一律按模拟器处理。

    后端标签仅供明确的平台适配与离线验证使用，不代表启用平台模板覆盖。
    """
    return getattr(template_dir, "backend", "emulator") == "pc"


def resolve_template_dir(base, backend: str = "emulator") -> TemplateDir:
    """两端使用同一素材根；PC 画像启用渲染补偿，业务授权不随画像改变。"""
    return TemplateDir(base, backend)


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
