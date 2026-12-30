"""MaaToolkit boundary tests, without using any real emulator."""
import json
import subprocess
from types import SimpleNamespace

import pytest

from auto_game_unified.core import emulator_adb, maa_discovery as maa, window
from auto_game_unified.core.adb_connection import AdbConnection
from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment


def _device(tool, address):
    from maa.toolkit import AdbDevice
    return AdbDevice("private-device-name", tool, address, 64, 2**64 - 1,
                     {"extras": {"mumu": {"index": 0, "path": str(tool.parent)}}})


def _finder_output(monkeypatch, rows):
    def run(*args, **kwargs):
        kwargs["stdout"].write(b"native output\nARKY_MAA=" + json.dumps(rows).encode() + b"\n")
        return subprocess.CompletedProcess([], 0)
    monkeypatch.setattr(maa.subprocess, "run", run)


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
    rows = [[str(tool), serial, "private-device-name", 64, 2**64 - 1,
             {"extras": {"mumu": {"index": 0, "path": str(tool.parent)}}}] for serial in (
        "127.0.0.1:5555", "127.0.0.1:5555", "192.168.0.1:5555", "emulator-5556",
        "127.0.0.1:123456", "usb", "emulator-xx", "127.0.0.1:5037")]
    rows.extend([[path, "emulator-5554", "", 1, 2, {}] for path in ("adb.exe", str(tmp_path / "other.exe"))])
    _finder_output(monkeypatch, rows)
    assert maa.scan() == (_device(tool, "127.0.0.1:5555"), _device(tool, "emulator-5556"))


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


def test_current_empty_service_is_not_touched_by_global_framework(monkeypatch):
    monkeypatch.setattr(maa, "_existing_client", lambda _: SimpleNamespace(list=lambda: []))
    monkeypatch.setattr(maa, "scan", lambda: pytest.fail("global native scan may replace live ADB server"))
    assert maa.auto_candidates() is None


def test_selects_framework_tool_matching_active_service(tmp_path, monkeypatch):
    old, modern = tmp_path / "HD-Adb.exe", tmp_path / "adb.exe"
    old.touch()
    modern.touch()
    a, b = "127.0.0.1:5555", "127.0.0.1:16384"
    monkeypatch.setattr(maa, "auto_candidates", lambda: (_device(old, a), _device(modern, b)))
    monkeypatch.setattr(maa, "_existing_client", lambda _: SimpleNamespace(server_version=lambda: 41))
    monkeypatch.setattr(window, "_adb_version", lambda path: "1.0.36" if path == old else "1.0.41")
    monkeypatch.setattr(window, "find_adb", lambda **_: pytest.fail("framework supplied a compatible tool"))

    class Chosen(Exception):
        pass

    def choose(adb, **kwargs):
        assert adb == modern
        raise Chosen

    monkeypatch.setattr(window, "discover_game_device", choose)
    with pytest.raises(Chosen):
        window.Epic7Window(connection=AdbConnection())


@pytest.mark.parametrize("tool, port", [("adb.exe", 5555), ("HD-Adb.exe", 5565), ("adb.exe", 16448)])
def test_framework_path_and_endpoint_reach_real_game_identity_check(tmp_path, monkeypatch, tool, port):
    adb = tmp_path / "模拟器" / tool
    adb.parent.mkdir()
    adb.touch()
    serial = f"127.0.0.1:{port}"
    state = {"connected": False}
    monkeypatch.setattr(maa, "auto_candidates", lambda: (_device(adb, serial),))
    monkeypatch.setattr(window, "find_adb", lambda: pytest.fail("framework path should win"))
    monkeypatch.setattr(maa, "active_server_protocol", lambda: None)
    monkeypatch.setattr(window, "_adb_version", lambda path: "1.0.41" if path == adb else None)
    def connect(device, **kwargs):
        assert device == _device(adb, serial)
        state["connected"] = True
        return True, ""
    monkeypatch.setattr(maa, "connect", connect)
    monkeypatch.setattr(maa, "read_only_controller", lambda *_: (_ for _ in ()).throw(OSError()))
    from auto_game_unified.core import adb_detection_transport
    monkeypatch.setattr(adb_detection_transport, "_existing_client", lambda _: None)

    monkeypatch.setattr(emulator_adb, "_local_emulator_ports",
                        lambda *_: pytest.fail("MAA candidate must not be re-discovered by the old provider"))
    def run(path, args, **kwargs):
        assert path == adb
        if args == ["devices"]:
            data = f"{serial} device" if state["connected"] else ""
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
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports",
                        lambda *_: pytest.fail("must not supplement the MAA list"))
    connected = already_connected

    def run(path, args, **kwargs):
        nonlocal connected
        if args == ["connect", "127.0.0.1:5555"]:
            connected = True
        else:
            assert args == ["devices"]
        return subprocess.CompletedProcess(args, 0, b"127.0.0.1:5557 device" if connected else b"", b"")

    with pytest.raises(emulator_adb.EmulatorNotFound, match="端口归属"):
        candidates = (_device(adb, "127.0.0.1:5555"),)
        emulator_adb.discover_game_device(adb, runner=run, maa_candidates=candidates)


@pytest.mark.parametrize("first_running", [True, False])
def test_framework_only_connects_reported_targets_then_checks_games_once(monkeypatch, tmp_path, first_running):
    adb = tmp_path / "adb.exe"
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", lambda *_: [5555, 5557, 5601])
    connected = False
    checked = []

    def run(path, args, **kwargs):
        nonlocal connected
        if args == ["devices"]:
            data = "127.0.0.1:5555 device" + ("\n127.0.0.1:5557 device" if connected else "")
        elif args[0] == "connect":
            assert args == ["connect", "127.0.0.1:5557"]
            connected = True
            data = "connected"
        elif "dumpsys" in args:
            checked.append(args[1])
            data = "mResumedActivity: ActivityRecord{123 u0 com.stove.epic7.google/.Main t1}"
            if not first_running and args[1].endswith("5555"):
                data = data.replace("com.stove.epic7.google", "com.android.launcher")
        elif "pidof" in args:
            data = "22" if args[1].endswith("5555") else "33"
        else:
            data = "12345678-1234-1234-1234-123456789abc"
        return subprocess.CompletedProcess(args, 0, data.encode(), b"")

    candidates = tuple(_device(adb, f"127.0.0.1:{port}") for port in (5555, 5557))
    if first_running:
        with pytest.raises(emulator_adb.EmulatorNotFound, match="多个"):
            emulator_adb.discover_game_device(adb, runner=run, maa_candidates=candidates)
    else:
        device = emulator_adb.discover_game_device(adb, runner=run, maa_candidates=candidates)
        assert device.serial == "127.0.0.1:5557"
    assert connected
    assert checked == ["127.0.0.1:5555", "127.0.0.1:5557"]


@pytest.mark.parametrize("scenario", ["same_boot_pid", "different_boot", "different_pid", "no_game",
                                     "only_extra_game", "remote"])
def test_framework_online_alias_is_read_only_and_requires_identity(tmp_path, monkeypatch, scenario):
    adb = tmp_path / "adb.exe"
    expected = "127.0.0.1:16384"
    extra = "192.168.1.5:5555" if scenario == "remote" else "emulator-5554"
    primary_boot = "12345678-1234-1234-1234-123456789abc"
    extra_boot = "abcdef98-7654-3210-abcd-123456789abc" if scenario == "different_boot" else primary_boot
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", lambda *_: pytest.fail("old discovery"))
    calls = []

    def run(path, args):
        calls.append(args)
        if args == ["devices"]:
            # The device list can gain a second alias as soon as the native
            # framework connects, with a different order than the report.
            data = f"{extra} device\n{expected} device"
        elif args[0] == "-s":
            assert scenario != "remote"
            is_extra = args[1] == extra
            if "dumpsys" in args:
                absent = (is_extra and scenario == "no_game") or (not is_extra and scenario == "only_extra_game")
                package = "com.android.launcher" if absent else "com.stove.epic7.google"
                data = f"mResumedActivity: ActivityRecord{{123 u0 {package}/.Main t1}}"
            elif "pidof" in args:
                data = "43" if is_extra and scenario == "different_pid" else "42"
            else:
                assert args[-1].endswith("boot_id")
                data = extra_boot if is_extra else primary_boot
        else:
            pytest.fail(f"Unexpected operation {args}")
        return subprocess.CompletedProcess(args, 0, data.encode(), b"")

    candidates = (_device(adb, expected),)
    if scenario in {"same_boot_pid", "no_game"}:
        assert emulator_adb.discover_game_device(adb, runner=run, maa_candidates=candidates).serial == expected
    else:
        with pytest.raises(emulator_adb.EmulatorNotFound) as caught:
            emulator_adb.discover_game_device(adb, runner=run, maa_candidates=candidates)
        assert caught.value.code == ("ENV-ADB-008" if scenario in {"only_extra_game", "remote"} else "ENV-GAME-003")
    assert not any(a[0] == "connect" for a in calls)


@pytest.mark.parametrize("state,code", [("offline", "ENV-ADB-004"), ("unauthorized", "ENV-ADB-005")])
def test_framework_does_not_retry_listed_tcp_device(tmp_path, monkeypatch, state, code):
    adb = tmp_path / "adb.exe"
    serial = "127.0.0.1:5555"
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", lambda *_: [5555, 5601])

    def run(path, args):
        assert args == ["devices"]
        return subprocess.CompletedProcess(args, 0, f"{serial} {state}".encode(), b"")

    with pytest.raises(emulator_adb.EmulatorNotFound) as caught:
        emulator_adb.discover_game_device(adb, runner=run, maa_candidates=(_device(adb, serial),))
    assert caught.value.code == code


def test_conflicting_device_states_block_game_queries(tmp_path):
    adb = tmp_path / "adb.exe"
    serial = "emulator-5554"

    def run(path, args):
        assert args == ["devices"]
        output = f"{serial} device\n{serial} offline\n"
        return subprocess.CompletedProcess(args, 0, output.encode(), b"")

    with pytest.raises(emulator_adb.EmulatorNotFound) as caught:
        emulator_adb.discover_game_device(adb, runner=run, maa_candidates=(_device(adb, serial),))
    assert caught.value.code == "ENV-ADB-008"


@pytest.mark.parametrize("port", [None, 5038])
def test_explicit_incompatible_tool_does_not_restart_active_server(tmp_path, monkeypatch, port):
    adb = tmp_path / "HD-Adb.exe"
    adb.touch()
    monkeypatch.setattr(maa, "active_server_protocol", lambda *_: 41)
    monkeypatch.setattr(maa, "auto_candidates", lambda: pytest.fail("explicit path must not scan globally"))
    monkeypatch.setattr(window, "_adb_version", lambda _: "1.0.36")
    monkeypatch.setattr(window, "discover_game_device", lambda *_a, **_k: pytest.fail("would restart ADB"))
    with pytest.raises(emulator_adb.EmulatorNotFound) as caught:
        window.Epic7Window(connection=AdbConnection.manual(str(adb), "127.0.0.1:5555", port))
    assert caught.value.code == "ENV-ADB-002"


def test_bound_target_skips_framework(tmp_path, monkeypatch):
    monkeypatch.setattr(maa, "auto_candidates", lambda: pytest.fail("cannot change the bound device"))
    monkeypatch.setattr(maa, "active_server_protocol", lambda *_: None)
    monkeypatch.setattr(window, "_adb_version", lambda _: None)
    with pytest.raises(emulator_adb.EmulatorNotFound):
        window.Epic7Window(connection=AdbConnection.manual(str(tmp_path / "adb.exe"), "127.0.0.1:5555"))


def test_manager_conflict_is_not_overridden_by_compatibility_fallback(tmp_path, monkeypatch):
    from auto_game_unified.core.emulator_discovery import ReportedPort
    from auto_game_unified.tests.test_emulator_discovery import _listener, _process, _snapshot
    adb = tmp_path / "adb.exe"
    adb.touch()
    _snapshot(monkeypatch, [_process(1, "dnplayer.exe", tmp_path / "dnplayer.exe"),
                            _process(2, "LdVBoxHeadless.exe", tmp_path / "LdVBoxHeadless.exe")],
              [_listener(2, 5555), _listener(2, 5557)])
    monkeypatch.setattr(emulator_adb, "reported_ports", lambda *_: {
        "ldplayer": {ReportedPort(5555, owner_pid=3)}})
    assert emulator_adb._local_emulator_ports(adb) == [5557]


def test_finder_trace_distinguishes_raw_and_rejected_without_paths(tmp_path, monkeypatch):
    tool = tmp_path / "private-machine-path" / "adb.exe"
    tool.parent.mkdir()
    tool.touch()
    rows = [[str(tool), "127.0.0.1:16384"], [str(tool), "127.0.0.1:16384"],
            [str(tool), "192.168.1.1:16384"], [str(tool), "127.0.0.1:5037"],
            [str(tool.parent / "missing.exe"), "127.0.0.1:5555"], [None, 1]]
    _finder_output(monkeypatch, [row + ["private-device-name", 64, 2**64 - 1,
                                      {"extras": {"mumu": {"index": 0, "path": str(tool.parent)}}}]
                                 for row in rows])
    trace = EnvironmentTrace("emulator", "manual")
    with collect_environment(trace):
        assert maa.scan() == (_device(tool, "127.0.0.1:16384"),)
    assert "private-device-name" not in str(trace.events)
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


@pytest.mark.parametrize("state,code", [("device", None), ("offline", "ENV-ADB-004"),
                                        ("unauthorized", "ENV-ADB-005"), ("missing", "ENV-ADB-003")])
def test_emulator_serial_is_not_a_tcp_port(monkeypatch, tmp_path, state, code):
    adb = tmp_path / "adb.exe"
    serial = "emulator-5554"
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", lambda *_: pytest.fail("serial is not a port"))
    def run(path, args):
        if args == ["devices"]:
            output = f"{serial} {state}".encode() if state != "missing" else b""
        else:
            assert args[:3] == ["-s", serial, "shell"]
            output = b"42"
        return subprocess.CompletedProcess(args, 0, output, b"")

    def discover():
        return emulator_adb.discover_game_device(adb, runner=run, maa_candidates=(_device(adb, serial),))
    if code:
        with pytest.raises(emulator_adb.EmulatorNotFound) as caught:
            discover()
        assert caught.value.code == code
    else:
        assert discover().serial == serial


def test_finder_does_not_wait_for_inherited_output_handles(monkeypatch):
    import sys
    from time import monotonic

    original = subprocess.run
    # A long-running ADB server may inherit the finder's redirected handles.
    child = ("import subprocess,sys;subprocess.Popen([sys.executable,'-c','import time;time.sleep(4)'],"
             "stdout=sys.stdout,stderr=sys.stderr);print('ARKY_MAA=[]')")
    def run(args, **kwargs):
        return original([sys.executable, "-c", child], **kwargs)

    monkeypatch.setattr(maa.subprocess, "run", run)
    started = monotonic()
    assert maa.scan() == ()
    assert monotonic() - started < 3


def test_cli_probe_does_not_wait_for_inherited_output_handles(monkeypatch, tmp_path):
    import sys
    from time import monotonic

    original = subprocess.run
    child = ("import subprocess,sys;subprocess.Popen([sys.executable,'-c','import time;time.sleep(4)'],"
             "stdout=sys.stdout,stderr=sys.stderr);print('devices');print('warning',file=sys.stderr)")
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: original([sys.executable, "-c", child], **kw))
    started = monotonic()
    result = emulator_adb._run(tmp_path / "adb.exe", ["devices"], timeout=3)
    assert monotonic() - started < 3
    assert result.stdout.strip() == b"devices" and result.stderr.strip() == b"warning"


@pytest.mark.parametrize("native", [True, False])
def test_connection_round_never_selects_partial_result_after_budget(monkeypatch, tmp_path, native):
    from auto_game_unified.core import adb_detection_transport as transport

    adb = tmp_path / "adb.exe"
    ports = list(range(16000, 16016))
    candidates = tuple(_device(adb, f"127.0.0.1:{p}") for p in ports) if native else ()
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", lambda *_: ports)
    elapsed = 0
    attempts = []

    def slow(serial):
        nonlocal elapsed
        attempts.append(serial)
        elapsed += 20
        raise subprocess.TimeoutExpired(serial, 20)

    def run(path, args, **kwargs):
        if args[0] == "connect":
            assert not native
            slow(args[1])
        if args == ["devices"]:
            output = "".join(f"{s} device\n" for s in attempts)
        else:
            output = "42"
        return subprocess.CompletedProcess(args, 0, output.encode(), b"")

    monkeypatch.setattr(emulator_adb, "monotonic", lambda: elapsed)
    monkeypatch.setattr(maa, "connect", lambda device, **kwargs: slow(device.address))
    runner = transport.DetectionRunner(run, candidates=candidates)
    with pytest.raises(emulator_adb.EmulatorNotFound) as caught:
        emulator_adb.discover_game_device(adb, runner=runner, maa_candidates=candidates)
    assert caught.value.code == "ENV-ADB-006"
    assert attempts == ["127.0.0.1:16000"]


def test_connection_round_passes_only_remaining_budget_to_native(monkeypatch, tmp_path):
    from auto_game_unified.core import adb_detection_transport as transport
    adb = tmp_path / "adb.exe"
    adb.touch()
    candidates = tuple(_device(adb, f"127.0.0.1:{port}") for port in (5555, 5556, 5557))
    ticks = [0.0]
    attempts = []

    def connect(device, *, timeout=20.0):
        attempts.append((device.address, timeout))
        ticks[0] += 11.0
        raise subprocess.TimeoutExpired(device.address, timeout)

    def run(path, args, **kwargs):
        assert args == ["devices"]
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(emulator_adb, "monotonic", lambda: ticks[0])
    monkeypatch.setattr(maa, "connect", connect)
    runner = transport.DetectionRunner(run, candidates=candidates)
    with pytest.raises(emulator_adb.EmulatorNotFound) as caught:
        emulator_adb.discover_game_device(adb, runner=runner, maa_candidates=candidates)
    assert caught.value.code == "ENV-ADB-006"
    assert attempts == [("127.0.0.1:5555", 20.0), ("127.0.0.1:5556", 9.0)]


def test_different_vendor_tools_keep_native_connection_without_mixing_descriptor(monkeypatch, tmp_path):
    from auto_game_unified.core import adb_detection_transport as transport

    first = _device(tmp_path / "HD-Adb.exe", "127.0.0.1:5555")
    other = _device(tmp_path / "adb.exe", "127.0.0.1:16384")
    first.adb_path.touch()
    other.adb_path.touch()
    calls = []

    def connect(device, **kwargs):
        calls.append(("descriptor", device.adb_path, device.address, device.config))
        return True, ""

    def connect_endpoint(adb, address, **kwargs):
        calls.append(("generic", adb, address, kwargs))
        return True, ""

    monkeypatch.setattr(maa, "connect", connect)
    monkeypatch.setattr(maa, "connect_endpoint", connect_endpoint, raising=False)
    runner = transport.DetectionRunner(lambda *_: pytest.fail("unexpected CLI"), candidates=(first, other))
    for d in (first, other):
        runner(first.adb_path, ["connect", d.address])
    assert calls[0] == ("descriptor", first.adb_path, first.address, first.config)
    assert calls[1][:3] == ("generic", first.adb_path, other.address)
    assert not calls[1][3].get("extras")


def test_compatible_fallback_target_still_uses_native_controller(monkeypatch, tmp_path):
    from auto_game_unified.core import adb_detection_transport as transport
    adb = tmp_path / "adb.exe"
    adb.touch()
    calls = []

    def native(path, address, **kwargs):
        calls.append((path, address))
        return True, ""

    monkeypatch.setattr(maa, "connect_endpoint", native, raising=False)
    runner = transport.DetectionRunner(lambda *_: pytest.fail("legacy CLI connection not needed"))
    result = runner(adb, ["connect", "127.0.0.1:16448"])
    assert result.returncode == 0 and calls == [(adb, "127.0.0.1:16448")]


def test_pending_maa_read_does_not_wait_or_consume_late_output(monkeypatch, tmp_path):
    from auto_game_unified.core import adb_detection_transport as transport

    adb = tmp_path / "adb.exe"
    adb.touch()
    job = SimpleNamespace(done=False, wait=lambda: pytest.fail("unbounded wait"))
    monkeypatch.setattr(maa, "read_only_controller", lambda *_: SimpleNamespace(post_shell=lambda *_: job))
    monkeypatch.setattr(transport, "_existing_client", lambda _: None)
    result = subprocess.CompletedProcess([], 0, b"verified", b"")
    runner = transport.DetectionRunner(lambda *a, **kw: result)
    runner._native_shell = True
    assert runner(adb, ["-s", "emulator-5554", "shell", "wm density"], timeout=0.01) is result
    assert not runner._native_shell


def test_mumu_manager_endpoint_avoids_other_listeners_of_same_instance(tmp_path, monkeypatch):
    from auto_game_unified.core.emulator_discovery import ReportedPort
    from auto_game_unified.tests.test_emulator_discovery import _listener, _process, _snapshot
    adb = tmp_path / "nx_main" / "adb.exe"
    adb.parent.mkdir()
    adb.touch()
    exe = tmp_path / "nx_device" / "15.0" / "shell" / "MuMuNxDevice.exe"
    _snapshot(monkeypatch, [_process(1, exe.name, exe), _process(2, exe.name, exe)],
              [_listener(1, port) for port in (5555, 7555, 16384)] + [_listener(2, 16448)])
    monkeypatch.setattr(emulator_adb, "reported_ports", lambda *_: {
        "mumu_nx": {ReportedPort(16384, install_root=tmp_path)}})
    assert emulator_adb._local_emulator_ports(adb) == [16384, 16448]


def test_emulator_serial_does_not_confirm_a_timed_out_tcp_connection(monkeypatch, tmp_path):
    adb = tmp_path / "adb.exe"
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", lambda *_: [5555])
    connected = False
    def run(path, args):
        nonlocal connected
        if args[0] == "connect":
            connected = True
            raise subprocess.TimeoutExpired(args, 20)
        if args == ["devices"]:
            output = b"emulator-5554 device" if connected else b""
        else:
            output = b"42"
        return subprocess.CompletedProcess(args, 0, output, b"")

    with pytest.raises(emulator_adb.EmulatorNotFound) as caught:
        emulator_adb.discover_game_device(adb, runner=run)
    assert caught.value.code == "ENV-ADB-006"


@pytest.mark.parametrize("outcome,code", [
    ("lost", "ENV-ADB-008"), ("changed", "ENV-GAME-002"), ("denied", "ENV-ADB-002"),
    ("offline", "ENV-ADB-004"), ("unauthorized", "ENV-ADB-005"), ("timeout", "ENV-ADB-006"),
    ("unavailable", None),
])
def test_native_connection_requires_fresh_device_and_identity(tmp_path, monkeypatch, outcome, code):
    from auto_game_unified.core import adb_detection_transport
    adb = tmp_path / "adb.exe"
    adb.touch()
    serial = "127.0.0.1:16384"
    other = "127.0.0.1:16448"
    candidates = (_device(adb, serial),)
    monkeypatch.setattr(maa, "auto_candidates", lambda: candidates)
    monkeypatch.setattr(window, "_adb_version", lambda path: "1.0.41")
    monkeypatch.setattr(maa, "active_server_protocol", lambda: None)
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", lambda *_: [16384, 16448] if outcome == "lost" else [16384])
    monkeypatch.setattr(adb_detection_transport, "_existing_client", lambda _: None)
    attempted = False

    def connect(device, **kwargs):
        nonlocal attempted
        assert not attempted and device.address == serial
        attempted = True
        if outcome == "timeout":
            raise subprocess.TimeoutExpired("maa", 20)
        if outcome == "unavailable":
            raise OSError
        return True, "a" * 64 if outcome == "changed" else ""

    def run(path, args, **kwargs):
        if args == ["devices"]:
            if outcome == "lost" and attempted:
                output = f"{other} device"
            elif not attempted or outcome == "timeout":
                output = ""
            else:
                state = outcome if outcome in ("offline", "unauthorized") else "device"
                output = f"{serial} {state}"
        elif args == ["connect", serial]:
            assert outcome == "unavailable"
            output = "connected"
        elif "dumpsys" in args:
            output = "mResumedActivity: ActivityRecord{123 u0 com.stove.epic7.google/.Main t1}"
        elif "pidof" in args:
            if outcome == "denied":
                return subprocess.CompletedProcess(args, 1, b"", b"Permission denied")
            output = "42"
        else:
            assert args[-1].endswith("boot_id")
            output = "12345678-1234-1234-1234-123456789abc"
        return subprocess.CompletedProcess(args, 0, output.encode(), b"")

    monkeypatch.setattr(maa, "connect", connect)
    monkeypatch.setattr(maa, "read_only_controller", lambda *_: (_ for _ in ()).throw(OSError()))
    monkeypatch.setattr(window, "_run", run)
    if code:
        with pytest.raises(emulator_adb.ProbeError) as caught:
            window.Epic7Window(connection=AdbConnection())
        assert caught.value.code == code
    else:
        assert window.Epic7Window(connection=AdbConnection()).connection.serial == serial
    assert attempted


def test_mumu_toolkit_config_does_not_require_process_or_listener_visibility(tmp_path, monkeypatch):
    from maa.toolkit import AdbDevice
    root = tmp_path / "MuMu"
    adb = root / "nx_main" / "adb.exe"
    adb.parent.mkdir(parents=True)
    adb.touch()
    config = {"extras": {"mumu": {"enable": True, "index": 0, "path": str(root)}}}
    serial = "127.0.0.1:16384"
    target = AdbDevice("MuMu", adb, serial, 64, 1, config)
    monkeypatch.setattr(emulator_adb.psutil, "process_iter", lambda *_: pytest.fail("duplicate process discovery"))
    monkeypatch.setattr(emulator_adb.psutil, "net_connections", lambda **_: pytest.fail("duplicate listener discovery"))
    monkeypatch.setattr(emulator_adb, "reported_ports", lambda *_: pytest.fail("duplicate vendor lookup"))

    def run(path, args):
        assert path == adb
        output = f"{serial} device" if args == ["devices"] else "42"
        return subprocess.CompletedProcess(args, 0, output.encode(), b"")

    result = emulator_adb.discover_game_device(adb, runner=run, maa_candidates=(target,))
    assert result.serial == serial


def test_maa_shell_handles_environment_reads_without_cli_or_socket(tmp_path, monkeypatch):
    from auto_game_unified.core import adb_detection_transport as transport
    from maa import controller

    adb = tmp_path / "adb.exe"
    adb.touch()
    serial = "emulator-5554"
    calls = []
    def shell(cmd, timeout):
        calls.append((cmd, timeout))
        return SimpleNamespace(done=True, succeeded=True, get=lambda: "result\nARKY_READ_STATUS=0\n")
    monkeypatch.setattr(controller, "AdbController", lambda *a, **kw: SimpleNamespace(post_shell=shell))
    monkeypatch.setattr(transport, "_existing_client", lambda *_: pytest.fail("unexpected socket call"))
    runner = transport.DetectionRunner(lambda *_: pytest.fail("unexpected CLI call"), candidates=(_device(adb, serial),))
    for command in (transport.FOREGROUND_QUERY, "pidof com.stove.epic7.google", transport.BOOT_QUERY, "wm density"):
        assert runner(adb, ["-s", serial, "shell", command]).stdout == b"result"
        assert calls[-1] == (transport.maa_shell_command(command), 3000)


@pytest.mark.parametrize("native_output,rc,stdout,stderr", [
    ("42\n\nARKY_READ_STATUS=0\n", 0, b"42\n", b""),
    ("\nARKY_READ_STATUS=1\n", 1, b"", b""),
    ("42\n\nARKY_READ_STATUS=0\nPermission denied", 0, b"42\n", b"Permission denied"),
    ("\nARKY_READ_STATUS=127\npidof: not found", 127, b"", b"pidof: not found"),
])
def test_maa_read_preserves_device_status_and_stderr(tmp_path, monkeypatch, native_output, rc, stdout, stderr):
    from auto_game_unified.core import adb_detection_transport as transport

    adb = tmp_path / "adb.exe"
    adb.touch()
    command = "pidof com.stove.epic7.google"
    calls = []

    def shell(cmd, timeout):
        calls.append(cmd)
        return SimpleNamespace(done=True, succeeded=True, get=lambda: native_output)

    monkeypatch.setattr(maa, "read_only_controller", lambda *_: SimpleNamespace(post_shell=shell))
    monkeypatch.setattr(transport, "_existing_client", lambda *_: pytest.fail("complete Maa result must not be read twice"))
    runner = transport.DetectionRunner(lambda *_: pytest.fail("complete Maa result must not fall back to CLI"))
    runner._native_shell = True
    result = runner(adb, ["-s", "emulator-5554", "shell", command])
    assert (result.returncode, result.stdout, result.stderr) == (rc, stdout, stderr)
    assert len(calls) == 1 and "ARKY_READ_STATUS" in calls[0] and command in calls[0]


@pytest.mark.parametrize("native_output", ["42", "42\nARKY_READ_STATUS=999\n",
                                          "42\nARKY_READ_STATUS=0\nARKY_READ_STATUS=1\n"])
def test_maa_read_without_valid_status_uses_reliable_transport(tmp_path, monkeypatch, native_output):
    from auto_game_unified.core import adb_detection_transport as transport
    adb = tmp_path / "adb.exe"
    adb.touch()
    job = SimpleNamespace(done=True, succeeded=True, get=lambda: native_output)
    monkeypatch.setattr(maa, "read_only_controller", lambda *_: SimpleNamespace(post_shell=lambda *_: job))
    monkeypatch.setattr(transport, "_existing_client", lambda *_: None)
    verified = subprocess.CompletedProcess([], 1, b"", b"Permission denied")
    runner = transport.DetectionRunner(lambda *_: verified)
    runner._native_shell = True
    assert runner(adb, ["-s", "emulator-5554", "shell", "pidof com.stove.epic7.google"]) is verified


def test_maa_empty_pid_output_needs_explicit_status(tmp_path, monkeypatch):
    from auto_game_unified.core import adb_detection_transport as transport
    adb = tmp_path / "adb.exe"
    adb.touch()
    serial = "emulator-5554"
    empty = SimpleNamespace(done=True, succeeded=True, get=lambda: "")
    monkeypatch.setattr(maa, "read_only_controller", lambda *_: SimpleNamespace(post_shell=lambda *_: empty))
    monkeypatch.setattr(transport, "_existing_client", lambda _: None)
    denied = subprocess.CompletedProcess([], 1, b"", b"Permission denied")
    runner = transport.DetectionRunner(lambda *_: denied, candidates=(_device(adb, serial),))
    assert runner(adb, ["-s", serial, "shell", "pidof", "com.stove.epic7.google"]) is denied


def test_connector_uses_read_only_controller_and_keeps_identity_private(tmp_path, monkeypatch, capsys):
    import hashlib
    import io
    import sys
    from maa import controller

    device = _device(tmp_path / "adb.exe", "127.0.0.1:16384")
    boot = "12345678-1234-1234-1234-123456789abc"
    ok = SimpleNamespace(wait=lambda: SimpleNamespace(succeeded=True, get=lambda: boot + "\nARKY_READ_STATUS=0\n"))

    class Controller:
        def __init__(self, path, address, **kwargs):
            assert (path, address) == (device.adb_path, device.address)
            assert kwargs["screencap_methods"] == kwargs["input_methods"] == 0
            assert kwargs["config"]["extras"] == device.config["extras"]
            assert kwargs["config"]["command"]["KillServer"] == ["{ADB}", "version"]

        def post_connection(self):
            return ok

        def post_shell(self, command, timeout):
            assert command == maa.maa_shell_command(maa.BOOT_QUERY) and timeout == 3000
            return ok

    def invoke(mode, timeout, data):
        assert mode == "--maa-connect" and timeout == 20
        monkeypatch.setattr(sys, "stdin", io.StringIO(data.decode()))
        assert maa.run_connector() == 0
        return subprocess.CompletedProcess([], 0, capsys.readouterr().out.split("ARKY_MAA=")[1].encode())

    monkeypatch.setattr(controller, "AdbController", Controller)
    monkeypatch.setattr(maa, "_invoke", invoke)
    trace = EnvironmentTrace("emulator", "manual")
    digest = hashlib.sha256(boot.encode()).hexdigest()
    with collect_environment(trace):
        assert maa.connect(device) == (True, digest)
    for private in (str(tmp_path), device.name, device.address, boot, digest):
        assert private not in str(trace.events)


def test_native_sdk_controller_contract_with_isolated_adb(tmp_path):
    """Run the pinned native SDK against a local test executable, never a device."""
    import sys

    pytest.importorskip("maa")
    from auto_game_unified.core.adb_detection_transport import maa_shell_command, maa_shell_result
    (tmp_path / "wrapped-query.txt").write_text(
        maa_shell_command("pidof com.stove.epic7.google"), encoding="utf-8",
    )
    helper = tmp_path / "fake_adb.py"
    helper.write_text(
        """import json
import os
from pathlib import Path
import sys
import time
base = Path(__file__).parent
args = sys.argv[1:]
# The monitor and probes may run concurrently. Never share an append handle.
record = base / f'call-{time.monotonic_ns():020d}-{os.getpid()}.json'
record.write_text(json.dumps(args), encoding='utf-8')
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
elif args == ['shell', (base / 'wrapped-query.txt').read_text(encoding='utf-8')]:
    sys.stdout.buffer.write(b'42\\n\\nARKY_READ_STATUS=0\\nPermission denied')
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
assert shell.done and shell.succeeded and shell.get().strip() == 'arky_probe'
receipt = controller.post_shell((base / 'wrapped-query.txt').read_text(encoding='utf-8'), 3000).wait()
assert receipt.succeeded
(base / 'wrapped-receipt.txt').write_bytes(receipt.get().encode())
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
    calls = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(tmp_path.glob("call-*.json"))]
    inputs = [call for call in calls if call[0] in {"click", "swipe", "key"}]
    assert inputs == [["click", "1800", "900"], ["swipe", "1200", "900", "1200", "200", "350"], ["key", "4"]]
    assert ["kill-server"] not in calls
    receipt = maa_shell_result([], (tmp_path / "wrapped-receipt.txt").read_bytes().decode())
    assert receipt is not None
    assert (receipt.returncode, receipt.stdout, receipt.stderr) == (0, b"42\n", b"Permission denied")
