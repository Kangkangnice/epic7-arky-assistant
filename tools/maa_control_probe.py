"""Single-owner, offline Runtime probe. A host-side check cannot bind real ADB input."""
from threading import get_ident
from time import monotonic, sleep

import cv2

from auto_game_unified.core.battle_supervisor import valid_game_frame
from auto_game_unified.core.frame_geometry import require_render_frame
from auto_game_unified.core.runtime import Runtime


FRAME_SECONDS = 1.8


class ControlProbe:
    """One isolated controller per experiment. Never register with a live backend."""

    def __init__(self, controller, identity, stopped):
        self.owner = get_ident()
        self.identity = identity
        self.target = identity()
        if not self.target or not controller.set_screenshot_use_raw_size(True):
            raise RuntimeError("未确认目标或原始尺寸")
        self.controller = controller
        self.frame = self.basis = None
        self.result = "unsent"
        self.locked = False
        self.runtime = Runtime(
            self.capture, lambda p: self.send(controller.post_click, *p),
            swipe=self.swipe, back=lambda: self.send(controller.post_click_key, 4),
            stop_requested=stopped,
        )
        self.runtime.set_operation_basis(self.bind)

    def bind(self, frame):
        self.basis = frame

    def check(self):
        try:
            if self.locked or get_ident() != self.owner or self.identity() != self.target:
                raise RuntimeError("目标变化或控制已锁定")
            self.runtime.check_stop()
        except Exception:
            self.locked = True
            raise

    def check_frame(self):
        self.check()
        if monotonic() >= self.started + FRAME_SECONDS:
            raise RuntimeError("截图已过期")

    def wait(self, job, deadline):
        while not job.done:
            self.check()
            if monotonic() >= deadline:
                raise RuntimeError("等待超时，无法确认操作收尾")
            sleep(0.01)
        self.check()
        if not job.succeeded or monotonic() >= deadline:
            raise RuntimeError("控制器未及时确认，禁止补发")

    def capture(self):
        self.frame = None
        self.check()
        self.started = monotonic()
        try:
            job = self.controller.post_screencap()
            self.wait(job, self.started + FRAME_SECONDS)
            bgr = job.get()
            require_render_frame(bgr)
            if not bgr.flags.c_contiguous:
                raise ValueError("截图行跨度异常")
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            if not valid_game_frame(rgb):
                raise ValueError("无效游戏画面")
            self.check_frame()
        except Exception:
            self.locked = True
            raise
        self.frame = rgb
        return rgb

    def swipe(self, start, end, duration):
        if type(duration) is not int or duration <= 0:
            raise ValueError("滑动时长必须为正整数")
        self.send(self.controller.post_swipe, *start, *end, duration)

    def send(self, post, *args):
        frame, self.frame = self.frame, None
        if self.result == "unknown" or frame is None or frame is not self.basis:
            raise RuntimeError("缺少本次动作依据或上次操作尚未确认")
        self.result = "unsent"
        self.check_frame()
        self.result = "unknown"
        try:
            job = post(*args)
            if job.job_id == 0:
                self.result = "failed"
                raise RuntimeError("提交失败")
            self.wait(job, monotonic() + FRAME_SECONDS)
        except Exception:
            self.locked = True
            raise

    def confirm(self, arrived):
        if self.result != "unknown":
            raise RuntimeError("没有待确认操作")
        matched = arrived(self.runtime.capture())
        self.check_frame()
        if matched:
            self.result = "confirmed"
        return bool(matched)
