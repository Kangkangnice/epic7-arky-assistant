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
    process = SimpleNamespace(exe=lambda: str(tmp_path / "HD-Player.exe"), net_connections=lambda **_: [
        conn("0.0.0.0", 16448, psutil.CONN_LISTEN),
        conn("127.0.0.1", 16449, psutil.CONN_LISTEN),
        conn("192.168.1.8", 16450, psutil.CONN_LISTEN),
        conn("127.0.0.1", 16451, psutil.CONN_ESTABLISHED)])
    monkeypatch.setattr(psutil, "Process", lambda _: process)
    assert maa_compat._owned_ports(123, tmp_path) == {16448, 16449}
    assert not maa_compat._owned_ports(123, tmp_path / "other-install")
