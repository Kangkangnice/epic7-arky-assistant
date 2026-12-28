"""统一 ADB 模拟器后端的离线验收（不碰真机，全部注入假 runner）。

这个后端不认模拟器品牌：雷电 / MuMu / 夜神走同一套逻辑。
"""

from __future__ import annotations

from hashlib import sha256
from struct import pack
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
import pytest

from auto_game_unified.core.emulator_adb import (
    CN_GAME_PACKAGES,
    GAME_PACKAGES,
    REGION_CN,
    REGION_OVERSEAS,
    REQUIRED_DISPLAY_DENSITY,
    AdbDeviceSpec,
    AdbEmulatorClient,
    DisplayDensity,
    EmulatorNotFound,
    discover_game_device,
    find_adb,
    parse_wm_density,
    region_for_package,
)
from auto_game_unified.core.environment_trace import EnvironmentTrace, ProbeError, collect_environment, stage
from auto_game_unified.core.window import Epic7Window


@pytest.fixture(autouse=True)
def _use_injected_legacy_process_listing(monkeypatch):
    """Existing discovery cases mock psutil; do not inspect the actual host."""
    from auto_game_unified.core import emulator_adb
    monkeypatch.setattr(emulator_adb, "windows_process_snapshot", lambda: None)


def _result(stdout: bytes = b"", stderr: bytes = b"", returncode: int = 0):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def _png_bytes(width: int = 1920, height: int = 1080) -> bytes:
    import cv2

    ok, buffer = cv2.imencode(".png", np.full((height, width, 3), 120, dtype=np.uint8))
    assert ok
    return buffer.tobytes()


class FindAdbTests(unittest.TestCase):
    """候选发现与标准版本验证。"""

    def test_running_adb_from_custom_installation(self):
        import auto_game_unified.core.emulator_adb as mod
        exe = Path("custom") / "HD-Adb.exe"
        with (
            patch.object(mod.shutil, "which", return_value=None),
            patch.object(mod.psutil, "process_iter", return_value=[SimpleNamespace(info={"exe": str(exe)})]),
            patch.object(mod, "_ADB_SEARCH_ROOTS", ()),
            patch.object(mod, "_adb_version", return_value="1.0.41"),
        ):
            self.assertEqual(exe.resolve(), find_adb())

    def test_path_takes_priority(self):
        with (
            patch("auto_game_unified.core.emulator_adb.shutil.which",
                  return_value=r"C:\tools\adb.exe"),
            patch("auto_game_unified.core.emulator_adb._adb_version", return_value="1.0.41"),
        ):
            found = find_adb()
        self.assertEqual(Path(r"C:\tools\adb.exe").resolve(), found)

    def test_reports_clearly_when_no_adb_anywhere(self):
        import auto_game_unified.core.emulator_adb as mod

        with (
            patch.object(mod.shutil, "which", return_value=None),
            patch.object(mod.psutil, "process_iter", return_value=[]),
            patch.object(mod, "_ADB_SEARCH_ROOTS", ()),
        ):
            with self.assertRaisesRegex(EmulatorNotFound, "未找到 adb.exe"):
                find_adb()


@pytest.mark.parametrize("listing, reason", [
    (b"one device product:android model:sdk", "missing_transport_id"),
    (b"one device transport_id:11 transport_id:bad", "invalid_transport_id"),
    (b"one device transport_id:11\ntwo device transport_id:11", "ambiguous_transport_id"),
    (b"one device transport_id:11\none device transport_id:12", "ambiguous_device"),
    (b"one offline transport_id:11", "device_not_online"),
    (b"two device transport_id:11", "device_missing"),
])
def test_unconfirmed_transport_is_never_used_or_reported_as_png_failure(listing, reason):
    def runner(adb, args):
        assert args == ["devices", "-l"]
        return _result(listing)

    client = AdbEmulatorClient(Path("HD-Adb.exe"), AdbDeviceSpec("one", 42, GAME_PACKAGES[0]), runner=runner)
    trace = EnvironmentTrace("emulator", "test")
    with collect_environment(trace), pytest.raises(ProbeError) as error:
        stage("capture")
        client.content_target()
    assert error.value.code == ("ENV-ADB-009" if reason == "missing_transport_id" else "ENV-ADB-008")
    assert trace.events[-1]["reason"] == reason
    assert trace.events[-1]["stage"] == "capture"


def test_capture_rejection_keeps_both_detection_stage_and_guard_reason():
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed

    def runner(adb, args):
        if args == ["devices", "-l"]:
            return _result(b"one device transport_id:11")
        if args[2] == "shell":
            return _result(b"12345678-1234-1234-1234-123456789abc")
        return _result(b"ARKY_GUARD_45\n")

    client = AdbEmulatorClient(Path("adb.exe"), AdbDeviceSpec("one", 42, GAME_PACKAGES[0]), runner=runner)
    trace = EnvironmentTrace("emulator", "test")
    with collect_environment(trace), pytest.raises(SceneEvidenceUnconfirmed):
        stage("capture")
        client.capture_content_target(client.content_target())
    assert trace.events[-1]["stage"] == "capture"
    assert trace.events[-1]["reason"] == "物理显示器或画布"


@pytest.mark.parametrize("tool, serial, package, density, transport, expected", [
    ("adb.exe", "127.0.0.1:16448", GAME_PACKAGES[0], "280", "transport_id:11", None),
    ("adb.exe", "emulator-5554", "com.stove.epic7.google", "320\nOverride density: 280", "transport_id:11", None),
    ("HD-Adb.exe", "127.0.0.1:5555", "com.stove.epic7.google", "280", "transport_id:11", None),
    ("HD-Adb.exe", "127.0.0.1:5555", "com.stove.epic7.google", "280", "", "ENV-ADB-009"),
    ("adb.exe", "emulator-5554", GAME_PACKAGES[0], "280\nOverride density: 320", "", "ENV-DPI-002"),
])
def test_emulator_preflight_and_startup_use_same_read_only_checks(
    tmp_path, monkeypatch, tool, serial, package, density, transport, expected,
):
    from auto_game_unified.core import window
    from auto_game_unified.core.adb_detection_transport import confirmed_alias_query
    from auto_game_unified.desktop.preflight import run_preflight, preflight_failure_hint

    adb = tmp_path / tool
    adb.touch()
    boot = "12345678-1234-1234-1234-123456789abc"
    focus = f"mResumedActivity: ActivityRecord{{123 u0 {package}/.Main t7}}"
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[:100] = 255
    png = cv2.imencode(".png", screen)[1].tobytes()
    responses = {
        ("devices",): f"{serial} device",
        ("-s", serial, "shell", "pidof", package): "42",
        ("-s", serial, "shell", "cat", "/proc/sys/kernel/random/boot_id"): boot,
        ("-s", serial, "shell", "wm density"): f"Physical density: {density}",
        ("devices", "-l"): f"{serial} device model:Android {transport}",
        ("-t", "11", "shell", "cat", "/proc/sys/kernel/random/boot_id"): boot,
        ("-s", serial, "shell", confirmed_alias_query(package)): (
            f"ARKY_DISCOVERY_BOOT\n{boot}\nARKY_DISCOVERY_FOCUS\n{focus}\n"
            "ARKY_DISCOVERY_PID\n42\nARKY_DISCOVERY_END\n"),
    }
    captures = []
    def runner(path, args, **kwargs):
        assert path == adb
        if "dumpsys" in args:
            return _result(focus.encode())
        if args[:3] == ["-t", "11", "exec-out"]:
            assert args[-1].endswith('exec screencap -d "$physical" -p')
            captures.append(args[-1])
            return _result(b"8|a11:42:u0a10178\n" + png)
        return _result(responses[tuple(args)].encode())

    monkeypatch.setattr(window, "_run", runner)
    monkeypatch.setattr(window, "find_adb", lambda: adb)
    monkeypatch.setenv("ADB_SERVER_SOCKET", "tcp:127.0.0.1:5037")
    first = run_preflight(platform_name="Windows")
    assert first.error_code == expected, first.message
    if expected:
        assert not first.can_start and not captures
        if not transport and expected.startswith("ENV-ADB"):
            assert "会话编号" in preflight_failure_hint(first.message, error_code=expected)
    else:
        assert first.can_start and first.adb_connection.serial == serial
        again = run_preflight(adb_connection=first.adb_connection, platform_name="Windows")
        assert again.can_start and again.adb_connection == first.adb_connection
        assert len(captures) == 2 and captures[0] == captures[1]


class DiscoverGameDeviceTests(unittest.TestCase):
    """仅在游戏包、PID 和有效启动身份一致时合并设备别名。"""

    def test_multiple_ports_same_pid_collapse_to_one_device(self):
        listed = _result(
            b"List of devices attached\n"
            b"127.0.0.1:16384\tdevice\n"
            b"127.0.0.1:7555\tdevice\n"
            b"emulator-5554\tdevice\n"
        )

        def runner(_adb, args, **_kwargs):
            if args == ["devices"]:
                return listed
            if "boot_id" in args[-1]:
                return _result(b"12345678-1234-1234-1234-123456789abc\n")
            return _result(b"3286\n")

        device = discover_game_device(Path("adb.exe"), runner=runner)
        self.assertEqual(3286, device.game_pid)
        self.assertEqual("127.0.0.1:16384", device.serial)

    def test_only_devices_running_the_game_are_considered(self):
        listed = _result(b"List of devices attached\nno-game\tdevice\nhas-game\tdevice\n")

        def runner(_adb, args, **_kwargs):
            if args == ["devices"]:
                return listed
            serial = args[args.index("-s") + 1]
            return _result(b"999\n" if serial == "has-game" else b"")

        device = discover_game_device(Path("adb.exe"), runner=runner)
        self.assertEqual("has-game", device.serial)
        self.assertEqual(999, device.game_pid)

    def test_two_distinct_game_pids_raise_for_multi_instance(self):
        listed = _result(b"List of devices attached\na\tdevice\nb\tdevice\n")

        def runner(_adb, args, **_kwargs):
            if args == ["devices"]:
                return listed
            serial = args[args.index("-s") + 1]
            return _result(b"111\n" if serial == "a" else b"222\n")

        with self.assertRaisesRegex(EmulatorNotFound, "多个正在运行第七史诗"):
            discover_game_device(Path("adb.exe"), runner=runner)

    def test_same_game_pid_in_different_emulators_is_not_deduplicated(self):
        def runner(_adb, args):
            if args == ["devices"]:
                return _result(b"a\tdevice\nb\tdevice\n")
            if "boot_id" in args[-1]:
                return _result(b"12345678-1234-1234-1234-123456789abc" if args[1] == "a"
                               else b"abcdefab-1234-1234-1234-123456789abc")
            return _result(b"111\n")

        with self.assertRaisesRegex(EmulatorNotFound, "多个正在运行第七史诗"):
            discover_game_device(Path("adb.exe"), runner=runner)

    def test_no_game_running_raises_with_actionable_message(self):
        with self.assertRaisesRegex(EmulatorNotFound, "未找到正在运行第七史诗"):
            discover_game_device(Path("adb.exe"), runner=lambda _a, args: _result(b"online\tdevice\n" if args == ["devices"] else b""))

    def test_foreground_query_timeout_keeps_bilibili_available(self):
        def runner(_adb, args):
            if args == ["devices"]:
                return _result(b"emulator-5554\tdevice\n")
            if "dumpsys" in args:
                raise subprocess.TimeoutExpired(args, 2)
            return _result(b"43" if args[-1].endswith(".bilibili") else b"")

        device = discover_game_device(Path("adb.exe"), runner=runner)
        self.assertEqual("com.zlongame.cn.epicseven.bilibili", device.game_package)

    @patch("auto_game_unified.core.emulator_adb._local_emulator_ports", return_value=[])
    def test_unrelated_foreground_blocks_background_game(self, _ports):
        def runner(_adb, args):
            if args == ["devices"]:
                return _result(b"emulator-5554\tdevice\n")
            if "dumpsys" in args:
                return _result(b"topResumedActivity=ActivityRecord{abc u0 other.app/.Main t3}")
            return _result(b"42")

        with self.assertRaises(EmulatorNotFound):
            discover_game_device(Path("adb.exe"), runner=runner)

    def test_foreground_channel_wins_over_background_official_game(self):
        for channel, region in [("bilibili", "cn"), ("mi", "cn"), ("other", "unknown")]:
            package = "com.zlongame.cn.epicseven." + channel

            def runner(_adb, args, package=package):
                if args == ["devices"]:
                    return _result(b"List of devices attached\nemulator-5554\tdevice\n")
                if "dumpsys" in args:
                    return _result(f"mResumedActivity: ActivityRecord{{123 u0 {package}/.Main t7}}".encode())
                return _result(b"23" if args[-1] == package else b"42")

            device = discover_game_device(Path("adb.exe"), runner=runner)
            self.assertEqual(package, device.game_package)
            self.assertEqual(region, region_for_package(package))
        self.assertIsNone(region_for_package("other.app"))

    def test_overseas_package_is_recognized(self):
        listed = _result(b"List of devices attached\nemulator-5554\tdevice\n")

        def runner(_adb, args, **_kwargs):
            if args == ["devices"]:
                return listed
            return _result(b"4321\n" if "com.stove.epic7.google" in args else b"")

        device = discover_game_device(Path("adb.exe"), runner=runner)
        self.assertEqual(
            AdbDeviceSpec(
                serial="emulator-5554",
                game_pid=4321,
                game_package="com.stove.epic7.google",
            ),
            device,
        )

    def test_cn_package_region_label(self):
        self.assertEqual(REGION_CN, region_for_package(CN_GAME_PACKAGES[0]))
        self.assertEqual(
            REGION_OVERSEAS, region_for_package("com.stove.epic7.google")
        )
        self.assertIsNone(region_for_package(""))

    def test_offline_device_is_repaired_automatically(self):
        steps = [
            (["devices"], _result(b"List of devices attached\nemulator-5554\toffline\n")),
            (["reconnect", "offline"], _result()),
            (["devices"], _result(b"List of devices attached\n")),
            (["kill-server"], _result()),
            (["start-server"], _result(stdout=b"* daemon started successfully\n")),
            (["devices"], _result(b"List of devices attached\nemulator-5554\tdevice\n")),
            (["-s", "emulator-5554", "shell", "pidof", GAME_PACKAGES[0]], _result(b"2247\n")),
        ]
        calls: list[list[str]] = []

        def runner(_adb, args, **_kwargs):
            if "dumpsys" in args:
                return _result(returncode=1)
            expected, result = steps.pop(0)
            self.assertEqual(expected, args)
            calls.append(args)
            return result

        device = discover_game_device(Path("adb.exe"), runner=runner, allow_global_repair=True)
        self.assertEqual(
            AdbDeviceSpec(
                serial="emulator-5554",
                game_pid=2247,
                game_package=GAME_PACKAGES[0],
            ),
            device,
        )
        self.assertEqual([], steps)
        self.assertIn(["reconnect", "offline"], calls)
        self.assertIn(["kill-server"], calls)
        self.assertIn(["start-server"], calls)

    def test_repaired_online_device_without_game_does_not_restart_adb_service(self):
        calls: list[list[str]] = []

        def runner(_adb, args, **_kwargs):
            calls.append(args)
            if args == ["devices"]:
                offline = b"List of devices attached\nemulator-5554\toffline\n"
                online = b"List of devices attached\nemulator-5554\tdevice\n"
                return _result(offline if calls.count(["devices"]) == 1 else online)
            return _result()

        with self.assertRaisesRegex(EmulatorNotFound, "未找到正在运行第七史诗"):
            discover_game_device(Path("adb.exe"), runner=runner, allow_global_repair=True)
        self.assertIn(["reconnect", "offline"], calls)
        self.assertNotIn(["kill-server"], calls)
        self.assertNotIn(["start-server"], calls)

    @patch("auto_game_unified.core.emulator_adb.psutil.process_iter", return_value=[])
    def test_empty_device_list_does_not_touch_adb_service(self, _process_iter):
        calls: list[list[str]] = []

        def runner(_adb, args, **_kwargs):
            calls.append(args)
            return _result(b"List of devices attached\n")

        with self.assertRaisesRegex(EmulatorNotFound, "ADB 未连接到安卓设备"):
            discover_game_device(Path("adb.exe"), runner=runner)
        self.assertEqual([["devices"]], calls)

    @patch("auto_game_unified.core.emulator_adb.psutil.Process")
    @patch("auto_game_unified.core.emulator_adb.psutil.net_connections")
    @patch("auto_game_unified.core.emulator_adb.psutil.process_iter")
    def test_reconnects_two_emulators_on_their_actual_local_ports(self, process_iter, net_connections, live_process):
        live_process.return_value.create_time.return_value = 1.0
        process_iter.return_value = [
            SimpleNamespace(pid=11, info={"name": "MuMuNxDevice.exe", "create_time": 1.0}),
            SimpleNamespace(pid=22, info={"name": "LdVBoxHeadless.exe", "create_time": 1.0}),
            SimpleNamespace(pid=33, info={"name": "unrelated.exe", "create_time": 1.0}),
        ]
        net_connections.return_value = [
            SimpleNamespace(pid=pid, status=status, laddr=SimpleNamespace(ip=ip, port=port))
            for pid, status, ip, port in [
                (11, "LISTEN", "127.0.0.1", 16390),
                (22, "LISTEN", "127.0.0.1", 5567),
                (11, "ESTABLISHED", "127.0.0.1", 49000),
                (22, "LISTEN", "192.168.1.5", 5569),
                (33, "LISTEN", "127.0.0.1", 5555),
            ]
        ]
        ld, mumu = "127.0.0.1:5567", "127.0.0.1:16390"
        steps = [
            (["devices"], _result(b"List of devices attached\n")),
            (["connect", ld], _result(b"connected\n")),
            (["connect", mumu], _result(b"connected\n")),
            (["devices"], _result(f"{ld}\tdevice\n{mumu}\tdevice\n".encode())),
            *(
                (["-s", ld, "shell", "pidof", package], _result())
                for package in GAME_PACKAGES
            ),
            (["-s", mumu, "shell", "pidof", GAME_PACKAGES[0]], _result(b"1943\n")),
        ]

        def runner(_adb, args):
            if "dumpsys" in args:
                return _result(returncode=1)
            expected, response = steps.pop(0)
            self.assertEqual(expected, args)
            return response

        self.assertEqual(
            AdbDeviceSpec(
                serial=mumu, game_pid=1943, game_package=GAME_PACKAGES[0]
            ),
            discover_game_device(Path("adb.exe"), runner=runner),
        )
        self.assertEqual([], steps)

    @patch("auto_game_unified.core.emulator_adb.psutil.process_iter", return_value=[])
    def test_offline_devices_get_specific_hint(self, _process_iter):
        calls: list[list[str]] = []

        def runner(_adb, args, **_kwargs):
            calls.append(args)
            return _result(b"List of devices attached\nemulator-5554\toffline\n")

        with self.assertRaisesRegex(EmulatorNotFound, "offline") as caught:
            discover_game_device(Path("adb.exe"), runner=runner, allow_global_repair=True)
        self.assertIn("尝试修复 ADB 连接 2 次，仍未确认在线设备", str(caught.exception))
        self.assertIn(["reconnect", "offline"], calls)
        self.assertIn(["kill-server"], calls)


class AdbEmulatorClientTests(unittest.TestCase):
    """命令构造与失败可见性 —— 全是标准 adb 命令，与品牌无关。"""

    def setUp(self):
        self.device = AdbDeviceSpec(
            serial="127.0.0.1:7555", game_pid=42, game_package=GAME_PACKAGES[0]
        )
        self.calls: list[list[str]] = []

    def _client(self, runner):
        return AdbEmulatorClient(
            Path("adb.exe"), self.device, runner=runner, sleep_fn=lambda _: None
        )

    def test_tap_uses_serial_and_render_coordinates(self):
        def runner(_adb, args, **_kwargs):
            self.calls.append(args)
            return _result()

        self._client(runner).tap(1790, 274)
        self.assertEqual(
            ["-s", "127.0.0.1:7555", "shell", "input", "tap", "1790", "274"],
            self.calls[0],
        )

    def test_swipe_and_back_use_standard_adb(self):
        def runner(_adb, args, **_kwargs):
            self.calls.append(args)
            return _result()

        client = self._client(runner)
        client.swipe(1300, 798, 1300, 168, 500)
        client.back()
        self.assertEqual(
            ["-s", "127.0.0.1:7555", "shell", "input", "swipe", "1300", "798", "1300", "168", "500"],
            self.calls[0],
        )
        self.assertEqual(
            ["-s", "127.0.0.1:7555", "shell", "input", "keyevent", "4"],
            self.calls[1],
        )

    def test_tap_surfaces_dead_channel_even_with_zero_exit_code(self):
        def runner(_adb, args, **_kwargs):
            return _result(stdout=b"adb.exe: device offline\n", returncode=0)

        with self.assertRaisesRegex(RuntimeError, "退出码=0.*device offline") as caught:
            self._client(runner).tap(100, 100)
        self.assertNotIn("未送达游戏", str(caught.exception))
        self.assertNotIn("连接已断开", str(caught.exception))

    def test_nonzero_exit_without_error_marker_preserves_return_code(self):
        def runner(_adb, args, **_kwargs):
            return _result(returncode=1)

        with self.assertRaisesRegex(RuntimeError, "退出码=1；错误标记=无") as caught:
            self._client(runner).tap(100, 100)
        self.assertNotIn("连接已断开", str(caught.exception))

    def test_healthy_channel_is_not_false_positive(self):
        self._client(lambda _adb, _args, **_kw: _result()).tap(100, 100)

    def test_capture_retries_then_succeeds(self):
        good = _png_bytes()
        responses = [_result(stdout=b"bad"), _result(stdout=good)]

        def runner(_adb, args, **_kwargs):
            return responses.pop(0)

        from auto_game_unified.core.capture_timing import CaptureTiming

        timing = CaptureTiming()
        with timing.collect():
            frame = self._client(runner).screencap_bgr()
        self.assertEqual((1080, 1920, 3), frame.shape)
        self.assertEqual({"adb_png": 2, "decode": 2}, timing.calls)
        self.assertEqual({"PNG": 2}, timing.transports)

    def test_capture_fails_loudly_after_all_attempts(self):
        with self.assertRaisesRegex(RuntimeError, "连续 3 次取不到画面"):
            self._client(lambda _a, _args, **_kw: _result(stdout=b"bad")).screencap_bgr()

    def test_capture_decode_failure_retains_raw_payload(self):
        import os
        from tempfile import TemporaryDirectory

        from auto_game_unified.core.emulator_adb import CAPTURE_FAILURE_FILENAME

        payload = b"\x89PNG\r\n\x1a\n" + b"corrupted-png-bytes" * 8
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"EPIC7_DATA_DIR": directory}):
            with self.assertRaisesRegex(RuntimeError, "模拟器截图解码失败"):
                self._client(lambda _a, _args, **_kw: _result(stdout=payload)).screencap_bgr()
            retained = Path(directory) / "runtime_logs" / CAPTURE_FAILURE_FILENAME
            self.assertEqual(payload, retained.read_bytes())

    def test_healthy_png_never_invokes_recovery_or_file_capture(self):
        raw = _png_bytes()
        client = self._client(lambda _a, args, **_kw: (self.calls.append(args), _result(stdout=raw))[1])
        with patch("auto_game_unified.core.emulator_adb.recover_png", side_effect=AssertionError), \
                patch.object(client, "_capture_png_file", side_effect=AssertionError):
            actual = client.screencap_bgr()
        self.assertTrue(np.array_equal(actual, cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)))
        self.assertEqual(self.calls, [["-s", self.device.serial, "exec-out", "screencap", "-p"]])

    def test_decode_recovery_preserves_pixels_without_more_adb_calls(self):
        raw = _png_bytes()
        for payload in (b"WARNING: linker: test\n" + raw, raw.replace(b"\n", b"\r\n"),
                        raw.replace(b"\n", b"\r\r\n")):
            self.calls.clear()
            client = self._client(lambda _a, args, payload=payload, **_kw: (self.calls.append(args), _result(stdout=payload))[1])
            with patch("auto_game_unified.core.emulator_adb._retain_failed_capture") as retain:
                actual = client.screencap_bgr()
            self.assertTrue(np.array_equal(actual, cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)))
            self.assertEqual(len(self.calls), 1)
            retain.assert_called_once_with(payload)

    def test_failed_data_never_blindly_repaired(self):
        from auto_game_unified.core.adb_png_recovery import recover_png
        raw = _png_bytes()
        for payload in (
            b"unknown\n" + raw, b"[Warning] Multiple displays found\n" + raw,
            raw[:-12], b"WARNING: linker: display warning\n" + raw,
            b"WARNING: linker: test\n" + raw[:-12],
            b"WARNING: linker: test\n" + raw + raw,
        ):
            self.assertIsNone(recover_png(payload))

    def test_file_fallback_binds_transport_and_reuses_successful_provider(self):
        from auto_game_unified.core.emulator_adb import AdbContentTarget
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock
        import os
        boot_id = b"12345678-1234-5678-9abc-123456789abc"
        boot = sha256(boot_id).hexdigest()
        raw = _png_bytes()
        transport = 11
        display = b"1234"
        session = b"a11:4321:u0a10178"
        marker = display + b"|" + session + b"\n"
        game = self.device
        target = AdbContentTarget(game.serial, transport, boot, game.game_package)

        def runner(_adb, args, **_kw):
            self.calls.append(args)
            if args[:4] == ["-s", game.serial, "exec-out", "screencap"]:
                return _result(stdout=b"invalid")
            assert args[:2] == ["-t", "11"]
            if args[2] == "pull":
                Path(args[-1]).write_bytes(raw)
                return _result()
            if args[2:4] == ["shell", "cat"]:
                return _result(stdout=boot_id)
            if args[2:4] == ["shell", "rm"]:
                return _result()
            raise AssertionError(args)

        def guarded(t, command, **kw):
            self.assertEqual(t.transport_id, transport)
            self.assertTrue(kw["read"] and kw["png_recovery"])
            if command == "true":
                self.assertEqual(t.physical_display, display.decode())
                self.assertEqual(t.window_session, session.decode())
                return _result(stdout=marker)
            self.assertIn("screencap", command)
            return _result(stdout=marker + b"ARKY_CAPTURE_OK")

        client = self._client(runner)
        client.boot_identity = boot
        with TemporaryDirectory() as d, patch.dict(os.environ, {"EPIC7_DATA_DIR": d}), \
                patch.object(client, "content_target", return_value=target), \
                patch.object(client, "_run_content_target", side_effect=guarded) as guard:
            first = client.screencap_bgr()
            second = client.screencap_bgr()
        self.assertTrue(np.array_equal(first, second))
        self.assertEqual(client.png_file_binding(), "11:1234:a11:4321:u0a10178")
        self.assertEqual(sum(c[0] == "-s" for c in self.calls), 3)
        self.assertEqual(sum(c[2] == "pull" for c in self.calls), 2)
        self.assertEqual(guard.call_count, 4)
        pulled = [c[3] for c in self.calls if c[2] == "pull"]
        self.assertEqual(len(set(pulled)), 2)
        worker = self._client(Mock())
        worker.boot_identity = boot
        with patch.object(worker, "content_target", return_value=target):
            worker.restore_png_file_binding(client.png_file_binding())
        self.assertEqual(worker.png_file_binding(), client.png_file_binding())

    def test_mixed_connection_and_decode_failures_do_not_switch_provider(self):
        replies = [_result(stdout=b"bad"), _result(returncode=1), _result(stdout=b"bad")]
        client = self._client(lambda *_a, **_kw: replies.pop(0))
        client.boot_identity = "a" * 64
        with patch.object(client, "content_target", side_effect=AssertionError), \
                patch("auto_game_unified.core.emulator_adb._retain_failed_capture"):
            with self.assertRaisesRegex(RuntimeError, "连续 3 次"):
                client.screencap_bgr()
        self.assertEqual(client.png_file_binding(), "")

    def test_file_fallback_rejects_missing_receipt_and_never_pulls(self):
        from auto_game_unified.core.emulator_adb import AdbContentTarget
        boot_id = b"12345678-1234-5678-9abc-123456789abc"
        boot = sha256(boot_id).hexdigest()
        target = AdbContentTarget(self.device.serial, 11, boot, self.device.game_package)
        def runner(_a, args, **_kw):
            self.calls.append(args)
            return _result(stdout=boot_id if args[3] == "cat" else b"")
        client = self._client(runner)
        client.boot_identity = boot
        with patch.object(client, "_run_content_target", return_value=_result(stdout=b"1234\n")):
            with self.assertRaisesRegex(RuntimeError, "有效显示器及窗口身份"):
                client._capture_png_file(target)
        self.assertFalse(any(c[2] == "pull" for c in self.calls))
        self.assertEqual(client.png_file_binding(), "")

    def test_restore_file_mode_requires_matching_transport_and_window_session(self):
        from auto_game_unified.core.emulator_adb import AdbContentTarget
        client = self._client(lambda *_a, **_kw: _result())
        client.boot_identity = "a" * 64
        target = AdbContentTarget(self.device.serial, 12, client.boot_identity,
                                  self.device.game_package)
        with patch.object(client, "content_target", return_value=target):
            client.restore_png_file_binding("11:1234:a11:4321:u0a10178")
        self.assertEqual(client.png_file_binding(), "")

    def test_empty_failure_cannot_retain_previous_payload(self):
        import os
        from tempfile import TemporaryDirectory
        from auto_game_unified.core.emulator_adb import _retain_failed_capture, CAPTURE_FAILURE_FILENAME
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"EPIC7_DATA_DIR": directory}):
            _retain_failed_capture(b"old")
            _retain_failed_capture(b"")
            self.assertFalse((Path(directory) / "runtime_logs" / CAPTURE_FAILURE_FILENAME).exists())

    def test_display_density_reads_wm_density(self):
        def runner(_adb, args, **_kwargs):
            self.calls.append(args)
            return _result(stdout=b"Physical density: 280\n")

        density = self._client(runner).display_density()
        self.assertEqual(DisplayDensity(physical=280), density)
        self.assertEqual(
            ["-s", "127.0.0.1:7555", "shell", "wm density"],
            self.calls[0],
        )

    def test_display_density_failure_uses_dpi_error_code(self):
        from auto_game_unified.core.environment_trace import ProbeError

        def runner(_adb, _args, **_kwargs):
            return _result(stderr=b"adb.exe: device offline\n", returncode=1)

        with self.assertRaises(ProbeError) as caught:
            self._client(runner).display_density()
        self.assertEqual("ENV-DPI-001", caught.exception.code)
        self.assertIn("读取模拟器 DPI 失败", str(caught.exception))

    def test_raw_command_supports_pull_for_portrait_channel(self):
        def runner(_adb, args, **_kwargs):
            self.calls.append(args)
            return _result()

        self._client(runner).run_raw("pull /sdcard/a.png C:/tmp/a.png")
        self.assertEqual(
            ["-s", "127.0.0.1:7555", "pull", "/sdcard/a.png", "C:/tmp/a.png"],
            self.calls[0],
        )


class ParseWmDensityTests(unittest.TestCase):
    def test_physical_only_uses_physical_as_effective(self):
        density = parse_wm_density("Physical density: 280\n")
        self.assertEqual(DisplayDensity(280), density)
        self.assertEqual(280, density.effective)
        self.assertEqual(REQUIRED_DISPLAY_DENSITY, density.effective)

    def test_override_takes_precedence(self):
        output = "Physical density: 280\nOverride density: 320\n"
        density = parse_wm_density(output)
        self.assertEqual(DisplayDensity(280, 320), density)
        self.assertEqual(320, density.effective)

    def test_missing_physical_line_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_wm_density("Override density: 320\n")
        with self.assertRaises(ValueError):
            parse_wm_density("")


class UnifiedWindowTests(unittest.TestCase):
    """Epic7Window 使用原图取图和同一物理坐标的输入。"""

    def setUp(self):
        self.device = AdbDeviceSpec(
            serial="s", game_pid=1, game_package=GAME_PACKAGES[0]
        )
        self.client = AdbEmulatorClient(
            Path("adb.exe"),
            self.device,
            runner=lambda _adb, _args, **_kw: _result(stdout=_png_bytes()),
            sleep_fn=lambda _: None,
        )
        self.window = Epic7Window(client=self.client)

    def test_capture_returns_1920x1080_game_pixels_without_padding(self):
        frame = np.full((1080, 1920, 3), 130, dtype=np.uint8)
        with patch.object(self.client, "capture_render", return_value=frame):
            capture = self.window.capture()
        self.assertEqual((1080, 1920, 3), capture.shape)
        self.assertTrue(np.all(capture == 130))

    def test_click_preserves_render_point(self):
        with patch.object(self.client, "tap") as tap:
            self.window.click_content((1790, 274))
        tap.assert_called_once_with(1790, 274)

    def test_click_rejects_negative_coordinate(self):
        with self.assertRaisesRegex(RuntimeError, "渲染区外"):
            self.window.click_content((10, -1))

    def test_swipe_preserves_render_points(self):
        with patch.object(self.client, "swipe") as swipe:
            self.window.swipe_content((1300, 798), (1300, 168), 500)
        swipe.assert_called_once_with(1300, 798, 1300, 168, 500)

    def test_process_id_is_the_game_pid(self):
        self.assertEqual(1, self.window.process_id())

    def test_display_density_delegates_to_adb_client(self):
        with patch.object(self.client, "display_density", return_value=DisplayDensity(280)) as query:
            self.assertEqual(DisplayDensity(280), self.window.display_density())
        query.assert_called_once_with()

    def test_activate_is_a_no_op(self):
        # ADB 注入不需要前台焦点 —— 所有模拟器一视同仁。
        self.assertIsNone(self.window.activate())


if __name__ == "__main__":
    unittest.main()


def test_unauthorized_device_evidence_without_serial(monkeypatch):
    from auto_game_unified.core import emulator_adb
    from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment

    monkeypatch.setattr(emulator_adb, "_local_emulator_ports", lambda *_: [])
    trace = EnvironmentTrace("emulator", "manual")
    with collect_environment(trace):
        try:
            discover_game_device(Path("adb.exe"), runner=lambda _a, _args: _result(b"private-device-id\tunauthorized\n"))
        except emulator_adb.EmulatorNotFound as error:
            assert error.code == "ENV-ADB-005"
        else:
            raise AssertionError("unauthorized device must block")
    assert "private-device-id" not in str(trace.snapshot())
    assert any(e.get("state") == "unauthorized" for e in trace.events)


def test_vendor_adb_candidates_fallback_from_invalid_path(tmp_path, monkeypatch):
    from auto_game_unified.core import emulator_adb as mod

    invalid = tmp_path / "adb.exe"
    invalid.write_bytes(b"not adb")
    install = tmp_path / "蓝叠"
    install.mkdir()
    process = install / "HD-Player.exe"
    vendor_adb = install / "HD-Adb.exe"
    vendor_adb.write_bytes(b"mock")
    monkeypatch.setattr(mod.shutil, "which", lambda _: str(invalid))
    monkeypatch.setattr(mod.psutil, "process_iter",
                        lambda _: [SimpleNamespace(info={"exe": str(process)})])
    calls = []

    def version(adb, args, **kwargs):
        calls.append((adb, args, kwargs))
        return _result(b"Android Debug Bridge version 1.0.41" if adb == vendor_adb else b"invalid")

    monkeypatch.setattr(mod, "_run", version)
    assert find_adb() == vendor_adb.resolve()
    assert [call[1] for call in calls] == [["version"], ["version"]]


def test_unknown_process_does_not_supply_executables(tmp_path):
    from auto_game_unified.core.emulator_rules import adb_paths_for_process

    assert adb_paths_for_process(tmp_path / "unrelated.exe") == ()


def test_vendor_rules_preserve_existing_listener_scope():
    from auto_game_unified.core.emulator_rules import listener_process_names

    assert listener_process_names() == {
        "mumunxdevice.exe", "nemuheadless.exe", "dnplayer.exe",
        "ldvboxheadless.exe", "hd-player.exe", "nox.exe", "noxvmhandle.exe",
        "memu.exe", "memuheadless.exe",
    }


def test_default_offline_probe_does_not_restart_shared_adb(monkeypatch):
    import pytest
    from auto_game_unified.core import emulator_adb as mod

    monkeypatch.setattr(mod, "_local_emulator_ports", lambda *_: [])
    calls = []

    def runner(_adb, args):
        calls.append(args)
        return _result(b"emulator-5554\toffline\n")

    with pytest.raises(EmulatorNotFound) as caught:
        discover_game_device(Path("adb.exe"), runner=runner)
    assert caught.value.code == "ENV-ADB-004"
    assert calls == [["devices"]]


def test_online_unrelated_device_does_not_prevent_local_discovery(monkeypatch):
    from auto_game_unified.core import emulator_adb as mod

    monkeypatch.setattr(mod, "_local_emulator_ports", lambda *_: [16384])
    connected = False
    calls = []

    def runner(_adb, args):
        nonlocal connected
        calls.append(args)
        if args == ["devices"]:
            return _result(b"unrelated\tdevice\n" +
                           (b"127.0.0.1:16384\tdevice\n" if connected else b""))
        if args == ["connect", "127.0.0.1:16384"]:
            connected = True
            return _result(b"connected")
        if args[:2] == ["-s", "127.0.0.1:16384"] and args[-1] == GAME_PACKAGES[0]:
            return _result(b"123\n")
        return _result()

    device = discover_game_device(Path("adb.exe"), runner=runner)
    assert device.serial == "127.0.0.1:16384"
    assert ["kill-server"] not in calls


def test_failed_pidof_cannot_select_game(monkeypatch):
    import pytest
    from auto_game_unified.core import emulator_adb as mod

    monkeypatch.setattr(mod, "_local_emulator_ports", lambda *_: [])

    def runner(_adb, args):
        if args == ["devices"]:
            return _result(b"target\tdevice\n")
        return _result(b"123\n", returncode=1)

    with pytest.raises(EmulatorNotFound) as caught:
        discover_game_device(Path("adb.exe"), runner=runner)
    assert caught.value.code == "ENV-GAME-001"


def test_excessive_local_ports_block_without_connecting(monkeypatch):
    import pytest
    from auto_game_unified.core import emulator_adb as mod

    monkeypatch.setattr(mod, "_local_emulator_ports", lambda *_: list(range(16000, 16017)))
    calls = []

    def runner(_adb, args):
        calls.append(args)
        return _result()

    with pytest.raises(EmulatorNotFound) as caught:
        discover_game_device(Path("adb.exe"), runner=runner)
    assert caught.value.code == "ENV-ADB-007"
    assert calls == [["devices"]]


def test_invalid_boot_identity_never_merges_devices():
    for invalid in (b"", b"3286", b"Permission denied", b"00000000-0000-0000-0000-000000000000"):
        def runner(_adb, args, invalid=invalid):
            if args == ["devices"]:
                return _result(b"a\tdevice\nb\tdevice\n")
            if "boot_id" in args[-1]:
                return _result(invalid)
            return _result(b"3286")
        with unittest.TestCase().assertRaises(EmulatorNotFound) as caught:
            discover_game_device(Path("adb.exe"), runner=runner)
        assert caught.exception.code == "ENV-GAME-003"


def test_same_boot_and_pid_different_packages_are_not_merged():
    def runner(_adb, args):
        if args == ["devices"]:
            return _result(b"a\tdevice\nb\tdevice\n")
        if "boot_id" in args[-1]:
            return _result(b"12345678-1234-1234-1234-123456789abc")
        target = GAME_PACKAGES[0] if args[1] == "a" else GAME_PACKAGES[-1]
        return _result(b"123" if args[-1] == target else b"", returncode=0 if args[-1] == target else 1)
    with unittest.TestCase().assertRaises(EmulatorNotFound) as caught:
        discover_game_device(Path("adb.exe"), runner=runner)
    assert caught.exception.code == "ENV-GAME-003"


def test_boot_query_timeout_does_not_merge_devices():
    def runner(_adb, args):
        if args == ["devices"]:
            return _result(b"a\tdevice\nb\tdevice\n")
        if "boot_id" in args[-1]:
            raise subprocess.TimeoutExpired("adb", 3)
        return _result(b"123")
    with unittest.TestCase().assertRaises(EmulatorNotFound) as caught:
        discover_game_device(Path("adb.exe"), runner=runner)
    assert caught.exception.code == "ENV-GAME-003"


def test_guided_brand_uses_vendor_adb_before_unrelated_path(tmp_path, monkeypatch):
    from auto_game_unified.core import emulator_adb as mod

    ld = tmp_path / "ld" / "dnplayer.exe"
    other = tmp_path / "nox" / "nox.exe"
    for executable in (ld, other):
        executable.parent.mkdir()
        executable.touch()
    vendor = ld.parent / "adb.exe"
    vendor.touch()
    (other.parent / "nox_adb.exe").touch()
    monkeypatch.setattr(mod.shutil, "which", lambda *_: str(other.parent / "nox_adb.exe"))
    monkeypatch.setattr(mod.psutil, "process_iter", lambda *_: [
        SimpleNamespace(info={"exe": str(other)}), SimpleNamespace(info={"exe": str(ld)}),
    ])
    checked = []
    def version(path):
        checked.append(path)
        return "1.0.41"
    monkeypatch.setattr(mod, "_adb_version", version)
    assert find_adb(brand="ldplayer") == vendor.resolve()
    assert checked == [vendor.resolve()]


def test_guided_directory_finds_vendor_filename_and_does_not_fallback(tmp_path, monkeypatch):
    import pytest
    from auto_game_unified.core import emulator_adb as mod

    root = tmp_path / "中文安装"
    root.mkdir()
    target = root / "HD-Adb.exe"
    target.touch()
    unrelated = tmp_path / "adb.exe"
    unrelated.touch()
    monkeypatch.setattr(mod.shutil, "which", lambda *_: str(unrelated))
    monkeypatch.setattr(mod, "_adb_version", lambda *_: "1.0.41")
    assert find_adb(brand="bluestacks", directory=str(root)) == target.resolve()
    target.unlink()
    with pytest.raises(EmulatorNotFound) as caught:
        find_adb(brand="bluestacks", directory=str(root))
    assert caught.value.code == "ENV-ADB-001"


def test_guided_directory_does_not_scan_sibling_installation(tmp_path, monkeypatch):
    import pytest
    from auto_game_unified.core import emulator_adb as mod

    root = tmp_path / "selected"
    root.mkdir()
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    (sibling / "adb.exe").touch()
    monkeypatch.setattr(mod, "_adb_version", lambda *_: pytest.fail("unrelated executable must not run"))
    with pytest.raises(EmulatorNotFound):
        find_adb(directory=str(root))


@pytest.mark.parametrize("outcome", [
    "fast", "slow", "animated", "raw-fallback", "first-invalid", "lost-source",
    "lost-after", "raw-timeout", "raw-empty", "changed-window", "changed-fallback",
    "stopped-before-fallback",
])
def test_shop_raw_direct_binds_every_frame_and_fallback(monkeypatch, outcome):
    from auto_game_unified.core import emulator_adb as mod
    from auto_game_unified.core.runtime import ManualStop

    # Performance is no longer an in-run decision. The capture path must not
    # invoke timers or any PNG comparison to decide whether RAW is acceptable.
    monkeypatch.setattr(mod, "perf_counter", lambda: pytest.fail("shop must not run a speed trial"))
    png_calls, raw_calls, messages, order = [], [], [], []
    header = pack("<IIII", 1920, 1080, 1, 1)
    image = np.full((1080, 1920, 3), (7, 17, 47), dtype=np.uint8)
    animated = np.full_like(image, (97, 98, 97))
    ok, png = cv2.imencode(".png", image)
    assert ok
    raw = header + bytes((47, 17, 7, 255)) * (1920 * 1080)
    boot = b"12345678-1234-1234-1234-123456789abc"
    marker = b"8|a11:4321:u0a10178\n"

    def runner(adb, args, *, timeout=None):
        if args == ["devices", "-l"]:
            return _result(b"emulator-5554 device transport_id:19\n")
        if args == ["-t", "19", "shell", "cat", "/proc/sys/kernel/random/boot_id"]:
            return _result(boot + b"\n")
        assert args[:3] == ["-t", "19", "exec-out"]
        command = args[-1]
        assert "/proc/sys/kernel/random/boot_id" in command
        assert "Viewport INTERNAL" in command
        if command.endswith('screencap -d "$physical" -p'):
            png_calls.append(command)
            order.append("png")
            if outcome == "changed-fallback":
                return _result(b"9|a11:4321:u0a10178\n" + png.tobytes())
            return _result(marker + png.tobytes())
        assert 'screencap -d "$1"' in command
        raw_calls.append(command)
        order.append("raw")
        if len(raw_calls) == 1:
            assert '[ "$physical" = "8" ]' not in command
        else:
            assert '[ "$physical" = "8" ]' in command
            assert '[ "$session" = "a11:4321:u0a10178" ]' in command
        if outcome == "raw-timeout":
            raise subprocess.TimeoutExpired("adb", timeout)
        if outcome == "raw-empty":
            return _result()
        if outcome == "lost-source" or (outcome == "lost-after" and len(raw_calls) == 2):
            return _result(b"ARKY_GUARD_46\n", returncode=42)
        if outcome == "changed-window" and len(raw_calls) == 2:
            return _result(b"8|a11:9876:u0a10178\n" + raw)
        if outcome in ("first-invalid", "changed-fallback", "stopped-before-fallback"):
            return _result(marker + header + b"short")
        if outcome == "raw-fallback" and len(raw_calls) == 2:
            return _result(marker + header + b"short")
        if outcome == "animated" and len(raw_calls) == 2:
            return _result(marker + header + bytes((97, 98, 97, 255)) * (1920 * 1080))
        return _result(marker + raw)

    client = AdbEmulatorClient(Path("adb.exe"), AdbDeviceSpec("emulator-5554", 4321, "com.stove.epic7.google"), runner=runner)
    client.boot_identity = sha256(boot).hexdigest()

    def check_stop():
        if outcome == "stopped-before-fallback" and raw_calls:
            raise ManualStop("用户停止")

    def capture():
        return client.capture_render_trial(check_stop=check_stop, report=messages.append)

    if outcome in ("lost-source", "changed-fallback", "stopped-before-fallback"):
        expected = ManualStop if outcome == "stopped-before-fallback" else RuntimeError
        with pytest.raises(expected):
            capture()
        assert order == (["raw", "png"] if outcome == "changed-fallback" else ["raw"])
        return
    np.testing.assert_array_equal(capture(), image)
    assert order[0] == "raw"
    assert client.shop_trial_target().physical_display == "8"
    assert client.shop_trial_target().window_session == "a11:4321:u0a10178"
    assert all("pidof" not in command for command in png_calls + raw_calls)
    if outcome in ("lost-after", "changed-window"):
        with pytest.raises(RuntimeError):
            capture()
        assert order == ["raw", "raw"]  # Never fallback on identity failure.
        return
    np.testing.assert_array_equal(capture(), animated if outcome == "animated" else image)
    if outcome in ("fast", "slow", "animated"):
        assert client._render_trial == "raw"
        assert order == ["raw", "raw"]
        assert messages == ["模式=刷书签 模拟器取图=原始无损帧"]
    elif outcome == "raw-fallback":
        assert client._render_trial == "png"
        assert order == ["raw", "raw", "png"]
        capture()
        assert order == ["raw", "raw", "png", "png"]
        assert '[ "$physical" = "8" ]' in png_calls[0]
        assert '[ "$session" = "a11:4321:u0a10178" ]' in png_calls[0]
    else:
        assert client._render_trial == "png"
        assert order == ["raw", "png", "png"]
        assert '[ "$physical" = "8" ]' in png_calls[1]
        assert '[ "$session" = "a11:4321:u0a10178" ]' in png_calls[1]


@pytest.mark.parametrize("stage", ["top", "peak", "bottom"])
def test_raw_decoder_preserves_all_pixels_of_recorded_shop_frame(stage):
    from auto_game_unified.core.adb_raw_frame import decode_opaque_rgba_bgr
    from auto_game_unified.core.frame_geometry import RENDER_SIZE, require_render_frame
    from auto_game_unified.core.image_io import imread

    fixture = (Path(__file__).parent / "fixtures" / "epic7_shop_refresh"
               / f"shop_scroll_{stage}_live_20260914_a.png")
    archived = imread(fixture)
    assert archived is not None
    require_render_frame(archived)
    bgr = archived
    rgba = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGBA)
    encoded = pack("<IIII", *RENDER_SIZE, 1, 1) + rgba.tobytes()
    np.testing.assert_array_equal(decode_opaque_rgba_bgr(encoded, RENDER_SIZE), bgr)


def test_shop_wrapper_identity_failure_prevents_generic_return_home():
    from auto_game_unified.core.runtime import ManualStop, SceneEvidenceUnconfirmed
    from auto_game_unified.core.window import Epic7Window

    def lost():
        raise RuntimeError("模拟器同会话操作失败")

    with pytest.raises(SceneEvidenceUnconfirmed, match="模拟器同会话操作失败"):
        Epic7Window._shop_target_operation(lost)

    def stopped():
        raise ManualStop("stop")

    with pytest.raises(ManualStop):
        Epic7Window._shop_target_operation(stopped)


def test_all_profiles_share_landscape_viewport_guard(monkeypatch):
    from auto_game_unified.core.emulator_adb import AdbContentTarget

    boot = "a" * 64
    commands = []
    def runner(_adb, args, **kwargs):
        commands.append(args[-1])
        return _result(b"8\n")

    client = AdbEmulatorClient(
        Path("adb.exe"), AdbDeviceSpec("emulator-5554", 4321, "com.stove.epic7.google"),
        runner=runner,
    )
    client.boot_identity = boot
    monkeypatch.setattr(client, "_content_transport", lambda: 19)
    target = AdbContentTarget("emulator-5554", 19, boot, "com.stove.epic7.google", "8", "a11:4321:u0a10178")
    client._run_content_target(target, "true", read=True)
    client._run_content_target(target, "true", read=True, shop_trial=True)
    client._run_content_target(target, "true", read=True, fixed_point=True)
    client._run_content_target(target, "true", read=True, png_recovery=True)
    client._run_content_target(target, "true", read=False)
    public, shop, fixed, recovery, public_input = commands
    assert 'for o in 0 1 3' in public
    assert 'sort -u' in public
    assert '[ "$physical" = "8" ]' not in public
    assert 'for o in 0 1 3' in shop
    assert 'sort -u' in shop
    assert '[ "$physical" = "8" ]' in shop
    assert 'for o in 0 1 3' in fixed
    assert '[ "$physical" = "8" ]' in fixed
    assert 'wm density' in fixed and '280' in fixed
    assert 'wm density' not in public and 'wm density' not in shop
    # Preview/capture, PNG recovery, RAW shop and input use an identical viewport guard.
    # Each operation still obtains the input dump only once.
    def viewport_guard(command):
        assert command.count("dumpsys input") == 1
        return command[command.index("viewports=$(dumpsys input"):command.index('case "$viewports" in *"uniqueId=local:')]

    assert len({viewport_guard(command) for command in commands}) == 1
    assert '[ "$physical" = "8" ]' in recovery
    assert '[ "$physical" = "8" ]' in public_input
    assert 'wm density' not in recovery and 'wm density' not in public_input


def test_fixed_point_requires_positive_adb_dispatch_receipt(monkeypatch):
    from auto_game_unified.core.emulator_adb import AdbContentTarget

    boot = "b" * 64
    outputs = [b"", b"ARKY_FIXED_POINT_SENT\n"]
    commands = []
    def runner(_adb, args, **kwargs):
        commands.append(args[-1])
        return _result(outputs.pop(0))

    client = AdbEmulatorClient(
        Path("adb.exe"), AdbDeviceSpec("emulator-5554", 4321, "com.stove.epic7.google"),
        runner=runner,
    )
    client.boot_identity = boot
    monkeypatch.setattr(client, "_content_transport", lambda: 19)
    target = AdbContentTarget("emulator-5554", 19, boot, "com.stove.epic7.google", "8", "a11:4321:u0a10178")
    with pytest.raises(RuntimeError, match="未重试"):
        client.click_content_target(target, (10, 20), after_validation=lambda: None, fixed_point=True)
    client.click_content_target(target, (10, 20), after_validation=lambda: None, fixed_point=True)
    assert len(commands) == 2
    assert all("input touchscreen -d 0 tap 10 20" in cmd and "ARKY_FIXED_POINT_SENT" in cmd for cmd in commands)

@pytest.mark.parametrize("marker", [b"ARKY_GUARD_46\n", b"518|b22:9876:u0a10178\n", b"518\n"])
def test_bound_capture_never_accepts_unknown_or_replaced_window(marker, monkeypatch):
    from auto_game_unified.core.emulator_adb import AdbContentTarget
    boot = "a" * 64
    target = AdbContentTarget("emulator-5554", 11, boot, GAME_PACKAGES[0], "518", "a11:4321:u0a10178")
    client = AdbEmulatorClient(Path("adb.exe"), AdbDeviceSpec(target.serial, 123, target.package),
                               runner=lambda *_a, **_kw: _result(marker))
    client.boot_identity = boot
    monkeypatch.setattr(client, "_content_transport", lambda: 11)
    with pytest.raises(RuntimeError, match="会话"):
        client.capture_content_target(target, shop_trial=True)


def test_bound_input_refuses_target_without_observed_window_session(monkeypatch):
    from auto_game_unified.core.emulator_adb import AdbContentTarget
    target = AdbContentTarget("emulator-5554", 11, "a" * 64, GAME_PACKAGES[0], "518")
    client = AdbEmulatorClient(Path("adb.exe"), AdbDeviceSpec(target.serial, 999, target.package),
                               runner=lambda *_a, **_kw: pytest.fail("unbound input dispatched"))
    monkeypatch.setattr(client, "_content_transport", lambda: 11)
    with pytest.raises(RuntimeError, match="内容目标已变化"):
        client.click_content_target(target, (10, 20), after_validation=lambda: None)


def test_bound_png_decode_failure_recovers_only_on_same_session(monkeypatch):
    from auto_game_unified.core.emulator_adb import AdbContentTarget, _CAPTURE_ATTEMPTS
    from auto_game_unified.core.runtime import SceneEvidenceUnconfirmed

    target = AdbContentTarget("emulator-5554", 11, "a" * 64, GAME_PACKAGES[0])
    client = AdbEmulatorClient(Path("adb.exe"), AdbDeviceSpec(target.serial, 123, target.package))
    client.boot_identity = target.boot
    calls = []
    saved = []
    image = np.zeros((1080, 1920, 3), np.uint8)

    def captured(t, *args, **kwargs):
        calls.append(t)
        return _result(stdout=b"518|a11:4321:u0a10178\ninvalid")

    def file_image(t):
        assert t.transport_id == 11 and t.physical_display == "518"
        assert t.window_session == "a11:4321:u0a10178"
        saved.append(t)
        client._png_file_target = t
        return image

    monkeypatch.setattr(client, "_run_content_target", captured)
    monkeypatch.setattr(client, "_capture_png_file", file_image)
    monkeypatch.setattr(client, "_sleep", lambda _: None)
    monkeypatch.setattr("auto_game_unified.core.emulator_adb._retain_failed_capture", lambda _: None)
    for _ in range(2):
        frame, actual = client.capture_content_target(target)
        assert frame is image and actual == saved[0]
    assert len(calls) == _CAPTURE_ATTEMPTS and calls[1:] == [actual] * (_CAPTURE_ATTEMPTS - 1)
    assert len(saved) == 2
    with pytest.raises(SceneEvidenceUnconfirmed):
        client.capture_content_target(AdbContentTarget(target.serial, 12, target.boot, target.package))
    assert len(saved) == 2
