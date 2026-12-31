"""List Epic Seven's declared visual evidence and the existing legacy readers."""

from collections import Counter
from importlib import import_module
from inspect import isfunction, signature
from pathlib import Path
from pkgutil import iter_modules
import sys

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from auto_game_unified.core.visual_evidence import VisualKind
from auto_game_unified.games.epic7 import evidence
from auto_game_unified.games.epic7.evidence.route_control_catalog import ALIASES, ROUTE_CONTROL_KINDS
from auto_game_unified.games.epic7.evidence.navigation_control_catalog import NAVIGATION_CONTROL_KINDS


ROOT = Path(__file__).resolve().parents[1]
LABELS = {
    VisualKind.TEXT: "文字",
    VisualKind.ICON: "图标",
    VisualKind.WHITE_GLYPH: "白色字形",
    VisualKind.NUMERIC: "数值",
    VisualKind.STATE: "状态",
    VisualKind.COMPOSITE: "复合",
    VisualKind.NATIVE: "未归类",
}


def control_catalog(template_root: Path) -> tuple[dict[str, dict[str, VisualKind]], int]:
    routes: dict[str, dict[str, VisualKind]] = {}
    profile_count = 0
    for entry in iter_modules(evidence.__path__):
        module = import_module(f"{evidence.__name__}.{entry.name}")
        for name, builder in vars(module).items():
            if not (name.startswith("build_") and name.endswith("_evidence")
                    and isfunction(builder) and builder.__module__ == module.__name__):
                continue
            parameter = next(iter(signature(builder).parameters))
            folder = template_root if parameter == "template_root" else template_root / entry.name
            profile = builder(folder)
            routes.setdefault(entry.name, {}).update(
                {key: atom.visual_kind for key, atom in profile.atoms.items()}
            )
            profile_count += 1
    for declarations in (NAVIGATION_CONTROL_KINDS, ROUTE_CONTROL_KINDS):
        for route, kinds in declarations.items():
            registered = routes.setdefault(route, {})
            overlap = registered.keys() & kinds.keys()
            if overlap:
                raise ValueError(f"{route} already classifies {sorted(overlap)}")
            registered.update(kinds)
    for route, aliases in ALIASES.items():
        registered = routes.setdefault(route, {})
        for key, (owner, original) in aliases.items():
            if key in registered:
                raise ValueError(f"{route} already classifies {key}")
            registered[key] = routes[owner][original]
    return routes, profile_count


def markdown_catalog(template_root: Path) -> str:
    routes, profiles = control_catalog(template_root)
    counts = Counter(kind for controls in routes.values() for kind in controls.values())
    summary = "、".join(f"{label} {counts[kind]}" for kind, label in LABELS.items())
    lines = [
        "# 第七史诗视觉控件分类清单",
        "",
        f"覆盖 {profiles} 份证据画像和沿用原读取入口的视觉判据，"
        f"合计 {counts.total()} 个路线登记项。{summary}。复用项按路线列出。",
    ]
    for route, controls in sorted(routes.items()):
        lines.extend(("", f"## {route}", ""))
        for kind, label in LABELS.items():
            keys = ", ".join(f"`{key}`" for key, actual in sorted(controls.items()) if actual is kind)
            if keys:
                lines.append(f"- {label}（{sum(actual is kind for actual in controls.values())} 项） {keys}")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(markdown_catalog(ROOT / "games" / "epic7" / "templates"))
