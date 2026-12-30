"""Regression cases for gaps in the official Windows finder."""
from types import SimpleNamespace
import json

import pytest
from maa.toolkit import AdbDevice

from auto_game_unified.core import maa_discovery


def test_healthy_official_result_is_not_rescanned(monkeypatch, tmp_path):
    adb = tmp_path / "adb.exe"
    adb.touch()
    descriptor = AdbDevice("MuMuPlayer v5+", adb, "127.0.0.1:16448", 0, 0, {})
    monkeypatch.setattr(maa_discovery, "_existing_client", lambda _: SimpleNamespace(list=lambda: []))
    monkeypatch.setattr(maa_discovery, "scan", lambda: (descriptor,))
    assert maa_discovery.auto_candidates() == (descriptor,)


def test_empty_official_result_uses_only_supplement(monkeypatch, tmp_path):
    from auto_game_unified.core import maa_compat
    adb = tmp_path / "adb.exe"
    adb.touch()
    descriptor = AdbDevice("MuMu compatibility", adb, "127.0.0.1:16448", 0, 0, {})
    monkeypatch.setattr(maa_discovery, "_existing_client", lambda _: SimpleNamespace(list=lambda: []))
    monkeypatch.setattr(maa_discovery, "scan", lambda: ())
    monkeypatch.setattr(maa_compat, "missing_candidates", lambda: (descriptor,))
    assert maa_discovery.auto_candidates() == (descriptor,)


def test_mumu_valid_rows_and_only_missing_running_index():
    from auto_game_unified.core import maa_compat
    rows = {"0": {"index": "0", "adb_host_ip": "127.0.0.1", "adb_port": 16448,
                  "is_process_started": True},
            "1": {"index": "1", "is_process_started": True},
            "2": {"index": "2", "is_process_started": False},
            "3": {"index": "3", "adb_host_ip": "192.168.1.8", "adb_port": 5555,
                  "is_process_started": True}}
    calls = []
    def query(args):
        calls.append(args)
        if args == ("info", "--vmindex", "all"):
            return json.dumps(rows)
        assert args == ("adb", "--vmindex", "1")
        return json.dumps({"index": "1", "adb_host": "127.0.0.1", "adb_port": 16449})
    assert maa_compat.mumu_ports(query) == {16448, 16449}
    # Maa already did the aggregate adb query; don't replay it.
    assert calls == [("info", "--vmindex", "all"), ("adb", "--vmindex", "1")]


def test_mumu_rejects_wrong_index_and_repeated_key():
    from auto_game_unified.core import maa_compat
    def query(args):
        if args[0] == "info":
            return '{"1":{"index":"1","is_process_started":true}}'
        return '{"index":"2","adb_host":"127.0.0.1","adb_port":16449}'
    assert not maa_compat.mumu_ports(query)
    assert not maa_compat.mumu_ports(lambda _: '{"1":{},"1":{}}')


def test_bluestacks_only_documented_fields():
    from auto_game_unified.core import maa_compat
    assert maa_compat.parse_bluestacks_ports(
        'bst.instance.Pie64.status.adb_port="16448"\n'
        'bst.instance.Pie64.status.adb_port="5037"\n'
        'bst.instance.Pie64.other_port="16449"\n'
        'bst.instance.bad.status.adb_port="99999"'
    ) == {16448}


def test_ld_comma_title_and_legacy_manager_receipt():
    from auto_game_unified.core import maa_compat
    assert maa_compat.ld_endpoints(
        "0,normal,100,200,1,111,222\n"
        "1,custom, title,100,200,1,111,333,1920,1080,280\n"
        "2,stopped,100,200,0,111,444\n"
    ) == {(5555, 222), (5557, 333)}


def test_no_fallback_for_tool_failure(monkeypatch):
    from auto_game_unified.core import maa_compat
    from auto_game_unified.core.environment_trace import ProbeError
    monkeypatch.setattr(maa_discovery, "_existing_client", lambda _: SimpleNamespace(list=lambda: []))
    def fail():
        raise ProbeError("failed", "ENV-ADB-002")
    monkeypatch.setattr(maa_discovery, "scan", fail)
    monkeypatch.setattr(maa_compat, "missing_candidates", lambda: pytest.fail("not a valid empty scan"))
    with pytest.raises(ProbeError):
        maa_discovery.auto_candidates()


def test_only_reported_bluestacks_port_on_known_vm(monkeypatch, tmp_path):
    from auto_game_unified.core import maa_compat
    import psutil
    root = tmp_path / "BlueStacks"
    root.mkdir()
    tool = root / "HD-Adb.exe"
    tool.touch()
    exe = root / "HD-Player.exe"
    exe.touch()
    process = SimpleNamespace(info={"name": "HD-Player.exe"}, pid=123, exe=lambda: str(exe))
    unrelated = SimpleNamespace(info={"name": "notepad.exe"}, pid=456,
                                exe=lambda: pytest.fail("unrelated process inspected"))
    monkeypatch.setattr(psutil, "process_iter", lambda *_: [unrelated, process])
    monkeypatch.setattr(psutil, "net_connections", lambda **_: pytest.fail("global port scan"))
    monkeypatch.setattr(maa_compat, "bluestacks_ports", lambda: {5555, 16448, 16449})
    monkeypatch.setattr(maa_compat, "_owned_ports", lambda pid, path: {5555, 16448, 16450}
                        if pid == 123 and path == root else set())
    candidates = maa_compat.missing_candidates()
    assert [(d.adb_path, d.address) for d in candidates] == [(tool, "127.0.0.1:16448")]


def test_mumu_candidate_from_actual_manager_not_unrelated_vendor(monkeypatch, tmp_path):
    from auto_game_unified.core import maa_compat
    import psutil
    root = tmp_path / "MuMu"
    root.mkdir()
    adb = root / "adb.exe"
    adb.touch()
    manager = root / "MuMuManager.exe"
    manager.touch()
    exe = root / "MuMuNxMain.exe"
    exe.touch()
    process = SimpleNamespace(info={"name": "MuMuNxMain.exe"}, pid=123, exe=lambda: str(exe))
    monkeypatch.setattr(psutil, "process_iter", lambda *_: [process])
    monkeypatch.setattr(maa_compat, "_query", lambda path, args, deadline: json.dumps(
        {"index": "1", "adb_host": "127.0.0.1", "adb_port": 16448})
        if path == manager and args == ("info", "--vmindex", "all") else pytest.fail("unexpected manager query"))
    candidates = maa_compat.missing_candidates()
    assert [(d.adb_path, d.address) for d in candidates] == [(adb, "127.0.0.1:16448")]


def test_framework_may_have_connected_device_even_if_result_empty(monkeypatch):
    from auto_game_unified.core import maa_compat
    lists = iter([[], [object()]])
    monkeypatch.setattr(maa_discovery, "_existing_client", lambda _: SimpleNamespace(list=lambda: next(lists)))
    monkeypatch.setattr(maa_discovery, "scan", lambda: ())
    monkeypatch.setattr(maa_compat, "missing_candidates", lambda: pytest.fail("active device would be disturbed"))
    assert maa_discovery.auto_candidates() is None

def test_explicit_report_accepts_wildcard_listener(monkeypatch, tmp_path):
    from auto_game_unified.core import maa_compat
    import psutil
    def conn(ip, port, status):
        return SimpleNamespace(status=status, laddr=SimpleNamespace(port=port, ip=ip))
    process = SimpleNamespace(exe=lambda: str(tmp_path / "HD-Player.exe"), connections=lambda **_: [
        conn("0.0.0.0", 16448, psutil.CONN_LISTEN),
        conn("127.0.0.1", 16449, psutil.CONN_LISTEN),
        conn("192.168.1.8", 16450, psutil.CONN_LISTEN),
        conn("127.0.0.1", 16451, psutil.CONN_ESTABLISHED)])
    monkeypatch.setattr(psutil, "Process", lambda _: process)
    assert maa_compat._owned_ports(123, tmp_path) == {16448, 16449}
    assert not maa_compat._owned_ports(123, tmp_path / "other-install")

def test_mumu_unknown_running_state_queries_index_but_explicit_stop_does_not():
    from auto_game_unified.core import maa_compat
    calls = []

    def query(args):
        calls.append(args)
        if args[0] == "info":
            return json.dumps({"2": {"index": "2", "adb_port": 0},
                               "3": {"index": "3", "is_process_started": False}})
        assert args == ("adb", "--vmindex", "2")
        return '{"index":"2","adb_host":"127.0.0.1","adb_port":16448}'

    assert maa_compat.mumu_ports(query) == {16448}
    assert calls == [("info", "--vmindex", "all"), ("adb", "--vmindex", "2")]


def test_mumu_manager_failure_recovers_only_live_instance_port():
    from auto_game_unified.core import maa_compat
    from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment

    def query(args):
        if args[0] == "info":
            return json.dumps({"2": {"index": "2", "is_process_started": True},
                               "3": {"index": "3", "is_process_started": False}})
        assert args == ("adb", "--vmindex", "2")
        return ""

    trace = EnvironmentTrace("emulator", "test")
    with collect_environment(trace):
        ports = maa_compat.mumu_ports(query, listener_ports=lambda: {16448, 16449, 16480, 5037})
    assert ports == {16448}
    events = [e for e in trace.events if e["event"] == "maa_compat_mumu_listener"]
    assert [(e["index"], e["port"], e["matched"]) for e in events] == [("2", 16448, True)]


def test_mumu_listener_recovery_is_not_performed_for_valid_manager_report():
    from auto_game_unified.core import maa_compat
    assert maa_compat.mumu_ports(
        lambda _: '{"index":"2","adb_host_ip":"127.0.0.1","adb_port":16448}',
        listener_ports=lambda: pytest.fail("manager already gave address"),
    ) == {16448}


def test_mumu_recovery_uses_actual_live_loopback_listener(tmp_path):
    import os
    import socket
    import psutil
    from pathlib import Path
    from auto_game_unified.core import maa_compat

    # Isolated socket, no actual emulator/ADB service and no game action.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        for index in range(1000, 1100):
            port = 16384 + 32 * index
            try:
                listener.bind(("0.0.0.0", port))
                break
            except OSError:
                continue
        else:
            pytest.skip("no isolated port in test range")
        listener.listen(1)
        def query(args):
            return json.dumps({str(index): {"index": str(index), "is_process_started": True}}) if args[0] == "info" else ""
        assert maa_compat.mumu_ports(query, listener_ports=lambda: maa_compat._owned_ports(
            os.getpid(), Path(psutil.Process().exe()).parent)) == {port}


def test_mumu_conflicting_single_reply_does_not_use_listener():
    from auto_game_unified.core import maa_compat

    def query(args):
        if args[0] == "info":
            return '{"2":{"index":"2","is_process_started":true}}'
        return '{"index":"2","adb_host":"192.168.1.5","adb_port":16448}'

    assert maa_compat.mumu_ports(query, listener_ports=lambda: pytest.fail("conflicting report")) == set()

@pytest.mark.parametrize("listener_present", [True, False])
def test_empty_maa_and_failed_manager_can_recover_this_instance(monkeypatch, tmp_path, listener_present):
    import subprocess
    import psutil
    from auto_game_unified.core import maa_compat, emulator_adb

    install = tmp_path / "MuMu"
    nx_main = install / "nx_main"
    nx_main.mkdir(parents=True)
    adb = nx_main / "adb.exe"
    manager = nx_main / "MuMuManager.exe"
    exe = nx_main / "MuMuNxMain.exe"
    for file in (adb, manager, exe):
        file.touch()
    process = SimpleNamespace(info={"name": exe.name}, pid=123, exe=lambda: str(exe),
                              children=lambda **_: [])
    monkeypatch.setattr(psutil, "process_iter", lambda *_: [process])
    monkeypatch.setattr(psutil, "Process", lambda _: process)
    monkeypatch.setattr(maa_compat, "_owned_ports", lambda pid, root: ({16448, 16449}
                        if listener_present and pid == 123 and root == install else set()))
    monkeypatch.setattr(maa_compat, "_query", lambda path, args, deadline: (
        '{"2":{"index":"2","is_process_started":true}}' if args == ("info", "--vmindex", "all") else ""
    ) if path == manager else pytest.fail("unexpected manager"))
    monkeypatch.setattr(maa_discovery, "_existing_client", lambda _: SimpleNamespace(list=lambda: []))
    monkeypatch.setattr(maa_discovery, "scan", lambda: ())
    candidates = maa_discovery.auto_candidates()
    if not listener_present:
        assert candidates == ()
        return
    assert [(d.adb_path, d.address) for d in candidates] == [(adb, "127.0.0.1:16448")]
    calls = []
    connected = False
    pkg = emulator_adb.GAME_PACKAGES[0]

    def runner(_, args):
        nonlocal connected
        calls.append(args)
        if args == ["devices"]:
            output = b"127.0.0.1:16448\tdevice\n" if connected else b""
        elif args == ["connect", "127.0.0.1:16448"]:
            connected = True
            output = b"connected"
        elif "dumpsys" in args:
            output = f"mResumedActivity: ActivityRecord{{123 u0 {pkg}/.Main t1}}\n".encode()
        elif "pidof" in args:
            output = b"1234"
        else:
            pytest.fail(f"unexpected action {args}")
        return subprocess.CompletedProcess(args, 0, output, b"")

    result = emulator_adb.discover_game_device(adb, runner=runner, maa_candidates=candidates)
    assert result.serial == "127.0.0.1:16448"
    assert calls.count(["connect", "127.0.0.1:16448"]) == 1

def test_mumu_config_specific_instance_can_recover_nonstandard_port(tmp_path):
    from auto_game_unified.core import maa_compat

    vm = tmp_path / "vms" / "MuMuPlayer-12.0-2"
    vm.mkdir(parents=True)
    (vm / "instance.nemu").write_text(
        '<VirtualBox><Machine><Hardware><Network><Adapter enabled="true"><NAT>'
        '<Forwarding proto="1" hostip="127.0.0.1" hostport="19123" guestport="5555"/>'
        '<Forwarding proto="1" hostip="192.168.1.5" hostport="19124" guestport="5555"/>'
        '<Forwarding proto="1" hostip="127.0.0.1" hostport="19125" guestport="22"/>'
        '</NAT></Adapter></Network></Hardware></Machine></VirtualBox>', encoding="utf-8")
    assert maa_compat._mumu_config_ports(tmp_path, "2") == {19123}
    assert maa_compat._mumu_config_ports(tmp_path, "3") == set()

    def query(args):
        return '{"2":{"index":"2","is_process_started":true}}' if args[0] == "info" else ""

    assert maa_compat.mumu_ports(query, listener_ports=lambda: {19123, 16448},
                                configured_ports=lambda idx: maa_compat._mumu_config_ports(tmp_path, idx)) == {19123}
    # Explicit config evidence is not silently replaced by another live port.
    assert maa_compat.mumu_ports(query, listener_ports=lambda: {16448},
                                configured_ports=lambda idx: maa_compat._mumu_config_ports(tmp_path, idx)) == set()

def test_mumu_wildcard_host_is_only_admitted_with_same_install_listener():
    from auto_game_unified.core import maa_compat
    calls = []

    def query(args):
        calls.append(args)
        return '{"index":"2","adb_host_ip":"0.0.0.0","adb_port":19123,"is_process_started":true}'

    assert maa_compat.mumu_ports(query, listener_ports=lambda: {19123}) == {19123}
    assert calls == [("info", "--vmindex", "all")]
    assert maa_compat.mumu_ports(query, listener_ports=lambda: {19124}) == set()

def test_ld_official_descriptor_with_unconnected_serial_uses_known_live_tcp_port(monkeypatch, tmp_path):
    from auto_game_unified.core import maa_compat
    adb = tmp_path / "adb.exe"
    adb.touch()
    config = {"extras": {"ld": {"enable": True, "path": str(tmp_path), "index": 1, "pid": 123}}}
    native = AdbDevice("instance-LDPlayer", adb, "emulator-5556", 64, 1, config)
    monkeypatch.setattr(maa_compat, "_owned_ports", lambda pid, root: {5557, 5558}
                        if pid == 123 and root == tmp_path else set())
    monkeypatch.setattr(maa_discovery, "_existing_client", lambda _: SimpleNamespace(list=lambda: []))
    monkeypatch.setattr(maa_discovery, "scan", lambda: (native,))
    monkeypatch.setattr(maa_compat, "missing_candidates", lambda: pytest.fail("do not use whole fallback"))
    results = maa_discovery.auto_candidates()
    assert [(d.address, d.config) for d in results] == [("127.0.0.1:5557", config)]


def test_ld_descriptor_without_live_tcp_never_guesses(monkeypatch, tmp_path):
    from auto_game_unified.core import maa_compat
    adb = tmp_path / "adb.exe"
    adb.touch()
    native = AdbDevice("instance-LDPlayer", adb, "emulator-5556", 64, 1,
                       {"extras": {"ld": {"path": str(tmp_path), "index": 1, "pid": 123}}})
    monkeypatch.setattr(maa_compat, "_owned_ports", lambda *_: {5558})
    assert maa_compat.complete_ld_serials((native,)) == (native,)


def test_androws_uses_registry_tool_and_only_own_documented_listening_endpoint(monkeypatch, tmp_path):
    import psutil
    from auto_game_unified.core import maa_compat
    root = tmp_path / "Androws"
    app = root / "Application" / "1.2.3"
    app.mkdir(parents=True)
    adb = app / "adb.exe"
    adb.touch()
    exe = app / "AndrowsService.exe"
    exe.touch()
    monkeypatch.setattr(maa_compat, "_registry_string", lambda key, field: (str(root),)
                        if field == "InstallPath" else ("1.2.3",))
    monkeypatch.setattr(psutil, "process_iter", lambda *_: [
        SimpleNamespace(info={"name": exe.name}, pid=123, exe=lambda: str(exe)),
        SimpleNamespace(info={"name": "notepad.exe"}, pid=456, exe=lambda: pytest.fail("unrelated process"))
    ])
    monkeypatch.setattr(maa_compat, "_owned_ports", lambda pid, path: {5555, 12345}
                        if pid == 123 and path == root else set())
    results = maa_compat.missing_candidates()
    assert [(d.adb_path, d.address) for d in results] == [(adb, "127.0.0.1:5555")]

def test_ld_existing_session_after_scan_never_runs_endpoint_supplement(monkeypatch, tmp_path):
    from auto_game_unified.core import maa_compat
    adb = tmp_path / "adb.exe"
    adb.touch()
    native = AdbDevice("instance-LDPlayer", adb, "emulator-5556", 0, 0, {})
    responses = iter([[], [object()]])
    monkeypatch.setattr(maa_discovery, "_existing_client", lambda _: SimpleNamespace(list=lambda: next(responses)))
    monkeypatch.setattr(maa_discovery, "scan", lambda: (native,))
    monkeypatch.setattr(maa_compat, "complete_ld_serials", lambda _: pytest.fail("do not replace existing session"))
    assert maa_discovery.auto_candidates() == (native,)
