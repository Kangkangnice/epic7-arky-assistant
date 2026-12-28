"""MaaToolkit boundary tests, without using any real emulator."""
import json
import subprocess
from types import SimpleNamespace

import pytest

from auto_game_unified.core import emulator_adb, maa_discovery as maa, window
from auto_game_unified.core.adb_connection import AdbConnection
from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment


@pytest.mark.parametrize("listening", [False, True])
def test_timeout_scans_only_if_server_is_absent(monkeypatch, listening):
    import psutil

    def timeout(_):
        raise TimeoutError

    monkeypatch.setattr(maa, "_existing_client", timeout)
    owner = SimpleNamespace(status=psutil.CONN_LISTEN, laddr=SimpleNamespace(port=5037))
    monkeypatch.setattr(psutil, "net_connections", lambda **kw: [owner] if listening else [])
    monkeypatch.setattr(maa, "scan", lambda: ())
    assert maa.auto_candidates() == (None if listening else ())


def test_native_library_loads_without_scanning():
    assert maa.verify_installation() == "v6.0.0"


@pytest.mark.parametrize("failure", ["timeout", "dll_error", "malformed"])
def test_failed_native_finder_isolated_and_falls_back(monkeypatch, failure):
    def run(*args, **kwargs):
        assert kwargs["timeout"] > 0
        if failure == "timeout":
            raise subprocess.TimeoutExpired("probe", 8)
        return subprocess.CompletedProcess([], int(failure == "dll_error"), b"invalid", b"")

    monkeypatch.setattr(maa.subprocess, "run", run)
    assert maa.scan() == ()


def test_finder_rejects_remote_invalid_or_duplicate_candidates(tmp_path, monkeypatch):
    tool = tmp_path / "模拟器" / "HD-Adb.exe"
    tool.parent.mkdir()
    tool.touch()
    rows = [[str(tool), serial] for serial in (
        "127.0.0.1:5555", "127.0.0.1:5555", "192.168.0.1:5555", "emulator-5556",
        "127.0.0.1:123456", "usb", "emulator-xx", "127.0.0.1:5037")]
    rows.extend([["adb.exe", "emulator-5554"], [str(tmp_path / "other.exe"), "emulator-5554"]])
    monkeypatch.setattr(maa.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(
        [], 0, b"native output\nARKY_MAA=" + json.dumps(rows).encode() + b"\n", b""))
    assert maa.scan() == ((tool, 5555), (tool, 5557))


@pytest.mark.parametrize("setting", ["ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS",
                                     "ANDROID_ADB_SERVER_PORT", "ANDROID_ADB_SERVER_HOST"])
def test_custom_server_never_runs_global_finder(monkeypatch, setting):
    monkeypatch.setenv(setting, "custom")
    monkeypatch.setattr(maa, "scan", lambda: pytest.fail("must not mix ADB servers"))
    assert maa.auto_candidates() is None


@pytest.mark.parametrize("existing", ["device", "offline", "unauthorized"])
def test_existing_device_is_not_reconnected_by_framework(monkeypatch, existing):
    monkeypatch.setattr(maa, "_existing_client", lambda _: SimpleNamespace(
        list=lambda: [SimpleNamespace(state=existing)]))
    monkeypatch.setattr(maa, "scan", lambda: pytest.fail("shared service in use"))
    assert maa.auto_candidates() is None


@pytest.mark.parametrize("tool, port", [("adb.exe", 5555), ("HD-Adb.exe", 5565), ("adb.exe", 16448)])
def test_framework_path_and_endpoint_reach_real_game_identity_check(tmp_path, monkeypatch, tool, port):
    adb = tmp_path / "模拟器" / tool
    adb.parent.mkdir()
    adb.touch()
    serial = f"127.0.0.1:{port}"
    state = {"connected": False}
    monkeypatch.setattr(maa, "auto_candidates", lambda: ((adb, port),))
    monkeypatch.setattr(window, "find_adb", lambda: pytest.fail("framework path should win"))
    monkeypatch.setattr(window, "_adb_version", lambda path: "1.0.41" if path == adb else None)
    monkeypatch.setattr(window, "DetectionRunner", lambda runner, server: runner)

    def owned(path, candidates):
        assert path == adb and candidates == ((adb, port),)
        return [port]

    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", owned)
    def run(path, args, **kwargs):
        assert path == adb
        if args == ["devices"]:
            data = f"{serial} device" if state["connected"] else ""
        elif args == ["connect", serial]:
            state["connected"] = True
            data = "connected"
        elif "dumpsys" in args:
            data = "mResumedActivity: ActivityRecord{123 u0 com.stove.epic7.google/.Main t1}"
        elif "pidof" in args:
            data = "22 33"
        else:
            assert args[-1].endswith("boot_id")
            data = "12345678-1234-1234-1234-123456789abc"
        return subprocess.CompletedProcess(args, 0, data.encode(), b"")

    monkeypatch.setattr(window, "_run", run)
    trace = EnvironmentTrace("emulator", "manual")
    with collect_environment(trace):
        result = window.Epic7Window(connection=AdbConnection())
    assert result.connection.serial == serial and result.game_package == "com.stove.epic7.google"
    assert str(tmp_path) not in str(trace.events)
    assert any(e["event"] == "adb_selected" and e["source"] == "maafw" for e in trace.events)


@pytest.mark.parametrize("already_connected", [True, False])
def test_framework_cannot_query_unverified_endpoint(monkeypatch, tmp_path, already_connected):
    adb = tmp_path / "adb.exe"
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", lambda *_: [5555])
    connected = already_connected

    def run(path, args, **kwargs):
        nonlocal connected
        if args == ["connect", "127.0.0.1:5555"]:
            connected = True
        else:
            assert args == ["devices"]
        return subprocess.CompletedProcess(args, 0, b"127.0.0.1:5557 device" if connected else b"", b"")

    with pytest.raises(emulator_adb.EmulatorNotFound, match="端口归属"):
        emulator_adb.discover_game_device(adb, runner=run, maa_candidates=((adb, 5555), (adb, 5557)))


def test_framework_already_found_game_checks_only_remaining_candidates(monkeypatch, tmp_path):
    adb = tmp_path / "adb.exe"
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", lambda *_: [5555, 5557, 5601])
    connected = False

    def run(path, args, **kwargs):
        nonlocal connected
        if args == ["devices"]:
            data = "127.0.0.1:5555 device" + ("\n127.0.0.1:5557 device" if connected else "")
        elif args[0] == "connect":
            assert args == ["connect", "127.0.0.1:5557"]
            connected = True
            data = "connected"
        elif "dumpsys" in args:
            data = "mResumedActivity: ActivityRecord{123 u0 com.stove.epic7.google/.Main t1}"
        elif "pidof" in args:
            data = "22" if args[1].endswith("5555") else "33"
        else:
            data = "12345678-1234-1234-1234-123456789abc"
        return subprocess.CompletedProcess(args, 0, data.encode(), b"")

    with pytest.raises(emulator_adb.EmulatorNotFound, match="多个"):
        emulator_adb.discover_game_device(adb, runner=run, maa_candidates=((adb, 5555), (adb, 5557)))
    assert connected


def test_bound_target_skips_framework(tmp_path, monkeypatch):
    monkeypatch.setattr(maa, "auto_candidates", lambda: pytest.fail("cannot change the bound device"))
    monkeypatch.setattr(window, "_adb_version", lambda _: None)
    with pytest.raises(emulator_adb.EmulatorNotFound):
        window.Epic7Window(connection=AdbConnection.manual(str(tmp_path / "adb.exe"), "127.0.0.1:5555"))


def test_manager_conflict_not_overridden_by_framework(tmp_path, monkeypatch):
    from auto_game_unified.core.emulator_discovery import ReportedPort
    from auto_game_unified.tests.test_emulator_discovery import _listener, _process, _snapshot
    adb = tmp_path / "adb.exe"
    adb.touch()
    _snapshot(monkeypatch, [_process(1, "dnplayer.exe", tmp_path / "dnplayer.exe"),
                            _process(2, "engine.exe", tmp_path / "engine.exe")],
              [_listener(2, 5555), _listener(2, 5557), _listener(2, 5559)])
    monkeypatch.setattr(emulator_adb, "reported_ports", lambda *_: {
        "ldplayer": {ReportedPort(5555, owner_pid=3)}})
    assert emulator_adb._local_emulator_ports(adb, ((adb, 5555), (adb, 5557))) == [5557]
