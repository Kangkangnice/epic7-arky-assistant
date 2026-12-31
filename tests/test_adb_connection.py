from pathlib import Path
import subprocess

import pytest

from auto_game_unified.core.adb_connection import AdbConnection, CONNECTION_ENV, environment_connection
from auto_game_unified.core import emulator_adb


def test_manual_connection_roundtrip_and_local_only(tmp_path, monkeypatch):
    config = AdbConnection.manual(str(tmp_path / "中文 adb.exe"), "127.0.0.1:6520", 5038)
    monkeypatch.setenv(CONNECTION_ENV, config.encode())
    assert environment_connection() == config
    with pytest.raises(ValueError):
        AdbConnection.manual(str(tmp_path / "adb.exe"), "192.168.1.2:5555")
    with pytest.raises(ValueError):
        AdbConnection.manual(str(tmp_path / "adb.exe"), "127.0.0.1:5555", 65536)


def test_explicit_server_does_not_inherit_socket(monkeypatch):
    monkeypatch.setenv("ADB_SERVER_SOCKET", "tcp:remote:5037")
    def run(args, **kwargs):
        assert args == ["adb.exe", "-H", "127.0.0.1", "-P", "5038", "devices"]
        assert "ADB_SERVER_SOCKET" not in kwargs["env"]
        return subprocess.CompletedProcess(args, 0, b"", b"")
    monkeypatch.setattr(emulator_adb.subprocess, "run", run)
    emulator_adb._run(Path("adb.exe"), ["devices"], server_port=5038)


def test_manual_target_never_falls_back_to_other_game(monkeypatch):
    def runner(adb, args):
        output = b"other\tdevice\n" if args == ["devices"] else b"123\n"
        return subprocess.CompletedProcess(args, 0, output, b"")
    with pytest.raises(emulator_adb.EmulatorNotFound) as caught:
        emulator_adb.discover_game_device(Path("adb.exe"), runner=runner,
                                         selected_serial="127.0.0.1:6520")
    assert caught.value.code == "ENV-ADB-003"


@pytest.mark.parametrize(("state", "code"), [("offline", "ENV-ADB-004"), ("unauthorized", "ENV-ADB-005"), ("device", "ENV-GAME-002")])
def test_selected_device_status_with_other_game(state, code):
    serial = "127.0.0.1:6520"

    def runner(_adb, args):
        if args == ["devices"]:
            output = f"{serial}\t{state}\nother\tdevice\n".encode()
        elif args[:2] == ["-s", "other"]:
            output = b"123\n"
        else:
            output = b""
        return subprocess.CompletedProcess(args, 0, output, b"")

    with pytest.raises(emulator_adb.EmulatorNotFound) as caught:
        emulator_adb.discover_game_device(Path("adb.exe"), runner=runner, selected_serial=serial)
    assert caught.value.code == code


def test_unbound_decode_and_constructor_reject_nonlocal_manual_address(tmp_path):
    import json

    data = {"adb_path": str(tmp_path / "adb.exe"), "serial": "192.168.1.10:5555"}
    with pytest.raises(ValueError, match="手动设备地址"):
        AdbConnection(**data)
    with pytest.raises(ValueError, match="手动设备地址"):
        AdbConnection.decode(json.dumps(data))
    with pytest.raises(ValueError, match="同时指定"):
        AdbConnection(serial="emulator-5554")
    # A previously discovered opaque serial must survive Worker transport.
    confirmed = AdbConnection(data["adb_path"], "opaque-adb-id", expected_package=emulator_adb.GAME_PACKAGES[0])
    assert AdbConnection.decode(confirmed.encode()) == confirmed


def test_manual_local_reconnect_requires_verified_game():
    connected = False
    calls = []
    def runner(adb, args):
        nonlocal connected
        calls.append(args)
        if args == ["devices"]:
            output = b"127.0.0.1:6520\tdevice\n" if connected else b""
        elif args == ["connect", "127.0.0.1:6520"]:
            connected = True
            output = b"connected"
        else:
            output = b"123\n"
        return subprocess.CompletedProcess(args, 0, output, b"")
    target = emulator_adb.discover_game_device(Path("adb.exe"), runner=runner,
                                               selected_serial="127.0.0.1:6520")
    assert target.serial == "127.0.0.1:6520"
    assert ["kill-server"] not in calls


def test_selected_alias_is_preserved_when_same_instance_has_two_serials():
    def runner(adb, args):
        if args == ["devices"]:
            output = b"127.0.0.1:5555\tdevice\n127.0.0.1:6520\tdevice\n"
        elif "boot_id" in args[-1]:
            output = b"12345678-1234-1234-1234-123456789abc"
        else:
            output = b"123\n"
        return subprocess.CompletedProcess(args, 0, output, b"")
    target = emulator_adb.discover_game_device(Path("adb.exe"), runner=runner,
                                               selected_serial="127.0.0.1:6520")
    assert target.serial == "127.0.0.1:6520"


def test_boot_identity_is_pinned_without_exporting_id(tmp_path):
    from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment
    import hashlib

    raw = b"12345678-1234-1234-1234-123456789abc"
    current = raw
    def runner(adb, args, **kwargs):
        return subprocess.CompletedProcess(args, 0, current + b"\n", b"")
    client = emulator_adb.AdbEmulatorClient(
        Path("adb.exe"), emulator_adb.AdbDeviceSpec("emulator-5554", 123, emulator_adb.GAME_PACKAGES[0]),
        runner=runner,
    )
    trace = EnvironmentTrace("emulator", "manual")
    with collect_environment(trace):
        digest = client.confirm_boot_identity()
        assert digest == hashlib.sha256(raw).hexdigest()
        assert client.confirm_boot_identity(digest) == digest
        current = b"abcdefab-1234-1234-1234-123456789abc"
        with pytest.raises(emulator_adb.ProbeError, match="重新检测") as caught:
            client.confirm_boot_identity(digest)
        assert caught.value.code == "ENV-GAME-002"
    assert raw.decode() not in str(trace.snapshot())
    assert digest not in str(trace.snapshot())
    connection = AdbConnection(str(tmp_path / "adb.exe"), "emulator-5554",
                               expected_package=emulator_adb.GAME_PACKAGES[0],
                               expected_boot_identity=digest)
    assert AdbConnection.decode(connection.encode()) == connection


def test_unavailable_boot_identity_cannot_replace_confirmed_identity():
    def runner(adb, args, **kwargs):
        return subprocess.CompletedProcess(args, 1, b"", b"permission denied")
    client = emulator_adb.AdbEmulatorClient(
        Path("adb.exe"), emulator_adb.AdbDeviceSpec("emulator-5554", 123, emulator_adb.GAME_PACKAGES[0]),
        runner=runner,
    )
    assert client.confirm_boot_identity() == ""
    with pytest.raises(emulator_adb.ProbeError):
        client.confirm_boot_identity("a" * 64)


def test_recovery_rejects_reboot_before_pid_check():
    calls = []
    def runner(adb, args, **kwargs):
        calls.append(args)
        output = b"ping" if "echo" in args else b"12345678-1234-1234-1234-123456789abc"
        return subprocess.CompletedProcess(args, 0, output, b"")
    client = emulator_adb.AdbEmulatorClient(
        Path("adb.exe"), emulator_adb.AdbDeviceSpec("127.0.0.1:5555", 123, emulator_adb.GAME_PACKAGES[0]),
        runner=runner,
    )
    client.boot_identity = "a" * 64
    with pytest.raises(emulator_adb.ProbeError, match="重新检测"):
        client.recover_target()
    assert not any("pidof" in args for args in calls)
    assert ["kill-server"] not in calls


def test_window_revalidates_expected_boot_identity(tmp_path, monkeypatch):
    from auto_game_unified.core import window

    adb = tmp_path / "adb.exe"
    config = AdbConnection(str(adb), "emulator-5554", expected_package=emulator_adb.GAME_PACKAGES[0],
                           expected_boot_identity="a" * 64)
    monkeypatch.setattr(window, "_adb_version", lambda path: "1.0.41")
    monkeypatch.setattr(window, "discover_game_device",
                        lambda *args, **kwargs: emulator_adb.AdbDeviceSpec(config.serial, 123, config.expected_package))
    monkeypatch.setattr(window, "_run", lambda adb, args, **kwargs:
                        subprocess.CompletedProcess(args, 0, b"12345678-1234-1234-1234-123456789abc", b""))
    with pytest.raises(emulator_adb.ProbeError, match="重新检测"):
        window.Epic7Window(connection=config)


def test_guided_configuration_is_separate_from_manual(tmp_path):
    config = AdbConnection.guided("mumu", str(tmp_path / "中文目录"))
    assert AdbConnection.decode(config.encode()) == config
    assert not config.adb_path and not config.serial
    with pytest.raises(ValueError):
        AdbConnection.guided("unknown")
    with pytest.raises(ValueError):
        AdbConnection.guided("ldplayer", "relative")
    with pytest.raises(ValueError):
        AdbConnection(adb_path=str(tmp_path / "adb.exe"), discovery_brand="ldplayer")


def test_guided_window_reuses_shared_identity_validation(tmp_path, monkeypatch):
    from auto_game_unified.core import window

    directory = str(tmp_path)
    config = AdbConnection.guided("ldplayer", directory)
    adb = tmp_path / "adb.exe"
    calls = []

    def find(**kwargs):
        calls.append(kwargs)
        return adb

    def discover(path, **kwargs):
        assert path == adb
        calls.append(kwargs)
        return emulator_adb.AdbDeviceSpec("emulator-5554", 123, emulator_adb.GAME_PACKAGES[0])

    monkeypatch.setattr(window.maa_discovery, "active_server_protocol", lambda *_: 41)
    monkeypatch.setattr(window, "find_adb", find)
    monkeypatch.setattr(window, "discover_game_device", discover)
    from auto_game_unified.core import adb_detection_transport
    from types import SimpleNamespace
    monkeypatch.setattr(adb_detection_transport, "_existing_client", lambda _: SimpleNamespace(
        device=lambda **kw: SimpleNamespace(get_features=lambda: "")))
    monkeypatch.setattr(window, "_run", lambda *args, **kwargs:
                        subprocess.CompletedProcess(args, 0, b"12345678-1234-1234-1234-123456789abc", b""))
    result = window.Epic7Window(connection=config).connection
    assert calls[0] == {"brand": "ldplayer", "directory": directory, "protocol": 41}
    assert calls[1]["selected_serial"] == ""
    assert result.serial == "emulator-5554" and result.expected_boot_identity
    assert not result.discovery_brand and not result.install_directory

def test_png_file_connection_binds_window_session_not_discovery_pid(tmp_path):
    from dataclasses import replace
    config = AdbConnection(
        str(tmp_path / "adb.exe"), "emulator-5554",
        expected_package=emulator_adb.GAME_PACKAGES[0], expected_boot_identity="a" * 64,
        png_file_target="11:1234:a11:4321:u0a10178",
    )
    assert AdbConnection.decode(config.encode()) == config
    for binding in ("11:4321:1234", "11:1234:a11:4321:u0a10178;input", "11:1234:"):
        with pytest.raises(ValueError, match="文件截图连接身份无效"):
            replace(config, png_file_target=binding)
