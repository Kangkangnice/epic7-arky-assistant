"""Windows 令牌查询与预检非阻塞提示的回归。

覆盖注入式权限判断、真实平台读数的返回类型，以及预检返回 warning 但 can_start 仍为 True。
通用 PID 测试对象不证明 Android 与 Windows PID 身份一致，也不证明模拟器 ADB 输入受 UIPI
限制；当前模拟器调用的身份来源缺口见 #382。PC 权限限制另由 PC 窗口回归覆盖。
"""

from __future__ import annotations

import os

import numpy as np
import pytest

from auto_game_unified.core import elevation
from auto_game_unified.core.emulator_adb import DisplayDensity
from auto_game_unified.core.elevation import (
    ELEVATION_WARNING,
    privilege_warning_for,
    window_process_id,
)
from auto_game_unified.desktop import preflight as preflight_module
from auto_game_unified.desktop.preflight import PreflightStatus


class Target:
    """只有一个 PID 的假窗口。"""

    def __init__(self, pid: int) -> None:
        self._pid = pid

    def process_id(self) -> int:
        return self._pid


def screen_frame():
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[100:300, 200:500] = 255
    return screen


# --------------------------------------------------------------------------
# 判定逻辑
# --------------------------------------------------------------------------


def test_warns_when_the_emulator_is_elevated_and_we_are_not():
    warning = privilege_warning_for(
        Target(4242),
        self_elevated=lambda: False,
        target_elevated=lambda pid: True,
    )

    assert warning == ELEVATION_WARNING


def test_silent_when_we_are_elevated_too():
    """同级别之间不拦，没什么好提示的。"""
    warning = privilege_warning_for(
        Target(4242),
        self_elevated=lambda: True,
        target_elevated=lambda pid: True,
    )

    assert warning is None


def test_silent_when_the_emulator_is_not_elevated():
    warning = privilege_warning_for(
        Target(4242),
        self_elevated=lambda: False,
        target_elevated=lambda pid: False,
    )

    assert warning is None


def test_silent_when_the_target_state_cannot_be_read():
    """查不到**不许猜** True —— 一次误报就会让以后这句话没人当回事。"""
    warning = privilege_warning_for(
        Target(4242),
        self_elevated=lambda: False,
        target_elevated=lambda pid: None,
    )

    assert warning is None


def test_silent_when_the_window_has_no_process_id():
    class Nameless:
        pass

    assert window_process_id(Nameless()) is None
    assert (
        privilege_warning_for(
            Nameless(),
            self_elevated=lambda: False,
            target_elevated=lambda pid: True,
        )
        is None
    )


def test_a_closed_window_does_not_break_the_check():
    class Closed:
        def process_id(self) -> int:
            raise OSError("窗口已经没了")

    assert window_process_id(Closed()) is None


def test_a_failing_lookup_does_not_break_the_check():
    def boom(_pid):
        raise OSError("查询被拒绝")

    assert (
        privilege_warning_for(Target(4242), self_elevated=lambda: False, target_elevated=boom)
        is None
    )


@pytest.mark.parametrize("pid", [0, -1])
def test_a_nonsense_pid_is_ignored(pid):
    assert (
        privilege_warning_for(
            Target(pid),
            self_elevated=lambda: False,
            target_elevated=lambda value: True,
        )
        is None
    )


def test_real_readers_return_something_sane():
    """真调一次 Win32：本进程的提权状态必须是个 bool，不能是 None 或抛异常。"""
    assert isinstance(elevation.current_process_elevated(), bool)
    assert isinstance(elevation.process_elevated(os.getpid()), (bool, type(None)))


# --------------------------------------------------------------------------
# 预检：提示带得出来，但不该把「通过」变成「阻止」
# --------------------------------------------------------------------------


class WindowWithPid:
    def process_id(self) -> int:
        return 4242

    def display_density(self):
        return DisplayDensity(280)

    def capture_content(self):
        return screen_frame()


def test_preflight_carries_the_warning_without_blocking(monkeypatch):
    monkeypatch.setattr(
        preflight_module, "privilege_warning_for", lambda _window: ELEVATION_WARNING
    )

    report = preflight_module.run_preflight(
        window_factory=WindowWithPid, platform_name="Windows"
    )

    assert report.status is PreflightStatus.PASS
    assert report.can_start is True  # 检测是成功的，只是提醒一句
    assert report.warning == ELEVATION_WARNING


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


