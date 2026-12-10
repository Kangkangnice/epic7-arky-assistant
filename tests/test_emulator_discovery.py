from pathlib import Path
from types import SimpleNamespace

from auto_game_unified.core import emulator_adb, emulator_discovery as discovery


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
    adb = tmp_path / "adb.exe"
    adb.write_bytes(b"fake")
    monkeypatch.setattr(emulator_adb, "androws_install_roots", lambda: ())
    monkeypatch.setattr(emulator_adb, "reported_ports", lambda *_: {"bluestacks": {5556, 12345}})
    monkeypatch.setattr(emulator_adb.psutil, "process_iter", lambda *_: [
        SimpleNamespace(pid=1, info={"name": "HD-Player.exe"}),
        SimpleNamespace(pid=2, info={"name": "unrelated.exe"}),
    ])
    monkeypatch.setattr(emulator_adb.psutil, "net_connections", lambda **_: [
        SimpleNamespace(pid=pid, status="LISTEN", laddr=SimpleNamespace(ip="127.0.0.1", port=port))
        for pid, port in [(1, 5555), (1, 5556), (2, 12345)]
    ])
    assert emulator_adb._local_emulator_ports(adb) == [5556, 5555]


def test_androws_only_uses_documented_port_with_install_owner(tmp_path, monkeypatch):
    monkeypatch.setattr(emulator_adb, "androws_install_roots", lambda: (tmp_path,))
    monkeypatch.setattr(emulator_adb.psutil, "process_iter", lambda *_: [
        SimpleNamespace(pid=1, info={"name": "versioned.exe", "exe": str(tmp_path / "Application" / "versioned.exe")}),
    ])
    monkeypatch.setattr(emulator_adb.psutil, "net_connections", lambda **_: [
        SimpleNamespace(pid=1, status="LISTEN", laddr=SimpleNamespace(ip="127.0.0.1", port=port))
        for port in (5555, 12345)
    ])
    assert emulator_adb._local_emulator_ports(Path("not-installed.exe")) == [5555]


def test_forwarding_config_rejects_non_adb_or_remote():
    text = """<Machine><Forwarding name="adb" proto="1" hostip="127.0.0.1" hostport="62026" guestport="5555"/>
    <Forwarding proto="1" hostip="192.168.1.1" hostport="62027" guestport="5555"/>
    <Forwarding proto="1" hostport="62028" guestport="80"/>
    <Forwarding proto="0" hostport="62029" guestport="5555"/></Machine>"""
    assert discovery.parse_forwarded_adb_ports(text) == {62026}
    assert discovery.parse_forwarded_adb_ports('<!DOCTYPE foo [<!ENTITY x "bad">]><foo/>') == set()
    assert discovery.parse_forwarded_adb_ports("invalid") == set()


def test_vendor_query_uses_running_process_install_not_unrelated_adb(tmp_path, monkeypatch):
    vendor = tmp_path / "LDPlayer9"
    vendor.mkdir()
    (vendor / "ldconsole.exe").write_bytes(b"fake")
    calls = []

    def query(path, args):
        calls.append((path, args))
        return "0,雷电模拟器,10,20,1,123,456" if path == vendor / "ldconsole.exe" else ""

    monkeypatch.setattr(discovery, "_query", query)
    assert discovery.reported_ports({"ldplayer": {vendor / "dnplayer.exe"}}) == {"ldplayer": {5555}}
    assert (vendor / "ldconsole.exe", ("list2",)) in calls


def test_vendor_queries_skip_families_without_eligible_listeners(tmp_path, monkeypatch):
    adb = tmp_path / "adb.exe"
    adb.write_bytes(b"fake")
    monkeypatch.setattr(emulator_adb, "androws_install_roots", lambda: ())
    monkeypatch.setattr(emulator_adb.psutil, "process_iter", lambda *_: [
        SimpleNamespace(pid=1, info={"name": "HD-Player.exe", "exe": str(tmp_path / "HD-Player.exe")}),
        SimpleNamespace(pid=2, info={"name": "dnplayer.exe", "exe": str(tmp_path / "dnplayer.exe")}),
    ])
    monkeypatch.setattr(emulator_adb.psutil, "net_connections", lambda **_: [
        SimpleNamespace(pid=1, status="LISTEN", laddr=SimpleNamespace(ip="127.0.0.1", port=5556)),
        SimpleNamespace(pid=1, status="LISTEN", laddr=SimpleNamespace(ip="127.0.0.1", port=5555)),
        SimpleNamespace(pid=2, status="LISTEN", laddr=SimpleNamespace(ip="192.168.1.2", port=5557)),
    ])
    calls = []

    def report(processes):
        calls.append(set(processes))
        return {"bluestacks": {5556}}

    monkeypatch.setattr(emulator_adb, "reported_ports", report)
    assert emulator_adb._local_emulator_ports(adb) == [5556, 5555]
    assert calls == [{"bluestacks"}]
    monkeypatch.setattr(emulator_adb.psutil, "net_connections", lambda **_: [])
    assert emulator_adb._local_emulator_ports(adb) == []
    assert calls == [{"bluestacks"}]


def test_vendor_query_records_elapsed_on_success_and_timeout(tmp_path, monkeypatch):
    import subprocess
    from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment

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
