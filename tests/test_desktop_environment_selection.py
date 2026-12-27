"""Manual automatic detection preserves the discovered target and one full preflight."""

import json
from pathlib import Path
import subprocess
from threading import Barrier

import numpy as np
import pytest

from auto_game_unified.core.adb_connection import AdbConnection
from auto_game_unified.core.emulator_adb import (
    DisplayDensity, GAME_PACKAGES, discover_game_device,
)
from auto_game_unified.core.environment_trace import ProbeError
from auto_game_unified.core.pc_window import Epic7PcWindow, WindowCalibration, WindowRect
from auto_game_unified.desktop.environment_selection import (
    discover_environment_targets, verify_environment_target,
)


def _screen():
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[100:300, 200:500] = 255
    return screen


class Pc:
    def __init__(self, calls, error=None, barrier=None):
        self.calls = calls
        self.error = error
        self.barrier = barrier

    def discover_target(self):
        self.calls.append("pc-discover")
        if self.barrier:
            self.barrier.wait(timeout=5)
        if self.error:
            raise self.error

    def prepare_desktop_probe(self, *, manual):
        assert manual
        self.calls.append("pc-prepare")

    def ensure_render_size(self):
        self.calls.append("pc-calibrate")
        rect = WindowRect(0, 0, 1920, 1080)
        return WindowCalibration(rect, rect, False)

    def capture_content(self):
        self.calls.append("pc-capture")
        return _screen()

    def close(self):
        self.calls.append("pc-close")


class Emulator:
    game_package = GAME_PACKAGES[0]

    def __init__(self, calls, *, connection, barrier=None, error=None):
        calls.append("adb-discover")
        self.calls = calls
        self.connection = AdbConnection(str(Path("adb.exe").resolve()), "127.0.0.1:16384", None, self.game_package)
        if barrier:
            barrier.wait(timeout=5)
        if error:
            raise error

    def display_density(self):
        self.calls.append("adb-density")
        return DisplayDensity(280)

    def capture_task_preview(self):
        self.calls.append("adb-capture")
        return _screen()

    def capture_content(self):
        pytest.fail("preflight must use the guarded preview")


def _latest(root, backend):
    return json.loads((root / "runtime_logs" / f"environment-{backend}-latest.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    "pc_error,adb_error,selected",
    [
        (None, "ENV-ADB-001", "pc"),
        ("ENV-PC-001", None, "emulator"),
        (None, None, "pc"),
        (None, None, "emulator"),
        ("ENV-PC-001", "ENV-GAME-001", None),
        ("ENV-GAME-003", None, None),
        (None, "ENV-GAME-003", None),
    ],
)
def test_discovery_and_selected_check(tmp_path, pc_error, adb_error, selected):
    calls = []
    barrier = Barrier(2)

    def err(code):
        return ProbeError(code, code) if code else None

    candidates = discover_environment_targets(
        tmp_path, AdbConnection(),
        pc_window_factory=lambda: Pc(calls, error=err(pc_error), barrier=barrier),
        window_factory=lambda **kw: Emulator(calls, error=err(adb_error), barrier=barrier, **kw),
        platform_name="Windows",
    )
    result = {c.backend: c for c in candidates}
    # Both discoveries must be running concurrently to pass the barrier.
    assert calls.count("pc-discover") == calls.count("adb-discover") == 1
    assert not any(label in calls for label in ("pc-calibrate", "pc-capture", "adb-density", "adb-capture"))
    for backend, code in (("pc", pc_error), ("emulator", adb_error)):
        candidate = result[backend]
        trace = _latest(tmp_path, backend)
        assert candidate.report.detection_id == trace["detection_id"]
        assert not candidate.report.can_start
        assert candidate.available == (code is None)
        assert trace["status"] == ("discovered" if code is None else "blocked")
        assert candidate.report.error_code == code
        if code is None:
            assert not (tmp_path / "runtime_logs" / f"environment-{backend}-failure.json").exists()

    if selected is not None:
        candidate = result[selected]
        report = verify_environment_target(tmp_path, candidate, platform_name="Windows")
        assert report.can_start
        assert report.screen_size == (1920, 1080)
        assert report.detection_id == candidate.report.detection_id
        trace = _latest(tmp_path, selected)
        assert trace["status"] == "passed"
        assert any(e["event"] == "target_discovered" for e in trace["events"])
        assert any(e["event"] == "target_selected_for_preflight" for e in trace["events"])
        stages = [e["stage"] for e in trace["events"] if e["event"] == "stage_started"]
        assert stages.count("system") == 1
        assert stages.count("pc_initialization" if selected == "pc" else "emulator_discovery") == 1
        with pytest.raises(ValueError, match="必须先发现"):
            verify_environment_target(tmp_path, candidate, platform_name="Windows")
        assert calls.count("pc-discover") == calls.count("adb-discover") == 1
        if selected == "pc":
            assert calls.count("pc-calibrate") == calls.count("pc-capture") == 1
            assert "adb-density" not in calls and "adb-capture" not in calls
        else:
            assert calls.count("adb-density") == calls.count("adb-capture") == 1
            assert "pc-calibrate" not in calls and "pc-capture" not in calls
            assert report.adb_connection == candidate.window.connection
    else:
        for candidate in candidates:
            if not candidate.available:
                with pytest.raises(ValueError, match="必须先发现"):
                    verify_environment_target(tmp_path, candidate, platform_name="Windows")


def test_explicit_adb_connection_does_not_auto_select_pc(tmp_path):
    connection = AdbConnection(adb_path=str(Path("adb.exe").resolve()), serial="127.0.0.1:16384")
    calls = []

    def emu(**kw):
        assert kw["connection"] == connection
        return Emulator(calls, **kw)

    choices = discover_environment_targets(
        tmp_path, connection, pc_window_factory=lambda: pytest.fail("explicit ADB must not probe PC"),
        window_factory=emu, platform_name="Windows",
    )
    assert len(choices) == 1 and choices[0].backend == "emulator" and choices[0].available


@pytest.mark.parametrize("distinct_boots", [False, True])
def test_existing_adb_alias_discovery_is_reused(tmp_path, distinct_boots):
    calls = []
    package = GAME_PACKAGES[0]
    aliases = ["127.0.0.1:16384", "127.0.0.1:7555", "emulator-5554"]

    def runner(_adb, args, **_kwargs):
        calls.append(args)
        if args == ["devices"]:
            out = "List of devices attached\n" + "".join(f"{alias}\tdevice\n" for alias in aliases)
            stdout = out.encode()
        elif args[-1] == "/proc/sys/kernel/random/boot_id":
            ending = str(aliases.index(args[1]) + 1) if distinct_boots else "1"
            stdout = f"12345678-1234-1234-1234-123456789ab{ending}\n".encode()
        elif "dumpsys" in args:
            stdout = f"mResumedActivity: ActivityRecord{{123 u0 {package}/.Main t7}}".encode()
        else:
            stdout = b"3286\n"
        return subprocess.CompletedProcess(args, 0, stdout, b"")

    def emu(**kw):
        device = discover_game_device(Path("adb.exe"), runner=runner)
        result = Emulator([], **kw)
        result.connection = AdbConnection(str(Path("adb.exe").resolve()), device.serial, None, device.game_package)
        return result

    candidates = discover_environment_targets(
        tmp_path, AdbConnection(), pc_window_factory=lambda: Pc([], error=ProbeError("not open", "ENV-PC-001")),
        window_factory=emu, platform_name="Windows",
    )
    emulator = candidates[0]
    assert calls.count(["devices"]) == 1
    if distinct_boots:
        assert not emulator.available and emulator.report.error_code == "ENV-GAME-003"
    else:
        assert emulator.available and emulator.window.connection.serial == aliases[0]
        report = verify_environment_target(tmp_path, emulator, platform_name="Windows")
        assert report.can_start and calls.count(["devices"]) == 1


def test_pc_discovery_pins_window_and_process_lifetime(monkeypatch):
    # Real _find_window rules and target pin; fake kernel windows/identity only.
    window = object.__new__(Epic7PcWindow)
    monkeypatch.setattr(window, "_all_windows", lambda: [(123, "第七史诗", "epicseven.exe")])
    monkeypatch.setattr(window, "_content_owner", lambda _: (42, 7, 123.0))
    window.discover_target()
    assert window._find_window() == 123
    monkeypatch.setattr(window, "_content_owner", lambda _: (42, 7, 124.0))
    with pytest.raises(ProbeError, match="已变化") as error:
        window._find_window()
    assert error.value.code == "ENV-GAME-002"
