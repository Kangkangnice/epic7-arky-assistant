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
