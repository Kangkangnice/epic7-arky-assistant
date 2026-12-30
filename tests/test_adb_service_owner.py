"""Determine the exact running ADB service executable, not candidate device ports."""
from pathlib import Path
from types import SimpleNamespace
import os
import socket
import sys

import psutil
import pytest

from auto_game_unified.core import emulator_adb, maa_discovery


def listener(pid, port=5037, ip="127.0.0.1", status=psutil.CONN_LISTEN):
    return SimpleNamespace(pid=pid, status=status, laddr=SimpleNamespace(port=port, ip=ip))


@pytest.mark.parametrize("ip", ["0.0.0.0", "127.0.0.1", "::", "::1"])
def test_service_owner_only_inspects_selected_service_port(tmp_path, monkeypatch, ip):
    tool = tmp_path / "new-vendor-adb.exe"
    tool.touch()
    monkeypatch.setattr(psutil, "net_connections", lambda **_: [
        listener(17, ip=ip), listener(17, ip="127.0.0.1"), listener(27, 16384),
        listener(34, ip="192.168.0.2"), listener(44, status="ESTABLISHED"),
    ])
    seen = []
    def process(pid):
        seen.append(pid)
        return SimpleNamespace(exe=lambda: str(tool))
    monkeypatch.setattr(psutil, "Process", process)
    assert maa_discovery.active_adb_executable() == tool.resolve()
    assert seen == [17]


@pytest.mark.parametrize("entries", [[], [listener(None)], [listener(5), listener(6)],
                                     [listener(5, 16384)], [listener(5, ip="192.168.0.2")]])
def test_unknown_service_owner_does_not_scan_other_processes(monkeypatch, entries):
    monkeypatch.setattr(psutil, "net_connections", lambda **_: entries)
    monkeypatch.setattr(psutil, "Process", lambda *_: pytest.fail("unknown owner must not be queried"))
    assert maa_discovery.active_adb_executable() is None


def test_service_owner_process_disappears(monkeypatch):
    monkeypatch.setattr(psutil, "net_connections", lambda **_: [listener(5)])
    def missing(_):
        raise psutil.NoSuchProcess(5)
    monkeypatch.setattr(psutil, "Process", missing)
    assert maa_discovery.active_adb_executable() is None


@pytest.mark.skipif(sys.platform != "win32", reason="real Windows process socket owner")
def test_real_local_socket_owner_path_no_device_operation():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        assert maa_discovery.active_adb_executable(sock.getsockname()[1]) == Path(psutil.Process(os.getpid()).exe()).resolve()


def test_directory_selection_only_checks_explicit_root(tmp_path, monkeypatch):
    target = tmp_path / "selected" / "bin" / "HD-Adb.exe"
    target.parent.mkdir(parents=True)
    target.touch()
    (tmp_path / "adb.exe").touch()
    seen = []
    monkeypatch.setattr(emulator_adb, "_adb_version", lambda path: seen.append(path) or "1.0.41")
    assert emulator_adb.find_adb(brand="bluestacks", directory=str(target.parent.parent), protocol=41) == target
    assert seen == [target]
