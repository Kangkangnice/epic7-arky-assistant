from functools import partial
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from auto_game_unified.core import emulator_adb, emulator_discovery as discovery
from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment


def _process(pid, name, executable=None, *, created=1.0):
    return SimpleNamespace(pid=pid, info={"name": name, "exe": str(executable) if executable else None,
                                         "create_time": created})


def _listener(pid, port, host="127.0.0.1", status="LISTEN"):
    return SimpleNamespace(pid=pid, status=status, laddr=SimpleNamespace(ip=host, port=port))


def _snapshot(monkeypatch, processes, listeners, current=None, roots=()):
    monkeypatch.setattr(emulator_adb, "androws_install_roots", lambda: roots)
    monkeypatch.setattr(emulator_adb.psutil, "process_iter", lambda *_: processes)
    monkeypatch.setattr(emulator_adb.psutil, "net_connections", lambda **_: listeners)
    times = {process.pid: process.info["create_time"] for process in processes}
    times.update(current or {})
    monkeypatch.setattr(emulator_adb.psutil, "Process",
                        lambda pid: SimpleNamespace(create_time=lambda: times[pid]))


def _adb_file(tmp_path):
    adb = tmp_path / "adb.exe"
    adb.write_bytes(b"fake")
    return adb


def test_registry_androws_versioned_path(tmp_path, monkeypatch):
    path = tmp_path / "Application" / "5.10.56.1" / "adb.exe"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"fake")
    monkeypatch.setattr(discovery, "_registry_string",
                        lambda key, name: (str(tmp_path),) if name == "InstallPath"
                        else ("5.10.56.1", "../invalid"))
    assert discovery.androws_adb_paths() == (path,)


def test_bluestacks_config_accepts_only_actual_adb_field():
    text = '\n'.join(['bst.instance.Nougat64.status.adb_port="5555"',
                      'bst.instance.Pie64.status.adb_port="16390"',
                      'bst.instance.X.status.adb_port="99999"',
                      'bst.instance.X.other_port="1234"'])
    assert discovery.parse_bluestacks_ports(text) == {5555, 16390}


def test_mumu_report_accepts_only_valid_loopback():
    text = '{"0":{"adb_host_ip":"127.0.0.1","adb_port":16384},"1":{"adb_host":"192.168.1.2","adb_port":1234},"2":{"adb_host":"127.0.0.1","adb_port":true}}'
    assert discovery.parse_mumu_ports(text) == {16384}
    assert discovery.parse_mumu_ports("not json") == set()


def test_ldplayer_list2_only_running_instances():
    assert discovery.parse_ldplayer_ports("0,雷电模拟器,10,20,1,123,456\n1,关机,0,0,0,0,0\n2,逗号,名称,10,20,1,123,456") == {5555, 5559}


def test_only_live_owned_ports_are_preferred(tmp_path, monkeypatch):
    adb = _adb_file(tmp_path)
    monkeypatch.setattr(emulator_adb, "reported_ports", lambda *_: {"bluestacks": {
        discovery.ReportedPort(5556), discovery.ReportedPort(12345)}})
    _snapshot(monkeypatch, [_process(1, "HD-Player.exe"), _process(2, "unrelated.exe")],
              [_listener(1, 5555), _listener(1, 5556), _listener(2, 12345)])
    assert emulator_adb._local_emulator_ports(adb) == [5556, 5555]


def test_androws_only_uses_documented_port_with_install_owner(tmp_path, monkeypatch):
    _snapshot(monkeypatch, [_process(1, "versioned.exe", tmp_path / "Application" / "versioned.exe")],
              [_listener(1, 5555), _listener(1, 12345)], roots=(tmp_path,))
    assert emulator_adb._local_emulator_ports(Path("not-installed.exe")) == [5555]


def test_forwarding_config_rejects_non_adb_or_remote():
    text = """<VirtualBox xmlns="https://example.invalid/virtualbox"><Machine>
    <Hardware><Network><Adapter enabled="true"><NAT>
    <Forwarding name="adb" proto="1" hostip="127.0.0.1" hostport="62026" guestport="5555"/>
    <Forwarding proto="1" hostip="192.168.1.1" hostport="62027" guestport="5555"/>
    <Forwarding proto="1" hostport="62028" guestport="80"/>
    <Forwarding proto="0" hostport="62029" guestport="5555"/>
    </NAT></Adapter>
    <Adapter enabled="false"><NAT><Forwarding proto="1" hostport="62030" guestport="5555"/></NAT></Adapter>
    </Network></Hardware>
    <Snapshot><Hardware><Network><Adapter enabled="true"><NAT>
    <Forwarding proto="1" hostport="62031" guestport="5555"/>
    </NAT></Adapter></Network></Hardware></Snapshot>
    <Forwarding proto="1" hostport="62032" guestport="5555"/>
    </Machine></VirtualBox>"""
    assert discovery.parse_forwarded_adb_ports(text) == {62026}
    assert discovery.parse_forwarded_adb_ports('<!DOCTYPE foo [<!ENTITY x "bad">]><foo/>') == set()
    assert discovery.parse_forwarded_adb_ports("invalid") == set()


def test_vendor_query_uses_running_process_install_not_unrelated_adb(tmp_path, monkeypatch):
    vendor = tmp_path / "LDPlayer9"
    vendor.mkdir()
    tool = vendor / "ldconsole.exe"
    tool.write_bytes(b"fake")
    calls = []

    def query(path, args, **_kwargs):
        calls.append((path, args))
        return "0,雷电模拟器,10,20,1,123,456" if path == tool else ""

    monkeypatch.setattr(discovery, "_query", query)
    assert discovery.reported_ports({"ldplayer": {vendor / "dnplayer.exe"}}) == {
        "ldplayer": {discovery.ReportedPort(5555, owner_pid=456)}}
    assert calls == [(tool, ("list2",))]


def test_vendor_queries_include_running_frontends_without_old_listener(tmp_path, monkeypatch):
    adb = _adb_file(tmp_path)
    _snapshot(monkeypatch, [_process(1, "HD-Player.exe", tmp_path / "HD-Player.exe"),
                          _process(2, "dnplayer.exe", tmp_path / "dnplayer.exe")],
              [_listener(1, 5556), _listener(1, 5555), _listener(2, 5557, "192.168.1.2")])
    calls = []

    def report(processes):
        calls.append(set(processes))
        return {"bluestacks": {discovery.ReportedPort(5556)}, "ldplayer": {discovery.ReportedPort(5557, owner_pid=2)}}

    monkeypatch.setattr(emulator_adb, "reported_ports", report)
    assert emulator_adb._local_emulator_ports(adb) == [5556, 5555]
    assert calls == [{"bluestacks", "ldplayer"}]
    monkeypatch.setattr(emulator_adb.psutil, "net_connections", lambda **_: [])
    assert emulator_adb._local_emulator_ports(adb) == []
    assert calls == [{"bluestacks", "ldplayer"}, {"bluestacks", "ldplayer"}]


def test_vendor_query_records_elapsed_on_success_and_timeout(tmp_path, monkeypatch):
    executable = tmp_path / "MuMuManager.exe"
    executable.write_bytes(b"fake")
    ticks = iter([1.0, 1.25, 2.0, 5.0])
    monkeypatch.setattr(discovery, "perf_counter", lambda: next(ticks))
    outcomes = iter([subprocess.CompletedProcess([], 0, b"{}", b""), subprocess.TimeoutExpired([], 3)])

    def run(*_args, **_kwargs):
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(discovery.subprocess, "run", run)
    trace = EnvironmentTrace("emulator", "test")
    with collect_environment(trace):
        assert discovery._query(executable, ("info",)) == "{}"
        assert discovery._query(executable, ("info",)) == ""
    assert [(row["event"], row["duration_ms"]) for row in trace.events] == [
        ("vendor_query_result", 250), ("vendor_query_failed", 3000),
    ]


@pytest.mark.parametrize("info,fallback,expected,queries", [
    ('{"0":{"adb_host_ip":"127.0.0.1","adb_port":16384},"1":{"index":"1","adb_host_ip":""}}',
     '{"0":{"adb_host":"127.0.0.1","adb_port":16385},"1":{"adb_host":"127.0.0.1","adb_port":16416},"2":{"adb_host":"127.0.0.1","adb_port":16448}}',
     {16384, 16416}, 1),
    ('{"0":{"adb_host_ip":"127.0.0.1","adb_port":16384},"1":{"index":"1","adb_port":0}}',
     '{"adb_host":"127.0.0.1","adb_port":16416}', {16384}, 1),
    ('{"0":{"index":"0"},"1":{"index":"1"}}',
     '{"adb_host":"127.0.0.1","adb_port":16384}', set(), 1),
    ('{"0":{"index":"0"}}', '{"adb_host":"127.0.0.1","adb_port":16384}', {16384}, 1),
    ('{"0":{"adb_host_ip":"192.168.0.5","adb_port":16384}}',
     '{"0":{"adb_host":"127.0.0.1","adb_port":16384}}', set(), 0),
    ('{"0":{"adb_host_ip":"127.0.0.1","adb_host":"192.168.0.5","adb_port":16384}}',
     '{"0":{"adb_host":"127.0.0.1","adb_port":16384}}', set(), 0),
    ('{"0":{"adb_host":"127.0.0.1","adb_port":16384,"adb_port":16385}}',
     '{"0":{"adb_host":"127.0.0.1","adb_port":16384}}', set(), 0),
    ('{"0":{"adb_host":"127.0.0.1","adb_port":16384}}',
     '', {16384}, 0),
    ('', '{"0":{"adb_host":"127.0.0.1","adb_port":16384}}', {16384}, 1),
])
def test_mumu_manager_only_completes_reliably_missing_instances(info, fallback, expected, queries):
    calls = []

    def query(index):
        assert index == "all"
        calls.append("adb")
        return fallback

    assert discovery._mumu_manager_ports(info, query) == expected
    assert len(calls) == queries


def test_ldplayer_both_formats_keep_actual_pid_and_nonconsecutive_index():
    text = "\n".join([
        "0,雷电模拟器,10,20,1,123,456",
        "19,雷电,名称,10,20,1,123,789,1920,1080,280",
        "19,雷电,名称,10,20,1,123,789,1920,1080,280",
        "32,关机,0,0,0,0,0,0,0,0",
        "55,不匹配,10,20,1,123,9999999999,1920,1080,280",
    ])
    assert discovery.parse_ldplayer_instances(text) == {
        discovery.ReportedPort(5555, owner_pid=456),
        discovery.ReportedPort(5593, owner_pid=789),
    }


@pytest.mark.parametrize("text", [
    "0,雷电,10,20,0,123,456,1,1080,280",
    "0,雷电,10,20,1,123,0,1,1080,280",
    "0,雷电,10,20,broken,123,456,1,1080,280",
    "0,雷电,invalid,20,1,123,456,1,1080,280",
    "0,雷电,10,20,-1,123,456,1,1080,280",
    "0,雷电,10,20,1,123,456\n0,雷电,10,20,1,123,789",
    "0,雷电,10,20,1,123,456\n0,雷电,10,20,0,0,0",
    "0,雷电,1,2,3,10,20,1,123,456",
    "0,雷电,10,20,1,123,0",
    "oops",
])
def test_ldplayer_rejects_inactive_ambiguous_or_invalid_owner(text):
    assert discovery.parse_ldplayer_instances(text) == set()


@pytest.mark.parametrize("owner_name", ["Ld9BoxHeadless.exe", "LdBBoxHeadless.exe", "LdBoxHeadless.exe"])
@pytest.mark.parametrize("frontend, manager", [
    ("dnplayer.exe", "ldconsole.exe"), ("dnplayer.exe", "dnconsole.exe"), ("LDPlayer.exe", "ldconsole.exe"),
])
def test_ldplayer_manager_restores_discovery_with_unknown_backend_name(tmp_path, monkeypatch, owner_name, frontend, manager):
    adb = _adb_file(tmp_path)
    vendor = tmp_path / "LDPlayer9"
    vendor.mkdir()
    tool = vendor / manager
    tool.write_bytes(b"fake")
    # Official auxiliary backend may be outside the installation root.
    _snapshot(monkeypatch, [_process(100, frontend, vendor / frontend),
                          _process(200, owner_name, tmp_path / "dnplayerext2" / owner_name),
                          _process(300, "unrelated.exe", tmp_path / "other.exe")],
              [_listener(200, 5567), _listener(300, 5555), _listener(200, 5569),
               _listener(200, 5571, "0.0.0.0")])
    queries = []

    def query(path, args, **_kwargs):
        queries.append((path, args))
        return "6,雷电,名称,10,20,1,100,200,1920,1080,280"

    monkeypatch.setattr(discovery, "_query", query)
    calls = []
    serial = "127.0.0.1:5567"
    connected = False
    package = emulator_adb.GAME_PACKAGES[0]

    def runner(_adb, args):
        nonlocal connected
        calls.append(args)
        output = b""
        if args == ["devices"]:
            output = (serial + "\tdevice\n").encode() if connected else b"List of devices attached\n"
        elif args == ["connect", serial]:
            connected = True
        elif "dumpsys" in args:
            return subprocess.CompletedProcess(args, 1, b"", b"")
        elif args == ["-s", serial, "shell", "pidof", package]:
            output = b"1234"
        else:
            pytest.fail(f"unexpected ADB command: {args}")
        return subprocess.CompletedProcess(args, 0, output, b"")

    trace = EnvironmentTrace("emulator", "test")
    with collect_environment(trace):
        device = emulator_adb.discover_game_device(adb, runner=runner)
    assert device.serial == serial and device.game_pid == 1234
    assert calls[:3] == [["devices"], ["connect", serial], ["devices"]]
    assert queries == [(tool, ("list2",))]
    event = next(row for row in trace.events if row["event"] == "adb_vendor_endpoint_evidence")
    assert event["reported"] == [5567] and event["matched"] == [5567]
    assert str(vendor) not in str(event)


@pytest.mark.parametrize("case", ["wrong_pid", "reused_pid", "no_time", "not_local", "multiple_owners",
                                  "different_vendor", "conflicting_reports"])
def test_exact_manager_owner_cannot_be_reinterpreted_as_fallback(tmp_path, monkeypatch, case):
    adb = _adb_file(tmp_path)
    name = "LdVBoxHeadless.exe" if case != "different_vendor" else "HD-Player.exe"
    processes = [_process(100, "dnplayer.exe", tmp_path / "dnplayer.exe"),
                 _process(200, name, tmp_path / name, created=None if case == "no_time" else 1.0),
                 _process(300, "unrelated.exe", tmp_path / "other.exe")]
    listeners = [_listener(200, 5555, "192.168.1.2" if case == "not_local" else "127.0.0.1")]
    if case == "multiple_owners":
        listeners.append(_listener(300, 5555))
    _snapshot(monkeypatch, processes, listeners, current={200: 2.0} if case == "reused_pid" else None)
    endpoints = {discovery.ReportedPort(5555, owner_pid=300 if case == "wrong_pid" else 200)}
    if case == "conflicting_reports":
        endpoints = discovery._ldplayer_report("0,雷电,10,20,1,100,200\n0,雷电,10,20,1,100,300")
    monkeypatch.setattr(emulator_adb, "reported_ports", lambda *_: {"ldplayer": endpoints})
    assert emulator_adb._local_emulator_ports(adb) == []


@pytest.mark.parametrize("host,reported,correct_owner,expected", [
    ("127.0.0.1", True, True, [16448]),
    ("0.0.0.0", True, True, [16448]),
    ("0.0.0.0", False, True, []),
    ("0.0.0.0", True, False, []),
    ("192.168.1.2", True, True, []),
])
def test_fallback_wildcard_listener_needs_exact_vendor_evidence(tmp_path, monkeypatch, host, reported,
                                                               correct_owner, expected):
    adb = _adb_file(tmp_path)
    root = tmp_path / "MuMu"
    owner = root if correct_owner else tmp_path / "unrelated"
    _snapshot(monkeypatch, [_process(1, "MuMuNxMain.exe", root / "nx_main" / "MuMuNxMain.exe"),
                            _process(2, "engine.exe", owner / "engine.exe")],
              [_listener(2, 16448, host)])
    monkeypatch.setattr(emulator_adb, "reported_ports", lambda *_: {
        "mumu_nx": {discovery.ReportedPort(16448, install_root=root)} if reported else set()})
    assert emulator_adb._local_emulator_ports(adb) == expected


@pytest.mark.parametrize("reason", ["owner_path_missing", "outside_installation", "owner_lifetime_unconfirmed"])
def test_mumu_owner_rejection_explains_which_evidence_failed(tmp_path, monkeypatch, reason):
    root = tmp_path / "MuMu"
    path = None if reason == "owner_path_missing" else (
        tmp_path if reason == "outside_installation" else root) / "backend.exe"
    _snapshot(monkeypatch, [_process(1, "MuMuNxMain.exe", root / "nx_main" / "MuMuNxMain.exe"),
                            _process(2, "backend.exe", path)], [_listener(2, 16448)],
              current={2: 2.0} if reason == "owner_lifetime_unconfirmed" else {})
    monkeypatch.setattr(emulator_adb, "reported_ports", lambda *_: {
        "mumu_nx": {discovery.ReportedPort(16448, install_root=root)}})
    trace = EnvironmentTrace("emulator", "test")
    with collect_environment(trace):
        assert emulator_adb._local_emulator_ports(_adb_file(tmp_path)) == []
    event = next(row for row in trace.events if row["event"] == "adb_vendor_endpoint_evidence")
    assert event["ownership_mismatch"] == [16448]
    assert event["reason"] == [reason]
    assert str(tmp_path) not in str(event)


@pytest.mark.parametrize("reply,expected", [
    ('{"adb_host":"127.0.0.1","adb_port":16448}', [16448]),
    ('{"3":{"adb_host":"127.0.0.1","adb_port":16448}}', []),
    ('{"adb_host":"10.0.0.2","adb_port":16448}', []),
    ("", []),
])
def test_mumu_failed_all_query_only_retries_known_running_index(tmp_path, monkeypatch, reply, expected):
    root = tmp_path / "MuMu"
    tool = root / "nx_main" / "MuMuManager.exe"
    tool.parent.mkdir(parents=True)
    tool.touch()
    exe = root / "nx_device" / "15.0" / "shell" / "MuMuNxDevice.exe"
    _snapshot(monkeypatch, [_process(1, exe.name, exe), _process(2, "engine.exe", root / "engine.exe")],
              [_listener(2, 16448)])
    calls = []

    def query(path, args, **kwargs):
        assert path == tool
        calls.append(args)
        if args[0] == "info":
            return ('{"0":{"is_process_started":false},"2":{"index":"2","is_process_started":true},'
                    '"3":{"adb_host":"10.0.0.2","adb_port":16448}}')
        return "" if args[-1] == "all" else reply

    monkeypatch.setattr(discovery, "_query", query)
    assert emulator_adb._local_emulator_ports(_adb_file(tmp_path)) == expected
    assert calls == [("info", "--vmindex", "all"), ("adb", "--vmindex", "all"), ("adb", "--vmindex", "2")]


@pytest.mark.parametrize("aggregate,expected_calls,expected", [
    ("not JSON", ["all", "0", "1"], {16384, 16416}),
    ('{"0":{"adb_host":"127.0.0.1","adb_port":16384}}', ["all", "1"], {16384, 16416}),
    ('{"0":{"adb_host":"192.168.1.2","adb_port":16384}}', ["all", "1"], {16416}),
])
def test_mumu_aggregate_invalid_or_partial_retries_only_unresolved_running_instances(
        aggregate, expected_calls, expected):
    calls = []
    info = ('{"0":{"index":"0","is_process_started":true},'
            '"1":{"index":"1","is_process_started":true},'
            '"2":{"index":"2","is_process_started":false}}')

    def fallback(index):
        calls.append(index)
        if index == "all":
            return aggregate
        assert index in {"0", "1"}
        return '{"adb_host":"127.0.0.1","adb_port":%d}' % (16384 if index == "0" else 16416)

    assert discovery._mumu_manager_ports(info, fallback) == expected
    assert calls == expected_calls


def test_mumu_partial_manager_and_installation_owner(tmp_path, monkeypatch):
    adb = _adb_file(tmp_path)
    root = tmp_path / "MuMu"
    tool = root / "nx_main" / "MuMuManager.exe"
    tool.parent.mkdir(parents=True)
    tool.write_bytes(b"fake")
    other = tmp_path / "other_mumu"
    exe = root / "nx_device" / "12.0" / "shell" / "MuMuNxDevice.exe"
    _snapshot(monkeypatch, [
        _process(100, "MuMuNxDevice.exe", exe),
        _process(200, "Muvm6Headless.exe", root / "engine" / "Muvm6Headless.exe"),
        _process(300, "MuMuNxDevice.exe", other / "MuMuNxDevice.exe"),
    ], [_listener(200, 16384), _listener(200, 16416), _listener(300, 16448)])
    queries = []

    def query(path, args, **_kwargs):
        assert path == tool
        queries.append(args)
        if args[0] == "info":
            return '{"0":{"adb_host_ip":"127.0.0.1","adb_port":16384},"1":{"index":"1"},"2":{"adb_host_ip":"127.0.0.1","adb_port":16448}}'
        return '{"0":{"adb_host":"127.0.0.1","adb_port":16385},"1":{"adb_host":"127.0.0.1","adb_port":16416}}'

    monkeypatch.setattr(discovery, "_query", query)
    assert emulator_adb._local_emulator_ports(adb) == [16384, 16416]
    assert queries == [("info", "--vmindex", "all"), ("adb", "--vmindex", "all")]


def test_mumu_independent_correct_install_evidence_survives_stale_other_install(tmp_path, monkeypatch):
    adb = _adb_file(tmp_path)
    first, second = tmp_path / "MuMuA", tmp_path / "MuMuB"
    _snapshot(monkeypatch, [_process(1, "MuMuPlayer.exe", first / "shell" / "MuMuPlayer.exe"),
                          _process(2, "MuMuPlayer.exe", second / "shell" / "MuMuPlayer.exe"),
                          _process(3, "Muvm6Headless.exe", second / "engine" / "Muvm6Headless.exe")],
              [_listener(3, 16384)])
    endpoints = {discovery.ReportedPort(16384, install_root=first),
                 discovery.ReportedPort(16384, install_root=second)}
    monkeypatch.setattr(emulator_adb, "reported_ports", lambda *_: {"mumu_legacy": endpoints})
    assert emulator_adb._local_emulator_ports(adb) == [16384]
    assert discovery._mumu_install_root(first / "shell" / "MuMuManager.exe",
                                        {first / "shell" / "MuMuPlayer.exe"}) == first


def test_no_new_port_discovery_if_unique_game_is_registered(tmp_path, monkeypatch):
    monkeypatch.setattr(emulator_adb, "reported_ports", lambda *_: pytest.fail("vendor query on healthy path"))
    monkeypatch.setattr(emulator_adb.psutil, "process_iter", lambda *_: pytest.fail("process scan on healthy path"))
    monkeypatch.setattr(emulator_adb.psutil, "net_connections", lambda **_: pytest.fail("listener scan on healthy path"))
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
def test_slow_owned_port_retains_complete_discovery(tmp_path, monkeypatch, slow_port, other_game):
    adb = _adb_file(tmp_path)
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", lambda *_: [5555, 5557])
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
            emulator_adb.discover_game_device(adb, runner=runner)
        assert caught.value.code == "ENV-GAME-003"
    else:
        assert emulator_adb.discover_game_device(adb, runner=runner).serial == f"127.0.0.1:{slow_port}"
    assert calls[:4] == [
        (["devices"], 5038, 20.0),
        (["connect", "127.0.0.1:5555"], 5038, 20.0),
        (["connect", "127.0.0.1:5557"], 5038, 20.0),
        (["devices"], 5038, 20.0),
    ]
    assert sum(args == ["devices"] for args, _, _ in calls) == 2


@pytest.mark.parametrize(
    "late_state,late_serial,late_game,expected",
    [
        ("missing", "127.0.0.1:5557", False, "ENV-ADB-006"),
        ("device", "127.0.0.1:5557", False, "ok"),
        ("device", "emulator-5556", False, "ENV-ADB-006"),
        ("device", "127.0.0.1:5557", True, "ENV-GAME-003"),
        ("offline", "127.0.0.1:5557", False, "ok"),
        ("unauthorized", "127.0.0.1:5557", False, "ok"),
        ("refused", "127.0.0.1:5557", False, "ok"),
    ],
)
def test_connect_timeout_requires_observed_result_not_extra_commands(
    tmp_path, monkeypatch, late_state, late_serial, late_game, expected,
):
    adb = _adb_file(tmp_path)
    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", lambda *_: [5555, 5557, 5559])
    pkg = emulator_adb.GAME_PACKAGES[0]
    primary = "127.0.0.1:5559"
    commands = []
    observed = {}

    def run(_adb, args, *, server_port=None, timeout=20.0):
        commands.append(args)
        output = b""
        if args == ["devices"]:
            output = "".join(f"{serial}\t{state}\n" for serial, state in observed.items()).encode()
        elif args[0] == "connect":
            assert timeout == 20.0 and server_port == 5038
            if args[1] == "127.0.0.1:5557":
                if late_state == "refused":
                    return subprocess.CompletedProcess(args, 1, b"", b"connection refused")
                if late_state != "missing":
                    observed[late_serial] = late_state
                raise subprocess.TimeoutExpired(args, timeout)
            if args[1] == primary:
                observed[primary] = "device"
        elif "dumpsys" in args:
            package = pkg if args[1] == primary or late_game else "other.app"
            output = f"mResumedActivity: ActivityRecord{{123 u0 {package}/.Main t1}}\n".encode()
        elif "pidof" in args:
            output = b"123" if args[1] == primary else b"456"
        else:
            pytest.fail(f"unexpected ADB command: {args}")
        return subprocess.CompletedProcess(args, 0, output, b"")

    monkeypatch.setattr(emulator_adb, "_run", run)
    runner = partial(run, server_port=5038)
    if expected == "ok":
        assert emulator_adb.discover_game_device(adb, runner=runner).serial == primary
    else:
        with pytest.raises(emulator_adb.EmulatorNotFound) as caught:
            emulator_adb.discover_game_device(adb, runner=runner)
        assert caught.value.code == expected
    assert commands[:5] == [
        ["devices"], ["connect", "127.0.0.1:5555"], ["connect", "127.0.0.1:5557"],
        ["connect", "127.0.0.1:5559"], ["devices"],
    ]
    assert commands.count(["devices"]) == 2


def test_mumu_manager_without_proven_installation_is_not_authoritative(tmp_path, monkeypatch):
    root = tmp_path / "MuMu"
    tool = root / "nx_main" / "MuMuManager.exe"
    tool.parent.mkdir(parents=True)
    tool.write_bytes(b"fake")
    exe = root / "nx_device" / "12.0" / "shell" / "MuMuNxDevice.exe"
    monkeypatch.setattr(discovery, "_mumu_install_root", lambda *_: None)
    monkeypatch.setattr(discovery, "_query", lambda *_, **_kw: '{"0":{"adb_host":"127.0.0.1","adb_port":16384}}')
    trace = EnvironmentTrace("emulator", "test")
    with collect_environment(trace):
        assert discovery.reported_ports({"mumu_nx": {exe}}) == {"mumu_nx": set()}
    assert any(row["event"] == "vendor_installation_unconfirmed" for row in trace.events)


def test_vendor_manager_queries_share_time_budget(tmp_path, monkeypatch):
    root = tmp_path / "MuMu"
    tool = root / "nx_main" / "MuMuManager.exe"
    tool.parent.mkdir(parents=True)
    tool.write_bytes(b"fake")
    exe = root / "nx_device" / "12.0" / "shell" / "MuMuNxDevice.exe"
    calls = []
    ticks = iter([0.0, 1.0, 5.5])

    def query(_tool, args, *, timeout):
        calls.append((args, timeout))
        return "{}"

    monkeypatch.setattr(discovery, "perf_counter", lambda: next(ticks))
    monkeypatch.setattr(discovery, "_query", query)
    discovery.reported_ports({"mumu_nx": {exe}})
    assert calls == [(("info", "--vmindex", "all"), 3.0), (("adb", "--vmindex", "all"), 0.5)]
