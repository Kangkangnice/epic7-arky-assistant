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
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports",
                        lambda *_: pytest.fail("manual selection must not scan"))
    def runner(adb, args):
        output = b"other\tdevice\n" if args == ["devices"] else b"123\n"
        return subprocess.CompletedProcess(args, 0, output, b"")
    with pytest.raises(emulator_adb.EmulatorNotFound) as caught:
        emulator_adb.discover_game_device(Path("adb.exe"), runner=runner,
                                         selected_serial="127.0.0.1:6520")
    assert caught.value.code == "ENV-GAME-002"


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
            output = b"same-boot"
        else:
            output = b"123\n"
        return subprocess.CompletedProcess(args, 0, output, b"")
    target = emulator_adb.discover_game_device(Path("adb.exe"), runner=runner,
                                               selected_serial="127.0.0.1:6520")
    assert target.serial == "127.0.0.1:6520"
