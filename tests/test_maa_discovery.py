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


def test_finder_trace_distinguishes_raw_and_rejected_without_paths(tmp_path, monkeypatch):
    tool = tmp_path / "private-machine-path" / "adb.exe"
    tool.parent.mkdir()
    tool.touch()
    rows = [[str(tool), "127.0.0.1:16384"], [str(tool), "127.0.0.1:16384"],
            [str(tool), "192.168.1.1:16384"], [str(tool), "127.0.0.1:5037"],
            [str(tool.parent / "missing.exe"), "127.0.0.1:5555"], [None, 1]]
    monkeypatch.setattr(maa.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(
        [], 0, b"ARKY_MAA=" + json.dumps(rows).encode() + b"\n", b""))
    trace = EnvironmentTrace("emulator", "manual")
    with collect_environment(trace):
        assert maa.scan() == ((tool, 16384),)
    result = next(e for e in trace.events if e["event"] == "maa_discovery")
    assert result["raw_count"] == 6 and result["count"] == 1
    assert result["duplicates"] == 1
    assert result["rejected"] == {
        "unsupported_address": 1, "invalid_port": 1, "executable_name": 1, "invalid_row": 1,
    }
    assert str(tmp_path) not in str(trace.events)
    assert "192.168.1.1" not in str(trace.events)


def test_framework_no_candidates_restores_connected_device_detection(tmp_path, monkeypatch):
    adb = tmp_path / "adb.exe"
    serial = "127.0.0.1:16384"
    # The ADB server can gain a device during the framework's discovery.
    # An empty framework result is not negative evidence about that device.
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports",
                        lambda *_: pytest.fail("an already online unique game needs no port scan"))

    def run(path, args, **kwargs):
        assert path == adb
        if args == ["devices"]:
            output = f"{serial} device"
        elif "dumpsys" in args:
            output = "mResumedActivity: ActivityRecord{123 u0 com.stove.epic7.google/.Main t1}"
        elif "pidof" in args:
            output = "22"
        else:
            pytest.fail(f"unexpected command: {args}")
        return subprocess.CompletedProcess(args, 0, output.encode(), b"")

    result = emulator_adb.discover_game_device(adb, runner=run, maa_candidates=())
    assert result.serial == serial and result.game_package == "com.stove.epic7.google"


def test_native_sdk_controller_contract_with_isolated_adb(tmp_path):
    """Run the pinned native SDK against a local test executable, never a device."""
    import sys

    pytest.importorskip("maa")
    helper = tmp_path / "fake_adb.py"
    helper.write_text(
        """import json
from pathlib import Path
import sys
base = Path(__file__).parent
args = sys.argv[1:]
with (base / 'calls.jsonl').open('a', encoding='utf-8') as out:
    out.write(json.dumps(args) + '\\n')
if args == ['connect']:
    print('connected to 127.0.0.1:16384')
elif args == ['state']:
    print('device')
elif args == ['monitor']:
    sys.stdin.buffer.read()
elif args == ['uuid']:
    print('0123456789abcdef')
elif args == ['frame']:
    sys.stdout.buffer.write((base / 'frame.png').read_bytes())
elif args == ['shell', 'echo arky_probe']:
    print('arky_probe')
elif args[0] in {'click', 'swipe', 'key'}:
    pass
else:
    sys.exit(2)
""",
        encoding="utf-8",
    )
    experiment = tmp_path / "experiment.py"
    experiment.write_text(
        """from pathlib import Path
import sys
import cv2
import numpy as np
from maa.controller import AdbController
from maa.define import MaaAdbInputMethodEnum as Input, MaaAdbScreencapMethodEnum as Cap
from maa.library import Library
base = Path(__file__).parent
assert Library.version() == 'v6.0.0'
frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
frame[:100, :100] = [31, 91, 177]
frame[1079, 1919] = [5, 10, 15]
(base / 'frame.png').write_bytes(cv2.imencode('.png', frame)[1].tobytes())
prefix = [sys.executable, str(base / 'fake_adb.py')]
commands = {
    'Connect': ['connect'], 'TestConnection': ['state'], 'Monitor': ['monitor'],
    'UUID': ['uuid'], 'ScreencapEncode': ['frame'], 'Shell': ['shell', '{CMD}'],
    'Click': ['click', '{X}', '{Y}'],
    'Swipe': ['swipe', '{X1}', '{Y1}', '{X2}', '{Y2}', '{DURATION}'],
    'ClickKey': ['key', '{KEY}'], 'KillServer': ['kill-server'],
}
controller = AdbController(
    sys.executable, '127.0.0.1:16384',
    screencap_methods=Cap.Encode, input_methods=Input.AdbShell,
    config={'command': {key: prefix + args for key, args in commands.items()}},
)
assert controller.set_screenshot_use_raw_size(True)
assert controller.post_connection().wait().succeeded
shell = controller.post_shell('echo arky_probe', 3000).wait()
assert shell.succeeded and shell.get().strip() == 'arky_probe'
capture = controller.post_screencap().wait()
assert capture.succeeded and np.array_equal(capture.get(), frame)
assert controller.post_click(1800, 900).wait().succeeded
assert controller.post_swipe(1200, 900, 1200, 200, 350).wait().succeeded
assert controller.post_click_key(4).wait().succeeded
del controller
""",
        encoding="utf-8",
    )
    result = subprocess.run([sys.executable, str(experiment)], cwd=tmp_path, capture_output=True, timeout=45)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")[-3000:]
    calls = [json.loads(line) for line in (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    inputs = [call for call in calls if call[0] in {"click", "swipe", "key"}]
    assert inputs == [["click", "1800", "900"], ["swipe", "1200", "900", "1200", "200", "350"], ["key", "4"]]
    assert ["kill-server"] not in calls
