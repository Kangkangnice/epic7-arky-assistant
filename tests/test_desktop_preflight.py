from pathlib import Path
import os
from types import SimpleNamespace

import numpy as np
import pytest

from auto_game_unified.tools import legacy_frame_archive
from auto_game_unified.core import frame_geometry
from auto_game_unified.core.adb_connection import AdbConnection
from auto_game_unified.core.emulator_adb import REQUIRED_DISPLAY_DENSITY, DisplayDensity
from auto_game_unified.core.environment_trace import ProbeError
from auto_game_unified.core.pc_window import (
    Epic7PcWindow,
    WindowCalibration,
    WindowRect,
)
from auto_game_unified.desktop import preflight as preflight_module
from auto_game_unified.desktop.preflight import (
    PreflightStatus,
    run_preflight,
    template_root_for_backend,
    validate_route_templates,
)
from auto_game_unified.games.epic7.template_paths import is_pc


class FakeWindow:
    def display_density(self):
        return DisplayDensity(REQUIRED_DISPLAY_DENSITY)

    def capture_content(self):
        screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
        screen[100:300, 200:500] = 255
        return screen


class FakePcWindow:
    def __init__(self, *, calibration=None, screen=None, ensure_error=None):
        self._calibration = calibration or WindowCalibration(
            WindowRect(0, 0, 1920, 1080), WindowRect(0, 0, 1920, 1080), False
        )
        self._screen = screen
        self._ensure_error = ensure_error

    def ensure_render_size(self):
        if self._ensure_error is not None:
            raise RuntimeError(self._ensure_error)
        return self._calibration

    def capture_content(self):
        if self._screen is not None:
            return self._screen
        screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
        screen[100:300, 200:500] = 255
        return screen


def test_preflight_passes_for_valid_capture_without_route_templates():
    report = run_preflight(
        window_factory=FakeWindow,
        platform_name="Windows",
    )

    assert report.status is PreflightStatus.PASS
    assert report.can_start is True
    assert report.screen_size == (1982, 1132)


@pytest.mark.parametrize("density", [
    DisplayDensity(320),
    DisplayDensity(REQUIRED_DISPLAY_DENSITY, 320),
    DisplayDensity(240),
])
def test_preflight_blocks_when_emulator_dpi_is_not_required(density):
    class WrongDensityWindow(FakeWindow):
        def display_density(self):
            return density

    report = run_preflight(window_factory=WrongDensityWindow, platform_name="Windows")

    assert report.status is PreflightStatus.BLOCK
    assert report.can_start is False
    assert report.error_code == "ENV-DPI-002"
    assert str(density.effective) in report.message
    assert str(REQUIRED_DISPLAY_DENSITY) in report.message


def test_preflight_blocks_when_dpi_cannot_be_read():
    class BrokenDensityWindow(FakeWindow):
        def display_density(self):
            raise ProbeError("读取模拟器 DPI 失败：指令失败", "ENV-DPI-001")

    report = run_preflight(window_factory=BrokenDensityWindow, platform_name="Windows")

    assert report.status is PreflightStatus.BLOCK
    assert report.error_code == "ENV-DPI-001"
    assert "读取模拟器 DPI 失败" in report.message


def test_emulator_preflight_records_density_evidence():
    from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment

    trace = EnvironmentTrace("emulator", "test")
    with collect_environment(trace):
        report = run_preflight(window_factory=FakeWindow, platform_name="Windows")

    assert report.can_start
    event = next(e for e in trace.events if e["event"] == "display_density")
    assert event["physical"] == REQUIRED_DISPLAY_DENSITY
    assert event["override"] is None
    assert event["effective"] == REQUIRED_DISPLAY_DENSITY
    assert event["expected"] == REQUIRED_DISPLAY_DENSITY


def test_dpi_hint_names_required_density():
    hint = preflight_module.preflight_failure_hint(
        "模拟器 DPI 不符合要求", error_code="ENV-DPI-002"
    )
    assert "DPI" in hint and str(REQUIRED_DISPLAY_DENSITY) in hint


def test_preflight_blocks_when_window_capture_fails():
    def broken_window():
        raise RuntimeError("应恰好找到一个支持的雷电模拟器窗口，实际找到 0 个")

    report = run_preflight(
        window_factory=broken_window,
        platform_name="Windows",
    )

    assert report.status is PreflightStatus.BLOCK
    assert report.can_start is False
    assert "雷电" in report.message


def test_preflight_blocks_non_windows_without_touching_window():
    report = run_preflight(
        window_factory=lambda: (_ for _ in ()).throw(
            AssertionError("must not run")
        ),
        platform_name="Linux",
    )

    assert report.status is PreflightStatus.BLOCK
    assert report.message == "当前仅支持 64 位 Windows"


def test_fullscreen_hint_only_recommends_windowed_mode():
    hint = preflight_module.preflight_failure_hint(
        "PC 游戏处于全屏模式或窗口来源无法确认",
        error_code="ENV-PC-004",
    )
    assert "窗口模式" in hint and "Alt+Enter" not in hint
    assert "窗口边框" not in hint


def test_pc_preflight_passes_for_calibrated_client_and_compatible_canvas():
    report = run_preflight(
        window_backend="pc",
        pc_window_factory=FakePcWindow,
        platform_name="Windows",
    )

    assert report.status is PreflightStatus.PASS
    assert report.can_start is True
    assert report.screen_size == (1982, 1132)
    assert "PC 客户端检查通过" in report.message


def test_pc_preflight_blocks_when_game_runs_elevated_but_assistant_does_not():
    def elevated_mismatch():
        return FakePcWindow(
            ensure_error=(
                "PC 客户端以管理员权限运行，而当前自动化未提升权限；"
                "Windows 会拦截键鼠输入。请以相同权限级别重新启动两者。"
            )
        )

    report = run_preflight(
        window_backend="pc",
        pc_window_factory=elevated_mismatch,
        platform_name="Windows",
    )

    assert report.status is PreflightStatus.BLOCK
    assert report.can_start is False
    assert "管理员" in report.message


@pytest.mark.parametrize("content_capture", [False, True])
@pytest.mark.parametrize(("client_elevated", "assistant_elevated", "allowed"), [
    (False, False, True),
    (False, True, True),
    (True, False, False),
    (True, True, True),
])
def test_pc_preflight_uses_the_real_permission_gate(
    monkeypatch, client_elevated, assistant_elevated, allowed, content_capture,
):
    from auto_game_unified.core import pc_window

    target_pid = os.getpid() + 1

    def get_window_pid(_hwnd, pid):
        pid._obj.value = target_pid
        return 1

    window = Epic7PcWindow.__new__(Epic7PcWindow)
    window._input_mode = pc_window.PC_INPUT_BACKGROUND
    window._user32 = SimpleNamespace(
        GetWindowThreadProcessId=get_window_pid,
        GetForegroundWindow=lambda: 2,
        IsIconic=lambda _hwnd: False,
        IsZoomed=lambda _hwnd: False,
        GetWindowLongW=lambda _hwnd, _index: 0x00C00000,
    )
    monkeypatch.setattr(window, "_find_window", lambda: 1)
    monkeypatch.setattr(window, "_rect", lambda _hwnd: WindowRect(0, 0, 1920, 1080))
    monkeypatch.setattr(window, "capture_content", FakePcWindow().capture_content)
    monkeypatch.setattr(
        pc_window, "_is_process_elevated",
        lambda pid: client_elevated if pid == target_pid else assistant_elevated,
    )

    report = run_preflight(
        window_backend="pc", pc_window_factory=lambda: window, platform_name="Windows",
        content_capture=content_capture,
    )
    assert report.can_start is allowed
    if not allowed:
        assert "客户端以管理员权限运行" in report.message


@pytest.mark.parametrize("fail", [False, True])
def test_foreground_preflight_selects_mode_and_closes_window(fail):
    from unittest.mock import Mock

    window = FakePcWindow(ensure_error="校准失败" if fail else None)
    window.set_input_mode = Mock()
    window.close = Mock()
    result = run_preflight(
        window_backend="pc", pc_input_mode="foreground", pc_window_factory=lambda: window,
        platform_name="Windows",
    )
    assert result.can_start is not fail
    window.set_input_mode.assert_called_once_with("foreground")
    window.close.assert_called_once_with()


def test_pc_preflight_blocks_black_frames():
    def black_frame():
        return FakePcWindow(screen=np.zeros((1080, 1920, 3), dtype=np.uint8))

    report = run_preflight(
        window_backend="pc",
        pc_window_factory=black_frame,
        platform_name="Windows",
    )

    assert report.status is PreflightStatus.BLOCK
    assert "黑屏或纯色画面" in report.message


def test_pc_preflight_blocks_unexpected_canvas_size():
    def wrong_canvas():
        return FakePcWindow(screen=np.full((720, 1280, 3), 200, dtype=np.uint8))

    report = run_preflight(
        window_backend="pc",
        pc_window_factory=wrong_canvas,
        platform_name="Windows",
    )

    assert report.status is PreflightStatus.BLOCK
    assert "1920x1080" in report.message


def test_pc_preflight_blocks_when_game_window_is_missing():
    def missing_window():
        return FakePcWindow(
            ensure_error="应恰好找到一个 Epic Seven PC 窗口，实际找到 0 个"
        )

    report = run_preflight(
        window_backend="pc",
        pc_window_factory=missing_window,
        platform_name="Windows",
    )

    assert report.status is PreflightStatus.BLOCK
    assert report.can_start is False
    assert "0 个" in report.message


def _native_screen():
    screen = np.zeros((1080, 1920, 3), dtype=np.uint8)
    screen[100:300, 200:500] = [255, 100, 37]
    return screen


class CaptureProbe(FakePcWindow):
    def __init__(self, screen, *, capture_error=None):
        super().__init__()
        self.raw = screen
        self.capture_error = capture_error
        self.calls = []

    def display_density(self):
        return DisplayDensity(REQUIRED_DISPLAY_DENSITY)

    def capture(self):
        pytest.fail("Preflight must not request the padded frame")

    def capture_content(self):
        self.calls.append("content")
        if self.capture_error is not None:
            raise self.capture_error
        return self.raw


def _run_capture_probe(window, backend, **options):
    return run_preflight(
        window_backend=backend, platform_name="Windows",
        window_factory=lambda: window, pc_window_factory=lambda: window, **options,
    )


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("content_capture", [False, True])
def test_preflight_always_captures_native_and_preserves_report_size(backend, content_capture):
    window = CaptureProbe(_native_screen())
    report = _run_capture_probe(window, backend, content_capture=content_capture)
    assert report.can_start
    assert report.screen_size == ((1920, 1080) if content_capture else (1982, 1132))
    assert window.calls == ["content"]


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize(("shape", "dtype"), [
    ((1132, 1982, 3), np.uint8),  # No fallback to the legacy padded frame.
    ((1080, 1920), np.uint8),
    ((1080, 1920, 4), np.uint8),
    ((1080, 1920, 3), np.float32),
])
def test_content_preflight_rejects_non_native_rgb(backend, shape, dtype):
    window = CaptureProbe(np.zeros(shape, dtype=dtype))
    report = _run_capture_probe(window, backend, content_capture=True)
    assert not report.can_start
    assert report.error_code == "ENV-CAP-003"
    assert window.calls == ["content"]


@pytest.mark.parametrize("backend", ["pc", "emulator"])
@pytest.mark.parametrize("rgb", [(0, 0, 0), (180, 180, 180), (240, 80, 10)])
def test_content_preflight_requires_spatial_detail(backend, rgb):
    content = np.empty((1080, 1920, 3), dtype=np.uint8)
    content[:] = rgb
    window = CaptureProbe(content)
    native = _run_capture_probe(window, backend, content_capture=True)
    legacy = _run_capture_probe(window, backend)
    assert not native.can_start
    assert native.error_code == "ENV-CAP-002"
    assert legacy.can_start is bool(any(rgb))  # The black border keeps old behavior.
    assert window.calls == ["content", "content"]


@pytest.mark.parametrize("backend", ["pc", "emulator"])
def test_content_capture_failure_never_retries_with_legacy(backend):
    window = CaptureProbe(None, capture_error=PermissionError("截图访问被拒绝"))
    report = _run_capture_probe(window, backend, content_capture=True)
    assert report.error_code == "ENV-CAP-001"
    assert "截图访问被拒绝" in report.message
    assert window.calls == ["content"]


def test_content_preflight_rejects_unrecognized_backend_before_capture():
    def unexpected_factory():
        pytest.fail("未知设备不能调用任何后端")

    report = run_preflight(
        window_backend="unknown", window_factory=unexpected_factory,
        pc_window_factory=unexpected_factory, platform_name="Windows", content_capture=True,
    )
    assert not report.can_start
    assert report.error_code == "ENV-CAP-004"


def test_route_template_validation_uses_selected_mode(tmp_path):
    validate = getattr(preflight_module, "validate_route_templates", None)
    assert callable(validate)
    calls = []

    validate(
        "arena",
        tmp_path,
        template_probe=lambda mode, root: calls.append((mode, root)),
    )

    assert calls == [("arena", tmp_path)]


TEMPLATE_ROOT = Path(__file__).resolve().parents[1] / "games" / "epic7" / "templates"


def test_pc_preflight_preserves_backend_and_loads_shared_achievement():
    root = template_root_for_backend(TEMPLATE_ROOT, "pc")
    assert is_pc(root) is True
    assert root.shared_only
    assert root / "achievement" / "claim_all.png" == TEMPLATE_ROOT / "achievement" / "claim_all.png"
    validate_route_templates("achievement", root)


def test_emulator_preflight_template_root_loads_achievement_too():
    """模拟器使用共享成就素材，通过路线模板复检。"""
    root = template_root_for_backend(TEMPLATE_ROOT, "emulator")
    assert is_pc(root) is False
    validate_route_templates("achievement", root)  # 不抛 = 共享层 5 张图都在


def test_emulator_preflight_template_root_stays_plain_path():
    assert template_root_for_backend(TEMPLATE_ROOT, "emulator") == TEMPLATE_ROOT


def test_emulator_start_validation_only_checks_routes_that_will_run(tmp_path):
    """模板复检与 controller.start() 使用同一份可执行计划。"""
    from auto_game_unified.desktop.controller import DesktopController
    from auto_game_unified.desktop.preflight import validate_start_plan
    from auto_game_unified.desktop.worker import WorkerController

    controller = DesktopController(worker=WorkerController(repo_parent=tmp_path))
    # 直接设置含暂缓补星任务的计划，验证复检只检查可执行路线。
    controller.selection = ["story_star", "arena"]

    runnable, skipped = validate_start_plan(controller, TEMPLATE_ROOT)

    assert [mode for mode, _ in runnable] == ["arena"]
    assert skipped == ()


def test_unfiltered_story_star_template_check_would_block_emulator():
    """直接验证补星路线的模拟器模板会因缺失素材而失败。"""
    with pytest.raises(FileNotFoundError):
        validate_route_templates("story_star", TEMPLATE_ROOT)


def test_preflight_error_code_comes_from_source():
    from auto_game_unified.core.environment_trace import ProbeError

    def missing():
        raise ProbeError("arbitrary message", "ENV-ADB-001")

    report = run_preflight(window_factory=missing, platform_name="Windows")
    assert not report.can_start
    assert report.error_code == "ENV-ADB-001"


def test_selected_device_hint_names_the_explicit_address():
    hint = preflight_module.preflight_failure_hint("未确认指定设备连接，请核对高级连接设置。", error_code="ENV-ADB-003")
    assert "指定设备未连接" in hint and "设备地址" in hint


def test_pc_calibration_evidence_identifies_post_restore_reference():
    from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment

    trace = EnvironmentTrace("pc", "test")
    with collect_environment(trace):
        report = run_preflight(window_backend="pc", pc_window_factory=FakePcWindow, platform_name="Windows")
    assert report.can_start
    calibration = next(event for event in trace.events if event["event"] == "stage_passed" and event["stage"] == "pc_calibration")
    assert calibration["before"] == [1920, 1080]
    assert calibration["before_reference"] == "after_window_restore_before_resize"


@pytest.mark.parametrize("backend,code,expected", [
    ("emulator", "ENV-ADB-001", "pc"),
    ("emulator", "ENV-GAME-001", "pc"),
    ("pc", "ENV-PC-001", "emulator"),
    ("emulator", "ENV-CAP-003", "emulator"),
    ("emulator", "ENV-DPI-002", "emulator"),
    ("emulator", "ENV-ADB-005", "emulator"),
])
def test_auto_detection_only_switches_when_target_missing(backend, code, expected):
    def probe(target):
        if target == backend:
            return preflight_module.PreflightReport(PreflightStatus.BLOCK, "missing", error_code=code)
        return preflight_module.PreflightReport(PreflightStatus.PASS, "ok")

    detect = preflight_module.detect_environment
    assert detect(backend, AdbConnection(), probe)[0] == expected
    assert detect("emulator", AdbConnection.guided("mumu"), probe)[0] == "emulator"


@pytest.mark.parametrize(("brand", "step"), [
    ("bluestacks", "Android Debug Bridge"), ("ldplayer", "开启本地连接"),
    ("androws", "应用宝"), ("mumu", "设置中心"), ("", "模拟器连接助手"),
])
def test_adb_help_identifies_brand_without_assuming_switch_is_off(brand, step):
    hint = preflight_module.preflight_failure_hint("", error_code="ENV-ADB-003", brand=brand)
    assert step in hint
    assert "需开启" not in hint


def test_adb_help_distinguishes_authorization_from_connection():
    hint = preflight_module.preflight_failure_hint("", error_code="ENV-ADB-005")
    assert "允许 USB 调试" in hint and "信任" in hint


def test_initialization_failure_has_stage_code_and_private_source(tmp_path):
    import json
    from auto_game_unified.desktop.diagnostics import recorded_preflight

    def broken():
        raise RuntimeError("初始化失败")

    report = recorded_preflight(tmp_path, "emulator", "manual", lambda: run_preflight(
        window_factory=broken, platform_name="Windows",
    ))
    assert report.error_code == "ENV-ADB-INIT"
    data = json.loads((tmp_path / "runtime_logs/environment-emulator-failure.json").read_text(encoding="utf-8"))
    event = next(e for e in data["events"] if e["event"] == "stage_failed")
    assert event["exception_type"] == "RuntimeError"
    assert event["source"].startswith("test_desktop_preflight.py:") and "broken" in event["source"]
    assert str(tmp_path) not in event["source"]


def test_double_failure_retains_both_platforms_and_detection_ids():
    def probe(target):
        return preflight_module.PreflightReport(
            PreflightStatus.BLOCK, "未连接" if target == "emulator" else "窗口异常",
            error_code="ENV-ADB-003" if target == "emulator" else "ENV-PC-002",
            detection_id=target + "-check",
        )

    target, report = preflight_module.detect_environment("emulator", AdbConnection(), probe)
    assert target == "emulator" and report.detection_id == "emulator-check"
    assert "ENV-PC-002" in report.message and "pc-check" in report.message and "窗口异常" in report.message


@pytest.mark.parametrize("backend", ("pc", "emulator"))
def test_default_preflight_uses_unpadded_frames_but_keeps_legacy_contrast(monkeypatch, backend):
    raw = np.ones((1080, 1920, 3), dtype=np.uint8)
    raw[:540, :, 0] = 0
    raw[540:, :, 0] = 2
    assert float(raw[:, :, 0].std()) == 1.0
    assert float(legacy_frame_archive.embed_render_frame(raw).std()) < 1.0

    def forbid_padding(_render):
        pytest.fail("Default preflight must not construct the compatibility frame")

    monkeypatch.setattr(legacy_frame_archive, "embed_render_frame", forbid_padding)
    window = CaptureProbe(raw)
    blocked = _run_capture_probe(window, backend)
    assert not blocked.can_start and blocked.error_code == "ENV-CAP-002"
    assert _run_capture_probe(window, backend, content_capture=True).can_start
    assert window.calls == ["content", "content"]


@pytest.mark.parametrize("level", [0, 1, 3, 4, 5, 255])
def test_unallocated_legacy_contrast_matches_materialized_frame(level):
    raw = np.full((1080, 1920, 3), level, dtype=np.uint8)
    # Finite spatial and channel variation, including samples on both sides of the old gate.
    raw[::4, ::4, 0] = max(level - 1, 0)
    raw[1::4, 1::4, 2] = min(level + 1, 255)
    original = bool(legacy_frame_archive.embed_render_frame(raw).std() >= 1.0)
    assert preflight_module._has_legacy_contrast(raw) is original


@pytest.mark.parametrize("backend", ("pc", "emulator"))
def test_preflight_diagnostic_measures_native_size_without_changing_logical_report(backend):
    from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment

    trace = EnvironmentTrace(backend, "test")
    with collect_environment(trace):
        report = _run_capture_probe(CaptureProbe(_native_screen()), backend)
    assert report.can_start and report.screen_size == frame_geometry.REFERENCE_SIZE
    frame = next(event for event in trace.events if event["event"] == "frame_dimensions")
    assert (frame["width"], frame["height"]) == frame_geometry.RENDER_SIZE
    assert frame["coordinate_space"] == "content"

@pytest.mark.parametrize("adjustment", [-1, 0, 1])
def test_unallocated_legacy_contrast_preserves_exact_threshold(adjustment):
    raw = np.zeros((1080, 1920, 3), dtype=np.uint8)
    width, height = frame_geometry.REFERENCE_SIZE
    # Half zeros and half twos has exact std 1. Changing either way is below 1.
    raw.reshape(-1)[:width * height * 3 // 2 + adjustment] = 2
    padded = legacy_frame_archive.embed_render_frame(raw)
    assert bool(padded.std() >= 1.0) is (adjustment == 0)
    assert preflight_module._has_legacy_contrast(raw) is (adjustment == 0)

@pytest.fixture
def pc_layout_frames():
    import cv2
    from auto_game_unified.core.image_io import imread
    path = Path(__file__).parent / "fixtures/epic7_blacksmith/pc_home_full_20261213.png"
    image = imread(path)
    assert image is not None
    normal = cv2.cvtColor(image[52:, :1920], cv2.COLOR_BGR2RGB)

    def shifted(width=1904, height=1041):
        frame = np.zeros_like(normal)
        frame[-height:, :width] = cv2.resize(normal, (width, height))
        return frame
    return normal, shifted


@pytest.mark.parametrize("size", [(1904, 1041), (1902, 1033), (1892, 1010)])
def test_displaced_hud_needs_measured_position_not_one_fixed_border(pc_layout_frames, size):
    from auto_game_unified.games.epic7.pc_canvas_evidence import observe_layout
    normal, shifted = pc_layout_frames
    assert observe_layout(normal) is None
    found = observe_layout(shifted(*size))
    assert found.extent == size and not found.native and "story_back" in found.shifted


@pytest.mark.parametrize("mode", ["normal", "black", "cinematic", "no_anchor", "duplicate"])
def test_darkness_and_duplicate_controls_are_not_displaced_hud(pc_layout_frames, mode):
    from auto_game_unified.games.epic7.pc_canvas_evidence import observe_layout
    normal, shifted = pc_layout_frames
    frame = shifted()
    if mode == "normal":
        frame = normal
    elif mode == "black":
        frame[:] = 0
    elif mode == "cinematic":
        frame = normal.copy()
        frame[:47] = frame[-47:] = 0
    elif mode == "no_anchor":
        frame[40:165, 3:130] = 45
    else:
        frame[40:155, 450:570] = frame[40:155, 3:123]
    result = observe_layout(frame)
    assert result is None or not result.shifted


@pytest.mark.parametrize("case,count,allowed,warning", [
    ("transient", 2, True, False), ("unknown", 1, True, True), ("anchor_lost", 2, True, True),
    ("already_ready", 2, False, False), ("fresh_recovered", 4, True, False),
    ("still_wrong", 5, False, False), ("new_scene", 5, False, False),
    ("rebound", 5, False, False), ("redraw", 5, True, False),
])
def test_layout_verdict_precedes_window_approval(pc_layout_frames, case, count, allowed, warning):
    from unittest.mock import Mock
    normal, shifted = pc_layout_frames
    before = shifted()
    other = np.full_like(normal, 50)
    other[::12] = 120
    without_hud = before.copy()
    without_hud[40:165, 3:130] = 45
    frames = {
        "transient": [before, normal], "unknown": [without_hud], "anchor_lost": [before, without_hud],
        "already_ready": [before, before], "fresh_recovered": [before, before, normal, normal],
        "still_wrong": [before]*5, "new_scene": [before, before, other, other, other],
        "rebound": [before, before, normal, before, normal],
        "redraw": [before, before, other, normal, normal],
    }
    window = Mock()
    rect = WindowRect(0, 0, 1920, 1080)
    window.ensure_render_size.return_value = WindowCalibration(rect, rect, False)
    window.capture_content.side_effect = frames[case]
    window.retry_new_layout.return_value = case != "already_ready"
    result = run_preflight(window_backend="pc", pc_window_factory=lambda: window,
                           platform_name="Windows", pc_manual_check=case != "already_ready")
    assert result.can_start is allowed and bool(result.warning) is warning
    assert window.capture_content.call_count == count
    assert window.retry_new_layout.call_count == int(case not in {"transient", "unknown", "anchor_lost"})
    window.finish_window_probe.assert_called_once_with(passed=allowed)
    if not allowed:
        assert result.error_code == "ENV-PC-005"

@pytest.mark.parametrize("subject", ["本帧", "连续两帧"])
def test_canvas_warning_shown_as_observation_not_a_capture_failure(subject):
    warning = f"{subject}的非黑边界为 1902×1033，未取得公共控件错位证据。"
    assert preflight_module.preflight_failure_hint(warning) == warning


def test_nonfinite_match_does_not_authorize_displaced_hud(pc_layout_frames, monkeypatch):
    import cv2
    from auto_game_unified.games.epic7 import pc_canvas_evidence as evidence
    _, shifted = pc_layout_frames

    def invalid(source, template, method):
        return np.full((source.shape[0]-template.shape[0]+1, source.shape[1]-template.shape[1]+1),
                       np.nan, np.float32)
    monkeypatch.setattr(cv2, "matchTemplate", invalid)
    result = evidence.observe_layout(shifted())
    assert result is not None and not result.shifted and not result.native

def test_visible_native_hud_overrides_a_shifted_candidate(pc_layout_frames):
    from auto_game_unified.core.matcher import load_template
    from auto_game_unified.games.epic7 import pc_canvas_evidence as evidence
    _, shifted = pc_layout_frames
    screen = shifted(1904, 1064)
    menu = load_template(str(evidence._NAV / "lobby_quick_menu_button.png"))
    h, w = menu.shape[:2]
    screen[34:34+h, 1836:1836+w] = menu
    result = evidence.observe_layout(screen)
    assert result is not None and result.native and "story_back" in result.shifted


@pytest.mark.parametrize("physical,override,ok,advice", [
    (280, None, True, ()),
    (280, 320, False, ("显示大小",)),
    (320, None, False, ("基础 DPI 调整为 280",)),
    (320, 280, True, ()),
    (240, 320, False, ("基础 DPI 调整为 280", "显示大小")),
])
def test_density_preflight_evidence_and_visible_guidance(physical, override, ok, advice):
    from auto_game_unified.core.emulator_adb import parse_wm_density
    from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment

    output = f"Physical density: {physical}\r\n"
    if override is not None:
        output += f"Override density: {override}\r\n"
    calls = []

    class Window(FakeWindow):
        def display_density(self):
            return parse_wm_density(output)

        def capture_content(self):
            calls.append("capture")
            return super().capture_content()

    trace = EnvironmentTrace("emulator", "test")
    with collect_environment(trace):
        report = run_preflight(window_factory=Window, platform_name="Windows")
    event = next(e for e in trace.events if e["event"] == "display_density")
    assert (event["physical"], event["override"], event["effective"], event["expected"]) == (
        physical, override, override or physical, 280)
    assert report.can_start is ok
    assert calls == (["capture"] if ok else [])
    if not ok:
        assert report.error_code == "ENV-DPI-002"
        for recheck in (True, False):
            hint = preflight_module.preflight_failure_hint(
                report.message, recheck=recheck, error_code=report.error_code)
            for part in (f"基础 DPI {physical}", f"覆盖 DPI {override or '未报告'}",
                         f"实际生效 {override or physical}", "所选", *advice):
                assert part in hint
            if physical == 280:
                assert "基础 DPI 调整为" not in hint
            if override is None:
                assert "显示大小" not in hint


@pytest.mark.parametrize("response,exitcode", [
    (b"Physical density: 280\nOverride density: private-value\n", 0),
    (b"Physical density: 280\nOverride density: 320\nOverride density: 280", 0),
    (b"Physical density: 320\nPhysical density: 280", 0),
    (b"Override density: 280", 0), (b"", 0),
    (b"Physical density: 280\nprivate-value", 0),
    (b"Physical density: 280\nOverride density: 0", 0),
    (b"Physical density: 280", 1),
    (b"adb.exe: private-value", 1),
])
def test_unconfirmed_density_never_uses_partial_or_private_output(response, exitcode):
    import subprocess
    from auto_game_unified.core.emulator_adb import AdbDeviceSpec, AdbEmulatorClient
    from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment

    commands = []

    def runner(_adb, args):
        commands.append(args)
        return subprocess.CompletedProcess(args, exitcode, stdout=response, stderr=b"")

    device = AdbDeviceSpec("emulator-5566", 10, "com.stove.epic7.google")
    client = AdbEmulatorClient(Path("adb"), device, runner=runner)
    trace = EnvironmentTrace("emulator", "test")
    with collect_environment(trace):
        report = run_preflight(window_factory=lambda: client, platform_name="Windows")
    assert report.error_code == "ENV-DPI-001"
    assert not report.can_start
    assert commands == [["-s", "emulator-5566", "shell", "wm density"]]
    assert "private-value" not in (report.message + str(trace.events))
    assert not any(e["event"] == "display_density" for e in trace.events)
    assert not any(e["stage"] == "capture" for e in trace.events)
    failure = next(e for e in trace.events if e["event"] == "display_density_query_failed")
    assert failure["reason"] == ("query_failed" if exitcode else "unrecognized_output")
    assert "emulator-5566" not in str(failure)


def test_manual_density_recheck_reads_only_selected_instance_and_never_changes_settings(monkeypatch):
    import subprocess
    from auto_game_unified.core.emulator_adb import AdbDeviceSpec, AdbEmulatorClient
    from auto_game_unified.core.environment_trace import EnvironmentTrace, collect_environment

    readings = {
        "emulator-5554": b"Physical density: 280\n",
        "emulator-5566": b" Physical density: 280 \r\n\tOverride density: 320  \r\n",
    }
    commands = []

    def adb(args, **kwargs):
        commands.append(args)
        assert args[:2] == ["adb", "-s"] and args[3:] == ["shell", "wm density"]
        return subprocess.CompletedProcess(args, 0, stdout=readings[args[2]], stderr=b"")

    monkeypatch.setattr(subprocess, "run", adb)
    device = AdbDeviceSpec("emulator-5566", 10, "com.stove.epic7.google")

    class Window(FakeWindow):
        def display_density(self):
            return AdbEmulatorClient(Path("adb"), device).display_density()

    for expected_code in ("ENV-DPI-002", None):
        trace = EnvironmentTrace("emulator", "manual")
        with collect_environment(trace):
            report = run_preflight(window_factory=Window, platform_name="Windows")
        assert report.error_code == expected_code
        assert report.can_start == (expected_code is None)
        adb_event = next(e for e in trace.events if e["event"] == "adb_command_result")
        assert (adb_event["command"], adb_event["returncode"]) == ("shell wm density", 0)
        # Simulate the owner clearing Android display-size override outside the assistant.
        readings["emulator-5566"] = b"\r\n  Physical density: 280\t\r\n"
    assert commands == [["adb", "-s", "emulator-5566", "shell", "wm density"]] * 2
