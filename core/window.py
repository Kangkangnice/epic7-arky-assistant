"""模拟器窗口：通过标准 ADB 发现、抓图和输入，不按模拟器品牌分叉。

实际使用要求 ADB 可发现、唯一运行中的游戏实例及符合路线的画面与输入口径；
兼容和放行范围以 docs/STATUS.md 与用户手册为准。
对上层提供 capture / click_content / swipe_content / wake_content / back / activate / process_id /
ensure_input_channel / set_event_sink 等接口。横屏任务截图与输入共用 1920x1080
游戏内容坐标。竖屏由 PortraitChannel 处理。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
import subprocess
from time import perf_counter
from typing import Callable, TypeVar

import cv2
import numpy as np

from auto_game_unified.core import frame_geometry, maa_discovery
from auto_game_unified.core.adb_detection_transport import DetectionRunner
from auto_game_unified.core.maa_discovery import active_adb_executable
from auto_game_unified.core.adb_connection import AdbConnection, environment_connection
from auto_game_unified.core.content_target import (
    BoundContentFrame, ContentFrameSlot, ContentObservationPair, observe_content_pair,
)
from auto_game_unified.core.environment_trace import note
from auto_game_unified.core.runtime import ManualStop, SceneEvidenceUnconfirmed
from auto_game_unified.core.emulator_adb import (
    _adb_version, _run,
    AdbContentTarget, AdbDeviceSpec,
    AdbEmulatorClient,
    DisplayDensity,
    EmulatorNotFound,
    find_adb,
    discover_game_device, reuse_confirmed_game_device,
)


_ShopResult = TypeVar("_ShopResult")


@dataclass(frozen=True)
class WindowRect:
    left: int
    top: int
    width: int
    height: int


class WindowViewport:
    """桌面像素与游戏局部坐标的换算。"""

    def __init__(self, rect_provider: Callable[[], WindowRect]) -> None:
        self._rect_provider = rect_provider

    def rect(self) -> WindowRect:
        return self._rect_provider()

    def crop(self, desktop: np.ndarray) -> np.ndarray:
        rect = self.rect()
        return desktop[rect.top : rect.top + rect.height, rect.left : rect.left + rect.width].copy()

    def to_desktop(self, point: tuple[int, int]) -> tuple[int, int]:
        rect = self.rect()
        return rect.left + point[0], rect.top + point[1]

    def scale_for(self, reference_size: tuple[int, int]) -> tuple[float, float]:
        rect = self.rect()
        scale = rect.width / reference_size[0], rect.height / reference_size[1]
        if abs(scale[0] - scale[1]) > 0.02:
            raise RuntimeError(
                f"游戏窗口宽高比发生变化：{rect.width}x{rect.height}；"
                f"模板基准为 {reference_size[0]}x{reference_size[1]}"
            )
        return round(scale[0], 6), round(scale[1], 6)


class Epic7Window:
    """使用 ADB 的模拟器窗口对象。

    发现层可使用模拟器安装线索；设备确认、抓图、点击统一走标准 ADB。
    """

    _RENDER_SIZE = frame_geometry.RENDER_SIZE

    def __init__(
        self,
        title: str = "第七史诗",
        *,
        adb_path: Path | None = None,
        device: AdbDeviceSpec | None = None,
        client: AdbEmulatorClient | None = None,
        connection: AdbConnection | None = None,
    ) -> None:
        # title 为兼容参数，不参与判断。
        self._bound_content = ContentFrameSlot[AdbContentTarget]()
        self.title = title
        self.viewport = WindowViewport(self._rect)
        config = connection if connection is not None else environment_connection()
        self._detection_runner: DetectionRunner | None = None
        if client is not None:
            self._client = client
        else:
            note("adb_connection_config", explicit_path=bool(config.adb_path),
                 explicit_device=bool(config.serial), server_port=config.server_port,
                 guided_brand=config.discovery_brand or None, selected_installation=bool(config.install_directory))
            candidates: maa_discovery.Candidates | None = None
            if adb_path is None and device is None and config == AdbConnection():
                candidates = maa_discovery.auto_candidates()
            # Avoid a client that silently kills an incompatible shared ADB
            # server. Bound worker connections continue using their pinned tool.
            protocol = None
            if device is None:
                protocol = (maa_discovery.active_server_protocol(config.server_port)
                            if config.server_port is not None else maa_discovery.active_server_protocol())
            for candidate in list(dict.fromkeys(d.adb_path for d in candidates or ()))[:8]:
                version = _adb_version(candidate)
                if version and (protocol is None or int(version.rsplit(".", 1)[1]) == protocol):
                    adb_path = candidate
                    source = "vendor_compat" if any(d.adb_path == candidate and d.name.startswith("compat:")
                                                    for d in candidates or ()) else "maafw"
                    note("adb_selected", source=source, executable=candidate.name, version=version)
                    break
                if version:
                    note("adb_candidate_rejected", executable=candidate.name, reason="server_protocol_mismatch")
            if adb_path is not None:
                adb = adb_path
            elif config.adb_path:
                adb = Path(config.adb_path)
            elif config.discovery_brand or config.install_directory:
                adb = find_adb(brand=config.discovery_brand, directory=config.install_directory, protocol=protocol)
            elif protocol is not None:
                owner = active_adb_executable(config.server_port or 5037)
                if owner is None:
                    raise EmulatorNotFound("无法确认活动 ADB 服务的程序路径，请提交环境检测诊断包。", "ENV-ADB-002")
                version = _adb_version(owner)
                if version is None or int(version.rsplit(".", 1)[1]) != protocol:
                    raise EmulatorNotFound("活动 ADB 服务的程序版本无法核实，请提交环境检测诊断包。", "ENV-ADB-002")
                adb = owner
                note("adb_selected", source="active_service", executable=adb.name, version=version)
            elif candidates is None:
                raise EmulatorNotFound("当前 ADB 服务或连接配置无法确认，请导出环境诊断包。", "ENV-ADB-002")
            else:
                raise EmulatorNotFound("MaaFramework 未发现可连接的模拟器，请确认模拟器 ADB 调试已开启；仍失败请提交环境检测诊断包。", "ENV-ADB-003")
            runner = partial(_run, server_port=config.server_port) if config.server_port is not None else _run
            self._detection_runner = DetectionRunner(runner, config.server_port, candidates or (),
                                                     existing_service=protocol is not None)
            if device is None and config.adb_path and protocol is not None:
                version = _adb_version(adb)
                if version is None or int(version.rsplit(".", 1)[1]) != protocol:
                    raise EmulatorNotFound("指定的 ADB 工具与正在运行的服务版本不一致，请重新检测环境。", "ENV-ADB-002")
            reused = None
            if device is None and config.expected_boot_identity and adb.is_file():
                reused = reuse_confirmed_game_device(
                    adb, config.serial, config.expected_package, config.expected_boot_identity,
                    self._detection_runner,
                )
            if reused is None and config.adb_path and protocol is None:
                version = _adb_version(adb)
                if version is None:
                    raise EmulatorNotFound("指定的 ADB 程序未通过版本验证。", "ENV-ADB-002")
            chosen = device or reused or discover_game_device(
                adb, runner=self._detection_runner, selected_serial=config.serial, expected_package=config.expected_package,
                maa_candidates=candidates,
            )
            self._client = AdbEmulatorClient(adb, chosen, runner=runner, server_port=config.server_port)
            if reused is None:
                expected = config.expected_boot_identity or self._detection_runner.connected_boot.get(chosen.serial, "")
                self._client.confirm_boot_identity(expected, runner=self._detection_runner)
            else:
                self._client.boot_identity = config.expected_boot_identity
            if config.png_file_target:
                self._client.restore_png_file_binding(config.png_file_target)
        self.connection = AdbConnection(
            str(self._client.adb.resolve()), self._client.device.serial,
            config.server_port, self._client.device.game_package,
            self._client.boot_identity,
        )
        self._event_sink: Callable[[str], None] | None = None

    def close(self) -> None:
        self._client.close()

    def confirmed_connection(self) -> AdbConnection:
        binding = self._client.png_file_binding()
        return replace(self.connection, png_file_target=binding) if binding else self.connection

    def set_event_sink(self, sink: Callable[[str], None] | None) -> None:
        self._event_sink = sink

    def _emit(self, message: str) -> None:
        if self._event_sink is not None:
            self._event_sink(message)

    @property
    def adb_client(self) -> AdbEmulatorClient:
        """竖屏通道 ``PortraitChannel`` 用它执行 adb 命令。"""
        return self._client

    def description(self) -> str:
        return self._client.description()

    @property
    def game_package(self) -> str:
        """检测时命中的游戏包名，用来区分国服与外服。"""
        return self._client.device.game_package

    def display_density(self) -> DisplayDensity:
        """环境检测读取的模拟器 DPI。"""
        return self._client.display_density(runner=self._detection_runner) if self._detection_runner else self._client.display_density()

    # ── 抓图 ────────────────────────────────────────────────────────────────

    def capture(self) -> np.ndarray:
        """Capture native game RGB; equivalent to capture_content()."""
        return self.capture_content()

    def bind_task_input(self, check_stop: Callable[[], None]) -> None:
        self._bound_content.bind_task(check_stop)

    def bind_operation_basis(self, frame: np.ndarray | None) -> None:
        bound = getattr(self, "_bound_content", None)
        if bound is not None:
            bound.expect_source(frame)

    def capture_task_preview(self) -> np.ndarray:
        """Probe the task's display and process without authorizing an action."""
        self._bound_content.clear()
        render, _, _ = self._read_bound_content()
        return render

    def capture_content(self) -> np.ndarray:
        """Capture native game RGB without adding borders."""
        self._bound_content.clear()
        if self._bound_content.task_bound:
            render, target, started = self._read_bound_content()
            frame_geometry.require_render_frame(render)
            self._bound_content.record_source(target, started, render)
            return render
        render = self._capture_rgb()
        frame_geometry.require_render_frame(render)
        return render

    @staticmethod
    def _shop_target_operation(operation: Callable[[], _ShopResult]) -> _ShopResult:
        # Identity/input failures must not trigger the generic return-home path
        # against an unconfirmed instance. Manual stop retains its own semantics.
        try:
            return operation()
        except (ManualStop, SceneEvidenceUnconfirmed):
            raise
        except (RuntimeError, OSError, subprocess.SubprocessError, cv2.error) as error:
            raise SceneEvidenceUnconfirmed(f"秘密商店同会话操作未确认：{error}") from error

    def capture_shop_trial(self, check_stop: Callable[[], None]) -> np.ndarray:
        """Return the shop-only Raw/PNG sample with its actual target and age."""
        self._bound_content.clear()

        if self._bound_content.task_bound and self._client.shop_trial_has_unbound_png_fallback():
            # Once qualification selected an unbound fallback, do not fetch a
            # frame we cannot authorize and then fetch another on every poll.
            check_stop()
            return self._shop_target_operation(self.capture_content)

        def capture() -> np.ndarray:
            bgr = self._client.capture_render_trial(check_stop=check_stop, report=self._emit)
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            frame_geometry.require_render_frame(rgb)
            if self._bound_content.task_bound:
                target = self._client.shop_trial_target()
                started = self._client.shop_trial_frame_started_at()
                if target is None or started is None:
                    # Unbound PNG is not evidence for guarded task input. Use a
                    # fresh public protected PNG rather than rebind old pixels.
                    return self.capture_content()
                self._bound_content.record_source(target, started, rgb)
            return rgb
        return self._shop_target_operation(capture)

    def _shop_dispatch(
        self, operation: Callable[[AdbContentTarget, Callable[[], None]], None],
        fallback: Callable[[], None], check_stop: Callable[[], None],
    ) -> None:
        """Dispatch only the target of the captured shop sample."""
        self._bound_content.discard_review()
        target = self._client.shop_trial_target()
        if target is None:
            check_stop()
            fallback()
            return
        with self._bound_content.task_action() as source:
            if source is None:
                self._shop_target_operation(lambda: operation(target, check_stop))
                return
            captured_target, check = source
            if captured_target != target:
                raise SceneEvidenceUnconfirmed("秘密商店截图后模拟器目标已变化")

            def verify() -> None:
                check_stop()
                check()

            verify()
            self._shop_target_operation(lambda: operation(target, verify))

    def click_shop_trial(self, point: tuple[int, int], check_stop: Callable[[], None]) -> None:
        self._require_content(point, "点击")
        self._shop_dispatch(lambda target, verify: self._client.click_content_target(
            target, point, after_validation=verify, shop_trial=True,
        ), lambda: self.click_content(point), check_stop)

    def swipe_shop_trial(self, start: tuple[int, int], end: tuple[int, int],
                         duration_ms: int, check_stop: Callable[[], None]) -> None:
        self._require_content(start, "滑动")
        self._require_content(end, "滑动")
        if type(duration_ms) is not int or duration_ms <= 0:
            raise ValueError("滑动时长必须为正整数")
        self._shop_dispatch(lambda target, verify: self._client.swipe_content_target(
            target, start, end, duration_ms, after_validation=verify, shop_trial=True,
        ), lambda: self.swipe_content(start, end, duration_ms), check_stop)

    def back_shop_trial(self, check_stop: Callable[[], None]) -> None:
        self._shop_dispatch(lambda target, verify: self._client.back_content_target(
            target, after_validation=verify, shop_trial=True,
        ), self.back, check_stop)

    def bind_fixed_point(self):
        """Select a display by read-only capture and pin every later ADB click."""
        from auto_game_unified.core.autoclicker import FixedPointBinding

        bgr, target = self._client.capture_content_target(
            self._client.content_target(), fixed_point=True,
        )
        pixels = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        frame_geometry.require_render_frame(pixels)

        def dispatch(point: tuple[int, int], check_stop: Callable[[], None]) -> None:
            check_stop()
            self._client.click_content_target(
                target, point, after_validation=check_stop, fixed_point=True,
            )

        return FixedPointBinding(self.description(), pixels, dispatch)

    def capture_bound_content(self) -> BoundContentFrame:
        """Acquire content from one installed ADB transport and process."""
        self._bound_content.clear()
        frame, target, started = self._read_bound_content()
        return self._bound_content.capture(frame, target, started)

    def capture_matching_content_pair(self) -> ContentObservationPair:
        """Observe two samples of one transport and display without arming an input."""
        self._bound_content.clear()
        return observe_content_pair(self._read_bound_content)

    def click_content_after_review(
        self, review: Callable[[np.ndarray, np.ndarray], tuple[int, int] | None],
    ) -> Callable[[], ContentObservationPair]:
        """Send once, then offer one read-only arrival pair on the dispatch target."""
        return self._bound_content.click_after_review(
            self._read_bound_content, review, self.click_bound_content,
        )

    def back_content_after_review(
        self, review: Callable[[np.ndarray, np.ndarray], bool], *, check_stop: Callable[[], None],
    ) -> Callable[[], ContentObservationPair]:
        def send_back(frame: BoundContentFrame) -> None:
            self.back_bound_content(frame, check_stop=check_stop)

        def capture() -> tuple[np.ndarray, AdbContentTarget, float]:
            check_stop()
            return self._read_bound_content()

        return self._bound_content.back_after_review(capture, review, send_back)

    def _read_bound_content(self) -> tuple[np.ndarray, AdbContentTarget, float]:
        target = self._client.content_target()
        started = perf_counter()
        bgr, target = self._client.capture_content_target(target)
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), target, started

    def click_bound_content(
        self, frame: BoundContentFrame, point: tuple[int, int], *,
        check_stop: Callable[[], None] | None = None,
    ) -> None:
        """Consume one captured frame and send only on its original ADB transport."""
        target, started = self._bound_content.claim(frame)
        self._require_content(point, "点击")

        def ensure_current() -> None:
            if check_stop is not None:
                check_stop()
            self._bound_content.check_age(started)

        if check_stop is not None:
            check_stop()
        self._client.click_content_target(target, point, after_validation=ensure_current)

    def back_bound_content(
        self, frame: BoundContentFrame, *, check_stop: Callable[[], None] | None = None,
    ) -> None:
        """Use Android Back once on the device and display bound to this frame."""
        target, started = self._bound_content.claim(frame)

        def ensure_current() -> None:
            if check_stop is not None:
                check_stop()
            self._bound_content.check_age(started)

        if check_stop is not None:
            check_stop()
        self._client.back_content_target(target, after_validation=ensure_current)

    def swipe_bound_content(
        self, frame: BoundContentFrame, start: tuple[int, int], end: tuple[int, int],
        duration_ms: int, *, check_stop: Callable[[], None],
    ) -> None:
        """Consume one capture and dispatch at most one gesture with no fallback.

        This checks stop before dispatch, not after the remote ADB command has started.
        Capture, revalidation and Android input are not a single atomic operation.
        """
        target, started = self._bound_content.claim(frame)
        check_stop()

        def ensure_current() -> None:
            check_stop()
            self._bound_content.check_age(started)

        self._client.swipe_content_target(
            target, start, end, duration_ms, after_validation=ensure_current,
        )

    def _capture_rgb(self) -> np.ndarray:
        # ADB 解码为 BGR；公共画面及模板契约为 RGB，抓帧边界必须转换。
        # 标定：BGR 透传时进行任务原样分数约 0.75（阈 0.80），诊断图也会反色。
        return cv2.cvtColor(self._client.capture_render(), cv2.COLOR_BGR2RGB)

    def _rect(self) -> WindowRect:
        """渲染区矩形（ADB 后端不依赖桌面窗口位置）。"""
        return WindowRect(0, 0, self._RENDER_SIZE[0], self._RENDER_SIZE[1])

    # ── 输入 ────────────────────────────────────────────────────────────────

    def _require_content(self, point: tuple[int, int], action: str) -> None:
        if not frame_geometry.is_content_point(point):
            raise RuntimeError(f"拒绝在安卓渲染区外{action}：{point}")

    def click_content(self, point: tuple[int, int]) -> None:
        """Tap an integer pixel in the raw 1920×1080 game image."""
        self._bound_content.discard_review()
        self._require_content(point, "点击")
        with self._bound_content.task_action() as source:
            if source is None:
                self._client.tap(*point)
                return
            target, check = source
            self._client.click_content_target(target, point, after_validation=check)

    def swipe_content(
        self, start: tuple[int, int], end: tuple[int, int], duration_ms: int,
    ) -> None:
        """Swipe between two raw game pixels within the captured game frame."""
        self._bound_content.discard_review()
        self._require_content(start, "滑动")
        self._require_content(end, "滑动")
        if type(duration_ms) is not int or duration_ms <= 0:
            raise ValueError("滑动时长必须为正整数")
        with self._bound_content.task_action() as source:
            if source is None:
                self._swipe_render(start, end, duration_ms)
                return
            target, check = source
            self._client.swipe_content_target(target, start, end, duration_ms, after_validation=check)

    def _swipe_render(
        self, start: tuple[int, int], end: tuple[int, int], duration_ms: int,
    ) -> None:
        if duration_ms <= 0:
            raise ValueError("滑动时长必须大于 0")
        self._client.swipe(*start, *end, duration_ms)

    def wake_content(self, point: tuple[int, int]) -> None:
        self.click_content(point)

    def back(self) -> None:
        """安卓标准返回键。"""
        with self._bound_content.task_action() as source:
            if source is None:
                self._client.back()
                return
            target, check = source
            self._client.back_content_target(target, after_validation=check)

    def activate(self) -> None:
        """ADB 是安卓内部注入，不依赖前台焦点，无需激活窗口。"""
        return None

    # ── 提权 / 自检 ─────────────────────────────────────────────────────────

    def process_id(self) -> int:
        """Android 客体游戏进程 PID，仅用于 ADB 目标身份等客体场景。不得用于 Windows 宿主令牌查询；现有模拟器预检误用见 #382。"""
        return self._client.device.game_pid

    def ensure_input_channel(self) -> None:
        """Probe and recover the same target without restarting a shared ADB server."""
        try:
            self._client.probe()
            self._emit("模拟器通道 状态=可用")
            return
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            self._emit(f"模拟器通道 状态=探测失败 原因={error} 动作=目标连接复查")
        try:
            self._client.recover_target()
            self._emit("模拟器通道 状态=目标连接复查通过")
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            raise RuntimeError(
                "模拟器目标连接复查失败。"
                f"（底层信息：{error}）"
            ) from error


__all__ = [
    "EmulatorNotFound",
    "Epic7Window",
    "WindowRect",
    "WindowViewport",
]
