"""Protocol and identity tests; no real device or input required."""
from __future__ import annotations

import hashlib
import socketserver
import subprocess
import threading
from pathlib import Path

import pytest

from auto_game_unified.core.adb_detection_transport import DetectionRunner, confirmed_alias_query
from auto_game_unified.core.emulator_adb import GAME_PACKAGES, EmulatorNotFound, discover_game_device, reuse_confirmed_game_device


class AdbHandler(socketserver.StreamRequestHandler):
    def handle(self):
        while header := self.rfile.read(4):
            command = self.rfile.read(int(header, 16)).decode()
            self.server.commands.append(command)
            if command.startswith("host-serial:") and command.endswith(":features"):
                feature_wait = getattr(self.server, "feature_wait", None)
                if feature_wait is not None:
                    feature_wait.wait(5)
                    return
                content = getattr(self.server, "features", b"shell_v2")
                self.wfile.write(b"OKAY" + f"{len(content):04x}".encode() + content)
                return
            if command == "host:devices":
                content = getattr(self.server, "devices", b"")
                self.wfile.write(b"OKAY" + f"{len(content):04x}".encode() + content)
                return
            if command == "host:version":
                self.wfile.write(b"OKAY0004" + getattr(self.server, "version", b"0029"))
                return
            if command.startswith("host:tport:serial:"):
                self.wfile.write(b"OKAY" + b"\x01" + b"\x00" * 7)
                continue
            if command.startswith("host:transport:"):
                self.wfile.write(b"OKAY")
                continue
            if command == "exec:sh":
                import re
                self.wfile.write(b"OKAY")
                request = b""
                while line := self.rfile.readline():
                    request += line
                    if match := re.search(rb"ARKY_DONE_[0-9a-f]{32}", line):
                        self.server.scripts.append(request)
                        if not self.server.responses:
                            return
                        data, status = self.server.responses.pop(0)
                        self.wfile.write(data + b"\n" + match[0] + b":")
                        self.wfile.write(str(status).encode() + b"\n")
                        request = b""
                return
            if command.startswith("shell,v2:"):
                self.wfile.write(b"OKAY")
                for kind, payload in ((1, b"Physical density: 280\n"), (2, b""), (3, b"\x00")):
                    self.wfile.write(bytes([kind]) + len(payload).to_bytes(4, "little") + payload)
                return
            self.wfile.write(b"FAIL0003bad")
            return


@pytest.fixture
def server():
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), AdbHandler) as adb:
        adb.commands = []
        worker = threading.Thread(target=adb.serve_forever, daemon=True)
        worker.start()
        yield adb
        adb.shutdown()
        worker.join()


@pytest.mark.parametrize("case", ["ok", "disconnect", "boot_changed", "guard_rejected", "modern_missing"])
def test_legacy_adb_pins_one_live_stream_and_never_replays_input(server, monkeypatch, case):
    import cv2
    import numpy as np
    from auto_game_unified.core import adb_detection_transport as transport
    from auto_game_unified.core.emulator_adb import AdbDeviceSpec, AdbEmulatorClient
    from auto_game_unified.core.environment_trace import ProbeError

    for key in ("ADB_SERVER_SOCKET", "ANDROID_ADB_SERVER_ADDRESS", "ANDROID_ADB_SERVER_HOST", "ANDROID_ADB_SERVER_PORT"):
        monkeypatch.delenv(key, raising=False)
    existing = transport._existing_client
    monkeypatch.setattr(transport, "_existing_client", lambda _: existing(server.server_address[1]))
    server.version = b"0029" if case == "modern_missing" else b"0024"
    server.scripts = []
    png = cv2.imencode(".png", np.zeros((1080, 1920, 3), np.uint8))[1].tobytes()
    server.responses = [(BOOT if case != "boot_changed" else b"broken", 0),
                        (b"518|a11:42:u0a10178\n" + png, 0)]
    if case == "ok":
        server.responses.append((b"", 0))
    elif case == "guard_rejected":
        server.responses.append((b"ARKY_GUARD_46\n", 46))

    def cli(path, args, **kwargs):
        assert args == ["devices", "-l"]
        return subprocess.CompletedProcess(args, 0, b"127.0.0.1:5555 device model:Android\n", b"")

    device = AdbDeviceSpec("127.0.0.1:5555", 42, PKG)
    client = AdbEmulatorClient(Path("HD-Adb.exe"), device, runner=cli)
    client.boot_identity = DIGEST
    try:
        if case in ("modern_missing", "boot_changed"):
            with pytest.raises((ProbeError, RuntimeError)):
                client.content_target()
            assert len(server.scripts) == (0 if case == "modern_missing" else 1)
            return
        frame, target = client.capture_content_target(client.content_target())
        assert frame.shape == (1080, 1920, 3)
        if case == "ok":
            client.click_content_target(target, (1, 2), after_validation=lambda: None)
        else:
            with pytest.raises(RuntimeError):
                client.click_content_target(target, (1, 2), after_validation=lambda: None)
        assert len(server.scripts) == 3 and server.commands.count("exec:sh") == 1
        assert b"mCurrentFocus" in server.scripts[-1] and b"518" in server.scripts[-1]
        assert b"input touchscreen -d 0 tap 1 2" in server.scripts[-1]
        assert client.png_file_binding() == ""
    finally:
        client.close()


def test_existing_server_device_list_preserves_all_states_without_cli(server, tmp_path):
    adb = tmp_path / "adb.exe"
    adb.touch()
    server.devices = b"emulator-5554\tdevice\n127.0.0.1:16416\toffline\n127.0.0.1:16448\tunauthorized\n"
    run = DetectionRunner(lambda *_: pytest.fail("must not spawn adb for live service list"),
                          server.server_address[1], existing_service=True)
    result = run(adb, ["devices"])
    assert result.returncode == 0
    assert result.stdout.splitlines() == server.devices.splitlines()
    assert server.commands == ["host:devices"]


def test_real_adbutils_shell_v2_only_for_readonly(server, tmp_path):
    adb = tmp_path / "adb.exe"
    adb.touch()
    calls = []

    def cli(path, args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, b"cli", b"")

    run = DetectionRunner(cli, server.server_address[1])
    cmd = ["-s", "emulator-5554", "shell", "wm density"]
    result = run(adb, cmd)
    assert result.stdout == b"Physical density: 280\n"
    assert result.stderr == b"" and result.returncode == 0
    assert not calls
    assert "shell,v2:wm density" in server.commands
    for args in (["-s", "emulator-5554", "shell", "input", "tap", "1", "2"],
                 ["-s", "emulator-5554", "exec-out", "screencap", "-p"], ["connect", "127.0.0.1:5555"]):
        assert run(adb, args).stdout == b"cli"
    assert len(calls) == 3


def test_feature_handshake_timeout_keeps_cli_fallback_bounded(server, tmp_path, monkeypatch):
    import socket

    adb = tmp_path / "adb.exe"
    adb.touch()
    server.feature_wait = threading.Event()
    original = socket.create_connection
    requested_timeouts = []
    calls = []

    class RecordingSocket:
        def __init__(self, inner):
            self.inner = inner

        def settimeout(self, value):
            requested_timeouts.append(value)
            # Exercise a real socket timeout without waiting seconds in the regression.
            self.inner.settimeout(0.5)

        def __getattr__(self, name):
            return getattr(self.inner, name)

    monkeypatch.setattr(socket, "create_connection",
                        lambda *a, **kw: RecordingSocket(original(*a, **kw)))

    def cli(path, args, **kwargs):
        calls.append(args)
        server.feature_wait.set()
        return subprocess.CompletedProcess(args, 0, b"cli", b"")

    try:
        run = DetectionRunner(cli, server.server_address[1])
        cmd = ["-s", "emulator-5554", "shell", "wm density"]
        other = ["-s", "emulator-5556", "shell", "wm density"]
        assert run(adb, cmd).stdout == b"cli"
        assert run(adb, other).stdout == b"cli"
        assert calls == [cmd, other]
        assert requested_timeouts == [3.0]
        assert server.commands == ["host-serial:emulator-5554:features"]
    finally:
        server.feature_wait.set()


def test_legacy_device_without_shell_v2_keeps_original_cli(server, tmp_path):
    adb = tmp_path / "adb.exe"
    adb.touch()
    server.features = b"cmd"
    calls = []

    def cli(path, args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, b"Physical density: 280\n", b"")

    cmd = ["-s", "emulator-5554", "shell", "wm density"]
    run = DetectionRunner(cli, server.server_address[1])
    assert run(adb, cmd).stdout == b"Physical density: 280\n"
    assert calls == [cmd]
    assert server.commands == ["host-serial:emulator-5554:features"]


def test_legacy_server_with_shell_v2_uses_transport_without_extra_cli(server, tmp_path):
    adb = tmp_path / "adb.exe"
    adb.touch()
    server.version = b"0028"
    run = DetectionRunner(lambda *_a, **_kw: pytest.fail("unexpected CLI fallback"), server.server_address[1])
    result = run(adb, ["-s", "emulator-5554", "shell", "wm density"])
    assert result.returncode == 0 and result.stdout == b"Physical density: 280\n"
    assert "host:transport:emulator-5554" in server.commands


def test_socket_unavailable_falls_back_without_starting_other_adb(tmp_path, monkeypatch):
    adb = tmp_path / "adb.exe"
    adb.touch()
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("implicit adb startup"))
    def cli(path, args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, b"cli", b"")
    import socket
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: (_ for _ in ()).throw(ConnectionRefusedError()))
    run = DetectionRunner(cli, 5038)
    for _ in range(2):
        assert run(adb, ["-s", "emulator-5554", "shell", "wm density"]).stdout == b"cli"
    assert len(calls) == 2


BOOT = b"12345678-1234-1234-1234-123456789abc"
DIGEST = hashlib.sha256(BOOT).hexdigest()
PKG = GAME_PACKAGES[0]


def alias_output(*, boot=BOOT, package=PKG, pid=123):
    return (b"ARKY_DISCOVERY_BOOT\n" + boot + b"\nARKY_DISCOVERY_FOCUS\n"
            + f"mResumedActivity: ActivityRecord{{123 u0 {package}/.Main t1}}\n".encode()
            + f"ARKY_DISCOVERY_PID\n{pid}\nARKY_DISCOVERY_END\n".encode())


@pytest.mark.parametrize("path,rc,output,error", [
    ("cli", 0, b"7744 77?", b""),
    ("reversed", 0, b"7744 77?", b""),
    ("manual", 0, b"7744 77?", b""),
    ("cli", 1, b"pidof: not found", b""),
    ("cli", 1, b"7744", b""),
    ("cli", 0, b"7744", b"unexpected failure"),
    ("cli", 0, b"0", b""),
    ("cli", 0, b"2147483648", b""),
    ("maa", 0, b"7744 77?", b""),
    ("maa", 0, b"/system/bin/sh: pidof: inaccessible or not found", b""),
    ("startup", 0, b"7744 77?", b""),
])
def test_unknown_second_game_blocks_selection(tmp_path, monkeypatch, path, rc, output, error):
    from types import SimpleNamespace
    from auto_game_unified.core import adb_detection_transport as transport, maa_discovery, window
    from auto_game_unified.core.adb_connection import AdbConnection
    from auto_game_unified.core.environment_trace import ProbeError

    adb = tmp_path / "adb.exe"
    adb.touch()
    first, second = "emulator-5554", "emulator-5556"
    order = (second, first) if path == "reversed" else (first, second)
    calls = []

    def read(serial, command):
        calls.append((serial, command))
        if command == confirmed_alias_query(PKG):
            assert path == "startup"
            return alias_output(pid=123 if serial == first else "123 77?")
        if command == transport.FOREGROUND_QUERY:
            return f"mResumedActivity: ActivityRecord{{77 u0 {PKG}/.Game t42}}".encode()
        if command == transport.BOOT_QUERY:
            return BOOT
        assert command == f"pidof {PKG}"
        return b"3231" if serial == first else output

    def cli(_, args, **kwargs):
        if args == ["devices"]:
            return subprocess.CompletedProcess(args, 0, "".join(f"{s} device\n" for s in order).encode(), b"")
        assert path != "maa" and args[0] == "-s" and args[2] == "shell"
        data = read(args[1], " ".join(args[3:]))
        if args[1] == second and args[3] == "pidof":
            return subprocess.CompletedProcess(args, rc, data, error)
        return subprocess.CompletedProcess(args, 0, data, b"")

    def controller(_, serial, extras):
        def shell(command, timeout):
            originals = (transport.FOREGROUND_QUERY, transport.BOOT_QUERY, f"pidof {PKG}", confirmed_alias_query(PKG))
            original = next(cmd for cmd in originals if transport.maa_shell_command(cmd) == command)
            data = read(serial, original)
            status = rc if serial == second and original.startswith("pidof ") else 0
            stderr = error if serial == second and original.startswith("pidof ") else b""
            wire = data + f"\nARKY_READ_STATUS={status}\n".encode() + stderr
            return SimpleNamespace(done=True, succeeded=True, get=lambda: wire.decode())
        return SimpleNamespace(post_shell=shell)

    monkeypatch.setattr(transport, "_existing_client", lambda *_: pytest.fail("unexpected socket"))
    monkeypatch.setattr(maa_discovery, "read_only_controller", controller)
    with pytest.raises(ProbeError, match="重新检测") as caught:
        if path == "startup":
            monkeypatch.setenv("ADB_SERVER_SOCKET", "tcp:127.0.0.1:5037")
            monkeypatch.setattr(window, "_run", cli)
            monkeypatch.setattr(window, "_adb_version", lambda _: "1.0.41")
            config = AdbConnection(str(adb), first, expected_package=PKG, expected_boot_identity=DIGEST)
            window.Epic7Window(connection=config)
        else:
            runner = cli
            if path == "maa":
                runner = DetectionRunner(cli)
                runner._disabled = False
                runner._native_shell = True
            discover_game_device(adb, runner=runner, selected_serial=first if path == "manual" else "")
    assert caught.value.code == "ENV-ADB-002"
    assert (second, f"pidof {PKG}") in calls
    if path == "startup":
        assert calls[:2] == [(s, confirmed_alias_query(PKG)) for s in order]


@pytest.mark.parametrize("count", [1, 2, 4])
def test_recheck_one_list_and_one_grouped_query_per_alias(count):
    calls = []
    serials = [f"127.0.0.1:{5555+i}" for i in range(count)]
    def runner(adb, args, **kwargs):
        calls.append(args)
        if args == ["devices"]:
            output = "\n".join(f"{s}\tdevice" for s in serials).encode()
        else:
            assert args[-1] == confirmed_alias_query(PKG)
            output = alias_output()
        return subprocess.CompletedProcess(args, 0, output, b"")
    result = reuse_confirmed_game_device(Path("adb.exe"), serials[-1], PKG, DIGEST, runner)
    assert result is not None and result.serial == serials[-1] and result.game_pid == 123
    assert len(calls) == count + 1
    assert calls[1][1] == serials[-1]


@pytest.mark.parametrize("bad", [alias_output(boot=b"abcdefab-1234-1234-1234-123456789abc"),
                                 alias_output(pid=124), alias_output(package="other.game"), b"bad"])
def test_distinct_or_unproved_alias_requires_full_discovery(bad):
    def runner(adb, args, **kwargs):
        if args == ["devices"]:
            output = b"one\tdevice\ntwo\tdevice\n"
        else:
            output = alias_output() if args[1] == "one" else bad
        return subprocess.CompletedProcess(args, 0, output, b"")
    assert reuse_confirmed_game_device(Path("adb.exe"), "one", PKG, DIGEST, runner) is None


@pytest.mark.parametrize("other, same", [("456 123", True), ("123 789", False), ("123", False)])
def test_discovery_and_recheck_compare_the_complete_pid_set(other, same):
    def runner(adb, args, **kwargs):
        if args == ["devices"]:
            output = b"one\tdevice\ntwo\tdevice\n"
        else:
            pid = "123 456" if args[1] == "one" else other
            if args[-1] == confirmed_alias_query(PKG):
                output = alias_output(pid=pid)
            elif "boot_id" in args[-1]:
                output = BOOT
            else:
                assert args[3:] == ["pidof", PKG]
                output = pid.encode()
        return subprocess.CompletedProcess(args, 0, output, b"")

    adb = Path("adb.exe")
    reused = reuse_confirmed_game_device(adb, "one", PKG, DIGEST, runner)
    if same:
        assert reused == discover_game_device(adb, game_packages=(PKG,), runner=runner)
        assert reused.serial == "one"
    else:
        assert reused is None
        with pytest.raises(EmulatorNotFound, match="多个"):
            discover_game_device(adb, game_packages=(PKG,), runner=runner)


def test_previously_confirmed_window_reuses_identity_and_keeps_runtime_cli(tmp_path, monkeypatch):
    from auto_game_unified.core import window
    from auto_game_unified.core.adb_connection import AdbConnection

    adb = tmp_path / "adb.exe"
    adb.touch()
    serial = "127.0.0.1:5555"
    cli_calls = []
    def cli(path, args, **kwargs):
        cli_calls.append(args)
        output = (f"{serial}\tdevice\n".encode() if args == ["devices"] else
                  alias_output() if args[-1] == confirmed_alias_query(PKG) else b"ping\n")
        return subprocess.CompletedProcess(args, 0, output, b"")
    monkeypatch.setattr(window, "_run", cli)
    monkeypatch.setattr(window, "_adb_version", lambda *a: pytest.fail("repeat executable version"))
    monkeypatch.setattr(window, "discover_game_device", lambda *a, **k: pytest.fail("repeat complete discovery"))
    # Existing-service failure is safe and does not change the grouped query.
    monkeypatch.setenv("ADB_SERVER_SOCKET", "tcp:127.0.0.1:5037")
    config = AdbConnection(str(adb), serial, expected_package=PKG, expected_boot_identity=DIGEST)
    subject = window.Epic7Window(connection=config)
    assert subject.confirmed_connection() == config
    assert subject.adb_client.device.game_pid == 123
    assert len(cli_calls) == 2
    subject.ensure_input_channel()
    assert cli_calls[-1] == ["-s", serial, "shell", "echo", "ping"]


@pytest.mark.parametrize("count", [1, 3, 4])
def test_grouped_recheck_same_target_as_original_with_fewer_cli_calls(count):
    from auto_game_unified.core.emulator_adb import discover_game_device
    serials = [f"127.0.0.1:{5555+i}" for i in range(count)]
    calls = []
    def runner(adb, args, **kwargs):
        calls.append(args)
        if args == ["devices"]:
            output = "\n".join(f"{s}\tdevice" for s in serials).encode()
        elif args[-1] == confirmed_alias_query(PKG):
            output = alias_output()
        elif "dumpsys" in args:
            output = f"mResumedActivity: ActivityRecord{{123 u0 {PKG}/.Main t1}}\n".encode()
        elif "pidof" in args:
            output = b"123\n"
        else:
            output = BOOT + b"\n"
        return subprocess.CompletedProcess(args, 0, output, b"")
    old = discover_game_device(Path("adb.exe"), runner=runner, selected_serial=serials[-1], expected_package=PKG)
    old_calls = len(calls)
    calls.clear()
    new = reuse_confirmed_game_device(Path("adb.exe"), serials[-1], PKG, DIGEST, runner)
    assert old == new
    assert len(calls) == count + 1 < old_calls
