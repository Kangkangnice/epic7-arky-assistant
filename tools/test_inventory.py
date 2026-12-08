"""Inventory collected tests and candidate fixture consumers, not inferred coverage."""

from __future__ import annotations

import ast
from collections import Counter
import json
from pathlib import Path

from auto_game_unified.tools import audit_assets


LAYERS = ("L0", "L1", "L2", "L3", "L4")


def declared_functions(path: Path, relative: str) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    result = set()

    def visit(body, parents=()):
        for node in body:
            if isinstance(node, ast.ClassDef):
                visit(node.body, (*parents, node.name))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                result.add("::".join((relative, *parents, node.name)))

    visit(tree.body)
    return result


def load_registry(root: Path) -> dict:
    return json.loads((root / "tests" / "route_test_layers.json").read_text(encoding="utf-8"))


def registry_index(root: Path, registry: dict) -> dict[str, tuple[str, str]]:
    if registry["schema"] != 1:
        raise ValueError("Unknown route-test registry schema")
    index = {}
    for route, spec in registry["routes"].items():
        if set(spec["layers"]) != set(LAYERS):
            raise ValueError(f"{route}: invalid layers")
        entries = []
        for layer, nodes in spec["layers"].items():
            for node in nodes:
                if node in index:
                    raise ValueError(f"Duplicate responsibility: {node}")
                filename = node.split("::", 1)[0]
                if not filename.endswith(".py") or Path(filename).name != filename:
                    raise ValueError(f"Invalid test path: {filename}")
                if node not in declared_functions(root / "tests" / filename, filename):
                    raise ValueError(f"Missing declared test: {node}")
                index[node] = (route, layer)
                entries.append(node)
        if spec["status"] == "unreviewed":
            if entries or spec["local_files"]:
                raise ValueError(f"{route}: unreviewed route declares coverage")
            continue
        if spec["status"] not in {"pilot", "verified"}:
            raise ValueError(f"{route}: invalid review status")
        for filename in spec["local_files"]:
            actual = declared_functions(root / "tests" / filename, filename)
            mapped = {node for node in entries if node.startswith(filename + "::")}
            if actual != mapped:
                raise ValueError(f"{route}: incomplete responsibilities: {actual ^ mapped}")
    return index


def collected_record(item, tests_root: Path) -> dict:
    relative = Path(item.path).relative_to(tests_root).as_posix()
    qualified = item.nodeid.partition("::")[2].split("[", 1)[0]
    return {
        "nodeid": item.nodeid,
        "function": f"{relative}::{qualified}",
        "file": relative,
        "fixtures": sorted(getattr(item, "fixturenames", ())),
    }


def summarize_collection(records: list[dict], index: dict) -> dict:
    counts = Counter()
    route_counts = Counter()
    seen = set()
    for record in records:
        assignment = index.get(record["function"])
        if assignment is None:
            record.update(route=None, layer=None)
            counts["unreviewed"] += 1
        else:
            route, layer = assignment
            record.update(route=route, layer=layer)
            counts[layer] += 1
            route_counts[route] += 1
            seen.add(record["function"])
    return {
        "collected": len(records),
        "files": len({record["file"] for record in records}),
        "layer_counts": dict(counts),
        "route_counts": dict(route_counts),
        "declared_not_collected": sorted(set(index) - seen),
        "nodes": records,
    }


def fixture_candidates(root: Path) -> dict:
    paths = audit_assets.tracked_paths(root)
    images = [p for p in paths if p.startswith("tests/fixtures/")
              and Path(p).suffix.lower() in audit_assets.IMAGE_SUFFIXES]
    refs, dynamic, missing = audit_assets.reference_candidates(root, paths, images)
    candidates = []
    for name in images:
        path = Path(name)
        consumers = sorted(refs[path.name] | refs[path.stem])
        candidates.append({
            "path": name,
            "static_consumer_candidates": consumers,
            "status": "unreviewed",
        })
    return {
        "policy": "Static candidates only; dynamic readers and shared consumers require review.",
        "images": len(images),
        "assets": candidates,
        "dynamic_source_candidates": sorted(dynamic),
        "unreadable_sources": sorted(missing),
    }


def build_report(root: Path, collection_path: Path) -> dict:
    records = json.loads(collection_path.read_text(encoding="utf-8"))
    registry = load_registry(root)
    report = summarize_collection(records, registry_index(root, registry))
    report["route_review_status"] = {
        route: spec["status"] for route, spec in registry["routes"].items()
    }
    report["fixture_candidates"] = fixture_candidates(root)
    return report
