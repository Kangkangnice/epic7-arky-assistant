"""The inventory reports evidence candidates, not deletion decisions."""

from auto_game_unified.tools.audit_assets import inventory


def test_inventory_distinguishes_categories_duplicates_and_dynamic_references(tmp_path):
    files = {
        "games/epic7/templates/route/home.png": b"same image",
        "tests/fixtures/route/home.png": b"same image",
        "desktop_qt/assets/unique.png": b"other image",
        "games/epic7/templates/route/unknown.png": b"unknown image",
        "games/epic7/route.py": b'name = "home"\npath = f"{name}.png"\n',
        "tests/test_route.py": b'fixture = "home.png"\n',
    }
    for path, content in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    report = inventory(tmp_path, list(files))
    by_path = {asset["path"]: asset for asset in report["assets"]}
    home = by_path["games/epic7/templates/route/home.png"]
    assert home["category"] == "runtime_template"
    assert home["filename_candidates"] == ["tests/test_route.py"]
    assert home["stem_candidates"] == ["games/epic7/route.py"]
    assert report["totals"]["runtime_template"]["count"] == 2
    assert len(report["duplicate_groups"]) == 1
    assert report["dynamic_source_candidates"] == ["games/epic7/route.py"]
    assert by_path["games/epic7/templates/route/unknown.png"]["review_status"] == "unresolved"
    assert report["unreadable_or_missing"] == []
    assert all((tmp_path / path).read_bytes() == content for path, content in files.items())


def test_inventory_reports_incomplete_scan(tmp_path):
    report = inventory(tmp_path, ["missing.py", "missing.png"])
    assert report["unreadable_or_missing"] == ["missing.png", "missing.py"]
