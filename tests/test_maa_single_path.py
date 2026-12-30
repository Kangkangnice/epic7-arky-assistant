"""Single-provider detection boundaries, never use a real Android device."""
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from auto_game_unified.core import adb_detection_transport as transport, emulator_adb, maa_discovery, window
from auto_game_unified.core.adb_connection import AdbConnection


def test_no_candidates_does_not_probe_vendor_ports(monkeypatch):
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", lambda *_: pytest.fail("retired port discovery"), raising=False)
    def run(_, args, **kwargs):
        assert args == ["devices"], args
        return subprocess.CompletedProcess(args, 0, b"", b"")
    with pytest.raises(emulator_adb.EmulatorNotFound) as exc:
        emulator_adb.discover_game_device(Path('adb.exe'), runner=run, maa_candidates=())
    assert exc.value.code == "ENV-ADB-003"


def test_malformed_native_connect_is_not_replayed_by_cli(monkeypatch, tmp_path):
    adb = tmp_path / "adb.exe"
    adb.touch()
    def bad(*args, **kwargs):
        raise ValueError("invalid response")
    monkeypatch.setattr(maa_discovery, "connect_endpoint", bad)
    runner = transport.DetectionRunner(lambda *a, **k: pytest.fail("duplicate connection"))
    runner._native_connect = True
    with pytest.raises(OSError):
        runner(adb, ["connect", "127.0.0.1:5555"], timeout=1.0)


def test_shell_v2_failure_is_not_replayed_by_cli(monkeypatch, tmp_path):
    adb = tmp_path / "adb.exe"
    adb.touch()
    def fail(*a, **kw):
        raise TimeoutError("read timeout")
    client = SimpleNamespace(device=lambda **kw: SimpleNamespace(
        get_features=lambda: "shell_v2", shell2=fail))
    monkeypatch.setattr(transport, "_existing_client", lambda _: client)
    runner = transport.DetectionRunner(lambda *a, **k: pytest.fail("duplicate shell command"), 5038)
    with pytest.raises(subprocess.TimeoutExpired):
        runner(adb, ["-s", "emulator-5554", "shell", "wm density"])


def test_default_zero_framework_candidates_no_install_scan(monkeypatch):
    monkeypatch.setattr(maa_discovery, "auto_candidates", lambda: ())
    monkeypatch.setattr(maa_discovery, "active_server_protocol", lambda *_: None)
    monkeypatch.setattr(window, "find_adb", lambda **kw: pytest.fail("automatic old install discovery"))
    with pytest.raises(emulator_adb.EmulatorNotFound) as exc:
        window.Epic7Window(connection=AdbConnection())
    assert exc.value.code == "ENV-ADB-003"


def test_active_service_selects_exact_owner_not_vendor_scan(monkeypatch, tmp_path):
    owner = tmp_path / "adb.exe"
    owner.touch()
    monkeypatch.setattr(maa_discovery, "auto_candidates", lambda: None)
    monkeypatch.setattr(maa_discovery, "active_server_protocol", lambda *_: 41)
    monkeypatch.setattr(window, "active_adb_executable", lambda *_: owner, raising=False)
    monkeypatch.setattr(window, "_adb_version", lambda _: "1.0.41")
    monkeypatch.setattr(window, "find_adb", lambda **kw: pytest.fail("automatic old install discovery"))
    class Reached(Exception):
        pass
    def discover(adb, **kw):
        assert adb == owner
        raise Reached
    monkeypatch.setattr(window, "discover_game_device", discover)
    with pytest.raises(Reached):
        window.Epic7Window(connection=AdbConnection())

def test_empty_default_service_runs_official_discovery(monkeypatch):
    # No connected devices: the toolkit owns normal discovery, not our vendor scan.
    monkeypatch.setattr(maa_discovery, "_existing_client",
                        lambda _: SimpleNamespace(list=lambda: []))
    expected = (object(),)
    monkeypatch.setattr(maa_discovery, "scan", lambda: expected)
    assert maa_discovery.auto_candidates() == expected

def test_guided_brand_alone_does_not_guess_installation(monkeypatch):
    with pytest.raises(emulator_adb.EmulatorNotFound) as exc:
        emulator_adb.find_adb(brand="mumu")
    assert exc.value.code == "ENV-ADB-001"


def test_native_discovered_new_adb_filename_is_not_rejected(monkeypatch, tmp_path):
    import json
    tool = tmp_path / "vendor_new_adb.exe"
    tool.touch()
    rows = [[str(tool), "127.0.0.1:16448", "vendor", 64, 1, {}]]
    monkeypatch.setattr(maa_discovery, "_invoke",
                        lambda *_: subprocess.CompletedProcess([], 0, json.dumps(rows).encode(), b""))
    values = maa_discovery.scan()
    assert len(values) == 1 and values[0].adb_path == tool.resolve()

def test_failed_active_service_list_does_not_spawn_cli(monkeypatch, tmp_path):
    adb = tmp_path / "adb.exe"
    adb.touch()
    def fail():
        raise OSError("service vanished")
    monkeypatch.setattr(transport, "_existing_client", lambda _: SimpleNamespace(list=fail))
    runner = transport.DetectionRunner(lambda *a, **kw: pytest.fail("would start a second service"),
                                       existing_service=True)
    with pytest.raises(OSError):
        runner(adb, ["devices"])


def test_bound_worker_rejects_incompatible_service_before_recheck(monkeypatch, tmp_path):
    adb = tmp_path / "adb.exe"
    adb.touch()
    cfg = AdbConnection(str(adb), "emulator-5554", expected_package=emulator_adb.GAME_PACKAGES[0],
                        expected_boot_identity="a" * 64)
    monkeypatch.setattr(maa_discovery, "active_server_protocol", lambda *_: 36)
    monkeypatch.setattr(window, "_adb_version", lambda _: "1.0.41")
    monkeypatch.setattr(window, "reuse_confirmed_game_device", lambda *a, **kw: pytest.fail("incompatible ADB"))
    with pytest.raises(emulator_adb.EmulatorNotFound) as exc:
        window.Epic7Window(connection=cfg)
    assert exc.value.code == "ENV-ADB-002"

def test_existing_service_does_not_auto_select_network_device(tmp_path):
    adb = tmp_path / "adb.exe"
    # Fake the list only; a call to any shell command is a regression.
    def cli(path, args, **kw):
        assert args == ["devices"]
        return subprocess.CompletedProcess(args, 0, b"192.168.1.8:5555\tdevice\n", b"")
    with pytest.raises(emulator_adb.EmulatorNotFound) as exc:
        emulator_adb.discover_game_device(adb, runner=transport.DetectionRunner(cli))
    assert exc.value.code == "ENV-ADB-003"

@pytest.mark.parametrize("failure,code", [("timeout", "ENV-ADB-006"), ("invalid", "ENV-ADB-002"), ("exit", "ENV-ADB-002")])
def test_framework_failure_does_not_become_empty_candidate_list(monkeypatch, failure, code):
    from auto_game_unified.core.environment_trace import ProbeError
    def invoke(*args, **kw):
        if failure == "timeout":
            raise subprocess.TimeoutExpired("maa", 10)
        return subprocess.CompletedProcess([], 1 if failure == "exit" else 0, b"invalid", b"")
    monkeypatch.setattr(maa_discovery, "_invoke", invoke)
    with pytest.raises(ProbeError) as exc:
        maa_discovery.scan()
    assert exc.value.code == code

def test_skipped_framework_with_unconfirmed_service_is_not_empty_discovery(monkeypatch):
    monkeypatch.setattr(maa_discovery, "auto_candidates", lambda: None)
    monkeypatch.setattr(maa_discovery, "active_server_protocol", lambda *_: None)
    with pytest.raises(emulator_adb.EmulatorNotFound) as exc:
        window.Epic7Window(connection=AdbConnection())
    assert exc.value.code == "ENV-ADB-002"
