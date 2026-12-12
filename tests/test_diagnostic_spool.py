from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import time
import os
from zipfile import ZipFile

import pytest

from auto_game_unified.core import diagnostic_spool, failure_history


def test_shared_spool_caps_all_sessions_and_staging(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnostic_spool, "SPOOL_MAX_BYTES", 2400)
    metadata = {"operations": [], "route": "story"}
    entries = {"frames/one.png": b"a" * 1200}
    with diagnostic_spool.create_session(tmp_path) as a, diagnostic_spool.create_session(tmp_path) as b:
        first = Path(a) / "first_failure.zip"
        second = Path(b) / "first_failure.zip"
        stale = Path(a) / "partial.incident.tmp"
        stale.write_bytes(b"x" * 3000)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(failure_history._publish_incident, path, metadata, entries, 2400)
                       for path in (first, second)]
            for result in results:
                result.result()
        assert not stale.exists()
        assert first.stat().st_size + second.stat().st_size <= 2400
        frames = 0
        for path in (first, second):
            with ZipFile(path) as archive:
                assert "incident.json" in archive.namelist()
                frames += "frames/one.png" in archive.namelist()
        assert frames == 1


def test_expired_spool_archive_is_reclaimed_but_recent_evidence_is_not(tmp_path, monkeypatch):
    monkeypatch.setattr(diagnostic_spool, "SPOOL_MAX_BYTES", 2000)
    metadata = {"operations": [], "route": "story"}
    with diagnostic_spool.create_session(tmp_path) as a, diagnostic_spool.create_session(tmp_path) as b:
        old = Path(a) / "first_failure.zip"
        old.write_bytes(b"x" * 2000)
        destination = Path(b) / "first_failure.zip"
        with pytest.raises(OSError, match="容量"):
            failure_history._publish_incident(destination, metadata, {}, 2000)
        assert old.stat().st_size == 2000
        stamp = time() - 31 * 86400
        os.utime(old, (stamp, stamp))
        failure_history._publish_incident(destination, metadata, {}, 2000)
        assert destination.is_file()
        assert not old.exists()
