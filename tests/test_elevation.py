"""Windows 自身令牌查询与 ADB 预检权限域隔离回归。

模拟器设备的 Android PID 不是 Windows 宿主 PID；PC 实际宿主窗口权限
由 test_desktop_preflight 的真实权限门槛矩阵覆盖。
"""

from __future__ import annotations

import numpy as np
import pytest

from auto_game_unified.core import elevation
from auto_game_unified.core.emulator_adb import DisplayDensity
from auto_game_unified.desktop import preflight as preflight_module
from auto_game_unified.desktop.preflight import PreflightStatus


def screen_frame():
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[100:300, 200:500] = 255
    return screen


def test_current_process_reader_returns_bool():
    """平台实际接口能安全报告当前进程的提升状态。"""
    assert isinstance(elevation.current_process_elevated(), bool)


def test_preflight_has_no_warning_when_the_window_is_anonymous():
    """普通窗口（拿不到 PID）不该凭空多出一行提示。"""
    report = preflight_module.run_preflight(
        window_factory=_AnonymousWindow, platform_name="Windows"
    )

    assert report.warning is None


class _AnonymousWindow:
    def display_density(self):
        return DisplayDensity(280)

    def capture_content(self):
        return screen_frame()


@pytest.mark.parametrize("host_pid,host_elevated,assistant_elevated", [
    (4242, True, False),
    (4242, False, False),
    (4321, True, False),
    (None, False, False),
    (4242, True, True),
])
@pytest.mark.parametrize("reuse", [False, True])
def test_emulator_preflight_does_not_query_windows_for_guest_pid(
    monkeypatch, host_pid, host_elevated, assistant_elevated, reuse,
):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from auto_game_unified.core import emulator_adb
    from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment
    from auto_game_unified.core.window import Epic7Window

    # Fake the Win32 token surface, not the preflight policy. The Android PID
    # remains 4242 regardless of the independent Windows process table.
    own_process_handle = 100
    other_process_handle = 200

    def open_process(_access, _inherit, pid):
        return other_process_handle if pid == host_pid else 0

    def open_token(handle, _access, output):
        output._obj.value = handle
        return 1

    def token_information(token, _class, output, _size, _returned):
        output._obj.value = int(
            assistant_elevated if token.value == own_process_handle else host_elevated
        )
        return 1

    kernel32 = SimpleNamespace(
        GetCurrentProcess=Mock(return_value=own_process_handle),
        OpenProcess=Mock(side_effect=open_process),
        CloseHandle=Mock(return_value=True),
    )
    advapi32 = SimpleNamespace(
        OpenProcessToken=Mock(side_effect=open_token),
        GetTokenInformation=Mock(side_effect=token_information),
    )
    monkeypatch.setattr(elevation.ctypes, "windll",
                        SimpleNamespace(kernel32=kernel32, advapi32=advapi32),
                        raising=False)

    class AndroidWindow:
        process_id = Epic7Window.process_id

        def __init__(self):
            self._client = SimpleNamespace(device=SimpleNamespace(game_pid=4242))
            self.closed = False

        def display_density(self):
            return DisplayDensity(emulator_adb.REQUIRED_DISPLAY_DENSITY)

        def capture_content(self):
            return screen_frame()

        def close(self):
            self.closed = True

    probe = AndroidWindow()
    assert probe.process_id() == 4242
    trace = EnvironmentTrace("emulator", "test")
    with collect_environment(trace):
        report = preflight_module.run_preflight(
            platform_name="Windows", window_factory=lambda: probe,
            discovered_window=probe if reuse else None,
        )

    assert report.status is PreflightStatus.PASS
    assert report.can_start
    assert report.warning is None
    assert probe.closed
    assert report.screen_size == (1920, 1080)
    kernel32.GetCurrentProcess.assert_not_called()
    kernel32.OpenProcess.assert_not_called()
    advapi32.OpenProcessToken.assert_not_called()
    event = next(e for e in trace.events if e["event"] == "input_condition")
    assert event["status"] == "not_live_tested"


@pytest.mark.parametrize("target_elevated", [False, True])
def test_pc_host_token_query_configures_handle_types_without_emulator(
    monkeypatch, target_elevated,
):
    from ctypes import wintypes
    from types import SimpleNamespace
    from unittest.mock import Mock

    from auto_game_unified.core import pc_window

    host_pid = 4242
    process_handle = 0x100001234
    token_handle = 0x100005678

    def open_process(access, inherit, pid):
        assert kernel32.OpenProcess.restype is wintypes.HANDLE
        assert kernel32.OpenProcess.argtypes == [
            wintypes.DWORD, wintypes.BOOL, wintypes.DWORD,
        ]
        assert (access, inherit, pid) == (0x1000, False, host_pid)
        return process_handle

    def open_token(handle, access, output):
        assert handle == process_handle
        assert access == 0x0008
        output._obj.value = token_handle
        return 1

    def token_information(token, _class, output, _size, _returned):
        assert token.value == token_handle
        output._obj.value = int(target_elevated)
        return 1

    kernel32 = SimpleNamespace(
        GetCurrentProcess=Mock(),
        OpenProcess=Mock(side_effect=open_process),
        CloseHandle=Mock(return_value=True),
    )
    advapi32 = SimpleNamespace(
        OpenProcessToken=Mock(side_effect=open_token),
        GetTokenInformation=Mock(side_effect=token_information),
    )
    monkeypatch.setattr(pc_window.ctypes, "windll",
                        SimpleNamespace(kernel32=kernel32, advapi32=advapi32),
                        raising=False)

    assert pc_window._is_process_elevated(host_pid) is target_elevated
    assert kernel32.CloseHandle.call_count == 2
    assert kernel32.CloseHandle.call_args_list[0].args[0].value == token_handle
    assert kernel32.CloseHandle.call_args_list[1].args == (process_handle,)
    kernel32.GetCurrentProcess.assert_not_called()
