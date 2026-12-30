"""Integration of the official discovery candidate list with game selection."""
from functools import partial
import subprocess

import psutil
import pytest
from maa.toolkit import AdbDevice

from auto_game_unified.core import emulator_adb


def _adb_file(tmp_path):
    path = tmp_path / "adb.exe"
    path.touch()
    return path


def test_no_new_port_discovery_if_unique_game_is_registered(tmp_path, monkeypatch):
    monkeypatch.setattr(psutil, "process_iter", lambda *_: pytest.fail("process scan on healthy path"))
    monkeypatch.setattr(psutil, "net_connections", lambda **_: pytest.fail("listener scan on healthy path"))
    calls = []
    package = emulator_adb.GAME_PACKAGES[0]
    serial = "127.0.0.1:16384"

    def runner(_adb, args):
        calls.append(args)
        if args == ["devices"]:
            return subprocess.CompletedProcess(args, 0, (serial + "\tdevice\n").encode(), b"")
        if "dumpsys" in args:
            return subprocess.CompletedProcess(args, 1, b"", b"")
        assert args == ["-s", serial, "shell", "pidof", package]
        return subprocess.CompletedProcess(args, 0, b"1234", b"")

    assert emulator_adb.discover_game_device(_adb_file(tmp_path), runner=runner).serial == serial
    assert calls[0] == ["devices"] and len(calls) == 3


@pytest.mark.parametrize("slow_port,other_game", [(5555, False), (5555, True), (5557, True)])
def test_slow_reported_endpoint_retains_complete_discovery(tmp_path, monkeypatch, slow_port, other_game):
    adb = _adb_file(tmp_path)
    candidates = tuple(AdbDevice("native", adb, f"127.0.0.1:{port}", 0, 0, {}) for port in (5555, 5557))
    connected = set()
    calls = []
    pkg = emulator_adb.GAME_PACKAGES[0]

    def run(_adb, args, *, server_port=None, timeout=20.0):
        calls.append((args, server_port, timeout))
        output = b""
        if args == ["devices"]:
            output = "".join(f"127.0.0.1:{port}\tdevice\n" for port in sorted(connected)).encode()
        elif args[0] == "connect":
            port = int(args[1].split(":")[-1])
            # A genuine endpoint can complete after 3s but within the CLI timeout.
            if port == slow_port and timeout < 4.0:
                raise subprocess.TimeoutExpired(args, timeout)
            connected.add(port)
        elif "dumpsys" in args:
            port = int(args[1].split(":")[-1])
            package = pkg if port == slow_port or other_game else "other.app"
            output = f"mResumedActivity: ActivityRecord{{123 u0 {package}/.Main t1}}\n".encode()
        elif "pidof" in args:
            output = args[1].split(":")[-1].encode()
        else:
            pytest.fail(f"unexpected ADB command: {args}")
        return subprocess.CompletedProcess(args, 0, output, b"")

    monkeypatch.setattr(emulator_adb, "_run", run)
    runner = partial(run, server_port=5038)
    if other_game:
        with pytest.raises(emulator_adb.EmulatorNotFound) as caught:
            emulator_adb.discover_game_device(adb, runner=runner, maa_candidates=candidates)
        assert caught.value.code == "ENV-GAME-003"
    else:
        assert emulator_adb.discover_game_device(adb, runner=runner, maa_candidates=candidates).serial == f"127.0.0.1:{slow_port}"
    assert calls[:4] == [
        (["devices"], 5038, 20.0),
        (["connect", "127.0.0.1:5555"], 5038, 20.0),
        (["connect", "127.0.0.1:5557"], 5038, 20.0),
        (["devices"], 5038, 20.0),
    ]
    assert sum(args == ["devices"] for args, _, _ in calls) == 2
