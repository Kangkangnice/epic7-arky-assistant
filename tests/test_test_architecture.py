"""Route-layer registry: every pilot-local test has one declared responsibility."""
import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def test_penguin_pilot_registry_covers_every_route_local_test():
    registry = json.loads((ROOT / "penguin_test_layers.json").read_text(encoding="utf-8"))
    assert registry["route"] == "penguin_purchase"
    assert set(registry["layers"]) == {"L0", "L1", "L2", "L3", "L4"}
    registered = []
    for entries in registry["layers"].values():
        assert entries
        registered.extend(entries)
    assert len(registered) == len(set(registered))

    def functions(filename):
        tree = ast.parse((ROOT / filename).read_text(encoding="utf-8-sig"))
        return {
            f"{filename}::{node.name}" for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
        }

    for filename in ("test_penguin_purchase.py", "test_epic7_penguin_purchase.py"):
        assert {item for item in registered if item.startswith(filename + "::")} == functions(filename)
    for entry in registered:
        assert entry in functions(entry.split("::", 1)[0])
