import json
from zipfile import ZipFile

import pytest

from auto_game_unified.desktop import legacy_diagnostics


def test_legacy_migration_archives_known_files_only(tmp_path):
    route = tmp_path / "runtime_diagnostics" / "epic7_story"
    route.mkdir(parents=True)
    current = route / "current.png"
    current.write_bytes(b"screen")
    sample = route / "20261211_110000_000001_timeout.png"
    sample.write_bytes(b"failure")
    evidence = sample.with_suffix("")
    evidence.mkdir()
    (evidence / "screen.png").write_bytes(b"evidence")
    (evidence / "evidence.json").write_text("{}", encoding="utf-8")
    unrelated = route / "personal.png"
    unrelated.write_bytes(b"personal")
    assert legacy_diagnostics.migrate_legacy_diagnostics(tmp_path, ["story"]) == (4, 0)
    assert unrelated.read_bytes() == b"personal"
    assert not current.exists()
    assert not sample.exists()
    report = next((tmp_path / "reports").glob("E7-legacy-*.zip"))
    with ZipFile(report) as archive:
        metadata = json.loads(archive.read("metadata.json"))
        assert metadata["report_kind"] == "legacy_migration"
        assert archive.read("legacy/epic7_story/current.png") == b"screen"
    assert legacy_diagnostics.migrate_legacy_diagnostics(tmp_path, ["story"]) == (0, 0)


def test_retired_route_history_is_not_scanned_or_deleted(tmp_path):
    retired = tmp_path / "runtime_diagnostics" / "epic7_survivor"
    retired.mkdir(parents=True)
    current = retired / "current.png"
    failure = retired / "last_failure.zip"
    current.write_bytes(b"historical image")
    failure.write_bytes(b"historical incident")
    reports = tmp_path / "reports"
    reports.mkdir()
    archived = reports / "E7-legacy-20261226-1200-abcdef12.zip"
    archived.write_bytes(b"existing archive")

    # Only the current registered route is passed to the migration helper.
    assert legacy_diagnostics.migrate_legacy_diagnostics(tmp_path, ["story"]) == (0, 0)
    assert current.read_bytes() == b"historical image"
    assert failure.read_bytes() == b"historical incident"
    assert archived.read_bytes() == b"existing archive"


def test_failed_migration_retains_originals(tmp_path, monkeypatch):
    route = tmp_path / "runtime_diagnostics" / "epic7_story"
    route.mkdir(parents=True)
    path = route / "current.png"
    path.write_bytes(b"frame")
    def fail(*args, **kwargs):
        raise OSError("disk full")
    monkeypatch.setattr(legacy_diagnostics, "publish_archive", fail)
    with pytest.raises(OSError, match="disk full"):
        legacy_diagnostics.migrate_legacy_diagnostics(tmp_path, ["story"])
    assert path.read_bytes() == b"frame"


def test_legacy_archive_redacts_nested_incident_and_json(tmp_path, monkeypatch):
    from io import BytesIO
    from pathlib import Path

    monkeypatch.setattr(Path, "home", lambda: tmp_path / "private-home")
    route = tmp_path / "runtime_diagnostics" / "epic7_story"
    route.mkdir(parents=True)
    path = route / "last_failure.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("incident.json", json.dumps({
            "route": "story", "worker_account": "private-player",
            "source_commit": "private-commit", "error": "private-player timeout",
        }))
        archive.writestr("logs/epic7_story.log",
                         f"{Path.home()} private-player Authorization: QQBot TOKEN123")
        archive.writestr("frames/01.png", b"frame")
    assert legacy_diagnostics.migrate_legacy_diagnostics(tmp_path, ["story"]) == (1, 0)
    report = next((tmp_path / "reports").glob("E7-legacy-*.zip"))
    with ZipFile(report) as archive:
        nested = archive.read("legacy/epic7_story/last_failure.zip")
    with ZipFile(BytesIO(nested)) as archive:
        metadata = json.loads(archive.read("incident.json"))
        log = archive.read("logs/epic7_story.log").decode()
        assert "worker_account" not in metadata
        assert "source_commit" not in metadata
        assert "private-player" not in metadata["error"]
        assert "private-player" not in log
        assert "TOKEN123" not in log
        assert str(Path.home()) not in log
        assert archive.read("frames/01.png") == b"frame"


def test_unreadable_legacy_incident_is_not_deleted(tmp_path):
    route = tmp_path / "runtime_diagnostics" / "epic7_story"
    route.mkdir(parents=True)
    path = route / "last_failure.zip"
    path.write_bytes(b"not a valid zip")
    with pytest.raises(OSError, match="无法安全归档"):
        legacy_diagnostics.migrate_legacy_diagnostics(tmp_path, ["story"])
    assert path.read_bytes() == b"not a valid zip"
