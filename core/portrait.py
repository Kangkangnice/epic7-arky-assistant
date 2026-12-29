"""模拟器游戏内竖屏页面的独立取图和输入通道。

复用 Epic7Window 的 ADB 客户端；方向由安卓截图尺寸判断，竖屏原图为
1080×1920，点击使用安卓原始坐标。横屏段由 Epic7Window 与 Runtime 负责。
方向和画幅须在有界等待后符合要求，否则抛 OrientationError；不能把异尺寸帧
交给状态机。
"""

from __future__ import annotations

from time import sleep as default_sleep
from typing import TYPE_CHECKING, Callable, Optional

import cv2
import numpy as np

from auto_game_unified.core.frame_geometry import PORTRAIT_SIZE

if TYPE_CHECKING:
    from auto_game_unified.core.window import Epic7Window

# 方向切换后的**有界等待**：旋转是带动画的，点完「游戏社区」后窗口要一两秒才竖过来。
# 每次轮询 0.25 秒；默认最多等 20 秒（实测切换在 3 秒内完成，留足余量）。
_POLL_SECONDS = 0.25
_DEFAULT_ORIENTATION_TIMEOUT = 20.0

# 方向已确认后，仍允许画幅在有界时间内稳定；超过次数则报方向异常。
_FRAME_SETTLE_ATTEMPTS = 4
_FRAME_SETTLE_SECONDS = 0.75


class OrientationError(RuntimeError):
    """窗口方向或截图尺寸未通过校验。

    上层通过此异常区分方向或尺寸校验失败与截图命令失败。
    """


class PortraitChannel:
    """竖屏取图 / 点击通道。

    ``window`` 传进来是为了复用 ``Epic7Window`` 的 ADB 设备发现（找到正在跑游戏的
    那台安卓设备）；传 ``None`` 就自己建一个。
    """

    def __init__(
        self,
        window: Optional[Epic7Window] = None,
        *,
        sleep: Callable[[float], None] = default_sleep,
        adb_timeout: float = 20.0,
        orientation_timeout: float = _DEFAULT_ORIENTATION_TIMEOUT,
    ) -> None:
        if window is None:
            from auto_game_unified.core.window import Epic7Window
            window = Epic7Window()
        self._window = window
        self._sleep = sleep
        self._adb_timeout = adb_timeout
        self._orientation_timeout = orientation_timeout
        self._event_sink: Optional[Callable[[str], None]] = None

    # ── 日志出口（与 Epic7Window 同形：装在 runtime.log 上） ────────────────

    def set_event_sink(self, sink: Optional[Callable[[str], None]]) -> None:
        self._event_sink = sink

    def _emit(self, message: str) -> None:
        if self._event_sink is not None:
            self._event_sink(message)

    # ── 方向 ────────────────────────────────────────────────────────────────

    def client_size(self) -> tuple[int, int]:
        """按**安卓画面尺寸**判定方向：横屏 1920x1080、竖屏 1080x1920。

        不读窗口标题、进程名或客户区，因此不认品牌。
        """
        frame = self._window.adb_client.screencap_bgr()
        return frame.shape[1], frame.shape[0]

    def is_portrait(self) -> bool:
        width, height = self.client_size()
        return width < height

    def wait_for_portrait(self, timeout: Optional[float] = None) -> None:
        """等模拟器转成竖屏；超时抛 ``OrientationError``（带当前实际尺寸）。"""
        self._wait_for(portrait=True, timeout=timeout)

    def wait_for_landscape(self, timeout: Optional[float] = None) -> None:
        """等模拟器转回横屏；超时抛 ``OrientationError``。"""
        self._wait_for(portrait=False, timeout=timeout)

    def _wait_for(self, *, portrait: bool, timeout: Optional[float]) -> None:
        budget = self._orientation_timeout if timeout is None else timeout
        expected = "竖屏" if portrait else "横屏"
        size = self.client_size()
        if (size[0] < size[1]) is portrait:
            return
        self._emit(
            f"竖屏通道 方向=等待切换为{expected} 当前客户区={size[0]}x{size[1]} "
            f"最长等待={budget:.0f}秒"
        )
        elapsed = 0.0
        while elapsed < budget:
            self._sleep(_POLL_SECONDS)
            elapsed += _POLL_SECONDS
            size = self.client_size()
            if (size[0] < size[1]) is portrait:
                self._emit(
                    f"竖屏通道 方向=已切换为{expected} 客户区={size[0]}x{size[1]} "
                    f"等待={elapsed:.1f}秒"
                )
                return
        raise OrientationError(
            f"等待模拟器切成{expected}超时（已等 {elapsed:.1f} 秒）；"
            f"当前客户区={size[0]}x{size[1]}"
        )

    # ── 取图 ────────────────────────────────────────────────────────────────

    def capture(self) -> np.ndarray:
        """返回 RGB 竖屏帧（宽 1080、高 1920），坐标与安卓输入一致。

        先确认方向，再在有限次数内确认画幅；尺寸不符时等待，不交付异尺寸帧。
        """
        self.wait_for_portrait()
        last = ""
        for attempt in range(1, _FRAME_SETTLE_ATTEMPTS + 1):
            image = self._screencap()
            height, width = image.shape[:2]
            if (width, height) == PORTRAIT_SIZE:
                return cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
            last = f"{width}x{height}"
            self._emit(
                f"竖屏通道 取图=画幅不符 期望={PORTRAIT_SIZE[0]}x"
                f"{PORTRAIT_SIZE[1]} 实际={last} 尝试={attempt}/"
                f"{_FRAME_SETTLE_ATTEMPTS} 处理=继续等"
            )
            if attempt < _FRAME_SETTLE_ATTEMPTS:
                self._sleep(_FRAME_SETTLE_SECONDS)
        # 方向异常由上层按 OrientationError 区分处理，不能混同普通截图失败。
        raise OrientationError(
            f"竖屏截图尺寸不对：{last}，应为 "
            f"{PORTRAIT_SIZE[0]}x{PORTRAIT_SIZE[1]}（已取图 "
            f"{_FRAME_SETTLE_ATTEMPTS} 次）"
        )

    def _screencap(self) -> np.ndarray:
        """抓一张安卓原始截图（BGR，未校验尺寸）。

        使用 ``screencap_bgr`` 直接读取 ``adb exec-out screencap -p`` 的输出，
        不经设备文件或本地路径解析，避免读取陈旧文件。
        """
        return self._window.adb_client.screencap_bgr()

    # ── 输入 ────────────────────────────────────────────────────────────────

    def click(self, point: tuple[int, int]) -> None:
        """按竖屏原图坐标点击（与 ``capture`` 同一坐标系，无需换算）。"""
        width, height = PORTRAIT_SIZE
        if not (0 <= point[0] < width and 0 <= point[1] < height):
            raise RuntimeError(f"拒绝在竖屏原图外点击：{point}")
        self._run_adb(f"shell input tap {point[0]} {point[1]}")

    def swipe(
        self,
        start: tuple[int, int],
        end: tuple[int, int],
        duration_ms: int,
    ) -> None:
        if duration_ms <= 0:
            raise ValueError("滑动时长必须大于 0")
        self._run_adb(
            f"shell input swipe {start[0]} {start[1]} {end[0]} {end[1]} {duration_ms}"
        )

    def back(self) -> None:
        """安卓返回键。

        社区各页面对返回键的响应不一致：帖子详情/兑换中心
        能退，「我的任务」页按了没反应。所以路线里优先点界面上的「X」，
        返回键只当兜底。
        """
        self._run_adb("shell input keyevent 4")

    # ── adb 底座 ────────────────────────────────────────────────────────────

    def _run_adb(self, command: str) -> bytes:
        """命令形如 `shell …` / `pull …`，统一走 ADB 设备通道。"""
        return self._window.adb_client.run_raw(command, timeout=self._adb_timeout)
