"""Candidate path discovery: retain rules, ordering, legacy fallbacks and real snapshot API."""
from __future__ import annotations

import os
from pathlib import Path
import sys
from types import SimpleNamespace

import psutil
import pytest

from auto_game_unified.core import emulator_adb as mod
from auto_game_unified.core.emulator_discovery import windows_process_snapshot
from auto_game_unified.core.emulator_rules import EMULATOR_RULES


@pytest.fixture
def discovery(monkeypatch):
    monkeypatch.setattr(mod.shutil, "which", lambda *_: None)
    monkeypatch.setattr(mod, "_ADB_SEARCH_ROOTS", ())
    monkeypatch.setattr(mod, "androws_adb_paths", lambda: ())
    monkeypatch.setattr(mod, "_adb_version", lambda *_: "1.0.41")
    return monkeypatch


def inject(discovery, entries, paths, legacy):
    queries = []
    scans = []
    discovery.setattr(mod, "windows_process_snapshot", lambda: entries)

    def process(pid):
        queries.append(pid)
        value = paths[pid]
        if isinstance(value, Exception):
            raise value
        return SimpleNamespace(exe=lambda: str(value))

    def listing(*_args):
        scans.append(True)
        return [SimpleNamespace(info={"exe": str(path)}) for path in legacy]

    discovery.setattr(mod.psutil, "Process", process)
    discovery.setattr(mod.psutil, "process_iter", listing)
    return queries, scans


def test_fast_snapshot_skips_unrelated_paths_and_preserves_first_candidate(tmp_path, discovery):
    first = tmp_path / "custom" / "HD-Adb.exe"
    next_adb = tmp_path / "other" / "adb.exe"
    entries = tuple((n, f"unrelated{n}.exe") for n in range(10, 510)) + (
        (511, "HD-Adb.exe"), (512, "adb.exe"),
    )
    queries, scans = inject(discovery, entries, {511: first, 512: next_adb}, [first, next_adb])
    assert mod.find_adb() == first.resolve()
    assert queries == [511, 512]
    assert scans == []


@pytest.mark.parametrize("rule", EMULATOR_RULES, ids=lambda rule: rule.key)
def test_every_existing_vendor_rule_selects_same_nondefault_path(tmp_path, discovery, rule):
    exe = tmp_path / "自定义模拟器" / rule.key / "a" / "b" / "c" / rule.process_names[0]
    exe.parent.mkdir(parents=True)
    exe.touch()
    adb = (exe.parent / rule.adb_paths[0]).resolve()
    adb.parent.mkdir(parents=True, exist_ok=True)
    adb.touch()
    queries, scans = inject(discovery, ((10, exe.name.upper()),), {10: exe}, [exe])
    assert mod.find_adb() == adb
    assert queries == [10]
    assert scans == []
    discovery.setattr(mod, "windows_process_snapshot", lambda: None)
    assert mod.find_adb() == adb
    assert scans == [True]


@pytest.mark.parametrize("mode", ["unavailable", "empty", "unknown", "name_changed", "access_denied", "vanished", "version_invalid"])
def test_incomplete_fast_path_keeps_original_discovery(tmp_path, discovery, mode):
    legacy = tmp_path / "custom" / "adb.exe"
    named = tmp_path / "other" / "adb.exe"
    entries = ((3, "adb.exe"),)
    paths = {3: named}
    if mode == "unavailable":
        entries = None
    elif mode == "empty":
        entries = ()
    elif mode == "unknown":
        entries = ((3, "unrelated.exe"),)
    elif mode == "name_changed":
        paths = {3: tmp_path / "other.exe"}
    elif mode == "access_denied":
        paths = {3: psutil.AccessDenied(3)}
    elif mode == "vanished":
        paths = {3: psutil.NoSuchProcess(3)}
    elif mode == "version_invalid":
        discovery.setattr(mod, "_adb_version", lambda path: "1.0.41" if path == legacy.resolve() else None)
    queries, scans = inject(discovery, entries, paths, [legacy])
    assert mod.find_adb() == legacy.resolve()
    assert scans == [True]
    assert len(queries) <= 1


def test_explicit_path_still_wins_without_snapshot(discovery, tmp_path):
    target = tmp_path / "adb.exe"
    discovery.setattr(mod.shutil, "which", lambda *_: str(target))
    discovery.setattr(mod, "windows_process_snapshot", lambda: pytest.fail("PATH must win"))
    assert mod.find_adb() == target.resolve()


def test_brand_restricts_fast_candidates(discovery, tmp_path):
    unrelated = tmp_path / "MuMu" / "adb.exe"
    exe = tmp_path / "LD" / "dnplayer.exe"
    exe.parent.mkdir()
    selected = exe.parent / "adb.exe"
    selected.touch()
    queries, scans = inject(discovery, ((10, "adb.exe"), (11, "dnplayer.exe")), {10: unrelated, 11: exe}, [unrelated, exe])
    assert mod.find_adb(brand="ldplayer") == selected.resolve()
    assert queries == [11] and scans == []


@pytest.mark.skipif(sys.platform != "win32", reason="real Win32 Tool Help API")
def test_win32_snapshot_has_exact_executable_basename_for_current_process():
    entries = windows_process_snapshot()
    assert entries is not None
    assert len(entries) == len({pid for pid, _ in entries})
    assert list(entries) == sorted(entries)
    assert dict(entries)[os.getpid()].casefold() == Path(psutil.Process().exe()).name.casefold()
