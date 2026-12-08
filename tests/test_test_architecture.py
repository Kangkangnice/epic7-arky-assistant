"""Test the common registry and exact collection-to-responsibility mapping."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from auto_game_unified.games.epic7.modes import MODE_SPECS
from auto_game_unified.tools import test_inventory

ROOT = Path(__file__).resolve().parents[1]


def test_route_registry_matches_production_and_reviewed_tests():
    registry = test_inventory.load_registry(ROOT)
    assert set(registry["routes"]) == set(MODE_SPECS)
    index = test_inventory.registry_index(ROOT, registry)
    assert index
    assert all(layer in test_inventory.LAYERS for _, layer in index.values())


def test_parameterized_nodes_keep_exact_identity_and_unreviewed_status(tmp_path):
    path = tmp_path / "test_route.py"
    items = [
        SimpleNamespace(path=path, nodeid="tests/test_route.py::TestRoute::test_one[pc::case]", fixturenames=["frame"]),
        SimpleNamespace(path=path, nodeid="tests/test_route.py::TestRoute::test_one[emulator]", fixturenames=[]),
        SimpleNamespace(path=path, nodeid="tests/test_route.py::test_unreviewed", fixturenames=[]),
    ]
    records = [test_inventory.collected_record(item, tmp_path) for item in items]
    report = test_inventory.summarize_collection(records, {
        "test_route.py::TestRoute::test_one": ("route", "L4"),
        "test_route.py::test_missing": ("route", "L2"),
    })
    assert report["collected"] == 3
    assert report["layer_counts"] == {"L4": 2, "unreviewed": 1}
    assert report["declared_not_collected"] == ["test_route.py::test_missing"]
    assert records[0]["nodeid"].endswith("[pc::case]")
    assert records[2]["layer"] is None


def test_registry_does_not_accept_an_unmapped_local_test(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_route.py").write_text(
        "def test_one(): pass\ndef test_two(): pass\n", encoding="utf-8",
    )
    spec = {"status": "pilot", "local_files": ["test_route.py"],
            "layers": {layer: [] for layer in test_inventory.LAYERS}}
    spec["layers"]["L0"] = ["test_route.py::test_one"]
    with pytest.raises(ValueError, match="incomplete"):
        test_inventory.registry_index(tmp_path, {"schema": 1, "routes": {"route": spec}})
